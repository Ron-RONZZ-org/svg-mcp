"""Trim a path's ends along its arc length — seat a marker tip where the line used to end.

A marker is drawn centred on the path's last vertex, so attaching a head to a curve leaves its
tip past the point you wanted to hit. ``trim`` shortens the path by the head's length first
(cutting the boundary cubic exactly with de Casteljau rather than flattening the curve).
"""

from __future__ import annotations

import math
from typing import Any

import inkex
from inkex.paths import Arc, Curve, Line, Move, Quadratic, ZoneClose

from ..model.errors import InvalidArgument

Point = tuple[float, float]
Cubic = tuple[Point, Point, Point, Point]
Seg = tuple[str, Any]

_MOVE = "M"
_CUBIC = "C"
_CLOSE = "Z"


def _dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _cubic_length(cubic: Cubic, steps: int = 24) -> float:
    """Arc length of a cubic, composite Simpson (accurate for a single curve segment)."""
    p0, p1, p2, p3 = cubic

    def speed(t: float) -> float:
        u = 1.0 - t
        dx = 3 * u * u * (p1[0] - p0[0]) + 6 * u * t * (p2[0] - p1[0]) + 3 * t * t * (p3[0] - p2[0])
        dy = 3 * u * u * (p1[1] - p0[1]) + 6 * u * t * (p2[1] - p1[1]) + 3 * t * t * (p3[1] - p2[1])
        return math.hypot(dx, dy)

    total = speed(0.0) + speed(1.0)
    for index in range(1, steps):
        total += (4.0 if index % 2 else 2.0) * speed(index / steps)
    return total / (3.0 * steps)


def _split(cubic: Cubic, t: float) -> tuple[Cubic, Cubic]:
    """de Casteljau: the two cubics meeting at parameter ``t``."""
    p0, p1, p2, p3 = cubic
    q0 = (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)
    q1 = (p1[0] + (p2[0] - p1[0]) * t, p1[1] + (p2[1] - p1[1]) * t)
    q2 = (p2[0] + (p3[0] - p2[0]) * t, p2[1] + (p3[1] - p2[1]) * t)
    r0 = (q0[0] + (q1[0] - q0[0]) * t, q0[1] + (q1[1] - q0[1]) * t)
    r1 = (q1[0] + (q2[0] - q1[0]) * t, q1[1] + (q2[1] - q1[1]) * t)
    s = (r0[0] + (r1[0] - r0[0]) * t, r0[1] + (r1[1] - r0[1]) * t)
    return (p0, q0, r0, s), (s, r1, q2, p3)


def _line_cubic(start: Point, end: Point) -> Cubic:
    return (
        start,
        (start[0] + (end[0] - start[0]) / 3.0, start[1] + (end[1] - start[1]) / 3.0),
        (start[0] + 2.0 * (end[0] - start[0]) / 3.0, start[1] + 2.0 * (end[1] - start[1]) / 3.0),
        end,
    )


def _quad_cubic(start: Point, ctrl: Point, end: Point) -> Cubic:
    c1 = (start[0] + 2.0 / 3.0 * (ctrl[0] - start[0]), start[1] + 2.0 / 3.0 * (ctrl[1] - start[1]))
    c2 = (end[0] + 2.0 / 3.0 * (ctrl[0] - end[0]), end[1] + 2.0 / 3.0 * (ctrl[1] - end[1]))
    return (start, c1, c2, end)


def _segments(d: str) -> list[Seg]:
    """Absolute ``d`` as ("M", point) / ("C", cubic) / ("Z", None) — arcs and lines as cubics."""
    path = inkex.Path(d)
    absolute = path.to_absolute()
    out: list[Seg] = []
    current: Point = (0.0, 0.0)
    for segment in absolute:
        if isinstance(segment, Move):
            current = (float(segment.args[0]), float(segment.args[1]))
            out.append((_MOVE, current))
        elif isinstance(segment, Line):
            end = (float(segment.args[0]), float(segment.args[1]))
            out.append((_CUBIC, _line_cubic(current, end)))
            current = end
        elif isinstance(segment, Curve):
            a = [float(v) for v in segment.args]
            cubic = (current, (a[0], a[1]), (a[2], a[3]), (a[4], a[5]))
            out.append((_CUBIC, cubic))
            current = cubic[3]
        elif isinstance(segment, Quadratic):
            a = [float(v) for v in segment.args]
            cubic = _quad_cubic(current, (a[0], a[1]), (a[2], a[3]))
            out.append((_CUBIC, cubic))
            current = cubic[3]
        elif isinstance(segment, Arc):
            for curve in segment.to_curves(complex(current[0], current[1])):
                a = [float(v) for v in curve.args]
                cubic = (current, (a[0], a[1]), (a[2], a[3]), (a[4], a[5]))
                out.append((_CUBIC, cubic))
                current = cubic[3]
        elif isinstance(segment, ZoneClose):
            out.append((_CLOSE, None))
    return out


