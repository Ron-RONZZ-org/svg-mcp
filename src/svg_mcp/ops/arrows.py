"""Straight arrows: one editable path node (shaft + head) carrying its own spec.

``add_arrow`` draws the shaft and the head as two subpaths of ONE ``<path>``: the arrow stays a
single node, so it is restyled, moved and restacked like any other shape, and ``edit_arrow``
re-derives the geometry whenever an endpoint, a head size or the stroke width changes.

The head defaults are proportional to the stroke width (a head is never a fixed size next to a
hairline shaft), the shaft stops inside the head so no gap can open between them, and the
stored spec (``data-arrow-spec``) keeps the arrow re-editable parameter by parameter instead of
as raw path data.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

import inkex
from inkex import BaseElement

from ..model.document import Document
from ..model.errors import InvalidArgument
from ..model.handles import NodeRef
from .construct import Style, _place_and_style, _with_default_stroke
from .geometry import _merge_style_and_transform

Point = tuple[float, float]

#: The arrow's parameters, stored on the element (``data-arrow-spec``) as JSON.
_ARROW_SPEC_ATTR = "data-arrow-spec"
#: Head defaults as multiples of the stroke width when ``head_length``/``head_width`` are omitted.
_HEAD_LENGTH_FACTOR = 5.0
_HEAD_WIDTH_FACTOR = 3.0
#: How far the shaft runs INTO the head (a fraction of the head length): no seam, no overshoot.
_SHAFT_INTO_HEAD = 0.8


@dataclass(frozen=True, slots=True)
class ArrowSpec:
    """An arrow's geometry: endpoints plus optional explicit head sizes.

    ``head_length``/``head_width`` left at ``None`` are derived from the stroke width at build
    time (and re-derived when an edit changes it), so a head stays proportional to its shaft.
    """

    start: Point
    end: Point
    head_length: float | None = None
    head_width: float | None = None

    def head(self, stroke_width: float) -> tuple[float, float]:
        """The resolved (head_length, head_width) for a given stroke width."""
        basis = stroke_width if stroke_width > 0 else 1.0
        length = self.head_length if self.head_length is not None else _HEAD_LENGTH_FACTOR * basis
        width = self.head_width if self.head_width is not None else _HEAD_WIDTH_FACTOR * basis
        return length, width

    def to_json(self) -> str:
        return json.dumps(
            {
                "start": [self.start[0], self.start[1]],
                "end": [self.end[0], self.end[1]],
                "head_length": self.head_length,
                "head_width": self.head_width,
            },
            separators=(",", ":"),
        )

    @classmethod
    def from_element(cls, element: BaseElement, target: str) -> ArrowSpec:
        """Read a stored spec back, or explain why the node is not a parametric arrow."""
        raw = element.get(_ARROW_SPEC_ATTR)
        if raw is None:
            raise InvalidArgument(
                f"{target!r} is not a parametric arrow (it may have been demoted to a plain "
                "path by a raw 'd' edit); use edit_path for plain paths"
            )
        try:
            data = json.loads(raw)
            start = (float(data["start"][0]), float(data["start"][1]))
            end = (float(data["end"][0]), float(data["end"][1]))
            head_length = data.get("head_length")
            head_width = data.get("head_width")
            return cls(
                start=start,
                end=end,
                head_length=float(head_length) if head_length is not None else None,
                head_width=float(head_width) if head_width is not None else None,
            )
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise InvalidArgument(
                f"{target!r} carries a malformed arrow spec ({raw!r}): {exc}; edit it as a "
                "plain path with edit_path"
            ) from None


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _arrow_d(spec: ArrowSpec, stroke_width: float) -> str:
    """The path data: shaft segment + closed head triangle, in the arrow's own coordinates."""
    (x0, y0), (x1, y1) = spec.start, spec.end
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    if length <= 0:
        raise InvalidArgument(
            "an arrow needs distinct start and end points (the length is 0); "
            "give the direction as a non-zero difference"
        )
    head_length, head_width = spec.head(stroke_width)
    if head_length <= 0 or head_width <= 0:
        raise InvalidArgument(
            f"head_length ({head_length:g}) and head_width ({head_width:g}) must be positive"
        )
    if head_length >= length:
        raise InvalidArgument(
            f"the arrow is {length:g} long but the head_length is {head_length:g}: the head "
            "would swallow the shaft; shorten head_length or lengthen the arrow"
        )
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    bx, by = x1 - ux * head_length, y1 - uy * head_length
    sx, sy = x1 - ux * head_length * _SHAFT_INTO_HEAD, y1 - uy * head_length * _SHAFT_INTO_HEAD
    return (
        f"M {_fmt(x0)} {_fmt(y0)} L {_fmt(sx)} {_fmt(sy)} "
        f"M {_fmt(x1)} {_fmt(y1)} "
        f"L {_fmt(bx + px * head_width / 2)} {_fmt(by + py * head_width / 2)} "
        f"L {_fmt(bx - px * head_width / 2)} {_fmt(by - py * head_width / 2)} Z"
    )


def _arrow_style(style: Style | None) -> Style:
    """An arrow's paint: like a line, plus the head filled with the stroke colour.

    An explicit ``fill`` always wins (``fill: "none"`` gives an open, outlined head). The joins
    and caps are butt/round so the head's tip is a clean point and the shaft never pokes out.
    """
    out = _with_default_stroke(style)
    out.setdefault("fill", str(out.get("stroke") or "#000000"))
    out.setdefault("stroke-linecap", "butt")
    out.setdefault("stroke-linejoin", "round")
    return out


