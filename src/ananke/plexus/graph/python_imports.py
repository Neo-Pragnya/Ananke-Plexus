"""Which repository file a Python import means, without running anything.

A module's name depends on where its source root is, and a repository can hold several: ``import app.db`` means
``backend/app/db.py`` when ``backend/`` is the root. Roots are worked out from the code itself.
"""

import ast
import posixpath
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field

ROOT_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg")
# A copy of the code rather than the code: ``build/lib/app/db.py`` must not compete with ``src/app/db.py``.
_ARTIFACT_DIRS = {"dist", "build", "vendor", "vendored", "third_party"}


def _parent(directory: str) -> str:
    return posixpath.dirname(directory)


def _is_artifact(root: str) -> bool:
    return bool(_ARTIFACT_DIRS & set(root.split("/")))


@dataclass(frozen=True)
class Resolved:
    file: str = ""
    ambiguous: bool = False


@dataclass(frozen=True)
class ImportLink:
    """One edge's worth of an import: the name it uses, and the file that name means if it is in the repository."""

    target: str
    file: str
    ambiguous: bool
    line: int


@dataclass
class FileImports:
    links: list[ImportLink] = field(default_factory=list)
    # local name → (file, member); a member of None is the module itself
    top_level: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    nested: dict[str, tuple[str, str | None]] = field(default_factory=dict)  # inside a block
    stars: list[str] = field(default_factory=list)
    dotted: dict[str, str] = field(default_factory=dict)  # ``import a.b`` → {"a": …, "a.b": …}


class ModuleIndex:
    """Every module's possible names, and the source root each name implies."""

    def __init__(self, rel_paths: Iterable[str], declared_roots: Iterable[str] = ()) -> None:
        self.files = set(rel_paths)
        self.declared_roots = set(declared_roots)
        self.packages = {
            _parent(path) for path in self.files if posixpath.basename(path) == "__init__.py"
        }
        self._by_name: dict[str, dict[str, str]] = {}  # dotted name → implied root → file
        # A package wins over a module of the same name, as it does when Python imports it.
        for path in sorted(self.files, key=lambda p: (posixpath.basename(p) != "__init__.py", p)):
            parts = path.removesuffix(".py").split("/")
            if parts[-1] == "__init__":
                parts = parts[:-1]
            for start in range(len(parts) - 1, -1, -1):
                if not parts[start].isidentifier():
                    break
                root = "/".join(parts[:start])
                self._by_name.setdefault(".".join(parts[start:]), {}).setdefault(root, path)

    def root_of(self, rel_path: str) -> str:
        """The folder a file's top-level package sits in; for a file outside any package, its own folder."""
        directory = _parent(rel_path)
        # the repository's own folder can be a package (an __init__.py at the top); its parent is itself, so stop
        while directory and directory in self.packages:
            directory = _parent(directory)
        return directory

    def source_roots(self) -> list[str]:
        """Folders below the repository root that hold a top-level package or declare a project."""
        roots = {
            self.root_of(path) for path in self.files if _parent(path) in self.packages
        } | self.declared_roots
        return sorted(root for root in roots if root and not _is_artifact(root))

    def _reachable_root(self, root: str, top: str) -> bool:
        """Whether code outside a root can import from it: it is declared, or holds a real package."""
        if root in self.packages:
            return False
        return (
            not root
            or root in self.declared_roots
            or posixpath.basename(root) == "src"
            or posixpath.join(root, top) in self.packages
        )

    def resolve_absolute(self, importer: str, dotted: str) -> Resolved:
        """The importer's own root, then the folders above it, then one root elsewhere. Never a guess."""
        by_root = self._by_name.get(dotted)
        if not by_root:
            return Resolved()
        top = dotted.split(".")[0]
        own_root = self.root_of(importer)
        if top in sys.stdlib_module_names:
            # ``import logging`` beside ``app/logging.py`` means the standard library, unless a real package shadows it.
            found = by_root.get(own_root, "")
            shadowing = posixpath.join(own_root, top) in self.packages
            return Resolved(found if shadowing and found != importer else "")
        directory = own_root
        while True:
            found = by_root.get(directory, "")
            usable = directory == own_root or directory not in self.packages
            if found and found != importer and usable:
                return Resolved(found)
            if not directory:
                break
            directory = _parent(directory)
        # Code in ``build/`` can import its neighbours, but nothing else should reach into a copy.
        others = {
            root: file
            for root, file in by_root.items()
            if file != importer and not _is_artifact(root)
        }
        reachable = [file for root, file in others.items() if self._reachable_root(root, top)]
        if len(reachable) == 1:
            return Resolved(reachable[0])
        if reachable:
            return Resolved(ambiguous=True)
        if "." in dotted and others:  # a dotted path is strong evidence even without __init__.py
            only = next(iter(others.values())) if len(others) == 1 else ""
            return Resolved(only, ambiguous=not only)
        return Resolved()

    def relative_base(self, importer: str, level: int, module: str | None) -> str | None:
        """The path a relative import names, or None when it climbs out of the repository."""
        directory = _parent(importer)
        for _ in range(level - 1):
            if not directory:
                return None
            directory = _parent(directory)
        return posixpath.join(directory, *module.split(".")) if module else directory

    def module_at(self, path: str) -> str:
        """The module a path names, as ``<path>/__init__.py`` or ``<path>.py``."""
        package = posixpath.join(path, "__init__.py")
        if package in self.files:
            return package
        return f"{path}.py" if path and f"{path}.py" in self.files else ""

    def submodule(self, package_file: str, name: str) -> str:
        """``name`` as a module directly inside the package that ``package_file`` initialises."""
        if posixpath.basename(package_file) != "__init__.py":
            return ""
        return self.module_at(posixpath.join(_parent(package_file), name))


