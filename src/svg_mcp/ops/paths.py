"""Path-construction factories (arc, star) and path-data ops (transform/convert/bbox)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import inkex
from inkex import BaseElement

from ..model.document import Document
from ..model.errors import InvalidArgument, MotionError
from ..model.handles import NodeRef
from .construct import Style, _place_and_style
from .geometry import _demote_parametric, _merge_style_and_transform


def _ref(element: BaseElement) -> NodeRef:
    return NodeRef(
        id=str(element.get_id()), tag=str(element.TAG), name=getattr(element, "label", None)
    )


def _required_params(
    element: BaseElement, target: str, attrs: tuple[str, ...], kind: str
) -> dict[str, float]:
    """Read the parametric attrs that MUST be present to rebuild a shape — strictly.

    A missing or non-numeric parameter means the node isn't a complete parametric ``kind`` (it may
    have been imported partial, or hand-edited). Rather than silently default — which would move or
    resize the shape — we raise and tell the caller to edit it as a plain path instead.
    """
    out: dict[str, float] = {}
    missing: list[str] = []
    for attr in attrs:
        value = element.get(attr)
        if value is None:
            missing.append(attr)
            continue
        try:
            out[attr] = float(value)
        except (TypeError, ValueError):
            raise InvalidArgument(
                f"{target!r} is a parametric {kind} but {attr}={value!r} is not numeric; "
                "edit it as a plain path with edit_path"
            ) from None
    if missing:
        raise InvalidArgument(
            f"{target!r} is a parametric {kind} but is missing parameter(s) {missing}; "
            "edit it as a plain path with edit_path"
        )
    return out


def _rederive(element: BaseElement, fresh: BaseElement) -> None:
    """Copy a freshly-built parametric shape's geometry+params onto ``element`` (keeping its id).

    ``fresh`` carries only ``d`` and the sodipodi/inkscape parameter attrs, so this updates the
    rendered path and the stored parameters together while leaving id/style/transform/clip intact.
    """
    for key, value in fresh.attrib.items():
        if key != "id":
            element.set(key, value)


def add_arc(
    doc: Document,
    *,
    cx: float,
    cy: float,
    rx: float,
    ry: float | None = None,
    arctype: str = "arc",
    parent: str | None = None,
    name: str | None = None,
    style: Style | None = None,
    transform: str | None = None,
    role: str | None = None,
    styles: list[str] | None = None,
    themed: bool = True,
) -> NodeRef:
    """Add an arc/pie/chord as a path. ``arctype``: ``arc`` | ``slice`` | ``chord``."""
    element = inkex.PathElement.arc((cx, cy), rx, ry, arctype=arctype)
    return _place_and_style(
        doc,
        element,
        prefix="arc",
        parent=parent,
        name=name,
        style=style,
        transform=transform,
        category="shape",
        role=role,
        styles=styles,
        themed=themed,
    )


def add_star(
    doc: Document,
    *,
    cx: float,
    cy: float,
    outer_radius: float,
    inner_radius: float,
    sides: int = 5,
    rounded: float = 0.0,
    flatsided: bool = False,
    parent: str | None = None,
    name: str | None = None,
    style: Style | None = None,
    transform: str | None = None,
    role: str | None = None,
    styles: list[str] | None = None,
    themed: bool = True,
) -> NodeRef:
    """Add a star/regular-polygon as a path (``flatsided=True`` → polygon, ignores inner_radius)."""
    element = inkex.PathElement.star(
        (cx, cy), (outer_radius, inner_radius), sides=sides, rounded=rounded, flatsided=flatsided
    )
    return _place_and_style(
        doc,
        element,
        prefix="star",
        parent=parent,
        name=name,
        style=style,
        transform=transform,
        category="shape",
        role=role,
        styles=styles,
        themed=themed,
    )


def edit_star(
    doc: Document,
    target: str,
    *,
    cx: float | None = None,
    cy: float | None = None,
    outer_radius: float | None = None,
    inner_radius: float | None = None,
    sides: int | None = None,
    rounded: float | None = None,
    flatsided: bool | None = None,
    style: Style | None = None,
    transform: str | None = None,
) -> NodeRef:
    """Edit a parametric star/polygon by its PARAMETERS, re-deriving the path (keeps id/style/clip).

    Errors if ``target`` isn't a parametric star (e.g. it was demoted to a plain path by a raw
    ``d`` edit) — use ``edit_path`` for those.
    """
    element = _require_path(doc, target)
    if element.get("sodipodi:type") != "star":
        raise InvalidArgument(
            f"{target!r} is not a parametric star (it may have been demoted to a plain path); "
            "use edit_path for plain paths"
        )
    rounded_attr = inkex.addNS("inkscape:rounded", "inkscape")
    flat_attr = inkex.addNS("inkscape:flatsided", "inkscape")
    cur = _required_params(
        element,
        target,
        (
            "sodipodi:cx",
            "sodipodi:cy",
            "sodipodi:r1",
            "sodipodi:r2",
            "sodipodi:sides",
            rounded_attr,
        ),
        "star",
    )
    flat_raw = element.get(flat_attr)
    if flat_raw is None:
        raise InvalidArgument(
            f"{target!r} is a parametric star but is missing inkscape:flatsided; "
            "edit it as a plain path with edit_path"
        )
    fresh = inkex.PathElement.star(
        (
            cx if cx is not None else cur["sodipodi:cx"],
            cy if cy is not None else cur["sodipodi:cy"],
        ),
        (
            outer_radius if outer_radius is not None else cur["sodipodi:r1"],
            inner_radius if inner_radius is not None else cur["sodipodi:r2"],
        ),
        sides=sides if sides is not None else int(cur["sodipodi:sides"]),
        rounded=rounded if rounded is not None else cur[rounded_attr],
        flatsided=flatsided if flatsided is not None else (flat_raw == "true"),
    )
    _rederive(element, fresh)
    _merge_style_and_transform(doc, element, style, transform)
    return _ref(element)


def edit_arc(
    doc: Document,
    target: str,
    *,
    cx: float | None = None,
    cy: float | None = None,
    rx: float | None = None,
    ry: float | None = None,
    arctype: str | None = None,
    style: Style | None = None,
    transform: str | None = None,
) -> NodeRef:
    """Edit a parametric arc/slice/chord by its PARAMETERS, re-deriving the path (keeps id/style).

    Errors if ``target`` isn't a parametric arc (e.g. demoted to a plain path) — use ``edit_path``.
    """
    element = _require_path(doc, target)
    if element.get("sodipodi:type") != "arc":
        raise InvalidArgument(
            f"{target!r} is not a parametric arc (it may have been demoted to a plain path); "
            "use edit_path for plain paths"
        )
    cur = _required_params(
        element, target, ("sodipodi:cx", "sodipodi:cy", "sodipodi:rx", "sodipodi:ry"), "arc"
    )
    fresh = inkex.PathElement.arc(
        (
            cx if cx is not None else cur["sodipodi:cx"],
            cy if cy is not None else cur["sodipodi:cy"],
        ),
        rx if rx is not None else cur["sodipodi:rx"],
        ry if ry is not None else cur["sodipodi:ry"],
        arctype=arctype if arctype is not None else (element.get("sodipodi:arc-type") or "arc"),
    )
    _rederive(element, fresh)
    _merge_style_and_transform(doc, element, style, transform)
    return _ref(element)


def _require_path(doc: Document, target: str) -> BaseElement:
    element = doc.resolve(target)
    if not isinstance(element, inkex.PathElement):
        raise InvalidArgument(f"{target!r} is not a path element")
    return element


def path_transform(doc: Document, target: str, transform: str) -> NodeRef:
    """Bake an SVG transform into a path's data (``d``), leaving the node transform untouched.

    A direct ``d`` rewrite, so a parametric star/arc is demoted to a plain path.
    """
    element = _require_path(doc, target)
    element.set_path(element.get_path().transform(inkex.Transform(transform)))
    _demote_parametric(element)
    return _ref(element)


def path_to_absolute(doc: Document, target: str) -> NodeRef:
    """Rewrite a path's data using absolute commands (demotes a parametric star/arc to a path)."""
    element = _require_path(doc, target)
    element.set_path(element.get_path().to_absolute())
    _demote_parametric(element)
    return _ref(element)


