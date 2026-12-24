---
title: Code graph
description: What Ananke's code graph holds across Python, notebooks, JavaScript, TypeScript and data files, how imports become links between files, how it stays stable, and how products read it within a node budget.
---

# Code graph

`ananke graph build` reads your Python, notebooks, JavaScript and TypeScript and records what's in them and how they
connect. It reads source as text and never runs any of it.

```mermaid
flowchart LR
  P[Python files] --> B[graph build]
  N[Notebooks] --> B
  J[JavaScript and TypeScript] --> B
  B --> G[Graph snapshot]
  G --> I[graph impact]
  G --> V[ananke app code]
  V --> F[Filter]
  F --> C[Collapse]
  C --> L[Budget]
```

## What's in it

| Node | Id | Notes |
| --- | --- | --- |
| File or notebook | `file:<path>` | notebooks add `notebook: true` and their cell counts; JavaScript and TypeScript files add `language` |
| Function, class, method | `function:<path>:<name>`, `class:<path>:<name>`, `method:<path>:<Class>.<name>` | line range, one-line doc and signature |
| Data file | `data:<path>` | `exists` says whether the file is in the repository now |

| Edge | Meaning | Origin |
| --- | --- | --- |
| `owns`, `imports` | a file defines a symbol or imports a module | extracted, or `ambiguous` for an import two files could satisfy |
| `calls`, `inherits` | resolved through the file's own definitions, imports and re-exports | inferred |
| `reads`, `writes` | a call names a data file with a literal path | inferred |

Every edge records where it came from. `pkg/core.py:12` is a line in a file, and `nb/study.ipynb#cell=3:2` is line 2 of
the notebook's third cell, counting markdown cells.

Adding a notebook, script or data file never changes the id of an existing Python symbol.

## How imports become links

An import edge's `target` is always the name the source used, such as `module:app.db`, `module:..services.orders` or
`module:react`. When that name means a file in this repository, `resolved_target` holds `file:<path>`.

**Python.** A module's name depends on its source root, and a repository can have several, so roots are worked out from
the code: the folder above a top-level package (`backend` for `backend/app/__init__.py`), `src`, and any folder with a
`pyproject.toml`, `setup.py` or `setup.cfg`. A file's `source_root` metadata names its root. An import is looked for:

1. In the importing file's own root, then the folders above it. This is how two demos in one repository can each have
   their own `agents` package.
2. In one other root that holds that package, or is declared or named `src`.
3. For a dotted name, in one other folder, even with no `__init__.py`.

Relative imports are worked out from the file's folder, and one that climbs out of the repository stays unresolved.
`from pkg import module` links to the module, and `from pkg import name` links to the package.

**JavaScript and TypeScript.** Relative paths try the exact file, then extensions, then `/index`, and `./x.js` may mean
`x.ts`. `paths` and `baseUrl` come from the nearest `tsconfig.json`, `jsconfig.json` or `tsconfig.*.json`, following
`extends` inside the repository. Anything else is a package, kept as `module:<package>`.

**What can still be wrong:**

- Two files that fit equally well aren't guessed between. The edge has origin `ambiguous`, no `resolved_target`, and no
  calls resolved through it.
- A standard library name only resolves to a local file when a real package shadows it. A sibling module named like a
  third-party package can still be taken for that package when its folder has no `__init__.py`.
- Bundler aliases set only in a build config (such as `vite.config.ts`), workspace packages found through
  `package.json`, and Vue, Svelte or Astro files aren't read.
- Dynamic dispatch isn't followed. A TypeScript call through a field works when the field's class is declared, as in
  `constructor(private api: ApiService)` and `this.api.send()`.

## Notebooks

Code cells are read in order as one module, so a function in one cell can be called from another. Top-level calls
belong to the notebook file.

