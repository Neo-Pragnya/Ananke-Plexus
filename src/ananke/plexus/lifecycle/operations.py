"""Connector operations with intent written first, so a lost acknowledgement is reconciled, not repeated.

An operation's key is derived, not caller-supplied: ``operation_key = sha256(canonical_json([project,
requirement, plan_digest, action, target]))``; ``--idempotency-key`` stays as a fallback key. States::

    intended → attempted → confirmed
                         → failed      (a real failure: retried on the next attempt, never replayed)
                         → ambiguous   (the outcome is unknown and the remote offers no lookup)

The journal is ``.ananke/state/operations.json``, written atomically (temporary file, then replace) under a file
lock. ``create_pr`` and ``transition_issue`` (``lifecycle/scm.py``, ``issues.py``) write intent before the remote
call and, on retry, look the result up (``ScmRemote.find_pr``) before creating again.

An ``attempted`` operation whose remote call raised (or returned a live error with no status or a 5xx) has an
unknown outcome. With a lookup (the local remote) the next submit or ``ananke lifecycle reconcile`` asks the remote
first and confirms the PR it finds; without one (Bitbucket in this release) the operation is ``ambiguous`` and is
never created again on a guess. A dry run has no remote effect and is not journalled. An operation recorded in the
older ``lifecycle.json`` under the same idempotency key is honoured once (a success replays; a failure is retried).

Needs neither package. Owner: **WP-C**.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ananke.plexus.tensegrity.models import canonical_sha256

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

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
    remote: str | None = Field(
        default=None,
        description="The remote that sent it: local, bitbucket, jira or custom (None: journalled before 0.3.47).",
    )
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


JOURNAL_SCHEMA: Final = "ananke.lifecycle.operations/1"
LOCAL_SCM_FILE = "local-scm.json"
LOCKS_DIR = "locks"

#: Remote answers that mean the remote did not do it (a definite failure): the next attempt calls the remote again.
FAILED_STATUSES: Final = frozenset(
    {"remote_live_error", "policy_blocked", "circuit_open", "missing_credentials", "failed"}
)
#: Answers with no remote effect to deduplicate: not journalled.
DRY_RUN_STATUSES: Final = frozenset({"remote_dry_run"})


class OperationKeyError(ValueError):
    """A key given by a person that names no operation, more than one, or one in the wrong state."""

    code = "INVALID_INPUT"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class OperationJournalError(ValueError):
    """The journal file exists but cannot be read. Never treated as an empty journal: that would forget what was
    already sent and create it again."""

    code = "INVALID_INPUT"

    def __init__(self, message: str, path: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.path = path


def _now() -> datetime:
    return datetime.now(tz=UTC)


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """An exclusive lock across threads and processes (``flock``; ``msvcrt.locking`` on Windows). The OS releases
    it if the holder dies, so a crash leaves nothing stale."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        else:  # pragma: no cover - Windows
            import msvcrt  # type: ignore[unreachable,unused-ignore]

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)  # type: ignore[attr-defined,unused-ignore]
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_UN)
            else:  # pragma: no cover - Windows
                handle.seek(0)  # type: ignore[unreachable,unused-ignore]
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined,unused-ignore]


