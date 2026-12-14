"""Calls into ``dhrithi``: compile, coverage, case sanitizing, manifests and verification.

Every function imports ``dhrithi`` through ``_optional.require("dhrithi")`` (so it raises
``ExtraNotInstalledError`` when the extra is missing or disabled) and wraps any ``DhrithiError`` as
``PackageError.wrap("dhrithi", exc)``, keeping the code verbatim. Inputs are JSON documents (``Mapping``), never
``dhrithi`` types, so callers need not import the package.

Nothing here recomputes a Dhrithi answer: digests, coverage, sanitizing and manifest checks are all Dhrithi's, and
their statuses and codes are copied verbatim. Owner: **WP-A**.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, cast

from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.errors import InvalidInputError, PackageError
from ananke.plexus.tensegrity.models import (
    ArtifactPin,
    AuthorityVerdict,
    CoverageMismatch,
    CoverageReason,
    CoverageStatus,
    RuleAssessment,
    RuleCoverageEntry,
    VerificationFinding,
    VerificationStatus,
)
from ananke.plexus.tensegrity.store import DHRITHI_MANIFEST_FILE, TensegrityStore

DHRITHI_KINDS = frozenset({"contract_bundle", "capability_receipt", "decision_event", "file"})
"""The artifact kinds a ``dhrithi.manifest/1`` knows (``dhrithi.provenance.ARTIFACT_KINDS``); every other
``ArtifactKind`` is listed there as ``file``."""

CASE_SCHEMA = "dhrithi.regression-case/1"
CONTRACT_SCHEMA_PREFIX = "dhrithi.contract/"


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


def _dhrithi() -> ModuleType:
    return _optional.require("dhrithi")


def _mapping(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InvalidInputError(f"{what} must be a JSON object")
    return dict(value)


def finding_from_dhrithi(finding: Any) -> VerificationFinding:
    """A ``dhrithi.provenance.Finding`` as a :class:`VerificationFinding` (``source="dhrithi"``), verbatim."""
    actual = finding.actual
    return VerificationFinding(
        source="dhrithi",
        status=cast(VerificationStatus, str(finding.status)),
        code=finding.code,
        artifact=finding.artifact,
        message=finding.message,
        expected=dict(finding.expected),
        actual=None if actual is None else dict(actual),
    )


def compile_bundle(requirements: Mapping[str, Any], release_id: str) -> CompiledBundle:
    """``dhrithi.compile_contract(requirements, release_id)``. ``requirements`` is a Dhrithi requirement set
    (``{"subject", "sources", "obligations"}``)."""
    dhrithi = _dhrithi()
    req = _mapping(requirements, "the requirement set")
    try:
        compiled = dhrithi.compile_contract(req, release_id)
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc
    return CompiledBundle(bundle=dict(compiled.bundle), bundle_sha256=compiled.bundle_sha256)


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

    A compiled bundle given for another release than ``release_id`` is refused with ``InvalidInputError``: the
    verdict would otherwise name a release the bundle was not compiled for.
    """
    dhrithi = _dhrithi()
    req = _mapping(requirements, "the requirement set or bundle")
    rec = _mapping(receipt, "the receipt")
    given_bundle = str(req.get("schema", "")).startswith(CONTRACT_SCHEMA_PREFIX)
    if given_bundle and req.get("release_id") != release_id:
        raise InvalidInputError(
            f"the bundle was compiled for release {req.get('release_id')!r}, not {release_id!r}"
        )
    try:
        if given_bundle:
            bundle, bundle_sha256 = req, None
        else:
            compiled = dhrithi.compile_contract(req, release_id)
            bundle, bundle_sha256 = dict(compiled.bundle), compiled.bundle_sha256
        report = dhrithi.assess_coverage(
            bundle, rec, deployment_id, None if events is None else [dict(e) for e in events]
        )
        receipt_sha256 = dhrithi.content_digest(rec)
        if bundle_sha256 is None:
            bundle_sha256 = report.bundle_sha256
    except dhrithi.UnsupportedVersionError as exc:
        err = PackageError.wrap("dhrithi", exc)
        return AuthorityVerdict(
            availability="unsupported",
            release_id=release_id,
            deployment_id=deployment_id,
            error_code=err.code,
            error_message=err.message,
        )
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc

    rules = list(report.rules)
    exercised: int | None = None
    if events is not None and rules and all(r.exercised is not None for r in rules):
        exercised = sum(int(r.exercised) for r in rules)
    try:
        verdict = AuthorityVerdict(
            availability="recorded",
            status=cast(CoverageStatus, str(report.status)),
            release_id=release_id,
            deployment_id=deployment_id,
            bundle_sha256=bundle_sha256,
            receipt_sha256=receipt_sha256,
            preventive_covered=None if report.preventive is None else report.preventive.covered,
            preventive_total=None if report.preventive is None else report.preventive.total,
            observational_covered=None
            if report.observational is None
            else report.observational.covered,
            observational_total=None
            if report.observational is None
            else report.observational.total,
            exercised=exercised,
            unmatched_events=report.unmatched_events,
            evidence=dict(report.evidence),
            rules=[
                RuleCoverageEntry(
                    rule_id=r.rule_id,
                    source_id=r.source_id,
                    assessment=cast(RuleAssessment, str(r.assessment)),
                    exercised=r.exercised,
                    mismatches=[
                        CoverageMismatch(field=x.field, required=x.required, claimed=x.claimed)
                        for x in r.mismatches
                    ],
                )
                for r in rules
            ],
            reasons=[
                CoverageReason(code=x.code, field=x.field, expected=x.expected, found=x.found)
                for x in report.reasons
            ],
        )
    except PydanticValidationError as exc:
        # a value this contract does not know (a newer Dhrithi): never guess, record it as unsupported
        return AuthorityVerdict(
            availability="unsupported",
            release_id=release_id,
            deployment_id=deployment_id,
            bundle_sha256=bundle_sha256,
            receipt_sha256=receipt_sha256,
            error_code="unsupported_value",
            error_message=str(exc.errors()[0].get("msg", exc)),
        )
    if store is not None:
        if bundle_sha256 is not None:
            store.put_object(bundle, sha256=bundle_sha256, kind="contract_bundle", name="bundle")
        store.put_object(rec, sha256=receipt_sha256, kind="capability_receipt", name="receipt")
    return verdict


