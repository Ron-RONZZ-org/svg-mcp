"""Selection queries: find nodes by predicate, extract a subtree, extract embedded image data."""

from __future__ import annotations

import fnmatch
import re
from typing import Any

import inkex

from ..model.document import Document
from ..model.errors import InvalidArgument
from .outline import OutlineNode, _summarize

#: Structural elements that are never selectable targets themselves.
_SKIP_TAGS = frozenset({"svg", "defs", "metadata", "namedview", "style", "title", "desc"})

#: Presentation properties that may carry a paint value and can be value-mapped.
PAINT_PROPERTIES: tuple[str, ...] = (
    "fill",
    "stroke",
    "stop-color",
    "color",
    "flood-color",
    "lighting-color",
    "text-decoration-color",
    "solid-color",
)

#: Presentation properties that are safe to set or remove on a node.
PRESENTATION_KEYS: frozenset[str] = frozenset(
    {
        "fill",
        "stroke",
        "stroke-width",
        "opacity",
        "fill-opacity",
        "stroke-opacity",
        "stroke-dasharray",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-miterlimit",
        "fill-rule",
        "clip-rule",
        "color",
        "stop-color",
        "stop-opacity",
        "display",
        "visibility",
        "font-family",
        "font-size",
        "font-weight",
        "font-style",
        "text-anchor",
        "letter-spacing",
        "word-spacing",
        "text-decoration",
        "dominant-baseline",
        "paint-order",
        "marker-start",
        "marker-mid",
        "marker-end",
        "shape-rendering",
        "text-rendering",
        "image-rendering",
    }
)


def canonical_paint(value: str | None) -> str | None:
    """Canonical spelling of a paint value for comparisons (``#abc`` == ``#AABBCC``).

    Keywords (``none``/``currentColor``/…) are lower-cased; ``url(#id)`` references are
    lower-cased with whitespace removed; literal colours are resolved through inkex's colour
    parser to their lower-case RGB hex (with ``@alpha`` appended when translucent). Anything
    unparseable falls back to the trimmed lower-case text.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return ""
    lower = text.lower()
    if lower in {"none", "currentcolor", "transparent", "inherit", "initial", "unset"}:
        return lower
    if lower.startswith("url("):
        return re.sub(r"\s+", "", lower)
    try:
        colour = inkex.Color(text)
        rgb = str(colour.to_rgb()).lower()
        alpha = getattr(colour, "alpha", None)
        if alpha is not None:
            alpha_float = float(alpha)
            if alpha_float < 0.999:
                return f"{rgb}@{alpha_float:g}"
        return rgb
    except Exception:
        return lower


def own_style(element: inkex.BaseElement) -> dict[str, str]:
    """The node's own presentation declarations: inline ``style`` keys + presentation attrs."""
    style: dict[str, str] = {}
    raw = element.get("style")
    if raw:
        for part in str(raw).split(";"):
            if ":" in part:
                key, value = part.split(":", 1)
                style[key.strip().lower()] = value.strip()
    for key in PRESENTATION_KEYS:
        attr_value = element.get(key)
        if attr_value is not None:
            style.setdefault(key, str(attr_value))
    return style


def effective_style(element: inkex.BaseElement) -> dict[str, str]:
    """The node's specified style (own declarations plus inherited presentation values)."""
    try:
        return {str(key).lower(): str(value) for key, value in element.specified_style().items()}
    except Exception:
        return own_style(element)


def _local_tag(element: object) -> str:
    return str(getattr(element, "tag", "")).rsplit("}", 1)[-1]


def _in_defs(element: inkex.BaseElement) -> bool:
    ancestor = element.getparent()
    while ancestor is not None:
        if _local_tag(ancestor) == "defs":
            return True
        ancestor = ancestor.getparent()
    return False


def _is_candidate(element: inkex.BaseElement, *, include_defs: bool) -> bool:
    tag = _local_tag(element)
    if tag in _SKIP_TAGS:
        return False
    if include_defs:
        return True
    if not isinstance(element, (inkex.ShapeElement, inkex.Group)):
        return False
    return not _in_defs(element)


def _parse_width(value: str | None) -> float | None:
    if value is None:
        return None
    match = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))", str(value))
    if not match:
        return None
    return float(match.group(1))


def _width_matches(value: float | None, predicate: object) -> bool:
    if value is None:
        return False
    if isinstance(predicate, int | float):
        return abs(value - float(predicate)) <= 1e-6
    if isinstance(predicate, dict):
        for key, bound in predicate.items():
            if bound is None:
                continue
            limit = float(bound)
            if key == "lt" and not value < limit:
                return False
            if key == "lte" and not value <= limit:
                return False
            if key == "gt" and not value > limit:
                return False
            if key == "gte" and not value >= limit:
                return False
            if key == "eq" and abs(value - limit) > 1e-6:
                return False
        return True
    raise InvalidArgument(f"unsupported stroke_width predicate {predicate!r}")


