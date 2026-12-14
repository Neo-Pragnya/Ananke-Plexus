"""MCP tool handlers mapped to Ananke API — read-only and mutation surfaces."""

from __future__ import annotations

import os
from pathlib import Path

from ananke.plexus.api import Ananke
from ananke.plexus.core.paths import UnsafeIdentifierError, safe_child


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
    from ananke.plexus.context import ContextError, callers, outline, repo_map, symbol

    path = str(args["path"]) if args.get("path") else None
    try:
        if name == "map":
            budget = args.get("budget")
            text = str(repo_map(root, budget=budget if isinstance(budget, int) else 1500)["map"])
        elif name == "outline":
            text = str(outline(root, str(args.get("path", "")))["text"])
        elif name == "symbol":
            text = str(symbol(root, str(args.get("name", "")), path=path)["text"])
        elif name == "callers":
            text = str(callers(root, str(args.get("name", "")), path=path)["text"])
        else:
            return {"ok": False, "summary": f"unknown context tool {name}", "details": {}}
    except ContextError as exc:
        return {"ok": False, "summary": exc.message, "details": {"code": exc.code}}
    return {"ok": True, "summary": "context", "details": {"text": text}}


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
