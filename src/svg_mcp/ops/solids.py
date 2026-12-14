"""Wireframe 3D solids: box, sphere, cone and cylinder.

Each facade computes the projection and the hidden/visible split in code, so the model supplies
only the 3D parameters — no coordinate arithmetic. Visible edges are solid, hidden edges dashed.
Each solid is wrapped in one ``<g data-solid=…>`` carrying its construction parameters (and each
edge carries ``data-solid-part``), so a re-import keeps the solid recognisable as one object.
"""

from __future__ import annotations

import json

from ..geom3d import (
    BOX_EDGES,
    Projection,
    Vec3,
    basis_from_normal,
    circle_points,
    edge_vertices,
    polyline_path,
    projected,
    split_by_depth,
)
from ..model.document import Document
from .construct import add_path, create_group

Style = dict[str, str]

_VISIBLE: Style = {
    "fill": "none",
    "stroke": "#1a1a1a",
    "stroke-width": "0.7",
    "stroke-linejoin": "round",
    "stroke-linecap": "round",
}
_HIDDEN: Style = {
    "fill": "none",
    "stroke": "#1a1a1a",
    "stroke-width": "0.5",
    "stroke-dasharray": "4 3",
    "stroke-linecap": "round",
}


def _styles(style: Style | None, hidden_style: Style | None) -> tuple[Style, Style]:
    return ({**_VISIBLE, **(style or {})}, {**_HIDDEN, **(hidden_style or {})})


def _start_solid(
    doc: Document,
    *,
    kind: str,
    params: dict[str, object],
    name_prefix: str,
) -> str:
    """Create the semantic ``<g>`` a wireframe solid lives in and stamp its construction spec.

    The group is what makes a re-imported SVG recognise the solid as one object (and what carries
    the parameters needed to regenerate it) instead of an unrelated pile of flattened paths.
    """
    group = create_group(doc, name=name_prefix)
    element = doc.resolve(group.id)
    element.set(
        "data-solid",
        json.dumps({"kind": kind, "params": params}, separators=(",", ":")),
    )
    element.set("aria-label", f"{kind} {name_prefix}".strip())
    return group.id


def _curve(
    doc: Document,
    points: list[tuple[float, float]],
    style: Style,
    *,
    name: str,
    parent: str,
    closed: bool = False,
) -> str:
    d = polyline_path(points, closed=closed)
    if not d:
        return ""
    ref = add_path(doc, d=d, parent=parent, name=name, style=style, themed=False)
    doc.resolve(ref.id).set("data-solid-part", name)
    return ref.id


def add_box3d(
    doc: Document,
    *,
    origin: Vec3,
    u: Vec3,
    v: Vec3,
    w: Vec3,
    k: float = 0.5,
    m: float = 0.5,
    origin_screen: tuple[float, float] = (0.0, 0.0),
    style: Style | None = None,
    hidden_style: Style | None = None,
    name_prefix: str = "box3d",
) -> dict[str, object]:
    """Add a parallelepiped wireframe; the three edges at the far vertex are hidden."""
    params: dict[str, object] = {
        "origin": origin,
        "u": u,
        "v": v,
        "w": w,
        "k": k,
        "m": m,
        "origin_screen": origin_screen,
    }
    if style is not None:
        params["style"] = style
    if hidden_style is not None:
        params["hidden_style"] = hidden_style
    group = _start_solid(doc, kind="box3d", params=params, name_prefix=name_prefix)
    projection = Projection(k=k, m=m, origin=origin, origin_screen=origin_screen)
    vertices = edge_vertices(origin, u, v, w)
    points = projected(vertices, projection)
    depths = [projection.depth(vertex) for vertex in vertices]
    far = min(range(len(vertices)), key=depths.__getitem__)
    visible, hidden = _styles(style, hidden_style)

    nodes: list[str] = []
    hidden_edges: list[list[int]] = []
    for index, (a, b) in enumerate(BOX_EDGES):
        is_hidden = far in (a, b)
        if is_hidden:
            hidden_edges.append([a, b])
        node_id = _curve(
            doc,
            [points[a], points[b]],
            hidden if is_hidden else visible,
            name=f"{name_prefix}-{'hidden' if is_hidden else 'edge'}-{index + 1}",
            parent=group,
        )
        if node_id:
            nodes.append(node_id)

    return {
        "group": group,
        "vertices": [
            {"index": index, "x": point[0], "y": point[1]} for index, point in enumerate(points)
        ],
        "hidden_edges": hidden_edges,
        "nodes": nodes,
    }


