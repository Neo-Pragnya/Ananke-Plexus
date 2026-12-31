# Command Reference

## ananke (core)

- `ananke version`: print package version.
- `ananke init [--project PATH]`: bootstrap `.ananke/` structure and baseline config.
- `ananke doctor [--project PATH] [--json]`: run environment diagnostics.
- `ananke verify [--project PATH]`: run baseline verification and emit evidence bundle.
- `ananke serve-mcp [--project PATH] [--transport stdio|http] [--token VALUE]`: start MCP read-only loop over stdio or HTTP transport.

---

## ananke docs

Offline documentation site — the Markdown/Mermaid source ships inside the installed package, so these work with no PyPI or GitHub access (`pip install ananke-plexus[docs]`).

- `ananke docs build [--output DIR] [--source PATH] [--open]`: render the full site to `DIR` (default `./site`).
- `ananke docs serve [--host --port --source PATH] [--open/--no-open]`: build to a temp dir and serve it locally until `Ctrl+C`.
- `ananke docs where [--source PATH]`: print which docs source `build`/`serve` would use.

`--source PATH` points at a git checkout (repo root containing `mkdocs.yml`) to render with the full-resolution hero images instead of the bundled copy.

---

## ananke workflow

Named, ordered sequences of `ananke`/`apm` commands — see the [Workflows guide](../guides/workflows.md).

- `ananke workflow list [--json]`: list workflows under `.ananke/workflows/`.
- `ananke workflow show NAME [--json]`: print a workflow's steps.
- `ananke workflow create NAME --step "..." [--step ...] [--description TEXT] [--force]`: build a workflow from `--step` commands.
- `ananke workflow install-pack NAME [--force]`: install a built-in preset — `setup`, `verify-all`, `registry-bootstrap`.
- `ananke workflow run NAME [--set KEY=VALUE]... [--dry-run] [--json]`: run all steps in order; stops at the first failure unless that step has `continue_on_error`; exits `1` if any step failed.
- `ananke workflow delete NAME`: remove a saved workflow.

---

## ananke configure

- `ananke configure auth [--project PATH] [--jira-... --confluence-... --bitbucket-... --mcp-http-token ...]`: create/update centralized adapter credentials in `.ananke/secrets/adapters.env`.
    - Supports command-based secret providers: `--jira-token-cmd`, `--confluence-token-cmd`, `--bitbucket-app-password-cmd`, `--mcp-http-token-cmd`.
    - Supports bearer command providers: `--jira-bearer-token-cmd`, `--confluence-bearer-token-cmd`, `--bitbucket-bearer-token-cmd`.
    - Supports bearer providers: `--jira-bearer-token`, `--confluence-bearer-token`, `--bitbucket-bearer-token`.
    - Supports Bitbucket repository targeting: `--bitbucket-workspace`, `--bitbucket-repo`, `--bitbucket-destination`.
    - Supports remote-live policy controls: `--remote-live-enabled true|false`, `--remote-live-services jira,bitbucket,confluence`.
- `ananke configure auth-interactive [--project PATH]`: prompt securely for adapter configuration; token/password fields are hidden input.
- `ananke configure auth-export [--project PATH] [--shell zsh|bash|sh|fish|pwsh|cmd|docker-env]`: print shell or container snippet to load `.ananke/secrets/adapters.env` into current process.
- `ananke configure auth-validate [--project PATH]`: validate required credentials for Jira/Confluence/Bitbucket adapters.

---

## ananke config

- `ananke config migrate [--apply] [--project PATH]`: analyze or apply safe config key migrations for `.ananke/config.toml`; refuses rewrites when unknown keys are present.

---

## ananke evidence

- `ananke evidence prune [--older-than 30d|12h|90m] [--apply] [--project PATH]`: analyze or prune old evidence run directories while skipping git-tracked evidence paths.

---

## ananke spec

- `ananke spec create --id ID --title TEXT [--body TEXT] [--acceptance TEXT ...] [--provider speckit|native]`: create requirement/spec/BMAD bundle.
- `ananke spec plan --feature-dir PATH [--provider speckit|native]`: generate implementation plan.
- `ananke spec tasks --feature-dir PATH [--provider speckit|native]`: generate task checklist.
- `ananke spec lock --feature-dir PATH`: write/update spec lock.
- `ananke spec validate --feature-dir PATH`: validate required artifacts and drift.
- `ananke spec diff --feature-dir PATH`: report lock drift.
- `ananke spec converge --id ID --title TEXT [--body TEXT] [--acceptance TEXT ...] [--provider speckit|native]`: run end-to-end spec pipeline.
- `ananke spec superpowers --id ID --title TEXT [--body TEXT] [--acceptance TEXT ...] [--provider speckit|native]`: converge pipeline via single high-agency command.
- `ananke spec map PRD.md [--project PATH] [--draft] [--require-tests] [--json] [-o FILE]`: map an approved PRD's requirements to features, acceptance ids (`AC-R1-1`) and tests. Exit 1 when the PRD isn't consistent (not approved, a requirement with no criterion, a repeated id, a criterion naming no requirement).
- `ananke spec compile PRD.md [--out DIR] [--api-contract FILE] [--calm FILE] [--draft] [--json]`: a BMAD bundle per requirement (behaviour tests and Gherkin, a model contract filled from an API contract, the CALM components it names) and `bmad-index.json` linking every file to the PRD revision. An inconsistent PRD is refused (exit 1).

---

## ananke bmad

