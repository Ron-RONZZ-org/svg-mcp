"""The document audit catches hand-rolled math and upload-unsafe content."""

from __future__ import annotations

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.background import set_background
from svg_mcp.ops.construct import add_rect, add_text
from svg_mcp.ops.themes import load_theme

STYLE = {"font-family": "DejaVu Serif", "font-size": "12px"}


def test_hand_rolled_math_in_text_is_an_error() -> None:
    doc = Document.create(200, 100)
    add_text(doc, x=10, y=40, content="x² + √2", style=STYLE)
    result = audit_document(doc)
    assert result["ok"] is False
    assert any(item["code"] == "math-in-text" for item in result["errors"])


def test_a_clean_document_passes() -> None:
    doc = Document.create(200, 100)
    add_text(doc, x=10, y=40, content="a plain label", style=STYLE)
    result = audit_document(doc)
    assert result["ok"] is True


def test_text_collision_follows_the_nodes_transform() -> None:
    """The audit's text box must move with the node: `translate_node` writes a transform, not
    a new x/y, so a box read only from x/y pins the text where it used to be."""
    doc = Document.create(200, 100)
    add_rect(doc, x=80, y=0, width=100, height=20, name="plate")
    add_text(doc, x=90, y=15, content="a label", name="lab", style=STYLE)
    assert any(item["code"] == "text-over-artwork" for item in audit_document(doc)["warnings"])

    ops.translate_node(doc, "lab", dx=0, dy=70)
    assert not any(item["code"] == "text-over-artwork" for item in audit_document(doc)["warnings"])


def test_a_negative_origin_viewbox_is_the_canvas() -> None:
    """`viewBox="-50 -20 200 100"` is a real canvas: content inside it is inside the canvas."""
    doc = Document.create(200, 100, "-50 -20 200 100")
    add_rect(doc, x=-50, y=-20, width=200, height=100, name="plate")
    assert audit_document(doc)["ok"] is True


def test_background_covers_a_negative_origin_viewbox() -> None:
    doc = Document.create(200, 100, "-50 -20 200 100")
    load_theme(doc, "house", variant="dark")
    ref = set_background(doc)
    element = doc.resolve(ref.id)
    assert float(element.get("x")) == -50
    assert float(element.get("y")) == -20
    assert float(element.get("width")) == 200
    assert float(element.get("height")) == 100
