"""Motion: track model, emission, sampling (CSS and SMIL), dash length, round-trip, audit."""

from __future__ import annotations

import math

import inkex
import pytest

from svg_mcp.model.document import Document
from svg_mcp.model.errors import MotionError, SvgMcpError
from svg_mcp.model.motion import Keyframe, Track, css_ident, materialize, normalise_offset
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.motion import (
    add_animation,
    add_smil_animation,
    delete_animation,
    list_animations,
)
from svg_mcp.ops.motion_sample import (
    all_infinite,
    bake,
    frame_times,
    lerp_value,
    progress_at,
    resolve_easing,
    sample_properties,
    timeline,
    to_svg_transform,
)
from svg_mcp.ops.paths import path_length, path_point


def _doc_with_rect(width: float = 400, height: float = 200) -> tuple[Document, object]:
    doc = Document.create(width, height)
    rect = doc.svg.add(inkex.Rectangle.new(10, 10, 40, 30))
    rect.set_id("box")
    rect.label = "box"
    return doc, rect


def _fade() -> list[dict[str, object]]:
    return [
        {"offset": "from", "properties": {"opacity": "0"}},
        {"offset": "to", "properties": {"opacity": "1"}},
    ]


# ---------------------------------------------------------------------------
# Model helpers
# ---------------------------------------------------------------------------


def test_offset_normalisation() -> None:
    assert normalise_offset("from") == 0.0
    assert normalise_offset("to") == 1.0
    assert normalise_offset(0.5) == 0.5
    assert normalise_offset(50) == 0.5
    with pytest.raises(MotionError):
        normalise_offset(150)


def test_css_ident_is_prefixed_and_safe() -> None:
    assert css_ident("Slide In!") == "m-slide-in"
    assert css_ident("") == "m-anim"


def test_track_rejects_unknown_direction() -> None:
    with pytest.raises(MotionError):
        Track(
            name="m-x",
            target="box",
            keyframes=(Keyframe(0, {"opacity": "0"}), Keyframe(1, {"opacity": "1"})),
            duration=1.0,
            direction="sideways",
        )


# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------


def test_easing_named_values() -> None:
    ease = resolve_easing("ease")
    assert ease(0) == 0.0 and ease(1) == 1.0
    # cubic-bezier(0.25, 0.1, 0.25, 1) at x = 0.5 is ~0.8024.
    assert abs(ease(0.5) - 0.8024) < 5e-3
    assert resolve_easing("linear")(0.25) == pytest.approx(0.25)


def test_easing_steps() -> None:
    steps = resolve_easing("steps(4, end)")
    assert steps(0.24) == 0.0
    assert steps(0.26) == pytest.approx(0.25)
    assert steps(1.0) == 1.0


def _track(**overrides: object) -> Track:
    base = dict(
        name="m-x",
        target="box",
        keyframes=(Keyframe(0, {"opacity": "0"}), Keyframe(1, {"opacity": "1"})),
        duration=1.0,
    )
    base.update(overrides)
    return Track(**base)  # type: ignore[arg-type]


def test_progress_before_delay_and_fill() -> None:
    track = _track(delay=0.5)
    assert progress_at(track, 0.25) is None
    backwards = _track(delay=0.5, fill="backwards")
    assert progress_at(backwards, 0.25) == 0.0
    both = _track(delay=0.5, fill="both")
    assert progress_at(both, 0.25) == 0.0


def test_progress_after_finite_count_and_fill() -> None:
    track = _track(iterations=2)
    assert progress_at(track, 3.0) is None
    frozen = _track(iterations=2, fill="forwards")
    assert progress_at(frozen, 3.0) == 1.0


def test_progress_direction_alternate() -> None:
    alternate = _track(direction="alternate", iterations="infinite")
    assert progress_at(alternate, 0.25) == pytest.approx(0.25)
    assert progress_at(alternate, 1.25) == pytest.approx(0.75)
    reverse = _track(direction="reverse", iterations="infinite")
    assert progress_at(reverse, 0.25) == pytest.approx(0.75)


def test_sample_properties_interpolates_per_segment() -> None:
    track = _track(
        keyframes=(
            Keyframe(0.0, {"opacity": "0"}),
            Keyframe(0.5, {"opacity": "1"}),
            Keyframe(1.0, {"opacity": "0.2"}),
        ),
        easing="linear",
    )
    assert sample_properties(track, 0.25)["opacity"] == "0.5"
    assert sample_properties(track, 0.75)["opacity"] == "0.6"


