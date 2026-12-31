"""MCP tool handlers mapped to Ananke API — read-only and mutation surfaces."""

from __future__ import annotations

import os
from pathlib import Path

from ananke.plexus.api import Ananke
from ananke.plexus.core.paths import UnsafeIdentifierError, safe_child

# Tools added by graph-first.md §3.4. The work tools that change claims run only with --allow-mutations.
GRAPH_FIRST_READ_ONLY_TOOLS = frozenset(
    {
        "ananke.context.literal",
        "ananke.context.constant",
        "ananke.context.table",
        "ananke.context.config",
        "ananke.context.tests",
        "ananke.context.attribute",
        "ananke.context.handlers",
        "ananke.context.fileops",
        "ananke.context.inherits",
        "ananke.context.params",
        "ananke.context.flow",
        "ananke.context.calls",
        "ananke.context.changed",
        "ananke.context.ask",
        "ananke.context.miss",
        "ananke.context.usage",
        "ananke.work.plan",
        "ananke.work.list",
        "ananke.work.check",
    }
)
GRAPH_FIRST_MUTATION_TOOLS = frozenset(
    {"ananke.work.claim", "ananke.work.release", "ananke.work.handover"}
)
_LITERAL_MATCHES = ("exact", "prefix", "contains")


def _feature_dir(repository_root: Path, args: dict[str, object]) -> Path | dict[str, object]:
    """``feature_dir`` resolved inside the repository; MCP clients must not read outside the project."""
    raw = str(args.get("feature_dir", ""))
    if not raw:
        return {"ok": False, "summary": "feature_dir required", "details": {}}
    root = os.path.realpath(repository_root)
    resolved = os.path.realpath(os.path.join(root, raw))
    if not resolved.startswith(root + os.sep):
        return {
            "ok": False,
            "summary": "feature_dir must be inside the project",
            "details": {"feature_dir": raw},
        }
    path = Path(resolved)
    if not path.is_dir():
        return {"ok": False, "summary": "feature_dir not found", "details": {"feature_dir": raw}}
    return path


