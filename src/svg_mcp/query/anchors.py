"""Where a line meets a node's outline: the ``path_point`` query."""

from __future__ import annotations

from collections.abc import Sequence

from ..anchors import crossings, stroke_width, surface_point, unit, world_subpaths
from ..model.document import Document
from ..model.errors import InvalidArgument

Point = tuple[float, float]


def path_point(
    doc: Document,
    target: str,
    *,
    x: float | None = None,
    y: float | None = None,
    offset: str = "centerline",
    direction: Sequence[float] = (0.0, 1.0),
    all: bool = False,
) -> dict[str, object]:
    """Where the vertical line ``x = const`` (or horizontal ``y = const``) meets ``target``.

    With ``offset="surface"`` the hit is moved half the target's stroke width onto the side an
    arrow arriving along ``direction`` lands on (for a downward arrow on a horizontal beam: the
    top edge), so a load arrow can end ON the member instead of on its centreline.
    """
    if (x is None) == (y is None):
        raise InvalidArgument("give exactly one of x (vertical line) or y (horizontal line)")
    if offset not in ("centerline", "surface"):
        raise InvalidArgument(f"offset must be 'centerline' or 'surface', got {offset!r}")
    element = doc.resolve(target)
    subpaths = world_subpaths(element)
    if not subpaths:
        raise InvalidArgument(
            f"{target!r} has no outline geometry (a path, line or shape is required)"
        )
    hits = crossings(subpaths, x=x, y=y)
    width = stroke_width(element)
    if not hits:
        return {"points": [], "stroke_width": width}
    going = unit(direction)
    points: list[dict[str, float]] = []
    for hit in hits:
        point = (
            surface_point(hit, distance=width / 2.0, direction=going, x=x, y=y)
            if offset == "surface"
            else hit.point
        )
        points.append({"x": round(point[0], 3), "y": round(point[1], 3)})
    # First hit by a ray travelling along ``direction``: the surface the arrow reaches first.
    points.sort(key=lambda item: item["x"] * going[0] + item["y"] * going[1])
    if not all:
        points = points[:1]
    return {"points": points, "stroke_width": width}
