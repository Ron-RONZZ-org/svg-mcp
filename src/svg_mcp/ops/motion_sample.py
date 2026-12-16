"""Frame sampling: evaluate a document's animation tracks at a time and bake a still.

resvg (the default renderer) paints the *base* state only — it runs neither CSS animations nor
SMIL — so a preview or filmstrip frame must be produced by evaluating the tracks ourselves and
writing the result onto a copy of the tree. Everything here reads the :class:`~svg_mcp.model.
motion.Track` objects, never the generated CSS: one source of truth for playback and sampling.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable
from typing import Any

from inkex import BaseElement

from ..model.document import Document
from ..model.errors import MotionError
from ..model.motion import (
    MOTION_STAMP_ATTR,
    SMIL_MARKER_ATTR,
    Keyframe,
    Track,
    parse_smil_numbers,
)
from .paths import path_point

# ---------------------------------------------------------------------------
# Durations and easing
# ---------------------------------------------------------------------------

_NUMBER_UNIT = re.compile(r"^(-?(?:\d+\.?\d*|\.\d+))([a-z%]*)$", re.IGNORECASE)
_TRANSFORM_FN = re.compile(r"([a-zA-Z]+)\(([^)]*)\)")
#: Functions SVG's transform attribute understands, plus the CSS axis shorthands rewritten below.
_SVG_TRANSFORMS = {
    "translate",
    "translatex",
    "translatey",
    "scale",
    "scalex",
    "scaley",
    "rotate",
    "skewx",
    "skewy",
    "matrix",
}

Easing = Callable[[float], float]


def cubic_bezier(x1: float, y1: float, x2: float, y2: float) -> Easing:
    """The CSS cubic-bezier timing function (Newton-Raphson, bisection fallback)."""
    cx = 3.0 * x1
    bx = 3.0 * (x2 - x1) - cx
    ax = 1.0 - cx - bx
    cy = 3.0 * y1
    by = 3.0 * (y2 - y1) - cy
    ay = 1.0 - cy - by

    def sample_x(u: float) -> float:
        return ((ax * u + bx) * u + cx) * u

    def sample_y(u: float) -> float:
        return ((ay * u + by) * u + cy) * u

    def solve_u(t: float) -> float:
        u = t
        for _ in range(8):
            error = sample_x(u) - t
            if abs(error) < 1e-6:
                return u
            derivative = (3.0 * ax * u + 2.0 * bx) * u + cx
            if abs(derivative) < 1e-6:
                break
            u -= error / derivative
        low, high = 0.0, 1.0
        u = t
        while low < high:
            error = sample_x(u) - t
            if abs(error) < 1e-6:
                return u
            if error < 0:
                low = u
            else:
                high = u
            nxt = (low + high) / 2.0
            if nxt == u:
                break
            u = nxt
        return u

    def ease(t: float) -> float:
        if t <= 0:
            return 0.0
        if t >= 1:
            return 1.0
        return sample_y(solve_u(t))

    return ease


def _steps(count: int, position: str) -> Easing:
    jumps = max(1, int(count))

    def ease(t: float) -> float:
        if t <= 0:
            return 0.0
        if t >= 1:
            return 1.0
        if position in ("start", "jump-start"):
            step = math.ceil(t * jumps)
        else:
            step = math.floor(t * jumps)
        return min(1.0, step / jumps)

    return ease


_NAMED_EASING: dict[str, Easing] = {
    "linear": lambda t: t,
    "ease": cubic_bezier(0.25, 0.1, 0.25, 1.0),
    "ease-in": cubic_bezier(0.42, 0.0, 1.0, 1.0),
    "ease-out": cubic_bezier(0.0, 0.0, 0.58, 1.0),
    "ease-in-out": cubic_bezier(0.42, 0.0, 0.58, 1.0),
    "step-start": _steps(1, "start"),
    "step-end": _steps(1, "end"),
}

_BEZIER = re.compile(
    r"^cubic-bezier\(\s*(-?\d*\.?\d+)\s*,\s*(-?\d*\.?\d+)\s*,\s*(-?\d*\.?\d+)\s*,"
    r"\s*(-?\d*\.?\d+)\s*\)$"
)
_STEPS = re.compile(r"^steps\(\s*(\d+)\s*(?:,\s*([a-z-]+)\s*)?\)$")


def resolve_easing(spec: str | None) -> Easing:
    """Resolve a CSS timing function; an unknown value falls back to linear."""
    text = (spec or "ease").strip().lower()
    named = _NAMED_EASING.get(text)
    if named is not None:
        return named
    bezier = _BEZIER.match(text)
    if bezier is not None:
        values = [float(part) for part in bezier.groups()]
        return cubic_bezier(*values)
    steps = _STEPS.match(text)
    if steps is not None:
        return _steps(int(steps.group(1)), steps.group(2) or "end")
    return _NAMED_EASING["linear"]


# ---------------------------------------------------------------------------
# Value interpolation
# ---------------------------------------------------------------------------


def _number_unit(value: str) -> tuple[float, str] | None:
    match = _NUMBER_UNIT.match(value.strip())
    if match is None:
        return None
    return float(match.group(1)), match.group(2).lower()


def _hex_rgba(value: str) -> tuple[int, int, int, float] | None:
    match = re.match(r"^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$", value.strip(), re.IGNORECASE)
    if match is None:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        red, green, blue = (int(ch * 2, 16) for ch in digits)
        return red, green, blue, 1.0
    red, green, blue = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    alpha = int(digits[6:8], 16) / 255.0 if len(digits) == 8 else 1.0
    return red, green, blue, alpha


TransformFn = tuple[str, tuple[float, ...]]


def parse_transform(value: str) -> list[TransformFn] | None:
    """Parse a CSS/SVG transform list, stripping px/deg units. ``None`` when unparseable."""
    text = value.strip()
    if not text or text.lower() == "none":
        return []
    functions: list[TransformFn] = []
    for match in _TRANSFORM_FN.finditer(text):
        name = match.group(1).lower()
        if name not in _SVG_TRANSFORMS:
            # 3-D transforms, perspective and CSS's two-axis skew have no SVG attribute form:
            # passing them through makes resvg drop the whole attribute, so refuse them here.
            return None
        args: list[float] = []
        for part in re.split(r"[\s,]+", match.group(2).strip()):
            if not part:
                continue
            parsed = _number_unit(part)
            if parsed is None or parsed[1] not in ("", "px", "deg"):
                return None
            args.append(parsed[0])
        functions.append((name, tuple(args)))
    if _TRANSFORM_FN.sub("", text).strip():
        return None
    return functions


def serialize_transform(functions: list[TransformFn]) -> str:
    return " ".join(f"{name}({', '.join(_compact(v) for v in args)})" for name, args in functions)


def to_svg_transform(value: str) -> str | None:
    """Rewrite a CSS transform into SVG attribute syntax, or ``None`` when unparseable.

    CSS-only axis shorthands have no SVG equivalent and make resvg drop the whole attribute:
    ``translateX(a)`` becomes ``translate(a, 0)``, ``scaleY(a)`` becomes ``scale(1, a)``, and
    the skew spellings regain their casing.
    """
    functions = parse_transform(value)
    if functions is None:
        return None
    mapped: list[TransformFn] = []
    for name, args in functions:
        if name == "translatex":
            mapped.append(("translate", (args[0] if args else 0.0, 0.0)))
        elif name == "translatey":
            mapped.append(("translate", (0.0, args[0] if args else 0.0)))
        elif name == "scalex":
            mapped.append(("scale", (args[0] if args else 1.0, 1.0)))
        elif name == "scaley":
            mapped.append(("scale", (1.0, args[0] if args else 1.0)))
        elif name == "skewx":
            mapped.append(("skewX", args))
        elif name == "skewy":
            mapped.append(("skewY", args))
        else:
            mapped.append((name, args))
    return serialize_transform(mapped)


def _compact(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text or "0"


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_transform(a: str, b: str, t: float) -> str | None:
    first = parse_transform(a)
    second = parse_transform(b)
    if first is None or second is None:
        return None

    def identity(function: TransformFn) -> TransformFn:
        name, args = function
        filler = 1.0 if name.startswith("scale") else 0.0
        return name, tuple(filler for _ in args)

    if not first and second:
        first = [identity(function) for function in second]
    if not second and first:
        second = [identity(function) for function in first]
    if len(first) != len(second):
        return None
    out: list[TransformFn] = []
    for (name_a, args_a), (name_b, args_b) in zip(first, second, strict=True):
        if name_a != name_b or len(args_a) != len(args_b):
            return None
        out.append((name_a, tuple(_lerp(x, y, t) for x, y in zip(args_a, args_b, strict=True))))
    return serialize_transform(out)


def lerp_value(a: str, b: str, t: float) -> str:
    """Interpolate two CSS values: transforms, numbers with units, hex colours, or discrete."""
    if a == b:
        return a
    transformed = _lerp_transform(a, b, t)
    if transformed is not None:
        return transformed
    number_a, number_b = _number_unit(a), _number_unit(b)
    if number_a is not None and number_b is not None and number_a[1] == number_b[1]:
        return f"{_compact(_lerp(number_a[0], number_b[0], t))}{number_a[1]}"
    colour_a, colour_b = _hex_rgba(a), _hex_rgba(b)
    if colour_a is not None and colour_b is not None:
        channels = [round(_lerp(x, y, t)) for x, y in zip(colour_a[:3], colour_b[:3], strict=True)]
        alpha = _lerp(colour_a[3], colour_b[3], t)
        rgb = "#" + "".join(f"{channel:02x}" for channel in channels)
        return rgb if alpha >= 0.999 else f"{rgb}{round(alpha * 255):02x}"
    return a if t < 0.5 else b


# ---------------------------------------------------------------------------
# Timeline and progress
# ---------------------------------------------------------------------------


def timeline(doc: Document) -> float:
    """The document's animation timeline in seconds (0 when there are no tracks)."""
    spans = [
        track.delay
        + track.duration * (1 if track.iterations == "infinite" else int(track.iterations))
        for track in doc.motion.tracks.values()
    ]
    return max(spans, default=0.0)


