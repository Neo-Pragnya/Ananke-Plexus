# Ported from the Dhrithi docs figure kit (Dhrithi/scripts/docs_figures/svgkit.py, MIT, Neo Pragnya).
# Local changes for Ananke Plexus: marked "local change" below (a violet tone for SAMYA's simulated evidence comes
# from palette.py; Figure.render accepts the card colours from the palette unchanged).
"""Small helpers that write self-contained, CSS-animated SVG figures.

A figure is drawn in its **finished** state. Animation only adds keyframes that start from an earlier state and
arrive at the drawn one, so with ``prefers-reduced-motion`` (or ``<img src="x.svg#static">``) the reader sees the
complete, correct picture. No script, no event attributes, no external references: ``checker.check_svg`` refuses
a file that has any.

    fig = Figure("canonical-bytes", width=960, height=420, loop=14,
                 title="Two spellings, one digest", desc="...what the finished picture shows, in words...")
    fig.add(box(40, 60, 300, 90, tone="lapis"), text(60, 110, "contract.json", size=20, weight=700))
    fig.add(group("tok", circle(400, 105, 9, fill=P.ochre)))
    fig.travel("tok", at=2.0, dur=1.2, dx=-200)      # slides in from 200 px to the left
    fig.appear("digest", at=4.0)                      # fades in at 4 s and stays until the loop restarts
    svg_text = fig.render()

Times are seconds on one shared loop of ``loop`` seconds. Every element is visible from the end of its
animation until ``loop - 0.6`` (the reset), and ``render`` refuses a timeline that leaves less than ``HOLD``
seconds of finished picture before the reset.
"""

from __future__ import annotations

import html
from collections.abc import Iterable

from palette import TONES, P

SANS = "Inter,ui-sans-serif,system-ui,-apple-system,'Segoe UI',sans-serif"
MONO = "'JetBrains Mono','SFMono-Regular',Menlo,Consolas,monospace"
SERIF = "'Source Serif 4','Iowan Old Style',Georgia,serif"
HOLD = 3.0  # seconds of finished picture before the loop resets
RESET = 0.6  # seconds the reset takes at the end of each loop
MIN_TEXT = 13  # px at natural width


def expect(condition: object, what: str) -> None:
    """Stop the build when a fact a figure relies on is no longer true (a figure must never draw a stale story)."""
    if not condition:
        raise ValueError(f"figure assumption no longer holds: {what}")


def num(v: float) -> str:
    """A fixed, platform-independent number format: at most two decimals, no trailing zeros."""
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def esc(s: str) -> str:
    """Escape text content."""
    return html.escape(s, quote=False)


def attr(s: str) -> str:
    """Escape an attribute value."""
    return html.escape(s, quote=True)


def _cls(cls: str | None) -> str:
    return f' class="{attr(cls)}"' if cls else ""


def text(
    x: float,
    y: float,
    s: str,
    *,
    size: float = 16,
    weight: int = 400,
    fill: str = P.ink,
    anchor: str = "start",
    font: str = "sans",
    cls: str | None = None,
    italic: bool = False,
) -> str:
    """One line of real, escaped text. ``font`` is sans, mono or serif. Sizes below 13 px are refused."""
    if size < MIN_TEXT:
        raise ValueError(f"text {s!r}: {size}px is below the {MIN_TEXT}px minimum")
    family = {"sans": SANS, "mono": MONO, "serif": SERIF}[font]
    style = ' font-style="italic"' if italic else ""
    space = ' xml:space="preserve"' if "  " in s else ""
    return (
        f'<text x="{num(x)}" y="{num(y)}" font-family="{attr(family)}" font-size="{num(size)}" '
        f'font-weight="{weight}" fill="{fill}" text-anchor="{anchor}"{style}{space}{_cls(cls)}>{esc(s)}</text>'
    )


