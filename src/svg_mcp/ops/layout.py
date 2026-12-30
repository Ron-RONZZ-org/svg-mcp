"""Section-based auto-layout: flow/stack/row/grid/overlay sections, shelf packing, canvas growth.

A **section** is a ``<g>`` carrying ``data-layout-*`` attributes. Children added to it with the
usual ``parent=`` argument are laid out automatically by :func:`reflow_layout`:

* ``flow`` / ``stack`` — children stacked top-to-bottom (left aligned), separated by ``gap``.
* ``row`` — children packed left-to-right, wrapping to a new row at the section content width.
* ``grid`` — children placed in ``cols`` columns, column widths sized to the widest child.
* ``overlay`` — all children stacked at the same content origin.

Top-level sections with ``float="auto"`` (the default) are shelf-packed horizontally and wrap
onto new shelves; sections with ``float="none"`` keep their current position and act as
obstacles. Root-level flat artwork (e.g. a title text) is also an obstacle, so auto sections
flow below it. When the flow exceeds the canvas, ``reflow_layout`` grows the canvas height
(and width for ``grow="both"``), resizes the ``data-ground`` rect and keeps the attribution
block anchored to the bottom edge.

Layout is idempotent: a second call on an already laid-out document leaves coordinates
unchanged. A node (section or child) can be pinned with :func:`pin_node` — pinned nodes keep
their local position during reflow.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Literal

import inkex
from inkex import BaseElement
from lxml import etree

from ..model.document import GROUND_ATTR, Document
from ..model.errors import InvalidArgument
from ..model.handles import NodeRef
from ..model.motion import Track, materialize, needs_css_origin
from ..query import get_bbox
from ..query.outline import _bbox_xywh, _is_visual, _text_style
from ..typeset import FontNotFound, measure_text, parse_font_size
from .construct import create_group
from .modify import translate_node
from .paint import resolve_paint_refs

Style = dict[str, str]
Box = tuple[float, float, float, float]

SECTION_ATTR = "data-layout-section"
LAYOUT_ATTR = "data-layout"
GAP_ATTR = "data-layout-gap"
PADDING_ATTR = "data-layout-padding"
COLS_ATTR = "data-layout-cols"
FLOAT_ATTR = "data-layout-float"
FIT_ATTR = "data-layout-fit"
WIDTH_ATTR = "data-layout-width"
HEIGHT_ATTR = "data-layout-height"
MIN_WIDTH_ATTR = "data-layout-min-width"
MAX_WIDTH_ATTR = "data-layout-max-width"
PIN_ATTR = "data-layout-pin"
_WRAP_SOURCE_ATTR = "data-layout-full-text"
_SVG_NS = "http://www.w3.org/2000/svg"

_POLICY_ATTRS = {
    "margin": "data-layout-margin",
    "gap": "data-layout-policy-gap",
    "max_width": "data-layout-max-width",
    "max_height": "data-layout-max-height",
    "grow": "data-layout-grow",
}

_LAYOUTS = ("flow", "stack", "row", "grid", "overlay")
_FLOATS = ("auto", "none")
_FITS = ("grow", "fixed")
_GROWS = ("height", "both", "none")

_DEFAULT_MARGIN = 48.0
_DEFAULT_GAP = 24.0
_DEFAULT_MAX_WIDTH = 1600.0
_DEFAULT_MAX_HEIGHT = 1600.0
_DEFAULT_GROW = "height"
_EPS = 1e-6


def _num(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _attr_float(element: BaseElement, attr: str, default: float | None = None) -> float | None:
    raw = element.get(attr)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(str(raw))
    except ValueError:
        return default


def _attr_int(element: BaseElement, attr: str, default: int) -> int:
    raw = element.get(attr)
    try:
        return int(str(raw)) if raw is not None else default
    except ValueError:
        return default


def _is_section(element: BaseElement) -> bool:
    return str(element.TAG) == "g" and str(element.get(SECTION_ATTR) or "") == "1"


def _is_scenery(element: BaseElement) -> bool:
    return any(
        str(element.get(attr) or "") == "1"
        for attr in (GROUND_ATTR, "data-attribution", "data-layout-ignore")
    )


def _ref(element: BaseElement) -> NodeRef:
    return NodeRef(
        id=str(element.get_id()),
        tag=str(element.TAG),
        name=getattr(element, "label", None),
    )


def _box_of(element: BaseElement) -> Box | None:
    box = _bbox_xywh(element)
    if box is None:
        return None
    return (float(box[0]), float(box[1]), float(box[2]), float(box[3]))


def _intersects(a: Box, b: Box) -> bool:
    return not (
        a[0] + a[2] <= b[0] + _EPS
        or b[0] + b[2] <= a[0] + _EPS
        or a[1] + a[3] <= b[1] + _EPS
        or b[1] + b[3] <= a[1] + _EPS
    )


@dataclass(slots=True)
class _Policy:
    margin: float = _DEFAULT_MARGIN
    gap: float = _DEFAULT_GAP
    max_width: float = _DEFAULT_MAX_WIDTH
    max_height: float = _DEFAULT_MAX_HEIGHT
    grow: str = _DEFAULT_GROW


@dataclass(slots=True)
class _Item:
    child: BaseElement
    width: float
    height: float
    box: Box | None
    section: bool


def _read_policy(doc: Document) -> _Policy:
    root = doc.svg
    grow = str(root.get(_POLICY_ATTRS["grow"]) or _DEFAULT_GROW)
    if grow not in _GROWS:
        grow = _DEFAULT_GROW
    margin = _attr_float(root, _POLICY_ATTRS["margin"], _DEFAULT_MARGIN) or _DEFAULT_MARGIN
    gap = _attr_float(root, _POLICY_ATTRS["gap"], _DEFAULT_GAP) or 0.0
    max_width = _attr_float(root, _POLICY_ATTRS["max_width"], _DEFAULT_MAX_WIDTH)
    max_height = _attr_float(root, _POLICY_ATTRS["max_height"], _DEFAULT_MAX_HEIGHT)
    return _Policy(
        margin=max(1.0, margin),
        gap=max(0.0, gap),
        max_width=max(1.0, max_width or _DEFAULT_MAX_WIDTH),
        max_height=max(1.0, max_height or _DEFAULT_MAX_HEIGHT),
        grow=grow,
    )


def set_layout_policy(
    doc: Document,
    *,
    margin: float | None = None,
    gap: float | None = None,
    max_width: float | None = None,
    max_height: float | None = None,
    grow: Literal["height", "both", "none"] | None = None,
) -> dict[str, float | str]:
    """Set the document's layout policy (margins, gaps, canvas growth caps)."""
    if margin is not None and margin <= 0:
        raise InvalidArgument("margin must be positive")
    if gap is not None and gap < 0:
        raise InvalidArgument("gap must be non-negative")
    if max_width is not None and max_width <= 0:
        raise InvalidArgument("max_width must be positive")
    if max_height is not None and max_height <= 0:
        raise InvalidArgument("max_height must be positive")
    if grow is not None and grow not in _GROWS:
        raise InvalidArgument(f"grow must be one of {', '.join(_GROWS)}")
    root = doc.svg
    cur_margin = _attr_float(root, _POLICY_ATTRS["margin"], _DEFAULT_MARGIN) or _DEFAULT_MARGIN
    cur_gap = _attr_float(root, _POLICY_ATTRS["gap"], _DEFAULT_GAP) or 0.0
    cur_max_w = _attr_float(root, _POLICY_ATTRS["max_width"], _DEFAULT_MAX_WIDTH)
    cur_max_h = _attr_float(root, _POLICY_ATTRS["max_height"], _DEFAULT_MAX_HEIGHT)
    cur_grow = str(root.get(_POLICY_ATTRS["grow"]) or _DEFAULT_GROW)
    values: dict[str, float | str] = {
        "margin": margin if margin is not None else cur_margin,
        "gap": gap if gap is not None else cur_gap,
        "max_width": max_width if max_width is not None else (cur_max_w or _DEFAULT_MAX_WIDTH),
        "max_height": max_height if max_height is not None else (cur_max_h or _DEFAULT_MAX_HEIGHT),
        "grow": grow if grow is not None else cur_grow,
    }
    for key, value in values.items():
        root.set(_POLICY_ATTRS[key], _num(value) if isinstance(value, float) else str(value))
    return values


