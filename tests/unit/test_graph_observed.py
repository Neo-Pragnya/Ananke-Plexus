"""Observed-topology join (INT-GRAPH-AC01..03): deployments with half-open validity, spans with event and ingest
time, aliases and declarations joined into classified rows. Needs neither optional package."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.graph.models import GraphEdge, GraphSnapshot
from ananke.plexus.graph.observed import (
    TOPOLOGY_JOIN_SCHEMA,
    Alias,
    Declaration,
    Deployment,
    ObservationInput,
    ObservedSpan,
    TopologyJoin,
    join_observations,
    load_observation_input,
)


def _t(hhmmss: str) -> datetime:
    h, m, s = (int(x) for x in hhmmss.split(":"))
    return datetime(2026, 12, 1, h, m, s, tzinfo=UTC)


# Rollout at 12:05 UTC: deployment A serves [11:00, 12:05), B serves [12:05, ...).
DEP_A = Deployment(
    deployment_id="guide-A",
    logical_service="guide",
    environment="production",
    revision="r6",
    valid_from=_t("11:00:00"),
    valid_to=_t("12:05:00"),
)
DEP_B = Deployment(
    deployment_id="guide-B",
    logical_service="guide",
    environment="production",
    revision="r7",
    valid_from=_t("12:05:00"),
)
DECLARED = Declaration(source="guide", target="primary", environment="production")


def _join(**kw: object) -> TopologyJoin:
    data = ObservationInput.model_validate(kw)
    return join_observations(None, data.deployments, data.spans, data.declarations, data.aliases)


def _rows_for(report: TopologyJoin, span_id: str) -> list[object]:
    return [r for r in report.rows if r.span_id == span_id]


# ── acceptance ──────────────────────────────────────────────────────────────────────────────────


def test_int_graph_ac01_late_span_attaches_to_its_own_deployment() -> None:
    late = ObservedSpan(
        span_id="s-late",
        source_service="guide",
        target_service="primary",
        event_time=_t("12:04:58"),
        ingested_at=_t("12:06:00"),
        deployment_id="guide-A",
        environment="production",
    )
    report = join_observations(None, [DEP_A, DEP_B], [late], [DECLARED])
    (row,) = [r for r in report.rows if r.span_id == "s-late"]
    assert row.classification == "resolved"
    assert row.deployment_id == "guide-A"
    assert row.candidates == ["guide-A"]
    assert row.event_time == _t("12:04:58")
    assert row.ingested_at == _t("12:06:00")
    assert row.declared is True and row.observed is True
    # The same span without its deployment id still attaches by event time, not by ingest time.
    anonymous = late.model_copy(update={"deployment_id": None, "span_id": "s-late-anon"})
    report = join_observations(None, [DEP_A, DEP_B], [anonymous], [DECLARED])
    (row,) = [r for r in report.rows if r.span_id == "s-late-anon"]
    assert (row.classification, row.deployment_id) == ("resolved", "guide-A")


def test_int_graph_ac02_rolling_update_without_deployment_id_is_ambiguous() -> None:
    # During a rolling update both deployments are live at 12:05:30.
    old = DEP_A.model_copy(update={"valid_to": _t("12:06:00")})
    span = ObservedSpan(
        span_id="s-roll",
        source_service="guide",
        target_service="primary",
        event_time=_t("12:05:30"),
        ingested_at=_t("12:05:31"),
        environment="production",
    )
    report = join_observations(None, [old, DEP_B], [span], [DECLARED])
    (row,) = _rows_for(report, "s-roll")
    assert row.classification == "ambiguous"
    assert row.candidates == ["guide-A", "guide-B"]
    assert row.deployment_id is None
    assert report.counts["ambiguous"] == 1
    # The declared route was still observed (the ambiguity is about which deployment, not whether).
    assert report.counts["observation_gap"] == 0


def test_int_graph_ac03_observed_route_without_declaration_is_kept_and_counted() -> None:
    declared = ObservedSpan(
        span_id="s-1",
        source_service="guide",
        target_service="primary",
        event_time=_t("12:10:00"),
        ingested_at=_t("12:10:01"),
        deployment_id="guide-B",
    )
    undeclared = ObservedSpan(
        span_id="s-2",
        source_service="guide",
        target_service="mirror",
        event_time=_t("12:10:02"),
        ingested_at=_t("12:10:03"),
        deployment_id="guide-B",
    )
    report = join_observations(None, [DEP_A, DEP_B], [declared, undeclared], [DECLARED])
    (row,) = _rows_for(report, "s-2")
    assert row.classification == "unmatched_declaration"
    assert (row.source, row.target) == ("guide", "mirror")
    assert row.declared is False and row.observed is True
    assert row.deployment_id == "guide-B"
    assert report.counts["unmatched_declaration"] == 1
    assert len(report.rows) == 2  # nothing dropped by the join


# ── further properties from the packet ──────────────────────────────────────────────────────────


def _fixture() -> ObservationInput:
    """Two environments sharing a display name, a renamed service, a rolling update, a gap and an unmatched
    route (synthetic)."""
    return ObservationInput(
        deployments=[
            DEP_A,
            DEP_B,
            Deployment(
                deployment_id="search-stg",
                logical_service="search",
                environment="staging",
                revision="r7",
                valid_from=_t("00:00:00"),
            ),
            Deployment(
                deployment_id="search-prd",
                logical_service="search",
                environment="production",
                revision="r6",
                valid_from=_t("00:00:00"),
            ),
        ],
        aliases=[Alias(alias="finder", logical_service="search", valid_from=_t("13:00:00"))],
        declarations=[
            DECLARED,
            Declaration(source="search", target="index", environment="staging"),
            Declaration(source="guide", target="audit", environment="production"),
        ],
        spans=[
            ObservedSpan(
                span_id="p1",
                source_service="guide",
                target_service="primary",
                event_time=_t("12:04:58"),
                ingested_at=_t("12:06:00"),
                deployment_id="guide-A",
            ),
            ObservedSpan(
                span_id="p2",
                source_service="search",
                target_service="index",
                event_time=_t("12:30:00"),
                ingested_at=_t("12:30:00"),
                environment="production",
            ),
            ObservedSpan(
                span_id="p3",
                source_service="finder",
                target_service="index",
                event_time=_t("12:00:00"),
                ingested_at=_t("12:00:01"),
                environment="staging",
            ),
            ObservedSpan(
                span_id="p4",
                source_service="finder",
                target_service="index",
                event_time=_t("13:30:00"),
                ingested_at=_t("13:30:01"),
                environment="staging",
            ),
            ObservedSpan(
                span_id="p5",
                source_service="guide",
                target_service="mirror",
                event_time=_t("12:10:00"),
                ingested_at=_t("12:10:00"),
                deployment_id="guide-B",
            ),
        ],
    )


def test_join_is_identical_under_reordered_input() -> None:
    data = _fixture()
    first = join_observations(None, data.deployments, data.spans, data.declarations, data.aliases)
    rng = random.Random(7)
    for _ in range(5):
        d, s, c, a = (
            list(x) for x in (data.deployments, data.spans, data.declarations, data.aliases)
        )
        for seq in (d, s, c, a):
            rng.shuffle(seq)
        again = join_observations(None, d, s, c, a)
        assert again.report_sha256 == first.report_sha256
        assert again.counts == first.counts
        assert again.rows == first.rows


def test_counts_have_every_classification_and_sum_to_rows() -> None:
    data = _fixture()
    report = join_observations(None, data.deployments, data.spans, data.declarations, data.aliases)
    assert set(report.counts) == {
        "resolved",
        "ambiguous",
        "unmatched_declaration",
        "observation_gap",
        "unresolved_identity",
    }
    assert sum(report.counts.values()) == len(report.rows)
    assert report.schema_ == TOPOLOGY_JOIN_SCHEMA
    assert report.model_dump(mode="json")["schema"] == TOPOLOGY_JOIN_SCHEMA
    assert len(report.report_sha256) == 64


def test_staging_and_production_sharing_a_name_do_not_merge() -> None:
    data = _fixture()
    report = join_observations(None, data.deployments, data.spans, data.declarations, data.aliases)
    (p2,) = _rows_for(report, "p2")
    # The production span resolves to the production deployment only, not to both "search" deployments ...
    assert p2.candidates == ["search-prd"]
    assert p2.environment == "production"
    # ... and does not satisfy the staging declaration: it is an undeclared production route.
    assert p2.classification == "unmatched_declaration"


def test_rename_by_alias_does_not_rewrite_an_earlier_join() -> None:
    data = _fixture()
    with_alias = join_observations(
        None, data.deployments, data.spans, data.declarations, data.aliases
    )
    without = join_observations(None, data.deployments, data.spans, data.declarations, [])
    (early_a,) = _rows_for(with_alias, "p3")
    (early_b,) = _rows_for(without, "p3")
    assert early_a == early_b  # the alias starts at 13:00; a 12:00 span is not rewritten
    assert early_a.classification == "unresolved_identity"
    (late,) = _rows_for(with_alias, "p4")
    assert (late.classification, late.deployment_id, late.source) == (
        "resolved",
        "search-stg",
        "search",
    )


def test_declared_route_without_span_is_unknown_never_absent() -> None:
    data = _fixture()
    report = join_observations(None, data.deployments, data.spans, data.declarations, data.aliases)
    gaps = [r for r in report.rows if r.classification == "observation_gap"]
    assert [(g.source, g.target, g.environment) for g in gaps] == [("guide", "audit", "production")]
    (gap,) = gaps
    assert gap.observed is None and gap.declared is True
    assert gap.span_id is None and gap.event_time is None
    assert report.model_dump(mode="json")["rows"][report.rows.index(gap)]["observed"] is None


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ("11:00:00", "guide-A"),  # exactly valid_from of A: A owns it
        ("12:04:59", "guide-A"),
        ("12:05:00", "guide-B"),  # exactly valid_to of A = valid_from of B: B owns it (half-open)
    ],
)
def test_half_open_validity_boundaries(event: str, expected: str) -> None:
    span = ObservedSpan(
        span_id="b",
        source_service="guide",
        target_service="primary",
        event_time=_t(event),
        ingested_at=_t("12:30:00"),
    )
    report = join_observations(None, [DEP_A, DEP_B], [span], [DECLARED])
    (row,) = _rows_for(report, "b")
    assert (row.classification, row.deployment_id, row.candidates) == (
        "resolved",
        expected,
        [expected],
    )


def test_before_first_deployment_or_after_last_is_unresolved() -> None:
    ended = DEP_B.model_copy(update={"valid_to": _t("13:00:00")})
    early = ObservedSpan(
        span_id="e",
        source_service="guide",
        target_service="primary",
        event_time=_t("10:59:59"),
        ingested_at=_t("11:00:00"),
    )
    after = early.model_copy(update={"span_id": "f", "event_time": _t("13:00:00")})
    report = join_observations(None, [DEP_A, ended], [early, after], [DECLARED])
    assert {r.span_id: r.classification for r in report.rows if r.span_id} == {
        "e": "unresolved_identity",
        "f": "unresolved_identity",
    }


def test_deployment_id_outside_its_validity_is_unresolved_with_the_candidate() -> None:
    span = ObservedSpan(
        span_id="x",
        source_service="guide",
        target_service="primary",
        event_time=_t("12:10:00"),
        ingested_at=_t("12:10:00"),
        deployment_id="guide-A",  # A stopped serving at 12:05
    )
    report = join_observations(None, [DEP_A, DEP_B], [span], [DECLARED])
    (row,) = _rows_for(report, "x")
    assert row.classification == "unresolved_identity"
    assert row.candidates == ["guide-A"]
    assert row.deployment_id is None


def test_unknown_deployment_id_is_unresolved() -> None:
    span = ObservedSpan(
        span_id="u",
        source_service="guide",
        target_service="primary",
        event_time=_t("12:10:00"),
        ingested_at=_t("12:10:00"),
        deployment_id="guide-Z",
    )
    (row,) = _rows_for(join_observations(None, [DEP_A, DEP_B], [span], [DECLARED]), "u")
    assert (row.classification, row.candidates) == ("unresolved_identity", [])


def test_snapshot_declared_edges_count_as_declarations() -> None:
    snapshot = GraphSnapshot(
        snapshot_id="snap-1",
        edges=[
            GraphEdge(source="guide", target="mirror", kind="calls", origin="declared"),
            GraphEdge(source="guide", target="cache", kind="calls", origin="extracted"),
        ],
    )
    span = ObservedSpan(
        span_id="m",
        source_service="guide",
        target_service="mirror",
        event_time=_t("12:10:00"),
        ingested_at=_t("12:10:00"),
        deployment_id="guide-B",
    )
    report = join_observations(snapshot, [DEP_A, DEP_B], [span], [])
    assert report.snapshot_id == "snap-1"
    (row,) = _rows_for(report, "m")
    assert row.classification == "resolved" and row.declared is True
    # The extracted edge is not a declaration, so it produces no gap row.
    assert report.counts["observation_gap"] == 0


def test_naive_timestamps_are_read_as_utc() -> None:
    span = ObservedSpan(
        span_id="n",
        source_service="guide",
        target_service="primary",
        event_time=datetime(2026, 12, 1, 12, 4, 58),  # naive on purpose
        ingested_at=datetime(2026, 12, 1, 12, 6, 0),
    )
    (row,) = _rows_for(join_observations(None, [DEP_A, DEP_B], [span], [DECLARED]), "n")
    assert row.deployment_id == "guide-A"
    assert row.event_time == _t("12:04:58")


# ── input file and CLI ──────────────────────────────────────────────────────────────────────────


def _write_fixture(tmp_path: Path, suffix: str = ".json") -> Path:
    payload = _fixture().model_dump(mode="json")
    path = tmp_path / f"observed{suffix}"
    if suffix == ".json":
        path.write_text(json.dumps(payload), encoding="utf-8")
    else:
        import yaml

        path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


@pytest.mark.parametrize("suffix", [".json", ".yaml"])
def test_load_observation_input_reads_json_and_yaml(tmp_path: Path, suffix: str) -> None:
    loaded = load_observation_input(_write_fixture(tmp_path, suffix))
    assert loaded == _fixture()


@pytest.mark.parametrize(
    "content", ["not json {", "[1, 2]", '{"spans": [{"span_id": "x"}]}', '{"unknown": []}']
)
def test_load_observation_input_rejects_invalid_files(tmp_path: Path, content: str) -> None:
    path = tmp_path / "bad.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.json"):
        load_observation_input(path)


def test_load_observation_input_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"missing\.json"):
        load_observation_input(tmp_path / "missing.json")


def test_cli_graph_observed_json_and_output(tmp_path: Path) -> None:
    path = _write_fixture(tmp_path)
    runner = CliRunner()
    result = runner.invoke(app, ["graph", "observed", "--input", str(path), "--json"])
    assert result.exit_code == 0, result.output
    report = TopologyJoin.model_validate_json(result.stdout)
    assert report.counts["unmatched_declaration"] == 2
    out = tmp_path / "out" / "join.json"
    result = runner.invoke(app, ["graph", "observed", "--input", str(path), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert TopologyJoin.model_validate_json(out.read_text()).report_sha256 == report.report_sha256


def test_cli_graph_observed_invalid_input_exits_2(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("[]", encoding="utf-8")
    result = CliRunner().invoke(app, ["graph", "observed", "--input", str(path)])
    assert result.exit_code == 2
    assert "INVALID_INPUT" in result.stderr
