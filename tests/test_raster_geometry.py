"""Raster → geometry: measure a diagram before redrawing it (and refuse to trace a photo)."""

from __future__ import annotations

import asyncio
import base64
from io import BytesIO
from pathlib import Path

import pytest
from fastmcp import Client
from PIL import Image, ImageDraw

from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.raster import raster_geometry, raster_overlay, trace_raster
from svg_mcp.server import mcp

FIXTURE = Path(__file__).parent / "fixtures" / "a_07_p_tra_2a.gif"


def test_geometry_finds_the_boxes_of_the_flowchart() -> None:
    result = raster_geometry(str(FIXTURE), colours=3, min_area=0.004)
    assert result["width"] == 375 and result["height"] == 360
    assert result["background"] == "#ffffce"
    boxes = [
        component
        for component in result["components"]
        if component["fill_ratio"] > 0.7 and component["bbox"]["width"] > 140
    ]
    # the Working-memory box spans x 94..279, y 230..269 in the source
    working = next(
        b for b in boxes if 225 <= b["bbox"]["y"] <= 235 and abs(b["bbox"]["x"] - 94) <= 4
    )
    assert abs(working["bbox"]["width"] - 185) <= 6
    assert abs(working["bbox"]["height"] - 39) <= 4
    assert result["segments"]  # arrow arms / brackets


def _synthetic(tmp_path: Path) -> str:
    image = Image.new("RGB", (200, 160), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle([40, 30, 160, 90], radius=14, fill=(240, 220, 60))
    draw.line([(100, 100), (100, 150)], fill=(0, 0, 0), width=4)
    path = tmp_path / "synthetic.png"
    image.save(path)
    return str(path)


def test_trace_returns_a_closed_simplified_polygon(tmp_path: Path) -> None:
    traced = trace_raster(_synthetic(tmp_path), colour="#f0dc3c", min_area=0.002, simplify=1.5)
    path = traced["paths"][0]
    assert path["d"].startswith("M ") and path["d"].endswith(" Z")
    assert path["vertices"] < 60  # a rounded rectangle, not its pixel outline
    assert path["bbox"]["x"] == pytest.approx(40, abs=2)
    assert path["bbox"]["width"] == pytest.approx(120, abs=3)


def test_a_photo_like_raster_is_refused_unless_forced(tmp_path: Path) -> None:
    noise = Image.new("RGB", (120, 120))
    noise.putdata(
        [
            (0, 0, 0) if x < 60 and y < 60 else ((x * 7) % 256, (y * 5) % 256, (x * y) % 256)
            for y in range(120)
            for x in range(120)
        ]
    )
    path = tmp_path / "photo.png"
    noise.save(path)
    with pytest.raises(InvalidArgument, match="looks like a photograph"):
        trace_raster(str(path))
    forced = trace_raster(str(path), colour="#000000", allow_photo=True, min_area=0.1)
    assert forced["photo_likeness"] > 1024
    assert forced["paths"]


def test_overlay_is_a_viewable_png() -> None:
    overlay = raster_overlay(str(FIXTURE), colours=3, max_shapes=2)
    png = base64.b64decode(str(overlay["png_base64"]))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    with Image.open(BytesIO(png)) as handle:
        assert handle.size == (375, 360)
    assert overlay["components"] and overlay["paths"]


def test_served_over_mcp_without_a_session() -> None:
    async def scenario() -> dict[str, object]:
        async with Client(mcp) as client:
            return (
                await client.call_tool(
                    "raster_geometry",
                    {"source": str(FIXTURE), "colours": 3, "min_area": 0.004},
                )
            ).data

    result = asyncio.run(scenario())
    assert result["width"] == 375
    assert result["components"]