def _attr_matches(element: inkex.BaseElement, attrs: dict[str, str]) -> bool:
    style = own_style(element)
    for key, pattern in attrs.items():
        value = element.get(key)
        if value is None:
            value = style.get(key.lower())
        if value is None:
            value = element.get(key.lower())
        if value is None:
            return False
        if not fnmatch.fnmatchcase(str(value), pattern):
            return False
    return True


def find_elements(
    doc: Document,
    *,
    types: list[str] | None = None,
    name: str | None = None,
    name_contains: str | None = None,
    has_class: str | None = None,
    within: str | None = None,
    include_defs: bool = False,
    fill: str | None = None,
    stroke: str | None = None,
    paint: str | None = None,
    stroke_width: object | None = None,
    attrs: dict[str, str] | None = None,
) -> list[inkex.BaseElement]:
    """Return the elements matching ALL predicates, in document order.

    Paint predicates compare the node's specified fill/stroke (own declarations plus inherited
    values) after canonicalisation via :func:`canonical_paint`; ``paint`` matches any paint-valued
    property (fill, stroke, stop-color, colour, …). ``stroke_width`` accepts an exact number or a
    range dict (``lt``/``lte``/``gt``/
    ``gte``/``eq``). ``attrs`` matches raw attributes (or presentation style keys) as exact
    strings or shell-style globs; geometry is not parsed.
    """
    root = doc.svg if within is None else doc.resolve(within)
    wanted_fill = canonical_paint(fill) if fill is not None else None
    wanted_stroke = canonical_paint(stroke) if stroke is not None else None
    wanted_paint = canonical_paint(paint) if paint is not None else None
    results: list[inkex.BaseElement] = []
    for element in root.descendants():
        if element is root:
            continue
        if not _is_candidate(element, include_defs=include_defs):
            continue
        if types is not None and _local_tag(element) not in types:
            continue
        label = getattr(element, "label", None)
        if name is not None and label != name:
            continue
        if name_contains is not None and (label is None or name_contains not in label):
            continue
        if has_class is not None and has_class not in (element.get("class") or "").split():
            continue
        if (
            wanted_fill is not None
            or wanted_stroke is not None
            or wanted_paint is not None
            or stroke_width is not None
            or attrs
        ):
            style = effective_style(element)
            node_fill = canonical_paint(style.get("fill"))
            node_stroke = canonical_paint(style.get("stroke"))
            if wanted_fill is not None and node_fill != wanted_fill:
                continue
            if wanted_stroke is not None and node_stroke != wanted_stroke:
                continue
            if wanted_paint is not None:
                paints = [canonical_paint(style.get(prop)) for prop in PAINT_PROPERTIES]
                if wanted_paint not in paints:
                    continue
            if stroke_width is not None and not _width_matches(
                _parse_width(style.get("stroke-width")), stroke_width
            ):
                continue
            if attrs and not _attr_matches(element, attrs):
                continue
        results.append(element)
    return results


def _row(element: inkex.BaseElement) -> dict[str, str | None]:
    style = effective_style(element)
    parent = element.getparent()
    parent_id = None
    if parent is not None and parent is not element:
        parent_id = str(parent.get_id()) if hasattr(parent, "get_id") else None
    return {
        "id": str(element.get_id()),
        "tag": _local_tag(element),
        "name": getattr(element, "label", None),
        "parent": parent_id,
        "fill": canonical_paint(style.get("fill")),
        "stroke": canonical_paint(style.get("stroke")),
        "stroke_width": style.get("stroke-width"),
    }


def find(
    doc: Document,
    *,
    types: list[str] | None = None,
    name: str | None = None,
    name_contains: str | None = None,
    has_class: str | None = None,
    within: str | None = None,
    include_defs: bool = False,
    fill: str | None = None,
    stroke: str | None = None,
    paint: str | None = None,
    stroke_width: Any = None,
    attrs: dict[str, str] | None = None,
) -> list[dict[str, str | None]]:
    """Find visual nodes matching all given predicates; returns compact rows.

    Each row: ``{id, tag, name, parent, fill, stroke, stroke_width}`` (paint values canonical).
    """
    return [
        _row(element)
        for element in find_elements(
            doc,
            types=types,
            name=name,
            name_contains=name_contains,
            has_class=has_class,
            within=within,
            include_defs=include_defs,
            fill=fill,
            stroke=stroke,
            paint=paint,
            stroke_width=stroke_width,
            attrs=attrs,
        )
    ]


def get_subtree(doc: Document, target: str) -> dict[str, str | OutlineNode]:
    """Return a node's subtree as both an SVG fragment and a structured outline."""
    element = doc.resolve(target)
    return {
        "svg": str(element.tostring().decode("utf-8")),
        "outline": _summarize(element, None, False),
    }


def extract_image(doc: Document, target: str) -> dict[str, str] | None:
    """Extract an ``<image>``'s embedded data: returns {mime, data_base64}, or None if external."""
    element = doc.resolve(target)
    href = element.get("xlink:href") or element.get("href")
    if not href or not href.startswith("data:"):
        return None
    header, _, data = href.partition(",")
    mime = header[len("data:") :].split(";")[0]
    return {"mime": mime, "data_base64": data}
