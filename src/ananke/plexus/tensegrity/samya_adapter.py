"""Calls into ``samya``: the capacity forecast, its seal check and paired comparison.

Every function imports ``samya`` through ``_optional.require("samya")`` (raising ``ExtraNotInstalledError`` when
the extra is missing or disabled) and wraps a ``SamyaError`` as ``PackageError.wrap("samya", exc)``. Inputs are
SAMYA JSON documents (``samya.capacity-model/1``, ``samya.outage-scenario/1``, ``samya.allocation-result/1``),
read with each type's ``from_dict``; Plexus never recomputes an allocation or a seal.

How each outcome shows up:

- samya missing or disabled: ``ExtraNotInstalledError`` (``reason`` ``not_installed`` or ``disabled``).
- a document samya refuses as malformed (``ValidationError``, e.g. ``validation.field``, ``validation.units``):
  ``PackageError`` with samya's code and path.
- a document naming a schema major or feature samya does not read: a verdict with ``availability="unsupported"``
  and samya's code in ``error_code``.
- a result: ``availability="recorded"`` and samya's ``status`` verbatim (``complete``, ``partial``, ``unknown``,
  ``resource_limited``); ``recovered``/``unmet`` are ``None`` when samya says they are unknown, never 0.
- a stored result whose seal does not verify: ``SealMismatchError`` from :func:`forecast`, status
  ``integrity_conflict`` from :func:`check_seal`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, get_args

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.errors import PackageError, SealMismatchError
from ananke.plexus.tensegrity.models import (
    AllocationStatus,
    Availability,
    FeasibilityVerdict,
    ForecastComparison,
    LimitingEntry,
    MissingInputEntry,
    SealCheck,
)
from ananke.plexus.tensegrity.store import TensegrityStore

SEAL_MISMATCH_CODE = "validation.result_digest_mismatch"
"""The code samya raises when a result's ``result_sha256`` does not match its content."""

_STATUSES = frozenset(get_args(AllocationStatus))


def _mask(scenario: Mapping[str, Any]) -> dict[str, bool] | None:
    """The scenario's ``eligibility`` (the route mask), when it is a mapping of route ids to booleans."""
    mask = scenario.get("eligibility")
    if isinstance(mask, Mapping) and all(
        isinstance(k, str) and isinstance(v, bool) for k, v in mask.items()
    ):
        return dict(mask)
    return None


def _ref(scenario: Mapping[str, Any]) -> str | None:
    ref = scenario.get("eligibility_ref")
    return ref if isinstance(ref, str) else None


def not_recorded(
    scenario: Mapping[str, Any] | None,
    availability: Availability,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
) -> FeasibilityVerdict:
    """A feasibility verdict without a samya result: only what the inputs say on their own (the route mask)."""
    return FeasibilityVerdict(
        availability=availability,
        route_mask=None if scenario is None else _mask(scenario),
        eligibility_ref=None if scenario is None else _ref(scenario),
        error_code=error_code,
        error_message=error_message,
    )


def _verdict(result: Mapping[str, Any], scenario: Mapping[str, Any]) -> FeasibilityVerdict:
    """The verdict from a ``samya.allocation-result/1`` document, every field copied verbatim."""
    status = result.get("status")
    if status not in _STATUSES:
        return not_recorded(
            scenario,
            "unsupported",
            error_code="unknown_status",
            error_message=f"samya returned the status {status!r}, which this contract does not know",
        )
    solver = result.get("solver") or {}
    return FeasibilityVerdict(
        availability="recorded",
        status=status,
        decided_by=result.get("decided_by"),
        demand=result.get("demand"),
        recovered=result.get("recovered"),
        unmet=result.get("unmet"),
        unit=result.get("unit") or scenario.get("unit"),
        limiting=[
            LimitingEntry(kind=c["kind"], id=c["id"], available=c["available"])
            for c in result.get("limiting", ())
        ],
        missing_inputs=[
            MissingInputEntry(
                input=i["input"],
                reason=i["reason"],
                observed_at=i.get("observed_at"),
                age_s=i.get("age_s"),
            )
            for i in result.get("missing_inputs", ())
        ],
        route_mask=_mask(scenario),
        eligibility_ref=result.get("eligibility_ref") or _ref(scenario),
        model_id=result.get("model_id"),
        scenario_id=result.get("scenario_id"),
        model_sha256=result.get("model_sha256"),
        scenario_sha256=result.get("scenario_sha256"),
        input_sha256=result.get("input_sha256"),
        result_sha256=result.get("result_sha256"),
        result_schema=result.get("schema"),
        solver_name=solver.get("name"),
        solver_version=solver.get("version"),
    )


