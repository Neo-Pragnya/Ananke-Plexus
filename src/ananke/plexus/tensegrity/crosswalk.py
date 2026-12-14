"""The crosswalk: who owns each decision of the integration and how far its evidence goes.

``crosswalk.yaml`` (next to this file, shipped in the wheel) is a ``models.Crosswalk``. :func:`check` resolves
each row's ``test_id`` against the repository's tests and reports:

- ``ownership_ambiguity`` when two different owners claim one ``decision`` (the check fails rather than listing a
  verified capability twice);
- ``unresolved_test`` when a row above ``specified`` names no resolvable ``test_id``: its effective maturity
  becomes ``specified`` and the reason is added to ``missing_evidence``;
- ``missing_fixture`` when ``fixture_sha256`` does not match the vendored fixture digest file.

A ``test_id`` is a pytest node id relative to the repository (see :func:`resolve_test_id`). Needs neither package.
Owner: **WP-C** (this file, ``crosswalk.yaml``, ``scripts/tensegrity_traceability.py``).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from ananke.plexus.tensegrity.errors import InvalidInputError
from ananke.plexus.tensegrity.models import (
    Crosswalk,
    CrosswalkFinding,
    CrosswalkReport,
    CrosswalkRow,
    Maturity,
)

CROSSWALK_FILE = Path(__file__).with_name("crosswalk.yaml")
#: The vendored fixture digest file (relative to the repository root): ``files`` and ``sets`` hold every digest a
#: row may cite as its ``fixture_sha256``.
FIXTURE_DIGESTS = "tests/fixtures/tensegrity/guide/DIGESTS.json"
MATURITY_ORDER: tuple[Maturity, ...] = ("specified", "implemented", "exercised", "verified")
TRACEABILITY_PAGE = "docs/reference/tensegrity-traceability.md"


def load_crosswalk(path: Path | None = None) -> Crosswalk:
    """Read and validate a crosswalk file (default: the shipped ``crosswalk.yaml``). Raises ``InvalidInputError``."""
    source = CROSSWALK_FILE if path is None else path
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise InvalidInputError(f"no such file: {source}", str(source)) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise InvalidInputError(f"cannot read {source}: {exc}", str(source)) from exc
    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise InvalidInputError(f"cannot parse {source} as YAML: {exc}", str(source)) from exc
    if not isinstance(data, dict):
        raise InvalidInputError(f"{source} must hold one mapping with a rows list", str(source))
    try:
        crosswalk = Crosswalk.model_validate(data)
    except ValidationError as exc:
        raise InvalidInputError(f"{source} is not a valid crosswalk: {exc}", str(source)) from exc
    for row in crosswalk.rows:
        if row.evaluator_id and not row.evaluator_version:
            raise InvalidInputError(
                f"{source}: the row {row.decision!r} names evaluator {row.evaluator_id} without its version",
                str(source),
            )
    return crosswalk


def _test_names(path: Path) -> set[str]:
    """``name`` for each module-level test function and ``Class::name`` for each test method."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return set()
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
            "test"
        ):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for item in node.body:
                if isinstance(
                    item, ast.FunctionDef | ast.AsyncFunctionDef
                ) and item.name.startswith("test"):
                    names.add(f"{node.name}::{item.name}")
    return names


def resolve_test_id(test_id: str | None, repo_root: Path | None) -> bool:
    """Whether ``test_id`` names a real test under ``repo_root``.

    Accepted forms: ``path.py`` (a file with at least one test), ``path.py::name`` and ``path.py::Class::name``,
    with an optional parametrisation suffix ``[...]``. ``name`` may also be a prefix that ends on a word boundary
    (``test_int_graph_ac01`` matches ``test_int_graph_ac01_late_span``), so a row can name a test by its
    acceptance ID. The path must stay inside the repository.
    """
    if not test_id or repo_root is None:
        return False
    file_part, _, name = test_id.partition("::")
    root = repo_root.resolve()
    path = (root / file_part).resolve()
    if path.suffix != ".py" or not path.is_relative_to(root) or not path.is_file():
        return False
    names = _test_names(path)
    if not name:
        return bool(names)
    name = name.split("[", 1)[0]
    return any(n == name or n.startswith(name + "_") for n in names)


