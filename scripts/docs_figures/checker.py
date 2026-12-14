# Ported from the Dhrithi docs figure kit (Dhrithi/scripts/docs_figures/checker.py, MIT, Neo Pragnya).
# Local changes: none in the rules; this header.
"""Refuses an SVG that could run code, load anything from outside, or break the figure rules.

    python checker.py docs/assets/figures/*.svg docs/assets/flows/*.svg

Rules (from scripts/docs_figures/README.md):
- well-formed XML, root <svg> with a viewBox whose width is 960-1200;
- a non-empty <title> and <desc>;
- no <script>, <foreignObject>, <image>, <a>, <iframe>, <use>, no on* event attributes;
- no href except an in-document "#id"; no url() except url(#id); no @import; no http:, https: or data: anywhere
  (the SVG namespace declaration aside);
- a prefers-reduced-motion rule;
- every font size at least 13 px;
- figures (not walkthroughs): every animation loop lasts 8-20 s.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
FORBIDDEN_TAGS = {
    "script",
    "foreignObject",
    "image",
    "a",
    "iframe",
    "use",
    "audio",
    "video",
    "object",
    "embed",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def check_svg(text: str, name: str, *, kind: str = "figure") -> list[str]:
    """Problems found in one SVG document (empty list: the file passes). ``kind`` is figure or flow."""
    problems: list[str] = []
    try:
        root = ET.fromstring(text)  # noqa: S314 - our own generated file, no entities
    except ET.ParseError as exc:
        return [f"{name}: not well-formed XML ({exc})"]
    if _local(root.tag) != "svg":
        problems.append(f"{name}: root element is <{_local(root.tag)}>, not <svg>")
    vb = (root.get("viewBox") or "").split()
    if len(vb) != 4:
        problems.append(f"{name}: no viewBox")
    elif not 960 <= float(vb[2]) <= 1200:
        problems.append(f"{name}: natural width {vb[2]} is outside 960-1200")
    children = {_local(c.tag): c for c in root}
    for need in ("title", "desc"):
        el = children.get(need)
        if el is None or not (el.text or "").strip():
            problems.append(f"{name}: missing or empty <{need}>")
    for el in root.iter():
        tag = _local(el.tag)
        if tag in FORBIDDEN_TAGS:
            problems.append(f"{name}: forbidden element <{tag}>")
        for key, value in el.attrib.items():
            k = _local(key)
            if k.lower().startswith("on"):
                problems.append(f"{name}: event attribute {k} on <{tag}>")
            if k == "href" and not value.startswith("#"):
                problems.append(f"{name}: external href {value!r} on <{tag}>")
            if k == "font-size" and float(value) < 13:
                problems.append(f"{name}: font-size {value} on <{tag}> is below 13 px")
    body = text.replace(f'xmlns="{SVG_NS}"', "")
    for bad in ("http:", "https:", "data:", "@import", "javascript:"):
        if bad in body:
            problems.append(f"{name}: contains {bad!r}")
    for ref in re.findall(r"url\(([^)]*)\)", body):
        if not ref.strip().strip("'\"").startswith("#"):
            problems.append(f"{name}: external url({ref})")
    for size in re.findall(r"font-size\s*:\s*([0-9.]+)px", body):
        if float(size) < 13:
            problems.append(f"{name}: CSS font-size {size}px is below 13 px")
    if "prefers-reduced-motion" not in body:
        problems.append(f"{name}: no prefers-reduced-motion rule")
    if kind == "figure":
        for dur in sorted(set(re.findall(r"animation:[a-zA-Z0-9_-]+ ([0-9.]+)s", body))):
            if not 8 <= float(dur) <= 20:
                problems.append(f"{name}: animation loop {dur}s is outside 8-20 s")
    return problems


def main(argv: list[str]) -> int:
    bad = 0
    for arg in argv:
        p = Path(arg)
        kind = "flow" if p.parent.name == "flows" else "figure"
        for problem in check_svg(p.read_text(encoding="utf-8"), str(p), kind=kind):
            print(problem)
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