def all_infinite(doc: Document) -> bool:
    tracks = list(doc.motion.tracks.values())
    return bool(tracks) and all(track.iterations == "infinite" for track in tracks)


def frame_times(doc: Document, frames: int) -> list[float]:
    """Sample times for a filmstrip: ``T/frames`` apart when every track loops."""
    total = timeline(doc)
    if total <= 0:
        raise MotionError("the document has no animation to sample")
    if frames < 2 or frames > 10:
        raise MotionError(f"frames must be between 2 and 10, got {frames}")
    if all_infinite(doc):
        return [index * total / frames for index in range(frames)]
    return [index * total / (frames - 1) for index in range(frames)]


def progress_at(track: Track, t: float) -> float | None:
    """Map a time to keyframe progress 0..1, honouring delay, count, direction and fill."""
    duration = track.duration
    if duration <= 0:
        return None
    direction = track.direction
    count = track.iterations

    def directed(cycle: int, fraction: float) -> float:
        if direction == "reverse":
            return 1.0 - fraction
        if direction == "alternate":
            return fraction if cycle % 2 == 0 else 1.0 - fraction
        if direction == "alternate-reverse":
            return 1.0 - fraction if cycle % 2 == 0 else fraction
        return fraction

    local = t - track.delay
    if local < 0:
        return directed(0, 0.0) if track.fill in ("backwards", "both") else None
    iterations = local / duration
    if count != "infinite" and iterations >= int(count):
        if track.fill in ("forwards", "both"):
            return directed(math.ceil(int(count)) - 1, 1.0)
        return None
    cycle = math.floor(iterations)
    fraction = iterations - cycle
    return directed(cycle, fraction)


