# Guide-agent fixtures (synthetic)

Every file here is **synthetic**. Nothing was observed from a real runtime. The guide example: an agent must
return section G-17 of guide revision r7 within 45 seconds with at most three retrieval attempts. The primary
retriever times out and a mirror may answer.

## Vendored, byte for byte

| Path | Source |
|---|---|
| `lab/cases/{recovered,late,stale,unrecovered}.json` | The SAMYA and Dhrithi specification, `Lab/cases/` |
| `wire/{contract,receipt,decision}.json` | The specification, `Specs/wire/` (the v1 wire records) |
| `conformance/conformance.json` | The specification, `Specs/fixtures/conformance.json` (all 31 vectors) |
| `dhrithi/requirements.json` | The Dhrithi repository, `examples/guide-agent/requirements.json` (MIT, Neo Pragnya) |

The same files are vendored in the SAMYA and Dhrithi repositories (`conformance/`, `examples/guide-agent/`)
with no other licence terms. All three projects belong to Neo Pragnya.

## Plexus's own synthetic cases

| Path | What |
|---|---|
| `lab/regress/partial-answer.json` | The primary times out and a partial answer arrives at 10 s (inside the 45 s deadline): the degraded-outcome oracle passes it; the full-answer control fails it (DHR-REGRESS-AC02, AC03) |
| `lab/regress/partial-answer-late.json` | The same partial answer at 50 s, past the deadline: the degraded-outcome oracle fails it (DHR-REGRESS-AC02) |
| `lab/regress/full-answer.json` | The mirror finds G-17 at r7 and a full answer follows: the full-answer control passes it (DHR-REGRESS-AC03, the legitimate twin) |

## Derived (written by `regenerate.py`)

| Path | What |
|---|---|
| `lab/perturbations/` | The recovered case with the mirror's revision set to r6, and marked incomplete |
| `samya/` | The capacity model (mirror 50 capacity, 35 used; with a shared index of headroom 6) and the outage scenario (30 reads/min displaced; mirror mask open or closed) |
| `traces/` | A canonical Plexus `AgentTrace` per case and perturbation, built with the guide mapping |
| `expected.json` | What samya 0.1.1, dhrithi 0.1.1 and Plexus's native `FailureRecognitionEvaluator` return on these inputs |
| `DIGESTS.json` | SHA-256 of every JSON file here, and the `lab-cases` and `lab-regress` set digests |

`expected.json` omits SAMYA's `result_sha256`: the solver version is inside that seal, so it differs by release.

```sh
uv run --frozen python tests/fixtures/tensegrity/guide/regenerate.py              # derived files and digests
uv run --frozen python tests/fixtures/tensegrity/guide/regenerate.py --expected   # also expected.json
```

A test checks `DIGESTS.json` against the files, so any change to a fixture must regenerate it.
