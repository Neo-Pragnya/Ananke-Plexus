# Switch the guard on in a project whose assistant already runs ananke-guard from its user-level settings.
. ./lib.sh
make_repo
cd repo
mkdir -p "$HOME/.claude"   # the scratch HOME of lib.sh: the guard hook as a user would have it
printf '{"hooks": {"PreToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": "ananke-guard claude-code"}]}]}}\n' > "$HOME/.claude/settings.json"
run ananke context status --guard
run ananke context enable --client claude-code --hooks --local
run ananke context status --guard
run ananke context enable --client claude-code --hooks --local
git status --short
ananke context outline larder/settings.py > /dev/null   # build the graph, so names.txt lists the code names
hook() {  # hook 'WHAT' INPUT: send the event Claude Code sends before a Bash command runs
    printf '{"session_id": "s1", "cwd": "%s", "tool_name": "Bash", "tool_input": %s}' "$PWD" "$2" > ../event.json
    printf '+ ananke-guard claude-code < event.json   # %s\n' "$1"
    ananke-guard claude-code < ../event.json 2>&1
    echo "exit $?"
}
hook "grep -rnE 'emit_low_stock|PERISHABLE_KINDS' larder" '{"command": "grep -rnE '"'"'emit_low_stock|PERISHABLE_KINDS'"'"' larder"}'
hook "rg -n emit_low_stock -g '*.md'" '{"command": "rg -n emit_low_stock -g '"'"'*.md'"'"'"}'
