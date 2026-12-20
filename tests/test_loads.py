"""Load arrows anchored to the deformed member, and the path_point query behind them."""

from __future__ import annotations

import math

import pytest

from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.construct import add_circle, add_path, add_rect, add_text
from svg_mcp.ops.loads import add_loads
from svg_mcp.query.anchors import path_point


def _beam_doc(doc: Document | None = None) -> Document:
    doc = doc or Document.create(400, 300)
    add_path(
        doc,
        d="M 30 150 Q 100 190 170 150",
        name="deformed-beam",
        style={"fill": "none", "stroke": "#f4f9fd", "stroke-width": 10},
    )
    return doc


def test_path_point_centerline_and_surface_on_a_straight_member() -> None:
    doc = Document.create(400, 300)
    add_path(
        doc,
        d="M 20 100 L 220 100",
        name="deformed-beam",
        style={"fill": "none", "stroke": "#f4f9fd", "stroke-width": 10},
    )
    centre = path_point(doc, "deformed-beam", x=120)
    assert centre["points"] == [{"x": 120.0, "y": 100.0}]
    assert centre["stroke_width"] == 10.0

    top = path_point(doc, "deformed-beam", x=120, offset="surface")
    assert top["points"] == [{"x": 120.0, "y": 95.0}]

    # An arrow travelling upward lands on the underside.
    below = path_point(doc, "deformed-beam", x=120, offset="surface", direction=[0, -1])
    assert below["points"] == [{"x": 120.0, "y": 105.0}]


def test_path_point_follows_a_curved_outline() -> None:
    doc = _beam_doc()
    # Q (30,150) -> (170,150) with control (100,190): midpoint y = 170.
    hit = path_point(doc, "deformed-beam", x=100, offset="surface")
    assert hit["points"][0]["x"] == 100.0
    assert hit["points"][0]["y"] < 170.0  # surface is above the centreline
    assert 164.0 < hit["points"][0]["y"] < 170.0


def test_path_point_needs_exactly_one_of_x_or_y() -> None:
    doc = _beam_doc()
    with pytest.raises(InvalidArgument):
        path_point(doc, "deformed-beam")
    with pytest.raises(InvalidArgument):
        path_point(doc, "deformed-beam", x=1, y=2)


def test_path_point_rejects_text_and_reports_world_coordinates() -> None:
    doc = Document.create(400, 300)
    add_text(doc, x=10, y=40, content="label", name="lab")
    with pytest.raises(InvalidArgument):
        path_point(doc, "lab", x=10)

    member = add_rect(
        doc,
        x=0,
        y=0,
        width=100,
        height=20,
        name="deformed-slab",
        style={"fill": "none", "stroke": "#f4f9fd", "stroke-width": 4},
    )
    from svg_mcp.ops.modify import translate_node

    translate_node(doc, member.id, dx=50, dy=30)
    top = path_point(doc, "deformed-slab", x=100, offset="surface")
    # world top edge of the translated rect: y = 30 - half stroke (2) = 28
    assert top["points"] == [{"x": 100.0, "y": 28.0}]


def test_add_loads_lands_every_tip_on_the_deformed_surface() -> None:
    doc = _beam_doc()
    result = add_loads(
        doc,
        positions=[50, 70, 100, 130, 150],
        length=40,
        head_size=22,
        head_width=18,
    )
    assert result["target"]["name"] == "deformed-beam"
    arrows = result["arrows"]
    assert len(arrows) == 5
    assert result["tail_line_id"] is not None
    # A vertical arrow keeps its requested x exactly, even on a curved member.
    assert [arrow["tip"][0] for arrow in arrows] == [50.0, 70.0, 100.0, 130.0, 150.0]
    for arrow in arrows:
        tip_x, tip_y = arrow["tip"]
        tail_x, tail_y = arrow["tail"]
        # Equal-length arrows: tail is exactly ``length`` straight up from the tip.
        assert tail_x == tip_x
        assert math.isclose(tip_y - tail_y, 40.0, abs_tol=0.01)
        # The tip sits ON the surface: path_point agrees with it.
        check = path_point(doc, "deformed-beam", x=tip_x, offset="surface")
        assert math.isclose(check["points"][0]["y"], tip_y, abs_tol=0.05)
    # Tails follow the member, not a straight line: middle tails are lower than end tails.
    assert arrows[2]["tail"][1] > arrows[0]["tail"][1]


