"""Connector reconciliation (INT-ADLC-AC01): intent is journalled before the remote call, a lost acknowledgement is
looked up before anything is created again, a real failure is retried (never replayed as success), and a remote
without lookup leaves the operation ``ambiguous``. No real network call is made anywhere in this file."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus.api import Ananke
from ananke.plexus.cli.app import app
from ananke.plexus.lifecycle.issues import transition_issue
from ananke.plexus.lifecycle.operations import (
    RECONCILE_SCHEMA,
    ConnectorOperation,
    LocalScmRemote,
    OperationJournal,
    ReconcileReport,
    ScmRemote,
    list_operations,
    operation_key,
    reconcile,
    remote_for,
)
from ananke.plexus.lifecycle.scm import create_pr
from ananke.plexus.tensegrity.models import canonical_sha256


class FakeRemote:
    """An in-memory SCM remote. ``commit_then_raise`` makes the next create commit the PR and then raise, as a
    lost acknowledgement does; ``fail_next`` makes the next create a real (definite) failure."""

    def __init__(
        self, *, can_lookup: bool = True, commit_then_raise: int = 0, fail_next: int = 0
    ) -> None:
        self.can_lookup = can_lookup
        self.commit_then_raise = commit_then_raise
        self.fail_next = fail_next
        self.prs: list[dict[str, Any]] = []
        self.create_calls = 0
        self.lookups = 0

    def find_pr(self, branch: str) -> dict[str, Any] | None:
        self.lookups += 1
        if not self.can_lookup:
            raise AssertionError("find_pr called on a remote without lookup")
        return next((dict(p) for p in self.prs if p["branch"] == branch), None)

    def create_pr(self, title: str, branch: str) -> dict[str, Any]:
        self.create_calls += 1
        if self.fail_next:
            self.fail_next -= 1
            return {"status": "remote_live_error", "http_status": "401", "error": "unauthorized"}
        pr = {"pr_id": f"FAKE-{len(self.prs) + 1}", "title": title, "branch": branch}
        self.prs.append(pr)
        if self.commit_then_raise:
            self.commit_then_raise -= 1
            raise TimeoutError("acknowledgement lost after the remote committed")
        return {"status": "created", **pr}


def _ops(root: Path) -> list[ConnectorOperation]:
    return OperationJournal(root).all()


# ── acceptance ──────────────────────────────────────────────────────────────────────────────────


def test_int_adlc_ac01_lost_acknowledgement_reconciles_the_same_pr(tmp_path: Path) -> None:
    remote = FakeRemote(commit_then_raise=1)
    first = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert first["status"] == "outcome_unknown"
    (op,) = _ops(tmp_path)
    assert op.state == "attempted" and op.attempts == 1 and op.receipt is None
    assert "acknowledgement lost" in (op.error or "")

    retry = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert retry["status"] == "idempotent_replay"
    assert retry["pr_id"] == "FAKE-1"
    assert retry["reconciled"] == "true"
    assert remote.create_calls == 1  # looked up, not created again
    assert len(remote.prs) == 1
    (op,) = _ops(tmp_path)
    assert op.state == "confirmed" and op.receipt is not None
    assert op.receipt["pr_id"] == "FAKE-1"

    # Every later retry replays the confirmed receipt with its PR id.
    again = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert (again["status"], again["pr_id"]) == ("idempotent_replay", "FAKE-1")
    assert len(remote.prs) == 1 and remote.create_calls == 1


def test_int_adlc_ac01_reconcile_command_confirms_before_any_new_create(tmp_path: Path) -> None:
    remote = FakeRemote(commit_then_raise=1)
    create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    report = reconcile(tmp_path, remote=remote)
    (item,) = report.items
    assert (item.before, item.after, item.pr_id) == ("attempted", "confirmed", "FAKE-1")
    assert report.ambiguous == []
    retry = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert (retry["status"], retry["pr_id"]) == ("idempotent_replay", "FAKE-1")
    assert remote.create_calls == 1 and len(remote.prs) == 1


def test_int_adlc_ac01_real_failure_is_retried_not_replayed(tmp_path: Path) -> None:
    remote = FakeRemote(fail_next=1)
    first = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert first["status"] == "remote_live_error"
    (op,) = _ops(tmp_path)
    assert op.state == "failed"
    second = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert second["status"] == "created"  # before this fix: "idempotent_replay" of the failure
    assert second["pr_id"] == "FAKE-1"
    assert remote.create_calls == 2 and len(remote.prs) == 1
    (op,) = _ops(tmp_path)
    assert (op.state, op.attempts, op.error) == ("confirmed", 2, None)


def test_int_adlc_ac01_no_lookup_leaves_the_operation_ambiguous(tmp_path: Path) -> None:
    remote = FakeRemote(can_lookup=False, commit_then_raise=1)
    first = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert first["status"] == "outcome_unknown"
    (op,) = _ops(tmp_path)
    assert op.state == "ambiguous"
    retry = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert retry["status"] == "ambiguous"
    assert remote.create_calls == 1  # never created twice on a guess
    report = reconcile(tmp_path, remote=remote)
    assert report.ambiguous == [op.operation_key]
    assert reconcile(tmp_path, remote=None).ambiguous == [op.operation_key]


def test_int_adlc_ac01_two_threads_one_remote_effect(tmp_path: Path) -> None:
    class SlowRemote(FakeRemote):
        def create_pr(self, title: str, branch: str) -> dict[str, Any]:
            time.sleep(0.3)
            return super().create_pr(title, branch)

    remote = SlowRemote()
    results: list[dict[str, str]] = []
    barrier = threading.Barrier(2)

    def submit() -> None:
        barrier.wait()
        results.append(create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote))

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert remote.create_calls == 1 and len(remote.prs) == 1
    assert sorted(r["status"] for r in results) == ["created", "idempotent_replay"]
    assert {r["pr_id"] for r in results} == {"FAKE-1"}


_PROCESS_SCRIPT = """
import json, sys, time
from pathlib import Path
from ananke.plexus.lifecycle import operations
from ananke.plexus.lifecycle.scm import create_pr