def _context_tool(root: Path, name: str, args: dict[str, object]) -> dict[str, object]:
    """A context tool; with ``rev`` (and ``against``) answered at that commit, as ``--rev``/``--against`` do."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.revs import answer

    rev, against = _opt(args, "rev"), _opt(args, "against")
    if name in ("symbol", "table") and args.get("history") and against is None:
        return _history_tool(
            root, name, args
        )  # reads its own revision, as the CLI's --history does
    if (rev is None and against is None) or name in ("map", "ask", "miss", "usage", "config"):
        return _working_tree_tool(root, name, args)
    own = name in ("outline", "symbol")

    def run(which: str | None) -> dict[str, object]:
        out = _working_tree_tool(root, name, {**args, "rev": which} if own else args, raw=True)
        details = out.get("details")
        if not out.get("ok") or not isinstance(details, dict):
            raise ContextError("INVALID_REQUEST", str(out.get("summary", "")))
        return {"text": details.get("text", ""), "found": details.get("found", True)}

    what = next(
        (str(args[k]) for k in ("name", "path", "text", "target", "exception") if args.get(k)), ""
    )
    try:
        result = answer(root, name, f"{name} {what}", rev, against, run, own_rev=own)
    except ContextError as exc:
        return {"ok": False, "summary": exc.message, "details": {"code": exc.code}}
    details = {"text": str(result["text"]), "found": bool(result.get("found", True))}
    return {"ok": True, "summary": "context", "details": details}


def _working_tree_tool(
    root: Path, name: str, args: dict[str, object], *, raw: bool = False
) -> dict[str, object]:
    from ananke.plexus.context import ContextError, callers, outline, repo_map, symbol

    path = str(args["path"]) if args.get("path") else None
    try:
        if name == "map":
            budget = args.get("budget")
            text = str(repo_map(root, budget=budget if isinstance(budget, int) else 1500)["map"])
        elif name == "outline":
            text = str(outline(root, str(args.get("path", "")), rev=_opt(args, "rev"))["text"])
        elif name == "symbol":
            text = str(
                symbol(
                    root,
                    str(args.get("name", "")),
                    path=path,
                    rev=_opt(args, "rev"),
                    part=_whole(args, "part"),
                    start=_whole(args, "from"),
                )["text"]
            )
        elif name == "callers" and args.get("with"):
            return _question_tool(root, name, args, path)
        elif name == "callers":
            text = str(callers(root, str(args.get("name", "")), path=path)["text"])
        elif name in ("literal", "constant", "table", "config", "tests", "attribute", "handlers",
                      "fileops", "inherits", "params", "flow", "calls"):  # fmt: skip
            return _question_tool(root, name, args, path)
        elif name == "changed":
            from ananke.plexus.changed import changed

            size = args.get("budget")
            text = str(
                changed(
                    root,
                    str(args.get("base", "")),
                    _opt(args, "head"),
                    only=_opt(args, "only"),
                    budget=size if isinstance(size, int) else None,
                    tests_to_run=bool(args.get("tests_to_run")),
                )["text"]
            )
        elif name == "ask":
            text = _ask_tool(root, args)
        elif name == "miss":
            from ananke.plexus.usage import record_miss

            expect = args.get("expect")
            text = str(
                record_miss(
                    root,
                    str(args.get("question", "")),
                    ran=_opt(args, "ran"),
                    wanted=_opt(args, "wanted"),
                    fallback=_opt(args, "fallback"),
                    target=_opt(args, "target"),
                    expect=[str(e) for e in expect] if isinstance(expect, list) else [],
                )["text"]
            )
        elif name == "usage":
            from ananke.plexus.usage import report

            by = str(args.get("by", "session"))
            if by not in ("session", "agent", "worktree", "day"):
                return {
                    "ok": False,
                    "summary": "by: session, agent, worktree or day",
                    "details": {},
                }
            text = str(report(root, by=by)["text"])  # type: ignore[arg-type]
        else:
            return {"ok": False, "summary": f"unknown context tool {name}", "details": {}}
    except ContextError as exc:
        if raw:
            raise
        return {"ok": False, "summary": exc.message, "details": {"code": exc.code}}
    return {"ok": True, "summary": "context", "details": {"text": text}}


def _history_tool(root: Path, name: str, args: dict[str, object]) -> dict[str, object]:
    """``ananke.context.symbol|table`` with ``history``: as ``--history`` (with ``rev``: the history ends there)."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.defhistory import symbol_history, table_history

    try:
        if name == "symbol":
            result = symbol_history(root, str(args.get("name", "")), path=_opt(args, "path"),
                                    rev=_opt(args, "rev"))  # fmt: skip
        else:
            result = table_history(root, str(args.get("name", "")), rev=_opt(args, "rev"))
    except ContextError as exc:
        return {"ok": False, "summary": exc.message, "details": {"code": exc.code}}
    details = {"text": str(result["text"]), "found": bool(result.get("found"))}
    return {"ok": True, "summary": "context", "details": details}


def _whole(args: dict[str, object], key: str) -> int | None:
    value = args.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _opt(args: dict[str, object], key: str) -> str | None:
    value = args.get(key)
    return str(value) if value not in (None, "") else None


