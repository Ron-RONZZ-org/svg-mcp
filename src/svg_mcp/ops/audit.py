"""Document audit: the checks a scripted geometry contract used to make, now server-side.

Reports canvas overflow, text collisions, text-over-artwork, formulas left as text, missing
font tiers, and the upload-safety issues from :mod:`svg_mcp.validate`. The model fixes every
error, re-audits, and only then exports.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from typing import Any

import inkex
import tinycss2

from ..config import get_settings
from ..model.document import GROUND_ATTR, Document
from ..model.motion import needs_css_origin
from ..query import get_bbox
from ..query.outline import _text_bbox_xywh
from ..typeset import parse_font_size
from ..urlpolicy import policy_from_settings
from ..validate import validate_svg_text
from .motion_sample import bake_tree, frame_times, parse_transform, sample_properties
from .typography import canvas_scale_size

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
    name: str | None = None
    """The node's friendly label (mirrors ``node``; names make a finding readable)."""
    overlap: dict[str, float | str] | None = None
    """For collisions: the overlap box and the cheapest separation (see ``_separation``)."""

    def as_dict(self) -> dict[str, object]:
        out: dict[str, object] = {"code": self.code, "node": self.node, "message": self.message}
        if self.name:
            out["name"] = self.name
        if self.overlap:
            out["overlap"] = self.overlap
        return out


def _overlap_size(a: Rect, b: Rect) -> tuple[float, float]:
    """Width and height of the intersection of two rects."""
    return (
        max(0.0, min(a[2], b[2]) - max(a[0], b[0])),
        max(0.0, min(a[3], b[3]) - max(a[1], b[1])),
    )


def _contains(outer: Rect, inner: Rect, tolerance: float = 1e-6) -> bool:
    """True when ``inner`` lies inside ``outer`` — text in its own container is no clash."""
    return (
        outer[0] <= inner[0] + tolerance
        and outer[1] <= inner[1] + tolerance
        and outer[2] >= inner[2] - tolerance
        and outer[3] >= inner[3] - tolerance
    )


def _separation(a: Rect, b: Rect) -> tuple[str, float, dict[str, float | str]]:
    """The cheapest axis to separate two overlapping rects along, and its measured overlap."""
    width, height = _overlap_size(a, b)
    if width <= height:
        axis, distance = "horizontally", width
    else:
        axis, distance = "vertically", height
    return (
        axis,
        distance,
        {
            "width": round(width, 2),
            "height": round(height, 2),
            "axis": axis,
            "separation": round(distance, 2),
        },
    )


def _class_stroke_widths(doc: Document) -> dict[str, float]:
    """Stroke width declared per class in the document's own ``<style>`` (as emitted, var()-free).

    The theme engine materialises ``var(--stroke-width)`` into numbers before writing the sheet,
    so a simple ``.class`` rule is enough to recover the width a class paints with.
    """
    widths: dict[str, float] = {}
    for element in doc.svg.iter():
        if _local(element.tag) != "style":
            continue
        css = element.text or ""
        for rule in tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True):
            if rule.type != "qualified-rule":
                continue
            selector = tinycss2.serialize(rule.prelude).strip()
            if not selector.startswith(".") or " " in selector or ":" in selector:
                continue
            for declaration in tinycss2.parse_declaration_list(
                rule.content, skip_comments=True, skip_whitespace=True
            ):
                if declaration.type != "declaration":
                    continue
                if str(declaration.lower_name).strip() != "stroke-width":
                    continue
                value = tinycss2.serialize(declaration.value).strip().removesuffix("px")
                with contextlib.suppress(ValueError):
                    widths[selector[1:].strip()] = float(value)
    return widths


def _stroke_half(element: object, class_widths: dict[str, float]) -> float:
    """Half the stroke width a node paints with (0 when it paints no stroke)."""
    style = _style_of(element)
    stroke = style.get("stroke")
    if stroke is not None and stroke.strip().lower() in {"none", "transparent"}:
        return 0.0
    raw = style.get("stroke-width")
    if raw is None:
        get = getattr(element, "get", lambda _name: None)
        for name in str(get("class") or "").split():
            if name in class_widths:
                raw = str(class_widths[name])
                break
    if raw is None:
        return 0.0
    try:
        return max(0.0, float(str(raw).strip().removesuffix("px"))) / 2.0
    except ValueError:
        return 0.0


