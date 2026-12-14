"""The Ananke importer: Dhrithi decision events into a Plexus ``AgentTrace``, identity kept.

Each event goes through ``dhrithi.record_event`` on the project's Dhrithi store
(``.ananke/tensegrity/dhrithi/evidence.sqlite``). An accepted event becomes one span built directly (never through
``normalize_trace``, which drops unknown keys and invents timestamps and ids)::

    AgentSpan(kind=SpanKind.POLICY, span_id=decision_span_id(producer, event_id), name=rule_id,
              started_at=event["time"], attributes={
                  "dhrithi.schema", "dhrithi.producer", "dhrithi.event_id", "dhrithi.deployment_id",
                  "dhrithi.release_id", "dhrithi.bundle_sha256", "dhrithi.rule_id", "dhrithi.action",
                  "dhrithi.payload_sha256", "dhrithi.import_status", "dhrithi.sequence"})

``trace.policy_hash`` is set to the bundle digest only when every event names one bundle; otherwise it stays
``None`` and a ``mixed_bundles`` loss is recorded. ``trace.complete`` is the caller's ``complete`` (``None`` =
not stated).

Besides :data:`DECISION_ATTRIBUTES`, every field of the stored ``dhrithi.decision/1`` payload is kept verbatim as
``dhrithi.<field>`` (``subject``, ``run_id``, ``trace_id``, ``time``, ``action_id``, ``operation``, ``scope``,
``unit``, ``enforcement_point``, ``current``, ``requested_increment``, ``limit_inclusive``), so the event can be
read back from its span. What the translation cannot carry is listed in ``losses``: a conflicting delivery
(``conflict_not_imported``: Dhrithi keeps it as a conflict record, the span holds the original), a refused delivery
(``rejected_event``) and events naming more than one bundle (``mixed_bundles``).

One span per logical event (Dhrithi's redelivery key ``(producer, event_id)``) per trace: the first delivery of an
event in an import that Dhrithi answers ``accepted`` or ``duplicate`` adds its span, with that status in
``dhrithi.import_status``; later deliveries of the same event point at it. A ``duplicate`` of an event first
imported in an earlier run therefore still appears in this run's trace, marked ``duplicate``.

Owner: **WP-A**.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError as PydanticValidationError

from ananke.plexus.core.paths import UnsafeIdentifierError, safe_child
from ananke.plexus.evals.models.trace import AgentSpan, AgentTrace, SpanKind
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.errors import InvalidInputError, PackageError
from ananke.plexus.tensegrity.models import (
    DEFAULT_TENANT,
    ConflictEntry,
    DecisionImport,
    ImportedDecision,
    ImportStatus,
    RejectedDecision,
    TranslationLoss,
    decision_span_id,
)
from ananke.plexus.tensegrity.store import DHRITHI_STORE_FILE, TensegrityStore, _atomic_write

TRACE_RUNTIME = "dhrithi"
"""``AgentTrace.runtime`` of an imported trace."""
TRACES_DIR = Path(".ananke") / "traces"

DECISION_ATTRIBUTES = (
    "dhrithi.schema",
    "dhrithi.producer",
    "dhrithi.event_id",
    "dhrithi.deployment_id",
    "dhrithi.release_id",
    "dhrithi.bundle_sha256",
    "dhrithi.rule_id",
    "dhrithi.action",
    "dhrithi.payload_sha256",
    "dhrithi.import_status",
    "dhrithi.sequence",
)
"""The span attributes every imported decision carries (values verbatim from the event and ImportOutcome)."""


class _ProfileError(ValueError):
    """JSON Plexus will not pass on: a duplicate key or a non-finite number (Python's reader would hide both)."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _ProfileError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _constant(name: str) -> Any:
    raise _ProfileError(f"{name} is not allowed")


def _loads(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)


def load_events(path: Path) -> list[dict[str, Any]]:
    """Read decision events from a file: a JSON array, one JSON object, or JSON Lines. Raises
    ``InvalidInputError`` for anything else. Parsing is Plexus's; Dhrithi's strict reader runs in ``record_event``.

    Refused here, because Python's reader would otherwise change the delivery before Dhrithi sees it: bytes that
    are not UTF-8, a duplicate key (Python keeps the last value), ``NaN`` or ``Infinity``.
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise InvalidInputError(f"no such file: {path}", str(path)) from exc
    except OSError as exc:
        raise InvalidInputError(f"cannot read {path}: {exc}", str(path)) from exc
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidInputError(f"{path} is not UTF-8 text: {exc}", str(path)) from exc
    try:
        document = _loads(text)
    except _ProfileError as exc:
        raise InvalidInputError(f"{path}: {exc}", str(path)) from exc
    except json.JSONDecodeError:
        return _json_lines(path, text)
    if isinstance(document, dict):
        return [document]
    if isinstance(document, list):
        for i, item in enumerate(document):
            if not isinstance(item, dict):
                raise InvalidInputError(f"{path}: item {i} must be a JSON object", str(path))
        return list(document)
    raise InvalidInputError(
        f"{path} must hold a JSON object, an array of objects, or JSON Lines", str(path)
    )


def _json_lines(path: Path, text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = _loads(line)
        except _ProfileError as exc:
            raise InvalidInputError(f"{path}: line {number}: {exc}", str(path)) from exc
        except json.JSONDecodeError as exc:
            raise InvalidInputError(
                f"{path}: line {number} is not JSON ({exc.msg})", str(path)
            ) from exc
        if not isinstance(item, dict):
            raise InvalidInputError(f"{path}: line {number} must hold one JSON object", str(path))
        events.append(item)
    return events


def _identity(delivery: Any) -> tuple[str | None, str | None]:
    if not isinstance(delivery, Mapping):
        return None, None
    producer, event_id = delivery.get("producer"), delivery.get("event_id")
    return (
        producer if isinstance(producer, str) else None,
        event_id if isinstance(event_id, str) else None,
    )


def _span(payload: Mapping[str, Any], status: str, receipt: Any) -> AgentSpan:
    """The span of one logical event, from the payload Dhrithi stored (canonical, validated)."""
    attributes: dict[str, Any] = {
        "dhrithi.schema": payload["schema"],
        "dhrithi.producer": receipt.producer,
        "dhrithi.event_id": receipt.event_id,
        "dhrithi.deployment_id": payload["deployment_id"],
        "dhrithi.release_id": payload["release_id"],
        "dhrithi.bundle_sha256": payload["bundle_sha256"],
        "dhrithi.rule_id": payload["rule_id"],
        "dhrithi.action": payload["action"],
        "dhrithi.payload_sha256": receipt.payload_sha256,
        "dhrithi.import_status": status,
        "dhrithi.sequence": receipt.sequence,
    }
    for field, value in payload.items():
        attributes.setdefault(f"dhrithi.{field}", value)
    return AgentSpan(
        span_id=decision_span_id(receipt.producer, receipt.event_id),
        kind=SpanKind.POLICY,
        name=str(payload["rule_id"]),
        started_at=datetime.fromisoformat(str(payload["time"])),
        attributes=attributes,
    )


def _existing_trace(path: Path, run_id: str) -> AgentTrace | None:
    """The run's trace when this importer wrote it; None when there is none. Anything else is refused: an
    unreadable file, another runtime's trace, another run's, or a span that is not an imported decision."""
    if not path.exists():
        return None
    try:
        trace = AgentTrace.model_validate_json(path.read_bytes())
    except (OSError, PydanticValidationError) as exc:
        raise InvalidInputError(
            f"{path} exists and is not a readable trace; not overwriting it ({exc})", str(path)
        ) from exc
    foreign = (
        trace.runtime != TRACE_RUNTIME
        or trace.run_id != run_id
        or any(
            span.kind != SpanKind.POLICY
            or span.span_id
            != decision_span_id(
                str(span.attributes.get("dhrithi.producer")),
                str(span.attributes.get("dhrithi.event_id")),
            )
            or "dhrithi.payload_sha256" not in span.attributes
            for span in trace.spans
        )
    )
    if foreign:
        raise InvalidInputError(
            f"{path} holds a trace this importer did not write; not merging into or overwriting it",
            str(path),
        )
    return trace


def _trace_file(store: TensegrityStore, run_id: str) -> Path:
    if not isinstance(run_id, str) or not run_id:
        raise InvalidInputError("run_id must be a non-empty string")
    try:
        return safe_child(store.project_root / TRACES_DIR, f"{run_id}.json")
    except UnsafeIdentifierError as exc:
        raise InvalidInputError(f"run id {run_id!r} cannot name a trace file: {exc}") from exc


def import_decisions(
    events: Sequence[Mapping[str, Any]],
    *,
    bundle: Mapping[str, Any] | None,
    store: TensegrityStore,
    run_id: str,
    tenant: str = DEFAULT_TENANT,
    deployment_id: str | None = None,
    trace_id: str | None = None,
    complete: bool | None = None,
    write_trace: bool = True,
) -> DecisionImport:
    """Import decision events and build the trace.

    ``bundle`` (a ``dhrithi.contract/1``) makes each event also join to it. A refused event (``record_event``
    raised) is a ``RejectedDecision`` with Dhrithi's code plus a ``rejected_event`` loss; it does not stop the
    import. ``trace_id`` defaults to ``run_id``. With ``write_trace`` the trace is written to
    ``<project>/.ananke/traces/<run_id>.json`` (as ``ananke eval trace import`` does) and ``trace_path`` is set.
    Raises ``ExtraNotInstalledError`` without dhrithi.

    An item that is not a mapping (JSON text, or bytes such as a non-UTF-8 delivery) is handed to
    ``record_event`` as it is, so Dhrithi's own code (``invalid_json``) is what the rejection carries. A
    ``bundle`` that is not a valid ``dhrithi.contract/1``, an unusable store (for example a tenant opened pinned
    after being used unpinned: ``store_scope_mode_mismatch``) raise ``PackageError``; a ``run_id`` that cannot
    name a trace file raises ``InvalidInputError`` before anything is recorded. Accepted payloads are also kept in
    the object store under their ``payload_sha256``.

    **Importing into an existing run merges.** When ``<run_id>.json`` already holds a trace this importer wrote, its
    spans are kept and new spans are appended in delivery order. An event whose span is already there adds none
    (one span per logical event per trace) but its delivery status is still reported, and a conflict never
    removes or alters the existing span (it is a ``conflict_not_imported`` loss, as always). ``policy_hash`` and
    ``mixed_bundles`` are judged over the merged trace. ``trace_id`` and ``complete`` default to the run's; a
    different ``trace_id`` is refused. Re-importing the same deliveries leaves the file byte for byte unchanged
    (every delivery reports ``duplicate``, no losses). A file at that path that is unreadable or was not written
    by this importer is refused with ``InvalidInputError`` before anything is recorded, and left untouched. The
    file is replaced atomically. ``losses`` and ``rejected`` describe this call's deliveries only. Without
    ``write_trace`` the returned trace holds this call's spans only.
    """
    dhrithi = _optional.require("dhrithi")
    trace_file = _trace_file(store, run_id) if write_trace else None
    existing = None if trace_file is None else _existing_trace(trace_file, run_id)
    if existing is not None and trace_id is not None and trace_id != existing.trace_id:
        raise InvalidInputError(
            f"run {run_id!r} already has trace {existing.trace_id!r}, not {trace_id!r}",
            str(trace_file),
        )
    bundle_doc = None if bundle is None else dict(bundle)
    bundle_sha256: str | None = None
    if bundle_doc is not None:
        try:
            checked = dhrithi.validate(bundle_doc, "contract")
            if not checked.valid:
                first = checked.issues[0]
                raise PackageError(
                    "dhrithi",
                    first.code,
                    "the bundle is not a valid dhrithi.contract/1",
                    first.path,
                    family="ValidationError",
                    issues=tuple(
                        {"code": i.code, "path": i.path, "message": i.message}
                        for i in checked.issues
                    ),
                )
            bundle_sha256 = dhrithi.artifact_digest("contract_bundle", bundle_doc)
        except dhrithi.DhrithiError as exc:
            raise PackageError.wrap("dhrithi", exc) from exc

    store.dhrithi_store_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        evidence = dhrithi.EvidenceStore.open(store.dhrithi_store_path, tenant, deployment_id)
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc

    decisions: list[ImportedDecision] = []
    rejected: list[RejectedDecision] = []
    losses: list[TranslationLoss] = []
    spans: list[AgentSpan] = [] if existing is None else list(existing.spans)
    seen: set[str] = {span.span_id for span in spans}
    try:
        for index, event in enumerate(events):
            delivery = dict(event) if isinstance(event, Mapping) else event
            try:
                outcome = dhrithi.record_event(evidence, delivery, bundle=bundle_doc)
            except dhrithi.DhrithiError as exc:
                err = PackageError.wrap("dhrithi", exc)
                producer, event_id = _identity(event)
                rejected.append(
                    RejectedDecision(
                        index=index,
                        code=err.code,
                        message=err.message,
                        producer=producer,
                        event_id=event_id,
                    )
                )
                losses.append(
                    TranslationLoss(
                        code="rejected_event",
                        producer=producer,
                        event_id=event_id,
                        detail=f"delivery {index} refused by Dhrithi: {err.code}",
                    )
                )
                continue
            receipt = outcome.receipt
            status = cast(ImportStatus, str(outcome.status))
            span_id = decision_span_id(receipt.producer, receipt.event_id)
            conflict: ConflictEntry | None = None
            if outcome.conflict is not None:
                c = outcome.conflict
                conflict = ConflictEntry(
                    conflict_id=c.conflict_id,
                    original_sequence=c.original_sequence,
                    original_sha256=c.original_sha256,
                    conflicting_sha256=c.conflicting_sha256,
                )
                losses.append(
                    TranslationLoss(
                        code="conflict_not_imported",
                        producer=receipt.producer,
                        event_id=receipt.event_id,
                        detail=(
                            f"conflicting payload {c.conflicting_sha256} is kept by Dhrithi as conflict "
                            f"{c.conflict_id}; the original is {c.original_sha256}"
                        ),
                    )
                )
            elif span_id not in seen:
                stored = evidence.get(receipt.producer, receipt.event_id)
                payload = dict(stored.payload)
                spans.append(_span(payload, status, receipt))
                seen.add(span_id)
                store.put_object(
                    payload, sha256=receipt.payload_sha256, kind="decision_event", name=span_id
                )
            decisions.append(
                ImportedDecision(
                    producer=receipt.producer,
                    event_id=receipt.event_id,
                    status=status,
                    sequence=receipt.sequence,
                    payload_sha256=receipt.payload_sha256,
                    delivered_sha256=outcome.delivered_sha256,
                    deployment_scope=receipt.deployment_scope,
                    span_id=None if conflict is not None else span_id,
                    conflict=conflict,
                )
            )
    finally:
        evidence.close()

    bundles = list(dict.fromkeys(str(s.attributes["dhrithi.bundle_sha256"]) for s in spans))
    policy_hash = bundles[0] if len(bundles) == 1 else None
    if len(bundles) > 1:
        losses.append(
            TranslationLoss(
                code="mixed_bundles",
                field="bundle_sha256",
                detail=f"the events name {len(bundles)} bundles: {', '.join(bundles)}",
            )
        )
    trace = AgentTrace(
        trace_id=trace_id or (existing.trace_id if existing is not None else run_id),
        run_id=run_id,
        runtime=TRACE_RUNTIME,
        spans=spans,
        policy_hash=policy_hash,
        complete=complete if complete is not None or existing is None else existing.complete,
    )
    trace_path: str | None = None
    if trace_file is not None:
        if trace != existing:
            _atomic_write(trace_file, trace.model_dump_json(indent=2).encode("utf-8"))
        trace_path = trace_file.relative_to(os.path.realpath(store.project_root)).as_posix()
    return DecisionImport(
        run_id=run_id,
        tenant=tenant,
        deployment_id=deployment_id,
        store_path=DHRITHI_STORE_FILE.as_posix(),
        bundle_sha256=bundle_sha256,
        policy_hash=policy_hash,
        decisions=decisions,
        rejected=rejected,
        losses=losses,
        trace=trace,
        trace_path=trace_path,
    )


__all__ = ["DECISION_ATTRIBUTES", "TRACE_RUNTIME", "import_decisions", "load_events"]
