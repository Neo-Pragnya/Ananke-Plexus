"""SAMYA and Dhrithi in Ananke Plexus: three independent verdicts for a release.

The two packages are optional extras (``pip install "ananke-plexus[tensegrity]"``, or ``[samya]`` /
``[dhrithi]``). Importing this package imports neither: every public name below is loaded on first use, and the
modules behind them import ``samya``/``dhrithi`` only inside the functions that call them, raising
:class:`ExtraNotInstalledError` when the extra is missing or disabled by ``ANANKE_TENSEGRITY_DISABLE``.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ananke.plexus.tensegrity._optional import probe, probe_all, require
    from ananke.plexus.tensegrity.crosswalk import check, load_crosswalk
    from ananke.plexus.tensegrity.dhrithi_adapter import authority
    from ananke.plexus.tensegrity.errors import (
        ExtraNotInstalledError,
        InvalidInputError,
        PackageError,
        SealMismatchError,
        TensegrityError,
    )
    from ananke.plexus.tensegrity.evaluators import CausalRecoveryEvaluator, DomainOracleEvaluator
    from ananke.plexus.tensegrity.evidence import write_run_evidence
    from ananke.plexus.tensegrity.models import (
        AuthorityVerdict,
        DecisionImport,
        FeasibilityVerdict,
        GateOutcome,
        OutcomeVerdict,
        PackagePin,
        PairedReplay,
        RecordRequest,
        ReleaseRecord,
        TranslationLoss,
        Verification,
    )
    from ananke.plexus.tensegrity.record import build_record, decide_gate, record_release
    from ananke.plexus.tensegrity.replay import paired_replay
    from ananke.plexus.tensegrity.samya_adapter import forecast
    from ananke.plexus.tensegrity.store import TensegrityStore, verify_decision, verify_record
    from ananke.plexus.tensegrity.trace_import import import_decisions

_LAZY: dict[str, str] = {
    "probe": "_optional",
    "probe_all": "_optional",
    "require": "_optional",
    "TensegrityError": "errors",
    "ExtraNotInstalledError": "errors",
    "InvalidInputError": "errors",
    "PackageError": "errors",
    "SealMismatchError": "errors",
    "AuthorityVerdict": "models",
    "DecisionImport": "models",
    "FeasibilityVerdict": "models",
    "GateOutcome": "models",
    "OutcomeVerdict": "models",
    "PackagePin": "models",
    "PairedReplay": "models",
    "RecordRequest": "models",
    "ReleaseRecord": "models",
    "TranslationLoss": "models",
    "Verification": "models",
    "import_decisions": "trace_import",
    "authority": "dhrithi_adapter",
    "forecast": "samya_adapter",
    "TensegrityStore": "store",
    "verify_record": "store",
    "verify_decision": "store",
    "DomainOracleEvaluator": "evaluators",
    "CausalRecoveryEvaluator": "evaluators",
    "build_record": "record",
    "decide_gate": "record",
    "record_release": "record",
    "write_run_evidence": "evidence",
    "paired_replay": "replay",
    "check": "crosswalk",
    "load_crosswalk": "crosswalk",
}

__all__ = [
    "AuthorityVerdict",
    "CausalRecoveryEvaluator",
    "DecisionImport",
    "DomainOracleEvaluator",
    "ExtraNotInstalledError",
    "FeasibilityVerdict",
    "GateOutcome",
    "InvalidInputError",
    "OutcomeVerdict",
    "PackageError",
    "PackagePin",
    "PairedReplay",
    "RecordRequest",
    "ReleaseRecord",
    "SealMismatchError",
    "TensegrityError",
    "TensegrityStore",
    "TranslationLoss",
    "Verification",
    "authority",
    "build_record",
    "check",
    "decide_gate",
    "forecast",
    "import_decisions",
    "load_crosswalk",
    "paired_replay",
    "probe",
    "probe_all",
    "record_release",
    "require",
    "verify_decision",
    "verify_record",
    "write_run_evidence",
]


def __getattr__(name: str) -> Any:
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted([*globals(), *_LAZY])
