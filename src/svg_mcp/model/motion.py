"""Motion model: CSS/SMIL animation tracks attached to document nodes.

The registry on the :class:`~svg_mcp.model.document.Document` is the single source of truth.
Three things are derived from it at serialise time, never from parsing our own CSS back:

* the ``@keyframes`` block in the document stylesheet;
* the per-node inline binding (``animation-name``/``-duration``/… in ``style=""``);
* the SMIL child elements on the target.

That is what lets the frame sampler evaluate the same data the browser plays, and what makes
``restyle``/``edit`` unable to strand an animation: the registry is re-materialised on every
``Document.to_svg()``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal

import lxml.etree as etree
import tinycss2

from ..theme.tokens import bare_tokens_allowed, resolve_token_value
from .errors import MotionError

if TYPE_CHECKING:
    from .document import Document

#: Round-trip stamp on the root: a JSON array of tracks (see :func:`restore`).
MOTION_STAMP_ATTR = "data-svgmcp-motion"
#: Marks SMIL children this module generated, so re-materialising replaces them.
SMIL_MARKER_ATTR = "data-svgmcp-smil"

SVG_NS = "http://www.w3.org/2000/svg"

#: Keyframe identifiers are prefixed so they can never collide with a theme's class rules.
IDENT_PREFIX = "m-"

DIRECTIONS = ("normal", "reverse", "alternate", "alternate-reverse")
FILL_MODES = ("none", "forwards", "backwards", "both")
SMIL_KINDS = ("animate", "animateTransform", "animateMotion")

_IDENT = re.compile(r"^[A-Za-z_-][A-Za-z0-9_-]*$")
_SLUG = re.compile(r"[^A-Za-z0-9_-]+")
_DURATION = re.compile(r"^\s*(-?\d*\.?\d+)\s*(ms|s)?\s*$", re.IGNORECASE)
_CSS_BAD = re.compile(r"[{}]|</style>", re.IGNORECASE)

#: Inline longhands, emitted for every track so the lists never cycle out of alignment.
_BINDING_ORDER = (
    "animation-name",
    "animation-duration",
    "animation-timing-function",
    "animation-delay",
    "animation-iteration-count",
    "animation-direction",
    "animation-fill-mode",
)


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------


def parse_duration(value: str | float | int) -> float:
    """Parse a CSS/SMIL duration ("2s", "500ms", 1.5) into seconds.

    A bare number is seconds. Anything unparsable is a :class:`MotionError` — silently
    treating it as zero would produce an animation that never runs.
    """
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        match = _DURATION.match(str(value))
        if match is None:
            raise MotionError(
                f"duration {value!r} is not a CSS duration; use a number of seconds "
                "or a string such as '1.5s' / '500ms'"
            )
        seconds = float(match.group(1))
        if (match.group(2) or "").lower() == "ms":
            seconds /= 1000.0
    if seconds <= 0:
        raise MotionError(f"duration must be positive, got {value!r}")
    return seconds


def kebab(prop: str) -> str:
    """``strokeDashoffset`` → ``stroke-dashoffset`` (idempotent for CSS spellings)."""
    return re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), prop.strip())


def parse_smil_numbers(value: str, field: str) -> list[float]:
    """Parse a semicolon-separated SMIL timing list (``keyTimes`` / ``keyPoints``).

    SMIL separates items with ``;``; commas and whitespace are accepted too so a value
    written either way round-trips. Each number must be in [0, 1] and the list must be
    non-decreasing; anything else is a :class:`MotionError` naming the field.
    """
    parts = [part for part in re.split(r"[;,\s]+", str(value).strip()) if part]
    if len(parts) < 2:
        raise MotionError(f"{field} must contain at least two numbers, got {value!r}")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        raise MotionError(f"{field} must contain only numbers, got {value!r}") from None
    if any(number < 0.0 or number > 1.0 for number in numbers):
        raise MotionError(f"{field} values must be between 0 and 1, got {value!r}")
    if any(later < earlier for earlier, later in zip(numbers, numbers[1:], strict=False)):
        raise MotionError(f"{field} must be non-decreasing, got {value!r}")
    return numbers


def css_ident(text: str, *, fallback: str = "anim") -> str:
    """A safe, prefixed CSS identifier for a track (``m-slide-in``).

    Prefixing keeps it out of the theme's namespace; sanitising keeps it a legal ident, so a
    name can never break the stylesheet it is written into.
    """
    slug = _SLUG.sub("-", str(text).strip()).strip("-").lower()
    if not slug:
        slug = fallback
    ident = slug if slug.startswith(IDENT_PREFIX) else f"{IDENT_PREFIX}{slug}"
    if not _IDENT.match(ident):  # only possible for exotic input; keep the contract
        raise MotionError(f"cannot derive a CSS identifier from {text!r}")
    return ident


def _num(value: float) -> str:
    """Compact number formatting: 0.9, 36.7, 100 (never 0.9000000000000001)."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text or "0"


