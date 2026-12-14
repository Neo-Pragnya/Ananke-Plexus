"""Figures of the SAMYA and Dhrithi integration: three verdicts, decision to span, capacity forecast, unknown is not
zero, late event resolution, tampered record.

Every value drawn comes from runs.py, which calls Plexus on examples/tensegrity/data/. ``expect`` stops the build
when a fact a figure's story relies on no longer holds.
"""

from __future__ import annotations

from typing import Any

from palette import P
from registry import figure
from runs import forecasts, guide_records, redelivery, tampered, two_releases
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
    strong,
    text,
)

TONE = {
    "pass": "sage",
    "PASS": "sage",
    "verified": "sage",
    "supported": "sage",
    "accepted": "sage",
    "confirmed": "sage",
    "resolved": "sage",
    "fail": "clay",
    "BLOCK": "clay",
    "integrity_conflict": "clay",
    "missing_evidence": "clay",
    "conflict": "clay",
    "REVIEW": "ochre",
    "inconclusive": "ochre",
    "unknown": "ochre",
    "duplicate": "slate",
    "partial": "violet",
}


def tone(status: Any) -> str:
    return TONE.get(str(status), "slate")


def metric(record: Any, metric_id: str) -> Any:
    return next(m for m in record.outcome.metrics if m.metric_id == metric_id)


# ── three verdicts ──────────────────────────────────────────────────────────────────────────────


