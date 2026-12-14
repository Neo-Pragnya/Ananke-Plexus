"""Feasibility (feature C): ``samya_adapter.forecast``, ``check_seal`` and ``compare_forecasts``.

Every number asserted here is what samya 0.1.1 returns (``expected.json`` recorded the same values). The seal
``result_sha256`` contains the solver version, so tests compare ``model_sha256``/``input_sha256`` across versions and
only compare ``result_sha256`` within one run.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest
from tensegrity_record_support import FakeStore, expected, pkg, read

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import samya_adapter as sa
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    PackageError,
    SealMismatchError,
)

pytestmark = pytest.mark.tensegrity


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)


def _docs(
    model: str = "model", scenario: str = "scenario-r7"
) -> tuple[dict[str, Any], dict[str, Any]]:
    return read(f"samya/{model}.json"), read(f"samya/{scenario}.json")


def _result(model: str = "model", scenario: str = "scenario-r7") -> dict[str, Any]:
    samya = pkg("samya")
    m, s = _docs(model, scenario)
    r = samya.allocate_capacity(samya.CapacityModel.from_dict(m), samya.OutageScenario.from_dict(s))
    out: dict[str, Any] = r.to_dict()
    return out


def test_forecast_copies_the_samya_result_verbatim() -> None:
    pkg("samya")
    want = expected()["forecasts"]["r7"]
    v = sa.forecast(*_docs())
    assert v.availability == "recorded" and v.evidence_class == "simulated"
    assert (v.status, v.decided_by, v.recovered, v.unmet, v.demand, v.unit) == (
        want["status"],
        want["decided_by"],
        15,
        15,
        30,
        "reads/min",
    )
    assert [c.model_dump() for c in v.limiting] == want["limiting"]
    assert (v.model_sha256, v.scenario_sha256, v.input_sha256) == (
        want["model_sha256"],
        want["scenario_sha256"],
        want["input_sha256"],
    )
    assert v.route_mask == {"mirror": True}
    assert v.result_schema == "samya.allocation-result/1"
    assert v.solver_name == "samya.capacity.single-route" and v.solver_version
    assert v.result_sha256 == _result()["result_sha256"]
    assert v.seal_verified is None, "without a store the seal is not checked"


def test_int_promise_ac02_stale_mirror_with_free_capacity_recovers_zero() -> None:
    """INT-PROMISE-AC02: 15 reads/min free on the mirror, but it serves r6 for an r7 request: zero recovered."""
    pkg("samya")
    open_mask = sa.forecast(*_docs("model", "scenario-r7"))
    closed = sa.forecast(*_docs("model", "scenario-r6"))
    # the capacity is there: open, the mirror's own capacity is the limit and 15 are free
    assert [(c.kind, c.available) for c in open_mask.limiting] == [("route_capacity", 15)]
    # closed by the route mask: zero recovered, decided by eligibility, not by a capacity limit
    assert (closed.recovered, closed.unmet, closed.decided_by) == (0, 30, "ineligible")
    assert [(c.kind, c.id, c.available) for c in closed.limiting] == [("eligibility", "mirror", 0)]
    assert closed.route_mask == {"mirror": False}
    assert closed.status == "partial", "samya's status is kept verbatim, not renamed"
    assert closed.model_sha256 == open_mask.model_sha256


def test_forecast_stores_the_sealed_result_and_checks_its_seal(tmp_path: Path) -> None:
    pkg("samya")
    store = FakeStore(tmp_path)
    v = sa.forecast(*_docs(), store=store)  # type: ignore[arg-type]
    assert v.result_sha256 is not None
    assert store.get_object(v.result_sha256) == _result()
    assert v.seal_verified is True


def test_a_tampered_stored_result_is_a_seal_mismatch(tmp_path: Path) -> None:
    pkg("samya")
    store = FakeStore(tmp_path)
    good = _result()
    tampered = copy.deepcopy(good) | {"recovered": 16}
    store.objects[good["result_sha256"]] = tampered  # what an edited object file holds
    with pytest.raises(SealMismatchError) as info:
        sa.forecast(*_docs(), store=store)  # type: ignore[arg-type]
    assert info.value.expected == good["result_sha256"] and info.value.exit_code == 1


def test_check_seal_statuses() -> None:
    pkg("samya")
    good = _result()
    ok = sa.check_seal(good)
    assert (ok.status, ok.result_sha256, ok.error_code) == ("verified", good["result_sha256"], None)

    conflict = sa.check_seal(good | {"recovered": 16})
    assert conflict.status == "integrity_conflict"
    assert conflict.error_code == "validation.result_digest_mismatch"

    unreadable = {k: v for k, v in good.items() if k != "allocations"}
    invalid = sa.check_seal(unreadable)
    assert invalid.status == "invalid_evidence" and invalid.error_code == "validation.field"

    not_a_result = sa.check_seal({"schema": "samya.allocation-result/1"})
    assert not_a_result.status == "invalid_evidence" and not_a_result.result_sha256 is None


def test_a_model_samya_refuses_is_a_package_error_with_samyas_code() -> None:
    pkg("samya")
    model, scenario = _docs()
    with pytest.raises(PackageError) as malformed:
        sa.forecast({"schema": "samya.capacity-model/1"}, scenario)
    assert malformed.value.package == "samya" and malformed.value.code == "validation.field"
    with pytest.raises(PackageError) as units:
        sa.forecast(model | {"unit": "writes/min"}, scenario)
    assert units.value.code == "validation.units" and units.value.path == "/scenario/unit"


def test_an_unsupported_schema_major_is_recorded_as_unsupported() -> None:
    pkg("samya")
    model, scenario = _docs()
    v = sa.forecast(model | {"schema": "samya.capacity-model/2"}, scenario)
    assert v.availability == "unsupported" and v.error_code == "unsupported.schema_version"
    assert v.status is None and v.recovered is None and v.unmet is None
    assert v.route_mask == {"mirror": True}, "the mask is an input, known without a result"


def test_unknown_and_resource_limited_are_distinct_and_never_zero() -> None:
    pkg("samya")
    model, scenario = _docs()
    unknown_model = copy.deepcopy(model)
    unknown_model["routes"][0]["used"] = None  # the mirror's load was not measured
    unknown = sa.forecast(unknown_model, scenario)
    assert (unknown.availability, unknown.status, unknown.decided_by) == (
        "recorded",
        "unknown",
        "missing_measurement",
    )
    assert unknown.recovered is None and unknown.unmet is None
    assert [(i.input, i.reason) for i in unknown.missing_inputs] == [
        ("routes/mirror/used", "unknown")
    ]

    # samya's own budget example (tests/test_resource.py): two routes on one index, a search budget of one node
    two_routes = {
        "schema": "samya.capacity-model/1",
        "model_id": "mirrors",
        "unit": "reads/min",
        "routes": [
            {"id": "B", "capacity": 10, "used": 0, "uses": [{"resource": "index", "amount": 1}]},
            {"id": "C", "capacity": 10, "used": 0, "uses": [{"resource": "index", "amount": 2}]},
        ],
        "resources": [{"id": "index", "headroom": 12, "unit": "index-calls/min"}],
    }
    budget = {
        "schema": "samya.outage-scenario/1",
        "scenario_id": "a-lost",
        "demand": 30,
        "unit": "reads/min",
        "fallback_routes": ["B", "C"],
        "eligibility": {"B": True, "C": True},
        "lost_route": "A",
        "max_search_nodes": 1,
    }
    limited = sa.forecast(two_routes, budget)
    assert (limited.availability, limited.status, limited.decided_by) == (
        "recorded",
        "resource_limited",
        "budget_exhausted",
    )
    assert (limited.recovered, limited.unmet) == (11, 19)


def test_missing_and_disabled_samya_are_distinct_typed_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model, scenario = _docs()
    monkeypatch.setitem(sys.modules, "samya", None)
    with pytest.raises(ExtraNotInstalledError) as missing:
        sa.forecast(model, scenario)
    assert (missing.value.reason, missing.value.extra) == ("not_installed", "samya")
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    with pytest.raises(ExtraNotInstalledError) as disabled:
        sa.forecast(model, scenario)
    assert disabled.value.reason == "disabled"


def test_compare_forecasts_is_samyas_comparison_verbatim() -> None:
    pkg("samya")
    r7, r6 = _result("model", "scenario-r7"), _result("model", "scenario-r6")
    c = sa.compare_forecasts(r7, r6)
    assert (c.kind, c.same_model, c.same_scenario, c.same_solver) == (
        "allocation-result",
        True,
        False,
        True,
    )
    assert c.changed == ["recovered", "unmet", "limiting"]
    assert c.deltas == {"recovered": -15, "unmet": 15}
    assert (c.baseline_sha256, c.candidate_sha256) == (r7["result_sha256"], r6["result_sha256"])
    with pytest.raises(SealMismatchError):
        sa.compare_forecasts(r7, r6 | {"recovered": 1})