- `ananke bmad compile --feature-dir PATH [--project PATH]`: compile BMAD contracts (behavior scenarios, model schemas, architecture contract) from a feature directory.
- `ananke bmad show --feature-dir PATH [--project PATH]`: display compiled BMAD contract contents.
- `ananke bmad trace --feature-dir PATH [--project PATH]`: show traceability matrix linking requirements to contracts to evidence.
- `ananke bmad verify --feature-dir PATH [--project PATH]`: verify contracts against declared architecture and spec lock.

---

## ananke graph

- `ananke graph build [--project PATH]`: build canonical code graph snapshot.
- `ananke graph query --text TEXT [--project PATH]`: query graph nodes by name/path.
- `ananke graph impact --changed-file PATH ... [--project PATH]`: compute impacted symbols.
- `ananke graph export --format json|markdown [--project PATH]`: export graph snapshot.
- `ananke graph diff --base REF [--head REF] [--project PATH] [--json] [-o FILE]`: the graph at two revisions and the relationships that changed, between components too. [Advanced insights](../guides/advanced-insights.md).
- `ananke graph whatif --change PATH|SYMBOL … [--depth N] [--both] [--rank] [--top 8] [--json] [-o FILE]`: what a change would reach, simulated; `--rank` adds the files it will most likely touch, from the graph and co-change history (key `ranked` in `--json`; the text report does not show it in 0.4.0). `--backtest N` measures it on the repository's history, with the co-change baseline and the ranked prediction beside the graph walk; `-o` writes the report.
- `ananke graph twin [--snapshot FILE]… [--openapi FILE|URL] [--json]`: one model per component with each fact observed, inferred or unknown, and stale reports flagged.
- `ananke graph observed --input FILE [--snapshot SNAP.json] [--json] [-o PATH]`: join observed spans to declared routes by deployment, environment and event time; each row resolved, ambiguous (with every candidate), unmatched, an observation gap or unresolved. Exit 2 on invalid input. [Observed topology](observed-topology.md).

---

## ananke arch

- `ananke arch init [--project PATH]`: initialize the CALM architecture file.
- `ananke arch validate [--project PATH]`: validate CALM structure and relationship references.
- `ananke arch diff [--project PATH]`: compare CALM components against graph-derived component roots.
- `ananke arch reconcile [--apply] [--project PATH]`: preview or apply missing graph components into CALM.
- `ananke arch render [--project PATH]`: generate Markdown and Mermaid architecture output with graph overlay status.
- `ananke arch decide DECISION.yaml [--project PATH] [--json] [-o FILE]`: an ADR whose options carry measured, labelled evidence, ranked by stated weights; status stays proposed.

---

## ananke policy

- `ananke policy explain [--stage verify] [--project PATH]`: evaluate configured policy rules for a stage and print rule-by-rule decisions.
- `ananke policy list [--project PATH] [--json]`: list all configured policy rules.
- `ananke policy check [--project PATH]`: run policy checks and report gate outcomes.
- `ananke policy install-pack PACK_NAME [--project PATH]`: install a named policy pack (e.g. `python-library`, `data-pipeline`) into `.ananke/policy/`.

---

## ananke hooks

- `ananke hooks install [--project PATH]`: install git hooks (pre-commit and pre-push) where git reads them: the common git folder's `hooks/` (also from a linked worktree), or a `core.hooksPath` the repository's own config sets; a global or system `core.hooksPath` is refused. A hook that was there is chained and put back on uninstall.
- `ananke hooks uninstall [--project PATH]`: remove installed git hooks.
- `ananke hooks status [--project PATH]`: show which hooks are installed and their hash.
- `ananke hooks run --stage pre-commit|pre-push [--project PATH]`: run a hook stage manually.

---

## ananke run

- `ananke run start --spec-id ID [--project PATH]`: start an autonomous run baseline.
- `ananke run status --run-id ID [--project PATH]`: get run state.
- `ananke run cancel --run-id ID [--project PATH]`: cancel run state.
- `ananke run replay --run-id ID [--project PATH]`: replay run to READY state.
- `ananke run approvals --run-id ID [--project PATH]`: list pending approval requests for a run.
- `ananke run approve --run-id ID --approval-id ID [--project PATH]`: grant an approval request.

---

## ananke backend

- `ananke backend list [--project PATH] [--json]`: list registered agent backends and their capabilities.
- `ananke backend doctor [--backend NAME] [--project PATH]`: check health and prerequisites for a backend.
- `ananke backend test --backend NAME [--spec-id ID] [--project PATH]`: run a quick capability test against a backend.

---

## ananke lifecycle

- `ananke lifecycle branch --type TYPE --ticket KEY --slug TEXT [--project PATH]`: generate policy branch name.
- `ananke lifecycle issue-transition --issue KEY --to STATE --idempotency-key KEY [--mode local|auto|remote-dry-run|remote-live] [--requirement ID] [--plan-digest DIGEST] [--project PATH]`: transition an issue once per operation. Exit 1 when the outcome is unknown.
- `ananke lifecycle pr-create --title TEXT --branch NAME --idempotency-key KEY [--mode local|auto|remote-dry-run|remote-live] [--requirement ID] [--plan-digest DIGEST] [--project PATH]`: create a PR once per operation. Exit 1 when the outcome is unknown or the create is ambiguous.
- `ananke lifecycle operations [--state intended|attempted|confirmed|failed|ambiguous] [--project PATH] [--json]`: the connector-operation journal. [Connector operations](lifecycle-operations.md).
- `ananke lifecycle reconcile [--key KEY]… [--mode local|auto|remote-dry-run|remote-live] [--resolve KEY=PR_ID]… [--not-created KEY]… [--project PATH] [--json]`: look operations left attempted or ambiguous up before anything is created again; `--resolve` / `--not-created` record a person's answer for an ambiguous operation (check the remote first). Exit 1 while an operation is still ambiguous.
- `ananke lifecycle worktrees [--project PATH]`: list isolated run worktree paths.
- `ananke lifecycle confluence-upsert --space SPACE --title TITLE --content FILE --idempotency-key KEY [--mode local|auto|remote-dry-run|remote-live] [--project PATH]`: upsert Confluence page.
- `ananke lifecycle telemetry [--project PATH]`: show remote adapter telemetry and circuit-breaker counters.
- `ananke lifecycle evidence [--service jira|confluence|bitbucket] [--status ...] [--severity info|warning|critical] [--limit N] [--since-hours N] [--format compact|json|csv] [--aggregate] [--trend hour|day] [--csv-path PATH] [--project PATH]`: inspect recent remote lifecycle evidence events.