def _sanitize(value: str) -> str:
    """Strip the characters that could break out of a ``<style>`` block or a rule body."""
    return _CSS_BAD.sub("", str(value))


# ---------------------------------------------------------------------------
# Track data
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Keyframe:
    """One stop of a CSS ``@keyframes`` rule (or one SMIL interpolation stop)."""

    offset: float
    properties: dict[str, str]

    def as_dict(self) -> dict[str, Any]:
        return {"offset": self.offset, "properties": dict(self.properties)}


Origin = Literal["center"] | tuple[float, float] | None


@dataclass(frozen=True, slots=True)
class Track:
    """One animation: the same object drives emission, sampling and the round-trip stamp."""

    name: str
    target: str
    keyframes: tuple[Keyframe, ...]
    duration: float
    easing: str = "ease"
    delay: float = 0.0
    iterations: int | Literal["infinite"] = 1
    direction: str = "normal"
    fill: str = "none"
    origin: Origin = "center"
    kind: Literal["css", "smil"] = "css"
    smil: dict[str, str] = field(default_factory=dict)
    #: ``"auto"`` recomputes the stroke length on every serialise; a number pins it.
    dash: float | Literal["auto"] | None = None

    def __post_init__(self) -> None:
        if self.direction not in DIRECTIONS:
            raise MotionError(f"direction {self.direction!r} is not one of {', '.join(DIRECTIONS)}")
        if self.fill not in FILL_MODES:
            raise MotionError(f"fill {self.fill!r} is not one of {', '.join(FILL_MODES)}")
        if self.kind not in ("css", "smil"):
            raise MotionError(f"kind {self.kind!r} is not 'css' or 'smil'")
        if self.iterations != "infinite" and int(self.iterations) < 1:
            raise MotionError(f"iterations must be at least 1, got {self.iterations!r}")
        if self.duration <= 0:
            raise MotionError(f"duration must be positive, got {self.duration!r}")

    # -- queries ---------------------------------------------------------

    @property
    def loops(self) -> bool:
        """True when the animation repeats (infinite, or more than one iteration)."""
        return self.iterations == "infinite" or (
            isinstance(self.iterations, int) and self.iterations > 1
        )

    @property
    def samplable(self) -> bool:
        """False for what a frozen frame cannot show: a ``d`` morph."""
        if self.kind != "smil":
            return True
        return not (self.smil.get("kind") == "animate" and self.smil.get("attribute_name") == "d")

    def is_transform_track(self) -> bool:
        if self.kind == "css":
            return any("transform" in frame.properties for frame in self.keyframes)
        return self.smil.get("kind") == "animateTransform" or (
            self.smil.get("kind") == "animateMotion"
        )

    def resolved(self, tokens: Mapping[str, str]) -> Track:
        """A copy with theme tokens substituted in keyframe/SMIL values (registry stays intact)."""
        if not tokens:
            return self
        if self.kind == "css":
            frames = tuple(
                Keyframe(
                    frame.offset,
                    {
                        key: resolve_token_value(
                            value,
                            tokens,
                            field=f"{self.name}.{key}",
                            allow_bare=bare_tokens_allowed(key),
                        )
                        for key, value in frame.properties.items()
                    },
                )
                for frame in self.keyframes
            )
            return replace(self, keyframes=frames)
        spec = dict(self.smil)
        attribute = spec.get("attribute_name", "")
        allow_bare = bare_tokens_allowed(attribute) if attribute else True
        for key in ("from", "to"):
            if key in spec:
                spec[key] = resolve_token_value(
                    spec[key],
                    tokens,
                    field=f"{self.name}.{key}",
                    allow_bare=allow_bare,
                )
        if "values" in spec:
            spec["values"] = ";".join(
                resolve_token_value(
                    part, tokens, field=f"{self.name}.values", allow_bare=allow_bare
                )
                for part in spec["values"].split(";")
            )
        return replace(self, smil=spec)

    # -- (de)serialisation ------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target": self.target,
            "keyframes": [frame.as_dict() for frame in self.keyframes],
            "duration": self.duration,
            "easing": self.easing,
            "delay": self.delay,
            "iterations": self.iterations,
            "direction": self.direction,
            "fill": self.fill,
            "origin": list(self.origin) if isinstance(self.origin, tuple) else self.origin,
            "kind": self.kind,
            "smil": dict(self.smil),
            "dash": self.dash,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Track:
        """Rebuild a track from the round-trip stamp, validating every field."""
        try:
            name = str(data["name"])
            target = str(data["target"])
            keyframes = tuple(
                Keyframe(
                    offset=normalise_offset(frame["offset"]),
                    properties={kebab(k): str(v) for k, v in dict(frame["properties"]).items()},
                )
                for frame in data["keyframes"]
            )
            kind = str(data.get("kind", "css"))
            if kind not in ("css", "smil"):
                raise MotionError(f"kind {kind!r} is not 'css' or 'smil'")
            iterations = data.get("iterations", 1)
            if iterations != "infinite":
                iterations = int(iterations)
                if iterations < 1:
                    raise MotionError(f"iterations must be >= 1, got {iterations}")
            origin_raw = data.get("origin", "center")
            origin: Origin
            if isinstance(origin_raw, (list, tuple)) and len(origin_raw) == 2:
                origin = (float(origin_raw[0]), float(origin_raw[1]))
            elif origin_raw in (None, "center"):
                origin = "center" if origin_raw == "center" else None
            else:
                raise MotionError(f"origin {origin_raw!r} must be 'center', [x, y] or null")
            return cls(
                name=css_ident(name),
                target=target,
                keyframes=keyframes,
                duration=parse_duration(data.get("duration", 1)),
                easing=str(data.get("easing", "ease")),
                delay=float(data.get("delay", 0)),
                iterations=iterations,
                direction=_enum(str(data.get("direction", "normal")), DIRECTIONS, "direction"),
                fill=_enum(str(data.get("fill", "none")), FILL_MODES, "fill"),
                origin=origin,
                kind=kind,  # type: ignore[arg-type]
                smil={str(k): str(v) for k, v in dict(data.get("smil") or {}).items()},
                dash=data.get("dash"),
            )
        except MotionError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise MotionError(f"malformed motion track in the document stamp: {exc}") from exc