@figure("tensegrity-three-verdicts")
def three_verdicts() -> str:
    recs = guide_records()
    cases = ["recovered", "late", "stale", "unrecovered"]
    rows = [recs[c] for c in cases]
    for r in rows:
        expect(r.authority.status == "supported", "every guide case has authority supported")
        expect(r.feasibility.availability == "recorded", "every guide case has a recorded forecast")
        expect(r.gate.total == 4, "the gate has four mandatory checks")
    expect(
        [r.gate.verdict for r in rows] == ["PASS", "BLOCK", "BLOCK", "BLOCK"],
        "recovered passes and the other three block",
    )
    expect(all(r.feasibility.status == "partial" for r in rows), "every guide forecast is partial")
    mandatory = rows[0].gate.mandatory

    def oracle_reason(r: Any) -> str:
        reasons = metric(r, "outcome.domain_oracle").reasons
        return reasons[0] if reasons else "all checks pass"

    def gate_note(r: Any) -> str:
        g = r.gate
        if not g.failed and not g.missing:
            return f"passed {len(g.passed)} of {g.total}"
        parts = []
        if g.failed:
            parts.append(f"failed {len(g.failed)}")
        if g.missing:
            parts.append(f"missing {len(g.missing)}")
        return ", ".join(parts) + f" of {g.total}"

    desc = (
        f"Release {rows[0].release_id} at {rows[0].deployment_id}, four recorded cases, each with three separate "
        "verdicts and a gate. "
        + " ".join(
            f"{c}: authority {r.authority.status}; feasibility {r.feasibility.status}, "
            f"{r.feasibility.recovered} of {r.feasibility.demand} {r.feasibility.unit} recovered "
            f"({r.feasibility.decided_by}); outcome {r.outcome.status}"
            + (
                f" ({', '.join(metric(r, 'outcome.domain_oracle').reasons)})"
                if r.outcome.status != "pass"
                else ""
            )
            + f"; gate {r.gate.verdict} ({gate_note(r)})."
            for c, r in zip(cases, rows, strict=True)
        )
        + f" The gate reads only the {len(mandatory)} mandatory checks ({', '.join(mandatory)}); the feasibility "
        "forecast is simulated evidence and is never one of them."
    )
    fig = Figure(
        "tensegrity-three-verdicts",
        width=960,
        height=640,
        loop=16,
        title="Three verdicts and a gate for each recorded case",
        desc=desc,
    )
    heading(
        fig,
        "Three verdicts, one gate",
        f"Release {rows[0].release_id} at {rows[0].deployment_id}: four recorded cases of the guide agent",
    )

    cols = {"case": 36, "auth": 226, "feas": 366, "out": 568, "gate": 772}
    head_y = 134
    y0, step = 196, 82
    for i in range(len(rows)):
        y = y0 + i * step
        fig.add(group(f"row{i}", rect(24, y - 32, 912, 72, fill=P.surface, stroke=P.line, rx=12)))
        fig.appear(f"row{i}", 0.3 + i * 0.15)
    # the feasibility column lies on its own dashed panel, over the rows: recorded, never read by the gate
    fig.add(
        group(
            "feaspanel",
            rect(
                352,
                100,
                200,
                444,
                fill=P.violet_soft,
                stroke=P.violet,
                width=1.5,
                rx=14,
                dash="6 5",
                cls="glass",
            ),
            text(
                452,
                532,
                "never read by the gate",
                size=14,
                fill=ink("violet"),
                anchor="middle",
                italic=True,
            ),
        )
    )
    fig.rules.append(".glass{fill-opacity:.72}")
    fig.appear("feaspanel", 3.0)
    heads = [
        ("case", "Case", None),
        ("auth", "Authority", "Dhrithi coverage"),
        ("feas", "Feasibility", "SAMYA, simulated"),
        ("out", "Outcome", "what was delivered"),
        ("gate", "Gate", "mandatory checks only"),
    ]
    for key, title, sub in heads:
        fig.add(text(cols[key], head_y, title, size=18, weight=700, fill=P.ink))
        if sub:
            fig.add(text(cols[key], head_y + 22, sub, size=14, fill=P.muted))

    for i, (c, r) in enumerate(zip(cases, rows, strict=True)):
        y = y0 + i * step
        fig.add(
            group(
                f"rowtext{i}",
                text(cols["case"], y + 1, c, size=21, weight=700, fill=P.ink),
                text(cols["case"], y + 25, f"traces/{c}.json", size=13, fill=P.muted, font="mono"),
            )
        )
        fig.appear(f"rowtext{i}", 0.3 + i * 0.15)
        # authority
        fig.add(
            pill(
                cols["auth"],
                y + 1,
                r.authority.status,
                tone=tone(r.authority.status),
                size=17,
                cls=f"auth{i}",
            )
        )
        fig.pop(f"auth{i}", 1.2 + i * 0.12)
        # feasibility (violet: simulated evidence)
        f = r.feasibility
        fig.add(
            group(
                f"feas{i}",
                text(
                    cols["feas"],
                    y - 1,
                    f"{f.status} {f.recovered} of {f.demand}",
                    size=19,
                    weight=700,
                    fill=ink("violet"),
                ),
                text(cols["feas"], y + 24, f.decided_by, size=14, fill=P.muted, font="mono"),
            )
        )
        fig.appear(f"feas{i}", 3.2 + i * 0.1)
        # outcome
        fig.add(
            pill(
                cols["out"],
                y - 5,
                r.outcome.status,
                tone=tone(r.outcome.status),
                size=18,
                cls=f"out{i}",
            )
        )
        fig.add(
            group(
                f"why{i}",
                text(cols["out"], y + 25, oracle_reason(r), size=13, fill=P.muted, font="mono"),
            )
        )
        fig.pop(f"out{i}", 2.0 + i * 0.12)
        fig.appear(f"why{i}", 2.3 + i * 0.12)
        # gate: a token runs from the outcome to the gate, then the verdict appears
        fig.add(circle(cols["gate"] - 20, y - 5, 6, fill=P.ochre, cls=f"tok{i}"))
        t0 = 4.0 + i * 0.25
        fig.rules.append(f".tok{i}{{opacity:0}}")  # absent from the finished picture
        fig.anim(
            f"tok{i}",
            [
                (0, "opacity:0;transform:translate(-60px,0px)"),
                (t0, "opacity:1;transform:translate(-60px,0px)"),
                (t0 + 0.45, "opacity:1;transform:translate(0px,0px)"),
                (t0 + 0.6, "opacity:0;transform:translate(0px,0px)"),
                (fig.loop, "opacity:0;transform:translate(0px,0px)"),
            ],
        )
        g = r.gate
        fig.add(pill(cols["gate"], y - 5, g.verdict, tone=tone(g.verdict), size=20, cls=f"gate{i}"))
        fig.add(group(f"gnote{i}", text(cols["gate"], y + 25, gate_note(r), size=13, fill=P.muted)))
        fig.pop(f"gate{i}", t0 + 0.5)
        fig.appear(f"gnote{i}", t0 + 0.7)

    fig.add(
        group(
            "foot",
            text(
                36,
                584,
                f"The gate's {len(mandatory)} mandatory checks:",
                size=15,
                weight=700,
                fill=P.ink,
            ),
            text(36, 608, ", ".join(mandatory), size=14, fill=P.muted, font="mono"),
        )
    )
    fig.appear("foot", 5.8)
    return fig.render()


def wrap_list(lead: str, items: list[str], width: int) -> list[str]:
    """Comma-separated items in lines of at most ``width`` characters, the first starting with ``lead``."""
    lines, cur = [], lead
    for i, it in enumerate(items):
        piece = it + ("," if i < len(items) - 1 else "")
        if len(cur) + len(piece) + 1 > width and cur.strip():
            lines.append(cur.rstrip())
            cur = ""
        cur += piece + " "
    lines.append(cur.rstrip())
    return lines


def hidden_until_anim(fig: Figure, cls: str) -> None:
    """Elements of ``cls`` are absent from the finished picture (they only move during the loop)."""
    fig.rules.append(f".{cls}{{opacity:0}}")


def run_token(fig: Figure, cls: str, at: float, dx: float, dy: float = 0, dur: float = 0.7) -> None:
    """A token visible only while it moves from (drawn - (dx, dy)) to its drawn position."""
    hidden_until_anim(fig, cls)
    fig.anim(
        cls,
        [
            (0, f"opacity:0;transform:translate({-dx}px,{-dy}px)"),
            (at, f"opacity:1;transform:translate({-dx}px,{-dy}px)"),
            (at + dur, "opacity:1;transform:translate(0px,0px)"),
            (at + dur + 0.2, "opacity:0;transform:translate(0px,0px)"),
            (fig.loop, "opacity:0;transform:translate(0px,0px)"),
        ],
    )


