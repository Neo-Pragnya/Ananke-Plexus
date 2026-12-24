"""P2 Facts: the questions ``context literal | constant | table | config | tests`` (docs/reference/graph-first.md §2.1).

Every test works on a copy of the synthetic fixture project (or a small scratch repository) under ``tmp_path``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import textwrap
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus import questions
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "graph_first"
COST = re.compile(
    r"\(~\d+ tokens; (?:reading the files would be ~[1-9]\d*|no file to read instead)\)\n?$"
)


def _checkout_common_entries() -> set[str]:
    """Everything under this checkout's own ``<common git dir>/ananke/`` (empty set if there is none)."""
    from ananke.plexus.board.store import common_dir

    common = common_dir(REPO)
    base = None if common is None else common / "ananke"
    if base is None or not base.is_dir():
        return set()
    return {p.relative_to(base).as_posix() for p in base.rglob("*")}


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    """Every test here works in tmp_path: none may add anything under the real repository's shared folder."""
    before = _checkout_common_entries()
    yield
    added = _checkout_common_entries() - before
    assert not added, f"a test wrote into the checkout's common git dir: {sorted(added)[:5]}"


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout


def commit_all(root: Path) -> Path:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "core.autocrlf", "false")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def larder(tmp_path: Path) -> Path:
    """A git repository holding a copy of the synthetic fixture project."""
    root = tmp_path / "larder"
    shutil.copytree(FIXTURE / "project", root)
    return commit_all(root)


def scratch(tmp_path: Path, files: dict[str, str], *, use_git: bool = True) -> Path:
    root = tmp_path / "scratch"
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(text), encoding="utf-8")
    return commit_all(root) if use_git else root


def symbols(result: dict[str, Any]) -> list[str]:
    return [row["symbol"] for row in result["rows"]]


# ── literal ─────────────────────────────────────────────────────────────────────────────────────


def test_literal_names_the_symbol_its_role_and_place(larder: Path) -> None:
    result = questions.literal(larder, "out_of_stock")
    assert result["found"] is True
    first = result["rows"][0]
    assert first["symbol"] == "Store.reserve_item"
    assert first["path"] == "larder/store.py" and first["role"] == "raises"
    assert isinstance(first["line"], int) and first["line"] > 0
    # production code first, the test that checks it after
    assert "test_reserving_more_than_stock_is_refused" in symbols(result)
    assert symbols(result).index("Store.reserve_item") < symbols(result).index(
        "test_reserving_more_than_stock_is_refused"
    )
    assert "larder/store.py" in result["text"] and "raises" in result["text"]
    assert COST.search(result["text"])


def test_literal_matching_exact_prefix_contains(larder: Path) -> None:
    assert symbols(questions.literal(larder, "shelf.restocked", match="exact"))[0] == "on_event"
    assert questions.literal(larder, "shelf.rest", match="exact")["rows"] == []
    assert "on_event" in symbols(questions.literal(larder, "shelf.rest", match="prefix"))
    assert "on_event" in symbols(questions.literal(larder, "restocked"))  # contains, the default
    assert questions.literal(larder, "restocked", match="prefix")["rows"] == []


def test_literal_exact_matches_come_before_partial_ones(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {
            "a.py": 'def longer(x):\n    if x == "no_lock_held":\n        pass\n',
            "b.py": 'def exact(x):\n    raise E("no_lock")\n',
        },
    )
    assert symbols(questions.literal(root, "no_lock"))[:2] == ["exact", "longer"]


def test_literal_finds_comparisons_keywords_dict_values_and_arguments(larder: Path) -> None:
    assert symbols(questions.literal(larder, "item.expired"))[0] == "is_expiry_event"
    assert symbols(questions.literal(larder, "stock.low"))[0] == "emit_low_stock"
    assert symbols(questions.literal(larder, "shelf_full"))[0] == "ShelfFull.__init__"