def add_section(
    doc: Document,
    *,
    name: str | None = None,
    layout: str = "flow",
    gap: float = 24.0,
    padding: float = 24.0,
    cols: int = 1,
    float: str = "auto",
    fit: str = "grow",
    width: float | None = None,
    height: float | None = None,
    min_width: float | None = None,
    max_width: float | None = None,
    parent: str | None = None,
    style: Style | None = None,
    transform: str | None = None,
) -> NodeRef:
    """Create a layout section (a group whose children flow automatically on reflow)."""
    if layout not in _LAYOUTS:
        raise InvalidArgument(f"layout must be one of {', '.join(_LAYOUTS)}")
    if float not in _FLOATS:
        raise InvalidArgument("float must be 'auto' or 'none'")
    if fit not in _FITS:
        raise InvalidArgument("fit must be 'grow' or 'fixed'")
    if gap < 0:
        raise InvalidArgument("gap must be non-negative")
    if padding < 0:
        raise InvalidArgument("padding must be non-negative")
    if cols < 1:
        raise InvalidArgument("cols must be at least 1")
    if width is not None and width <= 0:
        raise InvalidArgument("width must be positive")
    if height is not None and height <= 0:
        raise InvalidArgument("height must be positive")
    if fit == "fixed" and height is None:
        raise InvalidArgument("fit='fixed' requires an explicit height")
    if min_width is not None and min_width < 0:
        raise InvalidArgument("min_width must be non-negative")
    if max_width is not None and max_width <= 0:
        raise InvalidArgument("max_width must be positive")
    if min_width is not None and max_width is not None and min_width > max_width:
        raise InvalidArgument("min_width must not exceed max_width")

    ref = create_group(doc, name=name, parent=parent, transform=transform)
    element = doc.resolve(ref.id)
    if style:
        resolved = resolve_paint_refs(doc, style) or {}
        merged = element.style
        merged.update(resolved)
        element.style = merged
    element.set(SECTION_ATTR, "1")
    element.set(LAYOUT_ATTR, layout)
    element.set(GAP_ATTR, _num(gap))
    element.set(PADDING_ATTR, _num(padding))
    element.set(COLS_ATTR, str(cols))
    element.set(FLOAT_ATTR, float)
    element.set(FIT_ATTR, fit)
    if width is not None:
        element.set(WIDTH_ATTR, _num(width))
    if height is not None:
        element.set(HEIGHT_ATTR, _num(height))
    if min_width is not None:
        element.set(MIN_WIDTH_ATTR, _num(min_width))
    if max_width is not None:
        element.set(MAX_WIDTH_ATTR, _num(max_width))
    return _ref(element)


