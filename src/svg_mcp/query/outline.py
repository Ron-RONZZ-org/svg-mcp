"""Read side: the document outline and bounding-box queries.

``outline`` is the AI's structural map — a depth-limited tree of named nodes it uses to
orient and re-orient mid-edit. Non-visual furniture (defs, namedview, metadata) is omitted.
"""

from __future__ import annotations

import inkex
from inkex import BaseElement

from ..model.document import Document
from ..typeset import FontNotFound, measure_text, parse_font_size

#: Share of the measured line height above the baseline (matches the audit's text boxes).
_ASCENT_RATIO = 0.8

_TEXT_STYLE_KEYS = ("font-family", "font-size", "font-weight", "font-style", "text-anchor")

# A node in the outline tree: heterogeneous but precisely typed (no Any/object). The 3.12
# `type` statement makes the self-recursion resolvable by both mypy and pydantic.
type OutlineNode = dict[str, str | int | None | list[float] | list[OutlineNode]]


def _kind(element: object) -> str:
    if isinstance(element, inkex.Layer):
        return "layer"
    if isinstance(element, inkex.Group):
        return "group"
    if isinstance(element, inkex.SvgDocumentElement):
        return "document"
    return "shape"


def _is_visual(child: object) -> bool:
    """True for shapes, groups, and layers; False for defs/namedview/metadata/etc."""
    return isinstance(child, (inkex.ShapeElement, inkex.Group))


def _text_only_container(element: object) -> bool:
    """True when a group holds only text (and nested text-only groups), no other artwork.

    Inkex's ``bounding_box`` reports text as a zero-size point (no glyph shaping), so a group
    holding only labels gets a nonsense box from inkex. Mixed groups (a table or chart whose
    shapes define its designed frame) keep their geometric box: label line boxes must not
    inflate the frame that auto-layout stacks against.
    """
    try:
        children = list(element)  # type: ignore[call-overload]
    except TypeError:
        return False
    has_text = False
    for child in children:
        if isinstance(child, inkex.TextElement):
            has_text = True
        elif isinstance(child, inkex.Group):
            if _text_only_container(child):
                has_text = True
            elif _is_visual(child):
                return False
        elif _is_visual(child):
            return False
    return has_text


def _bbox_xywh(element: object) -> list[float] | None:
    """World-absolute bounding box [x, y, w, h] (ancestor transforms applied), or None."""
    if _is_text(element):
        return _text_bbox_xywh(element)
    if isinstance(element, (inkex.Group, inkex.SvgDocumentElement)) and _text_only_container(
        element
    ):
        left = top = float("inf")
        right = bottom = float("-inf")
        found = False
        for child in list(element):
            if not _is_visual(child):
                continue
            child_box = _bbox_xywh(child)
            if child_box is None:
                continue
            found = True
            left = min(left, child_box[0])
            top = min(top, child_box[1])
            right = max(right, child_box[0] + child_box[2])
            bottom = max(bottom, child_box[1] + child_box[3])
        if found:
            return [left, top, right - left, bottom - top]
    try:
        parent = element.getparent()  # type: ignore[attr-defined]
        ctm = parent.composed_transform() if parent is not None else None
        box = element.bounding_box(ctm)  # type: ignore[attr-defined]
    except Exception:
        return None
    if box is None:
        return None
    return [float(box.left), float(box.top), float(box.width), float(box.height)]


def _is_text(element: object) -> bool:
    return isinstance(element, inkex.TextElement)


def _text_style(element: object) -> dict[str, str]:
    """The typography properties of a text node (inline style first, then attributes)."""
    style: dict[str, str] = {}
    raw = getattr(element, "get", lambda _name: None)("style")
    if raw:
        for part in str(raw).split(";"):
            if ":" in part:
                key, value = part.split(":", 1)
                style[key.strip().lower()] = value.strip()
    for key in _TEXT_STYLE_KEYS:
        attr_value = getattr(element, "get", lambda _name: None)(key)
        if attr_value is not None:
            style.setdefault(key, str(attr_value))
    return style


