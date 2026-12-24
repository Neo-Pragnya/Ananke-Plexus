"""P14 B: which handler turns an exception into something else (``context handlers EXC [--path F] [--broad]``).

Synthetic project in a scratch repository and HOME. Every ``except`` clause that names the exception (alone, in a
tuple, or through a subclass/superclass relation, which is said), with its symbol and a role from a closed list.
Broad handlers (bare ``except:``, ``except Exception``) are counted, and listed only with ``--broad``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import shapes
from ananke.plexus.cli.app import app

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
PUMPS = """import logging

log = logging.getLogger(__name__)


class PumpError(Exception):
    pass


class DryRun(PumpError):
    pass


def start(path):
    try:
        return path.read_text()
    except OSError as exc:
        raise PumpError("pump_offline", path) from exc


def prime(path):
    try:
        start(path)
    except FileNotFoundError:
        return None


def drain(items):
    for item in items:
        try:
            start(item)
        except (ValueError, OSError):
            continue


def flush(path):
    try:
        start(path)
    except OSError:
        log.warning("flush failed")


def vent(path):
    try:
        start(path)
    except OSError:
        pass


def cycle(path):
    try:
        start(path)
    except PumpError:
        raise


def broad(path):
    try:
        start(path)
    except Exception:
        return False


def blind(path):
    try:
        start(path)
    except:  # noqa: E722
        pass


def careful(path):
    try:
        start(path)
    except DryRun:
        return "dry"


def tally(path, seen):
    try:
        start(path)
    except OSError:
        seen.append(path)


class ValveError(ValueError):
    pass
"""
FILES = {"src/gh/__init__.py": "", "src/gh/pumps.py": PUMPS}
P = "src/gh/pumps.py"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


def make(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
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
    return make(tmp_path_factory.mktemp("handlers") / "repo", FILES)


def test_each_role_from_the_closed_list(repo: Path) -> None:
    result = shapes.handlers(repo, "OSError")
    text = str(result["text"])
    assert f"{P}:17 start  except OSError as exc  -> raises PumpError('pump_offline')" in text
    assert f"{P}:32 drain  except (ValueError, OSError)  in a tuple  -> continues" in text
    assert f"{P}:39 flush  except OSError  -> logs and goes on" in text
    assert f"{P}:46 vent  except OSError  -> swallows" in text
    assert f"{P}:81 tally  except OSError  -> goes on (other statements)" in text
    assert result["found"] is True


def test_builtin_subclass_relation_is_said(repo: Path) -> None:
    text = str(shapes.handlers(repo, "OSError")["text"])
    assert (
        f"{P}:24 prime  except FileNotFoundError  subclass of OSError (built-in), catches part of it"
        "  -> returns None" in text
    )


def test_broad_handlers_are_counted_not_expanded(repo: Path) -> None:
    text = str(shapes.handlers(repo, "OSError")["text"])
    assert "also catches it: 2 broad handlers (bare except: 1, except Exception: 1)" in text
    assert "--broad" in text
    assert "broad  except Exception" not in text
    wide = str(shapes.handlers(repo, "OSError", broad=True)["text"])
    assert f"{P}:60 broad  except Exception  broad  -> returns False" in wide
    assert f"{P}:67 blind  except:  broad  -> swallows" in wide


def test_project_superclass_and_subclass(repo: Path) -> None:
    dry = str(shapes.handlers(repo, "DryRun")["text"])
    assert f"{P}:74 careful  except DryRun  -> returns 'dry'" in dry
    assert (
        f"{P}:53 cycle  except PumpError  superclass of DryRun (project), catches it  -> re-raises"
        in dry
    )
    pump = str(shapes.handlers(repo, "PumpError")["text"])
    assert f"{P}:53 cycle  except PumpError  -> re-raises" in pump
    assert (
        f"{P}:74 careful  except DryRun  subclass of PumpError (project), catches part of it"
        in pump
    )


def test_builtin_superclass_of_a_project_error_is_counted_like_broad(repo: Path) -> None:
    result = shapes.handlers(repo, "ValveError")
    text = str(result["text"])
    assert result["found"] is False
    assert "and 1 handler of a built-in superclass (ValueError)" in text
    wide = str(shapes.handlers(repo, "ValveError", broad=True)["text"])
    assert (
        f"{P}:32 drain  except (ValueError, OSError)  superclass of ValveError (built-in), catches it"
        in wide
    )


def test_path_narrows_and_nothing_found_says_what_was_looked_at(repo: Path) -> None:
    none = shapes.handlers(repo, "KeyError")
    text = str(none["text"])
    assert none["found"] is False
    assert "no except clause names KeyError" in text and "looked at:" in text
    assert "also catches it: 2 broad handlers" in text  # unknown is never none
    only = str(shapes.handlers(repo, "OSError", path=P)["text"])
    assert "start" in only


def test_non_python_path_is_said(repo: Path) -> None:
    (repo / "web").mkdir(exist_ok=True)
    (repo / "web" / "a.ts").write_text("try {} catch (e) {}\n", encoding="utf-8")
    assert "Python files only" in str(shapes.handlers(repo, "OSError", path="web/a.ts")["text"])


def test_cli_command(repo: Path) -> None:
    result = CliRunner().invoke(app, ["context", "handlers", "OSError", "--project", str(repo)])
    assert result.exit_code == 0, result.output
    assert "raises PumpError('pump_offline')" in result.output
    missing = CliRunner().invoke(app, ["context", "handlers", "KeyError", "--project", str(repo)])
    assert missing.exit_code == 1


def test_tool_surface(repo: Path) -> None:
    from ananke.plexus.mcp.tools import GRAPH_FIRST_READ_ONLY_TOOLS, call_tool

    assert "ananke.context.handlers" in GRAPH_FIRST_READ_ONLY_TOOLS
    out = call_tool(repo, "ananke.context.handlers", {"exception": "DryRun"})
    assert out["ok"] is True and "re-raises" in str(out["details"]["text"])  # type: ignore[index]
