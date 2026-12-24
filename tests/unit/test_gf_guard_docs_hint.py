"""P18: a search refused because a folder of documents also holds a source file names the documents-only form
that is not refused. Other refusals keep their exact text. Scratch repositories only."""

from __future__ import annotations

import subprocess
from pathlib import Path

from ananke.plexus.guard.core import GuardEvent, decide

HINT = "To search only the documents there: add --include '*.md' (a search kept to documents is not refused).\n"
REFUSAL = (
    "ananke: Board is a symbol here. Run `ananke context callers Board` (who uses it) or `ananke context symbol "
    "Board` (its source).\n"
    'If that does not answer: ananke context miss "<your question>" --target Board   — then search.'
)


def _repo(root: Path) -> Path:
    (root / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True, capture_output=True)
    (root / "src" / "board.py").write_text("class Board:\n    pass\n", encoding="utf-8")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("Board\n", encoding="utf-8")
    return root


def _search(root: Path, path: str, filters: tuple[str, ...] = ()) -> GuardEvent:
    return GuardEvent(client="claude-code", tool="Bash", action="search", cwd=str(root), session="s1",
                      agent="", pattern="Board", path=path, filters=filters)  # fmt: skip


def test_a_folder_of_documents_with_one_source_file_gets_the_documents_form(tmp_path: Path) -> None:
    root = _repo(tmp_path / "r")
    (root / "docs").mkdir()
    (root / "docs" / "example.py").write_text("Board = 1\n", encoding="utf-8")
    for n in range(3):
        (root / "docs" / f"page{n}.md").write_text("Board moved\n", encoding="utf-8")
    got = decide(_search(root, "docs"))
    assert not got.allow
    assert HINT in got.message
    assert got.message.index(HINT) < got.message.index("If that does not answer")
    assert decide(_search(root, "docs", ("*.md",))).allow


def test_a_source_folder_refusal_keeps_its_exact_text(tmp_path: Path) -> None:
    root = _repo(tmp_path / "r")
    (root / "src" / "notes.md").write_text(
        "Board\n", encoding="utf-8"
    )  # one document among more source
    (root / "src" / "more.py").write_text("x = 1\n", encoding="utf-8")
    assert decide(_search(root, "src")).message == REFUSAL
