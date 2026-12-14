"""A pull request whose acknowledgement is lost still ends as one pull request.

Plexus writes each connector operation to a journal (.ananke/state/operations.json) before it calls the remote.
Here a synthetic remote commits the pull request and then loses its answer: Plexus reports outcome_unknown and keeps
the operation "attempted". reconcile looks the branch up instead of creating it again and confirms the pull
request; a later retry replays it. Needs neither samya nor dhrithi.

    pip install ananke-plexus
    python reconcile_lost_ack.py
"""

import tempfile
from pathlib import Path

from ananke.plexus.lifecycle.operations import OperationJournal, reconcile
from ananke.plexus.lifecycle.scm import create_pr


class LostAnswerRemote:
    """A remote with a lookup. Its first create commits the pull request, then the answer never arrives."""

    can_lookup = True

    def __init__(self) -> None:
        self.prs: list[dict] = []
        self.creates = 0

    def find_pr(self, branch: str) -> dict | None:
        return next((dict(pr) for pr in self.prs if pr["branch"] == branch), None)

    def create_pr(self, title: str, branch: str) -> dict:
        self.creates += 1
        pr = {"pr_id": f"PR-{len(self.prs) + 1}", "title": title, "branch": branch}
        self.prs.append(pr)
        if self.creates == 1:
            raise TimeoutError("acknowledgement lost after the remote committed")
        return {"status": "created", **pr}


remote = LostAnswerRemote()
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    first = create_pr(root, "Fix G-17", "feature/g-17", "g17", remote=remote)
    (op,) = OperationJournal(root).all()
    print(f"create_pr: {first['status']} ({first['error']})")
    print(
        f"journal:   {op.operation_key[:12]} {op.action} {op.target}: {op.state}, attempts {op.attempts}"
    )

    report = reconcile(root, remote=remote)
    for item in report.items:
        print(f"reconcile: {item.before} -> {item.after} ({item.pr_id})")

    again = create_pr(root, "Fix G-17", "feature/g-17", "g17", remote=remote)
    print(
        f"retry:     {again['status']}, pr_id {again['pr_id']}, operation_state {again['operation_state']}"
    )

print(f"pull requests on the remote: {len(remote.prs)}; create calls: {remote.creates}")
