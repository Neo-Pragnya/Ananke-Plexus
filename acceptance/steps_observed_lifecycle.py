"""Steps for features/27_observed_graph_lifecycle.feature: observed-topology rows and connector fault injection.

The fault steps run Python in the build under test: a synthetic remote creates the pull request in the project's
local SCM state and then loses the acknowledgement (a ``TimeoutError``), the one thing the CLI cannot do on purpose.
Everything after that goes through the real ``ananke lifecycle`` commands.
"""

from __future__ import annotations

import json
from typing import Any

from harness import Sandbox, _literal
from pytest_bdd import given, parsers, then

_LOST_ACK = """\
import json, sys
from pathlib import Path
from ananke.plexus.lifecycle.operations import LocalScmRemote
from ananke.plexus.lifecycle.scm import create_pr

branch, key, lookup = sys.argv[1], sys.argv[2], sys.argv[3] == "lookup"
root = Path.cwd()
local = LocalScmRemote(root)


class LostAck:
    # "local" lets a later reconcile look the PR up there; any other name is a remote without lookup.
    name = "local" if lookup else "relay"
    can_lookup = lookup

    def find_pr(self, branch):
        return local.find_pr(branch)

    def create_pr(self, title, branch):
        local.create_pr(title, branch)  # the remote commits the pull request ...
        raise TimeoutError("acknowledgement lost")  # ... and its answer never arrives


print(json.dumps(create_pr(root, "Fix G-17", branch, key, remote=LostAck())))
"""


def _lose_acknowledgement(sandbox: Sandbox, branch: str, key: str, lookup: bool) -> dict[str, Any]:
    script = sandbox.base / "lost_ack.py"
    script.write_text(_LOST_ACK, encoding="utf-8")
    mode = "lookup" if lookup else "nolookup"
    run = sandbox.run(f'python "{script}" "{branch}" "{key}" {mode}')
    assert run.code == 0, f"the fault injection failed\n{run.describe()}"
    result: dict[str, Any] = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["status"] == "outcome_unknown", run.describe()
    return result


@given(
    parsers.parse(
        'the pull request for "{branch}" with idempotency key "{key}" lost its acknowledgement at a remote '
        "that can look it up"
    )
)
def lost_ack_with_lookup(sandbox: Sandbox, branch: str, key: str) -> None:
    assert (
        _lose_acknowledgement(sandbox, branch, key, lookup=True)["operation_state"] == "attempted"
    )


@given(
    parsers.parse(
        'the pull request for "{branch}" with idempotency key "{key}" lost its acknowledgement at a remote '
        "without lookup"
    )
)
def lost_ack_without_lookup(sandbox: Sandbox, branch: str, key: str) -> None:
    assert (
        _lose_acknowledgement(sandbox, branch, key, lookup=False)["operation_state"] == "ambiguous"
    )


@then(
    parsers.re(r"the local remote holds (?P<count>\d+) pull requests? for \"(?P<branch>[^\"]+)\"")
)
def local_remote_holds(sandbox: Sandbox, count: str, branch: str) -> None:
    state = sandbox.project / ".ananke" / "state" / "local-scm.json"
    assert state.exists(), f"no local SCM state at {state}"
    prs = json.loads(state.read_text(encoding="utf-8"))["pull_requests"]
    found = [pr for pr in prs if pr.get("branch") == branch]
    assert len(found) == int(count), f"{len(found)} pull request(s) for {branch}: {prs}"


@then(parsers.parse('the row of span "{span}" at "{field}" equals {value}'))
def span_row_field(sandbox: Sandbox, span: str, field: str, value: str) -> None:
    rows = [r for r in sandbox.json()["rows"] if r.get("span_id") == span]
    assert len(rows) == 1, f"{len(rows)} row(s) for span {span}\n{sandbox.last.describe()}"
    assert field in rows[0], f"no {field!r} in {rows[0]}"
    assert rows[0][field] == _literal(value), (
        f"{span}.{field} = {rows[0][field]!r}, expected {value}"
    )
