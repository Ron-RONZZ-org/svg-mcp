"""Marker baking: materialise ``marker-start/mid/end`` references as real geometry.

Imported artwork often relies on SVG markers (arrowheads, dots). Marker geometry lives in
``<defs>`` with its own local coordinate system, which makes it invisible to per-node paint
editing, bounding-box checks and auditing. ``bake_markers`` replaces every marker instance on
ordinary shapes with an equivalent group of cloned geometry, then optionally prunes the now
unreferenced marker definitions.
"""

from __future__ import annotations

import copy
import math
import re

import inkex
from inkex import BaseElement

from ..model.document import Document
from ..model.handles import NodeRef
from ..query.select import effective_style, own_style

_MARKER_PROPS = ("marker-start", "marker-mid", "marker-end")
_MARKER_REF = re.compile(r"url\(\s*['\"]?#([^)'\"\s]+)")
_INSKAPE_LABEL = "{http://www.inkscape.org/namespaces/inkscape}label"
_NON_VISUAL = frozenset({"title", "desc", "metadata", "style"})

Vertex = tuple[float, float]
Tangent = tuple[float, float]


def _local_tag(element: object) -> str:
    return str(getattr(element, "tag", "")).rsplit("}", 1)[-1]


def _marker_ref(value: str | None) -> str | None:
    if not value or value.strip().lower() == "none":
        return None
    match = _MARKER_REF.search(value)
    if match:
        return match.group(1)
    stripped = value.strip().lstrip("#")
    return stripped or None


def _float_attr(element: BaseElement, name: str, default: float = 0.0) -> float:
    raw = element.get(name)
    if raw is None:
        return default
    match = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))", str(raw))
    return float(match.group(1)) if match else default


def _length_attr(element: BaseElement, name: str, default: float) -> float:
    return _float_attr(element, name, default)


def _parse_orient(value: str | None) -> tuple[str, float]:
    text = (value or "0").strip().lower()
    if text in ("auto", "auto-start-reverse"):
        return text, 0.0
    match = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(deg|rad|grad|turn)?\s*$", text)
    if not match:
        return "0", 0.0
    number = float(match.group(1))
    unit = match.group(2) or "deg"
    factor = {"deg": 1.0, "rad": 180.0 / math.pi, "grad": 0.9, "turn": 360.0}[unit]
    return "angle", number * factor


def _translate(dx: float, dy: float) -> inkex.Transform:
    transform = inkex.Transform()
    transform.add_translate(dx, dy)
    return transform


def _scale(sx: float, sy: float) -> inkex.Transform:
    transform = inkex.Transform()
    transform.add_scale(sx, sy)
    return transform


def _rotate(degrees: float) -> inkex.Transform:
    transform = inkex.Transform()
    transform.add_rotate(degrees)
    return transform


def _viewbox_transform(marker: BaseElement) -> inkex.Transform:
    """Map the marker's viewBox into its markerWidth×markerHeight viewport (best effort)."""
    raw_vb = marker.get("viewBox")
    if not raw_vb:
        return inkex.Transform()
    parts = [part for part in str(raw_vb).replace(",", " ").split() if part]
    if len(parts) != 4:
        return inkex.Transform()
    try:
        vx, vy, vw, vh = (float(part) for part in parts)
    except ValueError:
        return inkex.Transform()
    if vw <= 0 or vh <= 0:
        return inkex.Transform()
    mw = _length_attr(marker, "markerWidth", 3.0)
    mh = _length_attr(marker, "markerHeight", 3.0)
    par = str(marker.get("preserveAspectRatio") or "xMidYMid meet").split()
    align = par[0] if par else "xMidYMid"
    meet_or_slice = par[1] if len(par) > 1 else "meet"
    if align == "none":
        sx, sy = mw / vw, mh / vh
        return _scale(sx, sy) @ _translate(-vx, -vy)
    sx = mw / vw
    sy = mh / vh
    scale = min(sx, sy) if meet_or_slice != "slice" else max(sx, sy)
    extra_x = mw - vw * scale
    extra_y = mh - vh * scale
    offset_x = 0.0 if "xMin" in align else extra_x if "xMax" in align else extra_x / 2
    offset_y = 0.0 if "YMin" in align else extra_y if "YMax" in align else extra_y / 2
    return _translate(offset_x, offset_y) @ _scale(scale, scale) @ _translate(-vx, -vy)


