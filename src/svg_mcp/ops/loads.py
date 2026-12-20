"""Load arrows anchored to a member (tip on the surface, equal-length tails following it).

``add_loads`` draws a distributed or point load against a target node's own geometry: each
arrow's tip is intersected with the member's rendered outline (surface, not centreline, and by
default the SOLID deformed member — the ``deformed-``/``final-`` node), so the arrow lands on
the deformed element instead of floating in void. Arrows are equal-length and their tails
follow the member (a parallel offset curve), and re-calling with the same ``name`` replaces
the previous group so a figure's loads can be re-aimed in one call after the member moves.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from inkex import BaseElement

from ..anchors import (
    crossings,
    default_target,
    normal_toward,
    stroke_width,
    surface_point,
    unit,
    world_subpaths,
)
from ..model.document import Document
from ..model.errors import InvalidArgument
from ..model.handles import NodeRef
from .construct import Style, add_path, create_group

Point = tuple[float, float]

DEFAULT_COLOR = "#f2b05e"


@dataclass(slots=True)
class _Arrow:
    tip: Point
    tail: Point
    direction: Point
    head_base: Point
    corner_a: Point
    corner_b: Point
    shaft_id: str = ""
    head_id: str = ""


def _fmt(point: Point) -> str:
    return f"{point[0]:.2f} {point[1]:.2f}"


def _polyline_d(points: Sequence[Point]) -> str:
    return "M " + " L ".join(_fmt(point) for point in points)


def _shift(base: Point, direction: Point, distance: float) -> Point:
    return (base[0] + direction[0] * distance, base[1] + direction[1] * distance)


def _perp(vector: Point) -> Point:
    return (-vector[1], vector[0])


def _axis_positions(
    subpaths: list[list[Point]],
    *,
    axis: str,
    positions: list[float] | None,
    count: int | None,
    inset: float,
    kind: str,
) -> list[float]:
    if positions is not None:
        return sorted(float(value) for value in positions)
    xs = [x for line in subpaths for x, _ in line]
    ys = [y for line in subpaths for _, y in line]
    lo, hi = (min(xs), max(xs)) if axis == "x" else (min(ys), max(ys))
    if count is None:
        if kind == "point":
            return [(lo + hi) / 2.0]
        raise InvalidArgument(
            "a distributed load needs positions=[…] or count=<n> (or pass target= for a point load)"
        )
    if count < 1:
        raise InvalidArgument("count must be at least 1")
    if hi - lo <= 2 * inset:
        raise InvalidArgument(
            f"inset {inset:g} leaves no span on the target's {axis} extent ({lo:g}…{hi:g})"
        )
    lo += inset
    hi -= inset
    if count == 1:
        return [(lo + hi) / 2.0]
    return [lo + (hi - lo) * index / (count - 1) for index in range(count)]


def _compute_arrows(
    subpaths: list[list[Point]],
    *,
    width: float,
    going: Point,
    axis: str,
    coordinates: Sequence[float],
    length: float,
    head_size: float,
    head_width: float,
    gap: float,
    normal: bool,
    label: str,
) -> list[_Arrow]:
    arrows: list[_Arrow] = []
    for coordinate in coordinates:
        hits = crossings(
            subpaths,
            x=coordinate if axis == "x" else None,
            y=coordinate if axis == "y" else None,
        )
        if not hits:
            raise InvalidArgument(
                f"position {coordinate:g} along {axis} does not meet target {label!r}"
            )
        # Same first-hit rule as path_point: the surface an arrow along ``direction`` reaches first.
        hits.sort(key=lambda hit: hit.point[0] * going[0] + hit.point[1] * going[1])
        hit = hits[0]
        arrow_direction = normal_toward(hit.tangent, going) if normal else going
        tip = surface_point(
            hit,
            distance=width / 2.0 + gap,
            direction=arrow_direction,
            x=coordinate if axis == "x" else None,
            y=coordinate if axis == "y" else None,
        )
        tail = _shift(tip, arrow_direction, -length)
        head_base = _shift(tip, arrow_direction, -head_size)
        across = _perp(arrow_direction)
        arrows.append(
            _Arrow(
                tip=tip,
                tail=tail,
                direction=arrow_direction,
                head_base=head_base,
                corner_a=_shift(head_base, across, head_width / 2.0),
                corner_b=_shift(head_base, across, -head_width / 2.0),
            )
        )
    return arrows


def add_loads(
    doc: Document,
    *,
    target: str | None = None,
    kind: str = "distributed",
    direction: Sequence[float] = (0.0, 1.0),
    positions: list[float] | None = None,
    count: int | None = None,
    inset: float = 0.0,
    length: float = 40.0,
    head_size: float = 22.0,
    head_width: float = 18.0,
    gap: float = 0.0,
    tail_line: bool | None = None,
    normal: bool = False,
    axis: str | None = None,
    style: Style | None = None,
    head_style: Style | None = None,
    name: str = "loads",
    parent: str | None = None,
) -> dict[str, object]:
    """Draw a distributed or point load whose arrows land on the target member's surface."""
    if kind not in ("distributed", "point"):
        raise InvalidArgument(f"kind must be 'distributed' or 'point', got {kind!r}")
    going = unit(direction)
    chosen_axis = axis or ("x" if abs(going[1]) >= abs(going[0]) else "y")
    if chosen_axis not in ("x", "y"):
        raise InvalidArgument(f"axis must be 'x' or 'y', got {chosen_axis!r}")
    if length <= head_size:
        raise InvalidArgument(
            f"length ({length:g}) must exceed head_size ({head_size:g}) so a shaft is drawn"
        )

    element: BaseElement = doc.resolve(target) if target is not None else default_target(doc)
    label = str(getattr(element, "label", None) or element.get_id())
    subpaths = world_subpaths(element)
    if not subpaths:
        raise InvalidArgument(
            f"target {label!r} has no outline geometry (a path, line or shape is required)"
        )
    width = stroke_width(element)

    coordinates = _axis_positions(
        subpaths,
        axis=chosen_axis,
        positions=positions,
        count=count,
        inset=inset,
        kind=kind,
    )
    if tail_line is None:
        tail_line = kind == "distributed" and len(coordinates) > 1

    # Computed before anything is inserted: a bad position fails without leaving a half-drawn load.
    arrows = _compute_arrows(
        subpaths,
        width=width,
        going=going,
        axis=chosen_axis,
        coordinates=coordinates,
        length=length,
        head_size=head_size,
        head_width=head_width,
        gap=gap,
        normal=normal,
        label=label,
    )

    shaft_style: Style = {
        "fill": "none",
        "stroke": DEFAULT_COLOR,
        "stroke-width": "4",
        "stroke-linecap": "round",
    }
    if style:
        shaft_style.update(style)
    color = str(shaft_style.get("stroke") or DEFAULT_COLOR)
    head_paint: Style = {"fill": color, "stroke": "none"}
    if head_style:
        head_paint.update(head_style)

    # Re-issue: a previous pattern named ``name`` is replaced, not stacked.
    if name:
        for stale in list(doc.svg.descendants()):
            if getattr(stale, "label", None) == name:
                stale.delete()

    group: NodeRef = create_group(doc, name=name, parent=parent)
    tail_line_id: str | None = None
    if tail_line and len(arrows) > 1:
        tail_line_id = add_path(
            doc,
            d=_polyline_d([arrow.tail for arrow in arrows]),
            parent=group.id,
            name=f"{name}-tail",
            style=shaft_style,
        ).id

    ids: list[str] = []
    for index, arrow in enumerate(arrows, start=1):
        shaft = add_path(
            doc,
            d=f"M {_fmt(arrow.tail)} L {_fmt(arrow.head_base)}",
            parent=group.id,
            name=f"{name}-{index}-shaft",
            style=shaft_style,
        )
        head = add_path(
            doc,
            d=f"M {_fmt(arrow.tip)} L {_fmt(arrow.corner_a)} L {_fmt(arrow.corner_b)} Z",
            parent=group.id,
            name=f"{name}-{index}-head",
            style=head_paint,
        )
        arrow.shaft_id, arrow.head_id = shaft.id, head.id
        ids.extend([shaft.id, head.id])

    return {
        "group": {"id": group.id, "name": group.name},
        "ids": ids,
        "tail_line_id": tail_line_id,
        "target": {"id": str(element.get_id()), "name": label},
        "stroke_width": width,
        "arrows": [
            {
                "tip": [round(arrow.tip[0], 2), round(arrow.tip[1], 2)],
                "tail": [round(arrow.tail[0], 2), round(arrow.tail[1], 2)],
                "direction": [round(arrow.direction[0], 4), round(arrow.direction[1], 4)],
                "shaft_id": arrow.shaft_id,
                "head_id": arrow.head_id,
            }
            for arrow in arrows
        ],
    }
