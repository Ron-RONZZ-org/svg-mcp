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
from ..typeset import ASCENT_RATIO, FontNotFound, measure_text
from .construct import add_text, create_group
from .themes import serving_theme
from .typography import MIN_SCALED_SIZE, canvas_scale_size

SVG_NS = "http://www.w3.org/2000/svg"

#: The credit sits this far above the bottom edge (a fraction of the smaller canvas side) …
_BOTTOM_MARGIN_RATIO = 0.03
#: … but never closer than this many user units.
_MIN_BOTTOM_MARGIN = 8.0
#: Baseline-to-baseline distance for a wrapped line, in caption sizes.
_LINE_SPACING = 1.4
#: The stylesheet caption size, used when the theme declares no canvas-relative scale.
_FALLBACK_CAPTION_SIZE = 10.0


@dataclass(frozen=True, slots=True)
class _Line:
    """One measured line of the credit, with its character range in the full credit string."""

    start: int
    end: int
    text: str


def _caption_font(doc: Document) -> tuple[str, float]:
    """The caption theme's font family and canvas-relative caption size."""
    theme = serving_theme(doc, "caption")
    family_token = theme.tokens.get("--font", "Liberation Serif, serif")
    family = family_token.split(",")[0].strip().strip("'\"") or "Liberation Serif"
    base_size = canvas_scale_size(doc, "caption", "caption") or _FALLBACK_CAPTION_SIZE
    return family, base_size


def _measure(family: str, size: float, text: str) -> float:
    try:
        return float(measure_text(text, font_family=family, font_size=size)[0])
    except FontNotFound as exc:
        raise InvalidArgument(f"cannot measure the attribution text: {exc}") from exc


def _line_height(family: str, size: float) -> float:
    """The audit's line box height for a credit line (ascender − descender at ``size``)."""
    try:
        return float(measure_text("Ag", font_family=family, font_size=size)[1])
    except FontNotFound as exc:
        raise InvalidArgument(f"cannot measure the attribution text: {exc}") from exc