def _vec(a: Vertex, b: Vertex) -> Tangent:
    return (b[0] - a[0], b[1] - a[1])


def _unit(v: Tangent) -> Tangent | None:
    length = math.hypot(v[0], v[1])
    if length <= 1e-12:
        return None
    return (v[0] / length, v[1] / length)


def _angle(v: Tangent | None) -> float:
    if v is None:
        return 0.0
    return math.degrees(math.atan2(v[1], v[0]))


def _geometry_vertices(
    element: BaseElement,
) -> list[tuple[Vertex, Tangent | None, Tangent | None]] | None:
    """Every vertex of the shape with (incoming, outgoing) tangent direction vectors."""
    try:
        path = element.get_path().to_absolute()
        superpaths = path.to_superpath()
    except Exception:
        return None
    vertices: list[tuple[Vertex, Tangent | None, Tangent | None]] = []
    for sub in superpaths:
        if not sub:
            continue
        points = [(float(node[1][0]), float(node[1][1])) for node in sub]
        for index, node in enumerate(sub):
            point = points[index]
            in_handle = (float(node[0][0]), float(node[0][1]))
            out_handle = (float(node[2][0]), float(node[2][1]))
            prev_point = points[index - 1] if index > 0 else None
            next_point = points[index + 1] if index + 1 < len(points) else None
            incoming = _unit(_vec(in_handle, point))
            if incoming is None and prev_point is not None:
                incoming = _unit(_vec(prev_point, point))
            outgoing = _unit(_vec(point, out_handle))
            if outgoing is None and next_point is not None:
                outgoing = _unit(_vec(point, next_point))
            vertices.append((point, incoming, outgoing))
    return vertices or None


def _mid_angle(incoming: Tangent | None, outgoing: Tangent | None) -> float:
    if incoming and outgoing:
        total = (incoming[0] + outgoing[0], incoming[1] + outgoing[1])
        unit = _unit(total)
        if unit is not None:
            return _angle(unit)
        return _angle(outgoing)
    return _angle(outgoing or incoming)


def _clone_children(marker: BaseElement, group: inkex.Group) -> int:
    """Deep-copy the marker's rendered children into ``group`` with fresh ids."""
    count = 0
    for child in marker:
        if _local_tag(child) in _NON_VISUAL:
            continue
        clone = copy.deepcopy(child)
        for node in clone.iter():
            node.attrib.pop("id", None)
            node.attrib.pop(_INSKAPE_LABEL, None)
        group.append(clone)
        count += 1
    return count


def _reference_ids(doc: Document) -> set[str]:
    referenced: set[str] = set()
    for element in doc.svg.iter():
        if _local_tag(element) in {"marker"}:
            continue
        for prop in _MARKER_PROPS:
            raw = element.get(prop)
            if raw is None:
                style = own_style(element)
                raw = style.get(prop)
            ref = _marker_ref(str(raw)) if raw is not None else None
            if ref:
                referenced.add(ref)
    return referenced


