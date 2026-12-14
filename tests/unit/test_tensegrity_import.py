"""The Ananke importer (feature B): Dhrithi decision events into a Plexus trace, identity kept.

Every package-dependent test is marked ``tensegrity`` and skipped without ``dhrithi`` (a failure when
``ANANKE_REQUIRE_TENSEGRITY=1``). The parsing, missing-extra and ``AgentTrace.complete`` tests run with neither
package installed. All inputs are the synthetic guide fixtures or synthetic variants of them.
"""

from __future__ import annotations

import copy
import json
import os
import types
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.evals.models.trace import AgentTrace, SpanKind
from ananke.plexus.evals.traces.exporters import export_trace_to_json
from ananke.plexus.evals.traces.importers import load_trace_from_file
from ananke.plexus.evals.traces.normalize import normalize_trace
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    InvalidInputError,
    PackageError,
    PackageName,
)
from ananke.plexus.tensegrity.models import decision_span_id
from ananke.plexus.tensegrity.store import TensegrityStore
from ananke.plexus.tensegrity.trace_import import (
    DECISION_ATTRIBUTES,
    import_decisions,
    load_events,
)

GUIDE = Path(__file__).resolve().parents[1] / "fixtures" / "tensegrity" / "guide"
BUNDLE_SHA = "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"
DECISION_SHA = "62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f"

runner = CliRunner()


def _pkg(name: PackageName) -> types.ModuleType:
    """The package, or a skip when it is missing or disabled by ANANKE_TENSEGRITY_DISABLE (a failure when
    ANANKE_REQUIRE_TENSEGRITY=1)."""
    if os.environ.get("ANANKE_REQUIRE_TENSEGRITY") == "1":
        return _optional.require(name)
    if name in _optional.disabled_packages():
        pytest.skip(f"{name} is disabled by ANANKE_TENSEGRITY_DISABLE")
    return pytest.importorskip(name)


def _read(rel: str) -> Any:
    return json.loads((GUIDE / rel).read_text(encoding="utf-8"))


def _decision(**changes: Any) -> dict[str, Any]:
    event: dict[str, Any] = _read("wire/decision.json")
    event.update(changes)
    return event


def _store(tmp_path: Path) -> TensegrityStore:
    return TensegrityStore.for_project(tmp_path)


# ── AgentTrace.complete (no package needed) ─────────────────────────────────────────────────────


def test_agent_trace_complete_defaults_to_not_stated() -> None:
    trace = AgentTrace(trace_id="t", run_id="r", runtime="x")
    assert trace.complete is None


def test_normalize_trace_passes_complete_through() -> None:
    for value in (True, False, None):
        raw: dict[str, Any] = {"trace_id": "t", "run_id": "r", "spans": []}
        if value is not None:
            raw["complete"] = value
        assert normalize_trace(raw).complete is value


def test_fixture_traces_keep_their_complete_flag() -> None:
    assert AgentTrace.model_validate(_read("traces/recovered.json")).complete is True
    assert AgentTrace.model_validate(_read("traces/recovered-incomplete.json")).complete is False


# ── load_events (no package needed) ─────────────────────────────────────────────────────────────


def test_load_events_reads_array_object_and_json_lines(tmp_path: Path) -> None:
    event = _decision()
    one = tmp_path / "one.json"
    one.write_text(json.dumps(event), encoding="utf-8")
    many = tmp_path / "many.json"
    many.write_text(json.dumps([event, _decision(event_id="evt-005")]), encoding="utf-8")
    lines = tmp_path / "events.jsonl"
    lines.write_text(
        json.dumps(event) + "\n\n" + json.dumps(_decision(event_id="evt-005")) + "\n",
        encoding="utf-8",
    )
    assert load_events(one) == [event]
    assert [e["event_id"] for e in load_events(many)] == ["evt-004", "evt-005"]
    assert [e["event_id"] for e in load_events(lines)] == ["evt-004", "evt-005"]


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        (b"\xff\xfe{}", "UTF-8"),
        (b"not json", "JSON"),
        (b"42", "object"),
        (b"[1, 2]", "object"),
        (b'{"a": 1, "a": 2}', "duplicate key"),
        (b'{"a": NaN}', "NaN"),
        (b'{"a": 1}\n{"b": ', "line 2"),
    ],
)
def test_load_events_refuses_what_it_cannot_read(
    tmp_path: Path, content: bytes, fragment: str
) -> None:
    path = tmp_path / "bad.json"
    path.write_bytes(content)
    with pytest.raises(InvalidInputError) as info:
        load_events(path)
    assert fragment in info.value.message
    assert info.value.code == "INVALID_INPUT"