def write_json_atomic(path: Path, payload: Any, *, sort_keys: bool = True) -> None:
    """Write JSON to a temporary file in the same directory, flush it to disk, then replace ``path``: a reader
    sees the old file or the new one, never a partial write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=sort_keys) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def operation_key(
    project: str, requirement: str, plan_digest: str, action: str, target: str
) -> str:
    """The derived key (see the module docstring)."""
    return canonical_sha256([project, requirement, plan_digest, action, target])


class OperationJournal:
    """The atomic journal of one repository."""

    def __init__(self, repository_root: Path) -> None:
        self.repository_root = repository_root
        self.path = repository_root / ".ananke" / "state" / OPERATIONS_FILE

    @property
    def _lock_path(self) -> Path:
        return self.path.with_name(self.path.name + ".lock")

    def _read(self) -> list[ConnectorOperation]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("operations"), list):
                raise TypeError("expected an object with an operations list")
            return [ConnectorOperation.model_validate(item) for item in data["operations"]]
        except (
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            TypeError,
            ValidationError,
        ) as exc:
            raise OperationJournalError(
                f"cannot read the operation journal {self.path}: {exc}", str(self.path)
            ) from exc

    def all(self) -> list[ConnectorOperation]:
        """Every operation, oldest first."""
        return sorted(self._read(), key=lambda op: (op.created_at, op.operation_key))

    def get(self, key: str) -> ConnectorOperation | None:
        """By ``operation_key`` or ``fallback_key``."""
        ops = self._read()
        found = next((op for op in ops if op.operation_key == key), None)
        if found is None:
            found = next((op for op in ops if op.fallback_key == key), None)
        return found

    def put(self, operation: ConnectorOperation) -> None:
        """Insert or replace, atomically."""
        with file_lock(self._lock_path):
            ops = [op for op in self._read() if op.operation_key != operation.operation_key]
            ops.append(operation)
            ops.sort(key=lambda op: (op.created_at, op.operation_key))
            write_json_atomic(
                self.path,
                {
                    "schema": JOURNAL_SCHEMA,
                    "operations": [op.model_dump(mode="json") for op in ops],
                },
            )

    def lock(self, key: str) -> AbstractContextManager[None]:
        """Hold one operation exclusively, across threads and processes, for a whole submit or reconcile: a second
        submitter waits and then sees the first one's outcome instead of calling the remote again."""
        return file_lock(self.path.parent / LOCKS_DIR / f"{key}.lock")