def bake_markers(
    doc: Document,
    *,
    targets: list[str] | None = None,
    prune: bool = True,
) -> dict[str, object]:
    """Replace ``marker-start/mid/end`` references with real (cloned) marker geometry.

    Each marker instance becomes a ``<g data-baked-marker="<marker id>">`` sibling placed
    directly after the referencing shape, carrying the anchor translation, orientation
    (``auto``/``auto-start-reverse``/numeric angle), ``markerUnits`` scaling (stroke-width) and
    reference-point offset (``refX``/``refY``), plus the marker's ``viewBox`` mapping when one is
    declared. The original ``marker-*`` declarations are removed from the element.

    Only shape elements with parsable outline geometry are handled; text and shapes with no
    usable path are reported under ``skipped``. With ``prune=true`` marker definitions that are
    no longer referenced anywhere are deleted from ``<defs>``.

    Returns ``{baked, nodes: [group ids], skipped: [{node, reason}], pruned: [marker ids]}``.
    """
    if targets is not None:
        elements = [doc.resolve(target) for target in targets]
    else:
        elements = [
            element
            for element in doc.svg.descendants()
            if element is not doc.svg
            and not Document._in_defs(element)
            and _local_tag(element) not in _NON_VISUAL
            and any(
                own_style(element).get(prop) is not None or element.get(prop) is not None
                for prop in _MARKER_PROPS
            )
        ]

    nodes: list[NodeRef] = []
    skipped: list[dict[str, str]] = []
    for element in elements:
        own = own_style(element)
        props: dict[str, str] = {}
        for prop in _MARKER_PROPS:
            raw = own.get(prop)
            if raw is None:
                raw = element.get(prop)
            if raw is not None:
                props[prop] = str(raw)
        if not props:
            continue
        element_id = str(element.get_id())
        vertices = _geometry_vertices(element)
        if vertices is None:
            skipped.append({"node": element_id, "reason": "shape has no parsable outline geometry"})
            continue
        style = effective_style(element)
        stroke_width_raw = style.get("stroke-width")
        stroke_width = 1.0
        if stroke_width_raw:
            match = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))", str(stroke_width_raw))
            if match:
                stroke_width = float(match.group(1))
        resolved_any: dict[str, str | None] = {}
        for prop, raw in props.items():
            ref_id = _marker_ref(raw)
            if ref_id is None:
                resolved_any[prop] = None
                continue
            marker = doc.svg.getElementById(ref_id)
            if marker is None or _local_tag(marker) != "marker":
                skipped.append(
                    {"node": element_id, "reason": f"{prop} references missing marker {ref_id!r}"}
                )
                continue
            resolved_any[prop] = ref_id
            units = str(marker.get("markerUnits") or "strokeWidth")
            unit_scale = stroke_width if units == "strokeWidth" else 1.0
            ref_x = _float_attr(marker, "refX", 0.0)
            ref_y = _float_attr(marker, "refY", 0.0)
            orient_mode, orient_angle = _parse_orient(marker.get("orient"))
            vb_transform = _viewbox_transform(marker)
            start_vertex = vertices[0]
            end_vertex = vertices[-1]
            if prop == "marker-start":
                instances = [
                    (start_vertex[0], _angle(start_vertex[2]), orient_mode == "auto-start-reverse")
                ]
            elif prop == "marker-end":
                instances = [(end_vertex[0], _angle(end_vertex[1]), False)]
            else:
                instances = [
                    (vertex[0], _mid_angle(vertex[1], vertex[2]), False)
                    for vertex in vertices[1:-1]
                ]
            for anchor, auto_angle, reverse in instances:
                angle = orient_angle if orient_mode == "angle" else auto_angle
                if reverse:
                    angle += 180.0
                local = (
                    _translate(anchor[0], anchor[1])
                    @ _rotate(angle)
                    @ _scale(unit_scale, unit_scale)
                    @ _translate(-ref_x, -ref_y)
                    @ vb_transform
                )
                transform = element.transform @ local
                group = inkex.Group()
                group.set("id", doc.new_id("baked-marker"))
                group.set("data-baked-marker", ref_id)
                group.set("data-baked-from", element_id)
                group.set("data-category", "group")
                if _clone_children(marker, group) == 0:
                    skipped.append(
                        {
                            "node": element_id,
                            "reason": f"marker {ref_id!r} has no drawable children",
                        }
                    )
                    continue
                group.transform = transform
                element.addnext(group)
                nodes.append(NodeRef(id=str(group.get("id")), tag="g", name=None))

        # Clear the marker declarations we materialised (leave unresolved ones for diagnosis).
        style_dict = dict(element.style)
        for prop in props:
            if resolved_any.get(prop) is None and _marker_ref(props[prop]) is not None:
                continue  # missing marker reference: keep the declaration visible
            if prop in style_dict:
                del style_dict[prop]
            if element.get(prop) is not None:
                element.attrib.pop(prop, None)
        if style_dict:
            element.style = inkex.Style(style_dict)
        else:
            element.attrib.pop("style", None)

    pruned: list[str] = []
    if prune:
        referenced = _reference_ids(doc)
        for marker in [el for el in doc.svg.iter() if _local_tag(el) == "marker"]:
            marker_id = str(marker.get("id") or "")
            if marker_id and marker_id not in referenced:
                marker.delete()
                pruned.append(marker_id)

    return {
        "baked": len(nodes),
        "nodes": [node.id for node in nodes],
        "skipped": skipped,
        "pruned": pruned,
    }
