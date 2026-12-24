# guard-event.sh TOOL INPUT-JSON: send ananke-guard the event Claude Code sends before a tool runs (session s1).
printf '{"session_id": "s1", "cwd": "%s", "tool_name": "%s", "tool_input": %s}' "$PWD" "$1" "$2" | ananke-guard claude-code
