"""The optional boundary: find, pin and import ``samya`` and ``dhrithi`` without making them dependencies.

Nothing here imports either package at module import. :func:`probe` reads installed metadata only (and imports
the package only when ``check_import=True``); :func:`require` imports it and raises
:class:`~ananke.plexus.tensegrity.errors.ExtraNotInstalledError` when it is not usable.

``ANANKE_TENSEGRITY_DISABLE`` takes a comma-separated list of package names (``samya``, ``dhrithi``, or ``all``)
and makes them behave exactly as if they were not installed. It is how the missing-extra paths are exercised in
an environment that has the packages.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import os
import re
from collections.abc import Mapping
from types import ModuleType
from typing import Final

from ananke.plexus.tensegrity.errors import ExtraNotInstalledError, PackageName
from ananke.plexus.tensegrity.models import DoctorReport, PackagePin

DISABLE_ENV: Final = "ANANKE_TENSEGRITY_DISABLE"
PACKAGES: Final[tuple[PackageName, ...]] = ("samya", "dhrithi")
REQUIREMENTS: Final[Mapping[PackageName, str]] = {
    "samya": "samya>=0.1.1,<0.2",
    "dhrithi": "dhrithi>=0.1.1,<0.2",
}
_RANGE: Final[Mapping[PackageName, tuple[tuple[int, int, int], tuple[int, int, int]]]] = {
    "samya": ((0, 1, 1), (0, 2, 0)),
    "dhrithi": ((0, 1, 1), (0, 2, 0)),
}

COMMAND_REQUIREMENTS: Final[Mapping[str, tuple[PackageName, ...]]] = {
    "doctor": (),
    "import-decisions": ("dhrithi",),
    "forecast": ("samya",),
    "record": ("dhrithi",),
    "verify": ("dhrithi",),
    "replay": ("dhrithi",),
    "crosswalk": (),
}
"""Which packages each ``ananke tensegrity`` command cannot run without. ``record``, ``verify`` and ``replay`` use
``samya`` when it is there and record ``extra_missing`` for the feasibility side when it is not."""


def disabled_packages(environ: Mapping[str, str] | None = None) -> frozenset[PackageName]:
    """The packages named in ``ANANKE_TENSEGRITY_DISABLE`` (``all`` names both; unknown names are ignored)."""
    raw = (os.environ if environ is None else environ).get(DISABLE_ENV, "")
    names = {part.strip().lower() for part in raw.split(",") if part.strip()}
    if "all" in names:
        return frozenset(PACKAGES)
    return frozenset(p for p in PACKAGES if p in names)


def install_hint(name: PackageName) -> str:
    """The install command for a package's extra."""
    return f'pip install "ananke-plexus[{name}]"'


def _release(version: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?", version)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)


def _files_sha256(dist: importlib.metadata.Distribution, name: str) -> str | None:
    files = dist.files
    if not files:
        return None
    lines: list[str] = []
    for entry in files:
        path = entry.as_posix()
        if not path.startswith(f"{name}/") or "/__pycache__/" in path:
            continue
        if entry.hash is None:
            return None
        lines.append(f"{path},{entry.hash.mode}={entry.hash.value}")
    if not lines:
        return None
    return hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()


def probe(name: PackageName, *, check_import: bool = False) -> PackagePin:
    """Pin one package as installed here. Reads ``importlib.metadata`` only; imports the package only when
    ``check_import`` is true and it is installed and not disabled."""
    disabled = name in disabled_packages()
    try:
        dist = importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return PackagePin(
            name=name, requirement=REQUIREMENTS[name], installed=False, disabled=disabled
        )
    version = dist.version
    release = _release(version)
    low, high = _RANGE[name]
    importable: bool | None = None
    import_error: str | None = None
    if check_import and not disabled:
        try:
            importlib.import_module(name)
            importable = True
        except Exception as exc:  # a broken native wheel raises more than ImportError
            importable, import_error = False, f"{type(exc).__name__}: {exc}"
    return PackagePin(
        name=name,
        requirement=REQUIREMENTS[name],
        installed=True,
        disabled=disabled,
        version=version,
        in_range=None if release is None else low <= release < high,
        files_sha256=_files_sha256(dist, name),
        importable=importable,
        import_error=import_error,
    )


def probe_all(*, check_import: bool = False) -> list[PackagePin]:
    """:func:`probe` for both packages, ``samya`` first."""
    return [probe(p, check_import=check_import) for p in PACKAGES]


def doctor_report(*, check_import: bool = True) -> DoctorReport:
    """What ``ananke tensegrity doctor`` reports."""
    return DoctorReport(
        disable_env=os.environ.get(DISABLE_ENV), packages=probe_all(check_import=check_import)
    )


def require(name: PackageName) -> ModuleType:
    """Import and return ``samya`` or ``dhrithi``, or raise :class:`ExtraNotInstalledError`.

    Disabled (``ANANKE_TENSEGRITY_DISABLE``) is checked first, so a disabled package is never imported.
    """
    if name in disabled_packages():
        raise ExtraNotInstalledError(name, reason="disabled")
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name:
            raise ExtraNotInstalledError(name) from exc
        raise ExtraNotInstalledError(name, reason="import_failed", detail=str(exc)) from exc
    except ImportError as exc:
        raise ExtraNotInstalledError(name, reason="import_failed", detail=str(exc)) from exc


def require_for(command: str) -> None:
    """Raise :class:`ExtraNotInstalledError` for the first package ``command`` needs and cannot use."""
    for name in COMMAND_REQUIREMENTS.get(command, ()):
        require(name)


def available(name: PackageName) -> bool:
    """True when :func:`require` would succeed (imports the package if it is not disabled)."""
    try:
        require(name)
    except ExtraNotInstalledError:
        return False
    return True


__all__ = [
    "COMMAND_REQUIREMENTS",
    "DISABLE_ENV",
    "PACKAGES",
    "REQUIREMENTS",
    "available",
    "disabled_packages",
    "doctor_report",
    "install_hint",
    "probe",
    "probe_all",
    "require",
    "require_for",
]
