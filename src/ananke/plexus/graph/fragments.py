"""Per-file graph fragments in a content-keyed cache shared by every worktree of a repository.

docs/reference/graph-first.md §1.1. Location: ``<git common dir>/ananke/cache/v1/`` (found by
:func:`ananke.plexus.board.store.common_dir`), so every worktree of one repository reads and writes the same folder:

- ``files/<aa>/<blob>-<stamp>-<pathkey>.json``: one file's :class:`Fragment`. ``<blob>`` is the git blob hash of the
  file's bytes: free from ``git ls-files -s`` for a tracked, unchanged file, hashed for anything else, so an
  uncommitted edit gets its own key and reverting it finds the old one again. ``<stamp>`` is the extractor stamp
  (:func:`extractor_stamp`). ``<pathkey>`` is a short hash of the repository-relative path, because node ids and
  module names come from the path: two files with the same bytes are different fragments.
- ``index.json``: last-used time per fragment, for ``prune``, and a count of damaged fragments found. Losing or
  damaging it loses only that.

A build lists files exactly as :func:`ananke.plexus.graph.service.build_graph` does, loads each fragment by key,
parses only the missing ones (each written to an exclusive temporary file, then renamed), and joins them in one
resolve pass (:func:`ananke.plexus.graph.service.build_graph_from`) into the same graph.

Trust: a fragment is used only if it parses, has the right shape and records the path, blob and stamp it was looked
up by; anything else is counted as damaged and rebuilt. No link is followed at the cache folder, a shard folder or a
fragment. When the common folder cannot be used (not in git, a link, read-only), the build is today's per-worktree
build, and ``cache status`` says why. Nothing is created outside ``<common dir>/ananke/`` and ``<worktree>/.ananke/``.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ananke.plexus.graph import facts as facts_module
from ananke.plexus.graph.facts import FACTS_VERSION, FileFacts
from ananke.plexus.graph.models import GraphEdge, GraphNode, GraphSnapshot
from ananke.plexus.graph.service import (
    FileKind,
    FilePart,
    GraphSources,
    build_graph,
    build_graph_from,
    extract_file,
    graph_sources,
    scan_constants,
)

_SPEC = "docs/reference/graph-first.md"
CACHE_VERSION = "v1"
FORMAT = 1
FOLDER = "ananke"
MAX_FRAGMENT_BYTES = 64_000_000  # a larger file is not read: no real source file makes one
MAX_INDEX_BYTES = 64_000_000
MAX_PACK_BYTES = 512_000_000
MAX_PACKS = 8  # each holds one whole tree's fragments; older ones go when a new one is written
_PACK_NAME = re.compile(r"[0-9a-f]{24}")
_HEAD = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_REFRESH_SECONDS = 12 * 3600  # a fragment's last-used time is rewritten at most this often
_STALE_TEMP_SECONDS = 3600
_SYMBOL_KINDS = ("function", "method", "class")
_NAME = re.compile(r"\S+")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


@dataclass
class Fragment:
    """One file's share of the graph, before resolution. Immutable once written: same key, same bytes."""

    path: str  # repository-relative POSIX path
    blob: str  # git blob hash of the file's bytes (``git hash-object`` semantics)
    stamp: str  # extractor stamp (Ananke version, extractor versions, FACTS_VERSION)
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)  # edges that need no other file
    # unresolved references as written; ``references[0]`` is the ``{"k": "file"}`` record (see ``service.FilePart``)
    references: list[dict[str, Any]] = field(default_factory=list)
    facts: FileFacts | None = None


@dataclass
class BuildStats:
    """How one build went. ``mode`` is ``shared`` (through the common cache) or ``fallback`` (today's build)."""

    mode: str = "shared"
    reason: str = ""
    cache: str = ""
    files: int = 0
    loaded: int = 0
    parsed: int = 0
    damaged: int = 0
    written: int = 0
    packed: int = 0  # of ``loaded``, how many came from the pack
    pack: str = ""
    seconds: float = 0.0


class _Damaged(Exception):
    """A fragment that cannot be trusted: treated as missing."""


# ── keys ────────────────────────────────────────────────────────────────────────────────────────


def blob_hash(data: bytes) -> str:
    """The git blob hash of ``data`` (sha1 of ``b"blob <len>\\0" + data``), so an uncommitted edit gets its own key."""
    digest = hashlib.sha1(b"blob %d\0" % len(data), usedforsecurity=False)
    digest.update(data)
    return digest.hexdigest()


_STAMP: str | None = None


def extractor_stamp() -> str:
    """Changes whenever anything that shapes a fragment does: Ananke's version, the cache format, ``FACTS_VERSION``
    and the bytes of every module of the graph package (extractors, resolver, models), so an upgraded extractor
    never serves a fragment an older one wrote."""
    global _STAMP
    if _STAMP is None:
        from ananke.plexus.version import __version__

        package = Path(__file__).parent
        digest = hashlib.sha256(
            f"{CACHE_VERSION}\0{FORMAT}\0{__version__}\0{FACTS_VERSION}\0".encode()
        )
        for path in sorted(package.rglob("*.py")):
            digest.update(path.relative_to(package).as_posix().encode() + b"\0")
            digest.update(path.read_bytes())
        _STAMP = digest.hexdigest()[:16]
    return _STAMP


