# First use: a new worktree of a switched-on repository, before any graph is built there,
# and a file another task holds, edited and committed from a worktree that has no task.
. ./lib.sh
make_repo
cd repo
# enable with --git-hooks records enable state in the shared git folder: every worktree is switched on.
ananke context enable --client claude-code --git-hooks --local > /dev/null
git worktree add -q ../w2 -b w2
cd ../w2
mkdir -p .ananke
printf '[context]\nread_limit = 20\n' > .ananke/config.toml   # small files here: lower the limit to see the rule
hook() {  # hook 'WHAT' TOOL INPUT: send the event Claude Code sends before a tool runs
    printf '{"session_id": "s1", "cwd": "%s", "tool_name": "%s", "tool_input": %s}' "$PWD" "$2" "$3" > ../event.json
    printf '+ ananke-guard claude-code < event.json   # %s\n' "$1"
    ananke-guard claude-code < ../event.json > ../.hook-output 2>&1
    status=$?
    sed -E 's/until [0-9]{2}:[0-9]{2}/until HH:MM/g' ../.hook-output
    echo "exit $status"
}
echo "names.txt here: $(ls .ananke/context/names.txt 2>/dev/null || echo none)"
hook 'Read larder/store.py, whole' Read '{"file_path": "larder/store.py"}'
hook 'Bash: head -n 500 larder/store.py' Bash '{"command": "head -n 500 larder/store.py"}'
hook 'Grep emit_low_stock' Grep '{"pattern": "emit_low_stock"}'
hook 'Grep emit_low_stock, again' Grep '{"pattern": "emit_low_stock"}'
ananke context symbol emit_low_stock > /dev/null   # builds this worktree's graph from the shared cache
echo "names.txt here: $(ls .ananke/context/names.txt 2>/dev/null || echo none)"
hook 'Grep record_move, with the graph built' Grep '{"pattern": "record_move"}'
# Another task holds larder/store.py; this worktree has no task.
(cd ../repo && ananke work claim T1 --files larder/store.py > /dev/null)
hook 'Edit larder/store.py, held by T1' Edit '{"file_path": "larder/store.py", "old_string": "a", "new_string": "b"}'
hook 'Edit larder/pricing.py, free' Edit '{"file_path": "larder/pricing.py", "old_string": "a", "new_string": "b"}'
echo "# a free file" >> larder/pricing.py
git add larder/pricing.py
run ananke work check --staged
echo "# a held file" >> larder/store.py
git add larder/store.py
run ananke work check --staged
run git commit -q -m "edits a held file"
cd ../repo
run ananke context disable