def edit_section(
    doc: Document,
    target: str,
    *,
    layout: str | None = None,
    gap: float | None = None,
    padding: float | None = None,
    cols: int | None = None,
    float: str | None = None,
    fit: str | None = None,
    width: float | Literal["auto"] | None = None,
    height: float | Literal["auto"] | None = None,
) -> NodeRef:
    """Update a section's layout attributes; width/height accept 'auto' to clear."""
    element = doc.resolve(target)
    if not _is_section(element):
        raise InvalidArgument(f"{target!r} is not a layout section (create one with add_section)")
    if layout is not None:
        if layout not in _LAYOUTS:
            raise InvalidArgument(f"layout must be one of {', '.join(_LAYOUTS)}")
        element.set(LAYOUT_ATTR, layout)
    if gap is not None:
        if gap < 0:
            raise InvalidArgument("gap must be non-negative")
        element.set(GAP_ATTR, _num(gap))
    if padding is not None:
        if padding < 0:
            raise InvalidArgument("padding must be non-negative")
        element.set(PADDING_ATTR, _num(padding))
    if cols is not None:
        if cols < 1:
            raise InvalidArgument("cols must be at least 1")
        element.set(COLS_ATTR, str(cols))
    if float is not None:
        if float not in _FLOATS:
            raise InvalidArgument("float must be 'auto' or 'none'")
        element.set(FLOAT_ATTR, float)
    if fit is not None:
        if fit not in _FITS:
            raise InvalidArgument("fit must be 'grow' or 'fixed'")
        element.set(FIT_ATTR, fit)
    if width is not None:
        if width == "auto":
            element.attrib.pop(WIDTH_ATTR, None)
        elif isinstance(width, int | float):
            if width <= 0:
                raise InvalidArgument("width must be positive or 'auto'")
            element.set(WIDTH_ATTR, _num(width))
        else:
            raise InvalidArgument("width must be positive or 'auto'")
    if height is not None:
        if height == "auto":
            element.attrib.pop(HEIGHT_ATTR, None)
        elif isinstance(height, int | float):
            if height <= 0:
                raise InvalidArgument("height must be positive or 'auto'")
            element.set(HEIGHT_ATTR, _num(height))
        else:
            raise InvalidArgument("height must be positive or 'auto'")
    if str(element.get(FIT_ATTR) or "grow") == "fixed" and element.get(HEIGHT_ATTR) is None:
        raise InvalidArgument("fit='fixed' requires an explicit height")
    return _ref(element)