def _path_key(rel: str, virtual: bool) -> str:
    material = ("virtual:" if virtual else "file:") + rel
    return hashlib.sha1(
        material.encode("utf-8", "surrogateescape"), usedforsecurity=False
    ).hexdigest()[:12]


def fragment_key(rel: str, blob: str, stamp: str, *, virtual: bool = False) -> str:
    """``<blob>-<stamp>-<pathkey>``. A file a notebook writes (``virtual``) has keys of its own."""
    return f"{blob}-{stamp}-{_path_key(rel, virtual)}"


def fragment_path(cache_dir: Path, key: str) -> Path:
    """Where the fragment of ``key`` lives in ``cache_dir`` (``<common>/ananke/cache/v1``)."""
    return cache_dir / "files" / key[:2] / f"{key}.json"


def _git_many(root: Path, *commands: list[str]) -> list[bytes | None]:
    """Git commands run side by side (each about 10 ms on a large index): their outputs, ``None`` on failure."""
    procs: list[subprocess.Popen[bytes]] = []
    try:
        for args in commands:
            procs.append(
                subprocess.Popen(  # noqa: S603 - fixed argv
                    ["git", "-C", str(root), *args],  # noqa: S607 - git from PATH, like the rest of the harness
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
            )
        outs: list[bytes | None] = []
        for proc in procs:
            out, _ = proc.communicate(timeout=30)
            outs.append(out if proc.returncode == 0 else None)
        return outs
    except (OSError, subprocess.SubprocessError):
        for proc in procs:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                proc.kill()
                proc.wait(timeout=5)
        return [None] * len(commands)


def _index_blobs(root: Path) -> dict[str, str]:
    return _git_state(root)[0]


def _git_state(root: Path) -> tuple[dict[str, str], str]:
    """Blob hashes git already knows for files whose bytes match the index: tracked, regular, unchanged.

    Anything else (modified, staged then edited, untracked, ignored, a link, assume-unchanged, skip-worktree, a
    conflict) is left out and gets hashed. Without git nothing is known, and every file is hashed. Paths are relative
    to ``root``, which may be a folder inside the work tree.
    """
    listed, modified, head_out = _git_many(
        root,
        ["ls-files", "-s", "-v", "-z"],
        ["ls-files", "-m", "-z"],
        ["rev-parse", "-q", "--verify", "HEAD"],
    )
    head = head_out.decode("ascii", "replace").strip() if head_out else ""
    if listed is None or modified is None:
        return {}, head
    dirty = {os.fsdecode(p) for p in modified.split(b"\0") if p}
    blobs: dict[str, str] = {}
    unsure: set[str] = set()
    for entry in listed.split(b"\0"):
        meta, tab, raw = entry.partition(b"\t")
        parts = meta.split(b" ")
        if not tab or len(parts) != 4:
            continue
        tag, mode, blob, stage = parts
        rel = os.fsdecode(raw)
        if tag != b"H" or stage != b"0" or mode not in (b"100644", b"100755") or rel in dirty:
            unsure.add(rel)
            continue
        blobs[rel] = blob.decode("ascii", "replace")
    for rel in unsure:
        blobs.pop(rel, None)
    return blobs, head


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except (OSError, ValueError):
        return None


def _virtual_blob(text: str) -> str:
    return blob_hash(text.encode("utf-8", "surrogatepass"))


def worktree_keys(root: Path, *, sources: GraphSources | None = None) -> dict[str, str]:
    """The fragment key of every file this worktree's graph is built from (repository-relative path → key)."""
    root = root.resolve()
    sources = sources or graph_sources(root)
    blobs = _index_blobs(root)
    stamp = extractor_stamp()
    keys: dict[str, str] = {}
    for rel, path, _kind, text in sources.each(root):
        if text is not None:
            keys[rel] = fragment_key(rel, _virtual_blob(text), stamp, virtual=True)
            continue
        blob = blobs.get(rel)
        if blob is None:
            data = _read(path)
            if data is None:
                continue
            blob = blob_hash(data)
        keys[rel] = fragment_key(rel, blob, stamp)
    return keys


# ── where the cache is, and whether it can be used ──────────────────────────────────────────────


def _safe_dir(path: Path, *, create: bool) -> str:
    """``''`` when ``path`` is a real folder (made if asked), ``'missing'``, or why it can't be used."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if not create:
            return "missing"
        try:
            os.mkdir(path, 0o755)
        except FileExistsError:
            pass
        except OSError as exc:
            return f"cannot create {path} ({exc.strerror or exc})"
        try:
            info = os.lstat(path)
        except OSError as exc:
            return f"cannot read {path} ({exc.strerror or exc})"
    except OSError as exc:
        return f"cannot read {path} ({exc.strerror or exc})"
    if stat.S_ISLNK(info.st_mode):
        return f"{path} is a symbolic link; it is not followed"
    if not stat.S_ISDIR(info.st_mode):
        return f"{path} is not a folder"
    return ""


def locate(
    root: Path, *, create: bool = False, cache_dir: Path | None = None
) -> tuple[Path | None, str]:
    """The cache folder (``<common>/ananke/cache/v1``) and ``''``, or ``None`` and why the cache can't be used.

    With ``create`` missing folders are made; every level must be a real, writable folder. Without it nothing is
    made, and a cache that doesn't exist yet counts as usable when the folder that would hold it is writable.
    """
    if cache_dir is not None:
        levels = [cache_dir]
    else:
        from ananke.plexus.board.store import common_dir

        common = common_dir(root)
        if common is None:
            return None, "not in a git repository (or its git folder cannot be found)"
        if not common.is_dir():
            return None, f"the common git folder {common} is missing"
        base = common / FOLDER
        levels = [base, base / "cache", base / "cache" / CACHE_VERSION]
    cache = levels[-1]
    for level in [*levels, cache / "files"]:
        problem = _safe_dir(level, create=create)
        if problem == "missing":
            if not os.access(level.parent, os.W_OK | os.X_OK):
                return None, f"{level.parent} is not writable"
            return cache, ""
        if problem:
            return None, problem
        if not os.access(level, os.W_OK | os.X_OK):
            return None, f"{level} is not writable"
    return cache, ""


# ── checking a fragment's shape ─────────────────────────────────────────────────────────────────


def _need(ok: bool) -> None:
    if not ok:
        raise _Damaged


def _is_str(value: object) -> bool:
    return isinstance(value, str)


def _opt_str(value: object) -> bool:
    return value is None or isinstance(value, str)


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _strs(value: object, *, nonempty: bool = False) -> bool:
    return (
        isinstance(value, list)
        and all(isinstance(v, str) for v in value)
        and (bool(value) or not nonempty)
    )


def _str_map(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    )


def _nested_map(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and _str_map(v) for k, v in value.items()
    )


def _pair_map(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str)
        and isinstance(v, list)
        and len(v) == 2
        and _is_str(v[0])
        and _opt_str(v[1])
        for k, v in value.items()
    )


def _rows(value: object, check: Callable[[list[Any]], bool]) -> bool:
    return isinstance(value, list) and all(isinstance(row, list) and check(row) for row in value)


def _python_ref(ref: object) -> bool:
    """One ``import``, ``base``, ``call``, ``alias``, ``returns`` or ``data`` record of the right shape (kept cheap:
    about 45,000 a build)."""
    if type(ref) is not dict:
        return False
    kind = ref.get("k")
    if kind == "call":
        chain = ref.get("chain")
        cls = ref.get("cls")
        recv = ref.get("recv")
        return (
            type(ref.get("src")) is str
            and type(ref.get("at")) is str
            and (cls is None or type(cls) is str)
            and type(chain) is list
            and bool(chain)
            and all(type(part) is str for part in chain)
            and (
                recv is None
                or (
                    type(recv) is list
                    and bool(recv)
                    and recv[0] in ("new", "ann", "super")
                    and all(type(part) is str for part in recv)
                )
            )
        )
    if kind in (
        "alias",
        "returns",
    ):  # module-level ``name = a.b``; what a function returns (graph/receivers.py)
        chain = ref.get("chain")
        head = ref.get("name") if kind == "alias" else ref.get("src")
        return (
            type(head) is str
            and (kind == "alias" or ref.get("how") in ("ann", "name"))
            and type(chain) is list
            and bool(chain)
            and all(type(part) is str for part in chain)
        )
    if kind == "import":
        names = ref.get("names")
        module = ref.get("module")
        return (
            type(ref.get("from")) is bool
            and type(ref.get("top")) is bool
            and (module is None or type(module) is str)
            and type(ref.get("level")) is int
            and type(ref.get("line")) is int
            and type(ref.get("at")) is str
            and type(names) is list
            and all(
                type(pair) is list
                and len(pair) == 2
                and type(pair[0]) is str
                and (pair[1] is None or type(pair[1]) is str)
                for pair in names
            )
        )
    if kind == "base":
        chain = ref.get("chain")
        return (
            type(ref.get("src")) is str
            and type(ref.get("at")) is str
            and type(chain) is list
            and bool(chain)
            and all(type(part) is str for part in chain)
        )
    if kind == "data":
        return (
            type(ref.get("src")) is str
            and ref.get("access") in ("reads", "writes")
            and type(ref.get("raw")) is str
            and type(ref.get("at")) is str
        )
    return False


def _chain_row(row: list[Any]) -> bool:
    return len(row) == 3 and _is_str(row[0]) and _strs(row[1], nonempty=True) and _int(row[2])


def _js_record(r: dict[str, Any]) -> bool:
    return (
        r.get("k") == "js"
        and _is_str(r.get("language"))
        and _int(r.get("loc"))
        and _rows(r.get("refs"), lambda row: len(row) == 2 and _is_str(row[0]) and _int(row[1]))
        and _str_map(r.get("defs"))
        and _nested_map(r.get("methods"))
        and _nested_map(r.get("fields"))
        and _pair_map(r.get("bindings"))
        and _str_map(r.get("exports"))
        and _pair_map(r.get("reexports"))
        and _strs(r.get("stars"))
        and _rows(r.get("calls"), _chain_row)
        and _rows(r.get("bases"), _chain_row)
    )


def _rust_record(r: dict[str, Any]) -> bool:
    return (
        r.get("k") == "rust"
        and _int(r.get("loc"))
        and _rows(
            r.get("uses"),
            lambda row: len(row) == 3 and _strs(row[0]) and _is_str(row[1]) and _int(row[2]),
        )
        and _rows(r.get("mods"), lambda row: len(row) == 2 and _is_str(row[0]) and _int(row[1]))
        and _rows(
            r.get("calls"),
            lambda row: (
                len(row) == 5
                and all(_is_str(v) for v in row[:3])
                and _opt_str(row[3])
                and _int(row[4])
            ),
        )
        and _rows(
            r.get("impls"),
            lambda row: len(row) == 3 and _is_str(row[0]) and _is_str(row[1]) and _int(row[2]),
        )
    )


def _check_shape(kind: FileKind, nodes: list[GraphNode], refs: list[Any], rel: str) -> None:
    """Raises :class:`_Damaged` unless the fragment is one the extractor of ``kind`` could have made for ``rel``."""
    _need(
        bool(refs)
        and isinstance(refs[0], dict)
        and refs[0].get("k") == "file"
        and refs[0].get("lang") == kind
    )
    head = refs[0]
    if head.get("skip"):
        _need(kind in ("javascript", "rust") and not nodes and len(refs) == 1)
        return
    _need(bool(nodes) and nodes[0].node_id == f"file:{rel}" and nodes[0].kind == "file")
    _need(
        all(node.path == rel for node in nodes)
    )  # another file's content can't hide under this key
    parsed = head.get("parsed")
    _need(isinstance(parsed, bool))
    if not parsed:
        _need(len(refs) == 1 and (len(nodes) == 1))
    elif kind in ("python", "notebook"):
        defs = refs[1] if len(refs) > 1 else None
        _need(isinstance(defs, dict) and defs.get("k") == "defs")
        _need(
            isinstance(defs, dict)
            and _str_map(defs.get("defs"))
            and _nested_map(defs.get("methods"))
            and _strs(defs.get("constants"))
        )
        _need(all(_python_ref(ref) for ref in refs[2:]))
    elif kind == "javascript":
        _need(len(refs) == 2 and isinstance(refs[1], dict) and _js_record(refs[1]))
    else:
        _need(len(refs) == 2 and isinstance(refs[1], dict) and _rust_record(refs[1]))


# ── reading and writing one fragment ────────────────────────────────────────────────────────────


def _open_regular(path: Path, limit: int) -> bytes | None:
    """The bytes of the regular file at ``path``, never following a link or opening anything that could block;
    ``None`` if it doesn't exist. Raises :class:`_Damaged` for a link, a non-file, an unreadable or oversized file."""
    try:
        fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as exc:  # a link (ELOOP), a permission problem
        raise _Damaged from exc
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise _Damaged
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise _Damaged
    return data


def _json(data: bytes) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError, MemoryError) as exc:
        raise _Damaged from exc