def test_literal_lists_registrations_under_the_key(larder: Path) -> None:
    result = questions.literal(larder, "restock", match="exact")
    assert result["rows"][0]["symbol"] == "handle_restock"
    assert result["rows"][0]["role"].startswith("registered")
    assert symbols(questions.literal(larder, "audit", match="exact"))[0] == "audit_shelves"


def test_literal_path_option_keeps_rows_under_that_path(larder: Path) -> None:
    result = questions.literal(larder, "out_of_stock", path="tests")
    assert symbols(result) == ["test_reserving_more_than_stock_is_refused"]


def test_literal_text_mentions_are_listed_after_the_rows(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {
            "a.py": 'def f(x):\n    raise E("lock_lost")\n',
            "notes.md": "The lock_lost reason is raised when the lease ends.\n",
        },
    )
    result = questions.literal(root, "lock_lost")
    assert symbols(result) == ["f"]
    assert "notes.md:1" in result["mentions"]


def test_literal_of_words_finds_the_word_that_is_a_literal(larder: Path) -> None:
    result = questions.literal(larder, "what runs for the spoilage action in the dispatch table")
    assert result["found"] and symbols(result)[0] == "handle_spoilage"


def test_literal_nothing_found(larder: Path) -> None:
    result = questions.literal(larder, "zzz_not_there")
    assert result["found"] is False and result["rows"] == []
    assert COST.search(result["text"])


# ── constant ────────────────────────────────────────────────────────────────────────────────────


def test_constant_gives_definition_members_and_resolved_users(larder: Path) -> None:
    result = questions.constant(larder, "PERISHABLE_KINDS")
    assert result["found"] is True
    assert result["rows"][0]["symbol"] == "PERISHABLE_KINDS"
    assert result["rows"][0]["role"] == "defines"
    assert result["members"] == ["dairy", "produce", "bakery", "seafood"]
    users = symbols(result)[1:]
    assert {"is_perishable", "purge_expired"} <= set(users[:2])
    assert "test_every_compared_kind_is_listed" in users  # the scan test, after the code
    assert "dairy" in result["text"] and COST.search(result["text"])


def test_constant_candidates_list_unlisted_literals_of_the_same_shape(larder: Path) -> None:
    (larder / "larder" / "fridge.py").write_text(
        'def zone(kind):\n    if kind == "frozen":\n        return "deep"\n'
        '    if kind == "dairy":\n        return "cold"\n    return "Some Words"\n',
        encoding="utf-8",
    )
    result = questions.constant(larder, "PERISHABLE_KINDS", candidates=True)
    texts = [c["text"] for c in result["candidates"]]
    assert "frozen" in texts
    assert "dairy" not in texts  # listed already
    assert "Some Words" not in texts  # another shape
    assert "frozen" in result["text"]
    assert "candidates" not in questions.constant(larder, "PERISHABLE_KINDS")


def test_constant_path_option_and_no_such_constant(larder: Path) -> None:
    assert questions.constant(larder, "DRY_KINDS", path="larder/kinds.py")["found"] is True
    assert questions.constant(larder, "DRY_KINDS", path="larder/store.py")["found"] is False
    missing = questions.constant(larder, "NOT_A_CONSTANT")
    assert missing["found"] is False and COST.search(missing["text"])


def test_constant_of_words_finds_the_best_named_constant(larder: Path) -> None:
    assert symbols(questions.constant(larder, "where are the supported units listed"))[0] == (
        "SUPPORTED_UNITS"
    )
    assert symbols(questions.constant(larder, "dry item kinds"))[0] == "DRY_KINDS"


def test_constant_resolves_users_through_imports_when_names_repeat(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {
            "a/__init__.py": "",
            "a/kinds.py": 'KINDS = ["x"]\n',
            "b/__init__.py": "",
            "b/kinds.py": 'KINDS = ["y"]\n',
            "a/use.py": "from a.kinds import KINDS\n\ndef use_a():\n    return KINDS\n",
            "b/use.py": "from b.kinds import KINDS\n\ndef use_b():\n    return KINDS\n",
        },
    )
    result = questions.constant(root, "KINDS", path="a/kinds.py")
    assert "use_a" in symbols(result) and "use_b" not in symbols(result)


