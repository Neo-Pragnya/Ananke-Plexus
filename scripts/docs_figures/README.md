# Docs figure kit (SAMYA and Dhrithi integration)

Everything the docs show about the optional SAMYA and Dhrithi integration that came from running Plexus is
generated here: animated SVG figures, terminal walkthroughs, the shared example inputs, and the checks that keep
the examples and the doc code blocks that quote them true. Standard library, plus `ananke-plexus` with its
`tensegrity` extra (which brings `samya` and `dhrithi`).

Ported from the Dhrithi docs figure kit (`Dhrithi/scripts/docs_figures/`, MIT, Neo Pragnya). Each ported file says
so in its header and lists its local changes.

**Truth rule.** Every number, status, field name, command and output line in a figure or walkthrough comes from
running Plexus on the synthetic files in `examples/tensegrity/data/`. Nothing is invented, rounded for looks, or
"illustrative". If the real output is awkward to show, choose a different real input.

**Determinism rule.** Never draw or print a value that differs by platform or package build: a package's
installed-files digest (`files_sha256`), a record seal that covers it (`record_sha256`), or SAMYA's `result_sha256`
(it holds the solver version). Draw `model_sha256`, `input_sha256`, bundle, payload and case digests instead, as a
prefix plus an ellipsis (`short_digest`). Walkthroughs hide such lines with `"hide"` (below).

## Commands

| Command | Does |
| --- | --- |
| `make docs-figures` | Regenerate `docs/assets/figures/`, `docs/assets/flows/tensegrity-*.svg` and the generated files of `examples/tensegrity/data/` |
| `make docs-figures-check` | Regenerate into a temp folder, re-run every walkthrough command, fail on any difference |
| `make examples-check` | Run every `examples/tensegrity/*.py` and every checked doc block; fail on any difference |
| `make examples-update` | Rewrite `examples/tensegrity/expected/*.txt` and the checked doc blocks from fresh runs (review the diff) |
| `uv run python scripts/docs_figures/build.py capture [ID...]` | Re-run walkthrough sessions and record their real output in `flows/*.json` |
| `uv run python scripts/docs_figures/build.py check --no-rerun` | The check without re-running walkthrough commands (works on Windows) |
| `uv run python scripts/docs_figures/build.py examples NAME...` | Run only the named examples |
| `uv run python scripts/docs_figures/build.py list` | What is registered |

`DOCS_PYTHON=/path/to/python make ...` runs the kit with another environment. `tests/unit/test_docs_figures.py` and
`tests/unit/test_tensegrity_examples.py` run the checks under pytest (marker `tensegrity`; the walkthrough re-run is
POSIX-only). `observed_join.py` and `reconcile_lost_ack.py` need neither package and are checked everywhere.

## Files

| File | What |
| --- | --- |
| `build.py` | `write`, `check`, `capture`, `examples`, `list` |
| `registry.py` | `@figure("name")` registers a generator of `docs/assets/figures/<name>.svg` |
| `svgkit.py` | Drawing helpers and the `Figure` timeline (below) |
| `palette.py` | Colours from `website/src/styles/ananke.css`; `check_palette()` fails when the theme changes |
| `checker.py` | Refuses an SVG with script, event attributes, external references, small text or no reduced-motion rule |
| `realdata.py` | Writes or checks `examples/tensegrity/data/`: copies of the guide fixtures plus derived files |
| `runs.py` | The real runs figures draw from (cached per build), each in a fresh temporary project |
| `fig_tensegrity.py` | The six integration figures |
| `fig_observed_lifecycle.py` | The observed-topology and lost-acknowledgement figures (no packages needed) |
| `flows.py`, `flows/*.json` | Walkthrough specs, run and compare, render through the vendored `term_flow.py` |
| `examples.py` | Runs the examples and the `<!-- example: -->` / `<!-- expected: -->` / `<!-- console: -->` doc blocks |

## Adding a figure

1. Get the facts from a real run: add a cached function to `runs.py` that calls Plexus and returns its result.
2. In a `fig_*.py` module, register a generator:

   ```python
   @figure("tensegrity-my-figure")
   def my_figure() -> str:
       result = runs.my_run()
       expect(result.status == "verified", "the story needs a verified record")  # stops a stale figure
       fig = Figure(
           "tensegrity-my-figure",
           width=960,
           height=520,
           loop=14,
           title="One line",
           desc="What the finished picture shows, with the real values",
       )
       heading(fig, "Title", "Subtitle")
       fig.add(
           group("card", box(36, 110, 400, 160, tone="lapis"), text(56, 146, result.status, size=18))
       )
       fig.appear("card", 0.6)
       return fig.render()
   ```

3. `make docs-figures`, then look at it in a browser (below), then commit the generator and the SVG together.

`Figure` draws the **finished** state; `appear`, `pop`, `travel`, `grow`, `flash` and raw `anim` only add keyframes
that arrive at it, so with `prefers-reduced-motion` (or `<img src="x.svg#static">`) the reader sees the complete
picture. Something that should exist only while moving (a token) gets a CSS `opacity:0` rule and its own
keyframes (`run_token` in `fig_tensegrity.py`). `render()` refuses a timeline that leaves less than 3 s of finished
picture before the loop resets.

Colour meaning: lapis (royal) holds, ochre (gold) is a limit or the focus, sage (jade) passes, clay (deny) fails
(dashed when a path is missing), slate is neutral, violet is SAMYA's simulated evidence, kept apart from the gate.

## Adding a walkthrough

Write `flows/tensegrity-<id>.json` (the id must start with `tensegrity-`; the other walkthroughs in
`docs/assets/flows/` are hand-written from `docs/assets/flows/src/`):

```json
{
  "id": "tensegrity-example",
  "title": "...", "subtitle": "...",
  "width": 1200, "term_ratio": 0.76, "font_size": 13.5, "rows": 22,
  "files": {".": "examples/tensegrity/data"},
  "hide": [{"match": "record_sha256", "why": "differs by platform and package build"}],
  "steps": [{"title": "Record", "text": "..."}],
  "session": [{"cmd": "ananke tensegrity record ...", "step": 0, "show_exit": true, "keep": [[0, 12]]}]
}
```

Then `build.py capture tensegrity-example` fills in `output` and `exit` from a real run, and `make docs-figures`
draws it. Each session runs in a fresh folder holding only `files`, with `NO_COLOR=1 COLUMNS=100`. A line that
contains a `hide` match is recorded as `⋯ <match>: not shown (<why>)`; the check still requires it to be printed.

## Looking at what you made

Copy the SVGs into a scratch folder with a small HTML page, serve it with `python3 -m http.server --bind 127.0.0.1`,
and drive the installed Chrome over `http://127.0.0.1` (never `file://`). Look at 1400 px and 390 px wide,
mid-animation and finished (`#static`), on a light and a dark page.
