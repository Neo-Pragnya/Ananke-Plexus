"""Model Context Protocol over JSON-RPC 2.0: what IDE and agent MCP clients speak.

Copilot, Claude, Kiro and other MCP clients send ``initialize``, then ``tools/list`` and ``tools/call`` (and the
resource and prompt methods) as JSON-RPC 2.0 messages, one per line on stdio. This module answers them using the
same tool, resource and prompt handlers, and the same permission map, as Ananke's original ``{"action": …}``
protocol. That protocol keeps working: :func:`ananke.plexus.mcp.server.handle_message` routes a message here
only when it carries ``"jsonrpc"``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ananke.plexus.mcp.auth import DEFAULT_PERMISSION_MAP, PermissionMap
from ananke.plexus.mcp.prompts import PROMPTS
from ananke.plexus.mcp.resources import list_resources, read_resource
from ananke.plexus.mcp.tools import (
    GRAPH_FIRST_MUTATION_TOOLS,
    GRAPH_FIRST_READ_ONLY_TOOLS,
    call_tool,
)
from ananke.plexus.version import __version__

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL = PROTOCOL_VERSIONS[0]

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602


def _obj(
    properties: dict[str, Any] | None = None, required: list[str] | None = None
) -> dict[str, Any]:
    return {"type": "object", "properties": properties or {}, "required": required or []}


_S = {"type": "string"}
_FEATURE_DIR = {
    "type": "string",
    "description": "Spec feature folder, e.g. .ananke/specs/PROJ-1-title",
}

# name → (description, input schema). Only tools with a handler are advertised.
TOOL_SPECS: dict[str, tuple[str, dict[str, Any]]] = {
    "ananke.project.status": ("Environment and project diagnostics.", _obj()),
    "ananke.spec.get": (
        "List the artifacts in a spec feature folder.",
        _obj({"feature_dir": _FEATURE_DIR}, ["feature_dir"]),
    ),
    "ananke.spec.validate": (
        "Validate a spec folder and report lock drift.",
        _obj({"feature_dir": _FEATURE_DIR}, ["feature_dir"]),
    ),
    "ananke.bmad.get_contract": (
        "The compiled BMAD contract (behaviour, model, architecture) of a spec.",
        _obj({"feature_dir": _FEATURE_DIR}, ["feature_dir"]),
    ),
    "ananke.spec.create": (
        "Create a requirement, spec and BMAD bundle.",
        _obj(
            {
                "requirement_id": _S,
                "title": _S,
                "body": _S,
                "acceptance_criteria": {"type": "array", "items": _S},
            },
            ["requirement_id", "title"],
        ),
    ),
    "ananke.context.map": (
        "A small picture of the repository, current with every edit.",
        _obj({"budget": {"type": "integer"}}),
    ),
    "ananke.context.outline": (
        "What's in a file, far cheaper than reading it.",
        _obj({"path": _S, "rev": _S, "against": _S}, ["path"]),
    ),
    "ananke.context.symbol": (
        "One function, method or class with its source; rev: at a commit, against: compared with another; "
        "history: the commits where its own text changed (named at rev when given); over 400 lines it is cut: "
        "part (from 1) or from (a line of the file) gives the next lines.",
        _obj(
            {
                "name": _S,
                "path": _S,
                "history": {"type": "boolean"},
                "part": {"type": "integer"},
                "from": {"type": "integer"},
                "rev": _S,
                "against": _S,
            },
            ["name"],
        ),
    ),
    "ananke.context.callers": (
        "What calls a symbol, and text matches not resolved; with: only calls passing KW or KW=VALUE; .NAME: "
        "every use of an attribute; path with a library name (json.loads): its uses in that file or folder.",
        _obj({"name": _S, "path": _S, "with": _S, "rev": _S, "against": _S}, ["name"]),
    ),
    "ananke.context.literal": (
        "Code that raises, compares, passes or registers a string (error reason, event type).",
        _obj(
            {
                "text": _S,
                "path": _S,
                "match": {"type": "string", "enum": ["exact", "prefix", "contains"]},
                "history": {"type": "boolean"},
                "rev": _S,
            },
            ["text"],
        ),
    ),
    "ananke.context.constant": (
        "An upper-case constant: definition, members, users; candidates it lacks; keys, key, value: its entries; full: as written.",
        _obj(
            {
                "name": _S,
                "path": _S,
                "candidates": {"type": "boolean"},
                "full": {"type": "boolean"},
                "budget": {"type": "integer"},
                "from": {"type": "integer"},
                "key": _S,
                "value": _S,
                "keys": {"type": "boolean"},
                "rev": _S,
            },
            ["name"],
        ),
    ),
    "ananke.context.table": (
        "Code that reads and writes a SQL table, with evidence; mode writes or reads keeps one kind.",
        _obj(
            {
                "name": _S,
                "mode": {"type": "string", "enum": ["both", "writes", "reads"]},
                "verb": _S,
                "column": _S,
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
                "history": {"type": "boolean"},
                "rev": _S,
            },
            ["name"],
        ),
    ),
    "ananke.context.attribute": (
        "Where an attribute gets its value: assignments, the default, reads; class narrows.",
        _obj({"name": _S, "class": _S, "path": _S, "rev": _S}, ["name"]),
    ),
    "ananke.context.handlers": (
        "Which except clauses catch an exception and what each does; broad adds bare except.",
        _obj({"exception": _S, "path": _S, "broad": {"type": "boolean"}, "rev": _S}, ["exception"]),
    ),
    "ananke.context.fileops": (
        "Every file-system operation call (open, create, remove, rename, chmod, truncate), grouped by kind.",
        _obj(
            {
                "path": _S,
                "kind": {"type": "array", "items": _S},
                "writes": {"type": "boolean"},
                "rev": _S,
            }
        ),
    ),
    "ananke.context.inherits": (
        "A class's bases (library ones marked external), method order, subclasses; CLASS.METHOD: what it "
        "overrides, who overrides it, where its super() goes per class; .METHOD: every class defining it.",
        _obj({"name": _S, "path": _S, "rev": _S}, ["name"]),
    ),
    "ananke.context.changed": (
        "A change between two commits (head: the working tree when left out), instead of its text diff: per "
        "definition what it does now and no longer does, callers and those that no longer fit, new refusals with "
        "the writes before them, readers of what it changed, tests reaching it. only: one definition or file.",
        _obj(
            {
                "base": _S,
                "head": _S,
                "only": _S,
                "budget": {"type": "integer", "minimum": 300, "maximum": 50000},
                "tests_to_run": {"type": "boolean"},
            },
            ["base"],
        ),
    ),
    "ananke.context.flow": (
        "One hop of value flow at each resolved call site: FUNCTION.PARAM, what is passed in; FUNCTION with "
        "returns, what is done with the result; FUNCTION.PARAM with forward, the functions the value is passed "
        "on to (tables: what each writes; check: whether each calls it); depth follows again (at most 3).",
        _obj(
            {
                "name": _S,
                "returns": {"type": "boolean"},
                "forward": {"type": "boolean"},
                "tables": {"type": "boolean"},
                "check": _S,
                "depth": {"type": "integer", "minimum": 1, "maximum": 3},
                "path": _S,
                "rev": _S,
            },
            ["name"],
        ),
    ),
    "ananke.context.calls": (
        "Yes or no per function: does its body call to (with the lines); from, from_file (one function per "
        "line, optionally with its own call), from_constant (its rows: module, function, call) or from_class; at most 200 functions.",
        _obj(
            {
                "to": _S,
                "from": {"type": "array", "items": _S, "maxItems": 200},
                "from_file": _S,
                "from_constant": _S,
                "from_class": _S,
                "path": _S,
                "rev": _S,
            }
        ),
    ),
    "ananke.context.params": (
        "Functions taking a parameter of this name (annotation, default) and the calls passing it by keyword.",
        _obj({"name": _S, "annotation": _S, "default": _S, "path": _S, "rev": _S}, ["name"]),
    ),
    "ananke.context.config": (
        "Code that reads a config key or environment variable.",
        _obj({"key": _S}, ["key"]),
    ),
    "ananke.context.tests": (
        "Tests that reach a symbol or file (target), nearest first; or tests that hold a text (mentions).",
        _obj(
            {
                "target": _S,
                "mentions": _S,
                "depth": {"type": "integer", "default": 2},
                "path": _S,
                "rev": _S,
            },
            [],
        ),
    ),
    "ananke.context.ask": (
        "The code a question is about, within a token budget; ranked from seeds when given.",
        _obj(
            {
                "question": _S,
                "seeds": {"type": "array", "items": _S},
                "budget": {"type": "integer"},
            },
            ["question"],
        ),
    ),
    "ananke.context.miss": (
        "Record that the graph could not answer; unlocks the read or search it was about.",
        _obj(
            {
                "question": _S,
                "ran": _S,
                "wanted": _S,
                "fallback": _S,
                "target": _S,
                "expect": {"type": "array", "items": _S},
            },
            ["question"],
        ),
    ),
    "ananke.context.usage": (
        "Graph calls, reads, searches, misses and the graph share, per group.",
        _obj({"by": {"type": "string", "enum": ["session", "agent", "worktree", "day"]}}),
    ),
    "ananke.work.plan": (
        "Predict each task's files, conflicts and waves from a task list.",
        _obj({"tasks": _S, "top": {"type": "integer"}, "depth": {"type": "integer"}}, ["tasks"]),
    ),
    "ananke.work.list": ("Tasks, worktrees, claimed files and lease ends.", _obj()),
    "ananke.work.check": (
        "Compare a change (staged, or against a base) with the task's claim.",
        _obj({"task": _S, "staged": {"type": "boolean"}, "base": _S}),
    ),
    "ananke.graph.query": ("Find code-graph nodes by name or path.", _obj({"text": _S}, ["text"])),
    "ananke.graph.impact": (
        "Symbols and files impacted by changed files (blast radius).",
        _obj({"changed_files": {"type": "array", "items": _S}}, ["changed_files"]),
    ),
    "ananke.graph.update": ("Rebuild the code-graph snapshot.", _obj()),
    "ananke.arch.get": ("The CALM architecture document.", _obj()),
    "ananke.arch.validate": ("Validate the CALM architecture.", _obj()),
    "ananke.arch.render": ("Render the architecture as Markdown and Mermaid.", _obj()),
    "ananke.policy.explain": (
        "Evaluate policy rules for a stage, rule by rule.",
        _obj({"stage": {"type": "string", "default": "verify"}}),
    ),
    "ananke.verify.run": ("Run the verification gates and write an evidence bundle.", _obj()),
    "ananke.run.status": ("State of an autonomous run.", _obj({"run_id": _S}, ["run_id"])),
    "ananke.evidence.get": ("Evidence manifest of a run.", _obj({"run_id": _S}, ["run_id"])),
    "registry_search": (
        "Search the capability registry (skills, agents, tools, …).",
        _obj(
            {
                "query": _S,
                "kind": _S,
                "capability": _S,
                "runtime": _S,
                "trust": _S,
                "channel": _S,
                "limit": {"type": "integer", "default": 20},
            }
        ),
    ),
    "registry_get_skill": (
        "A registered skill (latest or a version).",
        _obj({"ref": _S, "version": _S}, ["ref"]),
    ),
    "registry_get_agent": (
        "A registered agent (latest or a version).",
        _obj({"ref": _S, "version": _S}, ["ref"]),
    ),
    "registry_resolve": (
        "Policy-aware resolution of a reference, with reasons.",
        _obj({"ref": _S, "kind": _S, "version": _S, "runtime": _S, "mode": _S}, ["ref"]),
    ),
    "registry_compare_versions": (
        "Diff two versions (capabilities, permissions, schema).",
        _obj({"a": _S, "b": _S}, ["a", "b"]),
    ),
    "registry_list_capabilities": ("Capabilities known to the registry.", _obj()),
    # mutation tools: advertised only with --allow-mutations
    "ananke.run.execute": (
        "Start an autonomous run for a spec.",
        _obj({"spec_id": _S}, ["spec_id"]),
    ),
    "ananke.git.create_branch": (
        "Compute a governed branch name.",
        _obj({"change_type": _S, "ticket": _S, "slug": _S}, ["ticket", "slug"]),
    ),
    "ananke.git.commit": ("Create a git commit.", _obj({"message": _S}, ["message"])),
    "ananke.work.claim": (
        "Claim files for a task, all or nothing, bound to a worktree.",
        _obj(
            {
                "task": _S,
                "files": {"type": "array", "items": _S},
                "from_plan": {"type": "boolean"},
                "worktree": _S,
                "lease": _S,
            },
            ["task"],
        ),
    ),
    "ananke.work.release": (
        "Free a task's claims, or some of them.",
        _obj({"task": _S, "files": {"type": "array", "items": _S}}, ["task"]),
    ),
    "ananke.work.handover": (
        "Move a task and its claims to another worktree.",
        _obj({"task": _S, "to": _S}, ["task", "to"]),
    ),
    "ananke.lifecycle.transition_issue": (
        "Move a tracker issue to a new state.",
        _obj(
            {
                "ticket": _S,
                "transition": _S,
                "idempotency_key": _S,
                "mode": _S,
                "requirement": _S,
                "plan_digest": _S,
            },
            ["ticket", "transition"],
        ),
    ),
    "ananke.lifecycle.create_pr": (
        "Open a pull request.",
        _obj(
            {
                "title": _S,
                "branch": _S,
                "idempotency_key": _S,
                "mode": _S,
                "requirement": _S,
                "plan_digest": _S,
            },
            ["title", "branch"],
        ),
    ),
}


# The tool server's permissions: the shared map plus the graph-first tools (claims change only with
# --allow-mutations).
PERMISSIONS = PermissionMap(
    read_only_tools=DEFAULT_PERMISSION_MAP.read_only_tools | GRAPH_FIRST_READ_ONLY_TOOLS,
    mutation_tools=DEFAULT_PERMISSION_MAP.mutation_tools | GRAPH_FIRST_MUTATION_TOOLS,
)


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def advertised_tools(*, allow_mutations: bool) -> list[dict[str, Any]]:
    names = PERMISSIONS.all_tools if allow_mutations else PERMISSIONS.read_only_tools
    tools = []
    for name in sorted(names):
        if name not in TOOL_SPECS:
            continue  # declared in the permission map but without a handler yet
        description, schema = TOOL_SPECS[name]
        readonly = name in PERMISSIONS.read_only_tools
        tools.append(
            {
                "name": name,
                "description": description,
                "inputSchema": schema,
                "annotations": {"readOnlyHint": readonly, "destructiveHint": not readonly},
            }
        )
    return tools


def handle_jsonrpc(
    repository_root: Path, message: dict[str, Any], *, allow_mutations: bool = False
) -> dict[str, Any] | None:
    """Answer one JSON-RPC 2.0 message. Returns ``None`` for notifications (no reply is sent)."""
    method = message.get("method")
    msg_id = message.get("id")
    is_notification = "id" not in message
    if not isinstance(method, str):
        return None if is_notification else _error(msg_id, INVALID_REQUEST, "missing method")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return (
            None if is_notification else _error(msg_id, INVALID_PARAMS, "params must be an object")
        )

    if method.startswith("notifications/"):
        return None
    if is_notification:
        return None

    if method == "initialize":
        requested = str(params.get("protocolVersion", LATEST_PROTOCOL))
        version = requested if requested in PROTOCOL_VERSIONS else LATEST_PROTOCOL
        return _result(
            msg_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}, "resources": {}, "prompts": {}},
                "serverInfo": {
                    "name": "ananke-plexus",
                    "title": "Ananke Plexus",
                    "version": __version__,
                },
                "instructions": (
                    "Ananke Plexus governs agentic software engineering: specs, CALM architecture, the code "
                    "graph, policy gates and evidence. Read before you change; verify before you claim done."
                ),
            },
        )
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": advertised_tools(allow_mutations=allow_mutations)})
    if method == "tools/call":
        name = str(params.get("name", ""))
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _error(msg_id, INVALID_PARAMS, "arguments must be an object")
        allowed, reason = PERMISSIONS.can_call(name, allow_mutations=allow_mutations)
        if not allowed or name not in TOOL_SPECS:
            if reason == "unknown_tool" or name not in TOOL_SPECS:
                return _error(msg_id, INVALID_PARAMS, f"unknown tool: {name}")
            return _result(
                msg_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": f"{name} is a mutation tool; start the server with --allow-mutations",
                        }
                    ],
                    "isError": True,
                },
            )
        try:
            payload = call_tool(repository_root, name, args)
        except Exception as exc:  # a tool failure is a tool result, not a protocol error
            return _result(
                msg_id,
                {
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                    "isError": True,
                },
            )
        ok = not (isinstance(payload, dict) and payload.get("ok") is False)
        return _result(
            msg_id,
            {
                "content": [{"type": "text", "text": json.dumps(payload, default=str, indent=2)}],
                "structuredContent": payload if isinstance(payload, dict) else {"result": payload},
                "isError": not ok,
            },
        )
    if method == "resources/list":
        return _result(
            msg_id,
            {
                "resources": [
                    {"uri": uri, "name": uri.removeprefix("ananke://"), "mimeType": "text/plain"}
                    for uri in list_resources()
                ]
            },
        )
    if method == "resources/read":
        uri = str(params.get("uri", ""))
        if not uri:
            return _error(msg_id, INVALID_PARAMS, "uri required")
        return _result(
            msg_id,
            {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "text/plain",
                        "text": read_resource(repository_root, uri),
                    }
                ]
            },
        )
    if method == "prompts/list":
        return _result(
            msg_id,
            {
                "prompts": [
                    {"name": name, "description": text} for name, text in sorted(PROMPTS.items())
                ]
            },
        )
    if method == "prompts/get":
        name = str(params.get("name", ""))
        if name not in PROMPTS:
            return _error(msg_id, INVALID_PARAMS, f"unknown prompt: {name}")
        return _result(
            msg_id,
            {
                "description": PROMPTS[name],
                "messages": [{"role": "user", "content": {"type": "text", "text": PROMPTS[name]}}],
            },
        )
    return _error(msg_id, METHOD_NOT_FOUND, f"method not found: {method}")
