"""The canvas ground: a full-canvas rect the theme paints, and the audit treats as scenery."""

from __future__ import annotations

from ..model.document import GROUND_ATTR, Document
from ..model.errors import InvalidArgument
from ..model.handles import NodeRef
from .construct import add_rect
from .themes import serving_theme

Style = dict[str, str]


def set_background(
    doc: Document,
    *,
    color: str | None = None,
    name: str = "ground",
) -> NodeRef:
    """Paint (or repaint) the full-canvas ground and place it behind every element.

    The rect wears the serving theme's ``ground`` class when that theme defines one, so it
    follows the variant's ``--canvas``; otherwise it is filled from the theme's ``--canvas``
    token, or white when no theme is readable. ``color`` forces an explicit fill.

    ``data-ground="1"`` marks it as scenery: the audit's text-over-artwork check and label
    collision both skip it. The rect is idempotent — an existing ground is replaced, and the new
    one is inserted as the first child so call order does not matter.
    """
    viewbox = doc.viewbox()
    if viewbox is None:
        raise InvalidArgument("the document has no readable canvas size")
    min_x, min_y, width, height = viewbox

    for element in list(doc.svg.iter()):
        if element.get(GROUND_ATTR) == "1":
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)

    styles: list[str] = []
    inline: Style = {}
    if color is not None:
        inline = {"fill": color, "stroke": "none"}
    else:
        serving = serving_theme(doc, "shape")
        meta = doc.theme_meta.get(serving.name) if serving.name is not None else None
        if meta is not None and f"{serving.name}-ground" in meta.class_names:
            styles = ["ground"]
        else:
            inline = {
                "fill": serving.tokens.get("--canvas", "#ffffff"),
                "stroke": "none",
            }

    ref = add_rect(
        doc,
        x=min_x,
        y=min_y,
        width=width,
        height=height,
        name=name,
        style=inline or None,
        styles=styles or None,
        themed=False,
    )
    element = doc.resolve(ref.id)
    element.set(GROUND_ATTR, "1")
    doc.svg.remove(element)
    doc.svg.insert(0, element)
    return ref
