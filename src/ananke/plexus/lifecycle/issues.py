"""Issue transitions through the connector-operation journal.

A transition to a named state is safe to repeat, so an unknown outcome or a failure is sent again on the next
call, while a confirmed transition replays. See :mod:`ananke.plexus.lifecycle.operations`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ananke.plexus.lifecycle.adapters import remote_transition_issue, resolve_mode
from ananke.plexus.lifecycle.operations import submit
from ananke.plexus.lifecycle.store import legacy_result


def _strings(values: Mapping[str, Any]) -> dict[str, str]:
    return {str(k): str(v) for k, v in values.items() if v is not None}


def transition_issue(
    repository_root: Path,
    issue_key: str,
    target_state: str,
    idem_key: str,
    mode: str = "auto",
    *,
    requirement: str = "",
    plan_digest: str = "",
) -> dict[str, str]:
    """Transition ``issue_key`` to ``target_state`` once per derived operation key (``idem_key`` is the fallback
    key). ``status`` is the remote's answer, ``idempotent_replay`` for a confirmed transition, or
    ``outcome_unknown`` when the call raised (the next call sends it again)."""
    selected_mode, mode_reason = resolve_mode(repository_root, mode)

    def call() -> dict[str, str]:
        if selected_mode in {"remote-dry-run", "remote-live"}:
            return remote_transition_issue(
                repository_root, issue_key, target_state, execution_mode=selected_mode
            )
        return {"status": "transitioned", "issue": issue_key, "state": target_state}

    if selected_mode == "remote-dry-run":
        return {**call(), "mode": selected_mode, "mode_reason": mode_reason}

    outcome = submit(
        repository_root,
        action="transition_issue",
        target=f"{issue_key}->{target_state}",
        call=call,
        lookup=None,
        can_lookup=False,
        retry_safe=True,
        fallback_key=idem_key or None,
        requirement=requirement,
        plan_digest=plan_digest,
        legacy=lambda: legacy_result(repository_root, idem_key, "issue_transition"),
        remote_name="jira" if selected_mode == "remote-live" else "local",
    )
    response: dict[str, str] = {"issue": issue_key, "state": target_state}
    response.update(_strings(outcome.result))
    response["status"] = outcome.status
    response["operation_key"] = outcome.operation.operation_key
    response["operation_state"] = outcome.operation.state
    response["mode"] = selected_mode
    response["mode_reason"] = mode_reason
    return response
