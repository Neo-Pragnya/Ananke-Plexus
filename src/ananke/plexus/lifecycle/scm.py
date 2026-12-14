"""Pull-request creation through the connector-operation journal.

Intent is journalled before the remote call, a retry looks the PR up before creating it again, a real failure is
retried rather than replayed, and a confirmed operation replays its receipt with the PR id. See
:mod:`ananke.plexus.lifecycle.operations`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ananke.plexus.lifecycle.adapters import remote_create_pr, resolve_mode
from ananke.plexus.lifecycle.operations import (
    BitbucketRemote,
    LocalScmRemote,
    ScmRemote,
    submit,
)
from ananke.plexus.lifecycle.store import legacy_result


def _strings(values: Mapping[str, Any]) -> dict[str, str]:
    return {str(k): str(v) for k, v in values.items() if v is not None}


def create_pr(
    repository_root: Path,
    title: str,
    branch: str,
    idem_key: str,
    mode: str = "auto",
    *,
    requirement: str = "",
    plan_digest: str = "",
    remote: ScmRemote | None = None,
) -> dict[str, str]:
    """Create a PR for ``branch`` once per derived operation key (``idem_key`` is the fallback key).

    ``status`` is the remote's answer (``created``, ``remote_live_success``, ``remote_live_error``, ...), or
    ``idempotent_replay`` (confirmed earlier, or found by a lookup after a lost acknowledgement: then
    ``reconciled`` is ``true``), ``outcome_unknown`` (the call raised) or ``ambiguous`` (the outcome is unknown and
    the remote has no lookup: nothing is created). ``pr_id`` is present whenever the remote gave one.
    """
    if remote is not None:
        selected_mode, mode_reason = "custom", "explicit-remote"
    else:
        selected_mode, mode_reason = resolve_mode(repository_root, mode)
        if selected_mode == "remote-dry-run":
            # No remote effect, so nothing to journal or deduplicate.
            result = remote_create_pr(repository_root, title, branch, execution_mode=selected_mode)
            return {**result, "mode": selected_mode, "mode_reason": mode_reason}
        remote = (
            BitbucketRemote(repository_root, selected_mode)
            if selected_mode == "remote-live"
            else LocalScmRemote(repository_root)
        )
    chosen = remote
    outcome = submit(
        repository_root,
        action="create_pr",
        target=branch,
        call=lambda: chosen.create_pr(title, branch),
        lookup=lambda: chosen.find_pr(branch),
        can_lookup=bool(chosen.can_lookup),
        retry_safe=False,
        fallback_key=idem_key or None,
        requirement=requirement,
        plan_digest=plan_digest,
        legacy=lambda: legacy_result(repository_root, idem_key, "create_pr"),
        remote_name=str(getattr(chosen, "name", "custom")),
    )
    response: dict[str, str] = {"title": title, "branch": branch}
    response.update(_strings(outcome.result))
    response["status"] = outcome.status
    if outcome.reconciled:
        response["reconciled"] = "true"
    response["operation_key"] = outcome.operation.operation_key
    response["operation_state"] = outcome.operation.state
    response["mode"] = selected_mode
    response["mode_reason"] = mode_reason
    return response