def add_sphere3d(
    doc: Document,
    *,
    center: Vec3,
    radius: float,
    k: float = 0.5,
    m: float = 0.5,
    origin_screen: tuple[float, float] = (0.0, 0.0),
    style: Style | None = None,
    hidden_style: Style | None = None,
    equator: bool = True,
    meridian: bool = True,
    name_prefix: str = "sphere3d",
) -> dict[str, object]:
    """Add a wireframe sphere: silhouette plus optional equator/meridian great circles."""
    params: dict[str, object] = {
        "center": center,
        "radius": radius,
        "k": k,
        "m": m,
        "origin_screen": origin_screen,
        "equator": equator,
        "meridian": meridian,
    }
    if style is not None:
        params["style"] = style
    if hidden_style is not None:
        params["hidden_style"] = hidden_style
    group = _start_solid(doc, kind="sphere3d", params=params, name_prefix=name_prefix)
    projection = Projection(k=k, m=m, origin=center, origin_screen=origin_screen)
    visible, hidden = _styles(style, hidden_style)
    nodes: list[str] = []

    view_basis = basis_from_normal(projection.view())
    silhouette = projected(circle_points(center, radius, view_basis[0], view_basis[1]), projection)
    node_id = _curve(
        doc, silhouette, visible, name=f"{name_prefix}-silhouette", parent=group, closed=True
    )
    if node_id:
        nodes.append(node_id)

    great_circles: list[tuple[str, Vec3, Vec3]] = []
    if equator:
        great_circles.append(("equator", (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
    if meridian:
        great_circles.append(("meridian", (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))
    for label, e1, e2 in great_circles:
        front, back, _near, _far = split_by_depth(circle_points(center, radius, e1, e2), projection)
        front_id = _curve(
            doc,
            projected(front, projection),
            visible,
            name=f"{name_prefix}-{label}-visible",
            parent=group,
        )
        back_id = _curve(
            doc,
            projected(back, projection),
            hidden,
            name=f"{name_prefix}-{label}-hidden",
            parent=group,
        )
        nodes.extend(node_id for node_id in (front_id, back_id) if node_id)

    return {"group": group, "nodes": nodes}


def add_cone3d(
    doc: Document,
    *,
    base_center: Vec3,
    radius: float,
    apex: Vec3,
    k: float = 0.5,
    m: float = 0.5,
    origin_screen: tuple[float, float] = (0.0, 0.0),
    style: Style | None = None,
    hidden_style: Style | None = None,
    name_prefix: str = "cone3d",
) -> dict[str, object]:
    """Add a wireframe cone: base ellipse with hidden arc plus the two silhouette lines."""
    params: dict[str, object] = {
        "base_center": base_center,
        "radius": radius,
        "apex": apex,
        "k": k,
        "m": m,
        "origin_screen": origin_screen,
    }
    if style is not None:
        params["style"] = style
    if hidden_style is not None:
        params["hidden_style"] = hidden_style
    group = _start_solid(doc, kind="cone3d", params=params, name_prefix=name_prefix)
    projection = Projection(k=k, m=m, origin=base_center, origin_screen=origin_screen)
    visible, hidden = _styles(style, hidden_style)
    nodes: list[str] = []

    points = circle_points(base_center, radius, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    front, back, near, far = split_by_depth(points, projection)
    front_id = _curve(
        doc,
        projected(front, projection),
        visible,
        name=f"{name_prefix}-base-visible",
        parent=group,
    )
    back_id = _curve(
        doc,
        projected(back, projection),
        hidden,
        name=f"{name_prefix}-base-hidden",
        parent=group,
    )
    nodes.extend(node_id for node_id in (front_id, back_id) if node_id)

    apex_screen = projection.project(apex)
    for index, point in enumerate((near, far), start=1):
        edge_id = _curve(
            doc,
            [apex_screen, projection.project(point)],
            visible,
            name=f"{name_prefix}-side-{index}",
            parent=group,
        )
        if edge_id:
            nodes.append(edge_id)

    return {"group": group, "nodes": nodes}


def add_cylinder3d(
    doc: Document,
    *,
    base_center: Vec3,
    radius: float,
    height: float,
    axis: Vec3 = (0.0, 0.0, 1.0),
    k: float = 0.5,
    m: float = 0.5,
    origin_screen: tuple[float, float] = (0.0, 0.0),
    style: Style | None = None,
    hidden_style: Style | None = None,
    name_prefix: str = "cylinder3d",
) -> dict[str, object]:
    """Add a wireframe cylinder: two ellipses with hidden arcs plus two side lines."""
    params: dict[str, object] = {
        "base_center": base_center,
        "radius": radius,
        "height": height,
        "axis": axis,
        "k": k,
        "m": m,
        "origin_screen": origin_screen,
    }
    if style is not None:
        params["style"] = style
    if hidden_style is not None:
        params["hidden_style"] = hidden_style
    group = _start_solid(doc, kind="cylinder3d", params=params, name_prefix=name_prefix)
    projection = Projection(k=k, m=m, origin=base_center, origin_screen=origin_screen)
    visible, hidden = _styles(style, hidden_style)
    nodes: list[str] = []

    axis_norm = _normalize(axis)
    top_center = (
        base_center[0] + axis_norm[0] * height,
        base_center[1] + axis_norm[1] * height,
        base_center[2] + axis_norm[2] * height,
    )
    e1, e2 = basis_from_normal(axis_norm)

    top_points = circle_points(top_center, radius, e1, e2)
    bottom_points = circle_points(base_center, radius, e1, e2)
    top_front, top_back, top_near, top_far = split_by_depth(top_points, projection)
    bottom_front, bottom_back, bottom_near, bottom_far = split_by_depth(bottom_points, projection)

    for label, front, back in (
        ("top", top_front, top_back),
        ("bottom", bottom_front, bottom_back),
    ):
        front_id = _curve(
            doc,
            projected(front, projection),
            visible,
            name=f"{name_prefix}-{label}-visible",
            parent=group,
        )
        back_id = _curve(
            doc,
            projected(back, projection),
            hidden,
            name=f"{name_prefix}-{label}-hidden",
            parent=group,
        )
        nodes.extend(node_id for node_id in (front_id, back_id) if node_id)

    for index, (upper, lower) in enumerate(
        ((top_near, bottom_near), (top_far, bottom_far)), start=1
    ):
        edge_id = _curve(
            doc,
            [projection.project(upper), projection.project(lower)],
            visible,
            name=f"{name_prefix}-side-{index}",
            parent=group,
        )
        if edge_id:
            nodes.append(edge_id)

    return {"group": group, "nodes": nodes}


def _normalize(vector: Vec3) -> Vec3:
    length = (vector[0] ** 2 + vector[1] ** 2 + vector[2] ** 2) ** 0.5
    if length == 0:
        return (0.0, 0.0, 1.0)
    return (vector[0] / length, vector[1] / length, vector[2] / length)
