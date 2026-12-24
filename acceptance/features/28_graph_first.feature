Feature: Graph-first reading and parallel work: questions, a shared cache, claims and the guard
  The synthetic project "larder" (a copy of tests/fixtures/graph_first/project) in a fresh git repository.

  Background:
    Given a fresh project from fixture "larder"

  # ------------------------------------------------------------------------------------------------ questions
  @cap_graph_questions
  Scenario: String facts, constants, tables, settings and tests are answered from the graph
    When I run "ananke context literal out_of_stock"
    Then it succeeds
    And the output contains "larder/store.py:38 Store.reserve_item  raises"
    When I run "ananke context constant PERISHABLE_KINDS --candidates"
    Then it succeeds
    And the output contains each of:
      """
      PERISHABLE_KINDS = list of 4: dairy, produce, bakery, seafood
      larder/kinds.py:11 is_perishable
      not in PERISHABLE_KINDS
      """
    When I run "ananke context table pantry_items --json"
    Then it succeeds
    And the JSON output at "found" equals true
    And the JSON output at "rows.symbol" contains "Store.record_move"
    When I run "ananke context config LARDER_DB_URL"
    Then it succeeds
    And the output contains "larder/settings.py:10 database_url  reads"
    When I run "ananke context tests reserve_item"
    Then it succeeds
    And the output contains "test_reserving_more_than_stock_is_refused"

  @cap_graph_questions
  Scenario: A question with no answer exits 1 and says so, cleanly
    When I run "ananke context literal no_such_reason"
    Then the exit code is 1
    And the output contains "no code raises, compares, passes or registers"
    When I run "ananke context table no_such_table"
    Then the exit code is 1
    When I run "ananke context miss ''"
    Then the exit code is 2
    And it fails cleanly

  @cap_graph_questions
  Scenario: Seeded ask, ranked map, ranked what-if and the eval gate
    Given the fixture "larder-eval.json" is copied to "eval.json"
    When I run "ananke context ask 'what happens when stock runs low' --seed larder/events.py --json"
    Then it succeeds
    And the JSON output at "diagnostics.seeds" has at least 1 items
    When I run "ananke context map --rank --budget 300"
    Then it succeeds
    And the output contains "ranked by"
    When I run "ananke graph whatif --change larder/store.py --depth 1 --both --rank --top 4 --json"
    Then it succeeds
    And the JSON output at "ranked[0].path" equals "larder/store.py"
    When I run "ananke context eval eval.json --by-class --gate 0.9 --gate-class list=0.9"
    Then it succeeds
    And the JSON output at "by_class.list.cases" equals 6
    When I run "ananke context eval eval.json --gate 1.5"
    Then the exit code is 1
    And the output contains "GATE_FAILED"

  @cap_graph_questions
  Scenario: The backtest report is written where -o says
    When I run "ananke graph whatif --backtest 5 --json -o .ananke/context/backtest.json"
    Then it succeeds
    And the JSON file ".ananke/context/backtest.json" at "ranked_top" equals 8

  # ------------------------------------------------------------------------------------------------ shared cache
  @cap_graph_cache
  Scenario: A second worktree parses nothing and an edit parses one file
    When I run "ananke context outline larder/pricing.py"
    Then it succeeds
    And the JSON file ".ananke/context/build.json" at "mode" equals "shared"
    And the JSON file ".ananke/context/build.json" at "parsed" equals 16
    When I run "git worktree add -q ../second -b second && cd ../second && ananke context outline larder/pricing.py && cat .ananke/context/build.json"
    Then it succeeds
    And the JSON output at "parsed" equals 0
    And the JSON output at "loaded" equals 16
    When I run "cd ../second && echo 'LOW_MARGIN = 0.1' >> larder/pricing.py && ananke context outline larder/pricing.py && cat .ananke/context/build.json"
    Then it succeeds
    And the JSON output at "parsed" equals 1

  @cap_graph_cache
  Scenario: Cache status, prune and clear; outside git the cache reports its fallback
    When I run "ananke context outline larder/store.py"
    Then it succeeds
    When I run "ananke context cache status"
    Then it succeeds
    And the JSON output at "mode" equals "shared"
    And the JSON output at "fragments" equals 16
    When I run "ananke context cache prune --older-than 30d"
    Then it succeeds
    And the JSON output at "kept" equals 16
    When I run "ananke context cache clear"
    Then it succeeds
    When I run "ananke context cache status"
    Then the JSON output at "fragments" equals 0
    When I run "mkdir -p $SANDBOX/plain && cp larder/store.py $SANDBOX/plain/ && cd $SANDBOX/plain && ananke context cache status"
    Then it succeeds
    And the JSON output at "mode" equals "fallback"

  @cap_graph_cache @adversarial
  Scenario: A read-only shared folder falls back to building in the worktree, and the answer is the same
    When I run "mkdir -p .git/ananke && chmod a-w .git/ananke && ananke context outline larder/store.py; s=$?; chmod u+w .git/ananke; exit $s"
    Then it succeeds
    And the output contains "class Store"
    And the JSON file ".ananke/context/build.json" at "mode" equals "fallback"
    And the file ".ananke/context/names.txt" contains "reserve_item"

  # ------------------------------------------------------------------------------------------------ claims
  @cap_work_claims
  Scenario: A plan puts overlapping tasks in different waves and says it is a likelihood
    Given the file "tasks.json" with content:
      """
      {"tasks": [
        {"id": "T1", "title": "negative quantities", "seeds": ["larder/store.py"]},
        {"id": "T2", "title": "bakery markdown", "seeds": ["apply_markdown"]}
      ]}
      """
    When I run "ananke work plan tasks.json --w-hist 0 --json"
    Then it succeeds
    And the JSON output at "waves" has at least 2 items
    And the JSON output at "conflicts[0].files" contains "larder/kinds.py"
    And the output contains "likely, not certain"

  @cap_work_claims
  Scenario: Claims are all or nothing across worktrees, and can be handed over and released
    When I run "git worktree add -q ../t2 -b t2 && git worktree add -q ../t3 -b t3"
    Then it succeeds
    When I run "ananke work claim T1 --files larder/store.py --files larder/errors.py"
    Then it succeeds
    When I run "ananke work claim T2 --files larder/pricing.py --files larder/errors.py --worktree ../t2"
    Then the exit code is 1
    And the output contains "larder/errors.py is claimed by T1"
    When I run "ananke work claim T2 --files larder/pricing.py --worktree ../t2"
    Then it succeeds
    When I run "ananke work list --json"
    Then it succeeds
    And the output contains "larder/pricing.py"
    When I run "ananke work handover T2 --to ../t3"
    Then it succeeds
    And the output contains "now belong to worktree"
    When I run "ananke work release T2"
    Then it succeeds
    When I run "ananke work claim T3 --files larder/pricing.py --worktree ../t2"
    Then it succeeds

  @cap_work_claims
  Scenario: The staged change is checked against the claim, and the git hook refuses a commit outside it
    When I run "ananke work claim T1 --files larder/store.py"
    Then it succeeds
    When I run "echo '# outside' >> larder/kinds.py && git add larder/kinds.py && ananke work check --staged"
    Then the exit code is 1
    And the output contains "larder/kinds.py (free)"
    When I run "ananke context enable --client claude-code --git-hooks --local"
    Then it succeeds
    When I run "git commit -qm 'outside the claim'"
    Then it fails
    And the output contains "outside T1's claim"
    When I run "ananke work claim T1 --add larder/kinds.py && git commit -qm 'inside the claim'"
    Then it succeeds
    When I run "ananke context disable"
    Then it succeeds
    And the output contains "claim check removed"

  @cap_work_claims @adversarial
  Scenario: A claim on a path outside the repository is refused; a path inside it is not
    When I run "ananke work claim T1 --files ../outside.py"
    Then the exit code is 2
    And the output contains "PATH_ESCAPE"
    When I run "ananke work claim T1 --files /etc/hosts"
    Then the exit code is 2
    When I run "ananke work claim T1 --files larder/store.py"
    Then it succeeds

  @cap_work_claims
  Scenario: Without a board, a worktree's check says so and lets the change through
    When I run "echo '# x' >> larder/kinds.py && ananke work check"
    Then it succeeds
    And the output contains "no claim for this worktree"

  @cap_work_claims @adversarial
  Scenario: A file another task holds is refused to a worktree without a task; free files are not
    Given the fixture "guard-event.sh" is copied to "../guard-event.sh"
    And I have run "ananke work claim T1 --files larder/store.py"
    And I have run "git worktree add -q ../w2 -b w2 && mkdir -p ../w2/.ananke && printf '[context]\nenforce = \"deny\"\n' > ../w2/.ananke/config.toml"
    When I run "cd ../w2 && sh ../guard-event.sh Edit '{"file_path":"larder/store.py"}'"
    Then the exit code is 2
    And the output contains "larder/store.py is claimed by T1"
    And the output contains "This worktree has no task"
    When I run "cd ../w2 && sh ../guard-event.sh Edit '{"file_path":"larder/pricing.py"}'"
    Then it succeeds
    When I run "cd ../w2 && echo '# free' >> larder/pricing.py && git add larder/pricing.py && ananke work check --staged"
    Then it succeeds
    And the output contains "none of the 1 staged files is claimed by another task"
    When I run "cd ../w2 && echo '# held' >> larder/store.py && git add larder/store.py && ananke work check --staged --json"
    Then the exit code is 1
    And the JSON output at "outside[0].holder" equals "T1"
    When I run "cd ../w2 && ananke work check --staged"
    Then the exit code is 1
    And the output contains "claimed by another task: larder/store.py (held by T1"

  # ------------------------------------------------------------------------------------------------ the guard
  @cap_graph_guard
  Scenario: First use: a new worktree of an enabled repository is guarded before its graph is built
    Given the fixture "guard-event.sh" is copied to "../guard-event.sh"
    And I have run "ananke context enable --client claude-code --git-hooks --local"
    And I have run "git worktree add -q ../w2 -b w2 && mkdir -p ../w2/.ananke && printf '[context]\nread_limit = 20\n' > ../w2/.ananke/config.toml"
    When I run "cd ../w2 && test ! -e .ananke/context/names.txt && sh ../guard-event.sh Read '{"file_path":"larder/store.py"}'"
    Then the exit code is 2
    And the output contains "Run `ananke context outline larder/store.py` first"
    When I run "cd ../w2 && sh ../guard-event.sh Bash '{"command":"head -n 500 larder/store.py"}'"
    Then the exit code is 2
    When I run "cd ../w2 && sh ../guard-event.sh Grep '{"pattern":"emit_low_stock"}'"
    Then the exit code is 2
    And the output contains "this worktree has no code graph yet"
    And the output contains "ananke context symbol emit_low_stock"
    When I run "cd ../w2 && sh ../guard-event.sh Grep '{"pattern":"emit_low_stock"}'"
    Then it succeeds
    When I run "cd ../w2 && ananke context symbol emit_low_stock && test -f .ananke/context/names.txt"
    Then it succeeds
    When I run "ananke context disable"
    Then it succeeds

  @cap_graph_guard
  Scenario: A repository that is not switched on is left alone, even with a read limit set
    Given the fixture "guard-event.sh" is copied to "../guard-event.sh"
    And the file ".ananke/config.toml" with content:
      """
      [context]
      read_limit = 20
      """
    When I run "sh ../guard-event.sh Read '{"file_path":"larder/store.py"}'"
    Then it succeeds
    When I run "sh ../guard-event.sh Grep '{"pattern":"emit_low_stock"}'"
    Then it succeeds
    When I run "test ! -e .git/ananke/board.sqlite"
    Then it succeeds

  @cap_graph_guard
  Scenario: A whole read of a big file waits for its outline; a ranged read never waits
    Given the fixture "guard-event.sh" is copied to "../guard-event.sh"
    And the file ".ananke/config.toml" with content:
      """
      [context]
      read_limit = 20
      """
    And I have run "ananke context outline larder/settings.py"
    When I run "sh ../guard-event.sh Read '{"file_path":"larder/store.py"}'"
    Then the exit code is 2
    And the output contains "Run `ananke context outline larder/store.py` first"
    When I run "sh ../guard-event.sh Read '{"file_path":"larder/store.py","offset":1,"limit":10}'"
    Then it succeeds
    When I run "sh ../guard-event.sh Bash '{"command":"ananke context outline larder/store.py"}'"
    Then it succeeds
    When I run "sh ../guard-event.sh Read '{"file_path":"larder/store.py"}'"
    Then it succeeds

  @cap_graph_guard @adversarial
  Scenario: A search for a known name is refused with the command to run; plain text is not; a miss unlocks
    Given the fixture "guard-event.sh" is copied to "../guard-event.sh"
    And I have run "ananke context outline larder/settings.py"
    When I run "sh ../guard-event.sh Grep '{"pattern":"emit_low_stock"}'"
    Then the exit code is 2
    And the output contains "ananke context callers emit_low_stock"
    When I run "sh ../guard-event.sh Grep '{"pattern":"PERISHABLE_KINDS"}'"
    Then the exit code is 2
    And the output contains "ananke context constant PERISHABLE_KINDS"
    When I run "sh ../guard-event.sh Grep '{"pattern":"runs low"}'"
    Then it succeeds
    When I run "sh ../guard-event.sh Bash '{"command":"ananke context miss which-code-builds-it --target emit_low_stock"}'"
    Then it succeeds
    When I run "sh ../guard-event.sh Grep '{"pattern":"emit_low_stock"}'"
    Then it succeeds
    When I run "ananke context usage --json"
    Then it succeeds
    And the JSON output at "groups[0].code_searches.refused" equals 2
    And the JSON output at "groups[0].code_searches.after_miss" equals 1

  @cap_graph_guard
  Scenario: An edit outside the task's claim is refused with the claim command; inside it is allowed
    Given the fixture "guard-event.sh" is copied to "../guard-event.sh"
    And I have run "ananke context outline larder/settings.py"
    And I have run "ananke work claim T1 --files larder/store.py"
    When I run "sh ../guard-event.sh Edit '{"file_path":"larder/pricing.py"}'"
    Then the exit code is 2
    And the output contains "ananke work claim T1 --add larder/pricing.py"
    When I run "sh ../guard-event.sh Edit '{"file_path":"larder/store.py"}'"
    Then it succeeds

  @cap_graph_guard @adversarial
  Scenario: The guard fails open on input it cannot read
    When I run "echo 'not json' | ananke-guard claude-code"
    Then it succeeds
    When I run "echo '{}' | ananke-guard claude-code"
    Then it succeeds

  @cap_graph_guard
  Scenario: Misses are recorded, listed and exported as eval cases
    When I run "ananke context miss 'which code builds the low-stock event' --target emit_low_stock --expect emit_low_stock"
    Then it succeeds
    And the output contains "miss recorded"
    When I run "ananke context misses"
    Then it succeeds
    And the output contains "which code builds the low-stock event"
    When I run "ananke context misses export misses.json --labelled-only && cat misses.json"
    Then it succeeds
    And the JSON output at "[0].class" equals "miss"

  @cap_graph_guard
  Scenario: enable --enforce writes the hook, tool server and git hooks, and disable leaves nothing behind
    Given the file "CLAUDE.md" with content:
      """
      # Our own notes
      Keep these words.
      """
    And the changes are committed
    When I run "ananke context enable --client claude-code --enforce --dry-run && git status --porcelain"
    Then it succeeds
    And the output does not contain "?? .claude"
    When I run "ananke context enable --client claude-code --enforce"
    Then it succeeds
    And the file ".claude/settings.json" contains "ananke-guard claude-code"
    And the file ".mcp.json" contains "serve-mcp"
    And the file "CLAUDE.md" contains "ananke context miss"
    When I run "ananke context disable && git status --porcelain && test ! -e .git/hooks/pre-commit && test ! -e \"$HOME/.claude\""
    Then it succeeds
    And the output does not contain "?? "
    And the output does not contain " M "
    And the file "CLAUDE.md" contains "Keep these words."