def _enum(value: str, allowed: tuple[str, ...], field_name: str) -> str:
    if value not in allowed:
        raise MotionError(f"{field_name} {value!r} is not one of {', '.join(allowed)}")
    return value


def normalise_offset(value: float | int | str) -> float:
    """Normalise a keyframe offset to 0..1: ``"from"``/``"to"``, 0..1, or 0..100 %."""
    if value == "from":
        return 0.0
    if value == "to":
        return 1.0
    number = float(value)
    if number < 0:
        raise MotionError(f"keyframe offset {number} is negative")
    # Match CSS: values in (0, 1] are fractions, anything larger is a percentage.
    if 1 < number <= 100:
        number /= 100.0
    if number > 1:
        raise MotionError(f"keyframe offset {value!r} is above 100 %")
    return number


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class MotionRegistry:
    """The document's tracks, keyed by their CSS identifier (insertion order is preserved)."""

    def __init__(self) -> None:
        self.tracks: dict[str, Track] = {}

    def __len__(self) -> int:
        return len(self.tracks)

    def __contains__(self, name: object) -> bool:
        return name in self.tracks

    def get(self, name: str) -> Track | None:
        return self.tracks.get(name)

    def add(self, track: Track, *, replace_existing: bool = True) -> Track:
        """Register a track; re-adding a name replaces it (iteration, not accumulation)."""
        if track.name in self.tracks and not replace_existing:
            raise MotionError(f"a track named {track.name!r} already exists")
        self.tracks[track.name] = track
        return track

    def update(self, track: Track) -> Track:
        self.tracks[track.name] = track
        return track

    def delete(self, name: str) -> Track:
        try:
            return self.tracks.pop(name)
        except KeyError:
            raise MotionError(f"no track named {name!r}") from None

    def for_target(self, node_id: str) -> list[Track]:
        return [track for track in self.tracks.values() if track.target == node_id]

    # -- emission ---------------------------------------------------------

    def css(self, tokens: Mapping[str, str] | None = None) -> str:
        """The full ``@keyframes`` block (empty when there are no CSS tracks)."""
        blocks: list[str] = []
        for track in self.tracks.values():
            if track.kind != "css":
                continue
            source = track.resolved(tokens) if tokens else track
            stops = " ".join(
                f"{_num(frame.offset * 100)}%{{"
                + ";".join(f"{kebab(k)}:{_sanitize(v)}" for k, v in frame.properties.items())
                + "}"
                for frame in source.keyframes
            )
            blocks.append(f"@keyframes {track.name}{{{stops}}}")
        return "\n".join(blocks)

    def bindings(self) -> dict[str, dict[str, str]]:
        """Map target id → the inline ``animation-*`` longhands for its CSS tracks."""
        grouped: dict[str, list[Track]] = {}
        for track in self.tracks.values():
            if track.kind == "css":
                grouped.setdefault(track.target, []).append(track)
        result: dict[str, dict[str, str]] = {}
        for target, tracks in grouped.items():
            result[target] = {
                "animation-name": ",".join(track.name for track in tracks),
                "animation-duration": ",".join(f"{_num(track.duration)}s" for track in tracks),
                "animation-timing-function": ",".join(_sanitize(track.easing) for track in tracks),
                "animation-delay": ",".join(f"{_num(track.delay)}s" for track in tracks),
                "animation-iteration-count": ",".join(
                    "infinite" if track.iterations == "infinite" else str(track.iterations)
                    for track in tracks
                ),
                "animation-direction": ",".join(track.direction for track in tracks),
                "animation-fill-mode": ",".join(track.fill for track in tracks),
            }
        return result

    # -- the round-trip stamp ---------------------------------------------

    def to_json(self) -> str:
        return json.dumps(
            [track.as_dict() for track in self.tracks.values()], separators=(",", ":")
        )

    def restore(
        self,
        payload: str,
        *,
        exists: Callable[[str], bool],
        notes: list[str],
    ) -> None:
        """Load the stamp, dropping tracks whose target no longer exists."""
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise MotionError(f"document motion stamp is not valid JSON: {exc}") from exc
        if not isinstance(data, list):
            raise MotionError("document motion stamp must be a JSON array of tracks")
        for item in data:
            if not isinstance(item, dict):
                notes.append("motion: ignored a non-object entry in the document stamp")
                continue
            track = Track.from_dict(item)
            if not exists(track.target):
                notes.append(
                    f"motion: dropped track {track.name!r} — its target {track.target!r} "
                    "is not in the document"
                )
                continue
            self.add(track)


