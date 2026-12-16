"""Motion ops: add, list and delete animation tracks on a document.

Every function resolves its targets, builds a validated :class:`~svg_mcp.model.motion.Track`,
registers it (re-adding a name replaces it) and materialises the document, so the result is
visible in ``outline``/``describe_node`` and in the next render immediately.
"""

from __future__ import annotations

from typing import Any, Literal

from ..model.document import Document
from ..model.errors import MotionError
from ..model.motion import (
    DIRECTIONS,
    FILL_MODES,
    SMIL_KINDS,
    Keyframe,
    Track,
    css_ident,
    kebab,
    materialize,
    normalise_offset,
    parse_duration,
    parse_smil_numbers,
)

OriginInput = Literal["center"] | list[float] | tuple[float, float] | None


def _origin(value: OriginInput) -> Literal["center"] | tuple[float, float] | None:
    if value is None or value == "center":
        return value
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return (float(value[0]), float(value[1]))
    raise MotionError(f"transform_origin {value!r} must be 'center', [x, y], or null")


def _keyframe(spec: dict[str, Any]) -> Keyframe:
    if not isinstance(spec, dict):
        raise MotionError(f"a keyframe must be an object with offset and properties, got {spec!r}")
    try:
        offset = spec["offset"]
        properties = spec["properties"]
    except KeyError as exc:
        raise MotionError(f"keyframe is missing {exc.args[0]!r}") from exc
    if not isinstance(properties, dict) or not properties:
        raise MotionError("keyframe 'properties' must be a non-empty object")
    normalised: dict[str, str] = {}
    for prop, value in properties.items():
        key = kebab(str(prop))
        if not key:
            raise MotionError(f"keyframe property name {prop!r} is empty")
        normalised[key] = str(value)
    return Keyframe(offset=normalise_offset(offset), properties=normalised)


def _iterations(value: int | str) -> int | Literal["infinite"]:
    if value == "infinite":
        return "infinite"
    number = int(value)
    if number < 1:
        raise MotionError(f"iterations must be at least 1, got {value!r}")
    return number


def _check_enum(value: str, allowed: tuple[str, ...], field_name: str) -> str:
    if value not in allowed:
        raise MotionError(f"{field_name} {value!r} is not one of {', '.join(allowed)}")
    return value


def _slug(element: Any, name: str | None) -> str:
    if name:
        return name
    label = getattr(element, "label", None)
    if label:
        return str(label)
    node_id = str(element.get_id())
    return node_id.rsplit("-", 1)[0] or node_id


def summarise(track: Track, doc: Document) -> dict[str, Any]:
    element = doc.svg.getElementById(track.target)
    label = getattr(element, "label", None) if element is not None else None
    return {
        "name": track.name,
        "target": track.target,
        "target_name": str(label) if label else None,
        "kind": track.kind,
        "duration": track.duration,
        "delay": track.delay,
        "iterations": track.iterations,
        "direction": track.direction,
        "fill": track.fill,
        "samplable": track.samplable,
        "keyframes": len(track.keyframes),
        "dash": track.dash,
    }


def add_animation(
    doc: Document,
    *,
    targets: str | list[str],
    keyframes: list[dict[str, Any]] | None = None,
    duration: str | float,
    easing: str = "ease",
    delay: float = 0.0,
    iterations: int | str = 1,
    direction: str = "normal",
    fill: str = "none",
    transform_origin: OriginInput = "center",
    stagger: float = 0.0,
    name: str | None = None,
    dash: Literal["auto"] | float | None = None,
) -> list[Track]:
    """Add one CSS track per target (replacing a track of the same name)."""
    handles = [targets] if isinstance(targets, str) else list(targets)
    if not handles:
        raise MotionError("add_animation needs at least one target")
    elements = [doc.resolve(handle) for handle in handles]
    frames = tuple(_keyframe(spec) for spec in (keyframes or []))
    if len(frames) < 2 and dash is None:
        raise MotionError(
            f"a CSS animation needs at least two keyframes, got {len(frames)}; "
            "pass from/to stops, or dash='auto' for a draw-on"
        )
    if dash is not None and any("stroke-dashoffset" in frame.properties for frame in frames):
        raise MotionError("dash='auto' sets stroke-dashoffset itself; remove it from the keyframes")
    _check_enum(direction, DIRECTIONS, "direction")
    _check_enum(fill, FILL_MODES, "fill")
    seconds = parse_duration(duration)
    origin = _origin(transform_origin)
    iteration_count = _iterations(iterations)

    created: list[Track] = []
    for index, element in enumerate(elements):
        base = _slug(element, name)
        ident = css_ident(base if len(elements) == 1 else f"{base}-{index + 1}")
        track = Track(
            name=ident,
            target=str(element.get_id()),
            keyframes=frames if dash is None else _draw_on_frames(frames),
            duration=seconds,
            easing=easing,
            delay=float(delay) + index * float(stagger),
            iterations=iteration_count,
            direction=direction,
            fill=fill,
            origin=origin,
            dash="auto" if dash == "auto" else (float(dash) if dash is not None else None),
        )
        created.append(doc.motion.add(track))
    materialize(doc)
    return created


def _draw_on_frames(frames: tuple[Keyframe, ...]) -> tuple[Keyframe, ...]:
    """Placeholder keyframes for a draw-on before the path length is known.

    ``materialize`` replaces the dashoffset endpoints with the measured length, so the stored
    offsets here only need to define the timing.
    """
    if frames:
        return frames
    return (Keyframe(0.0, {}), Keyframe(1.0, {}))