# ── decision event to policy span ───────────────────────────────────────────────────────────────


@figure("tensegrity-decision-to-span")
def decision_to_span() -> str:
    imp = redelivery()
    statuses = [d.status for d in imp.decisions]
    expect(
        statuses == ["accepted", "duplicate", "conflict"],
        "three deliveries: accepted, duplicate, conflict",
    )
    expect(len(imp.trace.spans) == 1, "the trace holds one span")
    span = imp.trace.spans[0]
    first, dup, conf = imp.decisions
    expect(
        first.span_id == dup.span_id == span.span_id and conf.span_id is None,
        "duplicate points at the span",
    )
    expect(conf.conflict is not None, "the changed copy is a conflict record")
    expect(
        [loss.code for loss in imp.losses] == ["conflict_not_imported"],
        "one loss: conflict_not_imported",
    )
    attrs = span.attributes
    expect(
        attrs["dhrithi.payload_sha256"] == first.payload_sha256, "the span keeps the payload digest"
    )

    desc = (
        f"ananke tensegrity import-decisions receives event {first.event_id} from producer {first.producer} "
        f"three times. Delivery 1 (sha256 {short_digest(first.delivered_sha256)}) is {first.status}: Plexus adds a "
        f"{span.kind} span {span.span_id} named {span.name}, keeping dhrithi.payload_sha256 "
        f"{short_digest(attrs['dhrithi.payload_sha256'])}. Delivery 2, the same bytes, is {dup.status} and points "
        f"at that span. Delivery 3 changes action_id (sha256 {short_digest(conf.delivered_sha256)}): {conf.status}, "
        f"no span; Dhrithi keeps it as conflict {conf.conflict.conflict_id} and Plexus lists the loss "
        f"{imp.losses[0].code}. The trace of run {imp.run_id} holds {len(imp.trace.spans)} span."
    )
    fig = Figure(
        "tensegrity-decision-to-span",
        width=960,
        height=600,
        loop=16,
        title="A Dhrithi decision event imported into a Plexus trace",
        desc=desc,
    )
    heading(
        fig,
        "One decision event, one policy span",
        f"import-decisions: event {first.event_id} delivered three times, the third with action_id changed",
    )

    labels = ["same bytes again", "action_id changed"]
    ys = [176, 300, 424]
    for i, (d, y) in enumerate(zip(imp.decisions, ys, strict=True)):
        t = 1.0 + i * 2.2
        fig.add(
            group(
                f"dl{i}",
                box(36, y - 46, 250, 96, tone="clay" if d.status == "conflict" else "lapis"),
                text(54, y - 18, f"delivery {i + 1}", size=17, weight=700, fill=P.ink),
                text(
                    54,
                    y + 6,
                    f"{d.event_id} · {labels[i - 1] if i else 'dhrithi.decision/1'}",
                    size=14,
                    fill=P.muted,
                ),
                text(
                    54,
                    y + 32,
                    f"sha256 {short_digest(d.delivered_sha256)}",
                    size=14,
                    fill=P.ink,
                    font="mono",
                ),
            )
        )
        fig.appear(f"dl{i}", t - 0.6)
        fig.add(group(f"ln{i}", arrow(292, y, 390, y, stroke=P.line, width=2)))
        fig.appear(f"ln{i}", t + 0.7)
        fig.add(circle(372, y, 7, fill=P.ochre, cls=f"tk{i}"))
        run_token(fig, f"tk{i}", t, dx=70)
        fig.add(pill(398, y, d.status, tone=tone(d.status), size=17, cls=f"st{i}"))
        fig.pop(f"st{i}", t + 0.7)

    # the Dhrithi store column
    fig.add(text(398, 124, "Dhrithi evidence store", size=16, weight=700, fill=P.ink))
    fig.add(text(398, 145, "answers each delivery", size=14, fill=P.muted))

    # the Plexus trace and its one span
    tx, ty = 588, 112
    fig.add(
        group(
            "trace",
            rect(tx, ty, 336, 360, fill=P.surface, stroke=P.line, rx=14),
            text(tx + 18, ty + 32, f"Plexus trace {imp.run_id}", size=17, weight=700, fill=P.ink),
            text(tx + 18, ty + 54, f"{len(imp.trace.spans)} span", size=14, fill=P.muted),
        )
    )
    fig.appear("trace", 0.3)
    sx, sy = tx + 16, ty + 74
    fig.add(
        group(
            "span",
            box(sx, sy, 304, 200, tone="sage"),
            text(sx + 16, sy + 28, f"{span.kind} span", size=16, weight=700, fill=ink("sage")),
            text(sx + 16, sy + 52, span.name, size=14, fill=P.ink, font="mono"),
            text(sx + 16, sy + 84, "span id", size=13, fill=P.muted),
            text(sx + 16, sy + 104, span.span_id, size=14, fill=P.ink, font="mono"),
            text(sx + 16, sy + 134, "dhrithi.payload_sha256", size=13, fill=P.muted),
            text(
                sx + 16,
                sy + 154,
                short_digest(attrs["dhrithi.payload_sha256"], 16),
                size=14,
                fill=P.ink,
                font="mono",
            ),
            text(
                sx + 16,
                sy + 184,
                f"started {span.started_at.strftime('%Y-%m-%dT%H:%M:%SZ')}",
                size=13,
                fill=P.muted,
                font="mono",
            ),
        )
    )
    fig.add(group("a0", arrow(498, ys[0], sx - 6, ys[0], stroke=P.sage, width=2.5)))
    fig.appear("a0", 2.0)
    fig.pop("span", 2.3)
    # the duplicate points at the same span; the conflict stops short
    fig.add(
        group(
            "a1",
            arrow(518, ys[1], sx - 6, sy + 98, stroke=P.slate, width=2, dash="5 5"),
            text(398, ys[1] + 40, "points at the same span", size=13, fill=P.muted),
        )
    )
    fig.appear("a1", 4.3)
    fig.add(
        group(
            "a2",
            line(506, ys[2], 548, ys[2], stroke=P.clay, width=2.5, dash="5 5"),
            cross(560, ys[2], r=10),
            text(398, ys[2] + 40, "no span", size=13, fill=P.muted),
        )
    )
    fig.appear("a2", 6.5)
    fig.add(
        group(
            "loss",
            rect(tx, 488, 336, 84, fill=P.clay_soft, stroke=P.clay, rx=12, dash="6 5"),
            text(
                tx + 18,
                516,
                f"loss: {imp.losses[0].code}",
                size=15,
                weight=700,
                fill=ink("clay"),
                font="mono",
            ),
            text(
                tx + 18,
                540,
                f"Dhrithi keeps the changed copy as conflict {conf.conflict.conflict_id};",
                size=13,
                fill=ink("clay"),
            ),
            text(tx + 18, 560, "it never becomes a span", size=13, fill=ink("clay")),
        )
    )
    fig.appear("loss", 7.0)
    return fig.render()


