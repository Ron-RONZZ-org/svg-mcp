"""Built-in attribution line: an author/licence credit inside the artwork.

MediaWiki's SVG upload check allows an ``<a>`` element to link to ``http(s)``, so an own-work
illustration can carry a clickable credit to its ``File:`` page and licence deed. The credit is
chrome like the ground: it is placed centre-bottom, marked ``data-attribution``, and skipped by
the audit's collision checks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from lxml import etree

from ..model.document import Document
from ..model.errors import InvalidArgument
from ..model.handles import NodeRef
from ..typeset import FontNotFound, measure_text
from .construct import add_text, create_group
from .themes import serving_theme
from .typography import MIN_SCALED_SIZE, canvas_scale_size

SVG_NS = "http://www.w3.org/2000/svg"

#: The credit sits this far above the bottom edge (a fraction of the smaller canvas side) …
_BOTTOM_MARGIN_RATIO = 0.03
#: … but never closer than this many user units.
_MIN_BOTTOM_MARGIN = 8.0
#: Baseline-to-baseline distance for a wrapped source line, in caption sizes.
_LINE_SPACING = 1.4
#: The stylesheet caption size, used when the theme declares no canvas-relative scale.
_FALLBACK_CAPTION_SIZE = 10.0


def add_attribution(
    doc: Document,
    *,
    author: str,
    file_url: str,
    licence: str,
    licence_url: str,
    lead: str = "Illustration by",
    source_line: str | None = None,
    margin: float | None = None,
    name: str = "attribution",
    keep_size: bool = False,
) -> dict[str, object]:
    """Place the credited line at centre-bottom; replace any previous attribution block.

    All four credit fields are required and caller-supplied: ``author`` is deliberately not a
    built-in default (it is organisation-specific), and ``licence``/``licence_url`` vary for a
    derivative port (the original licence may apply). ``lead`` is the phrase before the author
    — "Illustration by" for own work, "Adapted from Author (Year) by" for a derivative.
    ``source_line`` (one or more lines) is plain text above the credit, e.g. the completely
    redrawn port's ``Data: Author (Year), retrieved from …``.

    The credit is one caption line with two links: the first wraps ``{lead} {author}`` and
    points at ``file_url``; the second wraps ``licence`` and points at ``licence_url``. It is
    measured against the canvas and shrunk to fit; a canvas too narrow to hold it is refused.
    With ``keep_size=True`` it is NOT shrunk: a canvas too narrow for the credit at the theme's
    caption size is refused instead, naming the width it would need (a credit that fits only by
    going smaller than the figure's captions is a canvas that is too narrow).
    Links are inert when the wiki serves the SVG inside an ``<img>``; they work in the exported
    file.
    """
    author = author.strip()
    if not author:
        raise InvalidArgument("author is required")
    licence = licence.strip()
    if not licence:
        raise InvalidArgument("licence is required")
    for label, url in (("file_url", file_url), ("licence_url", licence_url)):
        if not url.strip().lower().startswith("https://"):
            raise InvalidArgument(f"{label} must be an https URL")
    lead = " ".join(lead.split())
    credit_text = f"{lead} {author}".strip()

    viewbox = doc.viewbox()
    if viewbox is None:
        raise InvalidArgument("the document has no canvas; create_document(width, height) first")
    min_x, min_y, width, height = viewbox
    bottom = (
        margin
        if margin is not None
        else max(_MIN_BOTTOM_MARGIN, round(_BOTTOM_MARGIN_RATIO * min(width, height)))
    )
    if bottom <= 0:
        raise InvalidArgument("margin must be positive")
    pad = max(bottom, _MIN_BOTTOM_MARGIN)
    if width <= 2 * pad:
        raise InvalidArgument(
            f"the {width:g}-unit canvas is too narrow for an attribution line "
            f"(needs more than {2 * pad:g} units)"
        )

    # The canvas may not start at the origin (a viewBox with a non-zero min-x/min-y): centre
    # and bottom-align inside that rectangle, not at (0, 0).
    centre_x = min_x + width / 2
    credit_baseline = min_y + height - bottom

    source_lines = [line.strip() for line in (source_line or "").splitlines() if line.strip()]
    full_line = f"{credit_text}, {licence}."
    max_width = width - 2 * pad
    fit = _fitted_size(doc, full_line, source_lines, max_width=max_width, keep_size=keep_size)
    if fit.size is None:
        if keep_size:
            raise InvalidArgument(
                f"the credit is {fit.needed_width:g} units wide at the caption size "
                f"{fit.base_size:g}, but the {width:g}-unit canvas allows {max_width:g}: a canvas "
                f"at least {math.ceil(fit.needed_width + 2 * pad):g} units wide holds it at the "
                "caption size — widen the canvas, or drop keep_size to shrink the credit"
            )
        raise InvalidArgument(
            f"the attribution does not fit the {width:g}-unit canvas "
            f"even at {MIN_SCALED_SIZE:g}px; widen the canvas or shorten the text"
        )
    size = fit.size

    top_baseline = credit_baseline - _LINE_SPACING * size * len(source_lines)
    if top_baseline - 0.8 * size < min_y:
        raise InvalidArgument(
            "the attribution block does not fit above the bottom margin; increase the canvas height"
        )

    # Reuse the existing block's group so a re-call keeps its id; drop any other block, clear
    # the kept group's children, and move it last so the credit stays on top.
    groups = [
        element
        for element in doc.svg.iter()
        if element.get("data-attribution") == "1" and element.tag == f"{{{SVG_NS}}}g"
    ]
    for extra in groups[1:]:
        extra.delete()
    if groups:
        group_element = groups[0]
        for child in list(group_element):
            child.delete()
        # A re-call REPLACES the block. A transform left on the kept group (from an earlier
        # `scale_node`/`translate_node`) would also scale the freshly fitted credit, and each
        # re-call would compound it — so start from an untransformed group.
        group_element.attrib.pop("transform", None)
        group_element.label = name
        parent_element = group_element.getparent()
        if parent_element is not None:
            parent_element.remove(group_element)
            parent_element.append(group_element)
        group = NodeRef(id=str(group_element.get("id")), tag="g", name=name)
    else:
        group = create_group(doc, name=name)
        doc.resolve(group.id).set("data-attribution", "1")
    source_refs: list[NodeRef] = []
    for index, line in enumerate(source_lines):
        ref = add_text(
            doc,
            x=centre_x,
            y=top_baseline + index * _LINE_SPACING * size,
            content=line,
            parent=group.id,
            name=f"{name}-source-{index + 1}",
            role="caption",
            style={"text-anchor": "middle", "font-size": f"{size:g}px"},
        )
        doc.resolve(ref.id).set("data-attribution", "1")
        source_refs.append(ref)

    credit_ref = add_text(
        doc,
        x=centre_x,
        y=credit_baseline,
        content="",
        parent=group.id,
        name=f"{name}-credit",
        role="caption",
        style={"text-anchor": "middle", "font-size": f"{size:g}px"},
    )
    credit_element = doc.resolve(credit_ref.id)
    credit_element.set("data-attribution", "1")
    _append_link(credit_element, file_url, credit_text)
    _append_text(credit_element, ", ")
    _append_link(credit_element, licence_url, licence)
    _append_text(credit_element, ".")

    return {
        "id": group.id,
        "name": name,
        "tag": group.tag,
        "credit_id": credit_ref.id,
        "source_ids": [ref.id for ref in source_refs],
        "text": full_line,
        "source_lines": source_lines,
        "x": centre_x,
        "y": credit_baseline,
        "size": size,
        "caption_size": fit.base_size,
        "file_url": file_url,
        "licence_url": licence_url,
    }


@dataclass(frozen=True, slots=True)
class _Fit:
    """The outcome of fitting the attribution against the canvas width."""

    size: float | None
    """The font size to draw at, or None when the credit cannot be placed."""
    base_size: float
    """The theme caption size the credit is meant to be drawn at."""
    needed_width: float
    """The widest line's width at ``base_size``."""


def _fitted_size(
    doc: Document,
    credit_line: str,
    source_lines: list[str],
    *,
    max_width: float,
    keep_size: bool = False,
) -> _Fit:
    """The caption size at which the widest line fits ``max_width`` (None when it cannot be
    placed). Uses the caption theme's font and canvas-relative base size.

    ``keep_size`` refuses any shrink: the credit is placed at the caption size or not at all.
    """
    theme = serving_theme(doc, "caption")
    family_token = theme.tokens.get("--font", "Liberation Serif, serif")
    family = family_token.split(",")[0].strip().strip("'\"") or "Liberation Serif"
    base_size = canvas_scale_size(doc, "caption", "caption") or _FALLBACK_CAPTION_SIZE
    lines = [credit_line, *source_lines]
    try:
        widest = max(
            measure_text(line, font_family=family, font_size=base_size)[0] for line in lines
        )
    except FontNotFound as exc:
        raise InvalidArgument(f"cannot measure the attribution text: {exc}") from exc
    if widest <= max_width:
        return _Fit(size=base_size, base_size=base_size, needed_width=widest)
    if keep_size:
        return _Fit(size=None, base_size=base_size, needed_width=widest)
    fitted = math.floor(base_size * max_width / widest * 2) / 2
    if fitted < MIN_SCALED_SIZE:
        return _Fit(size=None, base_size=base_size, needed_width=widest)
    return _Fit(size=fitted, base_size=base_size, needed_width=widest)


def _append_link(parent: etree._Element, href: str, content: str) -> None:
    link = etree.SubElement(parent, f"{{{SVG_NS}}}a")
    link.set("href", href)
    link.set("target", "_blank")
    _append_text(link, content)


def _append_text(parent: etree._Element, content: str) -> None:
    run = etree.SubElement(parent, f"{{{SVG_NS}}}tspan")
    run.text = content