def test_load_events_refuses_an_absent_file(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError):
        load_events(tmp_path / "absent.json")


def test_import_without_dhrithi_raises_the_typed_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANANKE_TENSEGRITY_DISABLE", "dhrithi")
    with pytest.raises(ExtraNotInstalledError) as info:
        import_decisions([_decision()], bundle=None, store=_store(tmp_path), run_id="run-1")
    assert info.value.extra == "dhrithi"
    assert not (tmp_path / ".ananke").exists()


# ── import_decisions (dhrithi) ──────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_accepted_duplicate_and_conflict_are_surfaced_verbatim(tmp_path: Path) -> None:
    _pkg("dhrithi")
    conflicting = _decision(action_id="action-099")
    result = import_decisions(
        [_decision(), _decision(), conflicting], bundle=None, store=_store(tmp_path), run_id="run-1"
    )
    assert [d.status for d in result.decisions] == ["accepted", "duplicate", "conflict"]
    accepted, duplicate, conflict = result.decisions
    assert accepted.sequence == duplicate.sequence == conflict.sequence == 1
    assert accepted.payload_sha256 == accepted.delivered_sha256 == DECISION_SHA
    assert duplicate.delivered_sha256 == DECISION_SHA
    assert conflict.payload_sha256 == DECISION_SHA
    assert conflict.delivered_sha256 != DECISION_SHA
    assert conflict.conflict is not None
    assert conflict.conflict.original_sha256 == DECISION_SHA
    assert conflict.conflict.conflicting_sha256 == conflict.delivered_sha256
    span_id = decision_span_id("fixture-runtime", "evt-004")
    assert accepted.span_id == duplicate.span_id == span_id
    assert conflict.span_id is None
    assert [s.span_id for s in result.trace.spans] == [span_id]
    assert (result.count("accepted"), result.count("duplicate"), result.count("conflict")) == (
        1,
        1,
        1,
    )
    assert [loss.code for loss in result.losses] == ["conflict_not_imported"]
    assert result.losses[0].event_id == "evt-004"
    assert accepted.deployment_scope == "*"
    assert result.store_path == ".ananke/tensegrity/dhrithi/evidence.sqlite"
    assert (tmp_path / result.store_path).is_file()


