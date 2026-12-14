"""Calls into ``dhrithi``: compile, coverage, case sanitizing, manifests and verification.

Every function imports ``dhrithi`` through ``_optional.require("dhrithi")`` (so it raises
``ExtraNotInstalledError`` when the extra is missing or disabled) and wraps any ``DhrithiError`` as
``PackageError.wrap("dhrithi", exc)``, keeping the code verbatim. Inputs are JSON documents (``Mapping``), never
``dhrithi`` types, so callers need not import the package.

Owner: **WP-A**. Every body raises ``NotImplementedError("WP-A")`` until WP-A lands; signatures are frozen.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from ananke.plexus.tensegrity.models import (
    ArtifactPin,
    AuthorityVerdict,
    VerificationFinding,
    VerificationStatus,
)
from ananke.plexus.tensegrity.store import TensegrityStore


class CompiledBundle(BaseModel):
    """A ``dhrithi.ContractBundle``: the ``dhrithi.contract/1`` object and its ``bundle_sha256`` verbatim."""

    model_config = ConfigDict(extra="forbid")
    bundle: dict[str, Any]
    bundle_sha256: str


class SanitizedCase(BaseModel):
    """A ``dhrithi.RegressionCase``: ``case_id``, ``input_sha256``, ``dropped_fields`` and the full document."""

    model_config = ConfigDict(extra="forbid")
    case_id: str
    input_sha256: str
    dropped_fields: list[str]
    document: dict[str, Any]


class ManifestVerification(BaseModel):
    """``dhrithi.verify`` verbatim: status, manifest id and findings (``source="dhrithi"``)."""

    model_config = ConfigDict(extra="forbid")
    status: VerificationStatus
    manifest_id: str
    findings: list[VerificationFinding]


def compile_bundle(requirements: Mapping[str, Any], release_id: str) -> CompiledBundle:
    """``dhrithi.compile_contract(requirements, release_id)``. ``requirements`` is a Dhrithi requirement set
    (``{"subject", "sources", "obligations"}``)."""
    raise NotImplementedError("WP-A: dhrithi_adapter.compile_bundle")


def authority(
    requirements: Mapping[str, Any],
    receipt: Mapping[str, Any],
    *,
    release_id: str,
    deployment_id: str,
    events: Sequence[Mapping[str, Any]] | None = None,
    store: TensegrityStore | None = None,
) -> AuthorityVerdict:
    """The authority verdict: compile (or take an already compiled ``dhrithi.contract/1`` bundle, recognised by its
    ``schema``), then ``dhrithi.assess_coverage(bundle, receipt, deployment_id, events)``.

    Statuses are verbatim; an ``UnsupportedVersionError`` gives ``availability="unsupported"``; another
    ``DhrithiError`` raises ``PackageError``. With ``store`` the bundle and receipt are stored by digest.
    Raises ``ExtraNotInstalledError`` without dhrithi (``record`` catches it and records ``extra_missing``).
    """
    raise NotImplementedError("WP-A: dhrithi_adapter.authority")


def sanitize_case(case: Mapping[str, Any]) -> SanitizedCase:
    """``dhrithi.sanitize_candidate`` for a ``dhrithi.regression-candidate/1``; a document that is already a
    ``dhrithi.regression-case/1`` is returned as is (its ``input_sha256`` verbatim)."""
    raise NotImplementedError("WP-A: dhrithi_adapter.sanitize_case")


def build_manifest(record_dir: Path, manifest_id: str, artifacts: Sequence[ArtifactPin]) -> Path:
    """Write ``dhrithi-manifest.json`` into ``record_dir`` with ``dhrithi.build_manifest``. Dhrithi kinds keep their
    kind; Plexus kinds are listed as ``file``. A receipt depends on its bundle. Returns the manifest path."""
    raise NotImplementedError("WP-A: dhrithi_adapter.build_manifest")


def verify_manifest(record_dir: Path) -> ManifestVerification:
    """``dhrithi.verify(record_dir / "dhrithi-manifest.json")`` verbatim."""
    raise NotImplementedError("WP-A: dhrithi_adapter.verify_manifest")


__all__ = [
    "CompiledBundle",
    "ManifestVerification",
    "SanitizedCase",
    "authority",
    "build_manifest",
    "compile_bundle",
    "sanitize_case",
    "verify_manifest",
]