# ---------------------------------------------------------------------------
# Materialisation
# ---------------------------------------------------------------------------

_SMIL_ATTRS = {
    "attribute_name": "attributeName",
    "type": "type",
    "from": "from",
    "to": "to",
    "values": "values",
    "key_times": "keyTimes",
    "key_points": "keyPoints",
    "dur": "dur",
    "repeat_count": "repeatCount",
    "begin": "begin",
    "calc_mode": "calcMode",
    "additive": "additive",
    "accumulate": "accumulate",
    "fill": "fill",
    "path": "path",
    "rotate": "rotate",
}


def smil_elements(track: Track) -> list[tuple[str, dict[str, str]]]:
    """The SMIL child elements a track emits: ``[(tag, attributes), …]``."""
    spec = track.smil
    kind = spec.get("kind", "animate")
    if kind not in SMIL_KINDS:
        raise MotionError(f"SMIL kind {kind!r} is not one of {', '.join(SMIL_KINDS)}")
    attrs: dict[str, str] = {}
    for key, name in _SMIL_ATTRS.items():
        value = spec.get(key)
        if value is None or value == "":
            continue
        attrs[name] = str(value)
    if kind == "animateTransform":
        attrs["attributeName"] = "transform"
        attrs.setdefault("attributeType", "XML")
    # dur/begin/repeatCount live on the track for timing; mirror them onto the element.
    attrs.setdefault("dur", f"{_num(track.duration)}s")
    if track.delay:
        attrs.setdefault("begin", f"{_num(track.delay)}s")
    if track.iterations == "infinite":
        attrs.setdefault("repeatCount", "indefinite")
    elif track.iterations != 1:
        attrs.setdefault("repeatCount", str(track.iterations))
    if track.fill in ("forwards", "both"):
        attrs.setdefault("fill", "freeze")
    return [(kind, attrs)]


