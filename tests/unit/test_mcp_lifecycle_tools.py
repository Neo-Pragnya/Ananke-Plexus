"""The MCP lifecycle tools call the real API and go through the operation journal."""

from __future__ import annotations

from pathlib import Path

from ananke.plexus.lifecycle.operations import OperationJournal
from ananke.plexus.mcp.tools import call_tool


def test_mcp_create_pr_goes_through_the_journal(tmp_path: Path) -> None:
    args = {"title": "Fix", "branch": "feature/g-17", "mode": "local", "idempotency_key": "mcp-1"}
    first = call_tool(tmp_path, "ananke.lifecycle.create_pr", args)
    assert first["ok"] is True, first
    details = first["details"]
    assert isinstance(details, dict)
    assert (details["status"], details["pr_id"]) == ("created", "PR-1")
    second = call_tool(tmp_path, "ananke.lifecycle.create_pr", args)
    assert isinstance(second["details"], dict)
    assert (second["details"]["status"], second["details"]["pr_id"]) == (
        "idempotent_replay",
        "PR-1",
    )
    (op,) = OperationJournal(tmp_path).all()
    assert (op.action, op.state, op.fallback_key) == ("create_pr", "confirmed", "mcp-1")


def test_mcp_create_pr_without_an_idempotency_key_uses_the_derived_key(tmp_path: Path) -> None:
    args = {"title": "Fix", "branch": "feature/x", "mode": "local", "requirement": "GUIDE-17"}
    call_tool(tmp_path, "ananke.lifecycle.create_pr", args)
    again = call_tool(tmp_path, "ananke.lifecycle.create_pr", args)
    assert isinstance(again["details"], dict)
    assert again["details"]["status"] == "idempotent_replay"
    (op,) = OperationJournal(tmp_path).all()
    assert op.fallback_key is None and op.requirement == "GUIDE-17"


def test_mcp_transition_issue_goes_through_the_journal(tmp_path: Path) -> None:
    args = {"ticket": "PROJ-1", "transition": "In Progress", "mode": "local"}
    first = call_tool(tmp_path, "ananke.lifecycle.transition_issue", args)
    assert first["ok"] is True, first
    assert isinstance(first["details"], dict)
    assert first["details"]["status"] == "transitioned"
    second = call_tool(tmp_path, "ananke.lifecycle.transition_issue", args)
    assert isinstance(second["details"], dict)
    assert second["details"]["status"] == "idempotent_replay"
    (op,) = OperationJournal(tmp_path).all()
    assert (op.action, op.target) == ("transition_issue", "PROJ-1->In Progress")