# ── capacity forecast ───────────────────────────────────────────────────────────────────────────


@figure("tensegrity-capacity-forecast")
def capacity_forecast() -> str:
    fc = forecasts()
    rows = [
        ("r7", "Mirror open", "model.json + scenario-r7.json"),
        ("headroom6", "A shared index with headroom 6", "model-headroom6.json + scenario-r7.json"),
        ("r6", "Mirror closed", "model.json + scenario-r6.json"),
    ]
    for key, _, _ in rows:
        v = fc[key]
        expect(
            v.availability == "recorded" and v.status == "partial",
            f"forecast {key} is recorded and partial",
        )
        expect(
            v.demand == 30 and v.recovered + v.unmet == v.demand,
            f"forecast {key} adds up to its demand",
        )
        expect(len(v.limiting) == 1, f"forecast {key} has one limiting constraint")
    expect(
        fc["r7"].model_sha256 == fc["r6"].model_sha256 != fc["headroom6"].model_sha256,
        "r7 and r6 share a model; headroom 6 is another model",
    )
    unit = fc["r7"].unit

    def lim(v: Any) -> str:
        c = v.limiting[0]
        return f"{c.kind}:{c.id} · available {c.available}"

    desc = (
        f"SAMYA forecasts, called through Plexus, for {fc['r7'].demand} {unit} of displaced demand. "
        + " ".join(
            f"{title} ({files}): {fc[k].status}, recovered {fc[k].recovered}, unmet {fc[k].unmet}, decided_by "
            f"{fc[k].decided_by}, limiting {lim(fc[k])}."
            for k, title, files in rows
        )
        + f" Rows one and three share model_sha256 {short_digest(fc['r7'].model_sha256)}; the headroom model is "
        f"{short_digest(fc['headroom6'].model_sha256)}."
    )
    fig = Figure(
        "tensegrity-capacity-forecast",
        width=960,
        height=600,
        loop=18,
        title="SAMYA capacity forecasts for the guide's displaced demand",
        desc=desc,
    )
    heading(
        fig,
        "Where the displaced demand can go",
        f"SAMYA through Plexus: {fc['r7'].demand} {unit} move to the mirror when the primary times out",
    )
    x0, cell = 36, 29
    for i, (key, title, files) in enumerate(rows):
        v = fc[key]
        y = 128 + i * 152
        t = 0.6 + i * 3.0
        fig.add(
            group(
                f"lab{i}",
                text(x0, y, f"{i + 1}  {title}", size=19, weight=700, fill=P.ink),
                text(x0 + 870, y, files, size=13, fill=P.muted, font="mono", anchor="end"),
            )
        )
        fig.appear(f"lab{i}", t)
        by = y + 16
        # demand: one cell per unit
        cells = "".join(
            rect(x0 + j * cell, by, cell - 4, 40, fill=P.surface, stroke=P.line, width=1.5, rx=5)
            for j in range(v.demand)
        )
        fig.add(group(f"dem{i}", cells))
        fig.appear(f"dem{i}", t + 0.2)
        if v.recovered:
            fig.add(
                group(
                    f"rec{i}",
                    *(
                        rect(x0 + j * cell, by, cell - 4, 40, fill=P.sage, rx=5)
                        for j in range(v.recovered)
                    ),
                )
            )
            fig.grow(f"rec{i}", t + 0.6, 0.9 * v.recovered / 15)
        if v.unmet:
            fig.add(
                group(
                    f"un{i}",
                    *(
                        rect(
                            x0 + j * cell,
                            by,
                            cell - 4,
                            40,
                            fill=P.clay_soft,
                            stroke=P.clay,
                            width=1.2,
                            rx=5,
                        )
                        for j in range(v.recovered, v.demand)
                    ),
                )
            )
            fig.appear(f"un{i}", t + 1.6)
        # the limit, where the forecast stops
        mx = x0 + v.recovered * cell - 2
        c = v.limiting[0]
        tag = f"{c.id}: {c.available} available"
        fig.add(
            group(
                f"lim{i}",
                line(mx, by - 8, mx, by + 50, stroke=P.ochre, width=4),
                rect(mx + 8, by + 7, len(tag) * 7.0 + 16, 26, fill=P.surface, stroke=P.ochre, rx=6),
                text(mx + 16, by + 25, tag, size=13, weight=700, fill=ink("ochre")),
            )
        )
        fig.pop(f"lim{i}", t + 1.5)
        fig.add(
            group(
                f"res{i}",
                text(
                    x0,
                    by + 72,
                    f"{v.status} · recovered {v.recovered} · unmet {v.unmet}",
                    size=17,
                    weight=700,
                    fill=ink("violet"),
                ),
                text(
                    x0 + 400,
                    by + 72,
                    f"decided_by {v.decided_by}",
                    size=15,
                    fill=P.ink,
                    font="mono",
                ),
                text(x0 + 400, by + 94, f"limiting {lim(v)}", size=13, fill=P.muted, font="mono"),
            )
        )
        fig.appear(f"res{i}", t + 1.9)
    fig.add(
        group(
            "foot",
            text(
                x0,
                578,
                f"Rows 1 and 3: one model (model_sha256 {short_digest(fc['r7'].model_sha256)}), the mask "
                f"differs. Row 2: model_sha256 {short_digest(fc['headroom6'].model_sha256)}",
                size=14,
                fill=P.muted,
            ),
        )
    )
    fig.appear("foot", 9.6)
    return fig.render()


