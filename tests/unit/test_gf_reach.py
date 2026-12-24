"""P12: tests of a symbol, calls to names the project does not define, literal roles, attribute reads outside a
file, and comment/document lines (graph-first.md §2.1, §5).

The project is ``tests/fixtures/graph_first_reach/project`` (neutral names), copied into a scratch repository. Each
rule is a closed list with a test for a member outside it: a decorator that is not a fixture decorator, a module
that is neither the standard library nor the project's, a string in a role outside the list, an answer kind that
``--outside`` does not reach.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import context, questions
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError

_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "graph_first_reach" / "project"
_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
FIRING = "kiln/firing.py"


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        env={**_ENV, "HOME": str(root)},
    )


def _repo(root: Path, extra: dict[str, str] | None = None) -> Path:
    shutil.copytree(_FIXTURE, root)
    for rel, text in (extra or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _repo(tmp_path_factory.mktemp("reach") / "repo")


def _rows(result: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(r["symbol"]): r for r in result["rows"]}  # type: ignore[union-attr]


# ── A: tests of a symbol ──────────────────────────────────────────────────────────────────────


def test_a_path_picks_one_definition_and_names_fixtures_and_helpers(repo: Path) -> None:
    result = questions.tests(repo, "level", path=FIRING)
    rows = _rows(result)
    assert set(rows) == {"warm_kiln", "_fire", "test_level_direct", "test_through_fixture",
                         "test_through_helper", "test_stack"}  # fmt: skip
    assert rows["warm_kiln"]["fixture"] is True and rows["warm_kiln"]["depth"] == 1
    assert rows["test_through_fixture"]["through"] == "through fixture warm_kiln"
    assert (
        rows["test_stack"]["through"] == "through fixture warm_kiln"
    )  # from the conftest one folder up
    assert rows["test_through_helper"]["through"] == "through helper _fire"
    assert rows["test_level_direct"]["fixtures"] == ["warm_kiln"]
    text = str(result["text"])
    assert "test_level_direct  calls  [fixtures: warm_kiln (tests/conftest.py:11)]" in text
    assert ("autouse fixtures in force in tests/sub/test_shelf.py: fresh_shelf (tests/sub/conftest.py:5, autouse), "
            "quiet_home (tests/conftest.py:6, autouse)") in text  # fmt: skip
    assert "test_glaze_level" not in text


def test_a_an_ambiguous_name_says_so_and_lists_the_candidates(repo: Path) -> None:
    text = str(questions.tests(repo, "level")["text"])
    assert (
        "level is ambiguous: 3 definitions: level (kiln/firing.py:20), level (kiln/glaze.py:4)"
        in text
    )
    assert "--path FILE" in text


def test_a_a_namesake_mention_counts_only_where_its_module_is_imported(repo: Path) -> None:
    result = questions.tests(repo, "level", path="kiln/glaze.py")
    assert list(_rows(result)) == ["test_glaze_level"]
    assert "name mentions in test files not counted" in str(result["text"])


def test_a_nothing_reaches_says_what_was_looked_at(repo: Path) -> None:
    result = questions.tests(repo, "log_dir")
    assert result["found"] is False
    assert "looked at: resolved calls, fixtures by parameter name and autouse" in str(
        result["text"]
    )
    missing = questions.tests(repo, "level", path="kiln/shelf.py")
    assert missing["found"] is False
    assert "no symbol named level in kiln/shelf.py; defined at: level (kiln/firing.py:20)" in str(
        missing["text"]
    )


def test_a_a_decorator_outside_the_list_is_not_a_fixture(tmp_path: Path) -> None:
    conftest = (
        "import contextlib\n\nfrom kiln.firing import level\n\n\n@contextlib.contextmanager\ndef warm_kiln():\n"
        "    level(None)\n    yield\n"
    )
    root = _repo(tmp_path / "repo", {"tests/conftest.py": conftest})
    rows = _rows(questions.tests(root, "level", path=FIRING))
    assert rows["warm_kiln"]["fixture"] is False
    # a parameter named like it is not a fixture request: at most a name mention
    assert rows["test_through_fixture"]["role"] == "by name"


def test_a_on_a_typescript_symbol_says_fixtures_are_python_only(repo: Path) -> None:
    text = str(questions.tests(repo, "level", path="web/app.ts")["text"])
    assert "fixtures are read for Python tests only" in text


# ── B: calls to a function the project does not define ───────────────────────────────────────────


def test_b_calls_of_a_standard_library_function_by_import_binding(repo: Path) -> None:
    for answer in (
        context.callers(repo, "loads", path=FIRING),
        context.callers(repo, "json.loads"),
    ):
        text = answer["text"]
        assert text.startswith("json.loads is defined outside this project (standard library)")
        for row in ("kiln/firing.py:3 (module level)  import json", "kiln/firing.py:4 (module level)  import json as js",
                    "kiln/firing.py:5 (module level)  from json import loads", "kiln/firing.py:25 read_log  json.loads",
                    "kiln/firing.py:26 read_log  loads", "kiln/firing.py:27 read_log  js.loads"):  # fmt: skip
            assert row in text
        assert "looked at: imports and calls in" in text


def test_b_a_builtin_and_a_module_of_the_project(repo: Path) -> None:
    text = context.callers(repo, "int", path=FIRING)["text"]
    assert "builtins.int is a builtin, defined outside this project" in text
    assert "kiln/firing.py:27 read_log  int" in text
    module = context.callers(repo, "firing", path="tests/test_firing.py")["text"]
    assert module.startswith("kiln.firing is a module of this project")
    assert "tests/test_firing.py:1 (module level)  from kiln import firing" in module
    assert "tests/test_firing.py:22 test_module_call  firing.read_log" in module


def test_b_a_module_outside_the_standard_library_is_a_dependency(tmp_path: Path) -> None:
    root = _repo(
        tmp_path / "repo",
        {"kiln/conf.py": "import yaml\n\n\ndef read(text):\n    return yaml.safe_load(text)\n"},
    )
    text = context.callers(root, "safe_load")["text"]
    assert (
        "yaml.safe_load is defined outside this project (a dependency or another installed module)"
        in text
    )
    assert "kiln/conf.py:5 read  yaml.safe_load" in text


def test_b_a_name_nothing_binds_is_not_an_empty_answer(repo: Path) -> None:
    with pytest.raises(ContextError):
        context.callers(repo, "dumps", path=FIRING)


def test_b_on_a_typescript_file_says_not_supported(repo: Path) -> None:
    text = context.callers(repo, "stringify", path="web/app.ts")["text"]
    assert "read for Python files only" in text and "not supported for this language yet" in text


# ── C: a literal used as code ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "role", "symbol"),
    [
        ("cool_down", "conditional expression", "level"),
        ("bisque_temp", "subscript key", "pick"),
        ("slow_cool", "default value", "pick"),
        ("reduction_air", "return value", "pick"),
        ("glaze_key", "dict key", "pick"),
        ("cone_six", "compares", "pick"),
        ("oxidation_air", "match", "pick"),
        ("plain_note_text", "string", "pick"),  # an assignment: outside the list, still a row
    ],
)
def test_c_a_string_used_as_code_has_its_role(
    repo: Path, text: str, role: str, symbol: str
) -> None:
    row = questions.literal(repo, text)["rows"][0]
    assert (row["role"], row["symbol"]) == (role, symbol)


def test_c_a_docstring_stays_a_text_mention_and_typescript_is_text_only(repo: Path) -> None:
    doc = questions.literal(repo, "glaze_doc_word")
    assert doc["rows"] == [] and doc["mentions"] == ["kiln/glaze.py:13"]
    ts = questions.literal(repo, "stringify")
    assert "text only (roles are read for Python only)" in ts["text"]


# ── D: attribute reads outside the defining file ──────────────────────────────────────────────


def test_d_outside_leaves_out_a_file_and_says_so(repo: Path) -> None:
    text = context.callers(repo, "Kiln._link", outside=FIRING)["text"]
    assert text.startswith(f"(rows in {FIRING} left out: --outside)")
    assert "kiln/glaze.py:9 coat" in text and "kiln/shelf.py:7 stack" in text
    assert f"{FIRING}:" not in text
    resolved = context.callers(repo, "level", path=FIRING, outside="tests")["text"]
    assert "tests/" not in resolved.split("\n", 1)[1]


def test_d_an_answer_kind_outside_does_not_reach_says_so(repo: Path) -> None:
    text = context.callers(repo, "SHADES", outside="kiln/roles.py")["text"]
    assert text.startswith("(--outside kiln/roles.py is not applied to this kind of answer)")


def test_cli_tests_path_and_callers_outside(repo: Path) -> None:
    runner = CliRunner()
    done = runner.invoke(
        app, ["context", "tests", "level", "--path", FIRING, "--project", str(repo)]
    )
    assert done.exit_code == 0 and "through fixture warm_kiln" in done.output
    done = runner.invoke(
        app, ["context", "callers", "Kiln._link", "--outside", FIRING, "--project", str(repo)]
    )
    assert done.exit_code == 0 and "left out: --outside" in done.output


# ── E: comment and document lines ─────────────────────────────────────────────────────────────


def test_e_literal_names_the_allowed_document_search(repo: Path, tmp_path: Path) -> None:
    from ananke.plexus.guard.clients import parse
    from ananke.plexus.guard.core import decide

    text = questions.literal(repo, "rule 12")["text"]
    assert "comments and documents are not indexed" in text
    assert questions.doc_search("rule 12") in text
    # the suggested search passes the guard even for a word that is a code name
    root = _repo(tmp_path / "guarded")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("level\nread_log\n", encoding="utf-8")
    for word in ("level", "rule 12"):
        payload = {"tool_name": "Bash", "tool_input": {"command": questions.doc_search(word)}, "session_id": "s",
                   "cwd": str(root)}  # fmt: skip
        assert decide(parse("claude-code", payload)).allow, word
