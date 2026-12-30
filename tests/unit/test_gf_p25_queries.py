"""P25: ``context table`` keeps the writers named through a parameter; ``flow --forward`` through the classes that
share an instance.

Scratch repositories under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus import flow as flow_mod
from ananke.plexus.cli.app import app
from ananke.plexus.context import source_state

REPO = Path(__file__).resolve().parents[2]
runner = CliRunner()


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    with nothing_written_into(REPO):
        yield


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def a_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "files")
    return root


# ── 1. table NAME: the writers named through a parameter are kept, and never stale ──────────────────────────

LARDER = {
    "larder/__init__.py": "",
    "larder/names.py": 'BINS = ["flour", "sugar"]\n',
    "larder/store.py": "def sweep(db, bin):\n    db.execute(f'DELETE FROM {bin} WHERE old = 1')\n",
    "larder/morning.py": (
        "from larder.names import BINS\nfrom larder.store import sweep\n\n\n"
        "def morning(db):\n    for b in BINS:\n        sweep(db, b)\n"
    ),
    "larder/evening.py": 'from larder.store import sweep\n\n\ndef evening(db):\n    sweep(db, "salt")\n',
}
ROW = "larder/store.py:1 sweep  writes  table named by parameter bin"


@pytest.fixture
def larder(tmp_path: Path) -> Path:
    return a_repo(tmp_path / "larder", LARDER)


@pytest.fixture
def reads(monkeypatch: Any) -> list[int]:
    """One entry for each time the writers are read from the source instead of the kept file."""
    got: list[int] = []
    real = flow_mod._all_param_writers
    monkeypatch.setattr(
        flow_mod,
        "_all_param_writers",
        lambda *a: got.append(1) or real(*a),  # type: ignore[func-returns-value]
    )
    return got


def written(repo: Path, name: str, *more: str) -> bool:
    """Whether the answer lists the writer named through its parameter (else: no such table)."""
    done = runner.invoke(app, ["context", "table", name, *more, "--project", str(repo)])
    assert done.exit_code in (0, 1), done.output
    found = ROW in done.output
    assert found or f"no SQL table named {name}" in done.output, done.output
    return found


def test_table_keeps_the_parameter_writers_of_every_table(larder: Path, reads: list[int]) -> None:
    assert written(larder, "flour") and written(larder, "salt") and not written(larder, "pepper")
    assert reads == [1]
    kept = json.loads((larder / ".ananke/context/param-tables.json").read_text())
    assert kept["source_state"] == source_state(larder)
    assert [r[3] for r in kept["rows"]] == ["salt", "flour", "sugar"]
    assert git(larder, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    ("rel", "old", "new"),
    [
        ("larder/evening.py", '"salt"', '"pepper"'),  # the caller
        ("larder/names.py", '"flour"', '"pepper"'),  # the constant a caller imports
    ],
)
def test_table_reads_an_edit_between_two_calls(
    larder: Path, reads: list[int], rel: str, old: str, new: str
) -> None:
    before = old.strip('"')
    assert written(larder, before) and not written(larder, "pepper")
    (larder / rel).write_text(LARDER[rel].replace(old, new))
    assert written(larder, "pepper") and not written(larder, before)
    (larder / rel).write_text(LARDER[rel])
    assert written(larder, before) and not written(larder, "pepper")
    assert len(reads) == 3


def test_table_reads_an_edit_of_the_writer_and_a_new_caller(larder: Path) -> None:
    assert written(larder, "salt")
    (larder / "larder/noon.py").write_text(
        'from larder.store import sweep\n\n\ndef noon(db):\n    sweep(db, "oats")\n'
    )
    assert written(larder, "oats")
    (larder / "larder/store.py").write_text("def sweep(db, bin):\n    return db, bin\n")
    assert not written(larder, "salt") and not written(larder, "oats")


def test_table_sees_a_deleted_and_a_renamed_caller(larder: Path) -> None:
    clean = source_state(larder)
    assert written(larder, "salt")
    (larder / "larder/evening.py").unlink()
    assert source_state(larder) != clean
    assert not written(larder, "salt") and written(larder, "flour")
    git(larder, "checkout", "-q", "--", "larder/evening.py")
    assert source_state(larder) == clean and written(larder, "salt")
    git(larder, "mv", "larder/evening.py", "larder/night.py")
    renamed = source_state(larder)
    assert renamed != clean and written(larder, "salt")
    (larder / "larder/night.py").write_text(LARDER["larder/evening.py"].replace("salt", "oats"))
    assert source_state(larder) != renamed
    assert written(larder, "oats") and not written(larder, "salt")


def test_table_at_a_revision_neither_reads_nor_writes_the_kept_rows(
    larder: Path, reads: list[int]
) -> None:
    (larder / "larder/evening.py").write_text(LARDER["larder/evening.py"].replace("salt", "oats"))
    assert written(larder, "salt", "--rev", "HEAD") and not written(larder, "oats", "--rev", "HEAD")
    kept = larder / ".ananke/context/param-tables.json"
    assert not kept.exists()
    assert written(larder, "oats") and not written(larder, "salt")
    saved = kept.read_bytes()
    git(larder, "commit", "-q", "-am", "oats")
    assert written(larder, "salt", "--rev", "HEAD~1") and written(larder, "oats", "--rev", "HEAD")
    assert kept.read_bytes() == saved


@pytest.mark.parametrize("damage", ["{", '"rows"', "rows", "code"])
def test_table_reads_again_when_the_kept_file_is_damaged_or_of_other_code(
    larder: Path, reads: list[int], damage: str
) -> None:
    assert written(larder, "salt")
    kept = larder / ".ananke/context/param-tables.json"
    saved = json.loads(kept.read_text())
    if damage in saved:
        saved[damage] = [["larder/store.py", "sweep", "1", "salt", "bin"]]
        damage = json.dumps(saved)
    kept.write_text(damage)
    assert written(larder, "salt") and len(reads) == 2
    assert written(larder, "salt") and len(reads) == 2


def test_table_does_not_keep_rows_read_while_a_file_changed(larder: Path, monkeypatch: Any) -> None:
    real = flow_mod._all_param_writers
    caller = larder / "larder/evening.py"

    def edited_meanwhile(root: Path, index: Any) -> Any:
        caller.write_text(LARDER["larder/evening.py"].replace("salt", "oats"))
        return real(root, index)

    monkeypatch.setattr(flow_mod, "_all_param_writers", edited_meanwhile)
    runner.invoke(app, ["context", "table", "salt", "--project", str(larder)])
    monkeypatch.setattr(flow_mod, "_all_param_writers", real)
    assert not (larder / ".ananke/context/param-tables.json").exists()
    caller.write_text(LARDER["larder/evening.py"])
    assert written(larder, "salt") and not written(larder, "oats")


# ── 2. forward flow through the classes that share an instance ─────────────────────────────────────────────

BAKERY = {
    "bakery/__init__.py": "",
    "bakery/shelf.py": "def stack(item):\n    return [item]\n\n\ndef heat(tray):\n    return tray\n",
    "bakery/base.py": """from bakery.shelf import stack


