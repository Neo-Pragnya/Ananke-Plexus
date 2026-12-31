"""The ``ananke`` console script: ``ananke work ...`` starts without loading the rest of the CLI.

The claim-check git hooks call ``ananke work check --hook STAGE`` on every commit and push, so that road must not
pay for importing every sub-command first. Anything else goes to the full application unchanged.
"""

from __future__ import annotations

import sys


def main() -> None:
    from ananke.plexus.calls import counted

    with counted(sys.argv[1:]):
        _run()


def _run() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "work":
        from ananke.plexus.cli.work_cli import work_app

        work_app(args=sys.argv[2:], prog_name="ananke work")
        return
    from ananke.plexus.cli.app import main as full

    full()
