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

Needs neither package. Owner: **WP-C**. Bodies raise ``NotImplementedError("WP-C")`` until WP-C lands; models and
signatures are frozen.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from ananke.plexus.graph.models import GraphSnapshot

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


def load_observation_input(path: Path) -> ObservationInput:
    """Read an observation input file (JSON or YAML). Raises ``ValueError`` naming the path for an invalid file."""
    raise NotImplementedError("WP-C: graph.observed.load_observation_input")


def join_observations(
    snapshot: GraphSnapshot | None,
    deployments: Sequence[Deployment],
    spans: Sequence[ObservedSpan],
    declarations: Sequence[Declaration],
    aliases: Sequence[Alias] = (),
) -> TopologyJoin:
    """Join observations to declarations. Edges of ``snapshot`` with ``origin == "declared"`` are added to
    ``declarations``. Deterministic: the same input in any order gives the same rows, counts and digest."""
    raise NotImplementedError("WP-C: graph.observed.join_observations")


__all__ = [
    "TOPOLOGY_JOIN_SCHEMA",
    "Alias",
    "Declaration",
    "Deployment",
    "JoinClassification",
    "JoinRow",
    "ObservationInput",
    "ObservedSpan",
    "TopologyJoin",
    "join_observations",
    "load_observation_input",
]
