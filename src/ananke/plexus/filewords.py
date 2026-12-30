"""The names of Python's builtins and of the file-system operations: tables only, no reader (graph-first.md §2.1).

Apart from :mod:`ananke.plexus.fileops`, which reads source with them, so the guard can name the right command in a
refusal without loading that module's parser.
"""

from __future__ import annotations

import builtins

# Callables of the builtins module that a question can be about (constants such as True or None are not).
BUILTIN_NAMES = frozenset(
    n for n in dir(builtins) if callable(getattr(builtins, n)) and n != "__build_class__"
)

# ── the closed table of file-system callables (docs/reference/commands.md "context fileops") ──────────────
# kind -> (functions by dotted name after import binding, methods matched by name on any receiver).
# ``test_fileops_table_matches_the_docs`` fails when a callable here is missing from the docs table or back.
FILE_OPERATIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "open": (
        (
            "builtins.open",
            "io.open",
            "os.open",
            "os.fdopen",
            "os.mkdir",
            "os.makedirs",
            "os.mkfifo",
            "os.mknod",
            "tempfile.mkstemp",
            "tempfile.mkdtemp",
            "tempfile.mktemp",
            "tempfile.NamedTemporaryFile",
            "tempfile.TemporaryFile",
            "tempfile.SpooledTemporaryFile",
            "tempfile.TemporaryDirectory",
            "sqlite3.connect",
            "gzip.open",
            "bz2.open",
            "lzma.open",
            "tarfile.open",
            "zipfile.ZipFile",
        ),
        ("open", "touch", "write_text", "write_bytes", "mkdir"),
    ),
    "remove": (
        ("os.unlink", "os.remove", "os.rmdir", "os.removedirs", "shutil.rmtree"),
        ("unlink", "rmdir"),
    ),
    "rename": (
        (
            "os.rename",
            "os.renames",
            "os.replace",
            "os.link",
            "os.symlink",
            "shutil.move",
            "shutil.copy",
            "shutil.copy2",
            "shutil.copyfile",
            "shutil.copytree",
        ),
        ("rename", "replace", "symlink_to", "hardlink_to"),
    ),
    "mode": (
        (
            "os.chmod",
            "os.fchmod",
            "os.lchmod",
            "os.chown",
            "os.fchown",
            "os.lchown",
            "os.utime",
            "shutil.chown",
            "shutil.copymode",
            "shutil.copystat",
        ),
        ("chmod", "lchmod"),
    ),
    "truncate": (("os.truncate", "os.ftruncate"), ("truncate",)),
}

# The last name of every callable in the table (the guard's refusal hint).
FILE_WORDS = frozenset(
    name.rpartition(".")[2]
    for functions, methods in FILE_OPERATIONS.values()
    for name in (*functions, *methods)
)
