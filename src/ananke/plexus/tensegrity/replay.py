"""Paired replay: one case input, a baseline build and a fixed build, both results kept side by side.

``evals.regression.compare_to_baseline`` keys by dimension and loses case identity; this keeps one
``case_input_sha256`` (from ``dhrithi_adapter.sanitize_case``) and both outcomes. When a SAMYA model and two
scenarios are given, both forecasts are made and compared with ``samya_adapter.compare_forecasts`` (for a
contract-only change: same ``model_sha256``, eligibility changes, ``recovered`` changes).

Owner: **WP-B**. Body raises ``NotImplementedError("WP-B")`` until WP-B lands; the signature is frozen.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity.models import PairedReplay
from ananke.plexus.tensegrity.store import TensegrityStore


def paired_replay(
    case: Mapping[str, Any],
    baseline_trace: AgentTrace,
    fixed_trace: AgentTrace,
    *,
    baseline_events: Sequence[Mapping[str, Any]] | None = None,
    fixed_events: Sequence[Mapping[str, Any]] | None = None,
    oracle: Mapping[str, Any] | None = None,
    model: Mapping[str, Any] | None = None,
    baseline_scenario: Mapping[str, Any] | None = None,
    fixed_scenario: Mapping[str, Any] | None = None,
    store: TensegrityStore | None = None,
) -> PairedReplay:
    """Grade both traces on the same sanitized ``case`` (a regression candidate or case).

    Each side runs the native ``FailureRecognitionEvaluator`` and the tensegrity evaluators; ``*_events`` are the
    behaviour under test for the domain oracle (default: the case's own events). Forecasts are made only when
    ``model`` and both scenarios are given (else ``forecast`` is None on both sides and no comparison).
    Needs dhrithi (``ExtraNotInstalledError``); without samya, given forecasts are ``extra_missing``.
    """
    raise NotImplementedError("WP-B: replay.paired_replay")


__all__ = ["paired_replay"]