def _local(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _inside_defs(element: object) -> bool:
    """True when the node lives under ``<defs>`` (template geometry, not rendered content)."""
    node = getattr(element, "getparent", lambda: None)()
    while node is not None:
        if _local(getattr(node, "tag", "")) == "defs":
            return True
        node = getattr(node, "getparent", lambda: None)()
    return False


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


def _label_of(element: object) -> str | None:
    """A node's friendly label (``name``) when it has one."""
    label = getattr(element, "label", None)
    return str(label) if isinstance(label, str) and label else None


def _overflow(rect: Rect, viewbox: tuple[float, float, float, float]) -> tuple[str, float]:
    """The side a rect crosses and by how many units (0 when it stays inside)."""
    min_x, min_y, width, height = viewbox
    candidates = [
        ("left", min_x - rect[0]),
        ("top", min_y - rect[1]),
        ("right", rect[2] - (min_x + width)),
        ("bottom", rect[3] - (min_y + height)),
    ]
    side, over = max(candidates, key=lambda item: item[1])
    return side, max(0.0, over)


def _bubble_owner(element: object) -> str | None:
    """The nearest ancestor group labelled ``bubble-<key>``, if any."""
    node = getattr(element, "getparent", lambda: None)()
    while node is not None:
        label = getattr(node, "label", None)
        if isinstance(label, str) and label.startswith("bubble-"):
            return label
        node = getattr(node, "getparent", lambda: None)()
    return None


_MOTION_TEXT_TAGS = {"text", "tspan", "textpath", "flowroot"}


def _world_rect(element: object) -> Rect | None:
    """A node's world-absolute box, or None.

    inkex's ``bounding_box()`` already applies the element's OWN transform and returns the box
    in the PARENT's space, so the ancestors' composed transform is what remains to apply.
    Applying ``composed_transform()`` here would double-count the node's own transform.
    """
    try:
        box = element.bounding_box()  # type: ignore[attr-defined]
        parent = element.getparent()  # type: ignore[attr-defined]
        ctm = parent.composed_transform() if parent is not None else inkex.Transform()
    except Exception:
        return None
    corners = [
        (box.left, box.top),
        (box.right, box.top),
        (box.left, box.bottom),
        (box.right, box.bottom),
    ]
    points = [ctm.apply_to_point(corner) for corner in corners]
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _emitted_stops(css_text: str, name: str) -> list[dict[str, str]]:
    """Each stop's declarations in the emitted ``@keyframes`` rule called ``name``."""
    stops: list[dict[str, str]] = []
    for rule in tinycss2.parse_stylesheet(css_text, skip_comments=True, skip_whitespace=True):
        if rule.type != "at-rule" or rule.lower_at_keyword != "keyframes":
            continue
        ident = next((t.value for t in rule.prelude if t.type == "ident"), "")
        if str(ident) != name or rule.content is None:
            continue
        for block in tinycss2.parse_rule_list(
            rule.content, skip_comments=True, skip_whitespace=True
        ):
            if block.type != "qualified-rule":
                continue
            decls: dict[str, str] = {}
            for decl in tinycss2.parse_declaration_list(
                block.content, skip_comments=True, skip_whitespace=True
            ):
                if decl.type == "declaration":
                    decls[str(decl.lower_name)] = tinycss2.serialize(decl.value).strip()
            stops.append(decls)
    return stops


def _transform_equivalent(a: str, b: str) -> bool:
    """True when two transform strings agree, treating rotation angles modulo a full turn.

    A loop from ``rotate(0deg)`` to ``rotate(360deg)`` is closed — the string compare that used
    to drive ``motion-loop-jump`` flagged it and pushed authors into ``direction="alternate"``
    on a spin, which reads as a wind-up/unwind bounce.
    """
    if a == b:
        return True
    first, second = parse_transform(a), parse_transform(b)
    if first is None or second is None or len(first) != len(second):
        return False
    for (name_a, args_a), (name_b, args_b) in zip(first, second, strict=True):
        if name_a != name_b or len(args_a) != len(args_b):
            return False
        if name_a.startswith("rotate") and args_a:
            turn_a, turn_b = args_a[0] % 360.0, args_b[0] % 360.0
            gap = abs(turn_a - turn_b)
            if min(gap, 360.0 - gap) > 1e-6:
                return False
            rest_a, rest_b = args_a[1:], args_b[1:]
        else:
            rest_a, rest_b = args_a, args_b
        if any(abs(x - y) > 1e-6 for x, y in zip(rest_a, rest_b, strict=True)):
            return False
    return True


def _closed_loop(first: dict[str, str], last: dict[str, str]) -> bool:
    """True when a looping track's endpoints are the same state (transforms modulo turns)."""
    for key in set(first) | set(last):
        a, b = first.get(key), last.get(key)
        if a == b:
            continue
        if key == "transform" and a is not None and b is not None and _transform_equivalent(a, b):
            continue
        return False
    return True


def _motion_findings(doc: Document, errors: list[Finding], warnings: list[Finding]) -> int:
    """Motion checks: dangling tracks, jumping loops, travelling labels, off-canvas frames.

    Read from the registry, not from the stylesheet: the audit's style reader resolves inline
    style only, and a track's binding is materialised there but its intent is in the registry.
    The one exception is ``motion-css-origin``: it parses the *emitted* ``@keyframes`` text so a
    missing ``transform-origin`` (which the filmstrip cannot see — it bakes from the metadata
    origin) is caught before export.
    """
    tracks = list(doc.motion.tracks.values())
    if not tracks:
        return 0
    if len(tracks) > 4:
        warnings.append(
            Finding(
                "motion-many",
                None,
                f"{len(tracks)} animation tracks; 2–4 complementary ones read more clearly",
            )
        )
    existing = {str(element.get_id()) for element in doc.svg.iter() if element.get_id()}
    canvas = _viewbox(doc)
    css_text = doc.motion_css()

    for track in tracks:
        if track.target not in existing:
            errors.append(
                Finding(
                    "motion-dangling",
                    track.target,
                    f"animation {track.name!r} targets {track.target!r}, which no longer exists",
                )
            )
            continue
        if not track.samplable:
            warnings.append(
                Finding(
                    "motion-smil-unsampled",
                    track.target,
                    f"{track.name!r} morphs a path's d attribute, which no frame can show",
                )
            )
        element = doc.svg.getElementById(track.target)
        if element is None:
            continue
        style = _style_of(element)
        if track.is_transform_track() and (
            element.get("transform") is not None or style.get("transform") is not None
        ):
            warnings.append(
                Finding(
                    "motion-static-transform",
                    track.target,
                    f"{track.name!r} animates transform, which REPLACES the node's static "
                    "transform during playback; fold the static offset into the keyframes",
                )
            )
        tag = _local(element.tag).lower()
        travels = any(
            key == "transform" and "translate" in str(value)
            for frame in track.keyframes
            for key, value in frame.properties.items()
        ) or (track.kind == "smil" and track.smil.get("kind") == "animateMotion")
        if track.loops and tag in _MOTION_TEXT_TAGS and travels:
            warnings.append(
                Finding(
                    "motion-text-travel",
                    track.target,
                    f"{track.name!r} moves text in a loop; labels should stay put while read",
                )
            )
        if track.kind == "css" and track.loops and track.direction in ("normal", "reverse"):
            first = sample_properties(track, 0.0)
            last = sample_properties(track, 1.0)
            if not _closed_loop(first, last):
                warnings.append(
                    Finding(
                        "motion-loop-jump",
                        track.target,
                        f"{track.name!r} loops but its first and last keyframes differ, so the "
                        "loop jumps; use direction='alternate' or make the ends match (a full "
                        "turn, 360 degrees, already equals its start)",
                    )
                )
        if track.kind == "css" and needs_css_origin(track) and not style.get("transform-origin"):
            stops = _emitted_stops(css_text, track.name)
            if not stops or any("transform-origin" not in decls for decls in stops):
                errors.append(
                    Finding(
                        "motion-css-origin",
                        track.target,
                        f"{track.name!r} rotates or scales in CSS but its @keyframes (and the "
                        "node style) name no transform-origin: a browser would use the canvas "
                        "origin (0, 0). Set transform_origin on the track so the emitter writes "
                        "transform-box/transform-origin into every stop",
                    )
                )
        if track.kind == "css" and tag == "rect" and track.origin == "center":
            scales = any(
                re.search(r"(?<![A-Za-z])scale(?:X|Y|3d)?\s*\(", str(value))
                for frame in track.keyframes
                for key, value in frame.properties.items()
                if key == "transform"
            )
            if scales:
                warnings.append(
                    Finding(
                        "motion-scale-origin",
                        track.target,
                        f"{track.name!r} scales a <rect> about its centre; set transform_origin "
                        "to the anchor ([x_center, baseline_y] for scaleY or [left_x, y_center] "
                        "for scaleX) so the bar stays on its axis",
                    )
                )

    if canvas is not None:
        try:
            times = frame_times(doc, 4)
        except Exception:
            times = []
        for time in times:
            root, _notes = bake_tree(doc, time)
            for track in tracks:
                if track.target not in existing:
                    continue
                element = root.getElementById(track.target)
                if element is None or _local(element.tag).lower() in _MOTION_TEXT_TAGS:
                    continue
                rect = _world_rect(element)
                if rect is not None and not _inside_canvas(rect, canvas, 0.5):
                    warnings.append(
                        Finding(
                            "motion-off-canvas",
                            track.target,
                            f"{track.name!r} leaves the canvas at t={time:.2f}s",
                        )
                    )
    return len(tracks)


#: Above this the wiki rasterises an SVG instead of serving it to the browser
#: ($wgSVGNativeRenderingSizeLimit is raised to 2 MiB for the animated SVGs).
_NATIVE_RENDER_LIMIT = 2 * 1024 * 1024


def audit_document(
    doc: Document,
    *,
    mediawiki: bool = True,
    font_tiers: list[float] | None = None,
    tolerance: float = 0.5,
    allowlist: list[str] | tuple[str, ...] | None = None,
    no_remote_content: bool | None = None,
    site_origin: str | None = None,
    path_restrictions: list[str] | tuple[str, ...] | None = None,
) -> dict[str, object]:
    """Run every structural and upload-safety check over ``doc``."""
    errors: list[Finding] = []
    warnings: list[Finding] = []
    info: list[Finding] = []
    text_rects: list[tuple[str, Rect, str | None]] = []
    shape_rects: list[tuple[str, Rect]] = []
    text_runs = 0
    canvas = _viewbox(doc)
    class_widths = _class_stroke_widths(doc)

    def named(node: str) -> str:
        label = getattr(doc.resolve(node), "label", None) if node else None
        return f'"{label}" ({node})' if isinstance(label, str) and label else node

    for element in doc.svg.iter():
        tag = _local(element.tag)
        node_id = element.get("id")
        if tag == "defs" or _inside_defs(element):
            # Definition geometry (markers, gradients, symbols) is template content in local
            # coordinates; it is never on the canvas until instantiated, so bounds checks skip it.
            continue
        if tag in _TEXT_TAGS:
            if element.get("data-attribution") == "1":
                # The built-in credit is chrome: collision checks ignore it, like the ground.
                continue
            content = "".join(str(part) for part in element.itertext())
            if not content.strip():
                continue
            text_runs += 1
            style = _style_of(element)
            with contextlib.suppress(Exception):
                text_box = _text_bbox_xywh(element)
                if text_box is not None:
                    rect = (
                        text_box[0],
                        text_box[1],
                        text_box[0] + text_box[2],
                        text_box[1] + text_box[3],
                    )
                    text_rects.append(
                        (str(node_id) if node_id else "", rect, _bubble_owner(element))
                    )
                    if canvas is not None and not _inside_canvas(rect, canvas, tolerance):
                        errors.append(
                            Finding(
                                "text-outside-canvas",
                                str(node_id) if node_id else None,
                                f"text {content[:40]!r} extends outside the canvas",
                                name=_label_of(element),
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
                half = _stroke_half(element, class_widths)
                bounds = (
                    rect[0] - half,
                    rect[1] - half,
                    rect[2] + half,
                    rect[3] + half,
                )
                if canvas is not None and not _inside_canvas(bounds, canvas, tolerance):
                    side, over = _overflow(bounds, canvas)
                    errors.append(
                        Finding(
                            "shape-outside-canvas",
                            str(node_id),
                            f"node {named(str(node_id))} extends {over:.1f} px outside the canvas "
                            f"({side})",
                            name=_label_of(element),
                        )
                    )

    animation_count = _motion_findings(doc, errors, warnings)

    for i, (a_id, a_rect, a_owner) in enumerate(text_rects):
        for b_id, b_rect, b_owner in text_rects[i + 1 :]:
            # Different bubbles are never visible together; only one popup shows at a time.
            if (a_owner or b_owner) and a_owner != b_owner:
                continue
            if _overlap(a_rect, b_rect):
                axis, distance, measured = _separation(a_rect, b_rect)
                errors.append(
                    Finding(
                        "text-collision",
                        a_id,
                        f"text {named(a_id)} overlaps text {named(b_id)} "
                        f"({measured['width']}×{measured['height']} px) — separate them "
                        f"{distance:.1f} px {axis}",
                        name=_label_of(doc.resolve(a_id)),
                        overlap=measured,
                    )
                )
    for text_id, text_rect, _owner in text_rects:
        for shape_id, shape_rect in shape_rects:
            if not _overlap(text_rect, shape_rect):
                continue
            if _contains(shape_rect, text_rect):
                # Text sitting inside its own box/burst is the normal case, not a clash.
                info.append(
                    Finding(
                        "text-in-container",
                        text_id,
                        f"text {named(text_id)} sits inside node {named(shape_id)}",
                        name=_label_of(doc.resolve(text_id)),
                    )
                )
                continue
            axis, distance, measured = _separation(text_rect, shape_rect)
            warnings.append(
                Finding(
                    "text-over-artwork",
                    text_id,
                    f"text {named(text_id)} overlaps node {named(shape_id)} "
                    f"({measured['width']}×{measured['height']} px) — separate them "
                    f"{distance:.1f} px {axis}",
                    name=_label_of(doc.resolve(text_id)),
                    overlap=measured,
                )
            )

    interactive_hotspots: dict[str, str] = {}
    interactive_bubbles: list[tuple[str, str, Any]] = []
    for element in doc.svg.iter():
        label = getattr(element, "label", None)
        if not isinstance(label, str):
            continue
        if label.startswith("hotspot-"):
            key = label[len("hotspot-") :]
            if key in interactive_hotspots:
                warnings.append(
                    Finding(
                        "interactive-duplicate-hotspot",
                        str(element.get_id()),
                        f"duplicate hotspot-{key} label",
                    )
                )
            interactive_hotspots[key] = str(element.get_id())
        elif label.startswith("bubble-"):
            interactive_bubbles.append((label[len("bubble-") :], str(element.get_id()), element))
    for key, bubble_id, bubble in interactive_bubbles:
        if key not in interactive_hotspots:
            warnings.append(
                Finding(
                    "interactive-hotspot-missing",
                    bubble_id,
                    f"bubble-{key} has no matching hotspot-{key}",
                )
            )
            continue
        node = bubble.getparent()
        nested = False
        while node is not None:
            label = getattr(node, "label", None)
            if label == f"hotspot-{key}":
                nested = True
                break
            node = node.getparent()
        if not nested:
            warnings.append(
                Finding(
                    "interactive-bubble-not-nested",
                    bubble_id,
                    f"bubble-{key} is not nested inside hotspot-{key}; the popup closes while the "
                    "pointer crosses from marker to popup",
                )
            )

    warnings.extend(_credit_size_findings(doc))

    if mediawiki:
        serialized = doc.to_svg()
        policy = policy_from_settings(
            get_settings(),
            allowlist=allowlist,
            no_remote_content=no_remote_content,
            site_origin=site_origin,
            path_restrictions=path_restrictions,
        )
        for issue in validate_svg_text(serialized, policy=policy):
            target = errors if issue.severity == "error" else warnings
            target.append(Finding(issue.code, None, issue.message))
        size = len(serialized.encode("utf-8"))
        if size > _NATIVE_RENDER_LIMIT:
            warnings.append(
                Finding(
                    "document-too-large",
                    None,
                    f"the SVG is {size} bytes, over the {_NATIVE_RENDER_LIMIT}-byte wiki "
                    "native-render limit; the server will rasterise it (motion and text "
                    "selection are lost). Downscale an embedded image with add_image(max_px=…).",
                )
            )

    return {
        "ok": not errors,
        "errors": [finding.as_dict() for finding in errors],
        "warnings": [finding.as_dict() for finding in warnings],
        "info": [finding.as_dict() for finding in info],
        "metrics": {
            "text_runs": text_runs,
            "shapes": len(shape_rects),
            "animations": animation_count,
            "canvas": {"width": canvas[2], "height": canvas[3]} if canvas else None,
        },
    }


def _credit_size_findings(doc: Document) -> list[Finding]:
    """Warn when the built-in credit is set to a size other than the theme's caption size.

    The credit is a caption: a credit shrunk to fit a narrow canvas reads as a different rank
    of text from the figure's captions. The fix belongs to the canvas (widen it) or to
    ``add_attribution(keep_size=True)``, not to the glyph size.
    """
    caption = canvas_scale_size(doc, "caption", "caption")
    if not caption:
        return []  # no canvas-relative caption scale to compare with (icon-scale or unthemed)
    findings: list[Finding] = []
    for element in doc.svg.iter():
        if element.get("data-attribution") != "1" or _local(element.tag) not in _TEXT_TAGS:
            continue
        size = parse_font_size(_style_of(element).get("font-size"), 0.0)
        if size and abs(size - caption) > max(0.01, caption * 0.02):
            node_id = element.get("id")
            findings.append(
                Finding(
                    "credit-size",
                    str(node_id) if node_id else None,
                    f"the attribution credit is {size:g}px but the caption size is {caption:g}px; "
                    "a credit should be the caption size — widen the canvas rather than shrinking "
                    "the credit (add_attribution(keep_size=True) refuses the shrink)",
                )
            )
    return findings