# ---------------------------------------------------------------------------
# Value interpolation and transforms
# ---------------------------------------------------------------------------


def test_lerp_value_kinds() -> None:
    assert lerp_value("0", "10", 0.5) == "5"
    assert lerp_value("0px", "10px", 0.5) == "5px"
    assert lerp_value("#000000", "#ffffff", 0.5) == "#808080"
    assert lerp_value("translate(0px)", "translate(10px)", 0.5) == "translate(5)"
    # Non-interpolable values flip at the midpoint.
    assert lerp_value("none", "block", 0.4) == "none"
    assert lerp_value("none", "block", 0.6) == "block"


def test_to_svg_transform_axis_shorthands() -> None:
    assert to_svg_transform("translateX(10px)") == "translate(10, 0)"
    assert to_svg_transform("scaleY(2)") == "scale(1, 2)"
    assert to_svg_transform("rotate(45deg)") == "rotate(45)"
    assert to_svg_transform("matrix(1,0,0,1,0,0)") == "matrix(1, 0, 0, 1, 0, 0)"
    assert to_svg_transform("rotateZ(1)") is None


def test_negative_transform_numbers_keep_their_sign() -> None:
    assert to_svg_transform("translate(-60px, -30px)") == "translate(-60, -30)"
    assert to_svg_transform("translateX(-25px)") == "translate(-25, 0)"
    assert to_svg_transform("translateY(-25px)") == "translate(0, -25)"
    assert lerp_value("-60px", "0px", 0.5) == "-30px"
    assert lerp_value("translate(0px, 0px)", "translate(-60px, -30px)", 0.5) == (
        "translate(-30, -15)"
    )


def test_bake_negative_translate_moves_in_negative_direction() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=10.0,
        easing="linear",
        iterations="infinite",
        keyframes=[
            {"offset": 0, "properties": {"transform": "translate(0px, 0px)"}},
            {"offset": 1, "properties": {"transform": "translate(-60px, -30px)"}},
        ],
    )
    svg, notes = bake(doc, 2.5)
    assert notes == []
    assert 'transform="translate(-15, -7.5)"' in svg


# ---------------------------------------------------------------------------
# Path length (dash="auto") and motion points
# ---------------------------------------------------------------------------


def test_path_length_primitives() -> None:
    doc = Document.create(500, 500)
    line = doc.svg.add(inkex.PathElement(d="M 0 0 L 30 40"))
    assert path_length(line) == pytest.approx(50.0)
    closed = doc.svg.add(inkex.PathElement(d="M 0 0 H 100 V 100 Z"))
    assert path_length(closed) == pytest.approx(200 + math.hypot(100, 100))
    # A cubic that is geometrically a straight line: exact to quadrature precision.
    straight = doc.svg.add(inkex.PathElement(d="M 0 0 C 10 10 20 20 30 30"))
    assert path_length(straight) == pytest.approx(30 * math.sqrt(2), rel=1e-6)
    # Semicircle of radius 50 (arcs go through inkex's cubic approximation).
    arc = doc.svg.add(inkex.PathElement(d="M 100 100 A 50 50 0 0 1 200 100"))
    assert path_length(arc) == pytest.approx(math.pi * 50, rel=1e-3)


def test_path_length_requires_a_path() -> None:
    doc = Document.create(100, 100)
    rect = doc.svg.add(inkex.Rectangle.new(0, 0, 10, 10))
    with pytest.raises(MotionError):
        path_length(rect)


def test_path_point_and_tangent() -> None:
    assert path_point("M 0 0 L 100 0", 0.5) == pytest.approx((50.0, 0.0, 0.0))
    x, y, angle = path_point("M 0 0 L 0 100", 0.5)
    assert (x, y) == pytest.approx((0.0, 50.0))
    assert angle == pytest.approx(90.0)


# ---------------------------------------------------------------------------
# Emission and baking
# ---------------------------------------------------------------------------


def test_css_emission_and_inline_binding() -> None:
    doc, rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        keyframes=_fade(),
        duration=0.9,
        easing="ease-out",
        fill="both",
        delay=0.3,
    )
    assert doc.motion.css() == ("@keyframes m-box{0%{opacity:0} 100%{opacity:1}}")
    style = str(rect.get("style"))  # type: ignore[attr-defined]
    assert "animation-name:m-box" in style
    assert "animation-duration:0.9s" in style
    assert "animation-delay:0.3s" in style
    assert "animation-fill-mode:both" in style