# ── table ───────────────────────────────────────────────────────────────────────────────────────


def test_table_lists_writers_and_readers_with_evidence(larder: Path) -> None:
    result = questions.table(larder, "pantry_items")
    assert result["found"] is True
    roles = {row["symbol"]: row["role"] for row in result["rows"]}
    assert roles["Store.record_move"] == "writes"
    assert roles["Store.load_item"] == "reads"  # through the FIND_ITEM constant
    assert all(row["evidence"] for row in result["rows"])
    assert "UPDATE pantry_items" in result["text"]
    assert COST.search(result["text"])


def test_table_shows_both_sides_early(larder: Path) -> None:
    result = questions.table(larder, "suppliers")
    assert set(symbols(result)[:2]) == {"Store.retire_supplier", "Store.supplier_names"}


def test_table_held_in_a_constant_of_another_module_reaches_its_users(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {
            "sql.py": 'INSERT_ROW = "INSERT INTO audit_log (a) VALUES (?)"\n',
            "use.py": "from sql import INSERT_ROW\n\ndef log(conn):\n    conn.execute(INSERT_ROW)\n",
        },
    )
    result = questions.table(root, "audit_log")
    assert "log" in symbols(result)


def test_table_case_and_words_and_no_such_table(larder: Path) -> None:
    assert questions.table(larder, "STOCK_MOVES")["found"] is True
    assert "Store.retire_supplier" in symbols(
        questions.table(larder, "what deletes purchase_orders")
    )
    assert questions.table(larder, "no_such_table")["found"] is False


# ── config ──────────────────────────────────────────────────────────────────────────────────────


def test_config_finds_environment_and_settings_reads(larder: Path) -> None:
    assert symbols(questions.config(larder, "LARDER_DB_URL"))[0] == "database_url"
    assert symbols(questions.config(larder, "LARDER_ALERT_WEBHOOK"))[0] == "alert_webhook"
    assert symbols(questions.config(larder, "batch_size"))[0] == "batch_size"
    assert symbols(questions.config(larder, "markdown_days"))[0] == "markdown_window"
    result = questions.config(larder, "LARDER_REORDER_AT")
    assert result["rows"][0]["role"] == "reads"
    assert COST.search(result["text"])


def test_config_lists_the_code_that_depends_on_a_reader(larder: Path) -> None:
    result = questions.config(larder, "LARDER_REORDER_AT")
    assert symbols(result)[:2] == ["reorder_threshold", "items_to_reorder"]
    assert result["rows"][1]["role"].startswith("calls")


def test_config_of_words_and_nothing_found(larder: Path) -> None:
    result = questions.config(larder, "which report depends on the reorder threshold configuration")
    assert "items_to_reorder" in symbols(result)[:3]
    assert questions.config(larder, "NO_SUCH_KEY_ANYWHERE")["found"] is False


# ── tests ───────────────────────────────────────────────────────────────────────────────────────


def test_tests_finds_a_test_two_calls_away_with_the_chain(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {
            "lib/__init__.py": "",
            "lib/core.py": "def core():\n    return 1\n\ndef wrapper():\n    return core()\n",
            "tests/test_lib.py": "from lib.core import wrapper\n\ndef test_w():\n    assert wrapper()\n",
        },
    )
    result = questions.tests(root, "core")
    assert result["found"] is True
    row = result["rows"][0]
    assert row["symbol"] == "test_w" and row["depth"] == 2
    assert row["chain"] == ["test_w", "wrapper", "core"]
    assert "wrapper" in result["text"] and COST.search(result["text"])
    assert questions.tests(root, "core", depth=1)["found"] is False


