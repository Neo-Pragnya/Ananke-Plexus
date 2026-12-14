"""``ananke tensegrity``: SAMYA and Dhrithi as optional extras, plus ``graph observed`` and ``lifecycle
reconcile|operations``.

Thin wrappers over the frozen functions in ``ananke.plexus.tensegrity``, ``graph.observed`` and
``lifecycle.operations``. Nothing here imports ``samya`` or ``dhrithi``; every command imports its implementation
inside the function, so ``ananke --help`` costs nothing.

Exit codes: 0 ok; 1 gate BLOCK, an integrity problem (verification not ``verified``, a conflicting or refused
decision, a crosswalk finding with ``--check``, an operation left ambiguous); 2 usage, unreadable input, input a
package refused, or a missing extra (``ExtraNotInstalledError``, with the install command on stderr).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NoReturn, cast

import typer
from pydantic import BaseModel

from ananke.plexus.cli.rendering import render_result

tensegrity_app = typer.Typer(
    help=(
        "SAMYA and Dhrithi (optional extras): import decisions, forecast, record three verdicts for a release, "
        'verify and replay. Install with: pip install "ananke-plexus\\[tensegrity]"'
    )
)

_JSON = typer.Option(False, "--json", help="Machine-readable output")
_PROJECT = typer.Option(Path("."), "--project", help="Repository root")


def _fail(exc: Exception) -> NoReturn:
    """Print a typed error on stderr and exit with its code (2 unless the error says otherwise)."""
    code = getattr(exc, "code", "ERROR")
    message = getattr(exc, "message", str(exc))
    typer.echo(f"error: {message} ({code})", err=True)
    hint = getattr(exc, "hint", None)
    if hint:
        typer.echo(f"hint: {hint}", err=True)
    raise typer.Exit(int(getattr(exc, "exit_code", 2))) from exc


def _require(command: str) -> None:
    from ananke.plexus.tensegrity._optional import require_for
    from ananke.plexus.tensegrity.errors import ExtraNotInstalledError

    try:
        require_for(command)
    except ExtraNotInstalledError as exc:
        _fail(exc)


def _read_json(path: Path) -> Any:
    from ananke.plexus.tensegrity.errors import InvalidInputError

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InvalidInputError(f"no such file: {path}", str(path)) from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidInputError(f"cannot read {path} as JSON: {exc}", str(path)) from exc


def _read_object(path: Path) -> dict[str, Any]:
    from ananke.plexus.tensegrity.errors import InvalidInputError

    data = _read_json(path)
    if not isinstance(data, dict):
        raise InvalidInputError(f"{path} must hold one JSON object", str(path))
    return data


def _emit(
    model: BaseModel, as_json: bool, summary: str, details: dict[str, Any], *, ok: bool
) -> None:
    if as_json:
        typer.echo(model.model_dump_json(indent=2))
    else:
        render_result(summary, details, ok=ok)


# ── ananke tensegrity doctor ────────────────────────────────────────────────────────────────────


@tensegrity_app.command("doctor")
def doctor(
    as_json: bool = _JSON,
    import_check: bool = typer.Option(
        True,
        "--import-check/--no-import-check",
        help="Also import each installed package to prove it loads",
    ),
    strict: bool = typer.Option(False, "--strict", help="Exit 2 unless both packages are usable"),
) -> None:
    """Each optional package: installed or not, version, whether it is in the supported range, its installed-files
    digest, and whether ANANKE_TENSEGRITY_DISABLE turns it off."""
    from rich.markup import escape

    from ananke.plexus.tensegrity._optional import doctor_report, install_hint

    report = doctor_report(check_import=import_check)
    if as_json:
        typer.echo(report.model_dump_json(indent=2))
    else:
        for pin in report.packages:
            if not pin.installed:
                state = "not installed"
            elif pin.disabled:
                state = f"{pin.version} installed, disabled by ANANKE_TENSEGRITY_DISABLE"
            elif pin.importable is False:
                state = f"{pin.version} installed, import failed"
            else:
                state = f"{pin.version} installed"
            details: dict[str, Any] = {
                "requirement": pin.requirement,
                "version": pin.version or "-",
                "in range": "-" if pin.in_range is None else ("yes" if pin.in_range else "no"),
                "disabled": "yes" if pin.disabled else "no",
                "files sha256": pin.files_sha256 or "-",
            }
            if pin.import_error:
                details["import error"] = escape(pin.import_error)
            if not pin.installed:
                details["install"] = escape(install_hint(pin.name))
            render_result(f"{pin.name}: {state}", details, ok=pin.usable)
    if strict and not all(pin.usable for pin in report.packages):
        raise typer.Exit(2)


# ── ananke tensegrity import-decisions ──────────────────────────────────────────────────────────


@tensegrity_app.command("import-decisions")
def import_decisions_command(
    events: Path = typer.Option(
        ..., "--events", help="Decision events: a JSON array, one object, or JSON Lines"
    ),
    run_id: str = typer.Option(..., "--run-id", help="The Plexus run the decisions belong to"),
    bundle: Path | None = typer.Option(
        None, "--bundle", help="A dhrithi.contract/1 bundle each event must join"
    ),
    tenant: str | None = typer.Option(
        None, "--tenant", help="Dhrithi store tenant (default: ananke)"
    ),
    deployment_id: str | None = typer.Option(
        None,
        "--deployment-id",
        help="Pin the store to one deployment (events from others are refused)",
    ),
    trace_id: str | None = typer.Option(None, "--trace-id", help="Trace id (default: the run id)"),
    complete: bool | None = typer.Option(
        None,
        "--complete/--incomplete",
        help="State whether the trace is complete (default: not stated)",
    ),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """Import Dhrithi decision events through the Dhrithi evidence store into a Plexus trace, keeping each event's
    identity; accepted, duplicate and conflict are reported verbatim. Exit 1 on a conflict or a refused event."""
    _require("import-decisions")
    from ananke.plexus.tensegrity.errors import TensegrityError
    from ananke.plexus.tensegrity.models import DEFAULT_TENANT
    from ananke.plexus.tensegrity.store import TensegrityStore
    from ananke.plexus.tensegrity.trace_import import import_decisions, load_events

    try:
        result = import_decisions(
            load_events(events),
            bundle=None if bundle is None else _read_object(bundle),
            store=TensegrityStore.for_project(project),
            run_id=run_id,
            tenant=tenant or DEFAULT_TENANT,
            deployment_id=deployment_id,
            trace_id=trace_id,
            complete=complete,
        )
    except TensegrityError as exc:
        _fail(exc)
    ok = not result.rejected and result.count("conflict") == 0
    _emit(
        result,
        as_json,
        f"{len(result.decisions)} decision(s) imported into run '{run_id}'",
        {
            "accepted": result.count("accepted"),
            "duplicate": result.count("duplicate"),
            "conflict": result.count("conflict"),
            "rejected": len(result.rejected),
            "policy_hash": result.policy_hash or "-",
            "losses": len(result.losses),
            "trace": result.trace_path or "-",
        },
        ok=ok,
    )
    if not ok:
        raise typer.Exit(1)


# ── ananke tensegrity forecast ──────────────────────────────────────────────────────────────────


@tensegrity_app.command("forecast")
def forecast_command(
    model: Path = typer.Option(..., "--model", help="A samya.capacity-model/1 document"),
    scenario: Path = typer.Option(..., "--scenario", help="A samya.outage-scenario/1 document"),
    store: bool = typer.Option(
        True, "--store/--no-store", help="Keep the sealed result in the tensegrity store"
    ),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """A SAMYA capacity forecast for displaced demand (simulated evidence; it never gates a release)."""
    _require("forecast")
    from ananke.plexus.tensegrity.errors import TensegrityError
    from ananke.plexus.tensegrity.samya_adapter import forecast
    from ananke.plexus.tensegrity.store import TensegrityStore

    try:
        verdict = forecast(
            _read_object(model),
            _read_object(scenario),
            store=TensegrityStore.for_project(project) if store else None,
        )
    except TensegrityError as exc:
        _fail(exc)
    _emit(
        verdict,
        as_json,
        f"forecast {verdict.status or verdict.availability}",
        {
            "availability": verdict.availability,
            "status": verdict.status or "-",
            "decided_by": verdict.decided_by or "-",
            "recovered": "unknown" if verdict.recovered is None else verdict.recovered,
            "unmet": "unknown" if verdict.unmet is None else verdict.unmet,
            "unit": verdict.unit or "-",
            "limiting": ", ".join(f"{c.kind}:{c.id}" for c in verdict.limiting) or "-",
            "result_sha256": verdict.result_sha256 or "-",
        },
        ok=verdict.availability == "recorded",
    )


# ── ananke tensegrity record ────────────────────────────────────────────────────────────────────


def _advisory(values: list[str]) -> list[Any]:
    from ananke.plexus.tensegrity.errors import InvalidInputError
    from ananke.plexus.tensegrity.models import AdvisoryScore

    out = []
    for item in values:
        name, sep, value = item.partition("=")
        if not sep or not name or not value:
            raise InvalidInputError(f"--advisory takes NAME=DECIMAL, got {item!r}")
        out.append(AdvisoryScore(name=name, value=value))
    return out


@tensegrity_app.command("record")
def record_command(
    release_id: str = typer.Option(..., "--release-id", help="The release being recorded"),
    deployment_id: str = typer.Option(
        ..., "--deployment-id", help="The deployment the evidence comes from"
    ),
    requirement_id: str = typer.Option(
        ..., "--requirement-id", help="The Plexus requirement it answers"
    ),
    requirements: Path = typer.Option(
        ...,
        "--requirements",
        help="Dhrithi requirement set, or a compiled dhrithi.contract/1 bundle",
    ),
    receipt: Path = typer.Option(..., "--receipt", help="The runtime's dhrithi.receipt/1"),
    decision: list[Path] = typer.Option(
        [], "--decision", help="A dhrithi.decision/1 event (repeat)"
    ),
    model: Path | None = typer.Option(
        None, "--model", help="samya.capacity-model/1 (with --scenario)"
    ),
    scenario: Path | None = typer.Option(
        None, "--scenario", help="samya.outage-scenario/1 (with --model)"
    ),
    trace: Path | None = typer.Option(None, "--trace", help="The AgentTrace JSON to evaluate"),
    case: Path | None = typer.Option(
        None, "--case", help="Regression candidate or case for the domain oracle"
    ),
    candidate_events: Path | None = typer.Option(
        None, "--candidate-events", help="Behaviour-under-test events for the domain oracle"
    ),
    spec_hash: str | None = typer.Option(None, "--spec-hash", help="The requirement's spec hash"),
    run_id: str | None = typer.Option(None, "--run-id", help="Run id (default: generated)"),
    advisory: list[str] = typer.Option(
        [], "--advisory", help="NAME=DECIMAL advisory score, never read (repeat)"
    ),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """Record authority (Dhrithi coverage), feasibility (SAMYA, optional) and delivered outcome as three separate
    verdicts, and the gate over the mandatory checks. Exit 1 when the gate is BLOCK."""
    _require("record")
    from ananke.plexus.tensegrity.errors import TensegrityError
    from ananke.plexus.tensegrity.models import RecordRequest
    from ananke.plexus.tensegrity.record import record_release

    def _s(p: Path | None) -> str | None:
        return None if p is None else str(p)

    try:
        request = RecordRequest(
            release_id=release_id,
            deployment_id=deployment_id,
            requirement_id=requirement_id,
            spec_hash=spec_hash,
            run_id=run_id,
            requirements=str(requirements),
            receipt=str(receipt),
            decisions=[str(d) for d in decision],
            model=_s(model),
            scenario=_s(scenario),
            trace=_s(trace),
            case=_s(case),
            candidate_events=_s(candidate_events),
            advisory=_advisory(advisory),
        )
        outcome = record_release(request, project=project)
    except TensegrityError as exc:
        _fail(exc)
    rec = outcome.record
    _emit(
        outcome,
        as_json,
        f"release {rec.release_id} at {rec.deployment_id}: {rec.gate.verdict}",
        {
            "authority": rec.authority.status or rec.authority.availability,
            "feasibility": rec.feasibility.status or rec.feasibility.availability,
            "outcome": rec.outcome.status or rec.outcome.availability,
            "gate": rec.gate.verdict,
            "failed": ", ".join(rec.gate.failed) or "-",
            "missing": ", ".join(rec.gate.missing) or "-",
            "record_sha256": rec.record_sha256,
            "record": outcome.record_dir,
        },
        ok=rec.gate.verdict != "BLOCK",
    )
    if rec.gate.verdict == "BLOCK":
        raise typer.Exit(1)


# ── ananke tensegrity verify ────────────────────────────────────────────────────────────────────


def _finding_codes(findings: list[Any]) -> str:
    """Finding codes in order; a finding the record directory check does not make says which check made it."""
    return ", ".join(
        f.code if f.check in (None, "record", "resolve") else f"{f.code} ({f.check})"
        for f in findings
    )


@tensegrity_app.command("verify")
def verify_command(
    target: Path | None = typer.Argument(None, help="A record directory or its record.json"),
    decision: Path | None = typer.Option(
        None,
        "--decision",
        help="Instead: resolve and verify every record this decision event belongs to",
    ),
    run_id: str | None = typer.Option(
        None, "--run-id", help="With --decision: check only the record of this run"
    ),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """Verify a release record offline through the packages: the record seal, the Dhrithi manifest and the SAMYA
    result seal. Statuses are verbatim (verified, missing_evidence, invalid_evidence, integrity_conflict). With
    --decision, every record of the event's bundle digest and deployment is checked and the worst status wins.
    Exit 1 unless verified."""
    if (target is None) == (decision is None):
        typer.echo(
            "error: give a record TARGET or --decision EVENT.json, not both (USAGE)", err=True
        )
        raise typer.Exit(2)
    if run_id is not None and decision is None:
        typer.echo("error: --run-id goes with --decision (USAGE)", err=True)
        raise typer.Exit(2)
    _require("verify")
    from ananke.plexus.tensegrity.errors import TensegrityError
    from ananke.plexus.tensegrity.store import TensegrityStore, verify_decision, verify_record

    store = TensegrityStore.for_project(project)
    try:
        if decision is not None:
            result = verify_decision(_read_object(decision), store=store, run_id=run_id)
        else:
            result = verify_record(cast(Path, target), store=store)
    except TensegrityError as exc:
        _fail(exc)
    details: dict[str, Any] = {
        "release_id": result.release_id or "-",
        "deployment_id": result.deployment_id or "-",
        "record seal": result.record_seal or "-",
        "dhrithi": result.dhrithi_status or "-",
        "samya": result.samya_status or "-",
    }
    if result.records:
        for check in result.records:
            details[f"run {check.run_id}"] = check.status
        if len(result.records) > 1:
            for check in result.records:
                own = [f for f in result.findings if f.run_id == check.run_id]
                details[f"findings {check.run_id}"] = _finding_codes(own) or "-"
            rest = [
                f for f in result.findings if f.run_id not in {c.run_id for c in result.records}
            ]
            if rest:
                details["findings"] = _finding_codes(rest)
        else:
            details["findings"] = _finding_codes(result.findings) or "-"
    else:
        details["findings"] = _finding_codes(result.findings) or "-"
    # the record path as given (relative stays relative), so the heading reads the same on every machine
    heading = result.target if target is None else str(target)
    _emit(result, as_json, f"{heading}: {result.status}", details, ok=result.status == "verified")
    if result.status != "verified":
        raise typer.Exit(1)


# ── ananke tensegrity replay ────────────────────────────────────────────────────────────────────


@tensegrity_app.command("replay")
def replay_command(
    case: Path = typer.Option(
        ..., "--case", help="The regression candidate or case both builds are graded on"
    ),
    baseline_trace: Path = typer.Option(
        ..., "--baseline-trace", help="AgentTrace JSON of the baseline build"
    ),
    fixed_trace: Path = typer.Option(
        ..., "--fixed-trace", help="AgentTrace JSON of the fixed build"
    ),
    baseline_events: Path | None = typer.Option(
        None, "--baseline-events", help="Baseline behaviour events"
    ),
    fixed_events: Path | None = typer.Option(None, "--fixed-events", help="Fixed behaviour events"),
    model: Path | None = typer.Option(
        None, "--model", help="samya.capacity-model/1 for both forecasts"
    ),
    baseline_scenario: Path | None = typer.Option(
        None, "--baseline-scenario", help="Scenario of the baseline"
    ),
    fixed_scenario: Path | None = typer.Option(
        None, "--fixed-scenario", help="Scenario of the fixed build"
    ),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """Replay one case input against a baseline and a fixed build and keep both results side by side."""
    _require("replay")
    from ananke.plexus.evals.models.trace import AgentTrace
    from ananke.plexus.tensegrity.errors import InvalidInputError, TensegrityError
    from ananke.plexus.tensegrity.replay import paired_replay
    from ananke.plexus.tensegrity.store import TensegrityStore

    def _events(p: Path | None) -> list[dict[str, Any]] | None:
        if p is None:
            return None
        data = _read_json(p)
        if not isinstance(data, list):
            raise InvalidInputError(f"{p} must hold a JSON array of events", str(p))
        return data

    def _opt(p: Path | None) -> dict[str, Any] | None:
        return None if p is None else _read_object(p)

    try:
        result = paired_replay(
            _read_object(case),
            AgentTrace.model_validate(_read_object(baseline_trace)),
            AgentTrace.model_validate(_read_object(fixed_trace)),
            baseline_events=_events(baseline_events),
            fixed_events=_events(fixed_events),
            model=_opt(model),
            baseline_scenario=_opt(baseline_scenario),
            fixed_scenario=_opt(fixed_scenario),
            store=TensegrityStore.for_project(project),
        )
    except TensegrityError as exc:
        _fail(exc)
    except ValueError as exc:  # pydantic's ValidationError for a malformed trace
        _fail(InvalidInputError(f"not an AgentTrace: {exc}"))
    _emit(
        result,
        as_json,
        f"case {result.case_id} replayed",
        {
            "case_input_sha256": result.case_input_sha256 or "-",
            "baseline outcome": result.baseline.outcome.status
            or result.baseline.outcome.availability,
            "fixed outcome": result.fixed.outcome.status or result.fixed.outcome.availability,
            "forecast changed": "-"
            if result.forecast_comparison is None
            else ", ".join(result.forecast_comparison.changed) or "nothing",
        },
        ok=True,
    )


# ── ananke tensegrity crosswalk ─────────────────────────────────────────────────────────────────


@tensegrity_app.command("crosswalk")
def crosswalk_command(
    check_flag: bool = typer.Option(
        False, "--check", help="Exit 1 when the crosswalk has findings"
    ),
    path: Path | None = typer.Option(
        None, "--path", help="A crosswalk file (default: the shipped one)"
    ),
    repo_root: Path = typer.Option(
        Path("."), "--repo-root", help="Where tests/ is found to resolve test ids"
    ),
    as_json: bool = _JSON,
) -> None:
    """Who owns each decision of the integration and how far its evidence goes (specified, implemented,
    exercised, verified), with ownership ambiguities and unresolved tests as findings."""
    from ananke.plexus.tensegrity.crosswalk import check, load_crosswalk
    from ananke.plexus.tensegrity.errors import TensegrityError

    try:
        report = check(load_crosswalk(path), repo_root=repo_root)
    except TensegrityError as exc:
        _fail(exc)
    by_maturity: dict[str, int] = {}
    for row in report.rows:
        by_maturity[row.maturity] = by_maturity.get(row.maturity, 0) + 1
    _emit(
        report,
        as_json,
        f"{len(report.rows)} crosswalk row(s), {len(report.findings)} finding(s)",
        {
            **by_maturity,
            "findings": ", ".join(f"{f.code}:{f.decision}" for f in report.findings) or "-",
        },
        ok=report.ok,
    )
    if check_flag and not report.ok:
        raise typer.Exit(1)


# ── ananke graph observed ───────────────────────────────────────────────────────────────────────


def graph_observed(
    input_path: Path = typer.Option(
        ..., "--input", help="Deployments, spans, declarations and aliases (JSON or YAML)"
    ),
    snapshot: Path | None = typer.Option(
        None, "--snapshot", help="A GraphSnapshot JSON whose declared edges are added"
    ),
    as_json: bool = _JSON,
    output: Path | None = typer.Option(None, "--output", "-o", help="Write the report here"),
) -> None:
    """Join observed spans to declared routes by deployment, environment and event time: each row resolved,
    ambiguous (with every candidate), unmatched, an observation gap (unknown, never absent) or unresolved."""
    from ananke.plexus.graph.models import GraphSnapshot
    from ananke.plexus.graph.observed import join_observations, load_observation_input

    try:
        data = load_observation_input(input_path)
        snap = None if snapshot is None else GraphSnapshot.model_validate(_read_object(snapshot))
    except (
        Exception
    ) as exc:  # InvalidInputError, ValueError and pydantic errors are all input problems
        _fail(exc)
    report = join_observations(snap, data.deployments, data.spans, data.declarations, data.aliases)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
        typer.echo(f"wrote {output}", err=True)
        return
    _emit(
        report,
        as_json,
        f"{len(report.rows)} row(s) joined",
        {**{str(k): v for k, v in report.counts.items()}, "report_sha256": report.report_sha256},
        ok=True,
    )


# ── ananke lifecycle reconcile | operations ─────────────────────────────────────────────────────


def lifecycle_reconcile(
    key: list[str] = typer.Option(
        [], "--key", help="Only this operation key or idempotency key (repeat)"
    ),
    mode: str | None = typer.Option(
        None,
        "--mode",
        help="Look every operation up in this remote (local|auto|remote-dry-run|remote-live); default: the "
        "remote that sent it",
    ),
    resolve: list[str] = typer.Option(
        [],
        "--resolve",
        help="KEY=PR_ID: a person confirms an ambiguous operation with the PR it created (repeat)",
    ),
    not_created: list[str] = typer.Option(
        [],
        "--not-created",
        help="KEY: a person states an ambiguous operation was not created; the next submit retries (repeat)",
    ),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """Resolve connector operations left attempted or ambiguous by looking the result up at the remote before
    anything is created again. Exit 1 when an operation is still ambiguous. --resolve and --not-created record a
    person's answer for an ambiguous operation instead (a key, idempotency key or unique prefix of 8+ characters)."""
    from ananke.plexus.lifecycle.operations import (
        OperationKeyError,
        reconcile,
        remote_for,
        resolve_by_operator,
    )

    if resolve or not_created:
        if key or mode is not None:
            typer.echo(
                "error: --resolve and --not-created cannot be combined with --key or --mode (USAGE)",
                err=True,
            )
            raise typer.Exit(2)
        answers: list[tuple[str, str | None]] = []
        for item in resolve:
            op_key, sep, pr_id = item.partition("=")
            if not sep or not op_key:
                typer.echo(f"error: --resolve takes KEY=PR_ID, got {item!r} (USAGE)", err=True)
                raise typer.Exit(2)
            answers.append((op_key, pr_id))
        answers.extend((op_key, None) for op_key in not_created)
        try:
            report = resolve_by_operator(project, answers)
        except OperationKeyError as exc:
            _fail(exc)
    elif mode is None:
        report = reconcile(project, remote=remote_for(project, "auto"), keys=key, recorded=True)
    else:
        report = reconcile(project, remote=remote_for(project, mode), keys=key)
    _emit(
        report,
        as_json,
        f"{len(report.items)} operation(s) reconciled",
        {
            i.operation_key[:12]: f"{i.before} -> {i.after}" + (f" ({i.pr_id})" if i.pr_id else "")
            for i in report.items
        },
        ok=not report.ambiguous,
    )
    if report.ambiguous:
        raise typer.Exit(1)


