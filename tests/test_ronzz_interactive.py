"""svg-mcp interactive hotspot/bubble/tour/embed tools and audit integration."""

from __future__ import annotations

import pytest

from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.interactive import (
    add_bubble,
    add_hotspot,
    add_popup_tour,
    add_svg_embed,
)


def _doc(width: float = 900, height: float = 700) -> Document:
    return Document.create(width, height)


def test_add_hotspot_creates_labelled_group_and_children() -> None:
    doc = _doc()
    result = add_hotspot(doc, key="arch", x=450, y=300, number=4)
    group = doc.resolve(result["id"])
    assert group.label == "hotspot-arch"
    children = set(result["children"].values())
    assert len(children) == 4
    assert "hit" in result["children"] and "ring" in result["children"]
    # pulse track is named m-pulse-ring-arch (not a tour)
    assert "m-pulse-ring-arch" in doc.to_svg()


def test_add_bubble_nests_in_hotspot_and_writes_hover_css() -> None:
    doc = _doc()
    add_hotspot(doc, key="arch", x=450, y=200, number=4)
    result = add_bubble(
        doc,
        hotspot="arch",
        title="Masonry arch",
        bullets=[
            "Transfers gravity loads into compression in the stones, "
            "then pushes that load outward into supports."
        ],
    )
    bubble = doc.resolve(result["id"])
    assert bubble.label == "bubble-arch"
    assert bubble.getparent().label == "hotspot-arch"
    svg = doc.to_svg()
    assert "data-interactive-active" in svg
    assert "pointer-events: none" in svg
    assert "opacity: 1 !important" in svg
    assert "svg-mcp-interactive:start" in svg


def test_add_bubble_diagram_only_accepts_remote_href_and_emits_image() -> None:
    doc = _doc()
    add_hotspot(doc, key="arch", x=450, y=200, number=4)
    result = add_bubble(
        doc,
        hotspot="arch",
        title="Masonry arch",
        bullets=["One bullet"],
        diagram={
            "href": "/wiki/Special:Redirect/file/Masonry-Arch-Load-Transfer-Diagram.svg",
            "height": 220,
        },
    )
    assert result["diagram"]["href"].startswith("/wiki/Special:Redirect/file/")
    svg = doc.to_svg()
    assert "Masonry-Arch-Load-Transfer-Diagram.svg" in svg
    assert "<image" in svg

    with pytest.raises(InvalidArgument):
        add_bubble(
            doc,
            hotspot="arch",
            title="bad",
            key="bad",
            bullets=["x"],
            diagram={"href": "data:image/png;base64,AAAA", "height": 10},
        )
    with pytest.raises(InvalidArgument):
        add_bubble(
            doc,
            hotspot="arch",
            title="bad2",
            key="bad2",
            bullets=["x"],
            diagram={"href": "https://example.com/x.svg", "height": 10},
        )
    allowed = add_bubble(
        doc,
        hotspot="arch",
        title="allowed",
        key="allowed",
        bullets=["x"],
        diagram={"href": "https://example.com/x.svg", "height": 10},
        allowlist=["https://example.com"],
    )
    assert allowed["diagram"]["href"] == "https://example.com/x.svg"


def test_add_svg_embed_rejects_inline_and_accepts_same_origin() -> None:
    doc = _doc()
    result = add_svg_embed(
        doc,
        href="/wiki/Special/Redirect/file/Diagram.svg",
        x=10,
        y=10,
        width=200,
        height=120,
        frame=True,
    )
    assert result["tag"] == "image"
    assert result["frame_id"]
    with pytest.raises(InvalidArgument):
        add_svg_embed(doc, href="data:image/png;base64,AAAA", x=0, y=0, width=1, height=1)
    with pytest.raises(InvalidArgument):
        add_svg_embed(doc, href="https://evil.example/x.svg", x=0, y=0, width=1, height=1)


def test_add_popup_tour_creates_staggered_tracks() -> None:
    doc = _doc()
    add_hotspot(doc, key="a", x=200, y=200, number=1, pulse=False)
    add_hotspot(doc, key="b", x=700, y=200, number=2, pulse=False)
    add_bubble(doc, hotspot="a", title="A", bullets=["a"])
    add_bubble(doc, hotspot="b", title="B", bullets=["b"])
    tracks = add_popup_tour(doc, keys=["a", "b"], duration=10.0)
    assert [track["name"] for track in tracks] == ["m-tour-bubble-a", "m-tour-bubble-b"]
    svg = doc.to_svg()
    assert "@keyframes m-tour-bubble-a" in svg
    assert "@keyframes m-tour-bubble-b" in svg
    assert "data-svgmcp-motion" in svg


def test_audit_allows_text_collision_across_different_bubbles() -> None:
    doc = _doc(900, 800)
    add_hotspot(doc, key="a", x=200, y=200, number=1, pulse=False)
    add_hotspot(doc, key="b", x=700, y=200, number=2, pulse=False)
    # force overlapping cards with explicit same x/y
    add_bubble(doc, hotspot="a", title="A", bullets=["one line"], x=250, y=250)
    add_bubble(doc, hotspot="b", title="B", bullets=["one line"], x=250, y=250)
    audit = audit_document(doc)
    assert audit["ok"] is True
    assert not [w for w in audit["warnings"] if w["code"] == "interactive-bubble-not-nested"]


def test_audit_warns_unparented_bubble_and_missing_hotspot() -> None:
    doc = _doc()
    from svg_mcp.ops.construct import add_text, create_group

    g = create_group(doc, name="bubble-orphan")
    add_text(doc, x=20, y=20, content="orphan", parent=g.id)
    audit = audit_document(doc)
    codes = {w["code"] for w in audit["warnings"]}
    assert "interactive-hotspot-missing" in codes