def pin_node(doc: Document, target: str, pinned: bool = True) -> NodeRef:
    """Pin (or unpin) a section or child node so reflow keeps its current local position."""
    element = doc.resolve(target)
    if pinned:
        element.set(PIN_ATTR, "1")
    else:
        element.attrib.pop(PIN_ATTR, None)
    return _ref(element)


def _local_tag(element: object) -> str:
    return str(getattr(element, "tag", "")).rsplit("}", 1)[-1].lower()


def _text_width_height(element: BaseElement, text: str) -> tuple[float, float] | None:
    style = _text_style(element)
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
        return measure_text(text, font_family=family, font_size=size, bold=bold, italic=italic)
    except FontNotFound:
        return None


def _split_long_token(element: BaseElement, token: str, max_width: float) -> list[str]:
    parts: list[str] = []
    current = ""
    for char in token:
        candidate = current + char
        metrics = _text_width_height(element, candidate)
        if current and metrics is not None and metrics[0] > max_width:
            parts.append(current)
            current = char
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


def _unwrap_layout_text(element: BaseElement) -> str | None:
    source = element.get(_WRAP_SOURCE_ATTR)
    if source is None:
        return None
    for child in list(element):
        if _local_tag(child) == "tspan":
            element.remove(child)
    element.text = str(source)
    return str(source)


def _wrap_text_child(element: BaseElement, max_width: float) -> None:
    """Wrap a `<text>` child onto `<tspan>` lines no wider than `max_width` when needed."""
    if str(getattr(element, "TAG", "")) != "text":
        return
    full = _unwrap_layout_text(element)
    if full is None:
        if any(_local_tag(child) == "tspan" for child in element):
            return  # author-authored multiline text: leave it alone
        full = element.text or ""
    if not full.strip():
        return
    metrics = _text_width_height(element, full)
    if metrics is None:
        return
    width, line_height = metrics
    if width <= max_width + 0.01:
        element.attrib.pop(_WRAP_SOURCE_ATTR, None)
        return

    words = full.split()
    tokens: list[str] = []
    for word in words:
        word_metrics = _text_width_height(element, word)
        if word_metrics is not None and word_metrics[0] > max_width:
            tokens.extend(_split_long_token(element, word, max_width))
        else:
            tokens.append(word)

    lines: list[str] = []
    current = ""
    for token in tokens:
        candidate = token if not current else f"{current} {token}"
        candidate_metrics = _text_width_height(element, candidate)
        if current and candidate_metrics is not None and candidate_metrics[0] > max_width:
            lines.append(current)
            current = token
        else:
            current = candidate
    if current:
        lines.append(current)
    if len(lines) <= 1:
        return

    x_raw = element.get("x")
    y_raw = element.get("y")
    try:
        x0 = float(str(x_raw).rstrip("px")) if x_raw is not None else 0.0
        y0 = float(str(y_raw).rstrip("px")) if y_raw is not None else 0.0
    except ValueError:
        return
    line_step = line_height * 1.15
    element.text = None
    for index, line in enumerate(lines):
        tspan = etree.SubElement(element, f"{{{_SVG_NS}}}tspan")
        tspan.set("x", _num(x0))
        tspan.set("y", _num(y0 + index * line_step))
        tspan.text = line
    element.set(_WRAP_SOURCE_ATTR, full)


