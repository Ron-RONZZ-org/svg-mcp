"""Interactive SVG figure tools: numbered hotspots, nested hover-persistent bubbles, tours.

These tools implement the ``{{#interactive-svg:}}`` contract used by the InteractiveSvg
extension so a model never has to hand-build the group nesting, CSS hover rules, hit bridges or
tour keyframes:

- a hotspot group is labelled ``hotspot-<key>`` and holds a numbered disc, a ring, an optional
  pulse and an invisible hit bridge;
- a bubble group is labelled ``bubble-<key>`` and nested INSIDE its hotspot, so the pointer
  moving from marker to popup stays inside the hotspot's mouseenter region; the document
  stylesheet gets the matching ``:hover`` / ``:focus-within`` / active-key rules;
- a bubble may carry a diagram slot, which only accepts an allowed-origin ``<image href>``
  (same-origin wiki File: reference or an allowlisted URL) — never inlined paths/base64;
- a tour adds staggered opacity keyframes named ``m-tour-bubble-<key>`` so the extension stops
  them in inline mode while the raw SVG still plays the tour.
"""

from __future__ import annotations

import json
import math
from typing import Any, Literal

import inkex

from ..config import get_settings
from ..model.document import Document
from ..model.errors import InvalidArgument, NodeNotFound
from ..query import get_bbox
from ..typeset import FontNotFound, measure_text
from ..urlpolicy import UrlPolicy, classify_content_uri, policy_from_settings
from .construct import add_circle, add_image, add_rect, add_text, create_group
from .motion import add_animation

FONT = "Liberation Serif, Times New Roman, Times, serif"
INK = "#f4f9fd"
CANVAS = "#0f2230"
HOTSPOT_ATTR = "data-svgmcp-hotspot"
BUBBLE_ATTR = "data-svgmcp-bubble"
Side = Literal["auto", "E", "W", "S", "N"]

_DEFAULT_HIT_PAD = 13.0


def _ref_dict(element: Any) -> dict[str, str | None]:
    return {
        "id": str(element.get_id()),
        "tag": str(element.TAG),
        "name": getattr(element, "label", None),
    }


def _policy(allowlist: list[str] | None = None) -> UrlPolicy:
    return policy_from_settings(get_settings(), allowlist=allowlist)


def _require_remote_href(href: str, policy: UrlPolicy) -> None:
    kind, reason = classify_content_uri(href, policy)
    if kind != "remote":
        detail = f" ({reason})" if reason else ""
        raise InvalidArgument(
            "diagram/embed href must be a same-origin or allowlisted URL "
            f"(an allowed-origin <image href>), got {href!r}{detail}"
        )


def _wrap(text: str, *, max_width: float, size: float) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]

    def width(text: str) -> float:
        try:
            return measure_text(text, font_family="Liberation Serif", font_size=size)[0]
        except FontNotFound:
            return len(text) * size * 0.5

    for word in words[1:]:
        candidate = f"{current} {word}"
        if width(candidate) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _hotspot_geometry(doc: Document, hotspot_id: str) -> tuple[float, float, float]:
    element = doc.svg.getElementById(hotspot_id)
    if element is None:
        raise NodeNotFound(f"hotspot {hotspot_id!r} not found")
    raw = element.get(HOTSPOT_ATTR)
    if raw:
        try:
            meta = json.loads(raw)
            return float(meta["x"]), float(meta["y"]), float(meta.get("ring_radius", 31.0))
        except (KeyError, TypeError, ValueError):
            pass
    box = get_bbox(doc, hotspot_id)
    if not box:
        raise InvalidArgument(f"hotspot {hotspot_id!r} has no geometry")
    return (
        float(box["x"]) + float(box["width"]) / 2.0,
        float(box["y"]) + float(box["height"]) / 2.0,
        min(float(box["width"]), float(box["height"])) / 2.0,
    )