def _render(segments: list[Seg]) -> str:
    parts: list[str] = []
    for kind, payload in segments:
        if kind == _MOVE:
            x, y = payload
            parts.append(f"M {x:g},{y:g}")
        elif kind == _CUBIC:
            cubic: Cubic = payload
            (_x0, _y0), (x1, y1), (x2, y2), (x3, y3) = cubic
            parts.append(f"C {x1:g},{y1:g} {x2:g},{y2:g} {x3:g},{y3:g}")
        else:
            parts.append("Z")
    return " ".join(parts)


def trim_path(d: str, *, end: float = 0.0, start: float = 0.0) -> tuple[str, float]:
    """Shorten path data by ``start`` / ``end`` user units along its arc length.

    Returns the trimmed ``d`` and its remaining length. Raises InvalidArgument when the trims
    exceed the path's length or are negative.
    """
    if end < 0 or start < 0:
        raise InvalidArgument("trim lengths must be non-negative")
    segments = _segments(d)
    curve_indexes = [i for i, (kind, _) in enumerate(segments) if kind == _CUBIC]
    lengths = {i: _cubic_length(segments[i][1]) for i in curve_indexes}
    total = sum(lengths.values())
    if start + end >= total - 1e-9:
        raise InvalidArgument(
            f"trim of {start + end:g} units consumes the whole path ({total:g} units long)"
        )

    # --- drop from the end ---------------------------------------------------
    remaining_end = end
    keep = list(segments)
    for i in reversed(curve_indexes):
        if remaining_end <= 1e-12:
            break
        length = lengths[i]
        if length <= remaining_end:
            keep[i] = ("DROP", None)
            remaining_end -= length
            continue
        target = length - remaining_end
        lo, hi = 0.0, 1.0
        cubic: Cubic = keep[i][1]
        for _ in range(48):
            mid = (lo + hi) / 2.0
            if _cubic_length(_split(cubic, mid)[0]) < target:
                lo = mid
            else:
                hi = mid
        left, _right = _split(cubic, lo)
        keep[i] = (_CUBIC, left)
        remaining_end = 0.0
    keep = [segment for segment in keep if segment[0] != "DROP"]

    # --- drop from the start -------------------------------------------------
    remaining_start = start
    curve_positions = [i for i, (kind, payload) in enumerate(keep) if kind == _CUBIC]
    for i in curve_positions:
        if remaining_start <= 1e-12:
            break
        cubic = keep[i][1]
        length = _cubic_length(cubic)
        if length <= remaining_start:
            keep[i] = ("DROP", None)
            remaining_start -= length
            continue
        target = remaining_start
        lo, hi = 0.0, 1.0
        for _ in range(48):
            mid = (lo + hi) / 2.0
            if _cubic_length(_split(cubic, mid)[0]) < target:
                lo = mid
            else:
                hi = mid
        _left, right = _split(cubic, lo)
        keep[i] = (_CUBIC, right)
        remaining_start = 0.0
    keep = [segment for segment in keep if segment[0] != "DROP"]

    # A leading Z or a missing M must not be produced: keep the first Move, re-anchor it.
    first_curve = next((i for i, (kind, _) in enumerate(keep) if kind == _CUBIC), None)
    if first_curve is None:
        raise InvalidArgument("trim leaves no path segment")
    leading = (keep[first_curve][1])[0]
    moves = [i for i, (kind, _) in enumerate(keep) if kind == _MOVE]
    if moves:
        keep[moves[0]] = (_MOVE, leading)
        keep = [s for i, s in enumerate(keep) if not (s[0] == _MOVE and i != moves[0])]
    else:
        keep.insert(0, (_MOVE, leading))
    trimmed_d = _render(keep)
    return trimmed_d, total - start - end
