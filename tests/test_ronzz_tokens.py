"""Theme tokens in explicit styles and motion keyframes."""

from __future__ import annotations

import pytest

from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops import construct, motion, themes
from svg_mcp.ops.motion_sample import bake
from svg_mcp.schemas import ShapeStyle


def _house_document(variant: str | None = "dark") -> Document:
    doc = Document.create(300, 200)
    themes.load_theme(doc, name="house", variant=variant)
    return doc


def test_style_values_accept_bare_and_var_tokens() -> None:
    doc = _house_document()
    rect = construct.add_rect(
        doc,
        x=0,
        y=0,
        width=20,
        height=20,
        style={"fill": "ink", "stroke": "var(--series-2)"},
    )
    style = doc.resolve(rect.id).style
    assert style.get("fill") == "#f4f9fd"
    assert style.get("stroke") == "#b45309"


def test_style_token_var_fallback_is_honoured() -> None:
    doc = _house_document()
    rect = construct.add_rect(
        doc, x=0, y=0, width=20, height=20, style={"fill": "var(--missing, #123456)"}
    )
    assert doc.resolve(rect.id).style.get("fill") == "#123456"


def test_unknown_theme_token_is_rejected_when_applied() -> None:
    doc = _house_document()
    # Schema accepts a token-shaped name; the ops layer knows the theme and rejects it.
    style = ShapeStyle(fill="not-a-token").to_style_dict()
    with pytest.raises(InvalidArgument, match="not-a-token"):
        construct.add_rect(doc, x=0, y=0, width=20, height=20, style=style)
    with pytest.raises(InvalidArgument, match="unknown token"):
        construct.add_rect(doc, x=0, y=0, width=20, height=20, style={"fill": "var(--nope)"})


def test_keyframe_tokens_resolve_in_export_and_preview() -> None:
    doc = _house_document("dark")
    rect = construct.add_rect(doc, x=0, y=0, width=20, height=20)
    motion.add_animation(
        doc,
        targets=rect.id,
        keyframes=[
            {"offset": 0, "properties": {"fill": "ink"}},
            {"offset": 1, "properties": {"fill": "series-2"}},
        ],
        duration=1.0,
        iterations="infinite",
    )
    svg = doc.to_svg()
    assert "@keyframes" in svg
    assert "fill:#f4f9fd" in svg and "fill:#b45309" in svg
    baked, _notes = bake(doc, 0.0)
    assert "fill:#f4f9fd" in baked


def test_keyframe_tokens_follow_a_variant_switch() -> None:
    doc = _house_document("dark")
    rect = construct.add_rect(doc, x=0, y=0, width=20, height=20)
    motion.add_animation(
        doc,
        targets=rect.id,
        keyframes=[
            {"offset": 0, "properties": {"fill": "ink"}},
            {"offset": 1, "properties": {"fill": "ink"}},
        ],
        duration=1.0,
        iterations="infinite",
    )
    assert "fill:#f4f9fd" in doc.to_svg()
    themes.set_theme_variant(doc, None)
    assert "fill:#1a1a1a" in doc.to_svg()
    # The registry keeps the token reference, not the stale literal.
    track = doc.motion.tracks["m-rect" + rect.id[len("rect") :]]
    assert track.keyframes[0].properties["fill"] == "ink"


def test_smil_values_accept_tokens() -> None:
    doc = _house_document("dark")
    rect = construct.add_rect(doc, x=0, y=0, width=20, height=20)
    motion.add_smil_animation(
        doc,
        target=rect.id,
        kind="animate",
        attribute_name="fill",
        values="ink;series-2",
        dur=1,
    )
    baked, _notes = bake(doc, 0.0)
    assert "fill:#f4f9fd" in baked
    baked2, _notes = bake(doc, 1.0)
    assert "fill:#b45309" in baked2
