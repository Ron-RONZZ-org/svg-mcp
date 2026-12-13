"""Document audit: the checks a scripted geometry contract used to make, now server-side.

Reports canvas overflow, text collisions, text-over-artwork, formulas left as text, missing
font tiers, and the upload-safety issues from :mod:`svg_mcp.validate`. The model fixes every
error, re-audits, and only then exports.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

from ..model.document import GROUND_ATTR, Document
from ..query import get_bbox
from ..typeset import measure_text, parse_font_size
from ..validate import validate_svg_text

Rect = tuple[float, float, float, float]

_ASCENT_RATIO = 0.8
#: superscript/subscript characters and bare operators are what hand-rolled math looks like.
_MATH_TEXT = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ]|[∑∏∫∮√∂∇]")
_TEXT_TAGS = {"text"}


@dataclass(slots=True)
class Finding:
    code: str
    node: str | None
    message: str

    def as_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "node": self.node, "message": self.message}


def _local(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _viewbox(doc: Document) -> tuple[float, float, float, float] | None:
    """The canvas rectangle ``(min_x, min_y, width, height)``: the frame everything is
    checked in."""
    return doc.viewbox()


def _style_of(element: object) -> dict[str, str]:
    style: dict[str, str] = {}
    raw = getattr(element, "get", lambda _name: None)("style")
    if raw:
        for part in str(raw).split(";"):
            if ":" in part:
                key, value = part.split(":", 1)
                style[key.strip()] = value.strip()
    for key in ("font-family", "font-size", "font-weight", "font-style", "text-anchor"):
        attr_value = getattr(element, "get", lambda _name: None)(key)
        if attr_value is not None:
            style.setdefault(key, str(attr_value))
    return style


def _text_metrics(text: str, style: dict[str, str]) -> tuple[float, float]:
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
    return measure_text(text, font_family=family, font_size=size, bold=bold, italic=italic)


def _rect(x: float, y: float, width: float, height: float, anchor: str) -> Rect:
    ascent = height * _ASCENT_RATIO
    descent = height - ascent
    left = x - width / 2 if anchor == "middle" else x - width if anchor == "end" else x
    return (left, y - ascent, left + width, y + descent)


def _overlap(a: Rect, b: Rect) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _to_world_rect(element: object, rect: Rect) -> Rect:
    """Map a rect measured in a node's OWN frame through its composed transform.

    Text has no ``bounding_box`` (no shaping), so the audit measures its box by hand. That box
    is in the node's local coordinates; without this step a ``translate_node``/``scale_node``
    would move the artwork but not the box the audit compares it with, and a real collision
    could never be cleared (or a false one never resolve).
    """
    try:
        ctm = element.composed_transform()  # type: ignore[attr-defined]
    except Exception:  # pragma: no cover - a detached or transform-less node
        return rect
    xs: list[float] = []
    ys: list[float] = []
    for x in (rect[0], rect[2]):
        for y in (rect[1], rect[3]):
            moved = ctm.apply_to_point((x, y))
            xs.append(float(moved[0]))
            ys.append(float(moved[1]))
    return (min(xs), min(ys), max(xs), max(ys))


def _has_math_ancestor(element: object) -> bool:
    node = getattr(element, "getparent", lambda: None)()
    while node is not None:
        if getattr(node, "get", lambda _name: None)("data-math") is not None:
            return True
        node = getattr(node, "getparent", lambda: None)()
    return False


def _in_chart(element: object) -> bool:
    """A chart's own axis/tick text is GENERATED from the data and its axis spec.

    The hand-rolled-math rule is about prose a human wrote into <text>; a chart facade writes
    its labels from the axis description, and a unit such as ``cm³·mol⁻¹`` or ``· 10⁻⁹`` is the
    only faithful spelling there. Scanning it as hand-rolled would make every honest axis fail.
    """
    node = getattr(element, "getparent", lambda: None)()
    while node is not None:
        if getattr(node, "get", lambda _name: None)("data-chart") is not None:
            return True
        node = getattr(node, "getparent", lambda: None)()
    return False


def _inside_canvas(
    rect: Rect, viewbox: tuple[float, float, float, float], tolerance: float
) -> bool:
    min_x, min_y, width, height = viewbox
    return (
        rect[0] >= min_x - tolerance
        and rect[1] >= min_y - tolerance
        and rect[2] <= min_x + width + tolerance
        and rect[3] <= min_y + height + tolerance
    )


def audit_document(
    doc: Document,
    *,
    mediawiki: bool = True,
    font_tiers: list[float] | None = None,
    tolerance: float = 0.5,
) -> dict[str, object]:
    """Run every structural and upload-safety check over ``doc``."""
    errors: list[Finding] = []
    warnings: list[Finding] = []
    text_rects: list[tuple[str, Rect]] = []
    shape_rects: list[tuple[str, Rect]] = []
    text_runs = 0
    canvas = _viewbox(doc)

    for element in doc.svg.iter():
        tag = _local(element.tag)
        node_id = element.get("id")
        if tag in _TEXT_TAGS:
            if element.get("data-attribution") == "1":
                # The built-in credit is chrome: collision checks ignore it, like the ground.
                continue
            content = element.text or ""
            if not content.strip():
                continue
            text_runs += 1
            style = _style_of(element)
            x = element.get("x")
            y = element.get("y")
            if x is not None and y is not None:
                with contextlib.suppress(Exception):
                    width, height = _text_metrics(content, style)
                    anchor = style.get("text-anchor", "start")
                    rect = _to_world_rect(element, _rect(float(x), float(y), width, height, anchor))
                    text_rects.append((str(node_id) if node_id else "", rect))
                    if canvas is not None and not _inside_canvas(rect, canvas, tolerance):
                        errors.append(
                            Finding(
                                "text-outside-canvas",
                                str(node_id) if node_id else None,
                                f"text {content[:40]!r} extends outside the canvas",
                            )
                        )
            if (
                _MATH_TEXT.search(content)
                and not _has_math_ancestor(element)
                and not _in_chart(element)
            ):
                errors.append(
                    Finding(
                        "math-in-text",
                        str(node_id) if node_id else None,
                        f"text {content[:40]!r} contains hand-rolled math; use add_math",
                    )
                )
            if font_tiers and style.get("font-size"):
                size = parse_font_size(style.get("font-size"), 0.0)
                if size and not any(
                    abs(size - tier) <= max(0.01, tier * 0.02) for tier in font_tiers
                ):
                    warnings.append(
                        Finding(
                            "font-tier",
                            str(node_id) if node_id else None,
                            f"font size {size:g} is outside the house tiers {font_tiers}",
                        )
                    )
            continue

        if node_id is None or tag in {"defs", "style", "metadata", "namedview", "svg"}:
            continue
        if element.get(GROUND_ATTR) == "1":
            # The ground is scenery: text over it is the point, not a collision.
            continue
        if element.get("data-attribution") == "1":
            # The credit block is chrome: it neither collides with nor covers the artwork.
            continue
        with contextlib.suppress(Exception):
            box = get_bbox(doc, str(node_id))
            if box and box["width"] > 0 and box["height"] > 0:
                rect = (box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"])
                shape_rects.append((str(node_id), rect))
                if canvas is not None and not _inside_canvas(rect, canvas, tolerance):
                    errors.append(
                        Finding(
                            "shape-outside-canvas",
                            str(node_id),
                            f"node {node_id} extends outside the canvas",
                        )
                    )

    for i, (a_id, a_rect) in enumerate(text_rects):
        for b_id, b_rect in text_rects[i + 1 :]:
            if _overlap(a_rect, b_rect):
                errors.append(Finding("text-collision", a_id, f"text {a_id} overlaps text {b_id}"))
    for text_id, text_rect in text_rects:
        for shape_id, shape_rect in shape_rects:
            if _overlap(text_rect, shape_rect):
                warnings.append(
                    Finding(
                        "text-over-artwork",
                        text_id,
                        f"text {text_id} overlaps node {shape_id}",
                    )
                )

    if mediawiki:
        for issue in validate_svg_text(doc.to_svg()):
            target = errors if issue.severity == "error" else warnings
            target.append(Finding(issue.code, None, issue.message))

    return {
        "ok": not errors,
        "errors": [finding.as_dict() for finding in errors],
        "warnings": [finding.as_dict() for finding in warnings],
        "metrics": {
            "text_runs": text_runs,
            "shapes": len(shape_rects),
            "canvas": {"width": canvas[2], "height": canvas[3]} if canvas else None,
        },
    }