def _from_obj(obj: Any, rel: str, blob: str, stamp: str, kind: FileKind) -> Fragment:
    _need(isinstance(obj, dict) and obj.get("format") == FORMAT)
    _need(obj.get("path") == rel and obj.get("blob") == blob and obj.get("stamp") == stamp)
    raw_nodes, raw_edges, refs = obj.get("nodes"), obj.get("edges"), obj.get("references")
    raw_facts = obj.get("facts")
    _need(isinstance(raw_nodes, list) and isinstance(raw_edges, list) and isinstance(refs, list))
    try:
        nodes = [GraphNode.model_validate(n) for n in raw_nodes]
        edges = [GraphEdge.model_validate(e) for e in raw_edges]
        facts = None
        if raw_facts is not None:
            _need(isinstance(raw_facts, dict))
            facts = FileFacts.from_json(raw_facts)
            _need(facts.path == rel)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise _Damaged from exc
    _check_shape(kind, nodes, refs, rel)
    return Fragment(rel, blob, stamp, nodes, edges, refs, facts)


def _payload(fragment: Fragment) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "path": fragment.path,
        "blob": fragment.blob,
        "stamp": fragment.stamp,
        "nodes": [n.model_dump(mode="json", exclude_defaults=True) for n in fragment.nodes],
        "edges": [e.model_dump(mode="json", exclude_defaults=True) for e in fragment.edges],
        "references": fragment.references,
        "facts": fragment.facts.to_json() if fragment.facts is not None else None,
    }


