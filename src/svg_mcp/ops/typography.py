"""Canvas-relative type sizing from a theme's manifest ``[type_scale]``.

A theme's stylesheet carries an absolute px ramp, which is right for an icon canvas and wrong
for an 800–1200 unit illustration. A theme may instead (or also) declare ``[type_scale]`` — a
mapping of role to a multiple of the canvas's SMALLER side — and the text, label and math
constructors apply it when the caller gives no explicit size. Below :data:`MIN_SCALED_CANVAS`
the canvas is icon-scale, so the stylesheet ramp is left in charge.
"""

from __future__ import annotations

from ..model.document import Document
from .themes import serving_theme

#: The smallest canvas treated as illustration-scale. At or above it, a theme's ``[type_scale]``
#: is applied; below it, the theme's px ramp is the intended size for an icon/pictogram.
MIN_SCALED_CANVAS = 200.0

#: Never emit text smaller than this on a scaled canvas, whatever the role.
MIN_SCALED_SIZE = 8.0


def canvas_scale_size(
    doc: Document,
    serving_role: str,
    scale_key: str,
) -> float | None:
    """The size for ``scale_key`` from the theme serving ``serving_role``, or None.

    Returns None when the document has no readable canvas, the canvas is icon-scale, or the
    serving theme declares no scale for ``scale_key`` — the caller then keeps its own default.
    """
    canvas = doc.canvas()
    if canvas is None:
        return None
    smaller = min(canvas)
    if smaller < MIN_SCALED_CANVAS:
        return None
    scale = serving_theme(doc, serving_role).type_scale.get(scale_key)
    if scale is None:
        return None
    return max(MIN_SCALED_SIZE, round(scale * smaller))


def serving_ink(doc: Document, serving_role: str, fallback: str = "#1a1a1a") -> str:
    """The theme's ``--ink`` for ``serving_role``, or ``fallback`` when no theme is resident."""
    ink = serving_theme(doc, serving_role).tokens.get("--ink")
    return ink if ink else fallback
