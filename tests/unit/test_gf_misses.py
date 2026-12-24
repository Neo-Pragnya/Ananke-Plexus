"""Classes of questions agents recorded as misses, each reproduced on a synthetic fixture (graph-first.md §5).

The fixture ``tests/fixtures/graph_first_misses/project`` has one module per class: calls through objects (a local
built by a constructor, an attribute built in the class, an annotated parameter, ``self`` reaching a base class,
``super()``), a module object looked up at call time, names re-exported by assignment, module constants and other
module-level names, a nested function, a command registered by a call, a SQL table and an attribute. A resolver may
only add an edge it can justify: the call edges of the whole fixture are pinned below, and a call on an untyped
object is shown as a possible call, never as a resolved one.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from ananke.plexus import context, questions
from ananke.plexus.context import ContextError

_HERE = Path(__file__).resolve().parent
_FIXTURE = _HERE.parent / "fixtures" / "graph_first_misses" / "project"
_CHECKOUT_ANANKE = (
    Path(
        subprocess.run(
            ["git", "-C", str(_HERE), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or _HERE
    )
    / "ananke"
)


def _listing() -> list[str]:
    """Entry names only: live hooks of other sessions write the checkout's board, so sizes and times move."""
    if not _CHECKOUT_ANANKE.is_dir():
        return []
    return sorted(
        p.relative_to(_CHECKOUT_ANANKE).as_posix()
        for p in _CHECKOUT_ANANKE.rglob("*")
        if "cache" not in p.relative_to(_CHECKOUT_ANANKE).parts[:1]
        and not p.name.startswith("board.sqlite-")
    )


@pytest.fixture(autouse=True, scope="module")
def checkout_untouched() -> Iterator[None]:
    before = _listing()
    yield
    assert _listing() == before, f"{_CHECKOUT_ANANKE} changed during {__name__}"


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
             "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
             "HOME": str(root)},
    )  # fmt: skip


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("misses") / "repo"
    shutil.copytree(_FIXTURE, root)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _resolved(answer: dict[str, object]) -> list[str]:
    """The resolved rows of a ``callers`` answer: the lines between its first line and the next heading."""
    lines = str(answer["text"]).splitlines()
    rows = []
    for line in lines[1:]:
        if not line.endswith(")") or ":" not in line.split(" ", 1)[0]:
            break
        rows.append(line)
    return rows


def _callers_of(answer: dict[str, object]) -> set[str]:
    return {row.split(" ")[1] for row in _resolved(answer)}


# ── the call edges of the whole fixture: certain ones only ──────────────────────────────────────

B = "orchard/basket.py"
EXPECTED_CALLS = {
    (f"method:{B}:Basket.add", f"method:{B}:Basket._count"),
    (f"method:{B}:Crate.fill", f"method:{B}:Basket.add"),  # self, inherited from the base class
    (f"method:{B}:Crate.fill", f"method:{B}:Basket._count"),  # super()
    ("method:orchard/picker.py:Picker.__init__", f"class:{B}:Basket"),
    (
        "method:orchard/picker.py:Picker.pick",
        f"method:{B}:Basket.add",
    ),  # self.basket built in __init__
    ("function:orchard/picker.py:harvest", f"class:{B}:Basket"),
    (
        "function:orchard/picker.py:harvest",
        f"method:{B}:Basket.add",
    ),  # a local built by the constructor
    ("function:orchard/picker.py:harvest", "function:orchard/catalog.py:fetch"),
    ("function:orchard/picker.py:weigh", f"method:{B}:Basket._count"),  # an annotated parameter
    ("function:orchard/loader.py:load", "function:orchard/loader.py:_catalog"),
    (
        "function:orchard/loader.py:load",
        "function:orchard/catalog.py:fetch",
    ),  # module looked up at call time
    (
        "function:orchard/report.py:summary",
        "function:orchard/catalog.py:put",
    ),  # re-exported by assignment
    ("function:orchard/report.py:summary", "function:orchard/catalog.py:fetch"),
    ("function:tests/test_basket.py:test_add_counts", f"class:{B}:Basket"),
    ("function:tests/test_basket.py:test_add_counts", f"method:{B}:Basket.add"),
    ("function:tests/test_basket.py:test_add_counts", f"method:{B}:Basket._count"),
    ("function:tests/test_basket.py:test_catalog_fetch", "function:orchard/catalog.py:fetch"),
}


def test_every_call_edge_of_the_fixture_is_justified(repo: Path) -> None:
    """Exactly these: no edge from the untyped ``tally`` to either ``add``, none to ``Shelf.fetch``."""
    graph = context.fresh_graph(repo)
    calls = {(e.source, e.target) for e in graph.edges if e.kind == "calls"}
    assert calls == EXPECTED_CALLS


