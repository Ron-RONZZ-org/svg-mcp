"""Auto-layout sections: stack/row/grid/overlay, shelf packing, canvas growth, pins."""

from __future__ import annotations

import importlib

import pytest

from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument, NodeNotFound
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.background import set_background
from svg_mcp.ops.construct import add_rect, add_text, create_group
from svg_mcp.ops.layout import (
    add_section,
    edit_section,
    pin_node,
    reflow_layout,
    set_layout_policy,
)
from svg_mcp.ops.motion import add_animation
from svg_mcp.query import get_bbox


@pytest.fixture(autouse=True)
def _fake_text_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deterministic text metrics independent of fonts installed on the test runner."""

    def fake(
        text: str,
        *,
        font_family: str,
        font_size: float,
        bold: bool = False,
        italic: bool = False,
    ) -> tuple[float, float]:
        return (len(text) * font_size * 0.5, font_size * 1.2)

    outline = importlib.import_module("svg_mcp.query.outline")
    layout = importlib.import_module("svg_mcp.ops.layout")
    monkeypatch.setattr(outline, "measure_text", fake)
    monkeypatch.setattr(layout, "measure_text", fake)


def _bbox(doc: Document, target: str) -> tuple[float, float, float, float]:
    box = get_bbox(doc, target)
    assert box is not None
    return (box["x"], box["y"], box["width"], box["height"])


def test_stack_section_lays_out_children_and_is_idempotent() -> None:
    doc = Document.create(500, 300)
    section = add_section(doc, name="body", layout="stack", gap=10, padding=10)
    for index in range(3):
        add_rect(doc, x=0, y=0, width=80, height=30, parent=section.id, name=f"r{index}")
    result = reflow_layout(doc)
    assert result["sections"] == 1
    placed = result["placed"][0]  # type: ignore[index]
    assert placed["x"] == 48
    assert placed["y"] == 48
    assert placed["width"] == 100
    assert placed["height"] == 130
    assert _bbox(doc, "r0") == (58, 58, 80, 30)
    assert _bbox(doc, "r1") == (58, 98, 80, 30)
    assert _bbox(doc, "r2") == (58, 138, 80, 30)
    once = doc.to_svg()
    second = reflow_layout(doc)
    assert second["placed"] == result["placed"]
    assert doc.to_svg() == once


def test_row_section_wraps_at_explicit_width() -> None:
    doc = Document.create(500, 300)
    section = add_section(doc, name="row", layout="row", gap=10, padding=10, width=200)
    for index in range(3):
        add_rect(doc, x=0, y=0, width=80, height=30, parent=section.id, name=f"c{index}")
    result = reflow_layout(doc)
    placed = result["placed"][0]  # type: ignore[index]
    assert placed["width"] == 200
    assert placed["height"] == 90
    assert _bbox(doc, "c0") == (58, 58, 80, 30)
    assert _bbox(doc, "c1") == (148, 58, 80, 30)
    assert _bbox(doc, "c2") == (58, 98, 80, 30)


def test_grid_section_uses_column_widths() -> None:
    doc = Document.create(600, 500)
    section = add_section(doc, name="grid", layout="grid", cols=2, gap=8, padding=10)
    add_rect(doc, x=0, y=0, width=60, height=20, parent=section.id, name="g0")
    add_rect(doc, x=0, y=0, width=100, height=30, parent=section.id, name="g1")
    add_rect(doc, x=0, y=0, width=40, height=10, parent=section.id, name="g2")
    result = reflow_layout(doc)
    placed = result["placed"][0]  # type: ignore[index]
    assert placed["width"] == 188
    assert placed["height"] == 68
    assert _bbox(doc, "g0") == (58, 58, 60, 20)
    assert _bbox(doc, "g1") == (126, 58, 100, 30)
    assert _bbox(doc, "g2") == (58, 96, 40, 10)


def test_overlay_stacks_children_at_same_origin() -> None:
    doc = Document.create(500, 300)
    section = add_section(doc, name="over", layout="overlay", padding=12)
    add_rect(doc, x=0, y=0, width=60, height=20, parent=section.id, name="o0")
    add_rect(doc, x=0, y=0, width=100, height=40, parent=section.id, name="o1")
    result = reflow_layout(doc)
    placed = result["placed"][0]  # type: ignore[index]
    assert placed["width"] == 124
    assert placed["height"] == 64
    assert _bbox(doc, "o0") == (60, 60, 60, 20)
    assert _bbox(doc, "o1") == (60, 60, 100, 40)


def test_auto_float_packs_sections_side_by_side_and_avoids_header() -> None:
    doc = Document.create(700, 400)
    header = add_text(
        doc,
        x=48,
        y=100,
        content="Title",
        name="header",
        style={"font-family": "Liberation Serif", "font-size": "34px"},
    )
    first = add_section(doc, name="first", layout="stack", gap=0, padding=10)
    add_rect(doc, x=0, y=0, width=120, height=60, parent=first.id)
    second = add_section(doc, name="second", layout="stack", gap=0, padding=10)
    add_rect(doc, x=0, y=0, width=120, height=60, parent=second.id)
    result = reflow_layout(doc)
    placed = {p["name"]: p for p in result["placed"]}  # type: ignore[union-attr]
    header_box = _bbox(doc, header.id)
    assert placed["first"]["x"] == 48
    assert placed["first"]["y"] == pytest.approx(header_box[1] + header_box[3] + 24)
    assert placed["second"]["x"] == pytest.approx(48 + 140 + 24)
    assert placed["second"]["y"] == placed["first"]["y"]


def test_canvas_grows_with_ground_and_attribution() -> None:
    doc = Document.create(400, 200)
    set_background(doc)
    credit = create_group(doc, name="credit")
    add_rect(doc, x=0, y=0, width=100, height=20, parent=credit.id, name="credit-rect")
    doc.resolve(credit.id).set("data-attribution", "1")
    credit_before = _bbox(doc, credit.id)
    for label in ("s1", "s2"):
        section = add_section(doc, name=label, layout="stack", gap=0, padding=10)
        add_rect(doc, x=0, y=0, width=130, height=100, parent=section.id, name=f"{label}-rect")
    result = reflow_layout(doc)
    assert result["grew"] is True
    assert result["canvas_height"] == 360
    assert doc.svg.get("height") == "360"
    assert doc.svg.get("viewBox") == "0 0 400 360"
    ground = next(e for e in doc.svg.iter() if e.get("data-ground") == "1")
    assert ground.get("height") == "360"
    credit_after = _bbox(doc, credit.id)
    assert credit_after[1] == pytest.approx(credit_before[1] + 160)


def test_canvas_growth_refused_and_capped() -> None:
    doc = Document.create(400, 200)
    section = add_section(doc, name="tall", layout="stack", gap=0, padding=10)
    add_rect(doc, x=0, y=0, width=130, height=300, parent=section.id)
    with pytest.raises(InvalidArgument, match="overflows"):
        reflow_layout(doc, allow_canvas_grow=False)
    set_layout_policy(doc, max_height=250)
    with pytest.raises(InvalidArgument, match="max_height"):
        reflow_layout(doc)


def test_grow_both_widens_canvas_for_wide_section() -> None:
    doc = Document.create(400, 300)
    set_layout_policy(doc, grow="both")
    section = add_section(doc, name="wide", layout="stack", padding=10, width=600)
    add_rect(doc, x=0, y=0, width=200, height=40, parent=section.id)
    result = reflow_layout(doc)
    assert result["canvas_width"] == 696
    assert result["width_delta"] == 296
    assert result["placed"][0]["width"] == 600  # type: ignore[index]


def test_pinned_section_stays_and_auto_flow_avoids_it() -> None:
    doc = Document.create(500, 400)
    pinned = add_section(
        doc,
        name="pinned",
        layout="stack",
        gap=0,
        padding=10,
        float="none",
        transform="translate(100,40)",
    )
    add_rect(doc, x=0, y=0, width=80, height=40, parent=pinned.id)
    auto = add_section(doc, name="auto", layout="stack", gap=0, padding=10, width=300)
    add_rect(doc, x=0, y=0, width=280, height=40, parent=auto.id)
    result = reflow_layout(doc)
    placed = {p["name"]: p for p in result["placed"]}  # type: ignore[union-attr]
    assert result["pinned"] == 1  # type: ignore[comparison-overlap]
    assert "pinned" not in placed
    pinned_box = _bbox(doc, pinned.id)
    auto_box = _bbox(doc, auto.id)
    assert placed["auto"]["y"] == pytest.approx(pinned_box[1] + pinned_box[3] + 24)
    assert auto_box[1] == pytest.approx(placed["auto"]["y"] + 10)
    # pinned section keeps its transform position
    assert _bbox(doc, pinned.id)[0] == pytest.approx(110)


def test_pin_node_keeps_child_out_of_flow() -> None:
    doc = Document.create(400, 300)
    section = add_section(doc, name="body", layout="stack", gap=10, padding=10)
    add_rect(doc, x=0, y=0, width=60, height=20, parent=section.id, name="flow")
    add_rect(doc, x=20, y=30, width=40, height=15, parent=section.id, name="stay")
    pin_node(doc, "stay")
    result = reflow_layout(doc)
    placed = result["placed"][0]  # type: ignore[index]
    assert placed["height"] == 40  # padding 10 + 20 + padding 10
    assert _bbox(doc, "flow") == (58, 58, 60, 20)
    # the pinned child keeps its local coordinates (added to the section's 48,48 origin)
    assert _bbox(doc, "stay") == (68, 78, 40, 15)
    pin_node(doc, "stay", pinned=False)
    reflow_layout(doc)
    assert _bbox(doc, "stay")[1] == pytest.approx(88)


def test_text_participates_in_layout_with_measured_height() -> None:
    doc = Document.create(500, 400)
    section = add_section(doc, name="body", layout="stack", gap=10, padding=10)
    text = add_text(
        doc,
        x=0,
        y=0,
        content="Hello",
        parent=section.id,
        name="hello",
        style={"font-family": "Liberation Serif", "font-size": "30px"},
    )
    add_rect(doc, x=0, y=0, width=50, height=20, parent=section.id, name="after")
    reflow_layout(doc)
    text_box = _bbox(doc, text.id)
    after_box = _bbox(doc, "after")
    assert text_box[0] == 58
    assert after_box[0] == 58
    assert after_box[1] == pytest.approx(text_box[1] + text_box[3] + 10)


def test_nested_sections() -> None:
    doc = Document.create(600, 400)
    outer = add_section(doc, name="outer", layout="stack", gap=10, padding=10)
    inner = add_section(doc, name="inner", layout="row", gap=5, padding=5, parent=outer.id)
    add_rect(doc, x=0, y=0, width=40, height=20, parent=inner.id, name="i0")
    add_rect(doc, x=0, y=0, width=40, height=20, parent=inner.id, name="i1")
    add_rect(doc, x=0, y=0, width=60, height=20, parent=outer.id, name="o0")
    result = reflow_layout(doc)
    outer_placed = result["placed"][0]  # type: ignore[index]
    assert outer_placed["width"] == 115
    assert outer_placed["height"] == 80
    assert _bbox(doc, "i0") == (63, 63, 40, 20)
    assert _bbox(doc, "i1") == (108, 63, 40, 20)
    assert _bbox(doc, "o0") == (58, 98, 60, 20)


def test_edit_section_policy_and_validation() -> None:
    doc = Document.create(500, 300)
    section = add_section(doc, name="body", width=200)
    edit_section(doc, "body", layout="row", gap=5, padding=5, width="auto", cols=2)
    assert doc.resolve(section.id).get("data-layout") == "row"
    assert doc.resolve(section.id).get("data-layout-width") is None
    policy = set_layout_policy(doc, margin=20, gap=10, max_width=800, max_height=800, grow="both")
    assert policy == {
        "margin": 20.0,
        "gap": 10.0,
        "max_width": 800.0,
        "max_height": 800.0,
        "grow": "both",
    }
    with pytest.raises(NodeNotFound):
        edit_section(doc, "missing", layout="row")
    with pytest.raises(InvalidArgument, match="requires an explicit height"):
        add_section(doc, fit="fixed")
    with pytest.raises(InvalidArgument, match="margin must be positive"):
        set_layout_policy(doc, margin=0)


def test_text_wraps_to_section_width_into_tspans() -> None:
    doc = Document.create(500, 400)
    section = add_section(doc, name="body", layout="stack", gap=10, padding=10, width=200)
    text = add_text(
        doc,
        x=0,
        y=0,
        content="alpha beta gamma delta epsilon zeta",
        parent=section.id,
        name="prose",
        style={"font-family": "DejaVu Serif", "font-size": "30px"},
    )
    add_rect(doc, x=0, y=0, width=50, height=20, parent=section.id, name="after")
    result = reflow_layout(doc)
    element = doc.resolve(text.id)
    lines = [child for child in element if str(child.tag).rsplit("}", 1)[-1] == "tspan"]
    assert len(lines) >= 2
    assert all(
        len("".join(str(part) for part in line.itertext())) * 30 * 0.5 <= 180.01 for line in lines
    )
    text_box = _bbox(doc, text.id)
    assert text_box[2] <= 180.01
    assert text_box[3] > 30 * 1.2  # taller than one line
    after_box = _bbox(doc, "after")
    assert after_box[1] == pytest.approx(text_box[1] + text_box[3] + 10)
    assert result["placed"][0]["width"] == 200  # type: ignore[index]
    report = audit_document(doc)
    assert report["ok"] is True
    assert report["metrics"]["text_runs"] == 1  # type: ignore[index]
    # idempotent across a second reflow
    once = doc.to_svg()
    second = reflow_layout(doc)
    assert second["placed"] == result["placed"]
    assert doc.to_svg() == once


def test_text_rewraps_when_section_width_changes() -> None:
    doc = Document.create(900, 400)
    section = add_section(doc, name="body", layout="stack", padding=10, width=200)
    text = add_text(
        doc,
        x=0,
        y=0,
        content="one two three four five six seven eight nine ten",
        parent=section.id,
        name="prose",
        style={"font-family": "DejaVu Serif", "font-size": "30px"},
    )
    reflow_layout(doc)
    assert any(str(child.tag).endswith("tspan") for child in doc.resolve(text.id))
    edit_section(doc, "body", width=760)
    reflow_layout(doc)
    element = doc.resolve(text.id)
    assert not any(str(child.tag).endswith("tspan") for child in element)
    assert element.get("data-layout-full-text") is None
    assert _bbox(doc, text.id)[2] <= 740


def test_reflow_updates_explicit_css_transform_origin() -> None:
    doc = Document.create(500, 400)
    section = add_section(doc, name="body", layout="stack", gap=0, padding=10)
    add_rect(doc, x=0, y=0, width=60, height=20, parent=section.id, name="bar")
    add_animation(
        doc,
        targets="bar",
        duration=2.0,
        easing="linear",
        iterations="infinite",
        direction="alternate",
        transform_origin=[30, 20],
        keyframes=[
            {"offset": 0, "properties": {"transform": "scaleY(1)"}},
            {"offset": 1, "properties": {"transform": "scaleY(2)"}},
        ],
    )
    assert "transform-origin:30px 20px" in doc.motion_css()
    reflow_layout(doc)
    # layout moved the child within its section by (10, 10); the pivot follows it.
    assert "transform-origin:40px 30px" in doc.motion_css()
    assert _bbox(doc, "bar")[:2] == (58, 58)


def test_reflow_updates_center_transform_origin_for_moved_node() -> None:
    doc = Document.create(500, 400)
    section = add_section(doc, name="body", layout="stack", gap=0, padding=10)
    add_rect(doc, x=0, y=0, width=60, height=20, parent=section.id, name="bar")
    add_animation(
        doc,
        targets="bar",
        duration=2.0,
        easing="linear",
        iterations="infinite",
        direction="alternate",
        transform_origin="center",
        keyframes=[
            {"offset": 0, "properties": {"transform": "scale(1)"}},
            {"offset": 1, "properties": {"transform": "scale(1.2)"}},
        ],
    )
    assert "transform-origin:30px 10px" in doc.motion_css()
    reflow_layout(doc)
    # own-space move of (10, 10) shifts the resolved box centre to (40, 20)
    assert "transform-origin:40px 20px" in doc.motion_css()