def test_bake_still_at_time() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        keyframes=[
            {"offset": 0, "properties": {"opacity": "0", "transform": "translate(0, 16px)"}},
            {"offset": 1, "properties": {"opacity": "1", "transform": "translate(0, 0px)"}},
        ],
        duration=1.0,
        easing="linear",
        fill="both",
    )
    svg, notes = bake(doc, 0.5)
    assert notes == []
    assert 'style="opacity:0.5"' in svg
    assert 'transform="translate(0, 8)"' in svg
    assert "animation-name" not in svg


def test_bake_at_time_does_not_touch_the_document() -> None:
    doc, rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0, easing="linear")
    before = str(rect.get("style"))  # type: ignore[attr-defined]
    bake(doc, 0.5)
    assert str(rect.get("style")) == before  # type: ignore[attr-defined]


def test_smil_motion_path_is_sampled() -> None:
    doc, rect = _doc_with_rect()
    add_smil_animation(
        doc,
        target="box",
        kind="animateMotion",
        path="M 50 50 L 350 50",
        dur=4,
        repeat_count="indefinite",
    )
    svg, _notes = bake(doc, 2.0)
    assert 'transform="translate(200, 50)"' in svg


def test_dash_auto_measures_and_animates() -> None:
    doc = Document.create(300, 200)
    path = doc.svg.add(inkex.PathElement(d="M 10 150 L 200 150"))
    path.set_id("stroke")
    add_animation(doc, targets="stroke", duration=1.2, dash="auto")
    track = doc.motion.tracks["m-stroke"]
    assert track.dash == "auto"
    assert track.keyframes[0].properties["stroke-dashoffset"] == "190"
    assert track.keyframes[-1].properties["stroke-dashoffset"] == "0"


def test_dash_auto_recomputes_after_the_path_changes() -> None:
    doc = Document.create(300, 200)
    path = doc.svg.add(inkex.PathElement(d="M 10 150 L 200 150"))
    path.set_id("stroke")
    add_animation(doc, targets="stroke", duration=1.0, dash="auto")
    path.set("d", "M 10 150 L 110 150")  # an edit between serialisations
    doc.to_svg()
    assert doc.motion.tracks["m-stroke"].keyframes[0].properties["stroke-dashoffset"] == "100"


def test_frames_and_timeline() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=2.0)
    assert timeline(doc) == pytest.approx(2.0)
    assert frame_times(doc, 4) == pytest.approx([0.0, 2 / 3, 4 / 3, 2.0])


def test_infinite_tracks_skip_the_end_frame() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=2.0, iterations="infinite")
    assert all_infinite(doc) is True
    assert frame_times(doc, 4) == pytest.approx([0.0, 0.5, 1.0, 1.5])


def test_frame_count_bounds() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0)
    with pytest.raises(MotionError):
        frame_times(doc, 1)
    with pytest.raises(MotionError):
        frame_times(doc, 11)


# ---------------------------------------------------------------------------
# Editing, deletion, round-trip
# ---------------------------------------------------------------------------


def test_restyle_replace_does_not_lose_the_animation() -> None:
    from svg_mcp.ops.modify import restyle

    doc, rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0)
    restyle(doc, "box", {"fill": "#1f4e79"}, replace=True)
    doc.to_svg()
    assert "animation-name:m-box" in str(rect.get("style"))  # type: ignore[attr-defined]


def test_delete_animation_removes_binding_and_stamp() -> None:
    doc, rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0)
    doc.to_svg()
    delete_animation(doc, "m-box")
    assert "animation-name" not in str(rect.get("style"))  # type: ignore[attr-defined]
    assert doc.svg.get("data-svgmcp-motion") is None


def test_export_import_round_trip() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=0.8, easing="ease-out")
    svg = doc.to_svg()
    assert svg.count("@keyframes m-box") == 1
    restored = Document.from_svg(svg)
    assert "m-box" in restored.motion.tracks
    track = restored.motion.tracks["m-box"]
    assert track.duration == pytest.approx(0.8)
    assert track.easing == "ease-out"
    # Re-serialising must not stack a second copy of the same @keyframes block.
    assert restored.to_svg().count("@keyframes m-box") == 1


def test_add_animation_upserts_by_name() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0)
    add_animation(doc, targets="box", keyframes=_fade(), duration=3.0)
    assert len(doc.motion.tracks) == 1
    assert doc.motion.tracks["m-box"].duration == 3.0