def _dumps(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def write_atomic(folder: Path, name: str, data: bytes) -> bool:
    """Write ``folder/name`` whole or not at all: an exclusive, never-followed temporary file, then a rename.

    Two writers of one name each rename a whole file; the last rename wins, and a reader sees one or the other.
    """
    temp = folder / f".{name}.{secrets.token_hex(8)}.tmp"
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, 0o644)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temp, folder / name)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        return False
    return True


def _facts(tree: ast.Module | None, rel: str) -> FileFacts | None:
    if tree is None or not rel.endswith(".py"):
        return None
    return facts_module.extract(tree, rel)  # never raises: it returns what it could read


class _Store:
    """One build's view of the cache folder: shard folders checked once, an open pack, counters kept."""

    def __init__(self, cache: Path | None, *, write: bool, stats: BuildStats) -> None:
        self.cache = cache
        self.write = write and cache is not None
        self.stats = stats
        self.stamp = extractor_stamp()
        self._shards: dict[str, str] = {}  # shard name → "ok", "missing" or "bad"
        self.used: list[str] = []
        self.raw: dict[str, dict[str, Any]] = {}  # key → fragment as JSON, for a new pack
        self.pack: dict[str, Any] = {}
        self.pack_name = ""

    def open_pack(self, names: list[str]) -> None:
        """Use the first of these packs that is whole and of this stamp; a damaged pack is only skipped."""
        if self.cache is None:
            return
        for name in names:
            if not _PACK_NAME.fullmatch(name):
                continue
            try:
                data = _open_regular(self.cache / "packs" / f"{name}.json", MAX_PACK_BYTES)
                if data is None:
                    continue
                obj = _json(data)
                _need(isinstance(obj, dict))
                if obj.get("format") != FORMAT or obj.get("stamp") != self.stamp:
                    continue  # another extractor's pack: not damaged, just not this build's
                entries = obj.get("fragments")
                _need(isinstance(entries, dict))
            except _Damaged:
                self.stats.damaged += 1
                continue
            self.pack, self.pack_name = entries, name
            return

    def write_pack(self, head: str) -> str:
        """Save this build's fragments as one pack (one file to open instead of hundreds), and point ``head`` at it."""
        if not self.write or self.cache is None or not self.raw:
            return self.pack_name
        name = hashlib.sha256("\n".join(sorted(self.raw)).encode()).hexdigest()[:24]
        packs = self.cache / "packs"
        if _safe_dir(packs, create=True):
            return self.pack_name
        if name != self.pack_name:
            body = {
                "format": FORMAT,
                "stamp": self.stamp,
                "fragments": dict(sorted(self.raw.items())),
            }
            if not write_atomic(packs, f"{name}.json", _dumps(body)):
                return self.pack_name
        if head and _HEAD.fullmatch(head) and not _safe_dir(packs / "heads", create=True):
            write_atomic(packs / "heads", head, name.encode())
        if name != self.pack_name:
            write_atomic(packs, "latest", name.encode())
            _trim_packs(packs, keep=name)
        return name

    def _shard(self, key: str, *, create: bool) -> tuple[Path | None, str]:
        if self.cache is None:
            return None, "missing"
        name = key[:2]
        folder = self.cache / "files" / name
        state = self._shards.get(name)
        if state is None or (state == "missing" and create):
            problem = _safe_dir(folder, create=create)
            state = "ok" if not problem else "missing" if problem == "missing" else "bad"
            self._shards[name] = state
        return (folder if state == "ok" else None), state

    def load(self, rel: str, blob: str, kind: FileKind, *, virtual: bool) -> Fragment | None:
        if self.cache is None:
            return None
        key = fragment_key(rel, blob, self.stamp, virtual=virtual)
        packed = self.pack.get(key)
        if packed is not None:
            try:
                fragment = _from_obj(packed, rel, blob, self.stamp, kind)
            except _Damaged:
                self.stats.damaged += 1
            else:
                self.stats.packed += 1
                self.raw[key] = packed
                self.used.append(key)
                return fragment
        folder, state = self._shard(key, create=False)
        if folder is None:
            if state == "bad":  # a link or a file where a shard folder should be: never followed
                self.stats.damaged += 1
            return None
        try:
            data = _open_regular(folder / f"{key}.json", MAX_FRAGMENT_BYTES)
            if data is None:
                return None
            obj = _json(data)
            fragment = _from_obj(obj, rel, blob, self.stamp, kind)
        except _Damaged:
            self.stats.damaged += 1
            return None
        self.raw[key] = obj
        self.used.append(key)
        return fragment

    def save(self, fragment: Fragment, *, virtual: bool) -> None:
        if not self.write:
            return
        key = fragment_key(fragment.path, fragment.blob, fragment.stamp, virtual=virtual)
        payload = _payload(fragment)
        folder, _ = self._shard(key, create=True)
        if folder is not None and write_atomic(folder, f"{key}.json", _dumps(payload)):
            self.stats.written += 1
            self.used.append(key)
            self.raw[key] = payload

    def parse(
        self, rel: str, kind: FileKind, data: bytes | None, blob: str, virtual: str | None
    ) -> Fragment:
        part, tree = extract_file(rel, kind, data, virtual)
        self.stats.parsed += 1
        return Fragment(
            rel, blob, self.stamp, part.nodes, part.edges, part.references, _facts(tree, rel)
        )

    def fetch(
        self, rel: str, path: Path, kind: FileKind, virtual: str | None, blobs: dict[str, str]
    ) -> Fragment | None:
        """The fragment of one file, from the cache or parsed (and written). ``None`` only for an unreadable file."""
        self.stats.files += 1
        if virtual is not None:
            blob = _virtual_blob(virtual)
            found = self.load(rel, blob, kind, virtual=True)
            if found is not None:
                self.stats.loaded += 1
                return found
            fragment = self.parse(rel, kind, None, blob, virtual)
            self.save(fragment, virtual=True)
            return fragment
        data: bytes | None = None
        known = blobs.get(rel)
        if known is None:
            data = _read(path)
            if data is None:
                return None
            known = blob_hash(data)
        blob = known
        found = self.load(rel, blob, kind, virtual=False)
        if found is None and data is None:
            data = _read(path)
            if data is None:
                return None
            actual = blob_hash(data)
            # the bytes on disk aren't the index's (a filter, a race): key by what is parsed
            if actual != blob:
                blob = actual
                found = self.load(rel, blob, kind, virtual=False)
        if found is not None:
            self.stats.loaded += 1
            return found
        fragment = self.parse(rel, kind, data, blob, None)
        self.save(fragment, virtual=False)
        return fragment


