"""Join observed spans to declared routes by deployment and event time.

A rollout of service "guide" hands over from deployment guide-A to guide-B at 12:05. A span sent by guide-A at
12:04:58 but collected at 12:06 still belongs to guide-A: Plexus attributes a span by its event_time, never by when
it was ingested, and keeps both times on the row. Needs neither samya nor dhrithi.

    pip install ananke-plexus
    python observed_join.py

data/observed.yaml is synthetic.
"""

from pathlib import Path

from ananke.plexus.graph.observed import join_observations, load_observation_input

DATA = Path(__file__).resolve().parent / "data"

observed = load_observation_input(DATA / "observed.yaml")
join = join_observations(
    None, observed.deployments, observed.spans, observed.declarations, observed.aliases
)

for row in join.rows:
    when = row.event_time.strftime("%H:%M:%S") if row.event_time else "-"
    ingested = row.ingested_at.strftime("%H:%M:%S") if row.ingested_at else "-"
    print(
        f"{row.classification:<22} {row.source} -> {row.target:<8} span {row.span_id or '-':<7} "
        f"event {when:<8} ingested {ingested:<8} deployment {row.deployment_id or '-':<8} "
        f"candidates [{', '.join(row.candidates)}]"
    )
print("counts:", ", ".join(f"{k} {v}" for k, v in join.counts.items()))
print(f"report_sha256 {join.report_sha256[:12]}…")