def sample_properties(track: Track, progress: float) -> dict[str, str]:
    """The animated property values at ``progress`` (easing applied per keyframe segment)."""
    stops: list[Keyframe] = sorted(track.keyframes, key=lambda stop: stop.offset)
    easing = resolve_easing(track.easing)
    names: set[str] = set()
    for stop in stops:
        names.update(stop.properties)

    def value_at(stop: Keyframe, prop: str) -> str | None:
        return stop.properties.get(prop)

    out: dict[str, str] = {}
    for prop in names:
        defined = [stop for stop in stops if value_at(stop, prop) is not None]
        if not defined:
            continue
        first, last = defined[0], defined[-1]
        if progress <= first.offset:
            out[prop] = value_at(first, prop) or ""
            continue
        if progress >= last.offset:
            out[prop] = value_at(last, prop) or ""
            continue
        for start, end in zip(defined, defined[1:], strict=False):
            if start.offset <= progress <= end.offset:
                span = end.offset - start.offset
                local = (progress - start.offset) / span if span > 0 else 1.0
                out[prop] = lerp_value(
                    value_at(start, prop) or "", value_at(end, prop) or "", easing(local)
                )
                break
    return out


# ---------------------------------------------------------------------------
# Transform origin
# ---------------------------------------------------------------------------