def _known_fixture_digests(repo_root: Path | None) -> set[str]:
    if repo_root is None:
        return set()
    try:
        data = json.loads((repo_root / FIXTURE_DIGESTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    known: set[str] = set()
    for group in ("files", "sets"):
        values = data.get(group) if isinstance(data, dict) else None
        if isinstance(values, dict):
            known.update(str(v) for v in values.values())
    return known


def _cap(maturity: Maturity, ceiling: Maturity) -> Maturity:
    return min(maturity, ceiling, key=MATURITY_ORDER.index)


def check(crosswalk: Crosswalk | None = None, *, repo_root: Path | None = None) -> CrosswalkReport:
    """Check a crosswalk (default: the shipped one). ``repo_root`` is where ``tests/`` is looked up for
    ``test_id``; when None (an installed wheel without tests) every ``test_id`` is unresolvable and is reported.

    Effective maturity: a decision with two owners drops every one of its rows to ``specified``; a row above
    ``specified`` whose test does not resolve drops to ``specified``; a row citing a fixture digest that is not in
    the vendored digest file, or an evaluator claim above ``implemented`` without a fixture digest, is capped at
    ``implemented``. Each drop adds its reason to the row's ``missing_evidence`` and one finding.
    """
    source = load_crosswalk() if crosswalk is None else crosswalk
    owners: dict[str, set[str]] = {}
    for row in source.rows:
        owners.setdefault(row.decision, set()).add(row.owner)
    ambiguous = {decision: sorted(names) for decision, names in owners.items() if len(names) > 1}
    digests = _known_fixture_digests(repo_root)

    findings: list[CrosswalkFinding] = []
    for decision, names in sorted(ambiguous.items()):
        spec_ids = sorted({r.spec_id for r in source.rows if r.decision == decision})
        findings.append(
            CrosswalkFinding(
                code="ownership_ambiguity",
                decision=decision,
                spec_id=spec_ids[0] if len(spec_ids) == 1 else None,
                owners=names,
                detail=f"{len(names)} owners claim this decision: {', '.join(names)}",
            )
        )

    rows: list[CrosswalkRow] = []
    for row in source.rows:
        maturity: Maturity = row.maturity
        missing = list(row.missing_evidence)
        if row.decision in ambiguous:
            maturity = "specified"
            missing.append(
                f"one owner for this decision (claimed by {', '.join(ambiguous[row.decision])})"
            )
        if row.maturity != "specified" and not resolve_test_id(row.test_id, repo_root):
            reason = (
                "no test id"
                if not row.test_id
                else f"test {row.test_id} does not resolve"
                + ("" if repo_root is not None else " (no repository to look it up in)")
            )
            missing.append(reason)
            maturity = "specified"
            findings.append(
                CrosswalkFinding(
                    code="unresolved_test",
                    decision=row.decision,
                    spec_id=row.spec_id,
                    owners=[row.owner],
                    detail=f"{row.maturity} claim refused: {reason}",
                )
            )
        fixture_problem = ""
        if row.fixture_sha256 is not None and row.fixture_sha256 not in digests:
            fixture_problem = f"fixture {row.fixture_sha256} is not a vendored fixture digest"
        elif (
            row.fixture_sha256 is None
            and row.evaluator_id
            and MATURITY_ORDER.index(row.maturity) > MATURITY_ORDER.index("implemented")
        ):
            fixture_problem = f"evaluator {row.evaluator_id} claim names no fixture version"
        if fixture_problem:
            missing.append(fixture_problem)
            maturity = _cap(maturity, "implemented")
            findings.append(
                CrosswalkFinding(
                    code="missing_fixture",
                    decision=row.decision,
                    spec_id=row.spec_id,
                    owners=[row.owner],
                    detail=fixture_problem,
                )
            )
        rows.append(row.model_copy(update={"maturity": maturity, "missing_evidence": missing}))
    return CrosswalkReport(rows=rows, findings=findings)


def _cell(value: str | None) -> str:
    if not value:
        return "-"
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def render_traceability(crosswalk: Crosswalk) -> str:
    """The reference page ``docs/reference/tensegrity-traceability.md``: every row of the crosswalk as declared,
    sorted by specification ID and decision, with counts per maturity. ``scripts/tensegrity_traceability.py``
    writes it; a test fails when the committed page differs."""
    rows = sorted(
        crosswalk.rows,
        key=lambda r: (r.spec_id, r.decision, r.owner, r.test_id or "", r.artifact or ""),
    )
    counts = {m: sum(1 for r in rows if r.maturity == m) for m in MATURITY_ORDER}
    lines = [
        "# Tensegrity traceability",
        "",
        "<!-- Generated from src/ananke/plexus/tensegrity/crosswalk.yaml by scripts/tensegrity_traceability.py."
        " Do not edit by hand. -->",
        "",
        "Each row is one decision of the SAMYA and Dhrithi integration: the one owner accountable for it, how far"
        " its evidence goes, the specification acceptance ID, the artifact and the test that exercises it.",
        "",
        "Maturity: `specified` (written down, not built), `implemented` (code and a named test exist),"
        " `exercised` (run on a saved fixture), `verified` (the acceptance test for the ID resolves and passes in"
        " this repository). This page shows the maturity each row declares. `ananke tensegrity crosswalk --check`"
        " computes the effective maturity: a claim whose test does not resolve drops to `specified`, a decision"
        " with two owners is an `ownership_ambiguity`, and a fixture digest that is not vendored caps a claim at"
        " `implemented`. Count only verified rows for release readiness.",
        "",
        "| Maturity | Rows |",
        "|---|---|",
        *(f"| {m} | {counts[m]} |" for m in MATURITY_ORDER),
        "",
        "| Spec ID | Decision | Owner | Maturity | Artifact | Test | Scope | Missing evidence |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        scope = []
        if row.evaluator_id:
            scope.append(f"evaluator `{row.evaluator_id}` v{row.evaluator_version}")
        if row.fixture_sha256:
            scope.append(f"fixture `{row.fixture_sha256[:12]}…`")
        if row.source is not None:
            scope.append(
                f"source `{row.source.path}`"
                + (f" @ `{row.source.commit}`" if row.source.commit else "")
            )
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{row.spec_id}`",
                    _cell(row.decision),
                    f"`{row.owner}`",
                    row.maturity,
                    f"`{row.artifact}`" if row.artifact else "-",
                    f"`{row.test_id}`" if row.test_id else "-",
                    _cell("; ".join(scope)),
                    _cell("; ".join(row.missing_evidence)),
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "CROSSWALK_FILE",
    "FIXTURE_DIGESTS",
    "MATURITY_ORDER",
    "TRACEABILITY_PAGE",
    "check",
    "load_crosswalk",
    "render_traceability",
    "resolve_test_id",
]