def _place_bubble(
    doc: Document,
    *,
    cx: float,
    cy: float,
    ring: float,
    width: float,
    height: float,
    side: str,
    x: float | None,
    y: float | None,
    margin: float,
) -> tuple[float, float]:
    if x is not None and y is not None:
        return float(x), float(y)
    canvas = doc.viewbox() or (0.0, 0.0, 1000.0, 1000.0)
    min_x, min_y, cw, ch = canvas

    def candidates(name: str) -> tuple[float, float]:
        if name == "E":
            return cx + ring, cy - height / 2.0
        if name == "W":
            return cx - ring - width, cy - height / 2.0
        if name == "S":
            return cx - width / 2.0, cy + ring
        return cx - width / 2.0, cy - ring - height  # N

    def fits(px: float, py: float) -> bool:
        return (
            px >= min_x + margin
            and py >= min_y + margin
            and px + width <= min_x + cw - margin
            and py + height <= min_y + ch - margin
        )

    if side != "auto":
        return candidates(side)
    order = ("E", "W", "S", "N")
    fitting = [candidates(name) for name in order if fits(*candidates(name))]
    if fitting:
        return fitting[0]

    # fall back to the side with the smallest total overflow
    def overflow(name: str) -> float:
        px, py = candidates(name)
        return (
            max(0.0, min_x + margin - px)
            + max(0.0, px + width - (min_x + cw - margin))
            + max(0.0, min_y + margin - py)
            + max(0.0, py + height - (min_y + ch - margin))
        )

    return candidates(min(order, key=overflow))


def add_hotspot(
    doc: Document,
    *,
    key: str,
    x: float,
    y: float,
    number: str | int,
    disc_radius: float = 22.0,
    ring_radius: float = 31.0,
    hit_radius: float | None = None,
    color: str = INK,
    fill: str = CANVAS,
    number_size: float = 36.0,
    pulse: bool = True,
    pulse_duration: float = 1.8,
    pulse_delay: float = 0.0,
    parent: str | None = None,
) -> dict[str, Any]:
    """Create a numbered ``hotspot-<key>`` marker group."""
    slug = str(key).strip()
    if not slug or any(ch in slug for ch in ' "<>&\\'):
        raise InvalidArgument(f"hotspot key {key!r} must be a non-empty slug")
    label = f"hotspot-{slug}"
    existing = None
    for element in doc.svg.iter():
        if getattr(element, "label", None) == label:
            existing = element
            break
    if existing is not None:
        raise InvalidArgument(f"a group labelled {label!r} already exists")
    group = create_group(doc, name=label, parent=parent)
    gid = group.id
    hit = add_circle(
        doc,
        cx=x,
        cy=y,
        r=hit_radius if hit_radius is not None else ring_radius + _DEFAULT_HIT_PAD,
        parent=gid,
        name=f"hs-{slug}-hit",
        style={"fill": fill, "opacity": "0", "stroke": "none"},
        themed=False,
    )
    disc = add_circle(
        doc,
        cx=x,
        cy=y,
        r=disc_radius,
        parent=gid,
        name=f"hs-{slug}-disc",
        style={"fill": fill, "stroke": color, "stroke-width": "3"},
        themed=False,
    )
    number_node = add_text(
        doc,
        x=x,
        y=y,
        content=str(number),
        parent=gid,
        name=f"hs-{slug}-num",
        style={
            "font-family": FONT,
            "font-size": f"{number_size:g}px",
            "font-weight": "bold",
            "fill": color,
            "text-anchor": "middle",
            "dominant-baseline": "central",
        },
        themed=False,
    )
    ring = add_circle(
        doc,
        cx=x,
        cy=y,
        r=ring_radius,
        parent=gid,
        name=f"hs-{slug}-ring",
        style={"fill": "none", "stroke": color, "stroke-width": "3", "opacity": "0.35"},
        themed=False,
    )
    element = doc.resolve(gid)
    element.set(
        HOTSPOT_ATTR,
        json.dumps(
            {
                "key": slug,
                "x": x,
                "y": y,
                "disc_radius": disc_radius,
                "ring_radius": ring_radius,
                "number": str(number),
            },
            separators=(",", ":"),
        ),
    )
    if pulse:
        add_animation(
            doc,
            targets=str(ring.id),
            keyframes=[
                {"offset": 0.0, "properties": {"opacity": "0.15"}},
                {"offset": 1.0, "properties": {"opacity": "0.9"}},
            ],
            duration=pulse_duration,
            easing="ease-in-out",
            delay=pulse_delay,
            iterations="infinite",
            direction="alternate",
            fill="none",
            name=f"pulse-ring-{slug}",
        )
    else:
        from ..model.motion import materialize

        materialize(doc)
    return {
        "id": gid,
        "tag": group.tag,
        "name": label,
        "key": slug,
        "children": {
            "hit": str(hit.id),
            "disc": str(disc.id),
            "number": str(number_node.id),
            "ring": str(ring.id),
        },
    }