@dataclass(frozen=True)
class ImportStatement:
    """One ``import`` or ``from ... import`` as written, with nothing resolved: what a file's cache entry keeps.

    ``names`` holds ``(name, asname)`` pairs; ``top`` says whether the statement sits directly in the module body.
    """

    is_from: bool
    module: str | None
    level: int
    names: tuple[tuple[str, str | None], ...]
    line: int
    top: bool


def import_statements(tree: ast.Module) -> list[ImportStatement]:
    """Imports anywhere in a file, in the order :func:`read_imports` meets them, before any resolution."""
    top_level = {id(item) for item in tree.body}
    found: list[ImportStatement] = []
    for item in ast.walk(tree):
        if isinstance(item, (ast.Import, ast.ImportFrom)):
            is_from = isinstance(item, ast.ImportFrom)
            found.append(
                ImportStatement(
                    is_from=is_from,
                    module=item.module if isinstance(item, ast.ImportFrom) else None,
                    level=(item.level or 0) if isinstance(item, ast.ImportFrom) else 0,
                    names=tuple((alias.name, alias.asname) for alias in item.names),
                    line=item.lineno,
                    top=id(item) in top_level,
                )
            )
    return found


def _bind(imports: FileImports, top: bool, local: str, value: tuple[str, str | None]) -> None:
    if top:
        imports.top_level[local] = value
    else:
        imports.nested.setdefault(local, value)


def _read_import(index: ModuleIndex, rel: str, item: ImportStatement, imports: FileImports) -> None:
    for name, asname in item.names:
        found = index.resolve_absolute(rel, name)
        imports.links.append(ImportLink(f"module:{name}", found.file, found.ambiguous, item.line))
        if not found.file:
            continue
        if asname:
            _bind(imports, item.top, asname, (found.file, None))
            continue
        imports.dotted[name] = found.file
        parts = name.split(".")
        for end in range(1, len(parts)):  # ``import a.b.c`` makes ``a`` and ``a.b`` usable too
            prefix = ".".join(parts[:end])
            parent = index.resolve_absolute(rel, prefix)
            if parent.file:
                imports.dotted[prefix] = parent.file


