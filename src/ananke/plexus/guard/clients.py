"""Per-client hook adapters (docs/reference/graph-first.md §3.2). Standard library only.

Frozen in wave 0: :func:`parse` (client payload → :class:`GuardEvent`) and :func:`answer` (Decision → what the
client understands).

What each adapter assumes, and how sure that is. Field names were taken from each client's published hook reference
as summarised in the build's study notes (fetched 2026-12-23); they were **not** checked against a running client
here (no network, no clients installed), so every adapter reads several spellings and treats anything it cannot read
as ``other`` (allowed). ``context enable --hooks`` says "hook format not verified against a running client" for codex,
copilot, kiro and cursor.

- ``claude-code``: stdin ``{session_id, cwd, tool_name, tool_input, agent_id?}`` (``agent_id`` on a subagent's call);
  refusal = exit 2 with the reason on stderr. Established.
- ``codex``: Claude-style ``PreToolUse`` payload; refusal = JSON ``hookSpecificOutput.permissionDecision: "deny"``
  with ``permissionDecisionReason``, exit 0. The input field names and whether the reason reaches the model are
  **unverified**; a shell command may arrive as an argv list.
- ``copilot``: ``preToolUse`` with camelCase (or PascalCase) keys ``{sessionId?, cwd, toolName, toolArgs,
  agentId?}``, ``toolArgs`` possibly a JSON string; refusal = JSON ``permissionDecision: "deny"`` +
  ``permissionDecisionReason``; **always exit 0** (this client blocks on any non-zero exit).
- ``kiro``: Pre Tool Use command action; non-zero exit blocks and stderr goes to the agent, stdout of exit 0 is added
  to the context. The stdin payload shape is **unverified**: tool name and input are read from the common spellings.
- ``cursor``: ``preToolUse`` / ``beforeShellExecution`` / ``beforeReadFile`` / ``beforeMCPExecution``, session in
  ``conversation_id``; refusal = JSON ``permission: "deny"`` with ``agent_message`` (and ``user_message``), exit 0.
  Every answer prints JSON (``permission: "allow"`` on an allow), since this client treats invalid JSON from a
  permission hook as a block. ``beforeReadFile`` carries no range, so it is a whole read; its ``content`` is ignored.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from ananke.plexus.guard.core import Decision, GuardEvent
from ananke.plexus.guard.shell import MAX_QUESTION_CHARS, classify, patch_paths
from ananke.plexus.records import record

TYPE_CHECKING = False  # true for a type checker (see ananke.plexus.records)
if TYPE_CHECKING:
    from typing import Any

_SPEC = "docs/reference/graph-first.md"

CLIENTS = ("claude-code", "codex", "copilot", "kiro", "cursor")

_READ = {"read", "view", "read_file", "readfile", "fs_read", "fsread", "readcode", "read_code"}
_SEARCH = {"grep", "search", "grep_search", "grepsearch", "rg", "codebase_search_text"}
_SHELL = {"bash", "shell", "execute_bash", "executebash", "exec_command", "run_terminal_cmd", "run_command",
          "local_shell", "executepwsh", "terminal", "command"}  # fmt: skip
_EDIT = {"edit", "write", "multiedit", "notebookedit", "create", "apply_patch", "fs_write", "fswrite", "str_replace",
         "strreplace", "write_file", "edit_file", "fsappend", "search_replace", "replace", "create_file"}  # fmt: skip
_RANGE_KEYS = ("offset", "limit", "view_range", "viewRange", "start_line", "end_line", "startLine", "endLine",
               "line_range", "lineRange", "pages", "lines")  # fmt: skip
_PATH_KEYS = (
    "file_path",
    "path",
    "notebook_path",
    "filePath",
    "target_file",
    "targetFile",
    "file",
    "filename",
)
_PATTERN_KEYS = ("pattern", "regex", "query")
_FILTER_KEYS = ("glob", "include", "includePattern")  # a search tool's include filter (a glob)
_GRAPH_TOOL = re.compile(r"context[._\-/]?([a-z]+)$")


@record
class Answer:
    exit_code: int
    stdout: str = ""
    stderr: str = ""


def _get(payload: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in payload and payload[name] is not None:
            return payload[name]
    return None


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _args(value: Any) -> Mapping[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {"command": value}
    return value if isinstance(value, Mapping) else {}


def _command(value: Any) -> str:
    """A shell command as text; an argv list such as ``["bash", "-lc", "cat x"]`` gives its script."""
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        if (
            len(value) >= 3
            and value[0].rsplit("/", 1)[-1] in ("bash", "sh", "zsh")
            and value[1] in ("-c", "-lc")
        ):
            return str(value[2])
        import shlex

        return shlex.join(value)
    return ""


def _kind(tool: str) -> str:
    """read, search, shell, edit, graph or other, from the tool's name."""
    low = tool.lower()
    if "ananke" in low and _GRAPH_TOOL.search(low.replace("__", "_")):
        return "graph"
    if low.startswith("mcp") or "/" in low:
        return "other"  # someone else's tool server
    bare = low
    for kind, names in (("read", _READ), ("search", _SEARCH), ("shell", _SHELL), ("edit", _EDIT)):
        if bare in names:
            return kind
    for kind, words in (("edit", ("write", "edit", "replace", "append", "patch", "create")),
                        ("search", ("grep", "search")), ("shell", ("shell", "bash", "exec")),
                        ("read", ("read",))):  # fmt: skip
        if any(word in bare for word in words):
            return kind
    return "other"