@pytest.mark.tensegrity
def test_redelivery_in_a_later_import_keeps_the_original_sequence(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = _store(tmp_path)
    first = import_decisions([_decision()], bundle=None, store=store, run_id="run-1")
    second = import_decisions([_decision()], bundle=None, store=store, run_id="run-2")
    assert first.decisions[0].status == "accepted"
    assert second.decisions[0].status == "duplicate"
    assert second.decisions[0].sequence == first.decisions[0].sequence
    span = second.trace.spans[0]
    assert span.attributes["dhrithi.import_status"] == "duplicate"


@pytest.mark.tensegrity
def test_span_keeps_the_originating_dhrithi_identity(tmp_path: Path) -> None:
    _pkg("dhrithi")
    event = _decision()
    result = import_decisions(
        [event], bundle=None, store=_store(tmp_path), run_id="run-1", write_trace=False
    )
    (span,) = result.trace.spans
    assert span.kind == SpanKind.POLICY
    assert span.span_id == "dhrithi:fixture-runtime:evt-004"
    assert span.name == "retrieval-attempt-ceiling"
    assert span.started_at.isoformat() == "2026-01-01T00:00:09+00:00"
    assert set(DECISION_ATTRIBUTES) <= set(span.attributes)
    assert {k: span.attributes[k] for k in DECISION_ATTRIBUTES} == {
        "dhrithi.schema": "dhrithi.decision/1",
        "dhrithi.producer": "fixture-runtime",
        "dhrithi.event_id": "evt-004",
        "dhrithi.deployment_id": "guide-canary-01",
        "dhrithi.release_id": "guide-r7",
        "dhrithi.bundle_sha256": BUNDLE_SHA,
        "dhrithi.rule_id": "retrieval-attempt-ceiling",
        "dhrithi.action": "reject_before_dispatch",
        "dhrithi.payload_sha256": DECISION_SHA,
        "dhrithi.import_status": "accepted",
        "dhrithi.sequence": 1,
    }
    # every other decision field is carried verbatim, so the event can be read back from the span
    for field, value in event.items():
        assert span.attributes[f"dhrithi.{field}"] == value
    assert result.trace.trace_id == result.trace.run_id == "run-1"
    assert result.trace.runtime == "dhrithi"
    assert result.trace.policy_hash == BUNDLE_SHA
    assert result.policy_hash == BUNDLE_SHA
    assert result.losses == []
    assert result.trace_path is None


@pytest.mark.tensegrity
def test_identity_survives_export_and_reload(tmp_path: Path) -> None:
    _pkg("dhrithi")
    result = import_decisions(
        [_decision(), _decision(event_id="evt-005")],
        bundle=None,
        store=_store(tmp_path),
        run_id="run-1",
        complete=False,
    )
    assert result.trace_path == ".ananke/traces/run-1.json"
    written = tmp_path / result.trace_path
    reloaded = load_trace_from_file(written)
    assert reloaded == result.trace
    exported = export_trace_to_json(result.trace, tmp_path / "copy.json")
    again = load_trace_from_file(exported)
    assert again == result.trace
    assert again.complete is False
    assert again.policy_hash == BUNDLE_SHA
    for span in again.spans:
        assert span.attributes["dhrithi.payload_sha256"] in {
            d.payload_sha256 for d in result.decisions
        }
    assert AgentTrace.model_validate_json(written.read_text(encoding="utf-8")) == result.trace


@pytest.mark.tensegrity
def test_mixed_bundles_leave_policy_hash_empty_and_record_a_loss(tmp_path: Path) -> None:
    _pkg("dhrithi")
    other = "a" * 64
    result = import_decisions(
        [_decision(), _decision(event_id="evt-005", bundle_sha256=other)],
        bundle=None,
        store=_store(tmp_path),
        run_id="run-1",
    )
    assert [d.status for d in result.decisions] == ["accepted", "accepted"]
    assert result.policy_hash is None
    assert result.trace.policy_hash is None
    (loss,) = [loss for loss in result.losses if loss.code == "mixed_bundles"]
    assert loss.field == "bundle_sha256"
    assert BUNDLE_SHA in loss.detail and other in loss.detail


@pytest.mark.tensegrity
def test_a_bundle_makes_each_event_join_it(tmp_path: Path) -> None:
    dhrithi = _pkg("dhrithi")
    bundle = dhrithi.compile_contract(_read("dhrithi/requirements.json"), "guide-r7").bundle
    result = import_decisions(
        [_decision(), _decision(event_id="evt-005", bundle_sha256="b" * 64)],
        bundle=bundle,
        store=_store(tmp_path),
        run_id="run-1",
    )
    assert result.bundle_sha256 == BUNDLE_SHA
    assert [d.event_id for d in result.decisions] == ["evt-004"]
    (rejected,) = result.rejected
    assert (rejected.index, rejected.code, rejected.event_id) == (
        1,
        "bundle_join_failed",
        "evt-005",
    )
    assert [loss.code for loss in result.losses] == ["rejected_event"]


@pytest.mark.tensegrity
@pytest.mark.parametrize(
    ("delivery", "code"),
    [
        ({"schema": "dhrithi.decision/1"}, "missing_field"),
        ({**_decision(), "event_id": "evt-009", "current": 1.5}, "float_not_allowed"),
        ({**_decision(), "schema": "dhrithi.decision/2"}, "unsupported_major"),
        (b"\xff\xfe not utf-8", "invalid_json"),
        ("not json", "invalid_json"),
    ],
)
def test_a_refused_delivery_is_rejected_with_the_dhrithi_code(
    tmp_path: Path, delivery: Any, code: str
) -> None:
    _pkg("dhrithi")
    result = import_decisions(
        [delivery, _decision()], bundle=None, store=_store(tmp_path), run_id="run-1"
    )
    (rejected,) = result.rejected
    assert (rejected.index, rejected.code) == (0, code)
    assert rejected.message
    assert [d.status for d in result.decisions] == ["accepted"]
    assert [loss.code for loss in result.losses] == ["rejected_event"]
    assert len(result.trace.spans) == 1


@pytest.mark.tensegrity
def test_a_pinned_store_refuses_another_deployment(tmp_path: Path) -> None:
    _pkg("dhrithi")
    result = import_decisions(
        [_decision()],
        bundle=None,
        store=_store(tmp_path),
        run_id="run-1",
        tenant="pinned",
        deployment_id="guide-canary-02",
    )
    assert result.deployment_id == "guide-canary-02"
    assert [r.code for r in result.rejected] == ["out_of_scope"]
    assert result.trace.spans == []


@pytest.mark.tensegrity
def test_a_store_scope_mode_mismatch_is_a_package_error(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = _store(tmp_path)
    import_decisions([_decision()], bundle=None, store=store, run_id="run-1")
    with pytest.raises(PackageError) as info:
        import_decisions(
            [_decision()],
            bundle=None,
            store=store,
            run_id="run-2",
            deployment_id="guide-canary-01",
        )
    assert info.value.package == "dhrithi"
    assert info.value.code == "store_scope_mode_mismatch"


@pytest.mark.tensegrity
def test_an_unsafe_run_id_is_refused_before_anything_is_recorded(tmp_path: Path) -> None:
    _pkg("dhrithi")
    with pytest.raises(InvalidInputError):
        import_decisions([_decision()], bundle=None, store=_store(tmp_path), run_id="../escape")
    assert not (tmp_path / ".ananke" / "tensegrity" / "dhrithi").exists()


@pytest.mark.tensegrity
def test_an_invalid_bundle_is_a_package_error(tmp_path: Path) -> None:
    _pkg("dhrithi")
    with pytest.raises(PackageError) as info:
        import_decisions(
            [_decision()],
            bundle={"schema": "dhrithi.contract/1"},
            store=_store(tmp_path),
            run_id="r",
        )
    assert info.value.package == "dhrithi"


@pytest.mark.tensegrity
def test_import_never_routes_through_normalize_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pkg("dhrithi")

    def boom(*_: Any, **__: Any) -> AgentTrace:
        raise AssertionError("normalize_trace must not be used by the importer")

    monkeypatch.setattr("ananke.plexus.evals.traces.normalize.normalize_trace", boom)
    result = import_decisions(
        [_decision()], bundle=None, store=_store(tmp_path), run_id="run-1", write_trace=False
    )
    assert len(result.trace.spans) == 1


@pytest.mark.tensegrity
def test_trace_id_and_complete_are_the_callers(tmp_path: Path) -> None:
    _pkg("dhrithi")
    result = import_decisions(
        [_decision()],
        bundle=None,
        store=_store(tmp_path),
        run_id="run-1",
        trace_id="trace-7",
        complete=True,
        write_trace=False,
    )
    assert (result.trace.trace_id, result.trace.run_id, result.trace.complete) == (
        "trace-7",
        "run-1",
        True,
    )


@pytest.mark.tensegrity
def test_accepted_payloads_are_kept_in_the_object_store(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = _store(tmp_path)
    import_decisions([_decision()], bundle=None, store=store, run_id="run-1", write_trace=False)
    assert store.get_object(DECISION_SHA) == _decision()


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_cli_import_decisions_reports_and_exits_by_outcome(tmp_path: Path) -> None:
    _pkg("dhrithi")
    events = tmp_path / "events.jsonl"
    events.write_text(json.dumps(_decision()) + "\n", encoding="utf-8")
    ok = runner.invoke(
        app,
        [
            "tensegrity",
            "import-decisions",
            "--events",
            str(events),
            "--run-id",
            "run-1",
            "--project",
            str(tmp_path),
            "--json",
        ],
    )
    assert ok.exit_code == 0, ok.output
    data = json.loads(ok.output)
    assert data["schema"] == "ananke.tensegrity.decision-import/1"
    assert data["decisions"][0]["status"] == "accepted"
    assert (tmp_path / ".ananke" / "traces" / "run-1.json").is_file()

    conflicting = copy.deepcopy(_decision(action_id="action-099"))
    events.write_text(json.dumps(conflicting) + "\n", encoding="utf-8")
    bad = runner.invoke(
        app,
        [
            "tensegrity",
            "import-decisions",
            "--events",
            str(events),
            "--run-id",
            "run-2",
            "--project",
            str(tmp_path),
        ],
    )
    assert bad.exit_code == 1, bad.output


@pytest.mark.tensegrity
def test_cli_import_decisions_refuses_a_non_utf8_file(tmp_path: Path) -> None:
    _pkg("dhrithi")
    events = tmp_path / "events.json"
    events.write_bytes(b"\xff\xfe\x00")
    result = runner.invoke(
        app,
        [
            "tensegrity",
            "import-decisions",
            "--events",
            str(events),
            "--run-id",
            "run-1",
            "--project",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 2
    assert "INVALID_INPUT" in result.output


# ── importing into an existing run merges ───────────────────────────────────────────────────────


def _trace_file(tmp_path: Path, run_id: str = "run-1") -> Path:
    return tmp_path / ".ananke" / "traces" / f"{run_id}.json"


@pytest.mark.tensegrity
def test_event_redelivery_and_changed_copy_into_one_run_keep_one_span(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = _store(tmp_path)
    first = import_decisions([_decision()], bundle=None, store=store, run_id="run-1")
    second = import_decisions([_decision()], bundle=None, store=store, run_id="run-1")
    third = import_decisions(
        [_decision(action_id="action-099")], bundle=None, store=store, run_id="run-1"
    )
    assert [d.status for d in (first.decisions + second.decisions + third.decisions)] == [
        "accepted",
        "duplicate",
        "conflict",
    ]
    assert second.decisions[0].span_id == decision_span_id("fixture-runtime", "evt-004")
    assert third.decisions[0].span_id is None
    assert [loss.code for loss in third.losses] == ["conflict_not_imported"]
    assert first.losses == second.losses == []
    trace = AgentTrace.model_validate_json(_trace_file(tmp_path).read_text(encoding="utf-8"))
    assert len(trace.spans) == 1
    (span,) = trace.spans
    assert span.attributes["dhrithi.import_status"] == "accepted"  # the conflict never alters it
    assert span.attributes["dhrithi.action_id"] == "action-004"
    assert third.trace == trace and third.policy_hash == BUNDLE_SHA


@pytest.mark.tensegrity
def test_two_events_in_two_calls_give_two_spans_in_event_order(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = _store(tmp_path)
    import_decisions([_decision()], bundle=None, store=store, run_id="run-1")
    second = import_decisions(
        [_decision(event_id="evt-005")], bundle=None, store=store, run_id="run-1"
    )
    assert [s.span_id for s in second.trace.spans] == [
        "dhrithi:fixture-runtime:evt-004",
        "dhrithi:fixture-runtime:evt-005",
    ]
    assert load_trace_from_file(_trace_file(tmp_path)) == second.trace


@pytest.mark.tensegrity
def test_mixed_bundles_are_judged_over_the_merged_trace(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = _store(tmp_path)
    import_decisions([_decision()], bundle=None, store=store, run_id="run-1")
    second = import_decisions(
        [_decision(event_id="evt-005", bundle_sha256="a" * 64)],
        bundle=None,
        store=store,
        run_id="run-1",
    )
    assert second.policy_hash is None and second.trace.policy_hash is None
    assert [loss.code for loss in second.losses] == ["mixed_bundles"]


@pytest.mark.tensegrity
def test_identical_reimport_leaves_the_trace_bytes_unchanged(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = _store(tmp_path)
    events = [_decision(), _decision(event_id="evt-005")]
    import_decisions(events, bundle=None, store=store, run_id="run-1", complete=True)
    before = _trace_file(tmp_path).read_bytes()
    again = import_decisions(events, bundle=None, store=store, run_id="run-1")
    assert [d.status for d in again.decisions] == ["duplicate", "duplicate"]
    assert again.losses == [] and again.rejected == []
    assert again.trace.complete is True  # not stated this time: the run's flag is kept
    assert _trace_file(tmp_path).read_bytes() == before


@pytest.mark.tensegrity
@pytest.mark.parametrize(
    "content",
    [
        b"{not json",
        json.dumps(
            AgentTrace(trace_id="run-1", run_id="run-1", runtime="langgraph").model_dump(
                mode="json"
            )
        ).encode(),
        json.dumps(
            AgentTrace.model_validate(
                _read("traces/recovered.json") | {"runtime": "dhrithi", "run_id": "run-1"}
            ).model_dump(mode="json")
        ).encode(),
    ],
)
def test_a_foreign_trace_at_the_run_id_is_refused_and_left_untouched(
    tmp_path: Path, content: bytes
) -> None:
    _pkg("dhrithi")
    path = _trace_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    with pytest.raises(InvalidInputError):
        import_decisions([_decision()], bundle=None, store=_store(tmp_path), run_id="run-1")
    assert path.read_bytes() == content
    assert not (tmp_path / ".ananke" / "tensegrity" / "dhrithi").exists()
