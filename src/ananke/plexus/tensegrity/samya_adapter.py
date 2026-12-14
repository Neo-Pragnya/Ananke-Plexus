"""Calls into ``samya``: the capacity forecast, its seal check and paired comparison.

Every function imports ``samya`` through ``_optional.require("samya")`` (raising ``ExtraNotInstalledError`` when
the extra is missing or disabled) and wraps a ``SamyaError`` as ``PackageError.wrap("samya", exc)``. Inputs are
SAMYA JSON documents (``samya.capacity-model/1``, ``samya.outage-scenario/1``, ``samya.allocation-result/1``),
read with each type's ``from_dict``; Plexus never recomputes an allocation or a seal.

Owner: **WP-B**. Every body raises ``NotImplementedError("WP-B")`` until WP-B lands; signatures are frozen.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ananke.plexus.tensegrity.models import FeasibilityVerdict, ForecastComparison, SealCheck
from ananke.plexus.tensegrity.store import TensegrityStore


def forecast(
    model: Mapping[str, Any],
    scenario: Mapping[str, Any],
    *,
    store: TensegrityStore | None = None,
) -> FeasibilityVerdict:
    """``samya.allocate_capacity(CapacityModel.from_dict(model), OutageScenario.from_dict(scenario))``.

    Every field is copied from the result verbatim; ``route_mask`` is the scenario's ``eligibility``. With
    ``store`` the result's ``to_dict()`` is stored under its ``result_sha256`` and ``seal_verified`` is set from
    :func:`check_seal` on the stored copy. An ``UnsupportedVersionError``/``UnsupportedFeatureError`` gives
    ``availability="unsupported"``; another ``SamyaError`` raises ``PackageError``.
    """
    raise NotImplementedError("WP-B: samya_adapter.forecast")


def check_seal(result: Mapping[str, Any]) -> SealCheck:
    """Check a stored ``samya.allocation-result/1`` through the package: ``samya.compare(r, r)`` verifies each side's
    ``result_sha256`` first. Accepted → ``verified``; a seal refusal → ``integrity_conflict``; a document SAMYA
    cannot read → ``invalid_evidence``. The package code is kept in ``error_code``."""
    raise NotImplementedError("WP-B: samya_adapter.check_seal")


def compare_forecasts(
    baseline: Mapping[str, Any], candidate: Mapping[str, Any]
) -> ForecastComparison:
    """``samya.compare`` on two allocation results, verbatim."""
    raise NotImplementedError("WP-B: samya_adapter.compare_forecasts")


__all__ = ["check_seal", "compare_forecasts", "forecast"]