class Unit:
    def report(self):
        stack(self.tray)

    def light(self):
        stack(self.tray)
""",
    "bakery/oven.py": """from bakery.base import Unit
from bakery.shelf import heat


class Oven(Unit):
    def __init__(self, tray):
        self.tray = tray
        heat(self.tray)

    def light(self):
        heat(self.tray)
""",
    "bakery/kinds.py": """from outside.kit import Timer

from bakery.oven import Oven as Basic
from bakery.shelf import heat, stack


class GasOven(Basic):
    def clean(self):
        load = self.tray
        stack(load)


class SteamOven(GasOven):
    def __init__(self, tray, water):
        super().__init__(tray)
        self.water = water

    def clean(self):
        return self.water

    def refill(self, tray):
        self.tray = tray


class ToyOven(Basic):
    def __init__(self, tray):
        self.toy = tray

    def play(self):
        heat(self.tray)


class Shiny:
    def polish(self):
        heat(self.tray)


class ShowOven(Basic, Shiny, Timer):
    pass
""",
}
MISS = "; record a miss for one that cannot be told"
OUTSIDE = (
    "  (cannot tell: not a class in the graph, so what it reads, sets or replaces is not followed: "
)


def bakery(tmp_path: Path, **files: str) -> Path:
    extra = {f"bakery/{name}.py": text for name, text in files.items()}
    return a_repo(tmp_path / "bakery", {**BAKERY, **extra})


def forward(repo: Path, name: str, *more: str) -> list[str]:
    done = runner.invoke(app, ["context", "flow", name, "--forward", *more, "--project", str(repo)])
    assert done.exit_code == 0, done.output
    return [line.rstrip() for line in done.output.splitlines()]


def readers(rows: list[str]) -> list[str]:
    return [r.strip() for r in rows if "  reads self." in r]


def test_forward_follows_a_base_s_attribute_into_subclasses_bases_and_siblings(
    tmp_path: Path,
) -> None:
    rows = forward(bakery(tmp_path), "Oven.__init__.tray")
    at = next(i for i, r in enumerate(rows) if r.startswith("  stored as self.tray"))
    assert rows[at:-2] == [
        "  stored as self.tray (line 7); also set at bakery/kinds.py:22 (SteamOven.refill), so a reader may get "
        "that value; read by 1 other method of Oven and 3 methods of its subclasses or bases:",
        "    bakery/oven.py:10 Oven.light  reads self.tray",
        "      bakery/shelf.py:5 heat(tray)  as is at line 11  (listed above)",
        "    bakery/base.py:5 Unit.report  reads self.tray (base of Oven)",
        "      bakery/shelf.py:1 stack(item)  as is at line 6",
        "    bakery/kinds.py:8 GasOven.clean  reads self.tray (subclass of Oven)",
        "      bakery/shelf.py:1 stack(item)  as is at line 10  (listed above)",
        "    bakery/kinds.py:34 Shiny.polish  reads self.tray (beside Oven among the bases of ShowOven)",
        "      bakery/shelf.py:5 heat(tray)  as is at line 35  (listed above)",
        OUTSIDE + "outside.kit.Timer, a base of ShowOven (bakery/kinds.py:38))",
        "  (not stored on instances of a subclass whose method replaces Oven.__init__ without calling it: "
        "ToyOven.__init__ (bakery/kinds.py:26))",
        "  (code outside Oven and these classes is not followed: ananke context attribute tray --class Oven"
        f"{MISS})",
    ], rows


def test_forward_follows_a_subclass_s_attribute_into_its_base(tmp_path: Path) -> None:
    repo = bakery(
        tmp_path,
        parts="class Lamp:\n    def shine(self):\n        return self.glow(self.watts)\n\n"
        "    def glow(self, n):\n        return n\n\n\n"
        "class Bulb(Lamp):\n    def __init__(self, watts):\n        self.watts = watts\n",
    )
    rows = forward(repo, "Bulb.__init__.watts")
    assert "  stored as self.watts (line 11); read by 1 method of its subclasses or bases:" in rows
    at = rows.index("    bakery/parts.py:2 Lamp.shine  reads self.watts (base of Bulb)")
    assert rows[at + 1] == "      bakery/parts.py:5 Lamp.glow(n)  as is at line 3"


def test_forward_leaves_out_a_method_the_order_replaces_unless_it_is_called(tmp_path: Path) -> None:
    # Unit.light is replaced by Oven.light, which does not call it
    assert not any("Unit.light" in r for r in forward(bakery(tmp_path), "Oven.__init__.tray"))
    calls = (
        "super().light()",
        "Unit.light(self)",
        "super(Oven, self).light()",
        "Plain.light(self)",
    )
    for n, call in enumerate(calls):
        oven = BAKERY["bakery/oven.py"].replace(
            "def light(self):\n        heat(self.tray)", f"def light(self):\n        {call}"
        )
        oven = "from .base import Unit as Plain\n" + oven
        got = readers(forward(bakery(tmp_path / str(n), oven=oven), "Oven.__init__.tray"))
        assert "bakery/base.py:8 Unit.light  reads self.tray (base of Oven)" in got, (call, got)


def test_forward_uses_the_method_order_of_a_diamond(tmp_path: Path) -> None:
    diamond = """class Top:
    def __init__(self, dial):
        self.dial = dial

    def turn(self):
        return self.dial