def _wrap_lines(full_line: str, family: str, size: float, max_width: float) -> list[_Line] | None:
    """Greedy word-wrap ``full_line`` at spaces so each line fits ``max_width`` at ``size``.

    Returns None when a single word is wider than ``max_width`` (the caller falls back to
    shrinking). Character ranges retain the breaking space at the end of the preceding line so
    concatenating the line texts reproduces ``full_line`` exactly.
    """
    if not full_line.strip():
        return [_Line(0, len(full_line), full_line)]
    ranges: list[_Line] = []
    start = 0
    n = len(full_line)
    while start < n:
        if full_line[start] == " ":
            start += 1
            continue
        end = start
        last_fit = -1
        while end <= n:
            candidate_end = end
            while candidate_end < n and full_line[candidate_end] != " ":
                candidate_end += 1
            candidate = full_line[start:candidate_end]
            if _measure(family, size, candidate.strip()) <= max_width:
                last_fit = candidate_end
                end = candidate_end + 1
                if candidate_end >= n:
                    break
            else:
                break
        if last_fit <= start:
            return None
        line_end = last_fit
        if line_end < n and full_line[line_end] == " ":
            line_end += 1  # keep the breaking space at the end of the previous line
        ranges.append(_Line(start, line_end, full_line[start:line_end]))
        start = line_end
    return ranges or None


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
    wrap: bool = True,
    max_width: float | None = None,
) -> dict[str, object]:
    """Place the credited line at centre-bottom; replace any previous attribution block.

    All four credit fields are required and caller-supplied: ``author`` is deliberately not a
    built-in default (it is organisation-specific), and ``licence``/``licence_url`` vary for a
    derivative port (the original licence may apply). ``lead`` is the phrase before the author
    — "Illustration by" for own work, "Adapted from Author (Year) by" for a derivative.
    ``source_line`` (one or more lines) is plain text above the credit, e.g. the completely
    redrawn port's ``Data: Author (Year), retrieved from …``.

    The credit has two links: the first wraps ``{lead} {author}`` and points at ``file_url``;
    the second wraps ``licence`` and points at ``licence_url``. It is measured against the canvas
    at the theme's caption size. When one line is too wide, ``wrap`` (default true) breaks the
    credit at word boundaries into multiple lines at the caption size (a wrapped credit keeps
    its caption rank instead of shrinking); with ``wrap=false`` it is shrunk to fit instead (and
    a canvas too narrow to hold it is refused). With ``keep_size=True`` the credit is never
    shrunk: it wraps if needed, and is refused when even a wrapped line cannot fit at the
    caption size. Links are inert when the wiki serves the SVG inside an ``<img>``; they work in
    the exported file.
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
    limit = width - 2 * pad
    if max_width is not None:
        if max_width <= 0:
            raise InvalidArgument("max_width must be positive")
        limit = min(max_width, limit)
    max_width = limit
    family, base_size = _caption_font(doc)
    source_widths = [_measure(family, base_size, line) for line in source_lines]
    full_width = _measure(family, base_size, full_line)

    wrap_lines: list[_Line] | None = None
    if full_width <= max_width and all(w <= max_width for w in source_widths):
        size = base_size
        wrap_lines = [_Line(0, len(full_line), full_line)]
    elif wrap and all(w <= max_width for w in source_widths):
        wrapped = _wrap_lines(full_line, family, base_size, max_width)
        if wrapped is not None:
            wrap_lines = wrapped
            size = base_size
    if wrap_lines is None:
        fit = _fitted_size(doc, full_line, source_lines, max_width=max_width, keep_size=keep_size)
        if fit.size is None:
            if keep_size:
                raise InvalidArgument(
                    f"the credit is {fit.needed_width:g} units wide at the caption size "
                    f"{fit.base_size:g}, but the {width:g}-unit canvas allows {max_width:g}: a "
                    f"canvas at least {math.ceil(fit.needed_width + 2 * pad):g} units wide holds "
                    "it at the caption size — widen the canvas, or drop keep_size to shrink the "
                    "credit"
                )
            raise InvalidArgument(
                f"the attribution does not fit the {width:g}-unit canvas "
                f"even at {MIN_SCALED_SIZE:g}px; widen the canvas or shorten the text"
            )
        size = fit.size
        wrap_lines = [_Line(0, len(full_line), full_line)]

    line_count = len(wrap_lines)
    top_baseline = credit_baseline - _LINE_SPACING * size * ((line_count - 1) + len(source_lines))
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

    first_credit_baseline = credit_baseline - _LINE_SPACING * size * (line_count - 1)
    credit_ref = add_text(
        doc,
        x=centre_x,
        y=first_credit_baseline,
        content="",
        parent=group.id,
        name=f"{name}-credit",
        role="caption",
        style={"text-anchor": "middle", "font-size": f"{size:g}px"},
    )
    credit_element = doc.resolve(credit_ref.id)
    credit_element.set("data-attribution", "1")
    link_spans = [
        (0, len(credit_text), file_url),
        (len(credit_text) + 2, len(credit_text) + 2 + len(licence), licence_url),
    ]
    if len(wrap_lines) == 1:
        _append_link(credit_element, file_url, credit_text)
        _append_text(credit_element, ", ")
        _append_link(credit_element, licence_url, licence)
        _append_text(credit_element, ".")
    else:
        for index, line_item in enumerate(wrap_lines):
            line_tspan = etree.SubElement(credit_element, f"{{{SVG_NS}}}tspan")
            line_tspan.set("x", f"{centre_x:g}")
            line_tspan.set("y", f"{first_credit_baseline + index * _LINE_SPACING * size:g}")
            _append_line_runs(line_tspan, full_line, line_item.start, line_item.end, link_spans)

    line_height = _line_height(family, size)
    block_top = top_baseline - ASCENT_RATIO * line_height
    block_bottom = credit_baseline + (1.0 - ASCENT_RATIO) * line_height
    widest = max(
        [full_width if len(wrap_lines) == 1 else 0.0]
        + [_measure(family, size, line.text.strip()) for line in wrap_lines]
        + [_measure(family, size, line) for line in source_lines]
    )
    return {
        "id": group.id,
        "name": name,
        "tag": group.tag,
        "credit_id": credit_ref.id,
        "source_ids": [ref.id for ref in source_refs],
        "text": full_line,
        "lines": [line.text.strip() for line in wrap_lines],
        "source_lines": source_lines,
        "x": centre_x,
        "y": credit_baseline,
        "y_top": round(top_baseline, 3),
        "bbox": {
            "x": round(centre_x - widest / 2.0, 3),
            "y": round(block_top, 3),
            "width": round(widest, 3),
            "height": round(block_bottom - block_top, 3),
        },
        "max_width": round(max_width, 3),
        "size": size,
        "caption_size": base_size,
        "file_url": file_url,
        "licence_url": licence_url,
    }


def _append_line_runs(
    parent: etree._Element,
    full_line: str,
    start: int,
    end: int,
    link_spans: list[tuple[int, int, str]],
) -> None:
    """Append the runs covering ``full_line[start:end]``, linking the overlapping spans."""
    cursor = start
    spans = sorted(link_spans)
    for span_start, span_end, href in spans:
        overlap_start = max(start, span_start)
        overlap_end = min(end, span_end)
        if overlap_start >= overlap_end:
            continue
        if cursor < overlap_start:
            _append_text(parent, full_line[cursor:overlap_start])
        _append_link(parent, href, full_line[overlap_start:overlap_end])
        cursor = overlap_end
    if cursor < end:
        _append_text(parent, full_line[cursor:end])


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
    family, base_size = _caption_font(doc)
    lines = [credit_line, *source_lines]
    widest = max(_measure(family, base_size, line) for line in lines)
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