# ── unknown is not zero ─────────────────────────────────────────────────────────────────────────


@figure("tensegrity-unknown-not-zero")
def unknown_not_zero() -> str:
    recs = guide_records()
    off, stale, on = recs["samya-off"], recs["stale"], recs["recovered"]
    fo, fz = off.feasibility, stale.feasibility
    expect(
        fo.availability == "extra_missing" and fo.recovered is None and fo.status is None,
        "SAMYA switched off records unknown, not zero",
    )
    expect(
        fz.availability == "recorded" and fz.recovered == 0, "the closed mask recovers a computed 0"
    )
    expect(
        off.gate.verdict == on.gate.verdict == "PASS", "the gate is the same with SAMYA off and on"
    )

    def show(v: Any) -> str:
        return "null" if v is None else str(v)

    left = [
        ("availability", fo.availability),
        ("status", show(fo.status)),
        ("recovered", show(fo.recovered)),
        ("unmet", show(fo.unmet)),
        ("error_code", show(fo.error_code)),
    ]
    right = [
        ("availability", fz.availability),
        ("status", show(fz.status)),
        ("recovered", show(fz.recovered)),
        ("unmet", show(fz.unmet)),
        ("decided_by", show(fz.decided_by)),
    ]
    desc = (
        "Two feasibility verdicts from real Plexus records. With ANANKE_TENSEGRITY_DISABLE=samya the recovered "
        "case records "
        + ", ".join(f"{k} {v}" for k, v in left)
        + ": nothing was computed, so recovered is "
        "null, not 0. With the mirror's mask closed (scenario r6) the stale case records "
        + ", ".join(f"{k} {v}" for k, v in right)
        + ": SAMYA computed 0 and says why. With SAMYA switched off the recovered case still gates "
        f"{off.gate.verdict}, as it does with SAMYA on."
    )
    fig = Figure(
        "tensegrity-unknown-not-zero",
        width=960,
        height=550,
        loop=14,
        title="Unknown feasibility is null, never 0",
        desc=desc,
    )
    heading(
        fig, "Unknown is not zero", "The same field, feasibility.recovered, in two real records"
    )

    def card(
        x: float,
        cls: str,
        tone_: str,
        dash: bool,
        title: str,
        sub: str,
        fields: list[tuple[str, str]],
        big: str,
        big_note: str,
        at: float,
        mark: str,
    ) -> None:
        fig.add(
            group(
                cls,
                box(x, 108, 430, 362, tone=tone_, dash=dash),
                text(x + 22, 142, title, size=19, weight=700, fill=ink(tone_)),
                text(x + 22, 166, sub, size=13, fill=P.muted, font="mono"),
            )
        )
        fig.appear(cls, at)
        for j, (k, v) in enumerate(fields):
            fy = 206 + j * 30
            fig.add(
                group(
                    f"{cls}f{j}",
                    text(x + 22, fy, k, size=15, fill=P.muted, font="mono"),
                    text(x + 160, fy, v, size=15, weight=700, fill=P.ink, font="mono"),
                )
            )
            fig.appear(f"{cls}f{j}", at + 0.5 + j * 0.25)
        fig.add(
            group(
                f"{cls}big",
                rect(x + 22, 350, 386, 62, fill=P.surface, stroke=strong(tone_), rx=10),
                text(x + 40, 393, "recovered", size=22, fill=P.muted, font="mono"),
                text(x + 200, 395, big, size=36, weight=800, fill=strong(tone_), font="mono"),
                text(x + 392, 388, mark, size=14, weight=700, fill=ink(tone_), anchor="end"),
            )
        )
        fig.pop(f"{cls}big", at + 2.0)
        fig.add(group(f"{cls}note", text(x + 22, 446, big_note, size=14, fill=ink(tone_))))
        fig.appear(f"{cls}note", at + 2.4)

    card(
        36,
        "off",
        "slate",
        True,
        "SAMYA switched off",
        "ANANKE_TENSEGRITY_DISABLE=samya",
        left,
        show(fo.recovered),
        "nothing was computed: unknown",
        0.4,
        "unknown",
    )
    card(
        494,
        "zero",
        "violet",
        False,
        "Mirror closed",
        "scenario-r6.json, the stale case",
        right,
        show(fz.recovered),
        f"computed by SAMYA, with its reason: {fz.decided_by}",
        3.2,
        "computed",
    )
    fig.add(
        group(
            "foot",
            text(
                36,
                514,
                f"The gate never reads feasibility: with SAMYA switched off the recovered "
                f"case still gates {off.gate.verdict}, as with SAMYA on.",
                size=15,
                fill=P.ink,
            ),
        )
    )
    fig.appear("foot", 6.4)
    return fig.render()


