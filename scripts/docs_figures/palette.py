# Ported from the Dhrithi docs figure kit (Dhrithi/scripts/docs_figures/palette.py, MIT, Neo Pragnya).
# Local changes for Ananke Plexus: the values come from website/src/styles/ananke.css (light :root block, and the
# dark block for the terminal panel's text colours); the five colour meanings are mapped onto Plexus's palette
# (royal, gold, jade, deny, neutral); check_palette() checks both blocks.
"""The figure palette, copied from the site's theme layer (website/src/styles/ananke.css).

Figures draw on their own solid card in the light colours, so a figure reads the same on GitHub (light or dark),
on PyPI and on the site. Terminal walkthroughs draw a night panel whose text uses the dark theme's colours.
``check_palette()`` compares every value with the CSS file; the figure check fails when the theme changes and this
file does not.
"""

from __future__ import annotations

import re
from pathlib import Path

THEME_CSS = Path(__file__).resolve().parents[2] / "website" / "src" / "styles" / "ananke.css"

# CSS custom property (without the leading --) -> value, from the light `:root { ... }` block.
PALETTE: dict[str, str] = {
    "bg": "#f4f7fc",
    "bg-2": "#e9f0fa",
    "surface": "#ffffff",
    "surface-2": "#f0f4fb",
    "ink": "#0b1b3f",
    "muted": "#475676",
    "line": "#d8e2f1",
    "brand": "#0b1b3f",
    "link": "#1c3fae",
    "code-bg": "#eef3fb",
    "night": "#071331",
    "night-2": "#0f2563",
    "gold": "#d4a541",
    "gold-bright": "#f0cf7a",
    "gold-soft": "#f8f0dc",
    "gold-ink": "#74500c",
    "royal": "#2f5be7",
    "royal-soft": "#e4ebfd",
    "royal-ink": "#1c3fae",
    "jade": "#1fae9c",
    "jade-soft": "#dcf4f0",
    "jade-ink": "#0a675b",
    "violet": "#7c5ce6",
    "violet-soft": "#ece7fd",
    "violet-ink": "#4a2db0",
    "deny": "#a3223a",
    "deny-soft": "#fde4e8",
}

# From the dark `:root[data-theme="dark"] { ... }` block: text colours that read on the night terminal panel.
DARK: dict[str, str] = {
    "ink": "#eef3ff",
    "muted": "#a7b4d6",
    "link": "#a8c0ff",
    "ok": "#8ce6d9",
    "warn": "#ffc08a",
    "deny": "#ffb3c0",
}


class P:
    """Attribute access by role. The role names are the kit's (shared with the Dhrithi kit):

    lapis = royal (the record or line that holds), ochre = gold (a limit, the focus of the moment),
    sage = jade (accepted, pass), clay = deny (refused, missing, fail), slate = neutral (not assessed, waiting).
    """

    bg = PALETTE["bg"]
    bg_2 = PALETTE["bg-2"]
    surface = PALETTE["surface"]
    surface_2 = PALETTE["surface-2"]
    ink = PALETTE["ink"]
    muted = PALETTE["muted"]
    line = PALETTE["line"]
    brand = PALETTE["brand"]
    code_bg = PALETTE["code-bg"]
    night = PALETTE["night"]
    lapis = PALETTE["royal"]
    lapis_soft = PALETTE["royal-soft"]
    lapis_ink = PALETTE["royal-ink"]
    ochre = PALETTE["gold"]
    ochre_soft = PALETTE["gold-soft"]
    ochre_ink = PALETTE["gold-ink"]
    sage = PALETTE["jade"]
    sage_soft = PALETTE["jade-soft"]
    sage_ink = PALETTE["jade-ink"]
    slate = PALETTE["muted"]
    slate_soft = PALETTE["surface-2"]
    slate_ink = PALETTE["muted"]
    clay = PALETTE["deny"]
    clay_soft = PALETTE["deny-soft"]
    clay_ink = PALETTE["deny"]
    violet = PALETTE["violet"]
    violet_soft = PALETTE["violet-soft"]
    violet_ink = PALETTE["violet-ink"]


# Meaning of colour, used the same way in every figure:
#   lapis (royal)  - the record or line that holds (a contract, a passing gate, a sealed record)
#   ochre (gold)   - a limit, a boundary, the focus of the moment
#   sage (jade)    - accepted, verified, pass
#   clay (deny)    - refused, missing, fail (drawn dashed where it is a path)
#   slate          - neutral, not assessed, waiting
#   violet         - SAMYA's simulated evidence (feasibility), kept apart from the gate
TONES: dict[str, tuple[str, str, str]] = {
    # tone -> (strong, soft fill, ink on soft)
    "lapis": (P.lapis, P.lapis_soft, P.lapis_ink),
    "ochre": (P.ochre, P.ochre_soft, P.ochre_ink),
    "sage": (P.sage, P.sage_soft, P.sage_ink),
    "slate": (P.slate, P.slate_soft, P.slate_ink),
    "clay": (P.clay, P.clay_soft, P.clay_ink),
    "violet": (P.violet, P.violet_soft, P.violet_ink),
}

# Terminal walkthrough theme (term_flow keys): a night panel on the light card, like the site's code panels.
TERM_THEME: dict[str, str] = {
    "bg": P.bg,
    "panel": P.night,
    "bar": PALETTE["night-2"],
    "ink": DARK["ink"],
    "muted": DARK["muted"],
    "accent": PALETTE["gold-bright"],
    "accent2": DARK["link"],
    "ok": DARK["ok"],
    "warn": DARK["warn"],
    "err": DARK["deny"],
    "card": P.surface,
    "card_on": P.lapis_soft,
    "line": P.line,
    "title": P.ink,
    "card_muted": P.muted,
}


def _block(css: str, selector: str) -> dict[str, str] | None:
    m = re.search(re.escape(selector) + r"\s*\{(.*?)\}", css, re.S)
    if m is None:
        return None
    return {
        k: v.lower()
        for k, v in re.findall(r"--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,8})\s*;", m.group(1))
    }


def check_palette(css_path: Path = THEME_CSS) -> list[str]:
    """Differences between the palette here and the site's CSS (empty when they agree)."""
    css = css_path.read_text(encoding="utf-8")
    problems = []
    for selector, table in ((":root", PALETTE), (':root[data-theme="dark"]', DARK)):
        found = _block(css, selector)
        if found is None:
            problems.append(f"{css_path.name}: no {selector} block")
            continue
        for key, value in sorted(table.items()):
            if found.get(key) != value:
                problems.append(
                    f"palette {key} ({selector}): figures use {value}, {css_path.name} has {found.get(key)}"
                )
    return problems
