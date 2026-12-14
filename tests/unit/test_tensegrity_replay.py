"""Paired replay (feature E): one case input, a baseline and a fixed build, both results side by side.

The case digest and the domain-oracle verdicts come from WP-A's ``sanitize_case`` and evaluators; until WP-A lands
they are supplied from ``expected.json`` (real dhrithi 0.1.1 output) through fakes with the frozen signatures. The
forecasts are real samya 0.1.1 calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tensegrity_record_support import (
    FakeStore,
    candidate,
    expected,
    install_wp_a_fakes,
    pkg,
    read,
    trace,
)

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity import samya_adapter as sa
from ananke.plexus.tensegrity.replay import paired_replay

pytestmark = pytest.mark.tensegrity


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    install_wp_a_fakes(monkeypatch)


def _events(name: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = read(f"lab/cases/{name}.json")["events"]
    return events


def test_int_adlc_ac04_replay_keeps_one_case_input_and_both_results(tmp_path: Path) -> None:
    """INT-ADLC-AC04: the baseline (serves r6) and the fix (serves r7) replayed against the stale regression."""
    pkg("dhrithi")
    result = paired_replay(
        candidate("stale"),
        trace("stale"),
        trace("recovered"),
        baseline_events=_events("stale"),
        fixed_events=_events("recovered"),
        store=FakeStore(tmp_path),  # type: ignore[arg-type]
    )
    case_sha = expected()["cases"]["stale"]["case_input_sha256"]
    assert result.schema_ == "ananke.tensegrity.paired-replay/1"
    assert (result.case_id, result.case_input_sha256) == ("stale", case_sha)
    assert result.baseline.outcome.case_input_sha256 == case_sha
    assert result.fixed.outcome.case_input_sha256 == case_sha
    assert result.baseline.label == "baseline" and result.fixed.label == "fixed"
    assert result.baseline.trace_sha256 == m.trace_sha256(trace("stale"))
    assert result.fixed.trace_sha256 == m.trace_sha256(trace("recovered"))
    assert result.baseline.trace_sha256 != result.fixed.trace_sha256
    base = {mv.metric_id: mv for mv in result.baseline.outcome.metrics}
    fixed = {mv.metric_id: mv for mv in result.fixed.outcome.metrics}
    assert (result.baseline.outcome.status, result.fixed.outcome.status) == ("fail", "pass")
    assert "stale_revision" in base["outcome.domain_oracle"].reasons
    assert fixed["outcome.domain_oracle"].status == "pass"
    assert result.baseline.forecast is None and result.forecast_comparison is None


def test_int_adlc_ac02_contract_only_change_keeps_capacity_and_changes_eligible_allocation(
    tmp_path: Path,
) -> None:
    """INT-ADLC-AC02: the fix rejects r6 (mask closed); the physical inputs stay fixed."""
    pkg("samya")
    pkg("dhrithi")
    store = FakeStore(tmp_path)
    result = paired_replay(
        candidate("stale"),
        trace("stale"),
        trace("recovered"),
        model=read("samya/model.json"),
        baseline_scenario=read("samya/scenario-r7.json"),
        fixed_scenario=read("samya/scenario-r6.json"),
        store=store,  # type: ignore[arg-type]
    )
    before, after = result.baseline.forecast, result.fixed.forecast
    assert before is not None and after is not None
    # the physical capacity estimate is identical: one model, the same digest
    assert (
        before.model_sha256 == after.model_sha256 == expected()["forecasts"]["r7"]["model_sha256"]
    )
    assert (before.route_mask, after.route_mask) == ({"mirror": True}, {"mirror": False})
    # the eligible allocation changes: 15 recovered before, 0 after
    assert (before.recovered, before.unmet) == (15, 15)
    assert (after.recovered, after.unmet, after.decided_by) == (0, 30, "ineligible")
    c = result.forecast_comparison
    assert c is not None and c.same_model and not c.same_scenario and c.same_solver
    assert c.changed == ["recovered", "unmet", "limiting"]
    assert c.deltas == {"recovered": -15, "unmet": 15}
    assert (c.baseline_sha256, c.candidate_sha256) == (before.result_sha256, after.result_sha256)
    # both sealed results are kept by digest and verify through samya
    for v in (before, after):
        assert v.seal_verified is True and store.get_object(v.result_sha256 or "") is not None


def test_int_adlc_ac02_per_route_spare_capacity_is_identical_across_a_contract_only_change() -> (
    None
):
    """INT-ADLC-AC02, per route: samya reports each route's spare capacity when several routes are eligible.

    Synthetic two-route variant of the guide model (a cache beside the mirror); samya 0.1.1 computes every number.
    """
    pkg("samya")
    model = {
        "schema": "samya.capacity-model/1",
        "model_id": "guide-mirror-and-cache",
        "unit": "reads/min",
        "routes": [
            {"id": "mirror", "capacity": 50, "used": 35},
            {"id": "cache", "capacity": 20, "used": 12},
        ],
    }

    def scenario(mirror: bool) -> dict[str, Any]:
        return {
            "schema": "samya.outage-scenario/1",
            "scenario_id": "primary-timeout",
            "demand": 30,
            "unit": "reads/min",
            "fallback_routes": ["mirror", "cache"],
            "eligibility": {"mirror": mirror, "cache": True},
        }

    (v1, r1), (v2, r2) = (sa.allocate(model, scenario(True)), sa.allocate(model, scenario(False)))
    assert r1 is not None and r2 is not None
    spare = lambda r: {x["route"]: x["spare"] for x in r["routes"]}  # noqa: E731
    assert spare(r1) == spare(r2) == {"mirror": 15, "cache": 8}
    assert v1.model_sha256 == v2.model_sha256
    assert (v1.recovered, v2.recovered) == (23, 8)
    c = sa.compare_forecasts(r1, r2)
    assert c.same_model and c.deltas["recovered"] == -15


def test_replay_without_samya_marks_both_forecasts_extra_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pkg("dhrithi")
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    result = paired_replay(
        candidate("stale"),
        trace("stale"),
        trace("recovered"),
        model=read("samya/model.json"),
        baseline_scenario=read("samya/scenario-r7.json"),
        fixed_scenario=read("samya/scenario-r6.json"),
    )
    assert result.baseline.forecast is not None and result.fixed.forecast is not None
    assert result.baseline.forecast.availability == "extra_missing"
    assert result.fixed.forecast.route_mask == {"mirror": False}
    assert result.forecast_comparison is None
    assert result.baseline.outcome.status == "fail", "the outcome does not need samya"


def test_replay_without_both_scenarios_makes_no_forecast() -> None:
    pkg("dhrithi")
    result = paired_replay(
        candidate("stale"),
        trace("stale"),
        trace("recovered"),
        model=read("samya/model.json"),
        baseline_scenario=read("samya/scenario-r7.json"),
    )
    assert result.baseline.forecast is None and result.fixed.forecast is None