| Cell contains | What happens |
| --- | --- |
| Line magics and shell lines (`%matplotlib`, `!pip`) | ignored; the rest of the cell is read |
| `%%time`, `%%timeit`, `%%capture`, `%%prun` | the body is read as Python |
| Top-level `await` | read as Python |
| Any other cell magic (`%%bash`, `%%writefile`) | left out, listed in `unparsed_cells` and counted in `cell_magics` |
| Python that doesn't parse | left out, listed in `unparsed_cells` |

A notebook that can't be read at all, or an old-format one, gets `parse_error: true`, and the build continues. A notebook
in another language is listed with its `language` and not parsed.

## JavaScript and TypeScript

`.js`, `.jsx`, `.ts`, `.tsx`, `.mjs` and `.cjs` files are read without Node. Comments and strings can't create edges, and
line numbers hold.

| Read | How |
| --- | --- |
| Functions | declarations, and top-level `const` arrow or function values, including `memo(() => …)` |
| Classes and methods | top-level classes, their methods and arrow-function properties |
| Imports | ES imports, re-exports, `require` and `import()` with a literal path |
| Calls | names resolved through imports and the file's own definitions, `this.method()`, and CommonJS exports |

Top-level calls belong to the file, because that's where these files wire things together.

**What's left out:** `.d.ts` files, minified files, anything over 2 MB, and the folders `node_modules`, `dist`, `build`,
`out`, `vendor`, `vendored`, `third_party`, `bower_components` and `coverage`. A file that can't be read gets
`parse_error: true`, and the build continues.

The 2 MB limit applies to Python too. A Python file over it, or one nested too deeply to parse, is listed with
`parse_error: true`.

## Data edges

Reads and writes are recognised from common calls such as `pd.read_csv("x.csv")`, `df.to_parquet("y.parquet")`,
`open("z.json", "w")` and `Path("z.json").read_text()`.

**What isn't included:**

- Computed paths (`pd.read_csv(name)`, f-strings), because a graph can only state what the source states.
- URLs, absolute paths and paths outside the repository.
- Files without a recognised data suffix.

A relative path is tried from the notebook's folder first in a notebook, and from the repository root first in a module.
If the file doesn't exist either way, the node has `exists: false` and the first choice is its path.

## Facts beside the graph