def _attr(element: BaseElement, name: str) -> str | None:
    value = element.get(name)
    return None if value is None else str(value)


def _local_tag(element: BaseElement) -> str:
    return str(getattr(element, "TAG", "")).rsplit("}", 1)[-1].lower()


def origin_of(element: BaseElement, track: Track) -> tuple[float, float] | None:
    """The point a transform track rotates/scales about.

    An explicit origin wins; ``"center"`` means the element's bounding-box centre. Text has no
    shaped bounding box, so its anchor point is used instead of a fabricated box.
    """
    if isinstance(track.origin, tuple):
        return track.origin
    if track.origin is None:
        return (0.0, 0.0)
    if _local_tag(element) in ("text", "tspan", "textpath", "flowroot"):
        x, y = _attr(element, "x"), _attr(element, "y")
        if x is not None and y is not None:
            return float(x), float(y)
        return None
    try:
        box: Any = element.bounding_box()
        centre: Any = box.center
        return float(centre[0]), float(centre[1])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Baking
# ---------------------------------------------------------------------------

_TRANSFORM_PROP = "transform"


def _apply_transform(
    element: BaseElement,
    value: str,
    track: Track,
    notes: list[str],
) -> None:
    svg = to_svg_transform(value)
    if svg is None:
        notes.append(
            f"frame: {track.name} has an unparseable transform {value!r}; "
            "the element keeps its base state"
        )
        return
    needs_origin = bool(re.search(r"rotate|scale|skew", value, re.IGNORECASE))
    if needs_origin and track.origin is not None:
        origin = origin_of(element, track)
        if origin is None:
            notes.append(
                f"frame: {track.name} needs an origin for its transform but none could be "
                "derived; the element keeps its base state"
            )
            return
        ox, oy = origin
        transform = (
            f"translate({_compact(ox)}, {_compact(oy)}) {svg} "
            f"translate({_compact(-ox)}, {_compact(-oy)})"
        )
    else:
        transform = svg
    # A CSS transform REPLACES the presentation attribute during an animation, and CSS
    # transform-origin/transform-box are layout-time hints resvg cannot resolve. Write the
    # sampled transform as the attribute and drop the CSS-only companions.
    for prop in (_TRANSFORM_PROP, "transform-origin", "transform-box"):
        element.style.pop(prop, None)
    element.set(_TRANSFORM_PROP, transform)


def _apply_value(
    element: BaseElement,
    prop: str,
    value: str,
    track: Track,
    notes: list[str],
) -> None:
    if prop == _TRANSFORM_PROP:
        _apply_transform(element, value, track, notes)
    else:
        element.style[prop] = value


def _apply_css(element: BaseElement, track: Track, progress: float, notes: list[str]) -> None:
    for prop, value in sample_properties(track, progress).items():
        _apply_value(element, prop, value, track, notes)


def _smil_timing(spec: dict[str, str], key: str, notes: list[str]) -> list[float] | None:
    """Parse a SMIL timing list, noting malformed values instead of crashing a frame."""
    raw = spec.get(key)
    if not raw:
        return None
    try:
        return parse_smil_numbers(raw, key)
    except MotionError as exc:
        notes.append(f"frame: ignored {key}: {exc}")
        return None