# ── a late decision event resolves to its own release ──────────────────────────────────────────


@figure("tensegrity-late-event-resolution")
def late_event_resolution() -> str:
    from realdata import load

    tr = two_releases()
    a, b, ev, v = tr["a"], tr["b"], tr["event"], tr["verified"]
    limit_a = load("requirements.json")["obligations"][0]["bound"]["limit"]
    limit_b = load("release-r8/requirements.json")["obligations"][0]["bound"]["limit"]
    expect(
        [(e.release_id, e.deployment_id) for e in tr["index"]]
        == [(a.release_id, a.deployment_id), (b.release_id, b.deployment_id)],
        "A is recorded before B",
    )
    expect(
        ev["bundle_sha256"] == a.authority.bundle_sha256 and ev["deployment_id"] == a.deployment_id,
        "the late event names release A's bundle and deployment",
    )
    expect(
        v.status == "verified" and v.release_id == a.release_id, "the late event verifies against A"
    )
    desc = (
        f"Release {a.release_id} (deployment {a.deployment_id}, bundle {short_digest(a.authority.bundle_sha256)}, "
        f"limit {limit_a}) is recorded first, then {b.release_id} (deployment {b.deployment_id}, bundle "
        f"{short_digest(b.authority.bundle_sha256)}, limit {limit_b}). Afterwards decision event {ev['event_id']} "
        f"arrives from {ev['deployment_id']} naming bundle {short_digest(ev['bundle_sha256'])}: current "
        f"{ev['current']}, requested {ev['requested_increment']}, action {ev['action']}. ananke tensegrity verify "
        f"--decision resolves it by its own bundle digest and deployment, not by the newest release: {v.target} "
        f"is {v.status} against {v.release_id}."
    )
    fig = Figure(
        "tensegrity-late-event-resolution",
        width=960,
        height=560,
        loop=15,
        title="A late decision event verifies against its own release",
        desc=desc,
    )
    heading(
        fig,
        "A late event finds its own release",
        "verify --decision resolves by the event's bundle digest and deployment, not by the newest release",
    )

    def release(x: float, cls: str, rec: Any, limit: int, tone_: str, at: float, n: int) -> None:
        match = (
            rec.authority.bundle_sha256 == ev["bundle_sha256"]
            and rec.deployment_id == ev["deployment_id"]
        )
        mfill, mweight = (P.lapis_ink, 700) if match else (P.ink, 400)
        fig.add(
            group(
                cls,
                box(x, 116, 270, 136, tone=tone_),
                text(
                    x + 18,
                    146,
                    f"{n}. recorded: {rec.release_id}",
                    size=18,
                    weight=700,
                    fill=ink(tone_),
                ),
                text(
                    x + 18,
                    174,
                    f"deployment {rec.deployment_id}",
                    size=14,
                    fill=mfill,
                    weight=mweight,
                    font="mono",
                ),
                text(
                    x + 18,
                    200,
                    f"bundle {short_digest(rec.authority.bundle_sha256)}",
                    size=14,
                    fill=mfill,
                    weight=mweight,
                    font="mono",
                ),
                text(x + 18, 226, f"limit_inclusive {limit}", size=14, fill=P.ink, font="mono"),
            )
        )
        fig.appear(cls, at)

    release(36, "relA", a, limit_a, "lapis", 0.4, 1)
    release(340, "relB", b, limit_b, "slate", 1.4, 2)
    # time axis
    fig.add(
        group(
            "axis",
            arrow(36, 318, 920, 318, stroke=P.slate, width=2),
            text(920, 344, "time", size=14, fill=P.muted, anchor="end"),
        )
    )
    fig.add(
        group("ta", circle(171, 318, 6, fill=P.lapis)),
        group("tb", circle(475, 318, 6, fill=P.slate)),
        group("te", circle(790, 318, 6, fill=P.ochre)),
    )
    fig.appear("ta", 0.4)
    fig.appear("tb", 1.4)
    fig.appear("te", 2.4)
    ex = 650
    fig.add(
        group(
            "event",
            box(ex, 116, 274, 136, tone="ochre"),
            text(
                ex + 18,
                146,
                f"3. arrives: {ev['event_id']}",
                size=18,
                weight=700,
                fill=ink("ochre"),
            ),
            text(
                ex + 18,
                174,
                f"deployment {ev['deployment_id']}",
                size=14,
                weight=700,
                fill=P.lapis_ink,
                font="mono",
            ),
            text(
                ex + 18,
                200,
                f"bundle {short_digest(ev['bundle_sha256'])}",
                size=14,
                weight=700,
                fill=P.lapis_ink,
                font="mono",
            ),
            text(
                ex + 18,
                226,
                f"{ev['current']} + {ev['requested_increment']}: {ev['action']}",
                size=14,
                fill=P.ink,
                font="mono",
            ),
        )
    )
    fig.appear("event", 2.4)
    # the event looks back, passes the newer release and lands on its own
    fig.add(group("hop", circle(171, 390, 9, fill=P.ochre)))
    fig.anim(
        "hop",
        [
            (0, "opacity:0;transform:translate(616px,0px)"),
            (3.4, "opacity:1;transform:translate(616px,0px)"),
            (4.4, "opacity:1;transform:translate(304px,0px)"),
            (4.9, "opacity:1;transform:translate(304px,0px)"),
            (5.9, "opacity:1;transform:translate(0px,0px)"),
            (fig.loop - 0.6, "opacity:1;transform:translate(0px,0px)"),
            (fig.loop, "opacity:0;transform:translate(0px,0px)"),
        ],
    )
    fig.last_event = max(fig.last_event, 5.9)
    fig.add(group("track", line(171, 390, 787, 390, stroke=P.ochre, width=2, dash="4 6")))
    fig.appear("track", 3.3)
    fig.add(
        group(
            "skip",
            text(
                475, 420, "other bundle, other deployment", size=14, fill=P.muted, anchor="middle"
            ),
        )
    )
    fig.appear("skip", 4.5)
    fig.add(
        group(
            "res",
            pill(36, 456, f"{v.status}", tone=tone(v.status), size=18),
            text(
                36 + pill_width(v.status, size=18) + 14,
                462,
                f"{v.target} against {v.release_id}",
                size=16,
                weight=700,
                fill=P.ink,
                font="mono",
            ),
            text(
                36,
                506,
                f"record seal {v.record_seal} · dhrithi {v.dhrithi_status} · deployment {v.deployment_id}",
                size=15,
                fill=P.muted,
            ),
        )
    )
    fig.pop("res", 6.1)
    return fig.render()