def test_tests_finds_calls_the_graph_cannot_resolve_by_name(larder: Path) -> None:
    result = questions.tests(larder, "record_move")
    assert "test_a_move_updates_the_quantity" in symbols(result)[:3]
    assert symbols(questions.tests(larder, "reserve_item"))[0] == (
        "test_reserving_more_than_stock_is_refused"
    )


def test_tests_nearest_first(larder: Path) -> None:
    result = questions.tests(larder, "audit_shelves")
    assert result["rows"][0]["symbol"] == "test_audit_finds_overfull_zones"
    depths = [row["depth"] for row in result["rows"]]
    assert depths == sorted(depths)


def test_tests_of_a_constant_and_of_a_file(larder: Path) -> None:
    result = questions.tests(larder, "PERISHABLE_KINDS")
    assert symbols(result)[0] == "test_every_compared_kind_is_listed"
    by_file = questions.tests(larder, "larder/pricing.py")
    assert "test_markdown_halves_price_on_last_day" in symbols(by_file)


def test_tests_of_words(larder: Path) -> None:
    result = questions.tests(larder, "which test runs a command through the registry")
    assert "test_audit_runs_by_name" in symbols(result)[:3]


def test_tests_nothing_reaches_and_unknown_target(larder: Path) -> None:
    assert questions.tests(larder, "summarise_shelf")["found"] is False
    assert questions.tests(larder, "no_such_symbol_here")["found"] is False
    with pytest.raises(ContextError):
        questions.tests(larder, "../outside.py")


# ── caching, freshness, writes ──────────────────────────────────────────────────────────────────


def test_facts_are_kept_and_follow_an_edit(larder: Path) -> None:
    assert questions.literal(larder, "out_of_stock")["found"]
    kept = larder / ".ananke" / "context" / "facts.json"
    assert kept.is_file()
    store = larder / "larder" / "store.py"
    store.write_text(store.read_text().replace("out_of_stock", "sold_out"), encoding="utf-8")
    assert questions.literal(larder, "out_of_stock", path="larder")["found"] is False
    assert symbols(questions.literal(larder, "sold_out"))[0] == "Store.reserve_item"


def test_questions_work_outside_git(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {
            "app.py": 'import os\n\ndef home():\n    return os.environ["APP_HOME"]\n',
            "tests/test_app.py": "from app import home\n\ndef test_home():\n    home()\n",
        },
        use_git=False,
    )
    assert symbols(questions.config(root, "APP_HOME"))[0] == "home"
    assert symbols(questions.tests(root, "home")) == ["test_home"]


def test_questions_write_only_under_dot_ananke_in_the_worktree(larder: Path) -> None:
    before = git(larder, "status", "--porcelain", "--ignored", "--untracked-files=all")
    questions.literal(larder, "out_of_stock")
    questions.constant(larder, "DRY_KINDS", candidates=True)
    questions.table(larder, "suppliers")
    questions.config(larder, "batch_size")
    questions.tests(larder, "on_event")
    after = git(larder, "status", "--porcelain", "--ignored", "--untracked-files=all")
    added = set(after.splitlines()) - set(before.splitlines())
    assert all(line.split()[-1].startswith(".ananke/") for line in added), added


def test_a_file_that_does_not_parse_is_skipped(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {"good.py": 'def f():\n    raise E("fine_word")\n', "bad.py": "def (:\n"},
    )
    (root / "latin.py").write_bytes(b"def g():\n    raise E('caf\xe9_x')\n")
    assert symbols(questions.literal(root, "fine_word")) == ["f"]


# ── command line and tool server ────────────────────────────────────────────────────────────────


def test_commands_exit_0_when_found_and_1_when_not(larder: Path) -> None:
    runner = CliRunner()
    found = runner.invoke(app, ["context", "literal", "out_of_stock", "--project", str(larder)])
    assert found.exit_code == 0, found.output
    assert "Store.reserve_item" in found.output
    missing = runner.invoke(app, ["context", "table", "no_such_table", "--project", str(larder)])
    assert missing.exit_code == 1
    as_json = runner.invoke(
        app, ["context", "constant", "DRY_KINDS", "--json", "--project", str(larder)]
    )
    assert as_json.exit_code == 0
    assert json.loads(as_json.output)["members"] == ["grain", "tinned", "spice"]
    tests = runner.invoke(app, ["context", "tests", "on_event", "--project", str(larder)])
    assert tests.exit_code == 0 and "test_restocked_shelves_are_counted" in tests.output