def _smil_position(
    count: int,
    progress: float,
    key_times: list[float] | None,
    *,
    discrete: bool,
) -> tuple[int, float]:
    """Index into ``count`` stops and the local fraction for ``progress``.

    ``key_times`` (when its length matches ``count``) maps time to stop position; discrete
    holds the stop chosen at the latest key time. Otherwise stops are evenly spaced.
    """
    t = max(0.0, min(1.0, progress))
    times = key_times if key_times is not None and len(key_times) == count else None
    if discrete:
        if times is not None:
            chosen = 0
            for index, moment in enumerate(times):
                if moment <= t + 1e-12:
                    chosen = index
                else:
                    break
            return chosen, 0.0
        return min(count - 1, max(0, int(math.floor(t * count)))), 0.0
    if times is not None:
        if t <= times[0]:
            return 0, 0.0
        if t >= times[-1]:
            return count - 1, 0.0
        for index in range(count - 1):
            start, end = times[index], times[index + 1]
            if start <= t <= end:
                span = end - start
                return index, (t - start) / span if span > 0 else 1.0
    if count <= 1:
        return 0, 0.0
    position = t * (count - 1)
    index = min(count - 2, int(math.floor(position)))
    return index, position - index


def _smil_stops(track: Track, transform_type: str | None = None) -> list[str]:
    """The stop list of a SMIL track: ``values`` split on ``;`` or the from/to pair."""
    spec = track.smil
    values = spec.get("values")
    if values:
        stops = [part.strip() for part in values.split(";")]
    elif transform_type is not None:
        stops = [
            f"{transform_type}({spec.get('from', '')})",
            f"{transform_type}({spec.get('to', '')})",
        ]
    else:
        stops = [spec.get("from", ""), spec.get("to", "")]
    return stops


def _smil_values(track: Track, progress: float, notes: list[str]) -> str:
    """One value from a SMIL ``from``/``to`` pair or ``values`` list."""
    stops = _smil_stops(track)
    if len(stops) == 1:
        return stops[0]
    calc_mode = (track.smil.get("calc_mode") or "linear").lower()
    key_times = None if calc_mode == "paced" else _smil_timing(track.smil, "key_times", notes)
    if calc_mode == "discrete":
        index, _ = _smil_position(len(stops), progress, key_times, discrete=True)
        return stops[index]
    index, local = _smil_position(len(stops), progress, key_times, discrete=False)
    if index >= len(stops) - 1:
        return stops[-1]
    return lerp_value(stops[index], stops[index + 1], local)


def _motion_fraction(track: Track, progress: float, notes: list[str]) -> float:
    """Path progress along an ``animateMotion`` path, honouring keyTimes/keyPoints/calcMode."""
    spec = track.smil
    calc_mode = (spec.get("calc_mode") or "paced").lower()
    if calc_mode == "paced":
        return max(0.0, min(1.0, progress))
    key_times = _smil_timing(spec, "key_times", notes)
    key_points = _smil_timing(spec, "key_points", notes)
    if key_points is None:
        if key_times is None:
            return max(0.0, min(1.0, progress))
        count = len(key_times)
        key_points = [index / (count - 1) for index in range(count)]
    elif key_times is None:
        count = len(key_points)
        key_times = [index / (count - 1) for index in range(count)]
    elif len(key_times) != len(key_points):
        notes.append(
            f"frame: {track.name} has {len(key_times)} key_times and "
            f"{len(key_points)} key_points; using even timing"
        )
        count = len(key_points)
        key_times = [index / (count - 1) for index in range(count)]
    if calc_mode == "discrete":
        index, _ = _smil_position(len(key_points), progress, key_times, discrete=True)
        return key_points[index]
    index, local = _smil_position(len(key_points), progress, key_times, discrete=False)
    if index >= len(key_points) - 1:
        return key_points[-1]
    return _lerp(key_points[index], key_points[index + 1], local)