def allocate(
    model: Mapping[str, Any],
    scenario: Mapping[str, Any],
    *,
    store: TensegrityStore | None = None,
) -> tuple[FeasibilityVerdict, dict[str, Any] | None]:
    """:func:`forecast`, plus the sealed ``samya.allocation-result/1`` document the verdict was read from (``None``
    when samya refused the input as unsupported). ``record`` and ``replay`` pin or compare that document."""
    samya = _optional.require("samya")
    try:
        result = samya.allocate_capacity(
            samya.CapacityModel.from_dict(model), samya.OutageScenario.from_dict(scenario)
        )
    except samya.SamyaError as exc:
        error = PackageError.wrap("samya", exc)
        if error.unsupported:
            verdict = not_recorded(
                scenario, "unsupported", error_code=error.code, error_message=error.message
            )
            return verdict, None
        raise error from exc
    document: dict[str, Any] = result.to_dict()
    verdict = _verdict(document, scenario)
    if store is None or verdict.result_sha256 is None:
        return verdict, document
    sha = verdict.result_sha256
    store.put_object(document, sha256=sha, kind="samya_result", name="forecast")
    stored = store.get_object(sha)
    if stored is None:  # written and gone: nothing was verified
        return verdict.model_copy(update={"seal_verified": False}), document
    seal = check_seal(stored)
    if seal.status == "integrity_conflict":
        raise SealMismatchError(
            f"the stored samya result {sha} does not match its seal ({seal.error_code})",
            expected=sha,
            actual=None,
        )
    return verdict.model_copy(update={"seal_verified": seal.status == "verified"}), document


def forecast(
    model: Mapping[str, Any],
    scenario: Mapping[str, Any],
    *,
    store: TensegrityStore | None = None,
) -> FeasibilityVerdict:
    """``samya.allocate_capacity(CapacityModel.from_dict(model), OutageScenario.from_dict(scenario))``.

    Every field is copied from the result verbatim; ``route_mask`` is the scenario's ``eligibility``. With
    ``store`` the result's ``to_dict()`` is stored under its ``result_sha256`` and ``seal_verified`` is set from
    :func:`check_seal` on the stored copy; a stored copy whose seal fails raises ``SealMismatchError``. An
    ``UnsupportedVersionError``/``UnsupportedFeatureError`` gives ``availability="unsupported"``; another
    ``SamyaError`` raises ``PackageError``.
    """
    verdict, _ = allocate(model, scenario, store=store)
    return verdict


def check_seal(result: Mapping[str, Any]) -> SealCheck:
    """Check a stored ``samya.allocation-result/1`` through the package: ``samya.compare(r, r)`` verifies each side's
    ``result_sha256`` first. Accepted → ``verified``; a seal refusal → ``integrity_conflict``; a document SAMYA
    cannot read → ``invalid_evidence``. The package code is kept in ``error_code``."""
    samya = _optional.require("samya")
    sha = result.get("result_sha256")
    claimed = sha if isinstance(sha, str) else None
    try:
        parsed = samya.AllocationResult.from_dict(result)
        samya.compare(parsed, parsed)
    except samya.SamyaError as exc:
        error = PackageError.wrap("samya", exc)
        return SealCheck(
            status="integrity_conflict" if error.code == SEAL_MISMATCH_CODE else "invalid_evidence",
            result_sha256=claimed,
            error_code=error.code,
            error_message=error.message,
        )
    return SealCheck(status="verified", result_sha256=claimed)


def compare_forecasts(
    baseline: Mapping[str, Any], candidate: Mapping[str, Any]
) -> ForecastComparison:
    """``samya.compare`` on two allocation results, verbatim. A side whose seal does not verify raises
    ``SealMismatchError``; another refusal raises ``PackageError``."""
    samya = _optional.require("samya")
    try:
        comparison = samya.compare(
            samya.AllocationResult.from_dict(baseline), samya.AllocationResult.from_dict(candidate)
        )
    except samya.SamyaError as exc:
        error = PackageError.wrap("samya", exc)
        if error.code == SEAL_MISMATCH_CODE:
            side = candidate if error.path.startswith("/candidate") else baseline
            raise SealMismatchError(
                f"a compared samya result does not match its seal (at {error.path})",
                expected=str(side.get("result_sha256", "")),
                actual=None,
                path=error.path,
            ) from exc
        raise error from exc
    raw = comparison.to_dict()
    return ForecastComparison(
        kind=raw["kind"],
        baseline_sha256=raw["baseline_sha256"],
        candidate_sha256=raw["candidate_sha256"],
        same_model=raw["same_model"],
        same_scenario=raw["same_scenario"],
        same_solver=raw["same_solver"],
        changed=list(raw["changed"]),
        deltas=dict(raw["deltas"]),
        result_sha256=raw["result_sha256"],
    )


__all__ = ["allocate", "check_seal", "compare_forecasts", "forecast", "not_recorded"]