def _snapshot_track_origins(doc: Document) -> dict[str, tuple[Track, tuple[float, float]]]:
    """Remember explicit CSS transform-origin anchors and each target's own-space position."""
    snapshot: dict[str, tuple[Track, tuple[float, float]]] = {}
    for track in doc.motion.tracks.values():
        if track.kind != "css" or not needs_css_origin(track):
            continue
        if not isinstance(track.origin, tuple):
            continue
        element = doc.svg.getElementById(track.target)
        if element is None:
            continue
        try:
            point = element.transform.apply_to_point((0.0, 0.0))
            snapshot[track.name] = (track, (float(point[0]), float(point[1])))
        except Exception:
            continue
    return snapshot


def _update_track_origins(
    doc: Document, snapshot: dict[str, tuple[Track, tuple[float, float]]]
) -> None:
    """Shift explicit CSS transform origins with reflowed targets, then re-emit CSS."""
    changed = False
    for name, (_old_track, before) in snapshot.items():
        track = doc.motion.get(name)
        if track is None or not isinstance(track.origin, tuple):
            continue
        element = doc.svg.getElementById(track.target)
        if element is None:
            continue
        try:
            point = element.transform.apply_to_point((0.0, 0.0))
            dx = float(point[0]) - before[0]
            dy = float(point[1]) - before[1]
        except Exception:
            continue
        if abs(dx) <= 1e-9 and abs(dy) <= 1e-9:
            continue
        origin = (round(track.origin[0] + dx, 4), round(track.origin[1] + dy, 4))
        doc.motion.add(replace(track, origin=origin))
        changed = True
    if changed or doc.motion.tracks:
        materialize(doc)


def _place_child(item: _Item, target_x: float, target_y: float) -> None:
    if item.section:
        transform = inkex.Transform()
        transform.add_translate(target_x, target_y)
        item.child.transform = transform
        return
    if item.box is None:
        return
    dx = target_x - item.box[0]
    dy = target_y - item.box[1]
    if abs(dx) <= 1e-9 and abs(dy) <= 1e-9:
        return
    transform = inkex.Transform()
    transform.add_translate(dx, dy)
    item.child.transform = transform @ item.child.transform


def _natural_width(layout: str, items: list[_Item], gap: float, padding: float, cols: int) -> float:
    if not items:
        return 2.0 * padding
    if layout in ("flow", "stack", "overlay"):
        return max(item.width for item in items) + 2.0 * padding
    if layout == "row":
        return sum(item.width for item in items) + gap * (len(items) - 1) + 2.0 * padding
    # grid
    col_widths = [0.0] * cols
    for index, item in enumerate(items):
        col = index % cols
        col_widths[col] = max(col_widths[col], item.width)
    return sum(col_widths) + gap * (cols - 1) + 2.0 * padding


