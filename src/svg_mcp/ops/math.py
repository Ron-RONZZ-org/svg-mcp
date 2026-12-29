"""Add a typeset formula as a path node (the ``add_math`` op)."""

from __future__ import annotations

import json
from typing import Literal

from ..math import MathPath, math_path
from ..model.document import Document
from ..model.errors import InvalidArgument
from ..model.handles import NodeRef
from .construct import add_path
from .typography import canvas_scale_size, serving_ink

Style = dict[str, str]

MathAnchor = Literal["start", "middle", "end"]


def _anchor_shift(rendered: MathPath, anchor: MathAnchor) -> float:
    """Baseline-relative x offset that puts the formula's extent on the requested anchor.

    ``start`` keeps the historical contract — the baseline origin sits at ``x`` (the glyphs
    begin at ``x + x0``, i.e. any side bearing is kept). ``middle`` centres the ink extent
    ``[x0, x1]`` on ``x`` and ``end`` puts its right edge on ``x``.
    """
    if anchor == "middle":
        return -(rendered.x0 + rendered.x1) / 2.0
    if anchor == "end":
        return -rendered.x1
    return 0.0


def add_math(
    doc: Document,
    *,
    tex: str,
    x: float,
    y: float,
    size: float | None = None,
    color: str | None = None,
    anchor: MathAnchor = "start",
    name: str | None = None,
) -> NodeRef:
    """Typeset ``tex`` and add it at the baseline ``(x, y)`` as one path node.

    ``size`` and ``color`` default from the serving theme: a theme may declare a canvas-relative
    ``[type_scale]`` under ``math`` (falling back to ``label``), and its ``--ink`` flips with a
    dark variant. An explicit argument still wins. ``anchor`` places the formula by its ink
    extent instead of its baseline origin: ``start`` (default, the origin is at ``x``),
    ``middle`` (centred on ``x``) or ``end`` (right edge at ``x``).
    """
    if anchor not in ("start", "middle", "end"):
        raise InvalidArgument(f"anchor must be 'start', 'middle' or 'end' (got {anchor!r})")
    if size is None:
        size = (
            canvas_scale_size(doc, "label", "math")
            or canvas_scale_size(doc, "label", "label")
            or 16.0
        )
    if color is None:
        color = serving_ink(doc, "label")
    rendered = math_path(tex, size)
    style: Style = {"fill": color, "stroke": "none"}
    tx = x + _anchor_shift(rendered, anchor)
    ref = add_path(
        doc,
        d=rendered.d,
        name=name,
        style=style,
        transform=f"translate({tx} {y})",
        themed=False,
    )
    element = doc.resolve(ref.id)
    element.set("data-math", "1")
    # Keep the source TeX and size beside the flattened outlines so a re-import can recognise
    # the formula rather than treat it as a plain path, and expose the formula as a label to
    # standard SVG consumers.
    element.set(
        "data-math-spec",
        json.dumps({"tex": rendered.tex, "size": size}, separators=(",", ":")),
    )
    element.set("aria-label", rendered.tex)
    return ref
