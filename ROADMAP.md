# Roadmap

What's planned for [Ananke Plexus](https://pypi.org/project/ananke-plexus/). Release notes for each version are in
[CHANGELOG.md](CHANGELOG.md). Plans change; this says what's intended, and nothing here is promised until it's released.

## Now: what Dev Guru needs

Dev Guru is the current priority, and Ananke does the computing for it. This table shipped in 0.3.20; Dev Guru's views of it are next.

| Feature | What it does |
| --- | --- |
| **Connected code graph** | Resolves imports across folders, including relative imports and subfolder source roots. Reads JavaScript and TypeScript |
| **Data model** | Finds tables, fields and keys from ORMs and SQL, and which code reads or writes them |
| **API pathways** | Finds routes and HTTP clients, and links a frontend call to the route it reaches |
| **End-to-end flows** | Traces from an entry point through handlers and services to data stores |
| **Inferred architecture** | Produces a CALM model from the repository, without overwriting a declared one |
| **Quality and coverage** | Complexity, size and hotspots, plus existing coverage reports |
| **Dependencies and CVEs** | Lists Python and npm packages, and checks them against OSV when asked |

All of it is one analysis (`ananke app run repo.analyze`), described in
[Repo intelligence](docs/reference/repo-intelligence.md).

**Notebook folders**: `%%writefile` cells are read as files, and `repo.analyze` explains each notebook and how they connect.

**Saving tokens**: `ananke context` gives a small map, `outline`, `symbol` and `callers` from Ananke's own graph, all current with every edit, and `enable` makes a project use them by default in Claude Code, Codex, Copilot, Kiro, Cursor and Amazon Q.

## Shipped in 0.3.47: SAMYA and Dhrithi

The optional `samya` and `dhrithi` extras (`pip install "ananke-plexus[tensegrity]"`) record a release with three
separate verdicts: authority, feasibility and delivered outcome. Records are sealed and verified offline, and a fix
can be replayed on one case input. The release also adds an observed-topology join (`ananke graph observed`) and a
connector-operation journal (`ananke lifecycle operations`, `reconcile`), which need neither package. See
[Using SAMYA and Dhrithi](docs/guides/samya-dhrithi.md).

Recorded as `specified` in the crosswalk (`ananke tensegrity crosswalk`) and not built yet:

- Looking a pull request up on live Bitbucket before creating it again (today an unknown outcome stays `ambiguous`
  until `lifecycle reconcile --resolve` or `--not-created`).
- Projecting the code graph into a SAMYA capacity model, and indexing observed topology in SQLite or DuckDB.
- SLO burn rates as a release check.
- Binding a registry capability's permissions to a Dhrithi contract revision, and linking a reviewed regression case
  to a learning candidate.
- Enforcing compiled obligations at a runtime adapter (only the schema exists), ranking refactoring seams from the
  graph, and carrying a feasible proposal through observed recovery and restore. These belong to other owners.

## Next

- Closing the gaps with a language server, so you don't need Serena for them: references that follow types rather than names, more languages than Python, JavaScript and TypeScript, and diagnostics.
- Editing by symbol: rename, replace a body, insert before or after. Today, assistants edit with their own tools.
- A Dex Trove connector for optional tools such as Serena, so it can be added with a pinned version and its ping off.
- A real agent backend tested end to end for workflow runs, which are tested only with the fake backend today.
- Enforcing permissions on real agents, rather than only checking what they declare.
- Running tool capabilities in a sandbox. Today, only instruction capabilities run.
- Retries and parallel steps in workflow runs.

## Performance

- Faster registry learning. Learning all of Dex Trove (1707 items) takes about four minutes on a CI runner.

## Later

Capability families, each with a Dex skill once its operation exists:

- Code review findings, normalised quality and CVE findings, and API contract intelligence.
- API test generation, BDD and TDD strategy selection.
- Repository documentation from the graph, context retrieval with token budgets, and session learning.
- Multi-repository topology, PR and release evidence, browser debugging, infrastructure and Docker analysis.
- Connectors that need real external systems: Jenkins, Kibana, Copilot analytics and SAS modernisation.
