"""Layout feedback: measure_text's audit-identical box, add_text's bbox, bulk item styles."""

from __future__ import annotations

import asyncio

import pytest
from fastmcp import Client
from pydantic import ValidationError

from svg_mcp.server import RectSpec, mcp


def _scenario() -> dict[str, object]:
    async def run() -> dict[str, object]:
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
            metrics = (
                await client.call_tool(
                    "measure_text",
                    {
                        "content": "Working memory",
                        "role": "label",
                        "weight": "bold",
                        "canvas": [800, 800],
                    },
                )
            ).data
            regular = (
                await client.call_tool(
                    "measure_text",
                    {"content": "Working memory", "role": "label", "canvas": [800, 800]},
                )
            ).data
            added = (
                await client.call_tool(
                    "add_text",
                    {
                        "x": 400,
                        "y": 300,
                        "content": "Working memory",
                        "role": "label",
                        "name": "wm",
                        "style": {"text-anchor": "middle"},
                        "document_id": did,
                        "session_id": sid,
                    },
                )
            ).data
            bold_added = (
                await client.call_tool(
                    "add_text",
                    {
                        "x": 400,
                        "y": 500,
                        "content": "Working memory",
                        "role": "label",
                        "name": "wmb",
                        "style": {"text-anchor": "middle", "font-weight": "bold"},
                        "document_id": did,
                        "session_id": sid,
                    },
                )
            ).data
            series = (
                await client.call_tool(
                    "add_rects",
                    {
                        "rects": [
                            {
                                "x": 10,
                                "y": 10,
                                "width": 40,
                                "height": 40,
                                "styles": ["house-series-2"],
                            },
                            {"x": 60, "y": 10, "width": 40, "height": 40},
                        ],
                        "document_id": did,
                        "session_id": sid,
                    },
                )
            ).data
            classes = []
            for node_id in series["ids"]:
                described = (
                    await client.call_tool(
                        "describe_node", {"target": node_id, "document_id": did, "session_id": sid}
                    )
                ).data
                classes.append(described.get("style_refs") or described.get("classes") or [])
            return {
                "metrics": metrics,
                "regular": regular,
                "added": added,
                "bold_added": bold_added,
                "series": series,
                "classes": classes,
            }

    return asyncio.run(run())


@pytest.fixture(scope="module")
def result() -> dict[str, object]:
    return _scenario()


def test_role_size_follows_the_canvas_type_scale(result: dict[str, object]) -> None:
    regular = result["regular"]
    added = result["added"]
    # 800-unit canvas, house type scale: label = smaller side / 20 = 40 -> a ~44-unit line box.
    assert abs(added["bbox"]["height"] - regular["height"]) < 0.01
    assert 39 <= regular["height"] <= 55


def test_box_offsets_match_the_audit_box(result: dict[str, object]) -> None:
    for measured, added, baseline in (
        (result["regular"], result["added"], 300.0),
        (result["metrics"], result["bold_added"], 500.0),
    ):
        bbox = added["bbox"]
        assert abs(bbox["y"] - (baseline + measured["box_top"])) < 0.01
        assert abs((bbox["y"] + bbox["height"]) - (baseline + measured["box_bottom"])) < 0.01
        assert abs(bbox["width"] - measured["width"]) < 0.01


def test_weight_override_widens_the_run(result: dict[str, object]) -> None:
    assert result["metrics"]["width"] > result["regular"]["width"]
    assert abs(result["metrics"]["width"] - result["bold_added"]["bbox"]["width"]) < 0.01


def test_bulk_item_styles_reach_the_node(result: dict[str, object]) -> None:
    first, second = result["classes"]
    assert any("series-2" in str(item) for item in first)
    assert not any("series-2" in str(item) for item in second)


def test_unknown_item_key_is_refused() -> None:
    with pytest.raises(ValidationError):
        RectSpec.model_validate({"x": 1, "y": 1, "width": 2, "height": 2, "bogus": True})
