# What the guard decides in a Claude Code session, fed the hook's JSON by hand.
. ./lib.sh
make_repo
cd repo
mkdir -p .ananke
printf '[context]\nread_limit = 20\n' > .ananke/config.toml   # small files here: lower the limit to see the rule
export ANANKE_SESSION=s1                                        # Claude Code sets its own variable for the session
ananke context outline larder/settings.py > /dev/null           # a graph command builds the graph and names.txt
hook() {  # hook 'WHAT' TOOL INPUT: send the event Claude Code sends before a tool runs
    printf '{"session_id": "s1", "cwd": "%s", "tool_name": "%s", "tool_input": %s}' "$PWD" "$2" "$3" > ../event.json
    printf '+ ananke-guard claude-code < event.json   # %s\n' "$1"
    ananke-guard claude-code < ../event.json 2>&1
    echo "exit $?"
}
hook 'Read larder/store.py, whole' Read '{"file_path": "larder/store.py"}'
hook 'Bash: ananke context outline larder/store.py' Bash '{"command": "ananke context outline larder/store.py"}'
ananke context outline larder/store.py > /dev/null              # the command itself: it counts itself
hook 'Read larder/store.py, whole, after its outline' Read '{"file_path": "larder/store.py"}'
hook 'Bash: cat larder/events.py' Bash '{"command": "cat larder/events.py"}'
hook 'Bash: sed -n 20,27p larder/events.py' Bash '{"command": "sed -n 20,27p larder/events.py"}'
hook 'Read larder/events.py, lines 20-27' Read '{"file_path": "larder/events.py", "offset": 20, "limit": 8}'
hook 'Grep emit_low_stock' Grep '{"pattern": "emit_low_stock"}'
hook 'Grep PERISHABLE_KINDS' Grep '{"pattern": "PERISHABLE_KINDS"}'
hook 'Grep "runs low"' Grep '{"pattern": "runs low"}'
hook 'Bash: ananke context miss ... --target emit_low_stock' Bash '{"command": "ananke context miss \"which code builds the low-stock event, through the dispatch table\" --target emit_low_stock"}'
run ananke context miss "which code builds the low-stock event, through the dispatch table" --target emit_low_stock
hook 'Grep emit_low_stock, after the miss' Grep '{"pattern": "emit_low_stock"}'
run ananke work claim T1 --files larder/store.py
hook 'Edit larder/pricing.py, outside the claim' Edit '{"file_path": "larder/pricing.py", "old_string": "a", "new_string": "b"}'
hook 'Edit larder/store.py, inside the claim' Edit '{"file_path": "larder/store.py", "old_string": "a", "new_string": "b"}'
run ananke context usage
run ananke context misses