def _read_from_import(
    index: ModuleIndex, rel: str, item: ImportStatement, imports: FileImports
) -> None:
    top = item.top
    written = f"{'.' * item.level}{item.module or ''}"  # as in the source, so it needs no root
    line = item.line
    ambiguous = False
    base_file = ""
    base_path: str | None = None
    if item.level:
        base_path = index.relative_base(rel, item.level, item.module)
        base_file = index.module_at(base_path) if base_path is not None else ""
    elif item.module:
        found = index.resolve_absolute(rel, item.module)
        base_file, ambiguous = found.file, found.ambiguous

    from_module = False  # does the statement take anything from the module itself?
    submodules: list[ImportLink] = []
    for alias_name, alias_as in item.names:
        if alias_name == "*":
            from_module = True
            if base_file:
                imports.stars.append(base_file)
            continue
        local = alias_as or alias_name
        name = f"module:{written}{'' if written.endswith('.') else '.'}{alias_name}"
        submodule = ""
        sub_ambiguous = False
        if base_path is not None:
            submodule = index.module_at(posixpath.join(base_path, alias_name))
        elif base_file:
            submodule = index.submodule(base_file, alias_name)
        elif item.module and not item.level and not ambiguous:
            # a folder without __init__.py is still a namespace
            sub = index.resolve_absolute(rel, f"{item.module}.{alias_name}")
            submodule, sub_ambiguous = sub.file, sub.ambiguous
        if submodule and submodule != rel:
            submodules.append(ImportLink(name, submodule, False, line))
            # the package may define this name itself; if not, it is the submodule
            _bind(imports, top, local, (base_file, alias_name) if base_file else (submodule, None))
        elif sub_ambiguous:
            submodules.append(ImportLink(name, "", True, line))
        else:
            from_module = True
            if base_file:
                _bind(imports, top, local, (base_file, alias_name))
    if from_module and base_file != rel:
        imports.links.append(ImportLink(f"module:{written}", base_file, ambiguous, line))
    imports.links.extend(submodules)


def resolve_imports(
    index: ModuleIndex, rel: str, statements: Iterable[ImportStatement]
) -> FileImports:
    """What a file's import statements mean in this repository: the second half of :func:`read_imports`."""
    imports = FileImports()
    for item in statements:
        if item.is_from:
            _read_from_import(index, rel, item, imports)
        else:
            _read_import(index, rel, item, imports)
    return imports


def read_imports(index: ModuleIndex, rel: str, tree: ast.Module) -> FileImports:
    """Imports anywhere in a file: at the top, inside ``try``, under ``TYPE_CHECKING``, or in a function."""
    return resolve_imports(index, rel, import_statements(tree))