def test_stagger_offsets_targets() -> None:
    doc, _rect = _doc_with_rect()
    second = doc.svg.add(inkex.Rectangle.new(80, 10, 40, 30))
    second.set_id("box2")
    tracks = add_animation(
        doc, targets=["box", "box2"], keyframes=_fade(), duration=1.0, stagger=0.15
    )
    assert [track.delay for track in tracks] == pytest.approx([0.0, 0.15])


def test_list_and_delete_by_target() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0)
    listing = list_animations(doc, target="box")
    assert listing["animations"][0]["samplable"] is True
    assert listing["timeline"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Validation and audit
# ---------------------------------------------------------------------------


def test_add_animation_needs_two_stops() -> None:
    doc, _rect = _doc_with_rect()
    with pytest.raises(MotionError):
        add_animation(
            doc,
            targets="box",
            keyframes=[{"offset": 0, "properties": {"opacity": "0"}}],
            duration=1,
        )


def test_unknown_target_is_a_domain_error() -> None:
    doc, _rect = _doc_with_rect()
    with pytest.raises(SvgMcpError):
        add_animation(doc, targets="nope", keyframes=_fade(), duration=1)


def test_smil_needs_a_path() -> None:
    doc, _rect = _doc_with_rect()
    with pytest.raises(MotionError):
        add_smil_animation(doc, target="box", kind="animateMotion", dur=1)


def test_audit_reports_a_dangling_track() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0)
    # Delete the target behind the registry's back (a direct DOM edit, not delete_node).
    rect = doc.svg.getElementById("box")
    assert rect is not None
    rect.getparent().remove(rect)
    report = audit_document(doc)
    codes = {finding["code"] for finding in report["errors"]}
    assert "motion-dangling" in codes


def test_audit_reports_a_loop_jump() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0, iterations="infinite")
    report = audit_document(doc)
    codes = {finding["code"] for finding in report["warnings"]}
    assert "motion-loop-jump" in codes


def test_audit_accepts_a_closed_loop() -> None:
    doc, _rect = _doc_with_rect()
    closed = [
        {"offset": 0, "properties": {"opacity": "0"}},
        {"offset": 50, "properties": {"opacity": "1"}},
        {"offset": 100, "properties": {"opacity": "0"}},
    ]
    add_animation(doc, targets="box", keyframes=closed, duration=1.0, iterations="infinite")
    report = audit_document(doc)
    codes = {finding["code"] for finding in report["warnings"]}
    assert "motion-loop-jump" not in codes


def test_audit_warns_rect_scale_about_center() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=1.0,
        keyframes=[
            {"offset": "from", "properties": {"transform": "scaleY(1)"}},
            {"offset": "to", "properties": {"transform": "scaleY(0.5)"}},
        ],
    )
    report = audit_document(doc)
    codes = {finding["code"] for finding in report["warnings"]}
    assert "motion-scale-origin" in codes


def test_audit_accepts_rect_scale_anchored_to_baseline() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=1.0,
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "scaleY(1)"}},
            {"offset": "to", "properties": {"transform": "scaleY(0.5)"}},
        ],
    )
    report = audit_document(doc)
    codes = {finding["code"] for finding in report["warnings"]}
    assert "motion-scale-origin" not in codes


def test_audit_reports_unsampled_path_morph() -> None:
    doc = Document.create(200, 200)
    path = doc.svg.add(inkex.PathElement(d="M 0 0 L 10 10"))
    path.set_id("morph")
    add_smil_animation(
        doc,
        target="morph",
        kind="animate",
        attribute_name="d",
        from_value="M 0 0 L 10 10",
        to_value="M 0 0 L 20 20",
        dur=2,
    )
    report = audit_document(doc)
    codes = {finding["code"] for finding in report["warnings"]}
    assert "motion-smil-unsampled" in codes


def test_foreign_inline_animation_is_preserved() -> None:
    doc, rect = _doc_with_rect()
    rect.style["animation-name"] = "site-spin"  # type: ignore[attr-defined]
    rect.style["animation-duration"] = "3s"  # type: ignore[attr-defined]
    svg = doc.to_svg()
    assert "animation-name:site-spin" in svg


def test_materialize_is_idempotent() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(doc, targets="box", keyframes=_fade(), duration=1.0)
    materialize(doc)
    materialize(doc)
    svg = doc.to_svg()
    assert svg.count("@keyframes m-box") == 1
    assert svg.count("animation-name:m-box") == 1


