"""Connector operations with intent written first, so a lost acknowledgement is reconciled, not repeated.

An operation's key is derived, not caller-supplied: ``operation_key = sha256(canonical_json([project,
requirement, plan_digest, action, target]))``; ``--idempotency-key`` stays as a fallback key. States::

    intended → attempted → confirmed
                         → failed      (a real failure: retried on the next attempt, never replayed)
                         → ambiguous   (the outcome is unknown and the remote offers no lookup)

The journal is ``.ananke/state/operations.json``, written atomically (temporary file, then replace) under a file
lock. ``create_pr`` and ``transition_issue`` (``lifecycle/scm.py``, ``issues.py``) write intent before the remote
call and, on retry, look the result up (``ScmRemote.find_pr``) before creating again.

Needs neither package. Owner: **WP-C**. Bodies raise ``NotImplementedError("WP-C")`` until WP-C lands; models and
signatures are frozen.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

OPERATIONS_FILE = "operations.json"
RECONCILE_SCHEMA: Final = "ananke.lifecycle.reconcile/1"

OperationState = Literal["intended", "attempted", "confirmed", "failed", "ambiguous"]
OperationAction = Literal["create_pr", "transition_issue"]


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", serialize_by_alias=True, validate_by_name=True, validate_by_alias=True
    )


class ConnectorOperation(_Model):
    """One journalled operation. ``receipt`` holds the remote's answer verbatim once known (``pr_id`` for a PR)."""

    operation_key: str
    fallback_key: str | None = Field(
        default=None, description="The caller's --idempotency-key, if given."
    )
    project: str
    requirement: str
    plan_digest: str
    action: OperationAction
    target: str = Field(
        description="Branch for create_pr; issue key and target state for transition_issue."
    )
    state: OperationState
    attempts: int = Field(description="Remote calls made so far.")
    receipt: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class ReconcileItem(_Model):
    operation_key: str
    before: OperationState
    after: OperationState
    pr_id: str | None = None
    detail: str = ""


class ReconcileReport(_Model):
    """``ananke.lifecycle.reconcile/1``."""

    schema_: Literal["ananke.lifecycle.reconcile/1"] = Field(
        default=RECONCILE_SCHEMA, alias="schema"
    )
    items: list[ReconcileItem]

    @property
    def ambiguous(self) -> list[str]:
        """Keys still ambiguous after reconciling (they need a person)."""
        return [i.operation_key for i in self.items if i.after == "ambiguous"]


@runtime_checkable
class ScmRemote(Protocol):
    """What reconciliation needs from a source-control remote."""

    can_lookup: bool

    def find_pr(self, branch: str) -> dict[str, Any] | None:
        """The open PR for ``branch`` (``{"pr_id", ...}``), or None."""
        ...

    def create_pr(self, title: str, branch: str) -> dict[str, Any]:
        """Create a PR and return the remote's answer (``{"pr_id", ...}``)."""
        ...


def operation_key(
    project: str, requirement: str, plan_digest: str, action: str, target: str
) -> str:
    """The derived key (see the module docstring)."""
    raise NotImplementedError("WP-C: lifecycle.operations.operation_key")


class OperationJournal:
    """The atomic journal of one repository."""

    def __init__(self, repository_root: Path) -> None:
        self.repository_root = repository_root
        self.path = repository_root / ".ananke" / "state" / OPERATIONS_FILE

    def all(self) -> list[ConnectorOperation]:
        raise NotImplementedError("WP-C: lifecycle.operations.OperationJournal.all")

    def get(self, key: str) -> ConnectorOperation | None:
        """By ``operation_key`` or ``fallback_key``."""
        raise NotImplementedError("WP-C: lifecycle.operations.OperationJournal.get")

    def put(self, operation: ConnectorOperation) -> None:
        """Insert or replace, atomically."""
        raise NotImplementedError("WP-C: lifecycle.operations.OperationJournal.put")


def remote_for(repository_root: Path, mode: str = "auto") -> ScmRemote | None:
    """The configured SCM remote for ``mode`` (``local`` gives the local remote); None when none is configured."""
    raise NotImplementedError("WP-C: lifecycle.operations.remote_for")


def list_operations(
    repository_root: Path, *, state: OperationState | None = None
) -> list[ConnectorOperation]:
    """Journalled operations, oldest first, optionally of one state."""
    raise NotImplementedError("WP-C: lifecycle.operations.list_operations")


def reconcile(
    repository_root: Path,
    *,
    remote: ScmRemote | None = None,
    keys: Sequence[str] = (),
) -> ReconcileReport:
    """Resolve every ``attempted`` or ``ambiguous`` operation (or only ``keys``): a remote lookup that finds the
    result confirms it with its ``pr_id``; a remote without lookup leaves it ``ambiguous``."""
    raise NotImplementedError("WP-C: lifecycle.operations.reconcile")


__all__ = [
    "OPERATIONS_FILE",
    "RECONCILE_SCHEMA",
    "ConnectorOperation",
    "OperationAction",
    "OperationJournal",
    "OperationState",
    "ReconcileItem",
    "ReconcileReport",
    "ScmRemote",
    "list_operations",
    "operation_key",
    "reconcile",
    "remote_for",
]