class Symbols:
    """Follows names through imports and re-exports to the definition they mean."""

    MAX_HOPS = (
        200  # visits per lookup: enough for many star imports, and it stops a pathological one
    )

    def __init__(
        self,
        index: ModuleIndex,
        imports: dict[str, FileImports],
        defs: dict[str, dict[str, str]],
        methods: dict[str, dict[str, dict[str, str]]],
    ) -> None:
        self.index = index
        self.imports = imports
        self.defs = defs
        self.methods = methods
        # filled by the linker before calls are resolved: module-level ``name = a.b`` per file, each class's
        # resolved bases in order (``None`` for a base outside the repository), and what functions return
        self.aliases: dict[str, dict[str, list[str]]] = {}
        self.bases: dict[str, list[str | None]] = {}
        self.returns: dict[str, tuple[str, list[str]]] = {}

    def _bound(self, value: tuple[str, str | None], seen: set[tuple[str, str]]) -> str | None:
        file, member = value
        return f"file:{file}" if member is None else self.member(file, member, seen)

    def local(self, rel: str, name: str, seen: set[tuple[str, str]] | None = None) -> str | None:
        """What a bare name means in a file: a symbol id, or ``file:<path>`` for a module."""
        seen = set() if seen is None else seen
        imports = self.imports.get(rel)
        if imports and name in imports.top_level:
            found = self._bound(imports.top_level[name], seen)
            if found:
                return found
        own = self.defs.get(rel, {}).get(name)
        if own:
            return own
        alias = self.aliases.get(rel, {}).get(name)
        if alias is not None and (rel, f"={name}") not in seen and len(seen) < self.MAX_HOPS:
            seen.add((rel, f"={name}"))
            found = self._follow(alias, rel, None, seen)
            if found:
                return found
        if not imports:
            return None
        if name in imports.nested:
            found = self._bound(imports.nested[name], seen)
            if found:
                return found
        for star in imports.stars:
            found = self.member(star, name, seen)
            if found and not found.startswith("file:"):
                return found
        return None

    def member(self, rel: str, name: str, seen: set[tuple[str, str]] | None = None) -> str | None:
        seen = set() if seen is None else seen
        if (rel, name) in seen or len(seen) >= self.MAX_HOPS:
            return None
        seen.add((rel, name))
        found = self.local(rel, name, seen)
        if found:
            return found
        submodule = self.index.submodule(rel, name)
        return f"file:{submodule}" if submodule else None

    def resolve(self, chain: list[str], rel: str, cls: str | None) -> str | None:
        """``a.b.c`` as written at a call or base class, in a file and optionally a class."""
        found = self._follow(chain, rel, cls, set())
        return None if found is None or found.startswith("file:") else found

    def _follow(
        self, chain: list[str], rel: str, cls: str | None, seen: set[tuple[str, str]]
    ) -> str | None:
        """As :meth:`resolve`, but a module (``file:<path>``) is a result too."""
        if not chain:
            return None
        if chain[0] in ("self", "cls") and cls is not None:
            return self.methods.get(rel, {}).get(cls, {}).get(chain[1]) if len(chain) == 2 else None
        imports = self.imports.get(rel)
        current: str | None = None
        rest = chain[1:]
        if imports:
            for end in range(len(chain) - 1, 0, -1):
                file = imports.dotted.get(".".join(chain[:end]))
                if file:
                    current, rest = f"file:{file}", chain[end:]
                    break
        current = current or self.local(
            rel, chain[0], set(seen)
        )  # each step its own budget, as before
        for attr in rest:
            if current is None:
                return None
            kind, _, tail = current.partition(":")
            if kind == "file":
                current = self.member(tail, attr, set(seen))
            elif kind == "class":
                cls_file, _, cls_name = tail.partition(":")
                current = self.methods.get(cls_file, {}).get(cls_name, {}).get(attr)
            else:
                return None
        return current

    def method_in(self, class_id: str, name: str, *, own: bool = True) -> str | None:
        """The method ``name`` a class's instances reach: its own, else its bases' in order. ``None`` when not found,
        or when a base outside the repository comes first (the method may be defined there)."""
        return self._method_in(class_id, name, own, set())[0]

    def _method_in(
        self, class_id: str, name: str, own: bool, seen: set[str]
    ) -> tuple[str | None, bool]:
        """(method, unknown): ``unknown`` when a base outside the repository was reached before the method."""
        if class_id in seen or len(seen) >= self.MAX_HOPS:
            return None, True
        seen.add(class_id)
        cls_file, _, cls_name = class_id.partition(":")[2].partition(":")
        if own:
            found = self.methods.get(cls_file, {}).get(cls_name, {}).get(name)
            if found:
                return found, False
        for base in self.bases.get(class_id, []):
            if base is None:
                return None, True
            found, unknown = self._method_in(base, name, True, seen)
            if found or unknown:
                return found, unknown
        return None, False

    def _instance_of(self, receiver: list[str], rel: str, cls: str | None) -> str | None:
        """What a receiver holds: ``class:…`` for an instance, ``file:…`` for a module; ``None`` when unknown."""
        how, chain = receiver[0], receiver[1:]
        target = self._follow(chain, rel, cls, set())
        if target is None:
            return None
        if target.startswith("class:"):
            return target
        if how != "new" or not target.startswith(("function:", "method:")):
            return None
        result = self.returns.get(target)
        if result is None:
            return None
        kind, wanted = result
        found = self._follow(wanted, target.split(":", 2)[1], None, set())
        if found is None:
            return None
        if kind == "name":
            return found if found.startswith("file:") else None
        return found if found.startswith("class:") else None

    def resolve_call(
        self, chain: list[str], rel: str, cls: str | None, receiver: list[str] | None = None
    ) -> str | None:
        """A call's target: as :meth:`resolve`; then ``self.name`` inherited from a base class, ``super().name``, and
        a method or module member reached through a receiver the file types (:mod:`.receivers`)."""
        found = self.resolve(chain, rel, cls)
        if found or not chain:
            return found
        here = f"class:{rel}:{cls}" if cls is not None else None
        if receiver is None:
            if chain[0] in ("self", "cls") and len(chain) == 2 and here:
                return self.method_in(here, chain[1], own=False)
            return None
        if receiver == ["super"]:
            return self.method_in(here, chain[-1], own=False) if here and len(chain) == 2 else None
        if receiver[0] == "super":  # super(X, self): what X's bases give
            named = self._instance_of(["ann", *receiver[1:]], rel, cls)
            known = named is not None and named.startswith("class:")
            return self.method_in(named, chain[-1], own=False) if known and named else None
        owner = self._instance_of(receiver, rel, cls)
        if owner is None:
            return None
        if owner.startswith("class:"):
            return self.method_in(owner, chain[-1])
        target = self.member(owner[5:], chain[-1])
        return None if target is None or target.startswith("file:") else target


def attribute_chain(node: ast.expr) -> list[str]:
    """``a.b.c`` as ``["a", "b", "c"]``; empty for anything that isn't a plain dotted name."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return []
    parts.append(node.id)
    return parts[::-1]
