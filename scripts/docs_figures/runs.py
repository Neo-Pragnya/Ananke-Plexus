"""The real runs the figures draw from: Plexus (``ananke.plexus``) called on ``examples/tensegrity/data/``.

Each function runs once per build (cached) in a fresh temporary project and returns Plexus's own results. Nothing
here computes a verdict: it calls ``record_release``, ``import_decisions``, ``verify_record``, ``verify_decision``,
``join_observations`` and ``create_pr`` and hands back what they return.

Values that differ by platform or package build are never drawn: a package's installed-files digest, the record
seal that covers it, and SAMYA's ``result_sha256`` (which holds the solver version).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any

from realdata import DATA, DEPLOYMENT_ID, RELEASE_ID, load

DISABLE_ENV = "ANANKE_TENSEGRITY_DISABLE"


@contextmanager
def project() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="ananke-figure-run-") as tmp:
        yield Path(tmp)


@contextmanager
def env(**values: str | None) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# label -> (candidate, trace, model, scenario): the guide's cases, as the guide example records them
GUIDE_CASES: dict[str, tuple[str, str, str, str]] = {
    "recovered": ("recovered", "recovered", "model", "scenario-r7"),
    "late": ("late", "late", "model", "scenario-r7"),
    "stale": ("stale", "stale", "model", "scenario-r6"),
    "unrecovered": ("unrecovered", "unrecovered", "model", "scenario-r7"),
    "headroom6": ("recovered", "recovered", "model-headroom6", "scenario-r7"),
    "incomplete": ("recovered-incomplete", "recovered-incomplete", "model", "scenario-r7"),
}


def request(label: str, **changes: Any) -> Any:
    from ananke.plexus.tensegrity.models import RecordRequest

    cand, trace, model, scenario = GUIDE_CASES[label]
    base: dict[str, Any] = {
        "release_id": RELEASE_ID,
        "deployment_id": DEPLOYMENT_ID,
        "requirement_id": "GUIDE-17",
        "run_id": f"run-{label}",
        "requirements": str(DATA / "requirements.json"),
        "receipt": str(DATA / "receipt.json"),
        "decisions": [str(DATA / "decision.json")],
        "model": str(DATA / f"{model}.json"),
        "scenario": str(DATA / f"{scenario}.json"),
        "trace": str(DATA / "traces" / f"{trace}.json"),
        "case": str(DATA / "candidates" / f"{cand}.json"),
    }
    return RecordRequest(**(base | changes))


@cache
def guide_records() -> dict[str, Any]:
    """label -> ReleaseRecord for the guide cases, plus ``samya-off`` (recovered with SAMYA switched off)."""
    from ananke.plexus.tensegrity.record import record_release

    out: dict[str, Any] = {}
    with project() as root, env(**{DISABLE_ENV: None}):
        for label in GUIDE_CASES:
            out[label] = record_release(request(label), project=root).record
        with env(**{DISABLE_ENV: "samya"}):
            out["samya-off"] = record_release(
                request("recovered", run_id="run-samya-off"), project=root
            ).record
    return out


@cache
def forecasts() -> dict[str, Any]:
    """The three SAMYA forecasts of the guide through Plexus (no store): r7, r6, headroom 6."""
    from ananke.plexus.tensegrity.samya_adapter import forecast

    pairs = {
        "r7": ("model", "scenario-r7"),
        "r6": ("model", "scenario-r6"),
        "headroom6": ("model-headroom6", "scenario-r7"),
    }
    with env(**{DISABLE_ENV: None}):
        return {k: forecast(load(f"{m}.json"), load(f"{s}.json")) for k, (m, s) in pairs.items()}


@cache
def redelivery() -> Any:
    """``import_decisions`` of the decision event delivered twice and then once with ``action_id`` changed."""
    from ananke.plexus.tensegrity.store import TensegrityStore
    from ananke.plexus.tensegrity.trace_import import import_decisions

    event = load("decision.json")
    changed = dict(event, action_id="action-004-changed")
    with project() as root, env(**{DISABLE_ENV: None}):
        return import_decisions(
            [event, event, changed],
            bundle=None,
            store=TensegrityStore.for_project(root),
            run_id="guide-run-1",
            write_trace=False,
        )


@cache
def tampered() -> dict[str, Any]:
    """``verify_record`` on the recovered record, and on a copy whose bundle limit was raised from 3 to 4 (the
    record and its manifest keep the old digest)."""
    from ananke.plexus.tensegrity.record import record_release
    from ananke.plexus.tensegrity.store import verify_record

    with project() as root, env(**{DISABLE_ENV: None}):
        out = record_release(request("recovered"), project=root)
        folder = root / out.record_dir
        clean = verify_record(folder)
        copy = root / "tampered"
        shutil.copytree(folder, copy)
        bundle_file = copy / "bundle.json"
        bundle = json.loads(bundle_file.read_text(encoding="utf-8"))
        before = bundle["rules"][0]["limit_inclusive"]
        bundle["rules"][0]["limit_inclusive"] = before + 1
        bundle_file.write_text(
            json.dumps(bundle, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        bad = verify_record(copy)
        return {
            "clean": clean,
            "tampered": bad,
            "limit_before": before,
            "limit_after": before + 1,
            "record": out.record,
        }


@cache
def two_releases() -> dict[str, Any]:
    """Release guide-r7 recorded, then guide-r8; ``verify_decision`` of a late deployment-A event and of the same
    event claimed by deployment guide-canary-02."""
    from ananke.plexus.tensegrity.models import RecordRequest
    from ananke.plexus.tensegrity.record import record_release
    from ananke.plexus.tensegrity.store import TensegrityStore, verify_decision

    with project() as root, env(**{DISABLE_ENV: None}):
        a = record_release(
            RecordRequest(
                release_id=RELEASE_ID,
                deployment_id=DEPLOYMENT_ID,
                requirement_id="GUIDE-17",
                run_id="run-a",
                requirements=str(DATA / "requirements.json"),
                receipt=str(DATA / "receipt.json"),
            ),
            project=root,
        ).record
        b = record_release(
            RecordRequest(
                release_id="guide-r8",
                deployment_id="guide-canary-02",
                requirement_id="GUIDE-17",
                run_id="run-b",
                requirements=str(DATA / "release-r8" / "requirements.json"),
                receipt=str(DATA / "release-r8" / "receipt.json"),
            ),
            project=root,
        ).record
        store = TensegrityStore.for_project(root)
        late = load("late-a.json")
        verified = verify_decision(late, store=store)
        return {"a": a, "b": b, "event": late, "verified": verified, "index": store.index()}


@cache
def observed() -> Any:
    """``join_observations`` on ``observed.yaml``."""
    from ananke.plexus.graph.observed import join_observations, load_observation_input

    data = load_observation_input(DATA / "observed.yaml")
    return data, join_observations(
        None, data.deployments, data.spans, data.declarations, data.aliases
    )


class LostAckRemote:
    """A synthetic remote that has a lookup. Its first create commits the PR and then loses the answer. Each call
    notes the operation's state in Plexus's journal at the moment the remote is reached."""

    can_lookup = True

    def __init__(self, root: Path) -> None:
        self.root = root
        self.prs: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str]] = []
        self.lose_next_ack = True

    def _journal_state(self) -> str:
        from ananke.plexus.lifecycle.operations import OperationJournal

        ops = OperationJournal(self.root).all()
        return ops[0].state if ops else "-"

    def find_pr(self, branch: str) -> dict[str, Any] | None:
        self.calls.append(("find_pr", self._journal_state()))
        return next((dict(p) for p in self.prs if p["branch"] == branch), None)

    def create_pr(self, title: str, branch: str) -> dict[str, Any]:
        self.calls.append(("create_pr", self._journal_state()))
        pr = {"pr_id": f"PR-{len(self.prs) + 1}", "title": title, "branch": branch}
        self.prs.append(pr)
        if self.lose_next_ack:
            self.lose_next_ack = False
            raise TimeoutError("acknowledgement lost after the remote committed")
        return {"status": "created", **pr}


@cache
def lost_ack() -> dict[str, Any]:
    """``create_pr`` twice through the operation journal against :class:`LostAckRemote`."""
    from ananke.plexus.lifecycle.operations import OperationJournal
    from ananke.plexus.lifecycle.scm import create_pr

    with project() as root:
        remote = LostAckRemote(root)
        first = create_pr(root, "Fix G-17", "feature/g-17", "g17", remote=remote)
        (after_first,) = OperationJournal(root).all()
        calls_first = list(remote.calls)
        retry = create_pr(root, "Fix G-17", "feature/g-17", "g17", remote=remote)
        (after_retry,) = OperationJournal(root).all()
        return {
            "first": first,
            "after_first": after_first,
            "calls_first": calls_first,
            "retry": retry,
            "after_retry": after_retry,
            "calls": list(remote.calls),
            "prs": list(remote.prs),
        }
