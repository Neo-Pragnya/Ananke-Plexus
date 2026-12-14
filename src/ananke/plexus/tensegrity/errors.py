"""Typed errors of the SAMYA and Dhrithi integration.

Every error carries a stable machine-readable ``code``, a ``message`` for people, the ``path`` of the input it
concerns (empty when none applies) and the CLI ``exit_code`` it maps to: 2 for usage, a missing extra or input a
package refused; 1 for an integrity conflict. A valid input with a bad outcome (insufficient coverage, a partial
allocation, a failed verdict) is a result status, never an exception.

This module imports neither ``samya`` nor ``dhrithi``. :class:`PackageError` reads a package exception by its
attributes, so it can wrap one without importing the package that raised it.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

PackageName = Literal["samya", "dhrithi"]
"""The two optional packages this integration consumes."""

EXTRA_NOT_INSTALLED = "EXTRA_NOT_INSTALLED"
SEAL_MISMATCH = "SEAL_MISMATCH"
INVALID_INPUT = "INVALID_INPUT"


class TensegrityError(Exception):
    """Base class. ``code`` is stable; ``message`` is for people; ``path`` names the input concerned."""

    exit_code: ClassVar[int] = 2

    def __init__(self, code: str, message: str, path: str = "") -> None:
        super().__init__(f"{code}: {message}" + (f" (at {path})" if path else ""))
        self.code = code
        self.message = message
        self.path = path

    def as_dict(self) -> dict[str, Any]:
        """The error as a JSON-ready object (the CLI prints this for ``--json``)."""
        return {"code": self.code, "message": self.message, "path": self.path}


class InvalidInputError(TensegrityError):
    """An input file or argument Plexus itself cannot read (absent file, not JSON, wrong shape).

    Input a package refuses is a :class:`PackageError` instead, carrying the package's own code.
    """

    def __init__(self, message: str, path: str = "") -> None:
        super().__init__(INVALID_INPUT, message, path)


class ExtraNotInstalledError(TensegrityError):
    """A command or function needs ``samya`` or ``dhrithi`` and it is not usable.

    ``reason`` says why: ``not_installed`` (no distribution found), ``disabled`` (named in
    ``ANANKE_TENSEGRITY_DISABLE``) or ``import_failed`` (installed, but importing it raised; ``detail`` holds the
    exception text). ``extra`` is the Plexus extra that installs it and ``hint`` the exact install command.
    """

    def __init__(
        self,
        package: PackageName,
        *,
        reason: Literal["not_installed", "disabled", "import_failed"] = "not_installed",
        detail: str = "",
    ) -> None:
        self.package: PackageName = package
        self.extra: str = package
        self.reason = reason
        self.detail = detail
        self.hint = f'pip install "ananke-plexus[{package}]"'
        if reason == "disabled":
            message = f"{package} is disabled by ANANKE_TENSEGRITY_DISABLE; remove it from that variable to use it"
        elif reason == "import_failed":
            message = f"{package} is installed but could not be imported ({detail}); reinstall it: {self.hint}"
        else:
            message = f"this needs the optional package {package}; install it: {self.hint}"
        super().__init__(EXTRA_NOT_INSTALLED, message)

    def as_dict(self) -> dict[str, Any]:
        return {
            **super().as_dict(),
            "package": self.package,
            "extra": self.extra,
            "reason": self.reason,
            "hint": self.hint,
        }


class SealMismatchError(TensegrityError):
    """A stored record's seal does not match its content: ``expected`` is the stored digest, ``actual`` what the
    content gives now (``None`` when it could not be computed). An integrity conflict, so exit code 1."""

    exit_code: ClassVar[int] = 1

    def __init__(self, message: str, *, expected: str, actual: str | None, path: str = "") -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(SEAL_MISMATCH, message, path)

    def as_dict(self) -> dict[str, Any]:
        return {**super().as_dict(), "expected": self.expected, "actual": self.actual}


class PackageError(TensegrityError):
    """A ``SamyaError`` or ``DhrithiError`` raised by a package, with the package's ``code`` kept verbatim.

    ``package`` names who raised it. ``path`` is SAMYA's ``path``, or the path of Dhrithi's first issue.
    ``issues`` holds Dhrithi's issues as ``{"code", "path", "message"}`` objects (empty for SAMYA) and
    ``details`` SAMYA's ``details`` (``None`` for Dhrithi). ``family`` is the package exception's class name
    (``ValidationError``, ``UnsupportedVersionError``, ``CompileError``, ``StoreError``, ...).
    """

    def __init__(
        self,
        package: PackageName,
        code: str,
        message: str,
        path: str = "",
        *,
        family: str = "",
        issues: tuple[dict[str, str], ...] = (),
        details: Any = None,
    ) -> None:
        self.package: PackageName = package
        self.family = family
        self.issues = issues
        self.details = details
        super().__init__(code, message, path)

    @property
    def unsupported(self) -> bool:
        """True when the package refused the input as unsupported (a schema major or feature it does not read).
        Adapters record such a verdict as ``availability="unsupported"`` rather than ``"failed"``."""
        return self.family in {
            "UnsupportedVersionError",
            "UnsupportedFeatureError",
        } or self.code.startswith(("unsupported", "unsupported_"))

    @classmethod
    def wrap(cls, package: PackageName, exc: BaseException) -> PackageError:
        """Wrap a package exception, reading ``code``, ``message``, ``path``, ``issues`` and ``details``."""
        code = str(getattr(exc, "code", "") or "internal")
        message = str(getattr(exc, "message", "") or exc)
        raw_issues = getattr(exc, "issues", ()) or ()
        issues = tuple(
            {
                "code": str(getattr(i, "code", "")),
                "path": str(getattr(i, "path", "")),
                "message": str(getattr(i, "message", "")),
            }
            for i in raw_issues
        )
        path = str(getattr(exc, "path", "") or (issues[0]["path"] if issues else ""))
        return cls(
            package,
            code,
            message,
            path,
            family=type(exc).__name__,
            issues=issues,
            details=getattr(exc, "details", None),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            **super().as_dict(),
            "package": self.package,
            "family": self.family,
            "issues": list(self.issues),
        }


__all__ = [
    "EXTRA_NOT_INSTALLED",
    "INVALID_INPUT",
    "SEAL_MISMATCH",
    "ExtraNotInstalledError",
    "InvalidInputError",
    "PackageError",
    "PackageName",
    "SealMismatchError",
    "TensegrityError",
]
