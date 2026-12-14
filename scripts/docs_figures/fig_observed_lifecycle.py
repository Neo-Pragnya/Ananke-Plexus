"""Figures for the observed-topology join and the connector operation journal (neither needs samya or dhrithi).

Every value drawn comes from runs.py: ``join_observations`` on examples/tensegrity/data/observed.yaml, and
``create_pr`` through the operation journal against a synthetic remote that loses one acknowledgement.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from palette import P
from registry import figure
from runs import lost_ack, observed
from svgkit import (
    Figure,
    arrow,
    box,
    circle,
    cross,
    expect,
    group,
    heading,
    ink,
    line,
    pill,
    pill_width,
    rect,
    short_digest,
    text,
)


def hms(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%H:%M:%S")


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@figure("late-span-attaches")
def late_span_attaches() -> str:
    data, join = observed()
    row = next(r for r in join.rows if r.span_id == "late-1")
    deps = {d.deployment_id: d for d in data.deployments}
    a, b = deps["guide-A"], deps["guide-B"]
    expect(
        row.classification == "resolved" and row.deployment_id == "guide-A",
        "the late span resolves to A",
    )
    expect(row.candidates == ["guide-A"], "A is the only candidate")
    expect(a.valid_to == b.valid_from, "B takes over exactly when A ends")
    expect(
        row.event_time < a.valid_to <= row.ingested_at,
        "sent before the handover, ingested after it",
    )
    expect(
        b.valid_to is None or b.valid_to > row.ingested_at, "B is valid when the span is ingested"
    )

    t0 = a.valid_to - timedelta(minutes=1)
    t1 = a.valid_to + timedelta(minutes=2)
    x0, x1 = 80.0, 880.0

    def x(t: datetime) -> float:
        return x0 + (x1 - x0) * (t - t0).total_seconds() / (t1 - t0).total_seconds()

    desc = (
        f"ananke graph observed on a synthetic rollout of service {a.logical_service}: deployment {a.deployment_id} "
        f"(revision {a.revision}) is valid until {hms(a.valid_to)}, {b.deployment_id} (revision {b.revision}) from "
        f"{hms(b.valid_from)}. Span {row.span_id} ({row.source} to {row.target}) has event_time {hms(row.event_time)} "
        f"and was ingested at {hms(row.ingested_at)}, inside {b.deployment_id}'s window. Plexus attributes it by "
        f"event_time: {row.classification}, deployment {row.deployment_id}, candidates {', '.join(row.candidates)}; "
        "the row keeps both times."
    )
    fig = Figure(
        "late-span-attaches",
        width=960,
        height=560,
        loop=14,
        title="A late span attaches to the deployment that sent it",
        desc=desc,
    )
    heading(
        fig,
        "A late span joins the deployment that sent it",
        "ananke graph observed: a span belongs where its event_time falls, not where it was ingested",
    )

    # time axis with 30 s ticks
    ax_y = 392
    ticks = []
    t = t0
    while t <= t1:
        ticks.append(line(x(t), ax_y - 6, x(t), ax_y + 6, stroke=P.slate, width=1.5))
        ticks.append(
            text(x(t), ax_y + 26, hms(t), size=13, fill=P.muted, anchor="middle", font="mono")
        )
        t += timedelta(seconds=30)
    fig.add(group("axis", line(x0, ax_y, x1, ax_y, stroke=P.slate, width=2), *ticks))
    # deployment lanes
    hx = x(a.valid_to)
    fig.add(
        group(
            "lanes",
            # A is valid from 11:00, long before the axis starts: run the lane off the left
            rect(40, 118, hx - 40, 56, fill=P.lapis_soft, stroke=P.lapis, width=2, rx=8),
            text(
                x0 + 14,
                143,
                f"{a.deployment_id} · {a.revision}",
                size=17,
                weight=700,
                fill=ink("lapis"),
            ),
            text(
                x0 + 14,
                164,
                f"valid {hms(a.valid_from)} to {hms(a.valid_to)}",
                size=13,
                fill=ink("lapis"),
            ),
            rect(hx, 186, x1 - hx, 56, fill=P.slate_soft, stroke=P.slate, width=2, rx=8),
            text(
                hx + 14,
                211,
                f"{b.deployment_id} · {b.revision}",
                size=17,
                weight=700,
                fill=ink("slate"),
            ),
            text(hx + 14, 232, f"valid from {hms(b.valid_from)}", size=13, fill=ink("slate")),
            line(hx, 104, hx, ax_y, stroke=P.ochre, width=2, dash="5 5"),
            text(
                hx,
                98,
                f"handover {hms(a.valid_to)}",
                size=13,
                weight=700,
                fill=ink("ochre"),
                anchor="middle",
            ),
        )
    )
    fig.appear("axis", 0.3)
    fig.appear("lanes", 0.6)
    # the span: event time and ingest time on one row
    ey, ix = x(row.event_time), x(row.ingested_at)
    sy = 300
    fig.add(
        group(
            "ingest",
            line(ey, sy, ix, sy, stroke=P.slate, width=2, dash="3 5"),
            circle(ix, sy, 9, fill=P.surface, stroke=P.slate, width=2.5),
            text(
                ix + 16,
                sy - 6,
                f"ingested_at {hms(row.ingested_at)}",
                size=14,
                fill=P.ink,
                font="mono",
            ),
            text(ix + 16, sy + 14, f"inside {b.deployment_id}'s window", size=13, fill=P.muted),
        )
    )
    fig.appear("ingest", 2.6)
    fig.add(
        group(
            "event",
            circle(ey, sy, 10, fill=P.sage),
            text(
                ey - 16,
                sy - 6,
                f"event_time {hms(row.event_time)}",
                size=14,
                fill=P.ink,
                font="mono",
                anchor="end",
            ),
            text(ey - 16, sy + 14, f"span {row.span_id}", size=13, fill=P.muted, anchor="end"),
        )
    )
    fig.pop("event", 1.6)
    # the attachment: up to the lane valid at event_time
    fig.add(group("attach", arrow(ey, sy - 14, ey, 180, stroke=P.sage, width=3)))
    fig.appear("attach", 3.8)
    fig.add(
        group(
            "row",
            rect(36, 446, 888, 88, fill=P.surface, stroke=P.line, rx=12),
            pill(54, 474, row.classification, tone="sage", size=16),
            text(
                54 + pill_width(row.classification, size=16) + 14,
                480,
                f"deployment_id {row.deployment_id} · candidates [{', '.join(row.candidates)}] · "
                f"{row.source} → {row.target}",
                size=15,
                fill=P.ink,
                font="mono",
            ),
            text(
                54,
                516,
                f"event_time {iso(row.event_time)}   ingested_at {iso(row.ingested_at)}",
                size=14,
                fill=P.muted,
                font="mono",
            ),
        )
    )
    fig.appear("row", 4.4)
    return fig.render()


@figure("lost-ack-one-pr")
def lost_ack_one_pr() -> str:
    la = lost_ack()
    first, retry, op1, op2 = la["first"], la["retry"], la["after_first"], la["after_retry"]
    expect(
        la["calls"] == [("create_pr", "attempted"), ("find_pr", "attempted")],
        "the remote is created once, then looked up; the journal says attempted before each call",
    )
    expect(
        first["status"] == "outcome_unknown" and op1.state == "attempted" and op1.attempts == 1,
        "after the lost answer the outcome is unknown and the operation stays attempted",
    )
    expect(
        retry["status"] == "idempotent_replay" and retry["reconciled"] == "true",
        "the retry replays",
    )
    expect(
        op2.state == "confirmed" and op2.receipt["pr_id"] == retry["pr_id"],
        "the journal confirms the PR",
    )
    expect(len(la["prs"]) == 1, "the remote holds one PR")
    pr = la["prs"][0]
    key = short_digest(op2.operation_key)
    desc = (
        f"create_pr '{pr['title']}' from branch {pr['branch']} through Plexus's operation journal (key {key}). "
        f"Before the remote is called the journal says {la['calls'][0][1]}. The remote commits {pr['pr_id']}, "
        f"then the answer is lost ({first['error']}): status {first['status']}, journal {op1.state}, attempts "
        f"{op1.attempts}. The retry finds the operation {la['calls'][1][1]}, looks the branch up with find_pr "
        f"instead of creating again, finds {retry['pr_id']}: status {retry['status']}, reconciled "
        f"{retry['reconciled']}, journal {op2.state} with receipt {op2.receipt['pr_id']}. The remote holds "
        f"{len(la['prs'])} pull request."
    )
    fig = Figure(
        "lost-ack-one-pr",
        width=960,
        height=640,
        loop=18,
        title="A lost acknowledgement ends in one pull request",
        desc=desc,
    )
    heading(
        fig,
        "A lost answer, still one pull request",
        "create_pr through the operation journal, against a remote that commits and then loses its reply",
    )
    lanes = {"plexus": 150, "journal": 480, "remote": 810}
    names = {"plexus": "Plexus create_pr", "journal": "operation journal", "remote": "remote"}
    for k, lx in lanes.items():
        fig.add(
            group(
                f"h{k}",
                rect(lx - 120, 104, 240, 44, fill=P.surface, stroke=P.line, rx=10),
                text(lx, 132, names[k], size=17, weight=700, fill=P.ink, anchor="middle"),
                line(lx, 150, lx, 588, stroke=P.line, width=2, dash="2 6"),
            )
        )
    fig.add(
        text(
            lanes["journal"],
            170,
            ".ananke/state/operations.json",
            size=13,
            fill=P.muted,
            anchor="middle",
            font="mono",
        )
    )

    steps: list[tuple[float, str, str]] = []

    def msg(
        y: float,
        a: str,
        b: str,
        label: str,
        at: float,
        *,
        tone_: str = "slate",
        dash: bool = False,
        lost: bool = False,
    ) -> None:
        xa, xb = lanes[a], lanes[b]
        d = 1 if xb > xa else -1
        end = (xa + xb) / 2 + 40 * d if lost else xb - 8 * d
        parts = [
            arrow(
                xa + 8 * d,
                y,
                end,
                y,
                stroke=P.clay if lost else ink(tone_),
                width=2.2,
                dash="6 5" if dash or lost else None,
            ),
            text((xa + end) / 2, y - 10, label, size=14, fill=P.ink, anchor="middle", font="mono"),
        ]
        if lost:
            parts.append(cross(end + 14 * d, y, r=10))
        cls = f"m{len(steps)}"
        steps.append((at, cls, label))
        fig.add(group(cls, *parts))
        fig.appear(cls, at)

    def state(y: float, s: str, at: float, note: str | None = None) -> None:
        cls = f"s{len(steps)}"
        steps.append((at, cls, s))
        tone_ = "sage" if s == "confirmed" else "ochre"
        w = pill_width(s, size=15)
        parts = [pill(lanes["journal"] - w / 2, y, s, tone=tone_, size=15)]
        if note:
            parts.append(text(lanes["journal"] + w / 2 + 10, y + 5, note, size=13, fill=P.muted))
        fig.add(group(cls, *parts))
        fig.pop(cls, at)

    state(206, la["calls"][0][1], 0.8, "before the remote is called")
    msg(252, "plexus", "remote", f"create_pr({pr['branch']})", 1.6)
    fig.add(
        group(
            "commit",
            box(lanes["remote"] - 70, 268, 140, 34, tone="lapis"),
            text(
                lanes["remote"],
                291,
                f"{pr['pr_id']} committed",
                size=14,
                weight=700,
                fill=ink("lapis"),
                anchor="middle",
            ),
        )
    )
    fig.pop("commit", 2.4)
    msg(334, "remote", "plexus", "the answer is lost", 3.2, lost=True)
    fig.add(group("unk", pill(36, 378, first["status"], tone="ochre", size=15)))
    fig.pop("unk", 4.0)
    state(378, op1.state, 4.0, f"attempts {op1.attempts}")
    fig.add(group("retry", text(36, 432, "retry", size=16, weight=700, fill=P.ink)))
    fig.appear("retry", 5.4)
    msg(452, "plexus", "remote", f"find_pr({pr['branch']})", 6.0, tone_="sage")
    msg(500, "remote", "plexus", f"found {retry['pr_id']}", 7.0, tone_="sage", dash=True)
    state(548, op2.state, 7.8, f"receipt {op2.receipt['pr_id']}")
    fig.add(group("rep", pill(36, 548, retry["status"], tone="sage", size=15)))
    fig.pop("rep", 7.8)
    fig.add(
        group(
            "foot",
            text(
                36,
                616,
                f"The remote holds {len(la['prs'])} pull request ({pr['pr_id']}): "
                "the retry looked it up instead of creating it again.",
                size=15,
                weight=700,
                fill=P.ink,
            ),
        )
    )
    fig.appear("foot", 8.6)
    return fig.render()