---

## ananke plugin

- `ananke plugin list [--project PATH]`: discover installed entry-point plugins.

---

## ananke eval

The evaluation harness CLI.

- `ananke eval run [--suite TEXT] [--case TEXT] [--trace PATH] [--output TEXT] [--project PATH] [--json]`: run an evaluation suite against an agent trace or output. Exit 0 = PASS/WARN, 1 = BLOCK, 2 = not found.
- `ananke eval report --run RUN_ID [--format console|markdown|json|junit] [--project PATH]`: render evaluation report for a completed run.
- `ananke eval compare --baseline BASELINE_ID --run RUN_ID [--project PATH]`: compare a run against an approved baseline with regression analysis.

### ananke eval suite

- `ananke eval suite list [--project PATH] [--json]`: list eval suites found in `.ananke/evals/suites/`.
- `ananke eval suite validate --path SUITE_FILE`: validate an eval suite JSON file.

### ananke eval dataset

- `ananke eval dataset list [--project PATH] [--json]`: list datasets in `.ananke/evals/datasets/`.
- `ananke eval dataset validate --path DATASET_FILE`: validate a dataset YAML file.

### ananke eval baseline

- `ananke eval baseline create --run RUN_ID --id BASELINE_ID [--project PATH]`: promote a completed run to a named baseline.

### ananke eval trace

- `ananke eval trace show --path TRACE_FILE`: display a trace file in readable form.
- `ananke eval trace import --path TRACE_FILE [--run-id ID] [--project PATH]`: import a trace JSON into the evidence store.

### ananke eval adapter

- `ananke eval adapter list [--json]`: list available eval adapters and their availability status.
- `ananke eval adapter doctor [ADAPTER_ID] [--json]`: run health checks on eval adapters.

### ananke eval judge

- `ananke eval judge list`: list registered LLM judge providers.
- `ananke eval judge test [--provider local|azure|bedrock|anthropic|openai]`: run a connectivity test against a judge provider.

---

## ananke test

The unified quality test harness CLI.

- `ananke test run [--profile fast|standard|strict|verification|release] [--kinds KINDS] [--project PATH] [--json]`: run the quality suite for the given profile.
- `ananke test discover [--project PATH] [--json]`: discover all test files and categorise them by kind.
- `ananke test list [--project PATH] [--json]`: list all tests that would run for the active profile.
- `ananke test report --run RUN_ID [--format console|markdown|json|junit|sarif] [--project PATH]`: render a test run report.

### ananke test profile

- `ananke test profile list [--json]`: list all built-in test profiles and their included test kinds.
- `ananke test profile show PROFILE_NAME`: show the full configuration for a profile.

### ananke test adapter

- `ananke test adapter list [--json]`: list all registered test adapters.
- `ananke test adapter doctor [ADAPTER_ID] [--json]`: run health checks on test adapters.

### ananke test mutation

- `ananke test mutation run [--target PATH] [--project PATH]`: run mutation testing via mutmut.

### ananke test fuzz

- `ananke test fuzz run [--target PATH] [--project PATH]`: run fuzz testing via cargo-fuzz or equivalent.

### ananke test formal

- `ananke test formal run [--target PATH] [--project PATH]`: run formal verification via kani or equivalent.

---

## ananke registry

Full reference: [Registry Reference](registry.md). Every command accepts `--project PATH` and `--user`.

- `ananke registry init [--policy default|enterprise]`: create the registry and policy file.
- `ananke registry troves list [--json]` / `enable NAME [--kind K]… [--namespace NS]… [--include-flagged]` / `disable NAME` / `sync [--dry-run] [--json]`: installed troves (packages exposing an `ananke.troves` entry point, such as Dex Trove), switched on per project in `[troves.<name>]` and learned into the registry.
- `ananke registry providers list` / `discover [QUERY]` / `resolve REF [--lock FILE]` / `check-lock FILE`: capability sources through the [provider port](../guides/capability-sources.md).
- `ananke registry learn SOURCE [--kind --namespace --name --version X|auto --license --channel --allow-dynamic --allow-network --plugin --dry-run --force --interactive --json]`: discover a source (path, `python:`, `rust:`, `mcp:`, `mcp-stdio:`, `mcp-http:`, `git:`, archive, `framework:`, `dynamic:`) and register new immutable versions.
- `ananke registry register PATH`, `unregister REF [--purge]`, `inspect REF | --source SRC [--report FILE.html]`, `show REF`, `list [REF] [--versions]`, `search [QUERY] [--kind --runtime --trust --channel --capability --tag --license]`.
- `ananke registry diff A B`: capability/permission/schema/dependency diff with suggested SemVer.
- `ananke registry resolve REF [--runtime --mode --explain]`: policy-aware resolution with explanations.
- `ananke registry promote REF [--channel --trust --reviewed-by --run-tests --skip-gate]`, `yank`, `unyank`, `deprecate [--replacement]`, `quarantine`, `release-quarantine`, `alias set|list|remove`.
- `ananke registry activate|deactivate REF`, `translate REF --runtime RT`.
- `ananke registry lock [REFS…]`, `verify-lock [PATH]`, `publish PATH`, `link PATH`, `unlink REF`, `evidence`.
- `ananke registry verify`, `doctor`, `export`, `import`, `backup`, `restore`, `gc [--apply]`, `rebuild-index`, `snapshot`, `events`.
- `ananke registry report NAME`, `analytics build`, `duplicates`, `recommend CAPABILITY`, `watch [--once]`, `schema [NAME]`, `policy show|init`.
- `ananke registry docs build [--single-file]`, `docs dump -o FILE`, `serve [--host --port --token-env NAME]`.
- Signing: `key generate|trust|revoke|list`, `sign REF --key FILE`, `signatures REF`.
- Federation (pull-only): `remote list`, `remote search QUERY`, `remote pull REF [--no-deps --dry-run --allow-network]`.
- Search & insight: `search --semantic` (policy-gated), `analytics query [QUESTION]`, `watch --backend auto|native|poll`, `benchmark [--size --save-baseline --baseline]`.