def path_to_relative(doc: Document, target: str) -> NodeRef:
    """Rewrite a path's data using relative commands (demotes a parametric star/arc to a path)."""
    element = _require_path(doc, target)
    element.set_path(element.get_path().to_relative())
    _demote_parametric(element)
    return _ref(element)


def path_bbox(doc: Document, target: str) -> dict[str, float] | None:
    """Return the geometric bounding box of a path's data (untransformed)."""
    element = _require_path(doc, target)
    box = element.get_path().bounding_box()
    if box is None:
        return None
    return {
        "x": float(box.left),
        "y": float(box.top),
        "width": float(box.width),
        "height": float(box.height),
    }


# ---------------------------------------------------------------------------
# Path length (draw-on animations)
# ---------------------------------------------------------------------------

#: 8-point Gauss–Legendre nodes and weights on [-1, 1]; the length integral of a cubic or
#: quadratic Bezier is smooth, so quadrature is exact to ~1e-8 where chord flattening is not.
_GL_NODES = (
    -0.9602898564975363,
    -0.7966664774136267,
    -0.5255324099163290,
    -0.1834346424956498,
    0.1834346424956498,
    0.5255324099163290,
    0.7966664774136267,
    0.9602898564975363,
)
_GL_WEIGHTS = (
    0.1012285362903763,
    0.2223810344533745,
    0.3137066458778873,
    0.3626837833783620,
    0.3626837833783620,
    0.3137066458778873,
    0.2223810344533745,
    0.1012285362903763,
)