def _layout_section(
    doc: Document,
    section: BaseElement,
    available_width: float,
    policy: _Policy,
) -> tuple[float, float]:
    saved = section.transform
    section.transform = inkex.Transform()
    layout = str(section.get(LAYOUT_ATTR) or "flow")
    if layout not in _LAYOUTS:
        layout = "flow"
    gap = max(0.0, _attr_float(section, GAP_ATTR, 0.0) or 0.0)
    padding = max(0.0, _attr_float(section, PADDING_ATTR, 0.0) or 0.0)
    cols = max(1, _attr_int(section, COLS_ATTR, 1))
    explicit_w = _attr_float(section, WIDTH_ATTR)
    explicit_h = _attr_float(section, HEIGHT_ATTR)
    min_w = _attr_float(section, MIN_WIDTH_ATTR, 0.0) or 0.0
    max_w = _attr_float(section, MAX_WIDTH_ATTR)

    cap = max(1.0, float(available_width))
    if max_w is not None and max_w > 0:
        cap = min(cap, max_w)
    if explicit_w is not None:
        cap = min(cap, explicit_w)
    content_limit = max(1.0, cap - 2.0 * padding)

    items: list[_Item] = []
    for child in list(section):
        if not _is_visual(child) or _is_scenery(child):
            continue
        if child.get(PIN_ATTR) == "1":
            continue
        if _is_section(child):
            child_w, child_h = _layout_section(doc, child, content_limit, policy)
            items.append(_Item(child, child_w, child_h, None, True))
        else:
            if str(getattr(child, "TAG", "")) == "text":
                _wrap_text_child(child, content_limit)
            box = _box_of(child)
            if box is None:
                continue
            items.append(_Item(child, box[2], box[3], box, False))

    if explicit_w is not None:
        box_w = min(explicit_w, max(1.0, available_width))
        if max_w is not None and max_w > 0:
            box_w = min(box_w, max_w)
    else:
        natural = _natural_width(layout, items, gap, padding, cols)
        box_w = min(cap, max(natural, min_w))
    content_limit = max(1.0, box_w - 2.0 * padding)

    explicit_h_final = explicit_h
    if layout in ("flow", "stack"):
        cursor_y = padding
        for item in items:
            _place_child(item, padding, cursor_y)
            cursor_y += item.height + gap
        content_bottom = cursor_y - gap if items else padding
        box_h = explicit_h_final if explicit_h_final is not None else content_bottom + padding
    elif layout == "row":
        cursor_x = padding
        cursor_y = padding
        row_h = 0.0
        right = padding + content_limit
        for item in items:
            if cursor_x > padding + _EPS and cursor_x + item.width > right + _EPS:
                cursor_x = padding
                cursor_y += row_h + gap
                row_h = 0.0
            _place_child(item, cursor_x, cursor_y)
            cursor_x += item.width + gap
            row_h = max(row_h, item.height)
        content_bottom = cursor_y + row_h if items else padding
        box_h = explicit_h_final if explicit_h_final is not None else content_bottom + padding
    elif layout == "grid":
        col_widths = [0.0] * cols
        for index, item in enumerate(items):
            col = index % cols
            col_widths[col] = max(col_widths[col], item.width)
        col_x: list[float] = []
        running = padding
        for width in col_widths:
            col_x.append(running)
            running += width + gap
        row_y = padding
        index = 0
        while index < len(items):
            row_items = items[index : index + cols]
            row_h = max(item.height for item in row_items)
            for col, item in enumerate(row_items):
                _place_child(item, col_x[col], row_y)
            row_y += row_h + gap
            index += cols
        content_bottom = row_y - gap if items else padding
        box_h = explicit_h_final if explicit_h_final is not None else content_bottom + padding
    else:  # overlay
        for item in items:
            _place_child(item, padding, padding)
        content_bottom = padding + max((item.height for item in items), default=0.0)
        box_h = explicit_h_final if explicit_h_final is not None else content_bottom + padding

    if str(section.get(FIT_ATTR) or "grow") == "fixed":
        if explicit_h_final is None:
            section.transform = saved
            raise InvalidArgument("fit='fixed' requires an explicit height")
        box_h = explicit_h_final
    section.transform = inkex.Transform()
    return box_w, max(box_h, 0.0)