def _question_tool(
    root: Path, name: str, args: dict[str, object], path: str | None
) -> dict[str, object]:
    """``ananke.context.literal|constant|table|config|tests|attribute|handlers``, ``callers`` with ``with``
    (graph-first.md §2.1)."""
    from ananke.plexus import questions, shapes

    if name == "literal" and args.get("history"):
        result = questions.literal_history(
            root, str(args.get("text", "")), path=path, rev=_opt(args, "rev")
        )
    elif name == "literal":
        match = str(args.get("match", "contains"))
        if match not in _LITERAL_MATCHES:
            return {"ok": False, "summary": "match: exact, prefix or contains", "details": {}}
        result = questions.literal(root, str(args.get("text", "")), path=path, match=match)  # type: ignore[arg-type]
    elif name == "constant":
        result = questions.constant(
            root,
            str(args.get("name", "")),
            path=path,
            candidates=bool(args.get("candidates")),
            key=_opt(args, "key"),
            value=_opt(args, "value"),
            keys=bool(args.get("keys")),
            full=bool(args.get("full")),
            budget=args["budget"] if isinstance(args.get("budget"), int) else None,
            start=args["from"] if isinstance(args.get("from"), int) else 1,
        )
    elif name == "table":
        mode = args.get("mode", "both")
        result = questions.table(
            root,
            str(args.get("name", "")),
            mode=mode if mode in ("writes", "reads") else "both",
            verb=_opt(args, "verb"),
            column=_opt(args, "column"),
            limit=args["limit"] if isinstance(args.get("limit"), int) else None,
        )
    elif name == "attribute":
        result = shapes.attribute(
            root, str(args.get("name", "")), cls=_opt(args, "class"), path=path
        )
    elif name == "handlers":
        exc = str(args.get("exception", ""))
        result = shapes.handlers(root, exc, path=path, broad=bool(args.get("broad")))
    elif name == "callers":
        result = shapes.keyword_calls(root, str(args.get("name", "")), str(args["with"]), path=path)
    elif name == "config":
        result = questions.config(root, str(args.get("key", "")))
    elif name == "fileops":
        from ananke.plexus.fileops import fileops

        kinds = args.get("kind")
        result = fileops(root, path, kinds=[str(k) for k in kinds] if isinstance(kinds, list) else [],
                         writes=bool(args.get("writes")))  # fmt: skip
    elif name == "inherits":
        from ananke.plexus.inheritance import inherits

        result = inherits(root, str(args.get("name", "")), path=path)
    elif name == "params":
        from ananke.plexus.params import params

        result = params(root, str(args.get("name", "")), annotation=_opt(args, "annotation"),
                        default=_opt(args, "default"), path=path)  # fmt: skip
    elif name == "flow":
        from ananke.plexus.flow import flow

        depth = args.get("depth")  # 1 to MAX_DEPTH, checked by flow() as for --depth
        result = flow(root, str(args.get("name", "")), returns=bool(args.get("returns")),
                      depth=depth if isinstance(depth, int) else 1, path=path, forward=bool(args.get("forward")),
                      tables=bool(args.get("tables")), check=_opt(args, "check"))  # fmt: skip
    elif name == "calls":
        from ananke.plexus.flow import calls

        listed = args.get("from")
        names = [str(n) for n in listed] if isinstance(listed, list) else None
        result = calls(root, _opt(args, "to"), names=names, from_file=_opt(args, "from_file"),
                       from_class=_opt(args, "from_class"), path=path,
                       from_constant=_opt(args, "from_constant"))  # fmt: skip
    elif name == "tests" and _opt(args, "mentions"):
        from ananke.plexus.mentions import mentioning_tests

        result = mentioning_tests(root, str(args["mentions"]), path=path)
    else:
        depth = args.get("depth")
        result = questions.tests(
            root,
            str(args.get("target", "")),
            depth=depth if isinstance(depth, int) else 2,
            path=path,
        )
    return {
        "ok": True,
        "summary": "context",
        "details": {"text": str(result["text"]), "found": bool(result.get("found"))},
    }


