"""The guard and the board load without the API layer (docs/reference/graph-first.md §3.1: standard library only).

The package ``__init__`` files resolve ``Ananke`` lazily, so every public name keeps working while importing
``ananke.plexus.guard`` or ``ananke.plexus.board`` pulls in none of pydantic, typer, the API or the graph.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

HEAVY = ("pydantic", "typer", "ananke.plexus.api", "ananke.plexus.graph")


def _loaded_after(statement: str) -> list[str]:
    probe = (
        f"{statement}\n"
        "import sys, json\n"
        f"print(json.dumps(sorted(m for m in sys.modules if m in {list(HEAVY)!r} "
        f"or any(m.startswith(h + '.') for h in {list(HEAVY)!r}))))"
    )
    done = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=60
    )
    return list(json.loads(done.stdout.strip().splitlines()[-1]))


@pytest.mark.parametrize(
    "statement",
    [
        "import ananke.plexus.guard",
        "import ananke.plexus.guard.core",
        "import ananke.plexus.guard.clients",
        "import ananke.plexus.guard.shell",
        "from ananke.plexus.guard import main",
        "import ananke.plexus.board.store",
    ],
)
def test_guard_and_board_import_none_of_the_heavy_modules(statement: str) -> None:
    assert _loaded_after(statement) == []


def test_every_name_of_ananke_plexus_still_resolves() -> None:
    import ananke.plexus as plexus
    from ananke.plexus.api import Ananke as Direct
    from ananke.plexus.version import __version__ as version

    assert set(plexus.__all__) == {"Ananke", "__version__"}
    for name in plexus.__all__:
        assert getattr(plexus, name) is not None
    assert plexus.Ananke is Direct
    assert plexus.__version__ == version
    from ananke.plexus import Ananke

    assert Ananke is Direct


def test_every_name_of_ananke_still_resolves() -> None:
    import ananke
    from ananke.plexus.api import Ananke as Direct

    assert set(ananke.__all__) == {"Ananke", "__version__"}
    assert ananke.Ananke is Direct
    from ananke import Ananke, __version__

    assert Ananke is Direct
    assert __version__ == ananke.plexus.__version__


def test_unknown_attribute_still_raises() -> None:
    import ananke
    import ananke.plexus as plexus

    with pytest.raises(AttributeError):
        _ = plexus.NoSuchName  # type: ignore[attr-defined]
    with pytest.raises(AttributeError):
        _ = ananke.NoSuchName  # type: ignore[attr-defined]


def test_star_import_still_gives_ananke() -> None:
    namespace: dict[str, object] = {}
    exec("from ananke.plexus import *", namespace)  # noqa: S102 - fixed text
    assert "Ananke" in namespace and "__version__" in namespace
