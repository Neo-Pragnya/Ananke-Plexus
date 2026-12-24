# Two tasks in two worktrees of one repository: plan, claim, check, the git hook, hand over, release.
. ./lib.sh
make_repo
cd repo
cp ../tasks.json .
git add tasks.json && git commit -q -m "the tasks"
# The history here is two commits long, so co-change says little: plan from the graph alone.
run ananke work plan tasks.json --w-hist 0
git worktree add -q ../t2 -b t2
git worktree add -q ../t3 -b t3
run ananke work claim T1 --files larder/store.py --files larder/errors.py
run ananke work claim T2 --files larder/pricing.py --files larder/errors.py --worktree ../t2
run ananke work claim T2 --files larder/pricing.py --files tests/test_pricing.py --worktree ../t2
run ananke work list
echo "# a change outside the claim" >> larder/kinds.py
echo "# a change to a file T2 holds" >> larder/pricing.py
git add larder/kinds.py larder/pricing.py
run ananke work check --staged
run ananke context enable --client claude-code --git-hooks --local
run git commit -q -m "too much"
git restore --staged larder/pricing.py
git checkout -q larder/pricing.py
run ananke work claim T1 --add larder/kinds.py
run git commit -q -m "inside the claim"
run ananke work handover T2 --to ../t3
run ananke work release T2
run ananke work list
run ananke context disable