original = operations.LocalScmRemote.create_pr
def slow(self, title, branch):
    time.sleep(0.4)
    return original(self, title, branch)
operations.LocalScmRemote.create_pr = slow
root, start = Path(sys.argv[1]), float(sys.argv[2])
while time.time() < start:
    time.sleep(0.005)
print(json.dumps(create_pr(root, "Fix", "feature/g-17", "idem-1", mode="local")))
"""


def test_int_adlc_ac01_two_processes_one_remote_effect(tmp_path: Path) -> None:
    start = time.time() + 1.5
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _PROCESS_SCRIPT, str(tmp_path), str(start)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    outputs = [p.communicate(timeout=60) for p in procs]
    for proc, (_, err) in zip(procs, outputs, strict=True):
        assert proc.returncode == 0, err
    results = [json.loads(out.strip().splitlines()[-1]) for out, _ in outputs]
    assert sorted(r["status"] for r in results) == ["created", "idempotent_replay"]
    assert {r["pr_id"] for r in results} == {"PR-1"}
    assert len(LocalScmRemote(tmp_path).pull_requests()) == 1
    (op,) = _ops(tmp_path)
    assert (op.state, op.attempts) == ("confirmed", 1)


# ── the journal and the derived key ─────────────────────────────────────────────────────────────


def test_operation_key_is_derived_from_the_five_fields() -> None:
    key = operation_key("proj", "REQ-1", "plan-sha", "create_pr", "feature/x")
    assert key == canonical_sha256(["proj", "REQ-1", "plan-sha", "create_pr", "feature/x"])
    assert len(key) == 64
    assert key == operation_key("proj", "REQ-1", "plan-sha", "create_pr", "feature/x")
    variants = {
        operation_key("other", "REQ-1", "plan-sha", "create_pr", "feature/x"),
        operation_key("proj", "REQ-2", "plan-sha", "create_pr", "feature/x"),
        operation_key("proj", "REQ-1", "plan-2", "create_pr", "feature/x"),
        operation_key("proj", "REQ-1", "plan-sha", "transition_issue", "feature/x"),
        operation_key("proj", "REQ-1", "plan-sha", "create_pr", "feature/y"),
    }
    assert key not in variants and len(variants) == 5


def test_intent_is_written_before_the_remote_call(tmp_path: Path) -> None:
    seen: list[str] = []

    class Inspecting(FakeRemote):
        def create_pr(self, title: str, branch: str) -> dict[str, Any]:
            (op,) = OperationJournal(tmp_path).all()
            seen.append(op.state)
            return super().create_pr(title, branch)

    create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=Inspecting())
    assert seen == ["attempted"]


def test_requirement_and_plan_digest_enter_the_key_and_the_fallback_key_finds_it(
    tmp_path: Path,
) -> None:
    remote = FakeRemote()
    result = create_pr(
        tmp_path,
        "Fix",
        "feature/g-17",
        "idem-1",
        remote=remote,
        requirement="GUIDE-17",
        plan_digest="abc",
    )
    (op,) = _ops(tmp_path)
    assert op.requirement == "GUIDE-17" and op.plan_digest == "abc"
    assert result["operation_key"] == op.operation_key
    assert op.operation_key == operation_key(
        op.project, "GUIDE-17", "abc", "create_pr", "feature/g-17"
    )
    journal = OperationJournal(tmp_path)
    assert journal.get("idem-1") == op
    assert journal.get(op.operation_key) == op
    assert journal.get("nope") is None


def test_journal_put_is_atomic_and_replaces_by_key(tmp_path: Path) -> None:
    journal = OperationJournal(tmp_path)
    remote = FakeRemote()
    create_pr(tmp_path, "A", "feature/a", "k-a", remote=remote)
    create_pr(tmp_path, "B", "feature/b", "k-b", remote=remote)
    ops = journal.all()
    assert [o.target for o in ops] == ["feature/a", "feature/b"]
    changed = ops[0].model_copy(update={"error": "note"})
    journal.put(changed)
    assert [o.error for o in journal.all()] == ["note", None]
    data = json.loads(journal.path.read_text(encoding="utf-8"))
    assert data["schema"] == "ananke.lifecycle.operations/1"
    assert len(data["operations"]) == 2
    leftovers = [p.name for p in journal.path.parent.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_corrupt_journal_is_an_error_not_an_empty_journal(tmp_path: Path) -> None:
    journal = OperationJournal(tmp_path)
    journal.path.parent.mkdir(parents=True)
    journal.path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match=r"operations\.json"):
        journal.all()


def test_list_operations_filters_by_state_oldest_first(tmp_path: Path) -> None:
    create_pr(tmp_path, "A", "feature/a", "k-a", remote=FakeRemote(fail_next=1))
    create_pr(tmp_path, "B", "feature/b", "k-b", remote=FakeRemote())
    assert [o.target for o in list_operations(tmp_path)] == ["feature/a", "feature/b"]
    assert [o.target for o in list_operations(tmp_path, state="failed")] == ["feature/a"]
    assert [o.target for o in list_operations(tmp_path, state="confirmed")] == ["feature/b"]
    assert list_operations(tmp_path, state="ambiguous") == []


def test_existing_legacy_store_entry_is_honoured(tmp_path: Path) -> None:
    """An operation recorded in ``lifecycle.json`` by an older Plexus is not created again; a recorded failure
    is retried."""
    state = tmp_path / ".ananke" / "state"
    state.mkdir(parents=True)
    legacy = {
        "operations": {
            "old-ok": {
                "kind": "create_pr",
                "branch": "feature/old",
                "result": {"status": "created", "pr_id": "PR-7"},
            },
            "old-bad": {
                "kind": "create_pr",
                "branch": "feature/bad",
                "result": {"status": "remote_live_error", "http_status": "401"},
            },
        }
    }
    (state / "lifecycle.json").write_text(json.dumps(legacy), encoding="utf-8")
    remote = FakeRemote()
    ok = create_pr(tmp_path, "Old", "feature/old", "old-ok", remote=remote)
    assert (ok["status"], ok["pr_id"]) == ("idempotent_replay", "PR-7")
    bad = create_pr(tmp_path, "Bad", "feature/bad", "old-bad", remote=remote)
    assert bad["status"] == "created"
    assert remote.create_calls == 1


# ── local and configured remotes ────────────────────────────────────────────────────────────────


def test_local_mode_creates_and_replays_with_pr_id(tmp_path: Path) -> None:
    first = create_pr(tmp_path, "Demo", "feature/demo", "idem-pr-1", mode="local")
    second = create_pr(tmp_path, "Demo", "feature/demo", "idem-pr-1", mode="local")
    assert (first["status"], first["pr_id"], first["mode"]) == ("created", "PR-1", "local")
    assert (second["status"], second["pr_id"]) == ("idempotent_replay", "PR-1")
    other = create_pr(tmp_path, "Other", "feature/other", "idem-pr-2", mode="local")
    assert other["pr_id"] == "PR-2"
    assert LocalScmRemote(tmp_path).find_pr("feature/demo") is not None


def test_remote_for_modes(tmp_path: Path) -> None:
    local = remote_for(tmp_path, "local")
    assert isinstance(local, LocalScmRemote) and local.can_lookup
    assert isinstance(local, ScmRemote)
    live = remote_for(tmp_path, "remote-live")
    assert live is not None and live.can_lookup is False
    assert remote_for(tmp_path, "remote-dry-run") is None
    # auto without credentials falls back to local, as pr-create does
    assert isinstance(remote_for(tmp_path, "auto"), LocalScmRemote)


def _live_app(tmp_path: Path) -> Ananke:
    application = Ananke.open(tmp_path)
    application.init_project()
    application.configure_auth(
        remote_live_enabled="true",
        remote_live_services="jira,bitbucket",
        jira_base_url="https://jira.example.com",
        jira_email="dev@example.com",
        jira_token="token-1",
        bitbucket_base_url="https://api.bitbucket.org",
        bitbucket_workspace="acme",
        bitbucket_repo_slug="ananke",
        bitbucket_username="bb-user",
        bitbucket_app_password="bb-pass",
    )
    return application


def test_failed_live_pr_is_retried_and_keeps_the_remote_pr_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before: the failed result was stored under the key and a retry answered ``idempotent_replay``. After: the
    retry calls the remote again, and the PR id the remote returns is kept and replayed."""
    application = _live_app(tmp_path)
    answers = [
        {"ok": False, "status": 401, "error": "unauthorized"},
        {"ok": True, "status": 201, "body": json.dumps({"id": 42, "title": "T"})},
    ]
    calls: list[dict[str, Any]] = []

    def fake_request(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return answers[len(calls) - 1]

    monkeypatch.setattr("ananke.plexus.lifecycle.adapters.json_request", fake_request)
    first = application.lifecycle_create_pr("T", "feature/t", "idem-live", mode="remote-live")
    assert str(first.details["status"]) == "remote_live_error"
    second = application.lifecycle_create_pr("T", "feature/t", "idem-live", mode="remote-live")
    assert str(second.details["status"]) == "remote_live_success"
    assert str(second.details["pr_id"]) == "42"
    third = application.lifecycle_create_pr("T", "feature/t", "idem-live", mode="remote-live")
    assert (str(third.details["status"]), str(third.details["pr_id"])) == (
        "idempotent_replay",
        "42",
    )
    assert len(calls) == 2


def test_live_pr_with_unknown_outcome_is_ambiguous_and_not_posted_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    application = _live_app(tmp_path)
    calls: list[dict[str, Any]] = []

    def timeout(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"ok": False, "status": 0, "error": "timed out"}

    monkeypatch.setattr("ananke.plexus.lifecycle.adapters.json_request", timeout)
    first = application.lifecycle_create_pr("T", "feature/t", "idem-amb", mode="remote-live")
    assert str(first.details["status"]) == "remote_live_error"
    assert str(first.details["operation_state"]) == "ambiguous"
    assert first.ok is False
    second = application.lifecycle_create_pr("T", "feature/t", "idem-amb", mode="remote-live")
    assert str(second.details["status"]) == "ambiguous"
    assert len(calls) == 1


def test_dry_run_is_not_journalled(tmp_path: Path) -> None:
    application = _live_app(tmp_path)
    result = application.lifecycle_create_pr("T", "feature/t", "idem-dry", mode="remote-dry-run")
    assert str(result.details["status"]) == "remote_dry_run"
    assert _ops(tmp_path) == []


# ── issue transitions ───────────────────────────────────────────────────────────────────────────


def test_transition_is_journalled_and_a_failure_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    application = _live_app(tmp_path)
    answers = [{"ok": False, "status": 503, "error": "down"}, {"ok": True, "status": 204}]
    calls: list[dict[str, Any]] = []

    def fake_request(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return answers[len(calls) - 1]

    monkeypatch.setattr("ananke.plexus.lifecycle.adapters.json_request", fake_request)
    first = application.lifecycle_transition_issue("P-1", "Done", "idem-t", mode="remote-live")
    assert str(first.details["status"]) == "remote_live_error"
    second = application.lifecycle_transition_issue("P-1", "Done", "idem-t", mode="remote-live")
    assert str(second.details["status"]) == "remote_live_success"
    third = application.lifecycle_transition_issue("P-1", "Done", "idem-t", mode="remote-live")
    assert str(third.details["status"]) == "idempotent_replay"
    assert len(calls) == 2
    (op,) = _ops(tmp_path)
    assert (op.action, op.target, op.state, op.attempts) == (
        "transition_issue",
        "P-1->Done",
        "confirmed",
        2,
    )


def test_transition_exception_is_unknown_then_repeated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}

    def boom(*args: Any, **kwargs: Any) -> dict[str, str]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("lost")
        return {"status": "remote_live_success", "issue": "P-2", "state": "Done"}

    monkeypatch.setattr("ananke.plexus.lifecycle.issues.remote_transition_issue", boom)
    first = transition_issue(tmp_path, "P-2", "Done", "k", mode="remote-live")
    assert first["status"] == "outcome_unknown"
    (op,) = _ops(tmp_path)
    assert op.state == "attempted"
    report = reconcile(tmp_path, remote=None)
    (item,) = report.items
    assert (item.before, item.after) == ("attempted", "attempted")
    assert "safe to repeat" in item.detail
    assert report.ambiguous == []
    second = transition_issue(tmp_path, "P-2", "Done", "k", mode="remote-live")
    assert second["status"] == "remote_live_success"


# ── reconcile selection and the CLI ─────────────────────────────────────────────────────────────


def test_reconcile_lookup_without_a_pr_marks_the_attempt_failed(tmp_path: Path) -> None:
    remote = FakeRemote(commit_then_raise=1)
    create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    remote.prs.clear()  # the create never landed after all
    (item,) = reconcile(tmp_path, remote=remote).items
    assert (item.before, item.after, item.pr_id) == ("attempted", "failed", None)
    retry = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert retry["status"] == "created"


def test_reconcile_keys_select_by_key_fallback_or_prefix(tmp_path: Path) -> None:
    remote = FakeRemote(can_lookup=False, commit_then_raise=2)
    create_pr(tmp_path, "A", "feature/a", "k-a", remote=remote)
    create_pr(tmp_path, "B", "feature/b", "k-b", remote=remote)
    a, b = _ops(tmp_path)
    assert [i.operation_key for i in reconcile(tmp_path, remote=remote, keys=["k-a"]).items] == [
        a.operation_key
    ]
    assert [
        i.operation_key
        for i in reconcile(tmp_path, remote=remote, keys=[b.operation_key[:12]]).items
    ] == [b.operation_key]
    assert len(reconcile(tmp_path, remote=remote).items) == 2
    assert reconcile(tmp_path, remote=remote, keys=["unknown"]).items == []


def test_cli_reconcile_exits_1_while_ambiguous_and_0_once_confirmed(tmp_path: Path) -> None:
    remote = FakeRemote(can_lookup=False, commit_then_raise=1)
    create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["lifecycle", "reconcile", "--mode", "remote-live", "--project", str(tmp_path), "--json"],
    )
    assert result.exit_code == 1, result.output
    report = ReconcileReport.model_validate_json(result.stdout)
    assert report.schema_ == RECONCILE_SCHEMA
    assert report.items[0].after == "ambiguous"
    # The PR is found in the local remote (as a person or a later lookup would): reconcile confirms it.
    LocalScmRemote(tmp_path).create_pr("Fix", "feature/g-17")
    result = runner.invoke(
        app, ["lifecycle", "reconcile", "--mode", "local", "--project", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    (op,) = _ops(tmp_path)
    assert op.state == "confirmed" and op.receipt is not None and op.receipt["pr_id"] == "PR-1"


def test_cli_operations_lists_and_filters(tmp_path: Path) -> None:
    create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", mode="local")
    runner = CliRunner()
    result = runner.invoke(app, ["lifecycle", "operations", "--project", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    (row,) = json.loads(result.stdout)
    assert (row["action"], row["target"], row["state"]) == (
        "create_pr",
        "feature/g-17",
        "confirmed",
    )
    assert row["receipt"]["pr_id"] == "PR-1"
    assert row["fallback_key"] == "idem-1"
    result = runner.invoke(
        app, ["lifecycle", "operations", "--project", str(tmp_path), "--state", "failed", "--json"]
    )
    assert json.loads(result.stdout) == []
    result = runner.invoke(
        app, ["lifecycle", "operations", "--project", str(tmp_path), "--state", "bogus"]
    )
    assert result.exit_code == 2


# ── follow-up: recorded remote, operator resolution, CLI exit codes ─────────────────────────────


def test_operation_records_the_remote_that_sent_it(tmp_path: Path) -> None:
    create_pr(tmp_path, "A", "feature/a", "k-a", mode="local")
    create_pr(tmp_path, "B", "feature/b", "k-b", remote=FakeRemote())
    a, b = _ops(tmp_path)
    assert (a.remote, b.remote) == ("local", "custom")
    transition_issue(tmp_path, "P-1", "Done", "k-t", mode="local")
    assert _ops(tmp_path)[2].remote == "local"


def test_reconcile_uses_the_recorded_remote_unless_a_mode_is_given(tmp_path: Path) -> None:
    # Sent to Bitbucket (no lookup): a local PR on the same branch must not confirm it by default.
    live = FakeRemote(can_lookup=False, commit_then_raise=1)
    create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=live)
    (op,) = _ops(tmp_path)
    OperationJournal(tmp_path).put(op.model_copy(update={"remote": "bitbucket"}))
    LocalScmRemote(tmp_path).create_pr("Fix", "feature/g-17")
    runner = CliRunner()
    result = runner.invoke(app, ["lifecycle", "reconcile", "--project", str(tmp_path), "--json"])
    assert result.exit_code == 1, result.output
    assert ReconcileReport.model_validate_json(result.stdout).items[0].after == "ambiguous"
    # An explicit --mode overrides the recorded remote.
    result = runner.invoke(
        app, ["lifecycle", "reconcile", "--mode", "local", "--project", str(tmp_path), "--json"]
    )
    assert result.exit_code == 0, result.output
    assert ReconcileReport.model_validate_json(result.stdout).items[0].after == "confirmed"


def _ambiguous(
    tmp_path: Path, branch: str = "feature/g-17", key: str = "idem-1"
) -> ConnectorOperation:
    create_pr(
        tmp_path, "Fix", branch, key, remote=FakeRemote(can_lookup=False, commit_then_raise=1)
    )
    return next(o for o in _ops(tmp_path) if o.target == branch)


def test_cli_resolve_confirms_an_ambiguous_operation_by_operator(tmp_path: Path) -> None:
    op = _ambiguous(tmp_path)
    result = CliRunner().invoke(
        app,
        [
            "lifecycle", "reconcile", "--project", str(tmp_path), "--json",
            "--resolve", f"{op.operation_key[:12]}=PR-77",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    (item,) = ReconcileReport.model_validate_json(result.stdout).items
    assert (item.before, item.after, item.pr_id) == ("ambiguous", "confirmed", "PR-77")
    (after,) = _ops(tmp_path)
    assert after.state == "confirmed" and after.receipt is not None
    assert after.receipt["pr_id"] == "PR-77"
    assert after.receipt["resolved_by"] == "operator"
    assert after.receipt["resolved_at"]
    replay = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=FakeRemote())
    assert (replay["status"], replay["pr_id"]) == ("idempotent_replay", "PR-77")


def test_cli_not_created_marks_an_ambiguous_operation_failed_for_a_retry(tmp_path: Path) -> None:
    _ambiguous(tmp_path)
    result = CliRunner().invoke(
        app, ["lifecycle", "reconcile", "--project", str(tmp_path), "--not-created", "idem-1"]
    )
    assert result.exit_code == 0, result.output
    (after,) = _ops(tmp_path)
    assert after.state == "failed"
    assert "operator" in (after.error or "")
    remote = FakeRemote()
    retry = create_pr(tmp_path, "Fix", "feature/g-17", "idem-1", remote=remote)
    assert retry["status"] == "created" and remote.create_calls == 1


@pytest.mark.parametrize(
    "args",
    [
        ["--resolve", "unknown-key=PR-1"],  # unknown key
        ["--resolve", "no-equals-sign"],  # malformed
        ["--resolve", "idem-1="],  # empty PR id
        ["--not-created", "idem-ok"],  # not ambiguous (confirmed)
        ["--resolve", "idem-1=PR-1", "--key", "idem-1"],  # cannot combine with a lookup run
    ],
)
def test_cli_resolve_and_not_created_refuse_bad_keys(tmp_path: Path, args: list[str]) -> None:
    _ambiguous(tmp_path)
    create_pr(tmp_path, "Ok", "feature/ok", "idem-ok", remote=FakeRemote())
    before = [o.model_dump() for o in _ops(tmp_path)]
    result = CliRunner().invoke(app, ["lifecycle", "reconcile", "--project", str(tmp_path), *args])
    assert result.exit_code == 2, result.output
    assert "error:" in result.stderr
    assert [o.model_dump() for o in _ops(tmp_path)] == before


def test_resolve_refuses_an_ambiguous_prefix_and_accepts_a_unique_one(tmp_path: Path) -> None:
    from ananke.plexus.lifecycle.operations import resolve_operation_key

    a = _ambiguous(tmp_path, "feature/a", "k-a")
    b = _ambiguous(tmp_path, "feature/b", "k-b")
    journal = OperationJournal(tmp_path)
    for op, key in ((a, "abcdef0123" + "1" * 54), (b, "abcdef0123" + "2" * 54)):
        journal.put(op.model_copy(update={"operation_key": key}))
    journal.put(a.model_copy(update={"operation_key": "abcdef0123" + "1" * 54}))
    ops = [o for o in journal.all() if o.operation_key.startswith("abcdef")]
    assert len(ops) == 2
    with pytest.raises(ValueError, match="matches more than one"):
        resolve_operation_key(ops, "abcdef0123")
    assert resolve_operation_key(ops, "abcdef01231").target == "feature/a"
    assert resolve_operation_key(ops, "k-b").target == "feature/b"
    with pytest.raises(ValueError, match="no operation"):
        resolve_operation_key(ops, "abc")  # too short to be a prefix


def test_cli_pr_create_passes_requirement_and_plan_digest_and_exits_1_when_not_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    base = [
        "lifecycle",
        "pr-create",
        "--title",
        "T",
        "--branch",
        "feature/t",
        "--project",
        str(tmp_path),
    ]
    result = runner.invoke(
        app,
        [
            *base,
            "--idempotency-key",
            "k",
            "--mode",
            "local",
            "--requirement",
            "GUIDE-17",
            "--plan-digest",
            "abc",
        ],
    )
    assert result.exit_code == 0, result.output
    (op,) = _ops(tmp_path)
    assert (op.requirement, op.plan_digest) == ("GUIDE-17", "abc")
    # An unknown outcome on a remote without lookup is not ok: exit 1.
    _live_app(tmp_path)
    monkeypatch.setattr(
        "ananke.plexus.lifecycle.adapters.json_request",
        lambda **kw: {"ok": False, "status": 0, "error": "timed out"},
    )
    result = runner.invoke(
        app, [*base[:5], "feature/u", *base[6:], "--idempotency-key", "u", "--mode", "remote-live"]
    )
    assert result.exit_code == 1, result.output
    assert "ambiguous" in result.stdout


def test_cli_issue_transition_passes_requirement_and_exits_1_when_not_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    base = [
        "lifecycle",
        "issue-transition",
        "--issue",
        "P-1",
        "--to",
        "Done",
        "--project",
        str(tmp_path),
    ]
    result = runner.invoke(
        app,
        [
            *base,
            "--idempotency-key",
            "k",
            "--mode",
            "local",
            "--requirement",
            "R",
            "--plan-digest",
            "p",
        ],
    )
    assert result.exit_code == 0, result.output
    (op,) = _ops(tmp_path)
    assert (op.requirement, op.plan_digest) == ("R", "p")

    def boom(*args: Any, **kwargs: Any) -> dict[str, str]:
        raise TimeoutError("lost")

    monkeypatch.setattr("ananke.plexus.lifecycle.issues.remote_transition_issue", boom)
    result = runner.invoke(
        app,
        ["lifecycle", "issue-transition", "--issue", "P-2", "--to", "Done", "--project", str(tmp_path),
         "--idempotency-key", "k2", "--mode", "remote-live"],
    )  # fmt: skip
    assert result.exit_code == 1, result.output
    assert "outcome_unknown" in result.stdout
