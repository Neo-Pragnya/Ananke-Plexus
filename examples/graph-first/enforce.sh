# Make graph-first reading the way of working for Claude Code in a project, then take it all out again.
. ./lib.sh
make_repo
cd repo
run ananke context enable --client claude-code --enforce --dry-run
run ananke context enable --client claude-code --enforce
git status --short
sed -n '1,4p' .claude/settings.json
run ananke context disable
git status --short
echo "files left by enable: $(git status --short | wc -l | tr -d ' ')"