Since 0.4.0 each Python file also yields **facts**: the strings it raises, compares, passes as a reason or event
type, or registers; its module-level upper-case constants with their members and values; the settings and
environment variables it reads; the SQL tables its strings read and write; and registrations by decorator or dict
table. They answer `ananke context literal`, `constant`, `table`, `config` and `tests` (see
[Saving tokens](saving-tokens.md#strings-lists-tables-settings-and-tests)) and feed `ask`'s ranking. In 0.4.0 they are
kept per file beside the graph, not as nodes and edges in it, so `callers`, `map` and `impact` don't see them.
JavaScript, TypeScript, Rust and notebooks have no facts yet. The roles, symbols and limits are in the
[reference](../reference/graph-first.md#11-shared-content-keyed-graph-cache-b).

## Shared across worktrees

Every worktree of a repository shares one cache of parsed files, in the repository's common git folder
(`<git-common-dir>/ananke/cache/v1/`). Each file's entry is keyed by its content (the git blob hash), the
extractors' version and its path, so an uncommitted edit gets its own entry, two worktrees on different branches
share every file they have in common, and a rebuild parses only what changed. The resolved graph is still per
worktree (`.ananke/context/graph.json`), and `.ananke/context/build.json` says what the last build did:

<!-- example: graph-first/cache.sh -->
```sh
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
```

<!-- console: graph-first -->
````console
$ sh cache.sh
+ ananke context outline larder/pricing.py
larder/pricing.py (about 168 tokens to read)
6-14 function apply_markdown
17-19 function price_order
mode shared | files 16 | parsed 16 | loaded 0 | written 16
+ ananke context outline larder/pricing.py
larder/pricing.py (about 168 tokens to read)
6-14 function apply_markdown
17-19 function price_order
mode shared | files 16 | parsed 0 | loaded 16 | written 0
+ ananke context outline larder/pricing.py
larder/pricing.py (about 172 tokens to read)
6-14 function apply_markdown
17-19 function price_order
20-20 constant LOW_MARGIN
mode shared | files 16 | parsed 1 | loaded 15 | written 1
cache status: mode shared | fragments 17 | writable True
+ ananke context cache prune --older-than 30d
{
 "mode": "shared",
 "path": "<tmp>/work/repo/.git/ananke/cache/v1",
 "removed": 0,
 "packs_removed": 0,
 "bytes": 0,
 "kept": 17
}
````

Nothing is trusted over its key: a damaged or relabelled entry is parsed again, and a symbolic link in the cache
path, a read-only git folder or any failure falls back to building in the worktree alone (`mode: fallback`, with
the reason). Old entries stay until `ananke context cache prune` (not used for 30 days by default) or
`ananke context cache clear`. On Ananke the shared cache holds about 14 MB of entries plus up to eight packs of
about 13 MB (each pack is one whole tree in one file, so a new worktree opens one file instead of hundreds), and
each worktree's own `.ananke/` went from 10.6 MB to 8.6 MB. Timings are in
[Saving tokens](saving-tokens.md#it-stays-current-by-itself).

## Co-change history

`ananke graph whatif` and `ananke work plan` also use history: which files changed together in past commits. It is
mined from `git log` into the same shared folder, extended from the last mined commit on each use, with recent
commits weighing more; very large commits (over 30 files) are skipped. Files that changed together are not always
dependent, so this is a hint ranked beside the graph, never an edge in it.

## Impact

`ananke graph impact` follows these edges too: changing a module reaches the files and notebooks that import, call or
inherit from it, wherever they sit, and changing a data file reaches the code that reads it.

`ananke graph whatif --change X --rank [--top 8]` also ranks the files the change will most likely touch, combining
the graph's reach with co-change history; the ranked list is in the JSON report (`--json`, key `ranked`) in 0.4.0,
not in the text report. `ananke graph whatif --backtest 30` measures this on the repository's own last commits and
now reports the co-change baseline and the ranked prediction beside the graph walk, and `-o FILE` writes the report.
On Ananke's own repository the ranked top 8 reached precision 0.163 at recall 0.37 (the graph walk: 0.079 at 0.452);
on the private repositories used for measurement, precision 0.115–0.174 at recall 0.20–0.29, short of the target of
0.15 at 0.30. The best history weight is chosen on the same commits it is measured on, which the report says.

## Reading it from a product

```bash
ananke app code --path src/ --kind function --query parse
ananke app code --budget 200
ananke app code --collapse file
ananke app code --collapse directory --depth 2
```

Nothing here changes the workspace. There's one graph: this is a view of the snapshot, not a second copy.

**Budget.** `--budget` caps the nodes returned (500 by default). Over budget, the most connected nodes stay, with ties
broken by id, and `truncated` is true.

**Collapse.** `file` and `directory` group nodes and sum the edges between groups. Each summed edge has its `count`, a
count per kind and per origin, and up to five source locations. To expand a group, ask again with `--path`.

**Nothing vanishes silently.** `edge_accounting` says where every edge touching your selection went:

| Field | Meaning |
| --- | --- |
| `shown` | in `edges`, or summed into them |
| `inside_a_group` | both ends are in one collapsed group |
| `to_nodes_not_shown` | one end is outside the selection or over budget |
| `external_imports` | imports with no file here to draw them to: third-party modules, and ambiguous or unresolved names |

An import of a module in this repository points at its file through `resolved_target`, with the name the source used
kept in `via_module`.

## Stable output

`content_digest` identifies the graph's content and leaves out when it was built. The same sources always give the same
digest, so it can tell you whether anything changed.