def rect(
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill: str = "none",
    stroke: str = "none",
    width: float = 1.5,
    rx: float = 10,
    dash: str | None = None,
    cls: str | None = None,
) -> str:
    """A rectangle; ``dash`` like ``"6 5"`` draws a dashed outline (used for missing or refused things)."""
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<rect x="{num(x)}" y="{num(y)}" width="{num(w)}" height="{num(h)}" rx="{num(rx)}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{num(width)}"{d}{_cls(cls)}/>'
    )


def box(
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    tone: str = "slate",
    dash: bool = False,
    cls: str | None = None,
) -> str:
    """A soft-filled card in one of the palette tones (lapis, ochre, sage, slate, clay)."""
    strong, soft, _ = TONES[tone]
    return rect(
        x, y, w, h, fill=soft, stroke=strong, width=2, rx=12, dash="7 6" if dash else None, cls=cls
    )


def ink(tone: str) -> str:
    """The readable text colour on a tone's soft fill."""
    return TONES[tone][2]


def strong(tone: str) -> str:
    """A tone's strong colour (marks, arrows, outlines)."""
    return TONES[tone][0]


def line(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke: str = P.slate,
    width: float = 2,
    dash: str | None = None,
    cls: str | None = None,
) -> str:
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<line x1="{num(x1)}" y1="{num(y1)}" x2="{num(x2)}" y2="{num(y2)}" stroke="{stroke}" '
        f'stroke-width="{num(width)}" stroke-linecap="round"{d}{_cls(cls)}/>'
    )


def path(
    d: str,
    *,
    stroke: str = P.slate,
    width: float = 2,
    fill: str = "none",
    dash: str | None = None,
    cls: str | None = None,
) -> str:
    da = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<path d="{attr(d)}" fill="{fill}" stroke="{stroke}" stroke-width="{num(width)}" '
        f'stroke-linecap="round" stroke-linejoin="round"{da}{_cls(cls)}/>'
    )


def arrow(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke: str = P.slate,
    width: float = 2,
    dash: str | None = None,
    cls: str | None = None,
) -> str:
    """A straight arrow with a drawn head (no markers, so no url() references)."""
    import math

    ang = math.atan2(y2 - y1, x2 - x1)
    hx1, hy1 = x2 - 10 * math.cos(ang - 0.45), y2 - 10 * math.sin(ang - 0.45)
    hx2, hy2 = x2 - 10 * math.cos(ang + 0.45), y2 - 10 * math.sin(ang + 0.45)
    body = line(x1, y1, x2, y2, stroke=stroke, width=width, dash=dash)
    head = path(
        f"M{num(hx1)} {num(hy1)} L{num(x2)} {num(y2)} L{num(hx2)} {num(hy2)}",
        stroke=stroke,
        width=width,
    )
    return group(cls, body, head) if cls else body + head


def circle(
    cx: float,
    cy: float,
    r: float,
    *,
    fill: str = P.ochre,
    stroke: str = "none",
    width: float = 2,
    cls: str | None = None,
) -> str:
    return (
        f'<circle cx="{num(cx)}" cy="{num(cy)}" r="{num(r)}" fill="{fill}" stroke="{stroke}" '
        f'stroke-width="{num(width)}"{_cls(cls)}/>'
    )


def tick(cx: float, cy: float, *, r: float = 11, tone: str = "sage", cls: str | None = None) -> str:
    """A filled circle with a check mark (passed, covered, accepted)."""
    s = strong(tone)
    mark = path(f"M{num(cx - 5)} {num(cy)} l3.6 3.8 l6.6 -7.4", stroke=P.surface, width=2.6)
    return group(cls, circle(cx, cy, r, fill=s), mark)


def cross(
    cx: float, cy: float, *, r: float = 11, tone: str = "clay", cls: str | None = None
) -> str:
    """A filled circle with a cross (refused, missing, failed)."""
    s = strong(tone)
    m = path(
        f"M{num(cx - 4.5)} {num(cy - 4.5)} L{num(cx + 4.5)} {num(cy + 4.5)} M{num(cx + 4.5)} {num(cy - 4.5)} "
        f"L{num(cx - 4.5)} {num(cy + 4.5)}",
        stroke=P.surface,
        width=2.6,
    )
    return group(cls, circle(cx, cy, r, fill=s), m)