Point = tuple[float, float]


def _dist(a: Point, b: Point) -> float:
    return math.dist(a, b)


def _quadrature(speed: Callable[[float], float]) -> float:
    """Integrate ``speed`` over t in [0, 1] with 8-point Gauss–Legendre quadrature."""
    return 0.5 * sum(
        weight * speed(0.5 * (node + 1.0))
        for node, weight in zip(_GL_NODES, _GL_WEIGHTS, strict=True)
    )


def _cubic_length(p0: Point, p1: Point, p2: Point, p3: Point) -> float:
    def speed(t: float) -> float:
        u = 1.0 - t
        dx = 3 * u * u * (p1[0] - p0[0]) + 6 * u * t * (p2[0] - p1[0]) + 3 * t * t * (p3[0] - p2[0])
        dy = 3 * u * u * (p1[1] - p0[1]) + 6 * u * t * (p2[1] - p1[1]) + 3 * t * t * (p3[1] - p2[1])
        return math.hypot(dx, dy)

    return _quadrature(speed)


def _quad_length(p0: Point, p1: Point, p2: Point) -> float:
    def speed(t: float) -> float:
        u = 1.0 - t
        dx = 2 * u * (p1[0] - p0[0]) + 2 * t * (p2[0] - p1[0])
        dy = 2 * u * (p1[1] - p0[1]) + 2 * t * (p2[1] - p1[1])
        return math.hypot(dx, dy)

    return _quadrature(speed)


def _point(args: Sequence[float], index: int = 0) -> Point:
    return (float(args[index]), float(args[index + 1]))


def path_length(element: BaseElement) -> float:
    """The arc length of a ``<path>`` element's geometry, in user units.

    Used by a draw-on animation (``dash="auto"``): the emitted ``stroke-dasharray`` is this
    length, so a stroke appears to draw itself. Curves are integrated rather than chorded —
    chord flattening always under-estimates, and an under-estimate leaves the tip unpainted.

    Args:
        element: the target node; it must be a ``<path>`` (a draw-on is a stroked outline).

    Raises:
        MotionError: the target is not a path, or its ``d`` cannot be parsed.
    """
    tag = str(getattr(element, "TAG", "")).rsplit("}", 1)[-1].lower()
    if tag != "path":
        raise MotionError(
            f"dash='auto' needs a <path> target, got <{tag}>; animate a path, or pass an "
            "explicit dash length"
        )
    try:
        path = inkex.Path(str(element.get("d") or "")).to_absolute()
    except Exception as exc:  # inkex raises a variety of parser errors
        raise MotionError(f"cannot read the path's geometry for dash='auto': {exc}") from exc

    total = 0.0
    current: Point = (0.0, 0.0)
    start: Point = (0.0, 0.0)
    # Control point of the previous curve, for the S/T shorthands.
    last_cubic_control: Point | None = None
    last_quad_control: Point | None = None

    for segment in path:
        letter = segment.letter
        args = segment.args
        if letter == "M":
            current = _point(args)
            start = current
        elif letter == "L":
            target = _point(args)
            total += _dist(current, target)
            current = target
        elif letter == "H":
            target = (float(args[0]), current[1])
            total += _dist(current, target)
            current = target
        elif letter == "V":
            target = (current[0], float(args[0]))
            total += _dist(current, target)
            current = target
        elif letter == "C":
            c1, c2, end = _point(args), _point(args, 2), _point(args, 4)
            total += _cubic_length(current, c1, c2, end)
            last_cubic_control, last_quad_control = c2, None
            current = end
        elif letter == "S":
            c1 = (
                (2 * current[0] - last_cubic_control[0], 2 * current[1] - last_cubic_control[1])
                if last_cubic_control is not None
                else current
            )
            c2, end = _point(args), _point(args, 2)
            total += _cubic_length(current, c1, c2, end)
            last_cubic_control, last_quad_control = c2, None
            current = end
        elif letter == "Q":
            c1, end = _point(args), _point(args, 2)
            total += _quad_length(current, c1, end)
            last_quad_control, last_cubic_control = c1, None
            current = end
        elif letter == "T":
            c1 = (
                (2 * current[0] - last_quad_control[0], 2 * current[1] - last_quad_control[1])
                if last_quad_control is not None
                else current
            )
            end = _point(args)
            total += _quad_length(current, c1, end)
            last_quad_control, last_cubic_control = c1, None
            current = end
        elif letter == "A":
            # inkex spells a point as a complex number for the arc→curve conversion.
            curves = segment.to_curves(complex(current[0], current[1]))
            point = current
            for curve in curves:
                c1, c2, end = _point(curve.args), _point(curve.args, 2), _point(curve.args, 4)
                total += _cubic_length(point, c1, c2, end)
                last_cubic_control, last_quad_control = c2, None
                point = end
            current = point
        elif letter == "Z":
            total += _dist(current, start)
            current = start
        else:  # pragma: no cover - every absolute command is handled above
            raise MotionError(f"cannot measure the path: unsupported command {letter!r}")
    return total