class LocalScmRemote:
    """The local remote: pull requests recorded in ``.ananke/state/local-scm.json``. It can look a PR up by branch,
    so an attempt with an unknown outcome is always reconciled."""

    can_lookup = True
    name = "local"

    def __init__(self, repository_root: Path) -> None:
        self.repository_root = repository_root
        self.path = repository_root / ".ananke" / "state" / LOCAL_SCM_FILE

    def pull_requests(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        prs = data.get("pull_requests", []) if isinstance(data, dict) else []
        return [dict(p) for p in prs if isinstance(p, dict)]

    def find_pr(self, branch: str) -> dict[str, Any] | None:
        return next((p for p in self.pull_requests() if p.get("branch") == branch), None)

    def create_pr(self, title: str, branch: str) -> dict[str, Any]:
        with file_lock(self.path.with_name(self.path.name + ".lock")):
            prs = self.pull_requests()
            pr = {"pr_id": f"PR-{len(prs) + 1}", "title": title, "branch": branch}
            prs.append(pr)
            write_json_atomic(self.path, {"pull_requests": prs})
        return {"status": "created", **pr}


class BitbucketRemote:
    """The live Bitbucket remote (``remote-live``). It has no lookup in this release, so an attempt whose outcome
    is unknown (a timeout, a 5xx after the request was sent) becomes ``ambiguous`` for a person to reconcile."""

    can_lookup = False
    name = "bitbucket"

    def __init__(self, repository_root: Path, execution_mode: str = "remote-live") -> None:
        self.repository_root = repository_root
        self.execution_mode = execution_mode

    def find_pr(self, branch: str) -> dict[str, Any] | None:
        raise NotImplementedError("the Bitbucket remote has no pull-request lookup in this release")

    def create_pr(self, title: str, branch: str) -> dict[str, Any]:
        from ananke.plexus.lifecycle.adapters import remote_create_pr

        return dict(
            remote_create_pr(
                self.repository_root, title, branch, execution_mode=self.execution_mode
            )
        )


def remote_for(repository_root: Path, mode: str = "auto") -> ScmRemote | None:
    """The configured SCM remote for ``mode`` (``local`` gives the local remote); None when none is configured."""
    from ananke.plexus.lifecycle.adapters import resolve_mode

    selected, _reason = resolve_mode(repository_root, mode)
    if selected == "local":
        return LocalScmRemote(repository_root)
    if selected == "remote-live":
        return BitbucketRemote(repository_root)
    return None  # remote-dry-run makes no remote effect, so there is nothing to look up


def project_name(repository_root: Path) -> str:
    """The project part of the derived key: ``[project] name`` from the configuration, else the folder name."""
    try:
        from ananke.plexus.config.loader import load_config

        name = load_config(repository_root).project.name
    except Exception:  # an unreadable configuration must not block a connector call
        name = ""
    return name or repository_root.resolve().name


def outcome_unknown(result: Mapping[str, Any]) -> bool:
    """A live error after the request may have reached the remote (no HTTP status, or a 5xx): the remote may
    have done it."""
    if result.get("status") != "remote_live_error":
        return False
    try:
        code = int(str(result.get("http_status", "0")))
    except ValueError:
        code = 0
    return code == 0 or code >= 500


def _new_operation(
    key: str,
    fallback_key: str | None,
    project: str,
    requirement: str,
    plan_digest: str,
    action: OperationAction,
    target: str,
    remote: str | None = None,
) -> ConnectorOperation:
    now = _now()
    return ConnectorOperation(
        operation_key=key,
        fallback_key=fallback_key,
        project=project,
        requirement=requirement,
        plan_digest=plan_digest,
        action=action,
        target=target,
        state="intended",
        attempts=0,
        remote=remote,
        created_at=now,
        updated_at=now,
    )


def _update(
    journal: OperationJournal, op: ConnectorOperation, **changes: Any
) -> ConnectorOperation:
    updated = op.model_copy(update={**changes, "updated_at": _now()})
    journal.put(updated)
    return updated


@dataclass(frozen=True)
class Submission:
    """What one submit did: the operation as journalled afterwards and the status reported to the caller."""

    operation: ConnectorOperation
    status: str
    result: dict[str, Any]
    reconciled: bool = False


def submit(
    repository_root: Path,
    *,
    action: OperationAction,
    target: str,
    call: Callable[[], Mapping[str, Any]],
    lookup: Callable[[], Mapping[str, Any] | None] | None,
    can_lookup: bool,
    retry_safe: bool,
    fallback_key: str | None = None,
    requirement: str = "",
    plan_digest: str = "",
    legacy: Callable[[], Mapping[str, Any] | None] | None = None,
    remote_name: str | None = None,
) -> Submission:
    """Run one connector operation exactly once per derived key.

    Under the operation's lock: a ``confirmed`` operation replays its receipt; an ``attempted`` or ``ambiguous``
    one is looked up first (``lookup``) and confirmed when the remote has it; a ``failed`` or ``intended`` one is
    sent again. Before the remote call the journal says ``attempted``; afterwards ``confirmed``, ``failed``, or,
    when the outcome is unknown, ``attempted`` (lookup available, or ``retry_safe``) or ``ambiguous``.

    ``retry_safe`` marks an action that may be repeated without a second effect (an issue transition to a named
    state): its unknown outcome is simply sent again. ``legacy`` reads an older ``lifecycle.json`` entry under the
    fallback key so an operation recorded before the journal existed is not created twice. ``remote_name`` is
    recorded on the operation (``ConnectorOperation.remote``) each time it is sent.
    """
    project = project_name(repository_root)
    key = operation_key(project, requirement, plan_digest, action, target)
    journal = OperationJournal(repository_root)
    with journal.lock(key):
        op = journal.get(key)
        if op is None and fallback_key:
            op = journal.get(fallback_key)
        if op is None:
            op = _new_operation(
                key, fallback_key, project, requirement, plan_digest, action, target, remote_name
            )
            old = legacy() if legacy is not None else None
            if old is not None:
                status = str(old.get("status", ""))
                if status and status not in FAILED_STATUSES and status not in DRY_RUN_STATUSES:
                    op = op.model_copy(update={"state": "confirmed", "receipt": dict(old)})
                    journal.put(op)
                    return Submission(op, "idempotent_replay", dict(old))
            journal.put(op)  # intent, before anything is sent

        if op.state == "confirmed":
            return Submission(op, "idempotent_replay", dict(op.receipt or {}))

        if op.state in ("attempted", "ambiguous") and not retry_safe:
            if not can_lookup or lookup is None:
                op = _update(journal, op, state="ambiguous")
                return Submission(op, "ambiguous", {})
            found = lookup()
            if found is not None:
                op = _update(journal, op, state="confirmed", receipt=dict(found), error=None)
                return Submission(op, "idempotent_replay", dict(found), reconciled=True)
            # The remote does not have it: the earlier attempt did not land, so send it again.

        op = _update(
            journal,
            op,
            state="attempted",
            attempts=op.attempts + 1,
            remote=remote_name or op.remote,
        )
        try:
            result = dict(call())
        except Exception as exc:  # the remote may or may not have acted
            unknown_state: OperationState = (
                "attempted" if (can_lookup or retry_safe) else "ambiguous"
            )
            op = _update(journal, op, state=unknown_state, error=f"{type(exc).__name__}: {exc}")
            return Submission(op, "outcome_unknown", {"error": op.error or ""})

        status = str(result.get("status", ""))
        if outcome_unknown(result):
            # A repeatable action is simply sent again; otherwise look it up next time, or leave it to a person.
            unknown: OperationState = (
                "failed" if retry_safe else ("attempted" if can_lookup else "ambiguous")
            )
            op = _update(journal, op, state=unknown, error=str(result.get("error", status)))
        elif status in FAILED_STATUSES:
            op = _update(journal, op, state="failed", error=str(result.get("error", status)))
        else:
            op = _update(journal, op, state="confirmed", receipt=result, error=None)
        return Submission(op, status, result)


def _recorded_remote(
    repository_root: Path, op: ConnectorOperation, default: ScmRemote | None
) -> ScmRemote | None:
    if op.remote is None:
        return default
    if op.remote == LocalScmRemote.name:
        return LocalScmRemote(repository_root)
    if op.remote == BitbucketRemote.name:
        return BitbucketRemote(repository_root)
    return None  # a remote Plexus cannot rebuild (a custom one): no lookup


def resolve_operation_key(ops: Sequence[ConnectorOperation], key: str) -> ConnectorOperation:
    """The one operation ``key`` names: its operation key or idempotency key, or a unique operation-key prefix of 8
    or more characters (``ananke lifecycle operations`` shows 12). Raises :class:`OperationKeyError`."""
    exact = [op for op in ops if key in (op.operation_key, op.fallback_key)]
    if len(exact) == 1:
        return exact[0]
    matches = exact or (
        [op for op in ops if op.operation_key.startswith(key)] if len(key) >= 8 else []
    )
    if not matches:
        raise OperationKeyError(f"no operation matches {key}")
    if len(matches) > 1:
        shown = ", ".join(op.operation_key[:12] for op in matches)
        raise OperationKeyError(f"{key} matches more than one operation: {shown}")
    return matches[0]


def resolve_by_operator(
    repository_root: Path, resolutions: Sequence[tuple[str, str | None]]
) -> ReconcileReport:
    """A person's way out of ``ambiguous``. Each ``(key, pr_id)`` confirms the operation with ``pr_id`` (the
    receipt records ``resolved_by: operator`` and ``resolved_at``); ``(key, None)`` states it was not created and
    marks it ``failed``, so the next submit calls the remote again. Every key is checked first (it must name exactly
    one ``ambiguous`` operation, once); nothing is written unless all are valid. Raises :class:`OperationKeyError`."""
    journal = OperationJournal(repository_root)
    ops = journal.all()
    chosen: list[tuple[ConnectorOperation, str | None]] = []
    for key, pr_id in resolutions:
        op = resolve_operation_key(ops, key)
        if op.state != "ambiguous":
            raise OperationKeyError(
                f"operation {op.operation_key[:12]} is {op.state}, not ambiguous: nothing to resolve"
            )
        if any(c.operation_key == op.operation_key for c, _ in chosen):
            raise OperationKeyError(f"operation {op.operation_key[:12]} is named twice")
        if pr_id is not None and not pr_id.strip():
            raise OperationKeyError(f"an empty PR id for {key}")
        chosen.append((op, pr_id))
    items: list[ReconcileItem] = []
    for op, pr_id in chosen:
        with journal.lock(op.operation_key):
            current = journal.get(op.operation_key) or op
            if current.state != "ambiguous":
                raise OperationKeyError(
                    f"operation {op.operation_key[:12]} became {current.state} meanwhile"
                )
            stamp = _now().isoformat()
            if pr_id is not None:
                receipt = {"pr_id": pr_id, "resolved_by": "operator", "resolved_at": stamp}
                updated = _update(journal, current, state="confirmed", receipt=receipt, error=None)
                detail = "resolved by an operator with the PR id given"
            else:
                updated = _update(
                    journal, current, state="failed", error=f"not created (operator, {stamp})"
                )
                detail = "an operator states it was not created; the next submit sends it again"
            items.append(
                ReconcileItem(
                    operation_key=updated.operation_key,
                    before="ambiguous",
                    after=updated.state,
                    pr_id=pr_id,
                    detail=detail,
                )
            )
    return ReconcileReport(items=items)


def list_operations(
    repository_root: Path, *, state: OperationState | None = None
) -> list[ConnectorOperation]:
    """Journalled operations, oldest first, optionally of one state."""
    ops = OperationJournal(repository_root).all()
    return [op for op in ops if state is None or op.state == state]


def _selected(ops: Sequence[ConnectorOperation], keys: Sequence[str]) -> list[ConnectorOperation]:
    if not keys:
        return [op for op in ops if op.state in ("attempted", "ambiguous")]
    chosen: list[ConnectorOperation] = []
    for key in keys:
        exact = [op for op in ops if key in (op.operation_key, op.fallback_key)]
        matches = exact or (
            [op for op in ops if op.operation_key.startswith(key)] if len(key) >= 8 else []
        )
        if len(matches) == 1 and matches[0] not in chosen:
            chosen.append(matches[0])
    return chosen


def reconcile(
    repository_root: Path,
    *,
    remote: ScmRemote | None = None,
    keys: Sequence[str] = (),
    recorded: bool = False,
) -> ReconcileReport:
    """Resolve every ``attempted`` or ``ambiguous`` operation (or only ``keys``): a remote lookup that finds the
    result confirms it with its ``pr_id``; a remote without lookup leaves it ``ambiguous``.

    ``keys`` match an operation key, an idempotency key, or a unique operation-key prefix of 8 or more characters.
    A lookup that finds nothing marks the attempt ``failed``, so the next submit sends it again. An issue
    transition is safe to repeat and is left ``attempted`` for the next submit.

    With ``recorded`` (what ``ananke lifecycle reconcile`` does unless ``--mode`` is given), an operation is looked up
    in the remote that sent it (``ConnectorOperation.remote``): ``local`` in the local remote; ``bitbucket`` and any
    other named remote have no lookup. Only an operation journalled before the field existed uses ``remote``.
    """
    journal = OperationJournal(repository_root)
    items: list[ReconcileItem] = []
    for chosen in _selected(journal.all(), keys):
        with journal.lock(chosen.operation_key):
            op = journal.get(chosen.operation_key) or chosen
            before = op.state
            pr_id: str | None = None
            lookup_remote = _recorded_remote(repository_root, op, remote) if recorded else remote
            if op.state not in ("attempted", "ambiguous"):
                detail = f"nothing to reconcile: the operation is {op.state}"
            elif op.action == "transition_issue":
                detail = "a transition to a named state is safe to repeat: the next issue-transition sends it again"
            elif lookup_remote is None or not lookup_remote.can_lookup:
                op = _update(journal, op, state="ambiguous")
                detail = (
                    "no remote lookup is available: check the remote for a PR from "
                    f"{op.target} and record it, or retry once it is known not to exist"
                )
            else:
                try:
                    found = lookup_remote.find_pr(op.target)
                except Exception as exc:
                    found = None
                    detail = f"lookup failed ({type(exc).__name__}: {exc}); left {op.state}"
                else:
                    if found is not None:
                        op = _update(
                            journal, op, state="confirmed", receipt=dict(found), error=None
                        )
                        pr_id = str(found.get("pr_id", "")) or None
                        detail = "found at the remote; receipt recorded"
                    else:
                        op = _update(journal, op, state="failed")
                        detail = (
                            "the remote has no PR for this branch; the next pr-create creates it"
                        )
            items.append(
                ReconcileItem(
                    operation_key=op.operation_key,
                    before=before,
                    after=op.state,
                    pr_id=pr_id,
                    detail=detail,
                )
            )
    return ReconcileReport(items=items)


__all__ = [
    "FAILED_STATUSES",
    "JOURNAL_SCHEMA",
    "OPERATIONS_FILE",
    "RECONCILE_SCHEMA",
    "BitbucketRemote",
    "ConnectorOperation",
    "LocalScmRemote",
    "OperationAction",
    "OperationJournal",
    "OperationJournalError",
    "OperationKeyError",
    "OperationState",
    "ReconcileItem",
    "ReconcileReport",
    "ScmRemote",
    "Submission",
    "file_lock",
    "list_operations",
    "operation_key",
    "outcome_unknown",
    "project_name",
    "reconcile",
    "remote_for",
    "resolve_by_operator",
    "resolve_operation_key",
    "submit",
    "write_json_atomic",
]