def _apply_smil(element: BaseElement, track: Track, progress: float, notes: list[str]) -> None:
    kind = track.smil.get("kind", "animate")
    if kind == "animateMotion":
        path = track.smil.get("path") or ""
        if not path:
            notes.append(f"frame: {track.name} is an animateMotion with no path")
            return
        fraction = _motion_fraction(track, progress, notes)
        x, y, angle = path_point(path, fraction)
        existing = _attr(element, "transform") or ""
        motion = f"translate({_compact(x)}, {_compact(y)})"
        if track.smil.get("rotate") == "auto":
            motion = f"{motion} rotate({_compact(angle)})"
        for prop in (_TRANSFORM_PROP, "transform-origin", "transform-box"):
            element.style.pop(prop, None)
        element.set(_TRANSFORM_PROP, f"{existing} {motion}".strip())
        return
    if kind == "animateTransform":
        transform_type = track.smil.get("type", "translate")
        stops = _smil_stops(track, transform_type)
        if len(stops) == 1:
            _apply_transform(element, stops[0], track, notes)
            return
        calc_mode = (track.smil.get("calc_mode") or "linear").lower()
        key_times = None if calc_mode == "paced" else _smil_timing(track.smil, "key_times", notes)
        if calc_mode == "discrete":
            index, _ = _smil_position(len(stops), progress, key_times, discrete=True)
            _apply_transform(element, stops[index], track, notes)
            return
        index, local = _smil_position(len(stops), progress, key_times, discrete=False)
        if index >= len(stops) - 1:
            _apply_transform(element, stops[-1], track, notes)
            return
        _apply_transform(
            element,
            lerp_value(stops[index], stops[index + 1], local),
            track,
            notes,
        )
        return
    attribute = track.smil.get("attribute_name") or ""
    if not attribute:
        notes.append(f"frame: {track.name} has no attributeName")
        return
    if attribute == "d":
        notes.append(
            f"frame: {track.name} morphs a path's d attribute, which cannot be sampled; "
            "the element shows its base path"
        )
        return
    element.style[attribute] = _smil_values(track, progress, notes)


def _strip_materialized(root: Any) -> None:
    """A frame must not animate: drop the inline bindings and the generated SMIL children."""
    # Snapshot the walk: removing a child during ``iter()`` invalidates the iterator.
    for element in list(root.iter()):
        style = element.style
        for prop in [key for key in style if key.startswith("animation-")]:
            del style[prop]
        for child in [child for child in element if child.get(SMIL_MARKER_ATTR) == "1"]:
            element.remove(child)


def bake_tree(doc: Document, t: float) -> tuple[Any, list[str]]:
    """A copy of the document tree with every track baked at time ``t`` (plus notes).

    The copy keeps every id, so a caller can inspect or measure an animated node at that
    instant; :func:`bake` serialises it for a render.
    """
    root: Any = copy.deepcopy(doc.svg)
    notes: list[str] = []
    tokens = doc.theme_tokens()
    for raw_track in doc.motion.tracks.values():
        track = raw_track.resolved(tokens)
        progress = progress_at(track, t)
        if progress is None:
            continue
        element = root.getElementById(track.target)
        if element is None:
            notes.append(f"frame: {track.name} targets {track.target!r}, which is gone")
            continue
        if track.kind == "css":
            _apply_css(element, track, progress, notes)
        else:
            _apply_smil(element, track, progress, notes)
    _strip_materialized(root)
    root.attrib.pop(MOTION_STAMP_ATTR, None)
    return root, notes


def bake(doc: Document, t: float) -> tuple[str, list[str]]:
    """The animated document at time ``t`` as SVG source (the input to a frame render)."""
    root, notes = bake_tree(doc, t)
    return str(root.tostring().decode("utf-8")), notes


__all__ = [
    "all_infinite",
    "bake",
    "bake_tree",
    "cubic_bezier",
    "frame_times",
    "lerp_value",
    "origin_of",
    "parse_transform",
    "progress_at",
    "resolve_easing",
    "sample_properties",
    "timeline",
    "to_svg_transform",
]