# ---------------------------------------------------------------------------
# CSS transform origin (emitter ↔ sampler parity)
# ---------------------------------------------------------------------------


def test_css_keyframes_carry_explicit_origin() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=2.0,
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "scaleY(2)"}},
            {"offset": "to", "properties": {"transform": "scaleY(1)"}},
        ],
    )
    svg = doc.to_svg()
    assert svg.count("transform-box:view-box") == 2
    assert svg.count("transform-origin:30px 40px") == 2


def test_css_center_origin_resolves_to_box_centre() -> None:
    from svg_mcp.ops.motion_sample import origin_of

    doc, rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=2.0,
        keyframes=[
            {"offset": "from", "properties": {"transform": "rotate(0deg)"}},
            {"offset": "to", "properties": {"transform": "rotate(360deg)"}},
        ],
    )
    track = next(iter(doc.motion.tracks.values()))
    origin = origin_of(rect, track)  # type: ignore[arg-type]
    assert origin is not None
    svg = doc.to_svg()
    expected = f"transform-origin:{origin[0]:.4g}px {origin[1]:.4g}px"
    assert svg.count(expected) == 2


def test_explicit_keyframe_origin_is_not_overridden() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=2.0,
        transform_origin=[30, 40],
        keyframes=[
            {
                "offset": "from",
                "properties": {"transform": "scaleY(2)", "transform-origin": "5px 6px"},
            },
            {
                "offset": "to",
                "properties": {"transform": "scaleY(1)", "transform-origin": "5px 6px"},
            },
        ],
    )
    svg = doc.to_svg()
    assert svg.count("transform-origin:5px 6px") == 2
    assert "transform-origin:30px 40px" not in svg


def test_translate_only_track_emits_no_origin() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=2.0,
        direction="alternate",
        iterations="infinite",
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "translate(0, 0px)"}},
            {"offset": "to", "properties": {"transform": "translate(0, 16px)"}},
        ],
    )
    assert "transform-origin" not in doc.to_svg()


def test_origin_emission_survives_round_trip() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=2.0,
        direction="alternate",
        iterations="infinite",
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "scaleY(2)"}},
            {"offset": "to", "properties": {"transform": "scaleY(1)"}},
        ],
    )
    once = doc.to_svg()
    twice = Document.from_svg(once).to_svg()
    assert twice.count("transform-origin:30px 40px") == 2


def test_audit_flags_transform_without_css_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=2.0,
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "scaleY(2)"}},
            {"offset": "to", "properties": {"transform": "scaleY(1)"}},
        ],
    )
    # Simulate an emitter regression: the anchor is not written into the keyframes.
    monkeypatch.setattr(
        "svg_mcp.model.motion.css_anchor_properties", lambda *_args, **_kwargs: None
    )
    report = audit_document(doc)
    codes = {finding["code"] for finding in report["errors"]}
    assert "motion-css-origin" in codes


def test_audit_accepts_css_origin_on_node_style(monkeypatch: pytest.MonkeyPatch) -> None:
    doc, rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=2.0,
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "scaleY(2)"}},
            {"offset": "to", "properties": {"transform": "scaleY(1)"}},
        ],
    )
    rect.style["transform-origin"] = "30px 40px"  # type: ignore[attr-defined]
    monkeypatch.setattr(
        "svg_mcp.model.motion.css_anchor_properties", lambda *_args, **_kwargs: None
    )
    assert "motion-css-origin" not in {f["code"] for f in audit_document(doc)["errors"]}


def test_audit_full_turn_loop_is_closed() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=4.0,
        easing="linear",
        iterations="infinite",
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "rotate(0deg)"}},
            {"offset": "to", "properties": {"transform": "rotate(360deg)"}},
        ],
    )
    codes = {finding["code"] for finding in audit_document(doc)["warnings"]}
    assert "motion-loop-jump" not in codes


def test_audit_partial_turn_loop_still_jumps() -> None:
    doc, _rect = _doc_with_rect()
    add_animation(
        doc,
        targets="box",
        duration=4.0,
        easing="linear",
        iterations="infinite",
        transform_origin=[30, 40],
        keyframes=[
            {"offset": "from", "properties": {"transform": "rotate(0deg)"}},
            {"offset": "to", "properties": {"transform": "rotate(270deg)"}},
        ],
    )
    codes = {finding["code"] for finding in audit_document(doc)["warnings"]}
    assert "motion-loop-jump" in codes