def _resize_canvas(
    doc: Document,
    *,
    min_x: float,
    min_y: float,
    new_w: float,
    new_h: float,
    old_w: float,
    old_h: float,
) -> None:
    root = doc.svg
    root.set("width", _num(new_w))
    root.set("height", _num(new_h))
    root.set("viewBox", f"{_num(min_x)} {_num(min_y)} {_num(new_w)} {_num(new_h)}")
    delta_x = new_w - old_w
    delta_y = new_h - old_h
    for element in root.iter():
        tag = str(getattr(element, "TAG", ""))
        if element.get(GROUND_ATTR) == "1" and tag == "rect":
            element.set("x", _num(min_x))
            element.set("y", _num(min_y))
            element.set("width", _num(new_w))
            element.set("height", _num(new_h))
    if abs(delta_x) > _EPS or abs(delta_y) > _EPS:
        for child in root:
            if child.get("data-attribution") == "1" and str(getattr(child, "TAG", "")) == "g":
                transform = inkex.Transform()
                transform.add_translate(delta_x / 2.0, delta_y)
                child.transform = transform @ child.transform


def reflow_layout(
    doc: Document,
    *,
    scope: str | None = None,
    allow_canvas_grow: bool = True,
) -> dict[str, object]:
    """Lay out every section (or one section when ``scope`` is given), growing the canvas."""
    view = doc.viewbox()
    if view is None:
        raise InvalidArgument("the document has no readable canvas size; create_document first")
    policy = _read_policy(doc)
    min_x, min_y, width, height = (float(value) for value in view)
    origin_snapshot = _snapshot_track_origins(doc)

    if scope is not None:
        section = doc.resolve(scope)
        if not _is_section(section):
            raise InvalidArgument(f"{scope!r} is not a layout section")
        saved = section.transform
        section_w, section_h = _layout_section(
            doc, section, max(1.0, width - 2.0 * policy.margin), policy
        )
        section.transform = saved
        _update_track_origins(doc, origin_snapshot)
        return {
            "sections": 1,
            "scope": str(section.get_id()),
            "width": round(section_w, 4),
            "height": round(section_h, 4),
            "canvas_width": width,
            "canvas_height": height,
            "grew": False,
        }

    tree = list(doc.svg)
    top_sections = [e for e in tree if _is_section(e)]
    auto_sections = [e for e in top_sections if str(e.get(FLOAT_ATTR) or "auto") != "none"]
    pinned_sections = [e for e in top_sections if str(e.get(FLOAT_ATTR) or "auto") == "none"]

    grew = False
    old_w, old_h = width, height
    if policy.grow == "both" and allow_canvas_grow and auto_sections:
        needed_w = 0.0
        for section in auto_sections:
            explicit = _attr_float(section, WIDTH_ATTR)
            min_w = _attr_float(section, MIN_WIDTH_ATTR) or 0.0
            needed_w = max(needed_w, explicit or 0.0, min_w)
        content_w = width - 2.0 * policy.margin
        if needed_w > content_w + _EPS:
            required = needed_w + 2.0 * policy.margin
            if required > policy.max_width + _EPS:
                raise InvalidArgument(
                    f"layout needs canvas width {required:g} which exceeds max_width "
                    f"{policy.max_width:g}; raise max_width or narrow the sections"
                )
            _resize_canvas(
                doc,
                min_x=min_x,
                min_y=min_y,
                new_w=required,
                new_h=height,
                old_w=width,
                old_h=height,
            )
            width = required
            grew = True

    content_left = min_x + policy.margin
    content_right = min_x + width - policy.margin
    content_width = max(1.0, width - 2.0 * policy.margin)
    gap = policy.gap

    obstacles: list[Box] = []
    for child in tree:
        if not _is_visual(child) or _is_scenery(child):
            continue
        if _is_section(child):
            continue
        box = _box_of(child)
        if box is not None:
            obstacles.append(box)

    for section in pinned_sections:
        saved = section.transform
        _layout_section(doc, section, content_width, policy)
        section.transform = saved
        box = _box_of(section)
        if box is not None:
            obstacles.append(box)

    placed: list[tuple[BaseElement, float, float, float, float]] = []
    x_cursor = content_left
    y_cursor = min_y + policy.margin
    row_height = 0.0
    max_bottom: float | None = None

    for section in auto_sections:
        box_w, box_h = _layout_section(doc, section, content_width, policy)
        x = x_cursor
        y = y_cursor
        if x > content_left + _EPS and x + box_w > content_right + _EPS:
            x = content_left
            y = y_cursor + row_height + gap
            row_height = 0.0
            y_cursor = y
        while True:
            candidate = (x, y, box_w, box_h)
            colliding = [obs for obs in obstacles if _intersects(candidate, obs)]
            if not colliding:
                break
            y = max(obs[1] + obs[3] for obs in colliding) + gap
            x = content_left
            row_height = 0.0
            y_cursor = y
        transform = inkex.Transform()
        transform.add_translate(x, y)
        section.transform = transform
        placed.append((section, x, y, box_w, box_h))
        x_cursor = x + box_w + gap
        row_height = max(row_height, box_h)
        bottom = y + box_h
        max_bottom = bottom if max_bottom is None else max(max_bottom, bottom)

    new_width = width
    new_height = height
    if max_bottom is not None:
        needed_bottom = max_bottom + policy.margin
        canvas_bottom = min_y + height
        if needed_bottom > canvas_bottom + _EPS:
            if not allow_canvas_grow or policy.grow == "none":
                overflow = needed_bottom - canvas_bottom
                raise InvalidArgument(
                    f"layout overflows the {width:g}x{height:g} canvas by {overflow:g} units; "
                    "allow canvas growth or enlarge the canvas"
                )
            new_height = math.ceil(needed_bottom - 1e-9)
            if new_height > policy.max_height + _EPS:
                raise InvalidArgument(
                    f"layout needs canvas height {new_height:g} which exceeds max_height "
                    f"{policy.max_height:g}; raise max_height or reduce content"
                )
            _resize_canvas(
                doc,
                min_x=min_x,
                min_y=min_y,
                new_w=width,
                new_h=new_height,
                old_w=width,
                old_h=height,
            )
            grew = True

    _update_track_origins(doc, origin_snapshot)

    return {
        "sections": len(placed) + len(pinned_sections),
        "placed": [
            {
                "id": str(section.get_id()),
                "name": getattr(section, "label", None),
                "x": round(x, 4),
                "y": round(y, 4),
                "width": round(box_w, 4),
                "height": round(box_h, 4),
            }
            for section, x, y, box_w, box_h in placed
        ],
        "pinned": len(pinned_sections),
        "canvas_width": new_width,
        "canvas_height": new_height,
        "grew": grew,
        "width_delta": new_width - old_w,
        "height_delta": new_height - old_h,
    }


