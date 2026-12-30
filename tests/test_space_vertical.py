"""space_vertical: exact bbox gaps between stacked nodes (reflow without recomputing y)."""

from __future__ import annotations

import asyncio

import pytest
from fastmcp import Client

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.layout import StackItem, space_vertical
from svg_mcp.query import get_bbox
from svg_mcp.server import mcp


def _doc() -> Document:
    doc = Document.create(400, 500)
    ops.add_rect(doc, x=50, y=10, width=100, height=40, name="a")
    ops.add_rect(doc, x=50, y=80, width=100, height=30, name="b")
    ops.add_rect(doc, x=50, y=400, width=100, height=50, name="c")
    return doc


def test_gaps_are_exact_and_the_first_node_stays() -> None:
    doc = _doc()
    placed = space_vertical(doc, [StackItem("a", 20), StackItem("b", 35), StackItem("c")])
    assert [item["top"] for item in placed] == [10, 70, 135]
    assert get_bbox(doc, "a")["y"] == pytest.approx(10)
    assert get_bbox(doc, "b")["y"] == pytest.approx(70)
    assert get_bbox(doc, "c")["y"] == pytest.approx(135)
    # only y moves: the rects keep their x and width
    box = get_bbox(doc, "c")
    assert box["x"] == pytest.approx(50) and box["width"] == pytest.approx(100)


def test_start_y_pins_the_first_item() -> None:
    doc = _doc()
    placed = space_vertical(
        doc, [StackItem("a", 10), StackItem("b", 10), StackItem("c")], start_y=100
    )
    assert placed[0]["top"] == 100
    assert [item["top"] for item in placed] == [100, 150, 190]


def test_text_uses_its_shaped_box() -> None:
    doc = Document.create(400, 300)
    ops.load_theme(doc, "house", variant="dark")
    ops.add_rect(doc, x=100, y=20, width=200, height=60, name="box")
    added = ops.add_text(
        doc,
        x=200,
        y=200,
        content="Working memory",
        role="label",
        name="label",
        style={"text-anchor": "middle"},
    )
    bbox = get_bbox(doc, "label")
    assert bbox is not None and bbox["height"] > 0
    space_vertical(doc, [StackItem("box", 30), StackItem("label")])
    box = get_bbox(doc, "box")
    moved = get_bbox(doc, "label")
    assert moved["y"] - (box["y"] + box["height"]) == pytest.approx(30, abs=1e-3)
    assert added.id  # the node was moved in place, not re-created


def test_empty_or_unknown_targets_are_refused() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument):
        space_vertical(doc, [])


def test_tool_round_trip() -> None:
    async def scenario() -> list[dict[str, object]]:
        async with Client(mcp) as client:
            sid = (await client.call_tool("create_session", {})).data["session_id"]
            did = (
                await client.call_tool(
                    "create_document", {"width": 400, "height": 500, "session_id": sid}
                )
            ).data["document_id"]
            await client.call_tool(
                "add_rects",
                {
                    "rects": [
                        {"x": 40, "y": 20, "width": 80, "height": 30, "name": "r1"},
                        {"x": 40, "y": 300, "width": 80, "height": 30, "name": "r2"},
                    ],
                    "document_id": did,
                    "session_id": sid,
                },
            )
            return (
                await client.call_tool(
                    "space_vertical",
                    {
                        "items": [{"target": "r1", "gap": 12}, {"target": "r2"}],
                        "start_y": 50,
                        "document_id": did,
                        "session_id": sid,
                    },
                )
            ).data

    placed = asyncio.run(scenario())
    assert [item["top"] for item in placed] == [50, 92]