def _kind_of(rel: str) -> FileKind:
    if rel.endswith(".ipynb"):
        return "notebook"
    if rel.endswith(".rs"):
        return "rust"
    if rel.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
        return "javascript"
    return "python"


def load_or_parse(root: Path, rel: str, blob: str) -> Fragment:
    """The fragment of ``rel`` whose bytes hash to ``blob``: from the shared cache, or parsed and written there.

    If the file's bytes no longer hash to ``blob``, the fragment of the bytes actually read is returned (its ``blob``
    says which). An unreadable file gives a fragment marking a parse error, which is not written.
    """
    root = root.resolve()
    kind = _kind_of(rel)
    cache, _ = locate(root, create=True)
    store = _Store(cache, write=True, stats=BuildStats())
    found = store.load(rel, blob, kind, virtual=False)
    if found is not None:
        return found
    data = _read(root / rel)
    if data is None:
        return store.parse(rel, kind, None, blob, None)
    actual = blob_hash(data)
    if actual != blob:
        found = store.load(rel, actual, kind, virtual=False)
        if found is not None:
            return found
    fragment = store.parse(rel, kind, data, actual, None)
    store.save(fragment, virtual=False)
    return fragment


def parse_bytes(root: Path, rel: str, data: bytes) -> Fragment:
    """The fragment of ``data`` read as ``rel`` (a side of a merge conflict, the file at another commit).

    Keyed by the hash of these bytes like any file, so it is exactly the fragment a file holding them gets; a file
    with conflict markers has bytes of its own, so its unparsed fragment is never served for a resolved version.
    """
    kind = _kind_of(rel)
    blob = blob_hash(data)
    cache, _ = locate(root.resolve(), create=True)
    store = _Store(cache, write=True, stats=BuildStats())
    found = store.load(rel, blob, kind, virtual=False)
    if found is not None:
        return found
    fragment = store.parse(rel, kind, data, blob, None)
    store.save(fragment, virtual=False)
    return fragment