def lifecycle_operations(
    state: str | None = typer.Option(
        None,
        "--state",
        help="Only operations in this state (intended|attempted|confirmed|failed|ambiguous)",
    ),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """The connector-operation journal: each operation's derived key, action, target, state and receipt."""
    from ananke.plexus.lifecycle.operations import OperationState, list_operations

    states = ("intended", "attempted", "confirmed", "failed", "ambiguous")
    if state is not None and state not in states:
        typer.echo(f"error: --state must be one of {', '.join(states)} (USAGE)", err=True)
        raise typer.Exit(2)
    ops = list_operations(project, state=cast("OperationState | None", state))
    if as_json:
        typer.echo(json.dumps([op.model_dump(mode="json") for op in ops], indent=2))
        return
    render_result(
        f"{len(ops)} operation(s)",
        {op.operation_key[:12]: f"{op.action} {op.target}: {op.state}" for op in ops},
        ok=True,
    )


def register(graph_app: typer.Typer, lifecycle_app: typer.Typer) -> None:
    """Add ``graph observed``, ``lifecycle reconcile`` and ``lifecycle operations`` to their groups."""
    graph_app.command("observed")(graph_observed)
    lifecycle_app.command("reconcile")(lifecycle_reconcile)
    lifecycle_app.command("operations")(lifecycle_operations)