def add_bubble(
    doc: Document,
    *,
    hotspot: str,
    title: str,
    bullets: list[str] | None = None,
    key: str | None = None,
    width: float | None = None,
    font_size: float = 25.0,
    title_size: float = 36.0,
    padding: float = 26.0,
    line_height: float | None = None,
    bullet_gap: float | None = None,
    color: str = INK,
    fill: str = CANVAS,
    opacity: float = 0.96,
    stroke_width: float = 2.0,
    side: Side = "auto",
    x: float | None = None,
    y: float | None = None,
    margin: float = 16.0,
    diagram: dict[str, Any] | None = None,
    allowlist: list[str] | None = None,
) -> dict[str, Any]:
    """Create a hover-persistent ``bubble-<key>`` nested inside a hotspot, with optional diagram."""
    raw_hotspot = str(hotspot).strip()
    try:
        hs_el = doc.resolve(raw_hotspot)
    except NodeNotFound:
        try:
            hs_el = doc.resolve(f"hotspot-{raw_hotspot}")
        except NodeNotFound as exc:
            raise InvalidArgument(f"hotspot {hotspot!r} not found") from exc
    hs_id = str(hs_el.get_id())
    hs_label = str(getattr(hs_el, "label", "") or "")
    derived = hs_label[len("hotspot-") :] if hs_label.startswith("hotspot-") else None
    slug = str(key or derived or "").strip()
    if not slug or any(ch in slug for ch in ' "<>&\\'):
        raise InvalidArgument("bubble needs a valid key (or a hotspot-<key> label)")
    bubble_label = f"bubble-{slug}"
    for element in doc.svg.iter():
        if getattr(element, "label", None) == bubble_label:
            raise InvalidArgument(f"a group labelled {bubble_label!r} already exists")

    bullets = [str(item) for item in (bullets or [])]
    card_width = float(width) if width is not None else 500.0
    line_h = float(line_height) if line_height is not None else round(font_size * 1.24, 2)
    gap = float(bullet_gap) if bullet_gap is not None else round(font_size * 0.28, 2)
    bullet_x = padding + 2.0
    text_x = padding + 22.0
    max_text_width = max(40.0, card_width - text_x - 24.0)
    title_baseline = title_size + 8.0
    first_body = title_baseline + round(font_size * 1.68, 2)

    wrapped: list[list[str]] = [
        _wrap(item, max_width=max_text_width, size=font_size) for item in bullets
    ]
    last_baseline = title_baseline + 18.0
    cursor = first_body
    for lines in wrapped:
        if not lines:
            continue
        last_baseline = cursor + (len(lines) - 1) * line_h
        cursor += len(lines) * line_h + gap

    diagram_meta: dict[str, Any] | None = None
    card_height = last_baseline + 22.0
    if diagram is not None:
        if not isinstance(diagram, dict):
            raise InvalidArgument("diagram must be an object with href and height")
        href = str(diagram.get("href") or "").strip()
        if not href:
            raise InvalidArgument("diagram.href is required (allowed-origin <image href>)")
        _require_remote_href(href, _policy(allowlist))
        try:
            dh = float(diagram["height"])
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidArgument("diagram.height is required (number, user units)") from exc
        default_dw = card_width - 2 * padding
        dw = float(diagram.get("width", default_dw if default_dw > 0 else card_width))
        gap_above = float(diagram.get("gap", 8.0))
        dy = last_baseline + 12.0 + gap_above
        dx = (card_width - dw) / 2.0
        frame = bool(diagram.get("frame", True))
        diagram_meta = {
            "href": href,
            "x": dx,
            "y": dy,
            "width": dw,
            "height": dh,
            "frame": frame,
        }
        card_height = dy + dh + 20.0
    card_height = float(math.ceil(card_height))

    cx, cy, ring = _hotspot_geometry(doc, hs_id)
    bx, by = _place_bubble(
        doc,
        cx=cx,
        cy=cy,
        ring=ring,
        width=card_width,
        height=card_height,
        side=side,
        x=x,
        y=y,
        margin=margin,
    )
    group = create_group(doc, name=bubble_label, parent=hs_id)
    gid = group.id
    # hidden by default; hover/focus CSS reveals it (and the extension's active rule does too)
    el = doc.resolve(gid)
    el.style = inkex.Style({"opacity": "0.0"})
    el.set(
        BUBBLE_ATTR,
        json.dumps(
            {
                "key": slug,
                "hotspot": hs_id,
                "x": bx,
                "y": by,
                "width": card_width,
                "height": card_height,
            },
            separators=(",", ":"),
        ),
    )
    add_rect(
        doc,
        x=bx,
        y=by,
        width=card_width,
        height=card_height,
        rx=12,
        parent=gid,
        name=f"{slug}-card",
        style={
            "fill": fill,
            "opacity": f"{opacity:g}",
            "stroke": color,
            "stroke-width": f"{stroke_width:g}",
        },
        themed=False,
    )
    add_text(
        doc,
        x=bx + padding,
        y=by + title_baseline,
        content=title,
        parent=gid,
        name=f"{slug}-title",
        style={
            "font-family": FONT,
            "font-size": f"{title_size:g}px",
            "font-weight": "bold",
            "fill": color,
        },
        themed=False,
    )
    body_ids: list[str] = []
    cursor = first_body
    for bullet_index, lines in enumerate(wrapped):
        if not lines:
            continue
        dot = add_circle(
            doc,
            cx=bx + bullet_x,
            cy=by + cursor - 8.5 * (font_size / 25.0),
            r=4.2 * (font_size / 25.0),
            parent=gid,
            name=f"{slug}-dot{bullet_index + 1}",
            style={"fill": color, "stroke": "none"},
            themed=False,
        )
        body_ids.append(str(dot.id))
        for line_index, line in enumerate(lines):
            node = add_text(
                doc,
                x=bx + text_x,
                y=by + cursor + line_index * line_h,
                content=line,
                parent=gid,
                name=f"{slug}-b{bullet_index + 1}-{line_index + 1}",
                style={"font-family": FONT, "font-size": f"{font_size:g}px", "fill": color},
                themed=False,
            )
            body_ids.append(str(node.id))
        cursor += len(lines) * line_h + gap
    if diagram_meta is not None:
        assert diagram is not None
        img = add_image(
            doc,
            x=bx + diagram_meta["x"],
            y=by + diagram_meta["y"],
            width=diagram_meta["width"],
            height=diagram_meta["height"],
            href=diagram_meta["href"],
            preserve_aspect_ratio=str(diagram.get("preserve_aspect_ratio", "xMidYMid meet")),
            parent=gid,
            name=f"{slug}-diagram",
            themed=False,
        )
        if diagram_meta["frame"]:
            add_rect(
                doc,
                x=bx + diagram_meta["x"],
                y=by + diagram_meta["y"],
                width=diagram_meta["width"],
                height=diagram_meta["height"],
                rx=float(diagram.get("frame_radius", 5.0)),
                parent=gid,
                name=f"{slug}-diagram-frame",
                style={"fill": "none", "stroke": color, "stroke-width": "1.5"},
                themed=False,
            )
        body_ids.append(str(img.id))
    from ..model.motion import materialize

    materialize(doc)
    return {
        "id": gid,
        "tag": group.tag,
        "name": bubble_label,
        "key": slug,
        "hotspot_id": hs_id,
        "x": bx,
        "y": by,
        "width": card_width,
        "height": card_height,
        "children": body_ids,
        "diagram": diagram_meta,
    }