def test_the_new_edges_are_the_same_through_the_shared_cache(repo: Path, tmp_path: Path) -> None:
    from ananke.plexus.graph import fragments
    from ananke.plexus.graph.service import build_graph

    copy = tmp_path / "copy"
    shutil.copytree(repo, copy, ignore=shutil.ignore_patterns(".ananke"))
    expected = build_graph(copy).model_dump(mode="json")
    got = fragments.build(copy)[0].model_dump(mode="json")
    expected.pop("snapshot_id")
    got.pop("snapshot_id")
    assert got == expected


# ── calls through objects (class R) ─────────────────────────────────────────────────────────────


def test_self_reaches_a_method_of_the_base_class(repo: Path) -> None:
    assert "Crate.fill" in _callers_of(context.callers(repo, "Basket.add"))


def test_super_reaches_the_base_method(repo: Path) -> None:
    assert "Crate.fill" in _callers_of(context.callers(repo, "Basket._count"))


def test_an_attribute_built_in_the_class_and_a_local_built_by_the_constructor(repo: Path) -> None:
    found = _callers_of(context.callers(repo, "Basket.add"))
    assert {"Picker.pick", "harvest", "test_add_counts"} <= found


def test_an_annotated_parameter(repo: Path) -> None:
    assert "weigh" in _callers_of(context.callers(repo, "Basket._count"))


def test_a_call_on_an_untyped_object_is_possible_not_resolved(repo: Path) -> None:
    answer = context.callers(repo, "Basket.add")
    assert "tally" not in _callers_of(answer)
    text = str(answer["text"])
    assert "possible call" in text
    assert "orchard/picker.py:27" in text.split("possible call", 1)[1]
    assert "Tray.add" in text  # the other class an untyped .add(...) may mean
    assert answer["possible_calls"] == 1


def test_text_mentions_list_code_before_docs(repo: Path) -> None:
    text = str(context.callers(repo, "Basket.add")["text"])
    other = text.split("not resolved (text only):", 1)[1]
    assert other.index("orchard/") < other.index("docs/notes.md")


def test_zero_resolved_with_mentions_is_not_shown_as_zero(repo: Path) -> None:
    answer = context.callers(repo, "Tray.add")
    first = str(answer["text"]).splitlines()[0]
    assert not first.startswith("0 resolved")
    assert "not proof" in first
    assert answer["resolved"] == 0


# ── module objects looked up at call time, aliases, module.function names (classes M and N) ─────


def test_module_function_form_and_module_looked_up_at_call_time(repo: Path) -> None:
    answer = context.callers(repo, "catalog.fetch")
    assert {"harvest", "load", "summary", "test_catalog_fetch"} <= _callers_of(answer)
    assert "Shelf.fetch" not in str(answer["text"])


def test_symbol_takes_module_dot_function(repo: Path) -> None:
    text = str(context.symbol(repo, "catalog.fetch")["text"])
    assert text.startswith("orchard/catalog.py:4-5 function fetch")


def test_names_re_exported_by_assignment(repo: Path) -> None:
    assert "summary" in _callers_of(context.callers(repo, "put", path="orchard/catalog.py"))


def test_tests_take_module_dot_function(repo: Path) -> None:
    answer = questions.tests(repo, "catalog.fetch")
    assert answer["found"]
    assert any(r["symbol"] == "test_catalog_fetch" for r in answer["rows"])


def test_an_external_dotted_name_says_so(repo: Path) -> None:
    with pytest.raises(ContextError) as caught:
        context.callers(repo, "json.loads")
    assert "not defined in this repository" in str(caught.value)


# ── module constants and module-level names (classes K and O) ───────────────────────────────────


def test_symbol_of_a_module_constant_shows_its_definition(repo: Path) -> None:
    text = str(context.symbol(repo, "FRUITS")["text"])
    assert text.startswith("orchard/kinds.py:3-6 constant FRUITS")
    assert '"apple": 1,' in text


def test_symbol_of_module_dot_constant_and_of_a_lower_case_module_name(repo: Path) -> None:
    assert str(context.symbol(repo, "kinds.SEASON_NAMES")["text"]).startswith(
        "orchard/kinds.py:7-7 constant SEASON_NAMES"
    )
    assert str(context.symbol(repo, "FruitKind")["text"]).startswith(
        "orchard/kinds.py:10-10 module-level name FruitKind"
    )


def test_callers_of_a_module_constant_lists_its_users(repo: Path) -> None:
    text = str(context.callers(repo, "FRUITS")["text"])
    assert text.startswith("FRUITS is a module constant")
    assert "orchard/sorter.py:8 sort_all" in text


def test_callers_of_a_lower_case_module_name_lists_mentions(repo: Path) -> None:
    text = str(context.callers(repo, "fruit_table")["text"])
    assert text.startswith("fruit_table is a module-level name (orchard/kinds.py:11)")
    assert "not resolved" in text


def test_outline_lists_module_constants(repo: Path) -> None:
    text = str(context.outline(repo, "orchard/kinds.py")["text"])
    assert "3-6 constant FRUITS" in text
    assert "9-9 constant STORE_FILE" in text
    assert text.index("constant STORE_FILE") < text.index("function describe")