def _whole_number(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.strip().isdigit() else None


def _lines(args: Mapping[str, Any]) -> tuple[int, int | None] | None:
    """The first and last line of a read tool's range (``None``: to the end), or None for a form not known here."""
    view = _get(args, "view_range", "viewRange", "line_range", "lineRange")
    if isinstance(view, list) and len(view) == 2:
        first, last = _whole_number(view[0]), _whole_number(view[1])
        return None if first is None or last is None else (first, last if last > 0 else None)
    first = _whole_number(_get(args, "start_line", "startLine"))
    if first is not None:
        return (first, _whole_number(_get(args, "end_line", "endLine")))
    first, count = _whole_number(args.get("offset")), _whole_number(args.get("limit"))
    if first is None and count is None:
        return None
    first = max(1, first or 1)
    return (first, None if count is None else first + count - 1)


def _event(client: str, tool: str, args: Mapping[str, Any], *, cwd: str, session: str, agent: str,
           raw: Mapping[str, Any], kind: str | None = None) -> GuardEvent:  # fmt: skip
    base: dict[str, Any] = {
        "client": client,
        "tool": tool,
        "cwd": cwd,
        "session": session,
        "agent": agent,
        "raw": raw,
    }
    kind = kind or _kind(tool)
    path = _text(_get(args, *_PATH_KEYS)) or None
    if kind == "read":
        ranged = any(args.get(key) not in (None, "", []) for key in _RANGE_KEYS)
        return GuardEvent(action="ranged_read" if ranged else "read", path=path,
                          lines=_lines(args) if ranged else None, **base)  # fmt: skip
    if kind == "search":
        globs = [_text(args.get(key)) for key in _FILTER_KEYS]
        kind_of = _text(args.get("type"))
        filters = tuple(g for g in globs if g) + ((f"type:{kind_of}",) if kind_of else ())
        return GuardEvent(action="search", path=path, pattern=_text(_get(args, *_PATTERN_KEYS)) or None,
                          filters=filters, **base)  # fmt: skip
    if kind == "shell":
        command = _command(_get(args, "command", "cmd", "script"))
        found = classify(command)
        return GuardEvent(action=found.action, path=found.path, pattern=found.pattern, command=command,
                          graph_command=found.graph_command, target=found.target, span=found.span,
                          more_paths=found.more_paths, filters=found.filters,
                          piped_read=found.piped_read, lines=found.lines, asked=found.asked,
                          file=found.file, commit=found.commit, slice=found.slice, pair=found.pair, diff=found.diff,
                          **base)  # fmt: skip
    if kind == "edit":
        text = next((v for v in args.values() if isinstance(v, str) and "*** " in v), "")
        if not path and text:
            named = patch_paths(text)
            path = named[0] if named else None
        return GuardEvent(action="edit", path=path, command=text or None, **base)
    if kind == "graph":
        found_tool = _GRAPH_TOOL.search(tool.lower().replace("__", "_"))
        command = found_tool.group(1) if found_tool else ""
        if command == "miss":
            question = _text(args.get("question"))
            if not question.strip() or len(question) > MAX_QUESTION_CHARS:
                return GuardEvent(action="other", **base)
            return GuardEvent(action="miss", target=_text(args.get("target")) or None, **base)
        from ananke.plexus.guard.shell import GRAPH_COMMANDS, symbol_slice

        if command in GRAPH_COMMANDS:
            commit = _text(args.get("rev"))
            outline_path = path if command == "outline" and not commit else None
            asked = tuple(
                a for a in (_text(args.get(k)) for k in ("name", "target", "symbol")) if a
            )
            if command == "outline" and path:
                asked = (path,)
            base_rev = _text(args.get("base"))
            pair = (base_rev, _text(args.get("head"))) if base_rev else None
            return GuardEvent(action="graph", graph_command=command, path=outline_path, asked=asked,
                              file=path if command != "outline" else None, commit=commit, pair=pair,
                              slice=symbol_slice(command, args.get("part"), args.get("from")),
                              **base)  # fmt: skip
    return GuardEvent(action="other", **base)


def parse(client: str, payload: Mapping[str, Any]) -> GuardEvent:
    """The client's hook JSON as a :class:`GuardEvent` (shell commands classified by :mod:`.shell`)."""
    data: Any = payload
    if not isinstance(data, Mapping):
        data = {}  # a client that sent something else: nothing to read, so "other"
    payload = data
    session = _text(
        _get(payload, "session_id", "sessionId", "SessionId", "conversation_id", "conversationId")
    )
    agent = _text(_get(payload, "agent_id", "agentId", "AgentId"))
    cwd = _text(_get(payload, "cwd", "Cwd", "workingDirectory"))
    if client == "cursor":
        roots = payload.get("workspace_roots")
        if not cwd and isinstance(roots, list) and roots and isinstance(roots[0], str):
            cwd = roots[0]
        hook = _text(payload.get("hook_event_name"))
        if hook == "beforeShellExecution":
            return _event(client, "shell", {"command": payload.get("command")}, cwd=cwd, session=session,
                          agent=agent, raw=payload, kind="shell")  # fmt: skip
        if hook == "beforeReadFile":
            return _event(client, "read", {"file_path": payload.get("file_path")}, cwd=cwd, session=session,
                          agent=agent, raw=payload, kind="read")  # fmt: skip
    tool = _text(_get(payload, "tool_name", "toolName", "ToolName", "tool"))
    args = _args(
        _get(
            payload,
            "tool_input",
            "toolInput",
            "ToolInput",
            "toolArgs",
            "ToolArgs",
            "input",
            "arguments",
        )
    )
    return _event(client, tool, args, cwd=cwd, session=session, agent=agent, raw=payload)


def answer(client: str, decision: Decision) -> Answer:
    """The decision in the client's refusal channel (exit 2 + stderr, or a JSON permission decision)."""
    message = decision.message
    out: dict[str, Any]
    if not decision.allow:
        if client == "codex":
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": message}}  # fmt: skip
            return Answer(0, json.dumps(out))
        if client == "copilot":
            return Answer(
                0, json.dumps({"permissionDecision": "deny", "permissionDecisionReason": message})
            )
        if client == "cursor":
            return Answer(
                0,
                json.dumps(
                    {"permission": "deny", "agent_message": message, "user_message": message}
                ),
            )
        if client in ("claude-code", "kiro"):
            return Answer(2, "", message + "\n")
        return Answer(0)  # an unknown client: never block
    if client == "cursor":
        out = {"permission": "allow"}
        if message:
            out["agent_message"] = message
        return Answer(0, json.dumps(out))
    if not message:
        return Answer(0)
    if client == "kiro":
        return Answer(0, message + "\n")  # exit 0: stdout is added to the agent's context
    if client == "claude-code":
        # advise mode: extra context for the model, no permission decision (that would skip the user's prompts).
        # Whether this client shows PreToolUse additionalContext to the model is unverified here.
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": message}}
        return Answer(0, json.dumps(out))
    return Answer(0, "", message + "\n")
