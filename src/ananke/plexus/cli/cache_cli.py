"""``ananke context cache``: the shared, content-keyed graph cache (docs/reference/graph-first.md §1.1).

Registered under ``context`` in :mod:`ananke.plexus.cli.app`. Thin delegates to :mod:`ananke.plexus.graph.fragments`
(built in wave 1, P1 Cache). Exit 0; 2 on usage.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer

cache_app = typer.Typer(help="The graph cache shared by every worktree of this repository")
_PROJECT = typer.Option(Path("."), "--project", help="Repository root")


@cache_app.command("status")
def status(project: Path = _PROJECT) -> None:
    """Where the shared cache is, how many fragments it holds and how big it is."""
    from ananke.plexus.graph.fragments import cache_status

    typer.echo(json.dumps(cache_status(project), indent=1))


@cache_app.command("prune")
def prune(
    project: Path = _PROJECT,
    older_than: str = typer.Option(
        "30d", "--older-than", help="Drop fragments not used for this long, such as 30d"
    ),
) -> None:
    """Drop fragments no worktree has used for a while."""
    from ananke.plexus.graph.fragments import cache_prune

    days = older_than.removesuffix("d")
    if not days.isdigit():
        typer.echo("error: --older-than takes days, such as 30d (INVALID_REQUEST)", err=True)
        raise typer.Exit(2)
    typer.echo(json.dumps(cache_prune(project, older_than_days=int(days)), indent=1))


@cache_app.command("clear")
def clear(project: Path = _PROJECT) -> None:
    """Remove this repository's shared cache. Graphs are rebuilt on the next question."""
    from ananke.plexus.graph.fragments import cache_clear

    typer.echo(json.dumps(cache_clear(project), indent=1))