def sanitize_case(case: Mapping[str, Any]) -> SanitizedCase:
    """``dhrithi.sanitize_candidate`` for a ``dhrithi.regression-candidate/1``; a document that is already a
    ``dhrithi.regression-case/1`` is returned as is (its ``input_sha256`` verbatim)."""
    dhrithi = _dhrithi()
    doc = _mapping(case, "the case")
    if doc.get("schema") == CASE_SCHEMA:
        try:
            return SanitizedCase(
                case_id=doc["case_id"],
                input_sha256=doc["input_sha256"],
                dropped_fields=list(doc.get("dropped_fields", [])),
                document=doc,
            )
        except (KeyError, TypeError, PydanticValidationError) as exc:
            raise InvalidInputError(f"not a {CASE_SCHEMA} document: {exc}") from exc
    try:
        sanitized = dhrithi.sanitize_candidate(doc)
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc
    return SanitizedCase(
        case_id=sanitized.case_id,
        input_sha256=sanitized.input_sha256,
        dropped_fields=list(sanitized.dropped_fields),
        document=dict(sanitized.to_json()),
    )


def _receipt_bundle(
    record_dir: Path, pin: ArtifactPin, bundles: Sequence[ArtifactPin]
) -> tuple[str, ...]:
    """The bundle a receipt depends on: the only bundle pinned, or the one whose digest the receipt names."""
    if len(bundles) == 1:
        return (bundles[0].name,)
    try:
        named = json.loads((record_dir / pin.path).read_text(encoding="utf-8")).get("bundle_sha256")
    except (OSError, ValueError, AttributeError):
        return ()
    return tuple(b.name for b in bundles if b.sha256 == named)[:1]


def build_manifest(record_dir: Path, manifest_id: str, artifacts: Sequence[ArtifactPin]) -> Path:
    """Write ``dhrithi-manifest.json`` into ``record_dir`` with ``dhrithi.build_manifest``. Dhrithi kinds keep their
    kind; Plexus kinds are listed as ``file``. A receipt depends on its bundle. Returns the manifest path.

    Dhrithi validates every entry before reading a file: a path that leaves ``record_dir`` (``unsafe_path``) or
    resolves outside it through a link (``invalid_request``) raises ``PackageError`` and nothing is written."""
    dhrithi = _dhrithi()
    bundles = [p for p in artifacts if p.kind == "contract_bundle"]
    specs = [
        dhrithi.ArtifactSpec(
            name=pin.name,
            kind=pin.kind if pin.kind in DHRITHI_KINDS else "file",
            path=pin.path,
            depends_on=_receipt_bundle(record_dir, pin, bundles)
            if pin.kind == "capability_receipt"
            else (),
        )
        for pin in artifacts
    ]
    try:
        manifest = dhrithi.build_manifest(record_dir, manifest_id, specs)
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc
    path = record_dir / DHRITHI_MANIFEST_FILE
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def verify_manifest(record_dir: Path) -> ManifestVerification:
    """``dhrithi.verify(record_dir / "dhrithi-manifest.json")`` verbatim. An absent, unreadable or invalid manifest
    raises ``PackageError`` with Dhrithi's code (``invalid_request``, ``duplicate_key``, ...)."""
    dhrithi = _dhrithi()
    try:
        report = dhrithi.verify(record_dir / DHRITHI_MANIFEST_FILE)
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc
    return ManifestVerification(
        status=cast(VerificationStatus, str(report.status)),
        manifest_id=report.manifest_id,
        findings=[finding_from_dhrithi(f) for f in report.findings],
    )


__all__ = [
    "CASE_SCHEMA",
    "DHRITHI_KINDS",
    "CompiledBundle",
    "ManifestVerification",
    "SanitizedCase",
    "authority",
    "build_manifest",
    "compile_bundle",
    "finding_from_dhrithi",
    "sanitize_case",
    "verify_manifest",
]