# --- explicit vertical stacks --------------------------------------------------


@dataclass(frozen=True, slots=True)
class StackItem:
    """One node in a :func:`space_vertical` stack: the node and the gap BELOW it."""

    target: str
    gap: float = 0.0


def space_vertical(
    doc: Document,
    items: list[StackItem],
    *,
    start_y: float | None = None,
) -> list[dict[str, float | str]]:
    """Stack nodes top-to-bottom with exact bbox GAPS — reflow without recomputing coordinates.

    Each node is moved with :func:`translate_node` (its children and transform follow) so the
    world box top of the next node sits ``gap`` user units below the previous node's box
    bottom. With ``start_y`` the first node's top is pinned to it; without it the first node
    stays where it is. Boxes come from :func:`get_bbox` — the geometric box the audit bounds
    checks use (the shaped text box for text).

    Returns one ``{target, top, bottom}`` per item, in placement order.
    """
    if not items:
        raise InvalidArgument("space_vertical needs at least one item")
    for item in items:
        if not math.isfinite(item.gap):
            raise InvalidArgument(f"gap for {item.target!r} must be a finite number")
    placed: list[dict[str, float | str]] = []
    cursor = start_y
    for index, item in enumerate(items):
        box = get_bbox(doc, item.target)
        if box is None:
            raise InvalidArgument(
                f"{item.target!r} has no bounding box (an empty node cannot be stacked)"
            )
        top = box["y"]
        if cursor is not None:
            dy = cursor - box["y"]
            if abs(dy) > 1e-9:
                translate_node(doc, item.target, dx=0.0, dy=dy)
            top = cursor
        bottom = top + box["height"]
        placed.append({"target": item.target, "top": round(top, 3), "bottom": round(bottom, 3)})
        cursor = bottom + item.gap if index + 1 < len(items) else None
    return placed
