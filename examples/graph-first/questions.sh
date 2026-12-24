# The questions agents answer by text search, answered from the graph, and the eval gate on the fixture's questions.
. ./lib.sh
make_repo
cd repo
run ananke context literal out_of_stock
run ananke context literal stock. --prefix
run ananke context constant PERISHABLE_KINDS --candidates
run ananke context table pantry_items
run ananke context config LARDER_DB_URL
run ananke context tests reserve_item
run ananke context tests larder/pricing.py
run ananke context literal no_such_reason
run ananke context ask "what happens when stock runs low" --seed larder/events.py --budget 400
# Recall on the fixture's 49 questions, per class, with a gate (the full JSON also lists every question).
ananke context eval ../eval.json --by-class --gate 0.9 --gate-class list=0.9 > ../eval-result.json
echo "eval exit status: $?"
python -c 'import json; d = json.load(open("../eval-result.json")); print("recall", d["recall"], "tokens", d["tokens"], "reading instead", d["baseline_tokens"]); [print(" ", k, v["cases"], v["recall"]) for k, v in sorted(d["by_class"].items())]'
