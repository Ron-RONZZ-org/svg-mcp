"""Curved arrowheads (marker trim / arrow on path), credit bbox, weight and dark series tokens."""

from __future__ import annotations

import asyncio
import math

import pytest
from fastmcp import Client

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.attribution import add_attribution
from svg_mcp.ops.themes import list_styles, load_theme, theme_tokens
from svg_mcp.ops.trim import trim_path
from svg_mcp.query import get_bbox
from svg_mcp.server import mcp


def test_trim_line_is_exact() -> None:
    d, length = trim_path("M0,0 L100,0", end=30)
    assert length == pytest.approx(70.0)
    doc = Document.create(200, 100)
    ops.add_path(doc, d=d, name="cut")
    box = get_bbox(doc, "cut")
    assert box is not None
    assert box["width"] == pytest.approx(70.0, abs=1e-3)


def test_trim_arc_follows_the_arc_length() -> None:
    # half circle of radius 50: length pi*50
    d, length = trim_path("M0,50 A50,50 0 0 1 100,50", end=30)
    assert length == pytest.approx(math.pi * 50 - 30, rel=1e-3)
    assert "C" in d  # the boundary arc becomes cubics, not a flattened polyline


def test_trim_that_consumes_the_path_is_refused() -> None:
    with pytest.raises(InvalidArgument, match="consumes the whole path"):
        trim_path("M0,0 L10,0", end=20)


def test_apply_marker_trim_shortens_the_path_first() -> None:
    doc = Document.create(200, 100)
    ops.add_path(doc, d="M0,0 L100,0", name="shaft", style={"stroke": "#000000"})
    marker = ops.define_arrow_marker(doc, preset="triangle", size=6)
    ops.apply_marker(doc, "shaft", marker, trim=20)
    box = get_bbox(doc, "shaft")
    assert box is not None and box["width"] == pytest.approx(80.0, abs=1e-3)
    assert "marker-end" in str(doc.resolve("shaft").style)


def test_add_arrow_on_path_sizes_the_head_in_user_units() -> None:
    doc = Document.create(600, 500)
    arc = "M420,1043 A178,108 0 1 0 404,1154"
    ops.add_path(doc, d=arc, name="loop", style={"fill": "none", "stroke": "#4fa392"})
    result = ops.add_arrow_on_path(doc, "loop", head_length=30, head_width=26, color="#4fa392")
    assert result["tip"] == [404.0, 1154.0]
    assert result["trim"] == 30
    marker = doc.resolve(str(result["marker"]))
    assert marker.get("markerUnits") == "userSpaceOnUse"
    assert float(marker.get("markerWidth")) == 30.0
    assert float(marker.get("markerHeight")) == 26.0
    assert marker.get("orient") == "auto"
    style = doc.resolve("loop").style
    assert str(style.get("marker-end")).startswith("url(#")
    assert result["length"] == pytest.approx(755.73, abs=2.0)  # the trimmed arc (~786 before)


def test_add_arrow_on_path_rejects_a_line() -> None:
    doc = Document.create(200, 100)
    ops.add_line(doc, x1=0, y1=0, x2=100, y2=0, name="seg")
    with pytest.raises(InvalidArgument, match="needs a <path>"):
        ops.add_arrow_on_path(doc, "seg")


def test_attribution_returns_its_bbox_and_wraps_at_max_width() -> None:
    doc = Document.create(1600, 900)
    load_theme(doc, "house", variant="dark")
    wide = add_attribution(
        doc,
        lead="Adapted from The Brain from Top to Bottom by",
        author="Rong Martin-Siebler ZHOU and Veramiko AI",
        file_url="https://librescience.org/wiki/File:Example.svg",
        licence="CC BY-NC-SA-4.0",
        licence_url="https://creativecommons.org/licenses/by-nc-sa/4.0/",
        keep_size=True,
    )
    narrow = add_attribution(
        doc,
        lead="Adapted from The Brain from Top to Bottom by",
        author="Rong Martin-Siebler ZHOU and Veramiko AI",
        file_url="https://librescience.org/wiki/File:Example.svg",
        licence="CC BY-NC-SA-4.0",
        licence_url="https://creativecommons.org/licenses/by-nc-sa/4.0/",
        keep_size=True,
        max_width=700,
    )
    assert narrow["max_width"] == 700
    assert len(narrow["lines"]) > len(wide["lines"])
    bbox = narrow["bbox"]
    assert bbox["y"] < narrow["y_top"] < narrow["y"]
    assert bbox["x"] + bbox["width"] / 2 == pytest.approx(800.0, abs=0.01)
    assert bbox["y"] + bbox["height"] > narrow["y"]  # the last line's box fits the bbox


def test_dark_variant_lifts_the_series_tokens() -> None:
    doc = Document.create(400, 300)
    load_theme(doc, "house", variant="dark")
    tokens = theme_tokens(doc)["house"]
    assert tokens["--series-1"] == "#5b9bd5"  # base navy is 1.9:1 on the dark ground
    assert tokens["--series-4"] == "#4fa392"
    assert any(style.name == "house-series-4" for style in list_styles(doc))


def test_mcp_tools_weight_arrow_and_theme_tokens() -> None:
    async def scenario() -> dict[str, object]:
        async with Client(mcp) as client:
            sid = (await client.call_tool("create_session", {})).data["session_id"]
            did = (
                await client.call_tool(
                    "create_document", {"width": 800, "height": 800, "session_id": sid}
                )
            ).data["document_id"]
            await client.call_tool(
                "load_theme",
                {"name": "house", "variant": "dark", "document_id": did, "session_id": sid},
            )
            regular = (
                await client.call_tool(
                    "add_text",
                    {
                        "x": 100,
                        "y": 200,
                        "content": "Working memory",
                        "role": "label",
                        "name": "reg",
                        "document_id": did,
                        "session_id": sid,
                    },
                )
            ).data
            bold = (
                await client.call_tool(
                    "add_text",
                    {
                        "x": 100,
                        "y": 300,
                        "content": "Working memory",
                        "role": "label",
                        "weight": "bold",
                        "name": "bold",
                        "document_id": did,
                        "session_id": sid,
                    },
                )
            ).data
            await client.call_tool(
                "add_path",
                {
                    "d": "M100,500 C200,480 300,520 400,500",
                    "name": "curve",
                    "document_id": did,
                    "session_id": sid,
                },
            )
            arrow = (
                await client.call_tool(
                    "add_arrow_on_path",
                    {
                        "target": "curve",
                        "head_length": 24,
                        "head_width": 18,
                        "color": "#4fa392",
                        "document_id": did,
                        "session_id": sid,
                    },
                )
            ).data
            tokens = (
                await client.call_tool("list_theme_tokens", {"document_id": did, "session_id": sid})
            ).data
            return {"regular": regular, "bold": bold, "arrow": arrow, "tokens": tokens}

    out = asyncio.run(scenario())
    assert out["bold"]["bbox"]["width"] > out["regular"]["bbox"]["width"]
    assert out["bold"]["bbox"]["height"] == pytest.approx(out["regular"]["bbox"]["height"])
    assert out["arrow"]["tip"] == [400.0, 500.0]
    assert out["tokens"]["house"]["--series-1"] == "#5b9bd5"