def _flatten(path: inkex.Path, steps: int = 24) -> list[Point]:
    """Sample a path into a polyline (used for animateMotion, not for length)."""
    points: list[Point] = []
    current: Point = (0.0, 0.0)
    start: Point = (0.0, 0.0)
    last_cubic: Point | None = None
    last_quad: Point | None = None

    def sample_cubic(p0: Point, p1: Point, p2: Point, p3: Point) -> None:
        for index in range(1, steps + 1):
            t = index / steps
            u = 1.0 - t
            points.append(
                (
                    u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                    u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
                )
            )

    def sample_quad(p0: Point, p1: Point, p2: Point) -> None:
        for index in range(1, steps + 1):
            t = index / steps
            u = 1.0 - t
            points.append(
                (
                    u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                    u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1],
                )
            )

    for segment in path:
        letter = segment.letter
        args = segment.args
        if letter == "M":
            current = _point(args)
            start = current
            points.append(current)
        elif letter == "L":
            current = _point(args)
            points.append(current)
        elif letter == "H":
            current = (float(args[0]), current[1])
            points.append(current)
        elif letter == "V":
            current = (current[0], float(args[0]))
            points.append(current)
        elif letter == "C":
            p1, p2, end = _point(args), _point(args, 2), _point(args, 4)
            sample_cubic(current, p1, p2, end)
            last_cubic, last_quad, current = p2, None, end
        elif letter == "S":
            p1 = (
                (2 * current[0] - last_cubic[0], 2 * current[1] - last_cubic[1])
                if last_cubic is not None
                else current
            )
            p2, end = _point(args), _point(args, 2)
            sample_cubic(current, p1, p2, end)
            last_cubic, last_quad, current = p2, None, end
        elif letter == "Q":
            p1, end = _point(args), _point(args, 2)
            sample_quad(current, p1, end)
            last_quad, last_cubic, current = p1, None, end
        elif letter == "T":
            p1 = (
                (2 * current[0] - last_quad[0], 2 * current[1] - last_quad[1])
                if last_quad is not None
                else current
            )
            end = _point(args)
            sample_quad(current, p1, end)
            last_quad, last_cubic, current = p1, None, end
        elif letter == "A":
            point = current
            for curve in segment.to_curves(complex(current[0], current[1])):
                p1, p2, end = _point(curve.args), _point(curve.args, 2), _point(curve.args, 4)
                sample_cubic(point, p1, p2, end)
                last_cubic, last_quad, point = p2, None, end
            current = point
        elif letter == "Z":
            current = start
            points.append(current)
    return points


def path_point(d: str, fraction: float) -> tuple[float, float, float]:
    """The point (and tangent angle in degrees) a fraction of the way along a path.

    Args:
        d: path data (already in user units).
        fraction: 0..1 of the path's arc length.

    Returns:
        ``(x, y, angle)`` with ``angle`` in degrees, counter-clockwise from +x.
    """
    try:
        path = inkex.Path(d).to_absolute()
    except Exception as exc:
        raise MotionError(f"cannot read a motion path: {exc}") from exc
    points = _flatten(path)
    if len(points) < 2:
        origin = points[0] if points else (0.0, 0.0)
        return (origin[0], origin[1], 0.0)

    cumulative = [0.0]
    for first, second in zip(points, points[1:], strict=False):
        cumulative.append(cumulative[-1] + _dist(first, second))
    total = cumulative[-1]
    if total <= 0:
        return (points[0][0], points[0][1], 0.0)
    target = max(0.0, min(1.0, fraction)) * total

    index = 0
    while index < len(cumulative) - 2 and cumulative[index + 1] < target:
        index += 1
    span = cumulative[index + 1] - cumulative[index]
    local = 0.0 if span <= 0 else (target - cumulative[index]) / span
    (x0, y0), (x1, y1) = points[index], points[index + 1]
    angle = math.degrees(math.atan2(y1 - y0, x1 - x0))
    return (x0 + (x1 - x0) * local, y0 + (y1 - y0) * local, angle)