def add_popup_tour(
    doc: Document,
    *,
    keys: list[str] | None = None,
    duration: float = 12.0,
    easing: str = "ease-in-out",
) -> list[dict[str, Any]]:
    """Add the staggered auto-tour opacity tracks to the bubbles (raw-SVG playback)."""
    bubbles: list[tuple[str, str]] = []
    for element in doc.svg.iter():
        label = getattr(element, "label", None)
        if not isinstance(label, str) or not label.startswith("bubble-"):
            continue
        slug = label[len("bubble-") :]
        if keys is None or slug in keys:
            bubbles.append((slug, str(element.get_id())))
    if not bubbles:
        raise InvalidArgument("no bubble-<key> groups matched")
    if keys is not None:
        found = {slug for slug, _ in bubbles}
        missing = [key for key in keys if key not in found]
        if missing:
            raise InvalidArgument(f"bubble(s) not found: {', '.join(missing)}")
    n = len(bubbles)
    slot = 100.0 / n
    created: list[dict[str, Any]] = []
    for index, (slug, node_id) in enumerate(bubbles):
        start = index * slot
        peak_start = start + 0.15 * slot
        peak_end = start + 0.70 * slot
        fade = start + 0.90 * slot
        frames = [
            {"offset": 0.0, "properties": {"opacity": "0.01"}},
            {"offset": start, "properties": {"opacity": "0.01"}},
            {"offset": peak_start, "properties": {"opacity": "1"}},
            {"offset": peak_end, "properties": {"opacity": "1"}},
            {"offset": fade, "properties": {"opacity": "0.01"}},
            {"offset": 100.0, "properties": {"opacity": "0.01"}},
        ]
        # drop duplicate offsets where the first bubble starts at 0
        seen: set[float] = set()
        unique: list[dict[str, Any]] = []
        for frame in frames:
            off = float(str(frame["offset"]))
            if off in seen:
                continue
            seen.add(off)
            unique.append(frame)
        add_animation(
            doc,
            targets=node_id,
            keyframes=unique,
            duration=duration,
            easing=easing,
            iterations="infinite",
            direction="normal",
            fill="none",
            name=f"tour-bubble-{slug}",
        )
        created.append({"key": slug, "id": node_id, "name": f"m-tour-bubble-{slug}"})
    return created