# ── nested functions, registrations (classes F and reg) ─────────────────────────────────────────


def test_symbol_of_a_nested_function(repo: Path) -> None:
    text = str(context.symbol(repo, "rank")["text"])
    assert text.startswith("orchard/sorter.py:7-8 nested function rank (inside sort_all)")
    assert "return FRUITS.get(item, 0)" in text


def test_callers_of_a_nested_function_are_the_uses_inside_its_scope(repo: Path) -> None:
    text = str(context.callers(repo, "rank")["text"])
    assert "nested function" in text
    assert "orchard/sorter.py:10" in text and "orchard/sorter.py:11" in text


def test_callers_lists_a_registration_by_a_call(repo: Path) -> None:
    text = str(context.callers(repo, "plant")["text"])
    assert "orchard/cli.py:23" in text
    assert "registered" in text


# ── names that are not symbols say what they are (classes T and A) ─────────────────────────────


def test_callers_of_a_table_names_the_table_command(repo: Path) -> None:
    with pytest.raises(ContextError) as caught:
        context.callers(repo, "harvests")
    assert "ananke context table harvests" in str(caught.value)


def test_callers_of_an_attribute_lists_its_sites_and_other_mentions(repo: Path) -> None:
    """Class A (P10): an attribute's write sites from the source, then the text mentions left."""
    text = context.callers(repo, "ripeness")["text"]
    assert (
        "written at (2):\norchard/db.py:9 Cellar.__init__  self (Cellar)\norchard/db.py:13 Cellar.record"
        in text
    )
    assert "1 other mention of ripeness, text only:\ndocs/notes.md:3" in text


def test_callers_of_a_string_names_the_literal_command(repo: Path) -> None:
    with pytest.raises(ContextError) as caught:
        context.callers(repo, "basket_full")
    assert "ananke context literal basket_full" in str(caught.value)


# ── strings held in constants (class L) ─────────────────────────────────────────────────────────


def test_literal_names_the_constant_that_holds_the_value(repo: Path) -> None:
    text = str(questions.literal(repo, "store.json")["text"])
    assert "value of constant STORE_FILE (orchard/kinds.py:9)" in text


def test_literal_of_a_value_whose_name_differs_only_by_case(repo: Path) -> None:
    text = str(questions.literal(repo, "basket_full")["text"])
    assert "value of constant BASKET_FULL" in text


def test_literal_names_the_constant_that_lists_the_member(repo: Path) -> None:
    answer = questions.literal(repo, "apple")
    assert "member of constant FRUITS (orchard/kinds.py:3)" in str(answer["text"])
    assert answer["found"]


def test_a_literal_found_nowhere_does_not_claim_reading_costs_nothing(repo: Path) -> None:
    text = str(questions.literal(repo, "no_such_word_anywhere")["text"])
    assert "would be ~0" not in text


# ── small follow-ups (FOLLOW-UP 8, 9, 24) ───────────────────────────────────────────────────────


def test_table_shows_writers_only_or_readers_only(repo: Path) -> None:
    both = questions.table(repo, "harvests")
    assert [r["symbol"] for r in both["rows"]] == ["Cellar.record", "Cellar.heaviest"]
    writers = questions.table(repo, "harvests", mode="writes")
    assert [r["symbol"] for r in writers["rows"]] == ["Cellar.record"]
    assert "(showing writers only)" in str(writers["text"])
    readers = questions.table(repo, "harvests", mode="reads")
    assert [r["symbol"] for r in readers["rows"]] == ["Cellar.heaviest"]


def test_table_mode_on_the_command_line(repo: Path) -> None:
    from typer.testing import CliRunner

    from ananke.plexus.cli.app import app

    done = CliRunner().invoke(
        app, ["context", "table", "harvests", "--reads", "--project", str(repo)]
    )
    assert done.exit_code == 0, done.output
    assert "Cellar.heaviest" in done.output and "Cellar.record" not in done.output
    both = CliRunner().invoke(
        app, ["context", "table", "harvests", "--reads", "--writes", "--project", str(repo)]
    )
    assert both.exit_code == 2


def test_whatif_text_report_shows_the_ranked_list(repo: Path) -> None:
    from ananke.plexus.insight.whatif import run, to_markdown

    report = run(repo, ["orchard/basket.py"], 1, both=True, rank=True, top=4)
    text = to_markdown(report)
    assert "## Likely files (ranked)" in text
    assert f"`{report['ranked'][0]['path']}`" in text.split("## Likely files (ranked)", 1)[1]
    assert "## Likely files" not in to_markdown(run(repo, ["orchard/basket.py"], 1, both=True))


def test_first_use_refusal_says_when_the_build_is_quick() -> None:
    from ananke.plexus.guard import core

    assert core.BUILD_TIME == (
        "1-2 s if another worktree of this repository has built one, otherwise several seconds"
    )