def test_surface_point_keeps_the_queried_x_at_a_polyline_vertex() -> None:
    doc = Document.create(400, 300)
    add_path(
        doc,
        d="M 100 100 C 110 130 130 130 140 100",
        name="deformed-beam",
        style={"fill": "none", "stroke": "#f4f9fd", "stroke-width": 10},
    )
    # x = 120 is the curve's midpoint (a sampled polyline vertex); the offset segment's x range
    # would otherwise miss the line, so the surface point must keep x = 120.
    hit = path_point(doc, "deformed-beam", x=120, offset="surface")
    assert hit["points"][0]["x"] == 120.0


def test_add_loads_count_and_inset() -> None:
    doc = _beam_doc()
    result = add_loads(doc, count=4, inset=10, length=30)
    tips = [arrow["tip"][0] for arrow in result["arrows"]]
    assert len(tips) == 4
    assert tips[0] > 30.0 and tips[-1] < 170.0  # inset from the path's x extent


def test_add_loads_defaults_to_the_deformed_node_and_errors_when_ambiguous() -> None:
    doc = _beam_doc()
    add_path(
        doc,
        d="M 30 150 L 170 150",
        name="original-beam",
        style={"fill": "none", "stroke": "#f4f9fd", "stroke-width": 4, "stroke-dasharray": "12 9"},
    )
    result = add_loads(doc, positions=[100], length=30)
    assert result["target"]["name"] == "deformed-beam"

    add_path(doc, d="M 300 100 L 380 100", name="deformed-other", style={"fill": "none"})
    with pytest.raises(InvalidArgument, match="deformed-other"):
        add_loads(doc, positions=[100], length=30)


def test_add_loads_is_reissued_not_stacked() -> None:
    doc = _beam_doc()
    first = add_loads(doc, positions=[60, 100, 140], length=30)
    assert first["group"]["name"] == "loads"
    second = add_loads(doc, positions=[100], length=30)
    groups = [node for node in doc.svg.descendants() if getattr(node, "label", None) == "loads"]
    assert len(groups) == 1
    assert second["group"]["id"] != first["group"]["id"]
    # The replaced group's children are gone.
    ids = {node.get("id") for node in doc.svg.descendants()}
    assert first["ids"][0] not in ids


def test_add_loads_point_mode_on_a_node_and_a_lateral_joint() -> None:
    doc = Document.create(400, 300)
    add_circle(
        doc,
        cx=200,
        cy=120,
        r=12,
        name="node-c",
        style={"fill": "#f4f9fd", "stroke": "none"},
    )
    node = add_loads(doc, kind="point", target="node-c", length=60)
    assert node["arrows"][0]["tip"] == [200.0, 108.0]  # top of the circle
    assert node["arrows"][0]["tail"] == [200.0, 48.0]
    assert node["tail_line_id"] is None

    add_rect(
        doc,
        x=100,
        y=200,
        width=22,
        height=22,
        name="joint-l",
        style={"fill": "#f4f9fd", "stroke": "none"},
    )
    joint = add_loads(doc, kind="point", target="joint-l", direction=[1, 0], length=50)
    assert joint["arrows"][0]["tip"] == [100.0, 211.0]  # left edge, at the joint centre y
    assert joint["arrows"][0]["tail"] == [50.0, 211.0]


def test_add_loads_normal_arrows_are_perpendicular_to_a_sloped_member() -> None:
    doc = Document.create(400, 300)
    add_path(
        doc,
        d="M 100 100 L 200 200",
        name="deformed-brace",
        style={"fill": "none", "stroke": "#f4f9fd", "stroke-width": 8},
    )
    result = add_loads(doc, normal=True, positions=[150], length=30, axis="x")
    dx, dy = result["arrows"][0]["direction"]
    # The member runs at 45 degrees (1,1); its downward-facing normal is (-1,1)/sqrt(2).
    assert math.isclose(dx, -1 / math.sqrt(2), abs_tol=1e-3)
    assert math.isclose(dy, 1 / math.sqrt(2), abs_tol=1e-3)


def test_add_loads_rejects_a_position_that_misses_the_target_and_leaves_no_partial() -> None:
    doc = _beam_doc()
    with pytest.raises(InvalidArgument, match="does not meet target"):
        add_loads(doc, positions=[100, 500], length=30)
    # Nothing was inserted for the failed call.
    assert not [node for node in doc.svg.descendants() if getattr(node, "label", None) == "loads"]