def _ask_tool(root: Path, args: dict[str, object]) -> str:
    """``ananke.context.ask``: as ``ananke context ask``, ranked from ``seeds`` when given."""
    from ananke.plexus.retrieval import ask, to_text

    budget = args.get("budget")
    tokens = budget if isinstance(budget, int) and 100 <= budget <= 50_000 else 2000
    seeds = args.get("seeds")
    if isinstance(seeds, list) and seeds:
        from ananke.plexus.ranking import ask_seeded

        out = ask_seeded(
            root, str(args.get("question", "")), seeds=[str(s) for s in seeds], budget=tokens
        )
    else:
        out = ask(root, str(args.get("question", "")), budget=tokens)
    return str(to_text(out))


def call_tool(repository_root: Path, tool_name: str, args: dict[str, object]) -> dict[str, object]:
    try:
        return _call_tool(repository_root, tool_name, args)
    except UnsafeIdentifierError as exc:
        return {"ok": False, "summary": "invalid identifier", "details": {"error": str(exc)}}


def _call_tool(repository_root: Path, tool_name: str, args: dict[str, object]) -> dict[str, object]:
    if tool_name.startswith("registry_"):
        from ananke.plexus.registry.mcp_interface import call_registry_tool

        return call_registry_tool(repository_root, tool_name, args)

    app = Ananke.open(repository_root)

    # ------------------------------------------------------------------ #
    # Read-only tools                                                      #
    # ------------------------------------------------------------------ #

    if tool_name == "ananke.project.status":
        return app.doctor().model_dump()

    if tool_name == "ananke.spec.get":
        path = _feature_dir(repository_root, args)
        if isinstance(path, dict):
            return path
        files = sorted(item.name for item in path.iterdir() if item.is_file())
        return {"ok": True, "summary": "spec fetched", "details": {"files": ",".join(files)}}

    if tool_name == "ananke.spec.validate":
        path = _feature_dir(repository_root, args)
        if isinstance(path, dict):
            return path
        return app.validate(path).model_dump()

    if tool_name == "ananke.bmad.get_contract":
        path = _feature_dir(repository_root, args)
        if isinstance(path, dict):
            return path
        contract = path / "bmad.yaml"
        if not contract.is_file():
            return {
                "ok": False,
                "summary": "no bmad.yaml: run `ananke bmad compile --feature-dir …` first",
                "details": {"feature_dir": path.relative_to(repository_root.resolve()).as_posix()},
            }
        return {
            "ok": True,
            "summary": "BMAD contract",
            "details": {"bmad": contract.read_text(encoding="utf-8")},
        }

    if tool_name.startswith("ananke.context."):
        return _context_tool(repository_root, tool_name.removeprefix("ananke.context."), args)

    if tool_name.startswith("ananke.work."):
        from ananke.plexus.planner import work_tool

        return work_tool(repository_root, tool_name.removeprefix("ananke.work."), args)

    if tool_name == "ananke.graph.query":
        text = str(args.get("text", ""))
        return app.graph_query(text).model_dump()

    if tool_name == "ananke.graph.impact":
        changed = args.get("changed_files", [])
        if isinstance(changed, str):
            changed_files = [changed]
        elif isinstance(changed, list):
            changed_files = [str(item) for item in changed]
        else:
            changed_files = []
        return app.graph_impact(changed_files).model_dump()

    if tool_name == "ananke.graph.update":
        return app.graph_build().model_dump()

    if tool_name == "ananke.arch.get":
        calm_path = repository_root / ".ananke" / "architecture" / "system.calm.json"
        if not calm_path.exists():
            return {"ok": False, "summary": "no CALM document found", "details": {}}
        return {
            "ok": True,
            "summary": "architecture loaded",
            "details": {"calm": calm_path.read_text(encoding="utf-8")},
        }

    if tool_name == "ananke.arch.validate":
        return app.arch_validate().model_dump()

    if tool_name == "ananke.arch.render":
        return app.arch_render().model_dump()

    if tool_name == "ananke.policy.explain":
        stage = str(args.get("stage", "verify"))
        return app.policy_explain(stage=stage).model_dump()

    if tool_name == "ananke.verify.run":
        return app.verify().model_dump()

    if tool_name == "ananke.run.status":
        run_id = str(args.get("run_id", ""))
        return app.run_status(run_id).model_dump()

    if tool_name == "ananke.evidence.get":
        run_id = str(args.get("run_id", ""))
        path = safe_child(repository_root / ".ananke" / "evidence", run_id) / "manifest.json"
        if not path.exists():
            return {"ok": False, "summary": "evidence not found", "details": {"run_id": run_id}}
        manifest = path.read_text(encoding="utf-8")
        return {"ok": True, "summary": "evidence found", "details": {"manifest": manifest}}

    if tool_name == "ananke.spec.create":
        from ananke.plexus.specs.models import Requirement

        req_id = str(args.get("requirement_id", ""))
        title = str(args.get("title", ""))
        body = str(args.get("body", title))
        if not req_id or not title:
            return {"ok": False, "summary": "requirement_id and title required", "details": {}}
        acceptance = args.get("acceptance_criteria", [])
        criteria = [str(c) for c in acceptance] if isinstance(acceptance, list) else []
        req = Requirement(
            requirement_id=req_id, title=title, body=body, acceptance_criteria=criteria
        )
        return app.create_spec(req).model_dump()

    # ------------------------------------------------------------------ #
    # Mutation tools (H4)                                                  #
    # ------------------------------------------------------------------ #

    if tool_name == "ananke.run.execute":
        spec_id = str(args.get("spec_id", ""))
        if not spec_id:
            return {"ok": False, "summary": "spec_id required", "details": {}}
        return app.run_start(spec_id).model_dump()

    if tool_name == "ananke.git.create_branch":
        change_type = str(args.get("change_type", "feature"))
        ticket = str(args.get("ticket", ""))
        slug = str(args.get("slug", ""))
        if not ticket or not slug:
            return {"ok": False, "summary": "ticket and slug required", "details": {}}
        from ananke.plexus.lifecycle.git import make_branch_name

        branch = make_branch_name(change_type, ticket, slug)
        return {"ok": True, "summary": f"branch name: {branch}", "details": {"branch": branch}}

    if tool_name == "ananke.git.commit":
        message = str(args.get("message", ""))
        if not message:
            return {"ok": False, "summary": "message required", "details": {}}
        import subprocess

        result = subprocess.run(  # noqa: S603
            ["git", "commit", "--allow-empty", "-m", message],
            cwd=str(repository_root),
            capture_output=True,
            text=True,
            check=False,
        )
        ok = result.returncode == 0
        return {
            "ok": ok,
            "summary": "commit created" if ok else "commit failed",
            "details": {
                "exit_code": result.returncode,
                "output": (result.stdout + result.stderr)[:500],
            },
        }

    if tool_name == "ananke.lifecycle.transition_issue":
        ticket = str(args.get("ticket", ""))
        transition = str(args.get("transition", ""))
        if not ticket or not transition:
            return {"ok": False, "summary": "ticket and transition required", "details": {}}
        return app.lifecycle_transition_issue(
            ticket,
            transition,
            str(args.get("idempotency_key", "")),
            str(args.get("mode", "auto")),
            requirement=str(args.get("requirement", "")),
            plan_digest=str(args.get("plan_digest", "")),
        ).model_dump()

    if tool_name == "ananke.lifecycle.create_pr":
        title = str(args.get("title", ""))
        branch = str(args.get("branch", ""))
        if not title or not branch:
            return {"ok": False, "summary": "title and branch required", "details": {}}
        return app.lifecycle_create_pr(
            title,
            branch,
            str(args.get("idempotency_key", "")),
            str(args.get("mode", "auto")),
            requirement=str(args.get("requirement", "")),
            plan_digest=str(args.get("plan_digest", "")),
        ).model_dump()

    return {"ok": False, "summary": "unsupported tool", "details": {"tool": tool_name}}
