"""Anchor geometry: where a line meets a node's rendered outline.

Both the ``path_point`` query and the ``add_loads`` facade ask the same question — "where does a
vertical (or horizontal) line at x (or y) cross this member, and what is the local tangent
there?" — so the outline sampling, the crossing and the normal math live here.

A node's outline is read in WORLD space: the element's composed transform is applied to its own
``path`` (inkex turns rect/circle/ellipse/polygon/line into a path, and arcs into cubics), and
each subpath is sampled into a polyline fine enough for a diagram. A group is flattened to the
union of its shape descendants.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import inkex
from inkex import BaseElement

from .model.document import Document
from .model.errors import InvalidArgument

Point = tuple[float, float]

_EPS = 1e-9
_STEPS = 24


def unit(vector: Sequence[float]) -> Point:
    """Normalise a 2-D vector; a zero vector is an error, not a silent default."""
    try:
        dx, dy = float(vector[0]), float(vector[1])
    except (IndexError, TypeError, ValueError):
        raise InvalidArgument("direction must be a pair [dx, dy] of numbers") from None
    length = math.hypot(dx, dy)
    if length <= _EPS:
        raise InvalidArgument("direction must be a non-zero [dx, dy] vector")
    return dx / length, dy / length


def _sample_cubic(p0: Point, p1: Point, p2: Point, p3: Point, steps: int) -> list[Point]:
    points: list[Point] = []
    for index in range(1, steps + 1):
        t = index / steps
        u = 1.0 - t
        points.append(
            (
                u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
            )
        )
    return points


def _path_polylines(path: inkex.Path, *, steps: int = _STEPS) -> list[list[Point]]:
    """Sample a path into one polyline per subpath.

    ``to_superpath`` expresses every segment as cubics in the form ``[in_control, anchor,
    out_control]`` per node (closing ``Z`` becomes a final node repeating the first), so the
    same cubic sampler covers lines, quadratics, smooth shorthands and arcs.
    """
    polylines: list[list[Point]] = []
    for nodes in path.to_superpath():
        if not nodes:
            continue
        first = nodes[0][1]
        points: list[Point] = [(float(first[0]), float(first[1]))]
        for prev, nxt in zip(nodes, nodes[1:], strict=False):
            p0 = (float(prev[1][0]), float(prev[1][1]))
            p1 = (float(prev[2][0]), float(prev[2][1]))
            p2 = (float(nxt[0][0]), float(nxt[0][1]))
            p3 = (float(nxt[1][0]), float(nxt[1][1]))
            points.extend(_sample_cubic(p0, p1, p2, p3, steps))
        polylines.append(points)
    return polylines


def _shape_descendants(node: BaseElement) -> Iterator[BaseElement]:
    if isinstance(node, inkex.ShapeElement):
        yield node
        return
    for child in node:
        if not isinstance(child, BaseElement):
            continue
        yield from _shape_descendants(child)


def world_subpaths(element: BaseElement, *, steps: int = _STEPS) -> list[list[Point]]:
    """World-space polylines of a shape (or the union of a group's shape descendants)."""
    polylines: list[list[Point]] = []
    for shape in _shape_descendants(element):
        try:
            path = inkex.Path(shape.path)
        except Exception:  # pragma: no cover - a shape class without path geometry
            continue
        if len(path) == 0:
            continue
        transformed = path.transform(shape.composed_transform())
        polylines.extend(_path_polylines(inkex.Path(transformed), steps=steps))
    return polylines


def stroke_width(element: BaseElement) -> float:
    """The element's visible stroke width in user units (0 when its stroke is none).

    Read from the inline style first (what our constructors write), then the attributes.
    Class-only theme styling is not resolved here: a member whose width is only in a theme
    class falls back to the centreline, which still lands on the member.
    """
    style = element.style
    stroke = style.get("stroke")
    if stroke is None:
        stroke = element.get("stroke")
    if stroke is None or str(stroke).strip() in ("", "none"):
        return 0.0
    raw = style.get("stroke-width")
    if raw is None:
        raw = element.get("stroke-width")
    if raw is None:
        return 1.0
    try:
        return max(0.0, float(str(raw).replace("px", "").strip()))
    except ValueError:
        return 1.0


@dataclass(frozen=True, slots=True)
class Crossing:
    """A crossing of the query line with the outline, with the local segment it came from."""

    point: Point
    tangent: Point
    start: Point
    end: Point


def _segment_crossing(
    p: Point, q: Point, *, x: float | None, y: float | None
) -> tuple[Point, Point] | None:
    (x1, y1), (x2, y2) = p, q
    dx, dy = x2 - x1, y2 - y1
    if x is not None:
        if abs(dx) <= _EPS:
            if abs(x1 - x) > 1e-6:
                return None
            return ((x1 + x2) / 2.0, (y1 + y2) / 2.0), (1.0, 0.0)
        t = (x - x1) / dx
    else:
        if y is None:
            raise InvalidArgument("give exactly one of x (vertical line) or y (horizontal line)")
        if abs(dy) <= _EPS:
            if abs(y1 - y) > 1e-6:
                return None
            return ((x1 + x2) / 2.0, (y1 + y2) / 2.0), (0.0, 1.0)
        t = (y - y1) / dy
    if t < -1e-9 or t > 1.0 + 1e-9:
        return None
    px, py = x1 + t * dx, y1 + t * dy
    length = math.hypot(dx, dy)
    if length <= _EPS:
        return None
    return (px, py), (dx / length, dy / length)


def crossings(
    subpaths: Sequence[Sequence[Point]], *, x: float | None = None, y: float | None = None
) -> list[Crossing]:
    """Crossings of the polyline outline with the line ``x = const`` (or ``y = const``).

    Duplicates at segment joins are merged.
    """
    if (x is None) == (y is None):
        raise InvalidArgument("give exactly one of x (vertical line) or y (horizontal line)")
    hits: list[Crossing] = []
    for line in subpaths:
        for p, q in zip(line, line[1:], strict=False):
            found = _segment_crossing(p, q, x=x, y=y)
            if found is None:
                continue
            point, tangent = found
            if any(
                math.hypot(point[0] - hit.point[0], point[1] - hit.point[1]) <= 1e-6 for hit in hits
            ):
                continue
            hits.append(Crossing(point=point, tangent=tangent, start=p, end=q))
    return hits


def surface_point(
    crossing: Crossing,
    *,
    distance: float,
    direction: Point,
    x: float | None = None,
    y: float | None = None,
) -> Point:
    """The crossing moved ``distance`` off the centreline onto the arrow's side of the stroke.

    The local segment is offset by ``distance`` along the side normal (the side an arrow
    travelling along ``direction`` arrives from) and re-crossed with the SAME query line, so the
    returned point keeps the queried x (or y) — a vertical arrow stays vertical and still ends
    on the member's surface, even on a sloped or curved member.
    """
    normal = side_normal(crossing.tangent, direction)
    if distance == 0:
        return crossing.point
    shifted_start = (
        crossing.start[0] + normal[0] * distance,
        crossing.start[1] + normal[1] * distance,
    )
    shifted_end = (
        crossing.end[0] + normal[0] * distance,
        crossing.end[1] + normal[1] * distance,
    )
    # Intersect the offset segment's LINE (not the clamped segment): the query line may cross
    # exactly at a polyline vertex, where the shifted segment's x/y range no longer contains it.
    (x1, y1), (x2, y2) = shifted_start, shifted_end
    if x is not None:
        if abs(x2 - x1) > _EPS:
            t = (x - x1) / (x2 - x1)
            return (x, y1 + t * (y2 - y1))
    elif y is not None and abs(y2 - y1) > _EPS:
        t = (y - y1) / (y2 - y1)
        return (x1 + t * (x2 - x1), y)
    return (
        crossing.point[0] + normal[0] * distance,
        crossing.point[1] + normal[1] * distance,
    )


def side_normal(tangent: Point, direction: Point) -> Point:
    """Unit normal to ``tangent`` on the side the arrow arrives FROM (``n · direction < 0``)."""
    tx, ty = unit(tangent)
    first = (-ty, tx)
    if first[0] * direction[0] + first[1] * direction[1] < 0:
        return first
    return (ty, -tx)


def normal_toward(tangent: Point, direction: Point) -> Point:
    """Unit normal to ``tangent`` pointing the same general way as ``direction``."""
    tx, ty = unit(tangent)
    first = (-ty, tx)
    if first[0] * direction[0] + first[1] * direction[1] >= 0:
        return first
    return (ty, -tx)


def default_target(doc: Document) -> BaseElement:
    """The deformed member when ``add_loads`` is called without ``target``.

    Follows DEFORMATION FIGURES: a node named ``deformed-…`` (or ``final-…``) is the solid
    deformed shape. One such node is unambiguous; none or several is a clear error naming the
    candidates, never a guess.
    """
    matches = [
        node
        for node in doc.svg.descendants()
        if str(getattr(node, "label", "") or "").startswith(("deformed-", "final-"))
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise InvalidArgument(
            "target omitted and no node is named deformed-… / final-…; pass target=<node>"
        )
    names = ", ".join(f"{getattr(node, 'label', None)!r}" for node in matches[:8])
    raise InvalidArgument(
        f"target omitted but several deformed nodes exist ({names}); pass target=<node>"
    )
