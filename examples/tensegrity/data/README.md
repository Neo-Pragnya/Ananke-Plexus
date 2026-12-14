# Example inputs (synthetic)

Every file here is synthetic: nothing was observed from a real runtime. The example is a guide agent that must
return section G-17 of guide revision r7 within 45 seconds with at most three retrieval attempts; the primary
retriever times out and a mirror may answer.

| Path | What |
| --- | --- |
| `requirements.json` | The Dhrithi requirement set (rule `retrieval-attempt-ceiling`, at most 3 attempts) |
| `receipt.json`, `decision.json` | The runtime's capability receipt and one decision event (Dhrithi wire records) |
| `model.json`, `model-headroom6.json` | SAMYA capacity models: the mirror (capacity 50, 35 used), and the same with a shared index of headroom 6 |
| `scenario-r7.json`, `scenario-r6.json` | SAMYA outage scenarios: 30 reads/min displaced; the mirror's mask open (r7) or closed (r6) |
| `traces/` | One Plexus trace per recorded case |
| `candidates/` | The regression candidate for each case (what the domain oracle grades) |
| `release-r8/` | A second release, revision r8 with limit 2, at deployment guide-canary-02 |
| `late-a.json` | A decision from deployment guide-canary-01 uploaded after release r8 was recorded |
| `observed.yaml` | Deployments, spans and declared routes for `ananke graph observed` |

All files except `observed.yaml` and this README are copied from, or derived from, the guide fixtures in
`tests/fixtures/tensegrity/guide/` by `scripts/docs_figures/realdata.py`; `make docs-figures-check` fails if they
drift.