# ── a tampered record ───────────────────────────────────────────────────────────────────────────


@figure("tensegrity-tampered-record")
def tampered_record() -> str:
    t = tampered()
    clean, bad, rec = t["clean"], t["tampered"], t["record"]
    expect(
        clean.status == "verified" and bad.status == "integrity_conflict",
        "clean verifies, tampered does not",
    )
    expect(
        bad.record_seal == "verified",
        "the record seal itself still matches (only bundle.json changed)",
    )
    mism = next(f for f in bad.findings if f.code == "digest_mismatch")
    expect(
        mism.artifact == "bundle" and mism.expected["sha256"] == rec.authority.bundle_sha256,
        "the manifest still names the original bundle digest",
    )
    files = [p.path for p in rec.artifacts] + ["record.json", "dhrithi-manifest.json"]
    others = [f for f in files if f not in ("bundle.json", "dhrithi-manifest.json")]
    desc = (
        f"A record of release {rec.release_id} holds {', '.join(files)}. ananke tensegrity verify on the record as "
        f"written: {clean.status} (record seal {clean.record_seal}, dhrithi {clean.dhrithi_status}, samya "
        f"{clean.samya_status}). In a copy, bundle.json's limit_inclusive is changed from {t['limit_before']} to "
        f"{t['limit_after']} while the manifest keeps digest {short_digest(mism.expected['sha256'])}; the file now "
        f"hashes to {short_digest(mism.actual['sha256'])}. verify: {bad.status} (record seal {bad.record_seal}, "
        f"dhrithi {bad.dhrithi_status}, samya {bad.samya_status}), findings "
        + ", ".join(f"{f.code} ({f.artifact})" for f in bad.findings)
        + "."
    )
    fig = Figure(
        "tensegrity-tampered-record",
        width=960,
        height=650,
        loop=16,
        title="Verify catches one changed number in a stored record",
        desc=desc,
    )
    heading(
        fig,
        "One changed number, caught offline",
        "ananke tensegrity verify on a record as written, and on a copy with one limit raised",
    )

    def folder(x: float, cls: str, title: str, limit: int, at: float) -> None:
        fig.add(
            group(
                cls,
                rect(x, 108, 430, 238, fill=P.surface, stroke=P.line, rx=14),
                text(x + 20, 138, title, size=18, weight=700, fill=P.ink),
                text(x + 20, 166, "bundle.json", size=15, weight=700, fill=P.ink, font="mono"),
                text(x + 20, 190, "  limit_inclusive", size=15, fill=P.muted, font="mono"),
                text(
                    x + 20,
                    222,
                    "dhrithi-manifest.json",
                    size=15,
                    weight=700,
                    fill=P.ink,
                    font="mono",
                ),
                text(
                    x + 20,
                    246,
                    f"  bundle {short_digest(mism.expected['sha256'])}",
                    size=15,
                    fill=P.muted,
                    font="mono",
                ),
                *(
                    text(x + 20, 280 + 22 * j, ln, size=13, fill=P.muted, font="mono")
                    for j, ln in enumerate(wrap_list("and ", others, 46))
                ),
            )
        )
        fig.appear(cls, at)

    folder(36, "fa", "The record as written", t["limit_before"], 0.4)
    folder(494, "fb", "A copy, one number changed", t["limit_after"], 0.4)
    fig.add(
        text(36 + 210, 190, str(t["limit_before"]), size=17, weight=800, fill=P.ink, font="mono")
    )
    fig.add(
        text(
            494 + 210,
            190,
            str(t["limit_before"]),
            size=17,
            weight=800,
            fill=P.ink,
            font="mono",
            cls="oldv",
        )
    )
    fig.rules.append(".oldv{opacity:0}")
    fig.anim(
        "oldv", [(0, "opacity:1"), (3.0, "opacity:1"), (3.3, "opacity:0"), (fig.loop, "opacity:0")]
    )
    fig.add(
        group(
            "newv",
            rect(494 + 202, 172, 30, 26, fill=P.clay_soft, stroke=P.clay, rx=6),
            text(
                494 + 210,
                190,
                str(t["limit_after"]),
                size=17,
                weight=800,
                fill=ink("clay"),
                font="mono",
            ),
            text(
                494 + 244,
                190,
                f"sha256 {short_digest(mism.actual['sha256'], 8)}",
                size=13,
                fill=ink("clay"),
                font="mono",
            ),
        )
    )
    fig.pop("newv", 3.3)

    def result(x: float, cls: str, v: Any, at: float) -> None:
        fig.add(
            group(
                cls,
                pill(x, 384, v.status, tone=tone(v.status), size=18),
                text(x, 428, f"record seal {v.record_seal}", size=15, fill=P.ink),
                text(
                    x,
                    452,
                    f"dhrithi {v.dhrithi_status}",
                    size=15,
                    weight=700 if v.dhrithi_status != "verified" else 400,
                    fill=ink(tone(v.dhrithi_status)),
                ),
                text(x, 476, f"samya {v.samya_status}", size=15, fill=P.ink),
            )
        )
        fig.pop(cls, at)

    result(36, "ra", clean, 1.6)
    result(494, "rb", bad, 4.6)
    fig.add(
        group(
            "finds",
            rect(
                494,
                496,
                430,
                32 + 22 * len(bad.findings),
                fill=P.clay_soft,
                stroke=P.clay,
                rx=12,
                dash="6 5",
            ),
            text(512, 520, "findings (all from dhrithi)", size=14, weight=700, fill=ink("clay")),
            *[
                text(
                    512,
                    544 + 22 * j,
                    f"{f.code} · {f.artifact}",
                    size=14,
                    fill=ink("clay"),
                    font="mono",
                )
                for j, f in enumerate(bad.findings)
            ],
        )
    )
    fig.appear("finds", 5.4)
    fig.add(
        group(
            "note",
            text(36, 522, "Nothing is recomputed: the digests", size=14, fill=P.muted),
            text(36, 544, "Dhrithi listed when the record was", size=14, fill=P.muted),
            text(36, 566, "written are checked against the files.", size=14, fill=P.muted),
        )
    )
    fig.appear("note", 6.0)
    return fig.render()