def _local_tag(element: object) -> str:
    return str(getattr(element, "tag", "")).rsplit("}", 1)[-1].lower()


def _first_float(value: object) -> float | None:
    if value is None:
        return None
    parts = str(value).replace(",", " ").split()
    if not parts:
        return None
    text = parts[0].rstrip("px")
    try:
        return float(text)
    except ValueError:
        return None


def _text_line_metrics(content: str, style: dict[str, str]) -> tuple[float, float, str] | None:
    family = style.get("font-family", "Liberation Serif").split(",")[0].strip().strip("'\"")
    size = parse_font_size(style.get("font-size"), 16.0)
    bold = style.get("font-weight", "").strip().lower() in {
        "bold",
        "bolder",
        "600",
        "700",
        "800",
        "900",
    }
    italic = style.get("font-style", "").strip().lower() in {"italic", "oblique"}
    try:
        width, height = measure_text(
            content, font_family=family, font_size=size, bold=bold, italic=italic
        )
    except FontNotFound:
        return None
    return width, height, style.get("text-anchor", "start")


def _line_rect(
    x: float, y: float, width: float, height: float, anchor: str
) -> tuple[float, float, float, float]:
    left = x - width / 2 if anchor == "middle" else x - width if anchor == "end" else x
    top = y - height * _ASCENT_RATIO
    return (left, top, left + width, top + height)


def _text_local_lines(element: object) -> list[tuple[float, float, float, float]] | None:
    """Local-coordinate line boxes of a ``<text>``, one per direct run or ``<tspan>`` line."""
    get = getattr(element, "get", lambda _name: None)
    parent_style = _text_style(element)
    children = (
        [child for child in list(element) if _local_tag(child) == "tspan"]
        if hasattr(element, "__iter__")
        else []
    )
    lines: list[tuple[float, float, float, float]] = []
    if children:
        base_x = _first_float(get("x")) or 0.0
        base_y = _first_float(get("y")) or 0.0
        current_x, current_y = base_x, base_y
        for child in children:
            content = "".join(str(part) for part in child.itertext())
            if not content.strip():
                continue
            child_style = {**parent_style, **_text_style(child)}
            metrics = _text_line_metrics(content, child_style)
            if metrics is None:
                return None
            width, height, anchor = metrics
            child_x = _first_float(child.get("x"))
            child_y = _first_float(child.get("y"))
            dy = _first_float(child.get("dy"))
            if child_x is not None:
                current_x = child_x
            if child_y is not None:
                current_y = child_y
            elif dy is not None:
                current_y += dy
            lines.append(_line_rect(current_x, current_y, width, height, anchor))
        if lines:
            return lines
    direct = getattr(element, "text", None) or ""
    x = _first_float(get("x"))
    y = _first_float(get("y"))
    if x is None or y is None or not str(direct).strip():
        return None
    metrics = _text_line_metrics(str(direct), parent_style)
    if metrics is None:
        return None
    width, height, anchor = metrics
    return [_line_rect(x, y, width, height, anchor)]


def _text_bbox_xywh(element: object) -> list[float] | None:
    """Shaped, world-absolute box for a ``<text>`` (including wrapped ``<tspan>`` lines).

    Inkex's ``bounding_box`` has no shaping for text and reports a zero-size point, so a text
    node's extent is measured with the same font metrics the labels are placed with, then mapped
    through the node's composed transform. Multiple lines (``<tspan x/y/dy>``) are measured per
    line and unioned. Returns None when the font or position is unavailable.
    """
    lines = _text_local_lines(element)
    if not lines:
        return None
    left = min(line[0] for line in lines)
    top = min(line[1] for line in lines)
    right = max(line[2] for line in lines)
    bottom = max(line[3] for line in lines)
    local = (left, top, right, bottom)
    try:
        ctm = element.composed_transform()  # type: ignore[attr-defined]
    except Exception:  # pragma: no cover - a detached or transform-less node
        return None
    xs: list[float] = []
    ys: list[float] = []
    for px in (local[0], local[2]):
        for py in (local[1], local[3]):
            moved = ctm.apply_to_point((px, py))
            xs.append(float(moved[0]))
            ys.append(float(moved[1]))
    return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]