## ananke app

The [app facade](app-facade.md) as JSON commands, for products such as Dev Guru. Every command takes `--workspace` and
`--protocol`, prints one JSON document, and reports errors as JSON on stderr (exit `75` if retrying may help, `2` if not).

- `ananke app capabilities`: protocol, version, operations and run kinds.
- `ananke app run KIND --key KEY [--params JSON] [--capability REF]… [--queue-only]`: prepare and submit an idempotent run.
- `ananke app status RUN`, `events RUN [--after N]`, `cancel RUN`, `artifacts RUN`, `read RUN NAME -o FILE`.
- `ananke app workflow-validate DRAFT`, `workflow-preview DRAFT`, `workflow-compile DRAFT`, `workflow-suggest DRAFT NODE PORT --candidate REF…`, `workflow-gaps DRAFT`, `workflow-proposal DRAFT --proposer WHO`: [workflow assembly](../guides/workflow-assembly.md). None of these runs anything.
- `ananke app workflow-run DRAFT --backend B --plan-hash H --key K [--approve STEP]… [--input NODE.PORT=VALUE]…`: run a previewed workflow through an agent backend.
- `ananke app code [--path P] [--kind K]… [--query Q] [--budget N] [--collapse none|file|directory] [--depth N]`, `source PATH [--start N] [--end N]`, `architecture`, `evidence`: read-only views of the code graph, source, declared architecture and runs.

## ananke connector

[Connectors](../guides/connectors.md): `list`, `run NAME SOURCE [-o FILE]`, `register [--project P] [--approve]`. Each runs in its own process; only output that passes its port's check is written.

## ananke triage

[Build triage](../guides/build-triage.md): `jenkins CONSOLE [--jenkinsfile F] [--changed PATH]… [--base REF] [--project P] [--json] [-o FILE]`. Exit 1 when a failure was found. `findings [--project P] [--changed PATH]… [--base REF] [--check-vulnerabilities] [--json] [-o FILE]`: what to fix first. `contracts [--project P] [--json] [-o FILE]`: API contract gaps and recommended tests. `infra [--project P]… [--log FILE] [--json] [-o FILE]`: infrastructure, its links and a safe check order. `api-tests SPEC [--out DIR] [--run URL] [--json]`: contract tests from OpenAPI, run only against this machine. `topology [--project P]… [--pin] [--home DIR] [--json]`: several repositories as one system. `api-contract [--project P] [--spec FILE]… [--name N] [--out DIR] [--json] [--fail-on high|medium|low]`: auth, request and response shapes per operation, cited to source, as a BMAD model contract, with findings. `findings … --rerun GATE…`: run the named gates now and compare. `test-gaps [--coverage F] [--junit F] [--base REF] [--write FILE]`: tests to write from missing branches, failures and changed contracts. `notebooks [--notebook F]…`: reproducibility of each notebook. `drift [--snapshot F]… [--openapi F|URL] [--fail-on-drift]`: repository against what's running. `patch FILE [--base REF] [--run-tests] [--approve DIGEST --branch NAME]`: the review-to-fix loop in a throwaway worktree. `mesh [--project P]…`: HTTP, topics and datasets across repositories. `incident CONSOLE [--project P] [--last-good REF] [--commit REF] [--service-logs F]`: from a failed build to its cause. See [Advanced insights](../guides/advanced-insights.md).

## ananke cve

- `ananke cve import EXPORT [--db FILE]`: load an OSV export (`<Ecosystem>/all.zip` or a folder of OSV JSON) into a local database. With `ANANKE_OSV_DB` set, `--check-vulnerabilities` answers offline.
- `ananke cve status [--db FILE]`: what the local database holds and when it was imported.

## ananke tensegrity

The optional SAMYA and Dhrithi integration (`pip install "ananke-plexus[tensegrity]"`, or `[samya]` / `[dhrithi]`). A command that needs a missing package exits 2 with `EXTRA_NOT_INSTALLED` and the install command. Full reference: [Tensegrity commands and records](tensegrity.md); walk-through: [Using SAMYA and Dhrithi](../guides/samya-dhrithi.md).