def group(cls: str | None, *children: str, transform: str | None = None) -> str:
    t = f' transform="{attr(transform)}"' if transform else ""
    return f"<g{_cls(cls)}{t}>{''.join(children)}</g>"


def pill(
    x: float,
    y: float,
    s: str,
    *,
    tone: str = "slate",
    size: float = 15,
    cls: str | None = None,
    mono: bool = True,
) -> str:
    """A rounded label sized to its text (monospace width estimate), left edge at x, baseline centred on y."""
    strong_c, soft, ink_c = TONES[tone]
    cw = size * (0.6 if mono else 0.56)
    w = len(s) * cw + 20
    h = size + 14
    return group(
        cls,
        rect(x, y - h / 2, w, h, fill=soft, stroke=strong_c, width=1.5, rx=h / 2),
        text(
            x + 10,
            y + size * 0.35,
            s,
            size=size,
            weight=600,
            fill=ink_c,
            font="mono" if mono else "sans",
        ),
    )


def pill_width(s: str, *, size: float = 15, mono: bool = True) -> float:
    return len(s) * size * (0.6 if mono else 0.56) + 20


def short_digest(d: str, n: int = 12) -> str:
    """The first n hex characters of a digest followed by an ellipsis (the real prefix, never rewritten)."""
    return d[:n] + "…"


