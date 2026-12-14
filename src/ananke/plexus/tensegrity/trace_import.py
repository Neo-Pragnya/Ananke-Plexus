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

Owner: **WP-A**. Every body raises ``NotImplementedError("WP-A")`` until WP-A lands; signatures are frozen.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ananke.plexus.tensegrity.models import DEFAULT_TENANT, DecisionImport
from ananke.plexus.tensegrity.store import TensegrityStore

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


def load_events(path: Path) -> list[dict[str, Any]]:
    """Read decision events from a file: a JSON array, one JSON object, or JSON Lines. Raises
    ``InvalidInputError`` for anything else. Parsing is Plexus's; Dhrithi's strict reader runs in ``record_event``.
    """
    raise NotImplementedError("WP-A: trace_import.load_events")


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
    """
    raise NotImplementedError("WP-A: trace_import.import_decisions")


__all__ = ["DECISION_ATTRIBUTES", "import_decisions", "load_events"]
