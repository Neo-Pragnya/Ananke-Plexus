"""Observed topology: join observed spans to declared routes by deployment, environment and time.

A deployment is valid over a half-open interval ``[valid_from, valid_to)`` (``valid_to`` None = still live). A span
is attributed by its ``event_time`` (when it happened), never by ``ingested_at`` (when Plexus saw it); both are
kept on the row. Every row has one classification:

- ``resolved``: exactly one deployment matches (by ``deployment_id``, or by service, environment and time);
- ``ambiguous``: more than one deployment matches; ``candidates`` lists them all;
- ``unmatched_declaration``: an observed route with no declaration; the row is kept and counted;
- ``observation_gap``: a declared route with no span; its observed state is unknown (``observed=None``), never
  absent;
- ``unresolved_identity``: no deployment or alias resolves the span's identity.

The report digest is order-independent: rows are sorted before :func:`ananke.plexus.tensegrity.models.canonical_sha256`
is taken over them (the models import nothing optional). An alias renames a service from its ``valid_from`` on
and never rewrites an earlier join.

A span's identity is its ``deployment_id`` when the telemetry carries one (the deployment must be valid at the
event time, or the row is ``unresolved_identity`` with that id as its candidate); otherwise every deployment of the
resolved logical service, in the span's environment when it names one, that is valid at the event time. A service
name is never an identity on its own: staging and production deployments of one name stay separate rows.

Needs neither package. Owner: **WP-C**.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, get_args

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ananke.plexus.graph.models import GraphSnapshot
from ananke.plexus.tensegrity.models import canonical_sha256

TOPOLOGY_JOIN_SCHEMA: Final = "ananke.graph.topology-join/1"

JoinClassification = Literal[
    "resolved", "ambiguous", "unmatched_declaration", "observation_gap", "unresolved_identity"
]


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", serialize_by_alias=True, validate_by_name=True, validate_by_alias=True
    )


class Deployment(_Model):
    """One deployment of a logical service in one environment, valid over ``[valid_from, valid_to)``."""

    deployment_id: str
    logical_service: str
    environment: str
    revision: str
    valid_from: datetime
    valid_to: datetime | None = None


class ObservedSpan(_Model):
    """One observed call from ``source_service`` to ``target_service``. ``deployment_id`` is None when the
    telemetry did not carry it; ``workload`` is the observed name (resolved through aliases)."""

    span_id: str
    source_service: str
    target_service: str
    event_time: datetime
    ingested_at: datetime
    deployment_id: str | None = None
    environment: str | None = None
    workload: str | None = None


class Alias(_Model):
    """``alias`` names ``logical_service`` from ``valid_from`` (until ``valid_to``, half-open)."""

    alias: str
    logical_service: str
    valid_from: datetime
    valid_to: datetime | None = None


class Declaration(_Model):
    """A declared route (from architecture or the snapshot's ``declared`` edges)."""

    source: str
    target: str
    kind: str = "calls"
    environment: str | None = None
    source_location: str = ""


class ObservationInput(_Model):
    """The input file of ``ananke graph observed --input``."""

    deployments: list[Deployment] = Field(default_factory=list)
    spans: list[ObservedSpan] = Field(default_factory=list)
    declarations: list[Declaration] = Field(default_factory=list)
    aliases: list[Alias] = Field(default_factory=list)


class JoinRow(_Model):
    classification: JoinClassification
    source: str
    target: str
    environment: str | None = None
    span_id: str | None = None
    deployment_id: str | None = Field(
        default=None, description="The resolved deployment; None unless resolved."
    )
    candidates: list[str] = Field(default_factory=list, description="Every matching deployment id.")
    event_time: datetime | None = None
    ingested_at: datetime | None = None
    declared: bool
    observed: bool | None = Field(
        description="True when a span was seen; None (unknown) for an observation gap."
    )


class TopologyJoin(_Model):
    """``ananke.graph.topology-join/1``."""

    schema_: Literal["ananke.graph.topology-join/1"] = Field(
        default=TOPOLOGY_JOIN_SCHEMA, alias="schema"
    )
    snapshot_id: str | None
    rows: list[JoinRow]
    counts: dict[JoinClassification, int] = Field(
        description="Rows per classification; every key present."
    )
    report_sha256: str


class ObservationInputError(ValueError):
    """An observation input file that cannot be read or does not match :class:`ObservationInput`."""

    code = "INVALID_INPUT"

    def __init__(self, message: str, path: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.path = path


def load_observation_input(path: Path) -> ObservationInput:
    """Read an observation input file (JSON or YAML). Raises ``ValueError`` naming the path for an invalid file."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ObservationInputError(f"no such file: {path}", str(path)) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ObservationInputError(f"cannot read {path}: {exc}", str(path)) from exc
    try:
        if path.suffix.lower() in {".yaml", ".yml"}:
            data: Any = yaml.safe_load(text)
        else:
            data = json.loads(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ObservationInputError(f"cannot parse {path}: {exc}", str(path)) from exc
    if not isinstance(data, dict):
        raise ObservationInputError(
            f"{path} must hold one object with deployments, spans, declarations and aliases",
            str(path),
        )
    try:
        return ObservationInput.model_validate(data)
    except ValidationError as exc:
        raise ObservationInputError(
            f"{path} is not a valid observation input: {exc}", str(path)
        ) from exc


def _utc(value: datetime) -> datetime:
    """Naive timestamps are read as UTC; aware ones are converted to UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _valid_at(valid_from: datetime, valid_to: datetime | None, at: datetime) -> bool:
    """Half-open ``[valid_from, valid_to)``: an instant on a boundary has exactly one owner."""
    return _utc(valid_from) <= at and (valid_to is None or at < _utc(valid_to))


def _resolve_name(name: str, at: datetime, aliases: Sequence[Alias]) -> list[str]:
    """Logical services ``name`` denotes at ``at``: the aliases valid then, else the name itself. An alias only
    applies from its own ``valid_from``, so a later rename never reaches back to an earlier span."""
    named = sorted(
        {
            a.logical_service
            for a in aliases
            if a.alias == name and _valid_at(a.valid_from, a.valid_to, at)
        }
    )
    return named or [name]


def _row_key(row: JoinRow) -> tuple[str, ...]:
    return (
        row.environment or "",
        row.source,
        row.target,
        row.classification,
        row.event_time.isoformat() if row.event_time else "",
        row.span_id or "",
        ",".join(row.candidates),
    )


def join_observations(
    snapshot: GraphSnapshot | None,
    deployments: Sequence[Deployment],
    spans: Sequence[ObservedSpan],
    declarations: Sequence[Declaration],
    aliases: Sequence[Alias] = (),
) -> TopologyJoin:
    """Join observations to declarations. Edges of ``snapshot`` with ``origin == "declared"`` are added to
    ``declarations``. Deterministic: the same input in any order gives the same rows, counts and digest."""
    declared = list(declarations)
    if snapshot is not None:
        declared.extend(
            Declaration(
                source=edge.source,
                target=edge.target,
                kind=edge.kind,
                source_location=edge.source_location,
            )
            for edge in snapshot.edges
            if edge.origin == "declared"
        )

    def _declared(source: str, target: str, environment: str | None) -> bool:
        return any(
            d.source == source
            and d.target == target
            and (d.environment is None or d.environment == environment)
            for d in declared
        )

    by_id: dict[str, list[Deployment]] = {}
    for dep in deployments:
        by_id.setdefault(dep.deployment_id, []).append(dep)

    rows: list[JoinRow] = []
    observed_routes: set[tuple[str, str, str | None]] = set()
    for span in spans:
        at = _utc(span.event_time)
        caller = span.workload or span.source_service
        sources = _resolve_name(caller, at, aliases)
        targets = _resolve_name(span.target_service, at, aliases)
        target = targets[0] if len(targets) == 1 else span.target_service

        if span.deployment_id is not None:
            named = by_id.get(span.deployment_id, [])
            candidates = sorted({d.deployment_id for d in named})
            live = [d for d in named if _valid_at(d.valid_from, d.valid_to, at)]
        else:
            live = [
                d
                for d in deployments
                if d.logical_service in sources
                and (span.environment is None or d.environment == span.environment)
                and _valid_at(d.valid_from, d.valid_to, at)
            ]
            candidates = sorted({d.deployment_id for d in live})

        live_ids = sorted({d.deployment_id for d in live})
        classification: JoinClassification
        deployment_id: str | None = None
        environment: str | None
        if len(live_ids) == 1:
            dep = next(d for d in live if d.deployment_id == live_ids[0])
            deployment_id = dep.deployment_id
            source, environment = dep.logical_service, dep.environment
            is_declared = _declared(source, target, environment)
            classification = "resolved" if is_declared else "unmatched_declaration"
            candidates = live_ids
        else:
            source = sources[0] if len(sources) == 1 else caller
            envs = sorted({d.environment for d in live})
            environment = span.environment or (envs[0] if len(envs) == 1 else None)
            is_declared = _declared(source, target, environment)
            classification = "ambiguous" if len(live_ids) > 1 else "unresolved_identity"
        observed_routes.add((source, target, environment))
        rows.append(
            JoinRow(
                classification=classification,
                source=source,
                target=target,
                environment=environment,
                span_id=span.span_id,
                deployment_id=deployment_id,
                candidates=candidates,
                event_time=at,
                ingested_at=_utc(span.ingested_at),
                declared=is_declared,
                observed=True,
            )
        )

    seen_gaps: set[tuple[str, str, str | None]] = set()
    for decl in declared:
        route = (decl.source, decl.target, decl.environment)
        if route in seen_gaps:
            continue
        hit = any(
            src == decl.source
            and tgt == decl.target
            and (decl.environment is None or env == decl.environment)
            for src, tgt, env in observed_routes
        )
        if hit:
            continue
        seen_gaps.add(route)
        rows.append(
            JoinRow(
                classification="observation_gap",
                source=decl.source,
                target=decl.target,
                environment=decl.environment,
                declared=True,
                observed=None,
            )
        )

    rows.sort(key=_row_key)
    counts: dict[JoinClassification, int] = {c: 0 for c in get_args(JoinClassification)}
    for row in rows:
        counts[row.classification] += 1
    snapshot_id = snapshot.snapshot_id if snapshot is not None else None
    digest = canonical_sha256(
        {
            "schema": TOPOLOGY_JOIN_SCHEMA,
            "snapshot_id": snapshot_id,
            "rows": [r.model_dump(mode="json") for r in rows],
            "counts": counts,
        }
    )
    return TopologyJoin(snapshot_id=snapshot_id, rows=rows, counts=counts, report_sha256=digest)


__all__ = [
    "TOPOLOGY_JOIN_SCHEMA",
    "Alias",
    "Declaration",
    "Deployment",
    "JoinClassification",
    "JoinRow",
    "ObservationInput",
    "ObservationInputError",
    "ObservedSpan",
    "TopologyJoin",
    "join_observations",
    "load_observation_input",
]