def add_svg_embed(
    doc: Document,
    *,
    href: str,
    x: float,
    y: float,
    width: float,
    height: float,
    parent: str | None = None,
    name: str | None = None,
    preserve_aspect_ratio: str = "xMidYMid meet",
    frame: bool = False,
    frame_radius: float = 5.0,
    color: str = INK,
    stroke_width: float = 1.5,
    allowlist: list[str] | None = None,
) -> dict[str, Any]:
    """Place an allowed-origin vector/illustration as an ``<image href>`` (no inline content)."""
    href = str(href).strip()
    _require_remote_href(href, _policy(allowlist))
    img = add_image(
        doc,
        x=x,
        y=y,
        width=width,
        height=height,
        href=href,
        preserve_aspect_ratio=preserve_aspect_ratio,
        parent=parent,
        name=name,
        themed=False,
    )
    frame_node = None
    if frame:
        frame_node = add_rect(
            doc,
            x=x,
            y=y,
            width=width,
            height=height,
            rx=frame_radius,
            parent=parent,
            name=f"{name}-frame" if name else None,
            style={"fill": "none", "stroke": color, "stroke-width": f"{stroke_width:g}"},
            themed=False,
        )
    return {
        "id": str(img.id),
        "tag": img.tag,
        "name": img.name,
        "frame_id": str(frame_node.id) if frame_node else None,
        "href": href,
    }


__all__ = ["add_bubble", "add_hotspot", "add_popup_tour", "add_svg_embed"]