- `ananke tensegrity doctor [--json] [--import-check/--no-import-check] [--strict]`: each package's install state, version, range, files digest and whether `ANANKE_TENSEGRITY_DISABLE` turns it off; `--strict` exits 2 unless both are usable.
- `ananke tensegrity import-decisions --events FILE --run-id RUN [--bundle FILE] [--tenant T] [--deployment-id D] [--trace-id T] [--complete/--incomplete] [--project PATH] [--json]`: import Dhrithi decision events into a Plexus trace, keeping each event's identity; exit 1 on a conflict or a refused event. Needs dhrithi.
- `ananke tensegrity forecast --model FILE --scenario FILE [--store/--no-store] [--project PATH] [--json]`: a SAMYA capacity forecast (simulated; never gates). Needs samya.
- `ananke tensegrity record --release-id R --deployment-id D --requirement-id REQ --requirements FILE --receipt FILE [--decision FILE]… [--model FILE --scenario FILE] [--trace FILE] [--case FILE] [--candidate-events FILE] [--spec-hash H] [--run-id ID] [--advisory NAME=DECIMAL]… [--project PATH] [--json]`: record authority, feasibility and outcome as three verdicts and the gate; exit 1 when the gate is BLOCK. Needs dhrithi; uses samya when installed.
- `ananke tensegrity verify [TARGET] [--decision FILE [--run-id ID]] [--project PATH] [--json]`: verify a record offline (record seal, Dhrithi manifest, SAMYA seal); with `--decision`, every record of the event's bundle digest and deployment, worst status wins; exit 1 unless `verified`. Needs dhrithi.
- `ananke tensegrity replay --case FILE --baseline-trace FILE --fixed-trace FILE [--baseline-events FILE] [--fixed-events FILE] [--model FILE --baseline-scenario FILE --fixed-scenario FILE] [--project PATH] [--json]`: grade two builds on one case input and keep both results. Needs dhrithi; uses samya for the forecasts.
- `ananke tensegrity crosswalk [--check] [--path FILE] [--repo-root DIR] [--json]`: who owns each integration decision and how far its evidence goes; `--check` exits 1 on findings. [Traceability](tensegrity-traceability.md).

## ananke learning

[Learning candidates](../guides/learning-candidates.md): reusable lessons that need evaluation and review. `draft --base REF [--run RUN]… [-o FILE]` drafts one from a session; `overlap LESSON [--json]` checks Dex Trove for similar items.

- `ananke learning capture NAME --description TEXT --body FILE --case ID:positive|regression:COMMAND… [--run ID]… [--public]`
- `ananke learning evaluate NAME --allow-commands`
- `ananke learning review NAME --approve|--reject --reviewer NAME --reason TEXT`
- `ananke learning promote NAME --to SOURCE --approved-by NAME`
- `ananke learning list`

## ananke skill / ananke agent

- `ananke skill|agent list [--versions]`, `show REF`, `search [QUERY]`, `register PATH`, `resolve REF [--explain]`, `versions REF`, `activate REF`.
- `ananke agent search [--skill S] [--runtime R] [--capability C]`: agents that compose a skill or provide a capability.

## ananke sync

- `ananke sync [--lock PATH --update --runtime --mode --activate --release --dry-run]`: resolve `[tool.ananke.agent]` / `[tool.ananke.skills]` (and APM-installed requirements) and write `ananke.lock`.

## apm

- `apm list [--project PATH] [--json]`: list installed and active local skills.
- `apm install --source PATH [--project PATH]`: install local skill package with manifest and lock update (legacy).
- `apm install REF [--activate --allow-prerelease --runtime]`: resolve from the registry and install the dependency graph.
- `apm search QUERY`, `apm lock [--update]`, `apm upgrade [--dry-run]`, `apm link PATH`, `apm unlink REF`, `apm publish PATH`.
- `apm activate REF | --name NAME [--project PATH]`: activate a registry version, or an installed skill by directory name (legacy).
- `apm deactivate --name NAME [--project PATH]`: deactivate a skill.
- `apm info [REF] [--project PATH]`: registry details for `REF`; without `REF`, print apm.lock details.
- `apm verify [--project PATH]`: verify lockfile structure.
- `apm resolve --ref VALUE [--project PATH]`: resolve skill path or installed reference.
- `apm audit --manifest PATH`: audit manifest permissions.
- `apm sandbox-check --manifest PATH [--shell CMD] [--network HOST] [--write PATH]`: evaluate permission decisions.
- `apm import-copilot --source PATH [--project PATH]`: import Copilot SKILL.md assets as APM skills.
- `apm bundle list --bundle PATH`: inspect members of an exported APM bundle archive.
- `apm bundle export --name INSTALLED_NAME ... [--output PATH] [--project PATH]`: export installed skills into a bundle archive.
- `apm bundle install --bundle PATH [--project PATH]`: install all members from a bundle archive.

---

## Make targets

- `make install`: `uv sync --all-extras`.
- `make lint`: run Ruff checks.
- `make format`: run Ruff formatter.
- `make typecheck`: run mypy.
- `make test`: run pytest.
- `make verify`: lint + typecheck + tests.
- `make build`: `uv build`.
- `make docs-build`: build static MkDocs site into `site/`.
- `make docs-serve`: run local MkDocs preview server.
- `make publish-testpypi`: publish to TestPyPI via `uv publish`.
- `make publish-pypi`: publish to PyPI via `uv publish`.

---

## Docs Hosting

GitHub Pages deploy workflow: `.github/workflows/docs.yml` — uses uv, copies `assets/` into `docs/`, then runs `mkdocs gh-deploy --force`.

## Process

- `ananke process extract DOCUMENT [--bpmn FILE]`: the process a Markdown document states. Exit 1 if it doesn't hold together.
- `ananke process check FILE [--against DOCUMENT]`: check BPMN XML, and that it still says what a document says.

See [Business processes](../guides/business-processes.md).

## Context