def _clear_materialized(doc: Document) -> None:
    """Remove what a previous materialisation wrote (bindings and generated SMIL children)."""
    # Snapshot the walk: removing a child during ``iter()`` invalidates the iterator and
    # silently skips the next element.
    for element in list(doc.svg.iter()):
        style = element.style
        names = [part.strip() for part in str(style.get("animation-name", "")).split(",")]
        # Only OUR bindings are ours to remove (the ``m-`` namespace); a foreign document's
        # inline animation must survive an export.
        if names and names != [""] and all(name.startswith(IDENT_PREFIX) for name in names):
            for prop in [prop for prop in style if prop.startswith("animation-")]:
                del style[prop]
        marked = [child for child in element if child.get(SMIL_MARKER_ATTR) == "1"]
        for child in marked:
            element.remove(child)


def _with_dash(track: Track, length: float) -> Track:
    """The track's keyframes with a draw-on ``stroke-dashoffset`` from ``length`` to 0."""
    frames = list(track.keyframes)
    if not frames:
        frames = [Keyframe(0.0, {}), Keyframe(1.0, {})]
    if not any(frame.offset <= 0.0 for frame in frames):
        frames.insert(0, Keyframe(0.0, {}))
    if not any(frame.offset >= 1.0 for frame in frames):
        frames.append(Keyframe(1.0, {}))
    out: list[Keyframe] = []
    for frame in frames:
        props = dict(frame.properties)
        if frame.offset <= 0.0:
            props["stroke-dashoffset"] = _num(length)
            props.setdefault("stroke-dasharray", f"{_num(length)} {_num(length)}")
        elif frame.offset >= 1.0:
            props["stroke-dashoffset"] = "0"
            props.setdefault("stroke-dasharray", f"{_num(length)} {_num(length)}")
        out.append(Keyframe(frame.offset, props))
    return replace(track, keyframes=tuple(out))