# ── the build ───────────────────────────────────────────────────────────────────────────────────


def _read_index(cache: Path) -> dict[str, Any]:
    """``index.json``, or an empty one if it is missing or damaged (only prune information is lost)."""
    empty: dict[str, Any] = {"used": {}, "damaged": 0}
    try:
        data = _open_regular(cache / "index.json", MAX_INDEX_BYTES)
        obj = json.loads(data) if data is not None else {}
    except (_Damaged, ValueError, RecursionError, MemoryError):
        return empty
    if not isinstance(obj, dict):
        return empty
    used = obj.get("used")
    damaged = obj.get("damaged")
    return {
        "used": {
            k: v
            for k, v in (used.items() if isinstance(used, dict) else ())
            if isinstance(k, str) and _int(v)
        },
        "damaged": damaged if _int(damaged) else 0,
    }


def _write_index(cache: Path, index: dict[str, Any]) -> None:
    payload = {"version": 1, "used": index["used"], "damaged": index["damaged"]}
    write_atomic(cache, "index.json", json.dumps(payload, separators=(",", ":")).encode())


def _touch(cache: Path, used: list[str], damaged: int) -> None:
    """Record last-used times (each at most every 12 hours) and any damaged fragments seen."""
    now = time.time()
    index = _read_index(cache)
    stale = [k for k in used if now - index["used"].get(k, 0) > _REFRESH_SECONDS]
    if not stale and not damaged:
        return
    for key in stale:
        index["used"][key] = int(now)
    index["damaged"] += damaged
    _write_index(cache, index)