class Figure:
    """One animated figure. Add drawn parts with ``add``; animate classes with ``appear``/``travel``/``grow``."""

    def __init__(
        self, name: str, *, width: int, height: int, loop: float, title: str, desc: str
    ) -> None:
        if not 960 <= width <= 1200:
            raise ValueError(f"{name}: natural width {width} is outside 960-1200")
        if not 8 <= loop <= 20:
            raise ValueError(f"{name}: loop {loop}s is outside 8-20 s")
        self.name, self.width, self.height, self.loop = name, width, height, float(loop)
        self.title, self.desc = title, desc
        self.parts: list[str] = []
        self.rules: list[str] = []
        self.last_event = 0.0
        self._n = 0

    @property
    def fade(self) -> float:
        return self.loop - RESET

    def add(self, *parts: str) -> Figure:
        self.parts.extend(parts)
        return self

    def anim(
        self, cls: str, frames: Iterable[tuple[float, str]], *, origin: str | None = None
    ) -> None:
        """Raw keyframes for elements of class ``cls``: ``[(seconds, "css declarations"), ...]``."""
        self._n += 1
        name = f"{self.name.replace('-', '_')}_{self._n}"
        pct = []
        for t, decl in frames:
            p = max(0.0, min(100.0, 100.0 * t / self.loop))
            pct.append(f"{p:.3f}%{{{decl}}}")
        self.rules.append(f"@keyframes {name}{{{''.join(pct)}}}")
        extra = f";transform-box:fill-box;transform-origin:{origin}" if origin else ""
        self.rules.append(
            f".{cls}{{animation:{name} {num(self.loop)}s linear infinite both{extra}}}"
        )

    def _mark(self, t: float) -> None:
        self.last_event = max(self.last_event, t)

    def appear(self, cls: str, at: float, dur: float = 0.4) -> None:
        """Hidden until ``at``, fades in over ``dur``, stays until the reset."""
        self._mark(at + dur)
        self.anim(
            cls,
            [
                (0, "opacity:0"),
                (at, "opacity:0"),
                (at + dur, "opacity:1"),
                (self.fade, "opacity:1"),
                (self.loop, "opacity:0"),
            ],
        )

    def disappear(self, cls: str, at: float, dur: float = 0.4) -> None:
        """Visible from the start, fades out at ``at``. The drawn (finished) state must then be hidden:
        give the element ``opacity="0"`` yourself; the keyframes show it before ``at``."""
        self._mark(at + dur)
        self.anim(
            cls,
            [
                (0, "opacity:1"),
                (at, "opacity:1"),
                (at + dur, "opacity:0"),
                (self.loop, "opacity:0"),
            ],
        )

    def travel(
        self,
        cls: str,
        at: float,
        dur: float,
        dx: float = 0,
        dy: float = 0,
        *,
        show_at: float | None = None,
    ) -> None:
        """Moves from (drawn position - (dx, dy)) to the drawn position between ``at`` and ``at + dur``.
        Hidden before ``show_at`` (default: ``at``)."""
        s = at if show_at is None else show_at
        self._mark(at + dur)
        off = f"translate({num(-dx)}px,{num(-dy)}px)"
        self.anim(
            cls,
            [
                (0, f"opacity:0;transform:{off}"),
                (max(0.0, s - 0.01), f"opacity:0;transform:{off}"),
                (s, f"opacity:1;transform:{off}"),
                (at, f"opacity:1;transform:{off}"),
                (at + dur, "opacity:1;transform:translate(0px,0px)"),
                (self.fade, "opacity:1;transform:translate(0px,0px)"),
                (self.loop, f"opacity:0;transform:{off}"),
            ],
        )

    def grow(
        self, cls: str, at: float, dur: float, *, axis: str = "x", origin: str = "left center"
    ) -> None:
        """Scales from 0 to the drawn size along ``axis`` (a bar filling to its value)."""
        f = "scaleX" if axis == "x" else "scaleY"
        self._mark(at + dur)
        self.anim(
            cls,
            [
                (0, f"transform:{f}(0)"),
                (at, f"transform:{f}(0)"),
                (at + dur, f"transform:{f}(1)"),
                (self.fade, f"transform:{f}(1)"),
                (self.loop, f"transform:{f}(0)"),
            ],
            origin=origin,
        )

    def pop(self, cls: str, at: float, dur: float = 0.35) -> None:
        """Appears with a small scale-up (a seal, a tick, a verdict)."""
        self._mark(at + dur)
        self.anim(
            cls,
            [
                (0, "opacity:0;transform:scale(.4)"),
                (at, "opacity:0;transform:scale(.4)"),
                (at + dur, "opacity:1;transform:scale(1)"),
                (self.fade, "opacity:1;transform:scale(1)"),
                (self.loop, "opacity:0;transform:scale(.4)"),
            ],
            origin="center",
        )

    def flash(self, cls: str, at: float, dur: float = 1.2) -> None:
        """A highlight visible only between ``at`` and ``at + dur`` (drawn with ``opacity="0"``: absent when still)."""
        self._mark(at + dur)
        self.anim(
            cls,
            [
                (0, "opacity:0"),
                (at, "opacity:0"),
                (at + 0.15, "opacity:1"),
                (at + dur - 0.2, "opacity:1"),
                (at + dur, "opacity:0"),
                (self.loop, "opacity:0"),
            ],
        )

    def render(self) -> str:
        if self.last_event + HOLD > self.fade + 1e-9:
            raise ValueError(
                f"{self.name}: last change at {self.last_event:.2f}s leaves less than {HOLD}s of finished "
                f"picture before the reset at {self.fade:.2f}s; lengthen the loop or start earlier"
            )
        style = (
            "<style>"
            + "".join(self.rules)
            + "@media (prefers-reduced-motion: reduce){*{animation:none!important}}"
            + "#static:target~*,#static:target~* *{animation:none!important}"
            + "</style>"
        )
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
            f'width="{self.width}" height="{self.height}" role="img" aria-labelledby="{self.name}-t {self.name}-d">'
            f'<title id="{self.name}-t">{esc(self.title)}</title><desc id="{self.name}-d">{esc(self.desc)}</desc>'
            f"{style}"
            f'<g id="static"/>'
            f'<rect width="{self.width}" height="{self.height}" rx="16" fill="{P.bg}" stroke="{P.line}" stroke-width="2"/>'
            + "".join(self.parts)
            + "</svg>\n"
        )


def heading(fig: Figure, title: str, subtitle: str | None = None) -> None:
    """The standard figure heading: a serif title and an optional one-line subtitle."""
    fig.add(text(36, 50, title, size=26, weight=700, font="serif"))
    if subtitle:
        fig.add(text(36, 80, subtitle, size=16, fill=P.muted))