class Left(Top):
    pass


class Right(Top):
    def turn(self):
        return self.dial


class Both(Left, Right):
    pass


class Tangled(Top, Left):
    pass
"""
    rows = forward(bakery(tmp_path, diamond=diamond), "Top.__init__.dial")
    assert readers(rows) == [
        "bakery/diamond.py:5 Top.turn  reads self.dial; not passed to any call",
        "bakery/diamond.py:14 Right.turn  reads self.dial (subclass of Top); not passed to any call",
    ]
    assert (
        "  (cannot tell: the bases of Tangled (bakery/diamond.py:22) give no consistent method order: its "
        "instances are not followed)" in rows
    )


def test_forward_names_bases_the_graph_does_not_resolve(tmp_path: Path) -> None:
    odd = """from outside.kit import Gauge, choose


class Scale(Gauge):
    def __init__(self, pan):
        self.pan = pan


class Hidden(choose("scale")):
    pass


def make():
    class Pocket(Scale):
        def weigh(self):
            return self.pan

    return Pocket


class Plain:
    def __init__(self, pan):
        self.pan = pan
"""
    repo = bakery(tmp_path, odd=odd)
    rows = forward(repo, "Scale.__init__.pan")
    assert OUTSIDE + "outside.kit.Gauge, a base of Scale (bakery/odd.py:4))" in rows
    assert (
        "  (cannot tell: a base written Scale that the graph does not resolve, so the class is not followed: "
        "make.Pocket (bakery/odd.py:14))" in rows
    )
    plain = forward(repo, "Plain.__init__.pan")
    assert "  stored as self.pan (line 23); not read by another method of Plain" in plain
    assert not any("cannot tell:" in r for r in plain)


def test_forward_bounds_the_subclasses_it_reads(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(flow_mod, "MAX_SUBCLASSES", 2)
    many = "class Jar:\n    def __init__(self, lid):\n        self.lid = lid\n" + "".join(
        f"\n\nclass Jar{i}(Jar):\n    def open{i}(self):\n        return self.lid\n"
        for i in range(4)
    )
    rows = forward(bakery(tmp_path, jars=many), "Jar.__init__.lid")
    assert len(readers(rows)) == 2 and "  (2 more subclasses of Jar are not read)" in rows


def test_forward_through_a_family_works_at_a_revision(tmp_path: Path) -> None:
    repo = bakery(tmp_path)
    kinds = repo / "bakery/kinds.py"
    kinds.write_text(kinds.read_text().replace("load = self.tray", "load = None"))
    assert not any("GasOven.clean" in r for r in forward(repo, "Oven.__init__.tray"))
    assert any("GasOven.clean" in r for r in forward(repo, "Oven.__init__.tray", "--rev", "HEAD"))