def add_smil_animation(
    doc: Document,
    *,
    target: str,
    kind: str,
    attribute_name: str | None = None,
    type: str | None = None,
    from_value: str | None = None,
    to_value: str | None = None,
    values: str | None = None,
    key_times: str | None = None,
    key_points: str | None = None,
    dur: str | float | None = None,
    repeat_count: int | str | None = None,
    begin: str | float | None = None,
    calc_mode: str | None = None,
    additive: str | None = None,
    accumulate: str | None = None,
    fill_mode: str | None = None,
    path: str | None = None,
    rotate: str | None = None,
    name: str | None = None,
    transform_origin: OriginInput = "center",
) -> Track:
    """Add one SMIL animation (``animate``, ``animateTransform`` or ``animateMotion``)."""
    _check_enum(kind, SMIL_KINDS, "kind")
    element = doc.resolve(target)
    if kind == "animateMotion" and not path:
        raise MotionError("animateMotion needs a 'path'")
    if kind == "animateTransform" and not type:
        raise MotionError("animateTransform needs a 'type' (translate, scale or rotate)")
    if kind == "animate" and not attribute_name:
        raise MotionError("animate needs an 'attribute_name'")
    if from_value is None and to_value is None and not values and kind != "animateMotion":
        raise MotionError("a SMIL animation needs from/to or values")
    effective_calc = (calc_mode or ("paced" if kind == "animateMotion" else "linear")).lower()
    if effective_calc not in ("linear", "discrete", "paced"):
        raise MotionError(
            f"calc_mode {calc_mode!r} is not supported; use linear, discrete or paced"
        )
    key_times_values = parse_smil_numbers(key_times, "key_times") if key_times else None
    if key_times_values is not None:
        if abs(key_times_values[0]) > 1e-9:
            raise MotionError(f"key_times must start at 0, got {key_times!r}")
        if effective_calc != "discrete" and abs(key_times_values[-1] - 1.0) > 1e-9:
            raise MotionError(
                f"key_times must end at 1 for {effective_calc} timing, got {key_times!r}"
            )
    key_points_values = parse_smil_numbers(key_points, "key_points") if key_points else None
    if key_points_values is not None and kind != "animateMotion":
        raise MotionError("key_points is only supported for animateMotion in this server")
    if kind == "animateMotion":
        if (
            key_points_values is not None
            and key_times_values is not None
            and len(key_points_values) != len(key_times_values)
        ):
            raise MotionError(
                "key_points and key_times must have the same number of values, "
                f"got {len(key_points_values)} and {len(key_times_values)}"
            )
    elif effective_calc != "paced" and key_times_values is not None:
        stop_count = len(values.split(";")) if values else 2
        if len(key_times_values) != stop_count:
            raise MotionError(
                f"key_times has {len(key_times_values)} values but the animation has "
                f"{stop_count} stops; they must match"
            )
    seconds = parse_duration(dur if dur is not None else 1)

    delay = 0.0
    if begin is not None:
        try:
            delay = parse_duration(begin) if str(begin).strip() not in ("0", "0s") else 0.0
        except MotionError:
            delay = 0.0  # event-driven begin: the browser handles it; frames start at 0
    iterations: int | Literal["infinite"] = 1
    if repeat_count is not None:
        iterations = (
            "infinite" if str(repeat_count) == "indefinite" else _iterations(int(repeat_count))
        )

    spec: dict[str, str] = {"kind": kind}
    for key, value in (
        ("attribute_name", attribute_name),
        ("type", type),
        ("from", from_value),
        ("to", to_value),
        ("values", values),
        ("key_times", key_times),
        ("key_points", key_points),
        ("dur", f"{seconds:g}s"),
        ("repeat_count", "indefinite" if iterations == "infinite" else str(iterations)),
        ("begin", None if begin is None else str(begin)),
        ("calc_mode", calc_mode),
        ("additive", additive),
        ("accumulate", accumulate),
        ("fill", fill_mode),
        ("path", path),
        ("rotate", rotate),
    ):
        if value is not None and value != "":
            spec[key] = str(value)

    track = Track(
        name=css_ident(_slug(element, name) + "-" + kind.lower()),
        target=str(element.get_id()),
        keyframes=(),
        duration=seconds,
        easing="linear" if (calc_mode or "linear") == "linear" else "ease",
        delay=delay,
        iterations=iterations,
        direction="normal",
        fill="forwards" if fill_mode == "freeze" else "none",
        origin=_origin(transform_origin),
        kind="smil",
        smil=spec,
    )
    doc.motion.add(track)
    materialize(doc)
    return track


def delete_animation(doc: Document, name: str) -> str:
    """Remove a track (the next materialisation drops its CSS, binding and SMIL elements)."""
    doc.motion.delete(name)
    materialize(doc)
    return name


def list_animations(doc: Document, *, target: str | None = None) -> dict[str, Any]:
    """List the document's tracks (optionally one target's), with samplability."""
    if target is not None:
        node_id = str(doc.resolve(target).get_id())
        tracks = doc.motion.for_target(node_id)
    else:
        tracks = list(doc.motion.tracks.values())
    return {
        "animations": [summarise(track, doc) for track in tracks],
        "timeline": _timeline(doc),
        "all_infinite": bool(tracks) and all(track.iterations == "infinite" for track in tracks),
    }


def _timeline(doc: Document) -> float:
    spans = [
        track.delay
        + track.duration * (1 if track.iterations == "infinite" else int(track.iterations))
        for track in doc.motion.tracks.values()
    ]
    return max(spans, default=0.0)


__all__ = [
    "add_animation",
    "add_smil_animation",
    "delete_animation",
    "list_animations",
    "summarise",
]
