# One parse per file per repository: a second worktree loads every fragment, an edit parses one file.
. ./lib.sh
make_repo
cd repo
built() {  # what the last graph build did, from .ananke/context/build.json
    python -c 'import json, sys; b = json.load(open(sys.argv[1])); print("mode", b["mode"], "| files", b["files"], "| parsed", b["parsed"], "| loaded", b["loaded"], "| written", b["written"])' .ananke/context/build.json
}
run ananke context outline larder/pricing.py
built
git worktree add -q ../second -b second
cd ../second
run ananke context outline larder/pricing.py
built
echo "LOW_MARGIN = 0.1" >> larder/pricing.py
run ananke context outline larder/pricing.py
built
cd ../repo
python -c 'import json, subprocess, sys; s = json.loads(subprocess.run(["ananke", "context", "cache", "status"], capture_output=True, text=True).stdout); print("cache status: mode", s["mode"], "| fragments", s["fragments"], "| writable", s["writable"])'
run ananke context cache prune --older-than 30d