def _build_shared(
    root: Path, *, write: bool, cache_dir: Path | None, stats: BuildStats
) -> tuple[GraphSnapshot, set[str]] | None:
    """The graph through the shared cache, or ``None`` (with ``stats.reason``) when the cache can't be used."""
    cache, reason = locate(root, create=write, cache_dir=cache_dir)
    if cache is None:
        stats.reason = reason
        return None
    if not write and not (cache / "files").is_dir():
        stats.reason = "no shared cache yet, and this build writes nothing"
        return None
    stats.cache = str(cache)
    sources = graph_sources(root)
    blobs, head = _git_state(root)
    store = _Store(cache, write=write, stats=stats)
    store.open_pack([_last_pack(root), _head_pack(cache, head), _latest_pack(cache)])
    kept: dict[str, Fragment] = {}

    def fetch(rel: str, path: Path, kind: FileKind, virtual: str | None) -> FilePart:
        fragment = store.fetch(rel, path, kind, virtual, blobs)
        if fragment is None:  # unreadable now: today's build marks it, and nothing is kept
            part, _ = extract_file(rel, kind, None, virtual)
            stats.parsed += 1
            return part
        kept[rel] = fragment
        return FilePart(fragment.nodes, fragment.edges, fragment.references)

    graph = build_graph_from(root, fetch, sources)
    constants = {
        c.name
        for f in kept.values()
        if f.facts is not None
        for c in f.facts.constants
        if c.name.isupper()
    }
    for f in kept.values():
        if f.references[0].get("lang") == "python" and f.references[0].get("parsed"):
            constants.update(f.references[1]["constants"])
    stats.pack = store.pack_name
    if write:
        if not store.pack or stats.files - stats.packed > max(16, stats.files // 10):
            stats.pack = store.write_pack(head)
        with contextlib.suppress(OSError):
            _touch(cache, store.used, stats.damaged)
            _touch_pack(cache, stats.pack)
    return graph, constants


def _last_pack(root: Path) -> str:
    """The pack this worktree's last build used (from ``.ananke/context/build.json``)."""
    with contextlib.suppress(_Damaged, OSError):
        data = _open_regular(root / ".ananke" / "context" / "build.json", 1_000_000)
        obj = _json(data) if data else None
        if isinstance(obj, dict) and isinstance(obj.get("pack"), str):
            return str(obj["pack"])
    return ""


def _head_pack(cache: Path, head: str) -> str:
    """The pack last written by any worktree at commit ``head``."""
    if not _HEAD.fullmatch(head):
        return ""
    with contextlib.suppress(_Damaged, OSError):
        data = _open_regular(cache / "packs" / "heads" / head, 100)
        if data:
            return data.decode("ascii", "replace").strip()
    return ""


def _latest_pack(cache: Path) -> str:
    """The pack written last by any worktree: most of a new branch's files are in it."""
    with contextlib.suppress(_Damaged, OSError):
        data = _open_regular(cache / "packs" / "latest", 100)
        if data:
            return data.decode("ascii", "replace").strip()
    return ""


def _trim_packs(packs: Path, *, keep: str) -> None:
    """At most ``MAX_PACKS`` packs, the most recently used kept. A worktree whose pack goes reads fragment files."""
    found = []
    for entry in os.scandir(packs):
        name = entry.name.removesuffix(".json")
        if entry.is_file(follow_symlinks=False) and _PACK_NAME.fullmatch(name) and name != keep:
            with contextlib.suppress(OSError):
                found.append((entry.stat(follow_symlinks=False).st_mtime, entry.path))
    for _, path in sorted(found, reverse=True)[MAX_PACKS - 1 :]:
        with contextlib.suppress(OSError):
            os.unlink(path)


def _touch_pack(cache: Path, name: str) -> None:
    """A pack's modification time is its last use, refreshed at most every 12 hours."""
    if not _PACK_NAME.fullmatch(name):
        return
    path = cache / "packs" / f"{name}.json"
    info = os.lstat(path)
    if stat.S_ISREG(info.st_mode) and time.time() - info.st_mtime > _REFRESH_SECONDS:
        os.utime(path)


def names_of(graph: GraphSnapshot, constants: Collection[str] = ()) -> list[str]:
    """Every symbol's short name (``Cart.add`` → ``add``, ``tests::parses`` → ``parses``) and upper-case constants,
    sorted and unique: what ``names.txt`` holds for the hooks."""
    names = set(constants)
    for node in graph.nodes:
        if node.kind in _SYMBOL_KINDS:
            names.add(node.name.rsplit(".", 1)[-1].rsplit("::", 1)[-1])
    return sorted(n for n in names if _NAME.fullmatch(n))


def build(
    root: Path, *, write: bool = True, cache_dir: Path | None = None, worktree_files: bool = True
) -> tuple[GraphSnapshot, BuildStats]:
    """This worktree's graph, through the shared cache when it can be used, else exactly as ``build_graph`` builds it.

    With ``write``, missing fragments are saved and (with ``worktree_files``) ``.ananke/context/names.txt`` and
    ``build.json`` are written. A failure of the shared cache never fails the build: it falls back.
    """
    root = root.resolve()
    started = time.perf_counter()
    stats = BuildStats()
    constants: set[str] = set()
    try:
        shared = _build_shared(root, write=write, cache_dir=cache_dir, stats=stats)
    except Exception as exc:  # the cache only saves time: whatever goes wrong in it, build as today
        shared = None
        stats = BuildStats(reason=f"shared cache failed: {type(exc).__name__}: {exc}")
    if shared is None:
        stats.mode = "fallback"
        graph = build_graph(root)
        if (
            write and worktree_files
        ):  # no fragments to take constants from: a line scan, no second parse
            constants = scan_constants(root)
    else:
        graph, constants = shared
    stats.seconds = round(time.perf_counter() - started, 3)
    if write and worktree_files:
        from ananke.plexus.context import write_context_file

        write_context_file(root, "names.txt", "".join(f"{n}\n" for n in names_of(graph, constants)))
        write_context_file(root, "build.json", json.dumps(asdict(stats), indent=1) + "\n")
    return graph, stats


# ── context cache status | prune | clear ────────────────────────────────────────────────────────


def _fragment_files(cache: Path) -> list[Path]:
    """Every fragment file, never walking into a linked shard."""
    found: list[Path] = []
    try:
        shards = sorted(os.scandir(cache / "files"), key=lambda e: e.name)
    except OSError:
        return found
    for shard in shards:
        if not shard.is_dir(follow_symlinks=False):
            continue
        try:
            entries = sorted(os.scandir(shard.path), key=lambda e: e.name)
        except OSError:
            continue
        found += [
            Path(e.path) for e in entries if e.name.endswith(".json") and not e.name.startswith(".")
        ]
    return found


def _worktree_report(root: Path) -> dict[str, Any]:
    folder = root / ".ananke" / "context"
    report: dict[str, Any] = {"graph_bytes": 0, "names": 0, "last_build": None}
    with contextlib.suppress(OSError):
        report["graph_bytes"] = (folder / "graph.json").stat().st_size
    with contextlib.suppress(OSError, ValueError, _Damaged):
        data = _open_regular(folder / "names.txt", MAX_INDEX_BYTES)
        report["names"] = len(data.splitlines()) if data else 0
    with contextlib.suppress(OSError, ValueError, RecursionError, _Damaged):
        data = _open_regular(folder / "build.json", 1_000_000)
        report["last_build"] = json.loads(data) if data else None
    return report


def cache_status(root: Path) -> dict[str, Any]:
    """``ananke context cache status``: where the cache is, fragment count, size, writable or not."""
    root = root.resolve()
    cache, reason = locate(root)
    report: dict[str, Any] = {
        "mode": "shared" if cache is not None else "fallback",
        "reason": reason,
        "path": str(cache) if cache is not None else None,
        "writable": cache is not None,
        "stamp": extractor_stamp(),
        "fragments": 0,
        "current_stamp": 0,
        "bytes": 0,
        "damaged": 0,
        "index_entries": 0,
        "packs": 0,
        "pack_bytes": 0,
    }
    if cache is not None:
        files = _fragment_files(cache)
        report["fragments"] = len(files)
        report["current_stamp"] = sum(1 for p in files if f"-{report['stamp']}-" in p.name)
        for path in files:
            with contextlib.suppress(OSError):
                report["bytes"] += path.lstat().st_size
        index = _read_index(cache)
        report["damaged"] = index["damaged"]
        report["index_entries"] = len(index["used"])
        packs = _pack_files(cache)
        report["packs"] = len(packs)
        report["pack_bytes"] = sum(p.lstat().st_size for p in packs)
    report["worktree"] = _worktree_report(root)
    return report


def _pack_files(cache: Path) -> list[Path]:
    try:
        entries = sorted(os.scandir(cache / "packs"), key=lambda e: e.name)
    except OSError:
        return []
    return [
        Path(e.path)
        for e in entries
        if e.is_file(follow_symlinks=False) and _PACK_NAME.fullmatch(e.name.removesuffix(".json"))
    ]


def cache_prune(root: Path, *, older_than_days: int = 30) -> dict[str, Any]:
    """``ananke context cache prune``: drop fragments not used for ``older_than_days``, never one this worktree uses."""
    root = root.resolve()
    cache, reason = locate(root)
    if cache is None:
        return {"mode": "fallback", "reason": reason, "removed": 0, "bytes": 0, "kept": 0}
    keep = set(worktree_keys(root).values())
    now = time.time()
    cutoff = now - older_than_days * 86400
    index = _read_index(cache)
    removed = kept = freed = 0
    for path in _fragment_files(cache):
        key = path.name.removesuffix(".json")
        try:
            info = path.lstat()
        except OSError:
            continue
        last = max(float(index["used"].get(key, 0)), info.st_mtime)
        if key in keep or last >= cutoff:
            kept += 1
            continue
        try:
            os.unlink(path)
        except OSError:
            continue
        removed += 1
        freed += info.st_size
    for shard in (cache / "files").glob("*"):  # temporary files a crashed writer left behind
        if shard.is_symlink() or not shard.is_dir():
            continue
        for temp in shard.glob(".*.tmp"):
            with contextlib.suppress(OSError):
                if now - temp.lstat().st_mtime > _STALE_TEMP_SECONDS:
                    os.unlink(temp)
    live = {p.name.removesuffix(".json") for p in _fragment_files(cache)}
    index["used"] = {k: v for k, v in index["used"].items() if k in live}
    with contextlib.suppress(OSError):
        _write_index(cache, index)
    # packs: by last use, never the one this worktree's last build used or the one its commit points to
    _, head = _git_state(root)
    keep_packs = {_last_pack(root), _head_pack(cache, head)}
    packs_removed = 0
    for path in _pack_files(cache):
        with contextlib.suppress(OSError):
            info = path.lstat()
            if path.name.removesuffix(".json") not in keep_packs and info.st_mtime < cutoff:
                os.unlink(path)
                packs_removed += 1
                freed += info.st_size
    alive = {p.name.removesuffix(".json") for p in _pack_files(cache)}
    heads = cache / "packs" / "heads"
    if heads.is_dir() and not heads.is_symlink():
        for pointer in heads.iterdir():
            with contextlib.suppress(_Damaged, OSError):
                data = _open_regular(pointer, 100)
                if data is not None and data.decode("ascii", "replace").strip() not in alive:
                    os.unlink(pointer)
    return {
        "mode": "shared",
        "path": str(cache),
        "removed": removed,
        "packs_removed": packs_removed,
        "bytes": freed,
        "kept": kept,
    }


def cache_clear(root: Path) -> dict[str, Any]:
    """``ananke context cache clear``: remove the whole shared cache of this repository."""
    root = root.resolve()
    cache, reason = locate(root)
    if cache is None:
        return {"mode": "fallback", "reason": reason, "removed": 0, "bytes": 0}
    files = _fragment_files(cache)
    freed = 0
    for path in files:
        with contextlib.suppress(OSError):
            freed += path.lstat().st_size
    top = cache.parent  # <common>/ananke/cache: every version of the cache
    if top.is_symlink() or not top.is_dir():
        return {"mode": "shared", "path": str(cache), "removed": 0, "bytes": 0}
    shutil.rmtree(top, ignore_errors=True)
    return {"mode": "shared", "path": str(cache), "removed": len(files), "bytes": freed}
