#!/usr/bin/env python3
"""Browser ground truth for the motion sampler — a manual calibration, not a CI test.

The frame sampler *simulates* what a browser does with CSS animations (resvg renders the base
state only). This script freezes real animations inside headless Chromium and compares the
result with `bake()` for the three things the sampler can get wrong:

1. **easing/interpolation** — a translate track, compared on the element's left edge;
2. **transform origin** — a rotate track about the centre, compared on the rendered box;
3. **draw-on length** — `path.getTotalLength()` vs the path-length integration.

The predecessor's browser test only covered (1) with `translateX`, which is origin-invariant —
it never exercised (2), and it had no (3). Run this after changing `ops/motion_sample.py` or
`ops/paths.py`:

    python3 scripts/motion-browser-truth.py

Chromium is discovered in PATH, then the Playwright cache (~/.cache/ms-playwright). Exit code
is non-zero when a comparison is outside tolerance.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import inkex  # noqa: E402

from svg_mcp.model.document import Document  # noqa: E402
from svg_mcp.ops.motion import add_animation  # noqa: E402
from svg_mcp.ops.motion_sample import bake_tree  # noqa: E402
from svg_mcp.ops.paths import path_length  # noqa: E402

TIMES = (0.0, 0.5, 1.0, 1.5)
DURATION = 2.0
TOLERANCE_PX = 0.5


def _chromium() -> str | None:
    for name in ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    cache = Path(os.environ.get("HOME", "~")).expanduser() / ".cache/ms-playwright"
    if cache.is_dir():
        candidates = sorted(cache.glob("chromium-*/chrome-linux*/chrome"))
        if candidates:
            return str(candidates[-1])
    return None


def _fixture() -> tuple[Document, list[str]]:
    """A translate, a rotate and a draw-on path, each on a distinct node."""
    doc = Document.create(400, 200)
    translate = doc.svg.add(inkex.Rectangle.new(10, 20, 40, 30))
    translate.set_id("tx")
    rotate = doc.svg.add(inkex.Rectangle.new(200, 20, 40, 30))
    rotate.set_id("rot")
    # The sampler's "center" origin is CSS transform-box: fill-box + transform-origin: center;
    # declare it on the node too, so the browser compares against the same contract.
    rotate.style["transform-box"] = "fill-box"
    rotate.style["transform-origin"] = "center"
    draw = doc.svg.add(inkex.PathElement(d="M 10 150 C 40 100 120 200 200 150"))
    draw.set_id("draw")
    draw.style["stroke"] = "#1a1a1a"
    draw.style["fill"] = "none"

    add_animation(
        doc,
        targets="tx",
        keyframes=[
            {"offset": 0, "properties": {"transform": "translateX(0px)"}},
            {"offset": 1, "properties": {"transform": "translateX(100px)"}},
        ],
        duration=DURATION,
        easing="linear",
    )
    add_animation(
        doc,
        targets="rot",
        keyframes=[
            {"offset": 0, "properties": {"transform": "rotate(0deg)"}},
            {"offset": 1, "properties": {"transform": "rotate(90deg)"}},
        ],
        duration=DURATION,
        easing="linear",
        transform_origin="center",
    )
    add_animation(doc, targets="draw", duration=DURATION, dash="auto")
    return doc, ["tx", "rot"]


def _harness(svg: str) -> str:
    """An HTML page that freezes each animation at each time through the WAAPI."""
    return f"""<!doctype html>
<meta charset="utf-8">
<style>html,body{{margin:0;padding:0;background:#fff}}</style>
{svg}
<pre id="out"></pre>
<script>
const times = {json.dumps(list(TIMES))};
const ids = {json.dumps(["tx", "rot"])};
const out = [];
for (const id of ids) {{
  const el = document.getElementById(id);
  for (const t of times) {{
    for (const animation of el.getAnimations()) {{
      animation.pause();
      animation.currentTime = t * 1000;
    }}
    void el.getBoundingClientRect();
    const rect = el.getBoundingClientRect();
    const computed = getComputedStyle(el).transform;
    out.push(["TRUTH", id, t, rect.left, rect.top, rect.width, rect.height, computed].join("|"));
  }}
}}
const path = document.getElementById("draw");
out.push(["TRUTH", "draw-length", 0, 0, 0, 0, 0, path.getTotalLength()].join("|"));
document.getElementById("out").textContent = out.join("\\n");
</script>
"""


def _browser(
    chrome: str, svg: str
) -> dict[str, list[tuple[float, float, float, float, float, str]]]:
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "truth.html"
        page.write_text(_harness(svg), encoding="utf-8")
        result = subprocess.run(
            [
                chrome,
                "--headless",
                "--disable-gpu",
                "--no-sandbox",
                "--virtual-time-budget=2000",
                "--dump-dom",
                page.as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    rows: dict[str, list[tuple[float, float, float, float, float, str]]] = {}
    for line in result.stdout.splitlines():
        if "TRUTH|" not in line:
            continue
        _, name, time, left, top, width, height, extra = line.split("|")
        rows.setdefault(name, []).append(
            (float(time), float(left), float(top), float(width), float(height), extra)
        )
    return rows


def _world_rect(element: object) -> tuple[float, float, float, float]:
    # bounding_box() is in the PARENT's space (own transform applied); ancestors remain.
    box = element.bounding_box()  # type: ignore[attr-defined]
    parent = element.getparent()  # type: ignore[attr-defined]
    ctm = parent.composed_transform() if parent is not None else inkex.Transform()
    points = [
        ctm.apply_to_point(corner)
        for corner in (
            (box.left, box.top),
            (box.right, box.top),
            (box.left, box.bottom),
            (box.right, box.bottom),
        )
    ]
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _baked(doc: Document, time: float, node_id: str) -> tuple[float, float, float, float]:
    root, _notes = bake_tree(doc, time)
    return _world_rect(root.getElementById(node_id))


def main() -> int:
    chrome = _chromium()
    if chrome is None:
        print(
            "no Chromium found (PATH or ~/.cache/ms-playwright); this check is manual and "
            "optional, so nothing was compared",
            file=sys.stderr,
        )
        return 0
    doc, ids = _fixture()
    svg = doc.to_svg()
    rows = _browser(chrome, svg)
    failures = 0

    print(f"{'case':>4} {'t':>4} {'browser left':>13} {'sampler left':>13} {'error':>7}")
    for node_id in ids:
        for time, left, top, width, height, _transform in rows.get(node_id, []):
            our_left, our_top, our_width, our_height = _baked(doc, time, node_id)
            error = max(
                abs(left - our_left),
                abs(top - our_top),
                abs(width - our_width),
                abs(height - our_height),
            )
            mark = "  ok" if error <= TOLERANCE_PX else "FAIL"
            failures += 0 if error <= TOLERANCE_PX else 1
            print(
                f"{node_id:>4} {time:>4.1f} {left:>13.2f} {our_left:>13.2f} {error:>7.2f} {mark}"
            )

    browser_length = float(rows["draw-length"][0][5].split("<")[0])
    element = doc.svg.getElementById("draw")
    our_length = path_length(element)
    relative = abs(our_length - browser_length) / browser_length
    mark = "  ok" if relative <= 1e-3 else "FAIL"
    failures += 0 if relative <= 1e-3 else 1
    print(
        f" draw  len {browser_length:>13.2f} {our_length:>13.2f} "
        f"{relative * 100:>6.3f}% {mark}"
    )
    if math.isnan(relative):
        return 1
    print("all comparisons within tolerance" if failures == 0 else f"{failures} mismatch(es)")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