def _stroke_width_of(element: BaseElement) -> float:
    """The element's own stroke width (inline style first, then the attribute; 1 when absent)."""
    raw = element.style.get("stroke-width")
    if raw is None:
        raw = element.get("stroke-width")
    if raw is None:
        return 1.0
    try:
        return max(0.0, float(str(raw).replace("px", "").strip()))
    except ValueError:
        return 1.0


def _points(start: Point, end: Point) -> tuple[Point, Point]:
    return (float(start[0]), float(start[1])), (float(end[0]), float(end[1]))


def add_arrow(
    doc: Document,
    *,
    start: Point,
    end: Point,
    head_length: float | None = None,
    head_width: float | None = None,
    parent: str | None = None,
    name: str | None = None,
    style: Style | None = None,
    transform: str | None = None,
    role: str | None = None,
    styles: list[str] | None = None,
    themed: bool = True,
) -> NodeRef:
    """Add a straight arrow from ``start`` to ``end`` as one path node (shaft + head).

    ``head_length`` / ``head_width`` default to 5x / 3x the stroke width. ``style`` may set
    ``stroke`` and ``stroke-width``; the head is filled with the stroke colour unless an explicit
    ``fill`` is given. The stroked tip extends about half the stroke width beyond ``end``.
    """
    start_point, end_point = _points(start, end)
    resolved_style = _arrow_style(style)
    spec = ArrowSpec(start_point, end_point, head_length, head_width)
    width = _stroke_width_from_style(resolved_style)
    d = _arrow_d(spec, width)
    element = inkex.PathElement.new(d)
    ref = _place_and_style(
        doc,
        element,
        prefix="arrow",
        parent=parent,
        name=name,
        style=resolved_style,
        transform=transform,
        category="shape",
        role=role,
        styles=styles,
        themed=themed,
    )
    doc.resolve(ref.id).set(_ARROW_SPEC_ATTR, spec.to_json())
    return ref


def _stroke_width_from_style(style: Style) -> float:
    raw = style.get("stroke-width")
    if raw is None:
        return 1.0
    try:
        return max(0.0, float(str(raw).replace("px", "").strip()))
    except ValueError:
        return 1.0


def add_arrows(
    doc: Document,
    *,
    specs: list[ArrowSpec],
    names: list[str | None] | None = None,
    parent: str | None = None,
    style: Style | None = None,
    role: str | None = None,
    styles: list[str] | None = None,
    themed: bool = True,
) -> list[NodeRef]:
    """Add many arrows atomically: every spec is validated (its path derived) before any is added.

    One invalid entry (a zero-length arrow, a head longer than its shaft) raises and leaves the
    document untouched, rather than half-populating it. ``names``, when given, labels the arrows
    positionally.
    """
    if names is not None and len(names) != len(specs):
        raise InvalidArgument(
            f"got {len(names)} names for {len(specs)} arrows; pass one name per arrow (or none)"
        )
    resolved_style = _arrow_style(style)
    width = _stroke_width_from_style(resolved_style)
    prepared = [_arrow_d(spec, width) for spec in specs]
    refs: list[NodeRef] = []
    for index, (spec, d) in enumerate(zip(specs, prepared, strict=True)):
        element = inkex.PathElement.new(d)
        ref = _place_and_style(
            doc,
            element,
            prefix="arrow",
            parent=parent,
            name=names[index] if names is not None else None,
            style=resolved_style,
            transform=None,
            category="shape",
            role=role,
            styles=styles,
            themed=themed,
        )
        doc.resolve(ref.id).set(_ARROW_SPEC_ATTR, spec.to_json())
        refs.append(ref)
    return refs


def edit_arrow(
    doc: Document,
    target: str,
    *,
    start: Point | None = None,
    end: Point | None = None,
    head_length: float | None = None,
    head_width: float | None = None,
    style: Style | None = None,
    transform: str | None = None,
) -> NodeRef:
    """Re-derive a parametric arrow (keeps id/clip): move an end, resize the head, restyle.

    Everything omitted keeps its stored value; changing ``stroke-width`` via ``style`` also
    re-scales a head that was left to the default (an explicit ``head_length``/``head_width``
    is kept). Errors if ``target`` is not a parametric arrow — use ``edit_path`` for those.
    """
    element = doc.resolve(target)
    if str(element.TAG) not in ("path", "svg:path"):
        raise InvalidArgument(f"{target!r} is not an arrow (a <{element.TAG}> path is required)")
    spec = ArrowSpec.from_element(element, target)
    _merge_style_and_transform(doc, element, style, transform)
    new_start, new_end = _points(
        start if start is not None else spec.start,
        end if end is not None else spec.end,
    )
    updated = ArrowSpec(
        start=new_start,
        end=new_end,
        head_length=head_length if head_length is not None else spec.head_length,
        head_width=head_width if head_width is not None else spec.head_width,
    )
    element.set("d", _arrow_d(updated, _stroke_width_of(element)))
    element.set(_ARROW_SPEC_ATTR, updated.to_json())
    return NodeRef(
        id=str(element.get_id()),
        tag=str(element.TAG),
        name=getattr(element, "label", None),
    )
