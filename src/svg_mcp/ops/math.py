"""Add a typeset formula as a path node (the ``add_math`` op)."""

from __future__ import annotations

import json

from ..math import math_path
from ..model.document import Document
from ..model.handles import NodeRef
from .construct import add_path
from .typography import canvas_scale_size, serving_ink

Style = dict[str, str]


def add_math(
    doc: Document,
    *,
    tex: str,
    x: float,
    y: float,
    size: float | None = None,
    color: str | None = None,
    name: str | None = None,
    parent: str | None = None,
) -> NodeRef:
    """Typeset ``tex`` and add it at the baseline ``(x, y)`` as one path node.

    ``size`` and ``color`` default from the serving theme: a theme may declare a canvas-relative
    ``[type_scale]`` under ``math`` (falling back to ``label``), and its ``--ink`` flips with a
    dark variant. An explicit argument still wins.
    """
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
    ref = add_path(
        doc,
        d=rendered.d,
        parent=parent,
        name=name,
        style=style,
        transform=f"translate({x} {y})",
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