def test_tool_server_answers_a_question(larder: Path) -> None:
    from ananke.plexus.mcp.tools import call_tool

    result = call_tool(larder, "ananke.context.config", {"key": "LARDER_DB_URL"})
    assert result["ok"] is True
    assert "database_url" in str(result["details"])


# ── the synthetic eval: every class a question command answers ──────────────────────────────────

_TOKENS = (
    re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[_.\-][A-Za-z0-9]+)+"),
    re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b"),
)


def _answer_with_a_command(root: Path, case: dict[str, Any]) -> list[str]:
    """The question command a reader would pick for the class, given the question's code token (or its words)."""
    question = case["question"]
    quoted = re.search(r'"([^"]+)"', question)
    token = quoted.group(1) if quoted else None
    if token is None:
        found = [m.group(0) for t in _TOKENS if (m := t.search(question))]
        token = found[0] if found else question
    kind = case["class"]
    if kind in ("string", "dynamic"):
        result = questions.literal(root, token)
    elif kind == "config":
        result = questions.config(root, token)
    elif kind == "sql":
        result = questions.table(root, token)
    elif kind == "list" and re.search(r"\btests?\b", question):
        result = questions.tests(root, token)
    elif kind == "list":
        result = questions.constant(root, token)
    else:
        result = questions.tests(root, token)
    return symbols(result)[:3]


def _hit(expected: str, found: list[str]) -> bool:
    short = expected.rsplit(".", 1)[-1]
    return any(
        f == expected or f.rsplit(".", 1)[-1] == short or short in f.split(".") for f in found
    )


def test_the_synthetic_eval_classes_are_answered(larder: Path) -> None:
    cases = json.loads((FIXTURE / "eval.json").read_text(encoding="utf-8"))
    by_class: dict[str, list[float]] = {}
    for case in cases:
        if case["class"] not in ("string", "config", "sql", "list", "tests", "dynamic"):
            continue
        found = _answer_with_a_command(larder, case)
        share = sum(_hit(e, found) for e in case["expect"]) / len(case["expect"])
        by_class.setdefault(case["class"], []).append(share)
    recall = {name: sum(v) / len(v) for name, v in by_class.items()}
    assert all(value >= 0.9 for value in recall.values()), recall


def test_constant_answers_for_a_constant_that_is_not_a_list(tmp_path: Path) -> None:
    """The guard sends a search for any upper-case name in names.txt here: it must say what the name is."""
    root = scratch(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/limits.py": "MAX_ITEMS = 50\n",
            "app/use.py": "from app import limits\n\ndef cap(n):\n    return min(n, limits.MAX_ITEMS)\n",
            "README.md": "MAX_ITEMS caps a basket.\n",
        },
    )
    result = questions.constant(root, "MAX_ITEMS")
    assert result["found"] is True
    assert "app/limits.py:1 MAX_ITEMS = int 50" in result["text"]
    assert "cap" in symbols(result)
    assert "README.md:1" in result["mentions"]


def test_tests_aim_at_the_code_when_a_test_file_has_a_namesake(tmp_path: Path) -> None:
    root = scratch(
        tmp_path,
        {
            "lib.py": "def digest(x):\n    return x\n",
            "tests/helpers.py": "def digest(x):\n    return 'fake'\n",
            "tests/test_lib.py": "from lib import digest\n\ndef test_digest():\n    assert digest(1)\n",
        },
    )
    result = questions.tests(root, "digest")
    assert symbols(result)[0] == "test_digest"
    assert all(row["role"] != "is a test" for row in result["rows"])