def _inverse_frame(element: BaseElement) -> inkex.Transform:
    """The world → local transform for ``element``'s OWN coordinate space.

    ``_bbox_xywh`` answers in WORLD coordinates, but the numbers written onto a node (x/y/width,
    x1/y1/x2/y2, …) are read in the frame its ancestors' transforms establish. Anything that
    measures a box and then writes a child's geometry from it has to cross that boundary, or the
    child lands offset by every ancestor transform between them — and moves again on every edit.

    Pass the element being written, or (for a child that does not exist yet) the group it is
    about to join: a child with no transform of its own shares its parent's composed frame.
    """
    try:
        return -element.composed_transform()
    except Exception:  # pragma: no cover - a detached or transform-less node
        return inkex.Transform()


def _to_local_point(element: BaseElement, point: tuple[float, float]) -> tuple[float, float]:
    """A WORLD point expressed in ``element``'s own frame (see :func:`_inverse_frame`)."""
    moved = _inverse_frame(element).apply_to_point(point)
    return (float(moved[0]), float(moved[1]))


def _to_world_point(element: BaseElement, point: tuple[float, float]) -> tuple[float, float]:
    """A point in ``element``'s own frame expressed in WORLD coordinates — ``_to_local_point``
    the other way round. What anything that computes a position INSIDE a facade and then has to
    hand it to something outside (a callout's leader, say) crosses back over with."""
    try:
        frame = element.composed_transform()
    except Exception:  # pragma: no cover - a detached or transform-less node
        return (float(point[0]), float(point[1]))
    moved = frame.apply_to_point(point)
    return (float(moved[0]), float(moved[1]))


def _to_local_box(
    element: BaseElement, box: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """A WORLD ``(x, y, w, h)`` expressed in ``element``'s own frame, re-axis-aligned.

    All four corners are mapped and re-bounded, so a rotating or skewing ancestor still yields
    the smallest axis-aligned box holding the region rather than a nonsensical width.
    """
    inverse = _inverse_frame(element)
    corners = [
        inverse.apply_to_point((box[0] + dx * box[2], box[1] + dy * box[3]))
        for dx in (0.0, 1.0)
        for dy in (0.0, 1.0)
    ]
    xs = [float(corner[0]) for corner in corners]
    ys = [float(corner[1]) for corner in corners]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _summarize(element: object, depth: int | None, include_bbox: bool) -> OutlineNode:
    node: OutlineNode = {
        "id": (element.get_id() or None) or None,  # type: ignore[attr-defined]
        "tag": str(element.TAG),  # type: ignore[attr-defined]
        "kind": _kind(element),
    }
    label = getattr(element, "label", None)
    if label:
        node["name"] = str(label)
    if include_bbox:
        node["bbox"] = _bbox_xywh(element)

    children = [child for child in element if _is_visual(child)]  # type: ignore[attr-defined]
    if children:
        if depth is not None and depth <= 0:
            node["children_count"] = len(children)
        else:
            next_depth = None if depth is None else depth - 1
            node["children"] = [_summarize(c, next_depth, include_bbox) for c in children]
    return node


def outline(
    doc: Document,
    *,
    root: str | None = None,
    depth: int | None = None,
    include_bbox: bool = False,
) -> OutlineNode:
    """Return a structured tree of the document (or a subtree rooted at ``root``)."""
    element = doc.svg if root is None else doc.resolve(root)
    return _summarize(element, depth, include_bbox)


def get_bbox(doc: Document, target: str) -> dict[str, float] | None:
    """Return the geometric bounding box of a node as ``{x,y,width,height}`` (None if empty)."""
    box = _bbox_xywh(doc.resolve(target))
    if box is None:
        return None
    return {"x": box[0], "y": box[1], "width": box[2], "height": box[3]}