def materialize(doc: Document) -> None:
    """Write the registry into the document: bindings, SMIL children and the stylesheet block.

    Idempotent. Called from ``Document.to_svg()`` so no edit or restyle can strand a track, and
    so preview and export always see the same animation.
    """
    from ..ops.paths import path_length  # local: ops → model would be a cycle at import time

    _clear_materialized(doc)

    # Resolve dash lengths first: they change the keyframes that the CSS block is built from.
    for track in list(doc.motion.tracks.values()):
        if track.dash is None:
            continue
        element = doc.svg.getElementById(track.target)
        if element is None:
            continue
        length = track.dash if isinstance(track.dash, (int, float)) else None
        if length is None:
            try:
                length = path_length(element)
            except MotionError as exc:
                doc.import_notes.append(f"motion: {track.name}: {exc}")
                continue
        doc.motion.update(_with_dash(track, float(length)))

    for target, props in doc.motion.bindings().items():
        element = doc.svg.getElementById(target)
        if element is None:
            continue
        for prop, value in props.items():
            element.style[prop] = value

    for track in doc.motion.tracks.values():
        if track.kind != "smil":
            continue
        element = doc.svg.getElementById(track.target)
        if element is None:
            continue
        for tag, attrs in smil_elements(track):
            child = etree.SubElement(element, f"{{{SVG_NS}}}{tag}")
            for key, value in attrs.items():
                child.set(key, value)
            child.set(SMIL_MARKER_ATTR, "1")

    doc.sync_stylesheet()
    sync_stamp(doc)


def restore(doc: Document) -> None:
    """Restore the registry from the document stamp and drop the stamp's CSS from the sheet.

    The stylesheet carries our ``@keyframes`` block as ordinary CSS; restoring re-emits it, so
    the imported copy is stripped first (otherwise an export → import → export cycle would
    stack identical blocks).
    """
    payload = doc.svg.get(MOTION_STAMP_ATTR)
    doc.imported_css = strip_motion_css(doc.imported_css)
    if not payload:
        doc.svg.attrib.pop(MOTION_STAMP_ATTR, None)
        return
    doc.motion.restore(
        payload,
        exists=lambda node_id: doc.svg.getElementById(node_id) is not None,
        notes=doc.import_notes,
    )


def sync_stamp(doc: Document) -> None:
    """Mirror the registry onto the root attribute (or remove it when empty)."""
    if len(doc.motion):
        doc.svg.set(MOTION_STAMP_ATTR, doc.motion.to_json())
    else:
        doc.svg.attrib.pop(MOTION_STAMP_ATTR, None)


def strip_motion_css(css: str) -> str:
    """Remove our own ``@keyframes m-*`` rules from a stylesheet, keeping everything else."""
    if not css or "@keyframes" not in css:
        return css
    rules = tinycss2.parse_stylesheet(css, skip_comments=False, skip_whitespace=False)
    kept: list[Any] = []
    for rule in rules:
        if rule.type == "at-rule" and rule.lower_at_keyword == "keyframes":
            ident = next(
                (token.value for token in rule.prelude if token.type == "ident"),
                "",
            )
            if str(ident).startswith(IDENT_PREFIX):
                continue
        kept.append(rule)
    return str(tinycss2.serialize(kept)).strip()


__all__ = [
    "DIRECTIONS",
    "FILL_MODES",
    "MOTION_STAMP_ATTR",
    "SMIL_KINDS",
    "SMIL_MARKER_ATTR",
    "Keyframe",
    "MotionRegistry",
    "Track",
    "css_ident",
    "kebab",
    "materialize",
    "normalise_offset",
    "parse_duration",
    "restore",
    "smil_elements",
    "strip_motion_css",
    "sync_stamp",
]