- `ananke context map [--budget N] [--refresh] [--json]`: a small picture of the repository, rebuilt only when its sources change.
- `ananke context status`: which of Serena, repomix and Graphify are ready, and how to get the others. `--guard` instead: is the guard switched on here, by which source (graph, settings, enable state), and which user-level and project-level hooks run it, then the guard calls the board counted with the time-outs (allowed) and their share; changes nothing ([switched on](graph-first.md#31-the-guard)).
- `ananke context outline PATH [--signatures] [--rev REV] [--against B] [--json]`: what's in a file, without reading it. A Python file holding merge conflict markers gives each side's symbols with the regions they enclose; `--rev` reads the file at a commit (`HEAD`, `MERGE_HEAD`, a branch, tag or id), read-only; `--against B` splits the symbols into only at `--rev` (or the working tree), only at B, and in both.
- `--rev REV` on `callers`, `literal`, `constant`, `table`, `attribute`, `handlers`, `fileops` and `tests` too: the answer from that commit's tree (read from git's object store; nothing checked out or written), its first line `at REV (commit), not the working tree`. `callers` and `symbol` also take `--against B`. A REV that is not a plain commit-ish exits 2 (`INVALID_REQUEST`); an unknown one exits 2 (`NOT_FOUND`).
- `ananke context symbol NAME [--path FILE] [--part N | --from LINE] [--rev REV] [--against B] [--json]`: one function, method or class with its source (per side in a file with conflict markers; at a commit with `--rev`). A definition over 400 lines is cut, and the last line prints the command for the next 400 (`--from` a line of the file, or `--part` 2, 3, …). For an attribute (`self.attr`, `mod.attr`): where it is written, cleared, read and called.
- `ananke context callers NAME [--path FILE] [--outside PATH] [--json]`: what calls or inherits from a symbol, uses by import or through the module object, and text matches the graph couldn't resolve. With `--path` of a file that only uses NAME: the import and the uses there. A name from outside the project (`json.loads`, `loads`) or a module: its import lines, calls and other uses, resolved by import binding, marked "defined outside this project". A Python builtin (`open`, `exec`, `eval`, `compile`, `__import__`, `getattr`, `setattr`, `print`, `input`, ...; also written `builtins.open`, and `io.open`, the same function): the first lines say it is a Python builtin and give the counts, then its calls, other uses (passed as a value, or assigned to another name: calls through that name are not followed) and import lines (`from builtins import open`). A bare `open(...)` counts where Python's scope rules give the builtin, decided per scope: no def, class, import, assignment, parameter, loop or `with` target, except name or match capture of that name in the scope, an enclosing function or the module (`global` and `nonlocal` followed; a class body's names are not seen from its methods). The bare uses bound to something else are listed with what binds them, not counted; a module with a star import leaves its bare uses not decided, and the answer says `N sites not decided:` with each one, never `0 callers`. When project definitions share the name (a method `open`, say), their callers follow under `project definitions named open:`, so neither hides the other. Works with `--path`, `--outside`, `--rev`, `--against` and `--json` (`builtin`, `source_uses`, `shadowed`, `undecided`, `files`, and `project` for the definitions' counts). `--outside PATH` leaves out the uses in that file or folder and says so. `--args` lists every call with its arguments as written (one row each, by the callee's last name). `--with KW[=VALUE]` keeps only the calls passing that keyword (or that literal value, by keyword or by position from the one definition); the first line counts the calls filtered out and those it cannot tell (`**kwargs`, `*args`, a value that is not a literal); exit 1 when none passes it. Use rows from a file with conflict markers end with `[ours]`, `[theirs]` or `[outside the conflict]`. `callers .NAME` (a leading dot): every use of that attribute or method on any object, grouped by file with a count line (as `attribute .NAME`). `callers PATH.py`: the lines that import that module file in every form (`import helper`, `from helper import x`, `from tests import helper`, `from . import helper`) and the uses through them.
- `ananke context ask QUESTION [--seed FILE|SYMBOL]... [--budget N] [--json]`: the code a question is about, within a token budget; ranked by BM25 over names, docstrings, paths, bodies and facts, then from the best candidates and the seeds through the graph; cached per snapshot. Exit 1 when nothing matches.
- `ananke context map [--rank] [--seed FILE|SYMBOL]...`: with `--rank`, files and symbols ordered by importance (from the seeds, else global), Rust crates listed.
- `ananke context eval CASES.json [--budget N] [--by-class] [--gate RECALL] [--gate-class CLASS=RECALL]...`: recall and tokens on a list of questions, against reading every matching file; `--by-class` adds `by_class`; exit 1 when recall (or a named class) is below its gate (`GATE_FAILED` on stderr).
- `ananke context literal TEXT [--path P] [--exact|--prefix] [--json]`: code that raises, compares, passes or registers a string, with its role; then text mentions. Exit 1 when nothing is found.
- `ananke context tests --mentions TEXT [--path P]`: test files and functions whose source holds a name, a word or a path, as a name, attribute, string or parametrised id.
- `ananke context doc PAGE [--all-classes] [--since REV] [--rev REV] [--budget N] [--json]`, `ananke context doc FOLDER --all`: the code names, options, signatures and stated values a Markdown page writes, against the code: lists the names not found, the signatures and values that differ and the unknown options, and counts the rest (found elsewhere, in no source, cannot tell), which `--all-classes` lists. Nothing about the prose. Exit 1 when there is no such page.
- `ananke context constant NAME --full [--budget N] [--from ROW]`: its whole value as written, whole rows within the budget, with the command for the rest. `--key K`: one entry, or one row of a table by its first element.
- `ananke context constant NAME [--path P] [--candidates] [--json]`: where an upper-case module name is defined, what it holds, its members and who uses it; `--candidates` adds strings of the members' shape in the same package that it lacks. Exit 1 when there is no such constant.
- `ananke context table NAME [--writes|--reads] [--verb VERB] [--column COLUMN] [--limit N] [--json]`: code that writes and reads a SQL table, with the SQL as evidence (writers and readers alternate; `--writes` or `--reads` shows one kind; `--verb` and `--column` keep the statements of that verb naming that column, from the evidence kept, and mark a cut one "cannot tell"; `--limit N` shows up to N rows, 1 to 1000, instead of 20). Exit 1 when there is no such table or none of the kind asked.
- `ananke context attribute NAME [--class C] [--path FILE] [--json]`: where an attribute gets its value: each assignment (class body, dataclass field, `__init__`, other methods, `setattr`, other receivers; module level with `--path`) with the value as written, the default when there is exactly one, then its reads inside and outside the class. A name assigned in several classes is listed with how to narrow. Python only. Exit 1 when nothing assigns it.
- `ananke context handlers EXC [--path FILE] [--broad] [--json]`: every `except` clause that catches the exception (alone, in a tuple, or a superclass or subclass, said), with its symbol and what it does: re-raises, raises OTHER('reason'), returns, continues/breaks, logs and goes on, swallows. Bare `except:` and `except Exception` are counted, listed with `--broad`. Exit 1 when no clause names it.
- `ananke context fileops [PATH] [--kind K]... [--writes] [--rev REV] [--json]`: every call in PATH (a file or folder; everything without it) of the closed table of file-system callables below, grouped by kind, each row with its symbol and the callee as written. Functions are resolved by import binding (`from os import unlink as drop` then `drop(p)` counts), the builtin `open` by the scope rule of `callers open`. Method forms are matched by name on any receiver that is not an imported name, marked `method, by name`: receiver types are not checked (`webbrowser.open(u)` is a function of an imported module, not a method form, and is left out). `.replace` and `.rename` count only with exactly one positional argument, the path forms (`str.replace` takes two). `--kind` takes `open`, `remove`, `rename`, `mode`, `truncate` (repeat). `--writes` leaves out opens whose mode proves them read-only: a literal mode without `w`, `a`, `x` or `+`, or no mode at all (the default is read-only), or `os.open` flags that are only `os.O_*` names without a write flag; a mode that is not a literal counts as a write and is marked `mode not literal`. Calls that cannot be decided (a bare name of the table in a module with a star import) and files that do not parse are counted on a `N sites not decided:` line and shown. `--json`: `counts`, `sites` (`path`, `line`, `symbol`, `kind`, `callable`, `written`, `write`, `mode`, `note`), `not_decided`, `undecided`, `read_opens_left_out`. Python files only. Exit 1 when no call is found.

  <!-- fileops-table -->
  | kind | functions (by import binding) | methods (by name, any receiver) |
  |---|---|---|
  | `open` | `builtins.open` `io.open` `os.open` `os.fdopen` `os.mkdir` `os.makedirs` `os.mkfifo` `os.mknod` `tempfile.mkstemp` `tempfile.mkdtemp` `tempfile.mktemp` `tempfile.NamedTemporaryFile` `tempfile.TemporaryFile` `tempfile.SpooledTemporaryFile` `tempfile.TemporaryDirectory` `sqlite3.connect` `gzip.open` `bz2.open` `lzma.open` `tarfile.open` `zipfile.ZipFile` | `.open` `.touch` `.write_text` `.write_bytes` `.mkdir` |
  | `remove` | `os.unlink` `os.remove` `os.rmdir` `os.removedirs` `shutil.rmtree` | `.unlink` `.rmdir` |
  | `rename` | `os.rename` `os.renames` `os.replace` `os.link` `os.symlink` `shutil.move` `shutil.copy` `shutil.copy2` `shutil.copyfile` `shutil.copytree` | `.rename` `.replace` `.symlink_to` `.hardlink_to` |
  | `mode` | `os.chmod` `os.fchmod` `os.lchmod` `os.chown` `os.fchown` `os.lchown` `os.utime` `shutil.chown` `shutil.copymode` `shutil.copystat` | `.chmod` `.lchmod` |
  | `truncate` | `os.truncate` `os.ftruncate` | `.truncate` |
  <!-- fileops-table -->

- `ananke context config KEY [--json]`: code that reads a setting or environment variable, then what calls it. Exit 1 when nothing reads it.
- `ananke context tests NAME|FILE [--path FILE] [--depth 2] [--json]`: tests and fixtures that reach a symbol, file or constant, nearest first: direct calls, then through one fixture (by parameter name or autouse) or one helper, with the fixtures in force. `--path` picks the definition in that file; an ambiguous name is said with its candidates. Exit 1 when no test reaches it.
- `ananke context changed --base A [--head B] [--only NAME|FILE] [--budget N] [--tests-to-run] [--json]`: a change between two commits (B: the working tree when left out) read through the graph, in place of its text diff: per definition its signature before and after, the callers and those that no longer fit, what it does now and no longer does, new refusals with the writes that may come before them, readers of what it changed, tests that reach it, and lists that name it. `--only` gives one definition or file with longer lists; `--budget` (default 2500, 300 to 50000 tokens) bounds the answer, and what is cut is counted; `--tests-to-run` prints only the test files the change reaches. Python files; the others are named as "cannot tell". Read-only: nothing is checked out. Exit 1 when no file differs or `--only` names nothing that changed.
- `ananke context export --rev REV --to FOLDER [--json]`: the clean tree of one commit, as `git archive` writes it, in a new or empty folder outside the work tree, with a marker (`.ananke-export.json`) naming the repository and the commit; the guard then names the graph command with `--rev` for reads and searches there. The repository is only read. Exit 2 when the folder cannot be used.
- `ananke context miss QUESTION [--ran CMD] [--wanted TEXT] [--fallback CMD] [--target FILE|NAME] [--expect NAME]...`: record that the graph could not answer; in a hooked session the guard then unlocks the target (or the last refused action). Exit 2 when the question is empty or over 400 characters.
- `ananke context misses [--since YYYY-MM-DD] [--json]`: the recorded misses; with `--unrecorded`, the refusals an agent worked around with a plain read, search or diff of the same target and no miss. `ananke context misses export OUT.json [--labelled-only]`: write them as eval cases (`{"question", "expect", "class": "miss"}`).
- `ananke context usage [--by session|agent|worktree|day] [--agent NAME] [--since YYYY-MM-DD] [--json]`: graph calls, whole and ranged reads, code-name and text searches, text diffs of code, reads and searches in marked exports, edits, misses, refusals worked around, hook failures, guard time-outs (allowed) and the graph share, per group (`--by agent`: one line per agent, for a hand-back), then a `total:` line with the time-outs' share of the guard calls.
- `ananke context cache status`: where the shared graph cache is (`<git-common-dir>/ananke/cache/v1/`), its mode (`shared` or `fallback`, with the reason), fragments and size, as JSON. `ananke context cache prune [--older-than 30d]`: drop fragments not used for that long. `ananke context cache clear`: remove the repository's shared cache.
- `ananke context refs NAME [--path FILE] [--json]`: where a symbol is used, resolved by type with Jedi (`pip install 'ananke-plexus[typed]'`), else from the graph's call edges.
- `ananke context replace NAME --with FILE [--path FILE] [--write]`: replace a whole definition, re-indented; a dry run that prints the diff until `--write`.
- `ananke context insert --with FILE --after|--before NAME [--write]`: insert source next to a symbol at its indentation.
- `ananke context rename OLD NEW [--path FILE] [--write]`: rename at the definition and every reference, in name tokens only; refused when the graph can't resolve every use.
- `ananke context observe CASES.json [--budgets 500,1000,2000,4000] [--record] [--history FILE]`: recall and cost at several budgets, the knee, and regressions since the last recorded run.
- `ananke context enable [--client NAME] [--local] [--session-map] [--dry-run] [--hooks] [--tool-server] [--git-hooks] [--enforce] [--user] [--project-hooks]`: make a project use these by default, and switch the guard on here (every run but a dry run records the enable state). `--local` keeps it out of commits. Clients are `claude-code`, `codex`, `copilot`, `kiro`, `cursor`, `amazon-q` or `all`. Without `--client`, it detects them. `--hooks`: the `ananke-guard` hook in each assistant that offers hooks; `--tool-server`: an `ananke` tool-server entry; `--git-hooks`: pre-commit and pre-push claim checks; `--enforce`: all three and instructions that name the read rule; `--user`: the assistants' user-level files instead of the project's (with `--hooks`, `--tool-server` or `--enforce` only). With `--hooks`, no project hook is written when the assistant's user-level hook file already runs `ananke-guard` for the same tools; `--project-hooks` writes one anyway.
- `ananke context disable [--dry-run] [--user]`: remove exactly what `enable` added, for every assistant, including hooks, tool-server entries and claim-check git hooks; `--user` also takes Ananke's entries out of the user-level files.
- `ananke context pack --include GLOB [--no-compress] [--output FILE]`: pack chosen files with repomix.
- `ananke context benchmark`: what a first look costs here.

See [Saving tokens](../guides/saving-tokens.md) and [Graph-first reading and parallel work](graph-first.md).

## Work

Plan parallel tasks, claim the files each one changes, and check a branch against its claim. See
[Parallel agents](../guides/parallel-agents.md).

- `ananke work plan TASKS.json|yaml [--top 8] [--depth 1] [--w-hist W] [--write] [--json]`: each task's likely edits (graph reach and co-change history), conflicts, waves that can run side by side, and chains. `--w-hist` weighs history (default: a stored backtest's best weight, else 1.0). `--write` stores the plan on the board. Exit 1 when two tasks' declared edits conflict.
- `ananke work claim TASK (--files P... | --from-plan) [--add P...] [--worktree PATH] [--lease 4h]`: claim files for a task, all or nothing, and bind it to a worktree (one live task per worktree). Exit 1 when a file is held by another task.
- `ananke work release TASK [--files P...]`: free a task's claims, or some of them.
- `ananke work list [--json]`: tasks, worktrees, claimed files, lease ends and watches.
- `ananke work check [TASK] [--staged | --base REF] [--json]`: compare the real change (staged files, `REF...HEAD` plus uncommitted, or by default every uncommitted change) with the task's claim. Exit 1 when a changed file is outside it. In a worktree without a task: exit 1 when a changed file is held by another task's live claim, otherwise `no claim for this worktree; none of the N staged files is claimed by another task` (or `no claim for this worktree` without a board) and exit 0. A board that cannot be read: exit 2 (`BOARD_UNREADABLE`). JSON `outside` entries of held files carry `until`.
- `ananke work handover TASK --to WORKTREE`: move a task and its claims to another worktree in one step.

`ananke work release --all` is not built in 0.4.0.

## ananke-guard

- `ananke-guard CLIENT < hook.json`: the hook `context enable --hooks` installs. `CLIENT` is `claude-code`, `codex`, `copilot`, `kiro` or `cursor`. Reads the client's pre-tool hook JSON on stdin, decides (the read rule, code-name searches, edits outside a claim; a miss unlocks), and answers in the client's own form. Standard library only; fails open. See [the guard](graph-first.md#31-the-guard).
