"""Straight arrows: one editable node (shaft + head) with its parameters stored beside it."""

from __future__ import annotations

import json

import pytest

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument, NodeNotFound
from svg_mcp.query import find, get_bbox


def _doc() -> Document:
    return Document.create(400, 300)


def _arrow(doc: Document, **overrides: object) -> str:
    values: dict[str, object] = {
        "start": (10.0, 50.0),
        "end": (110.0, 50.0),
        "style": {"stroke": "#123456", "stroke-width": 4},
    }
    values.update(overrides)
    return ops.add_arrow(doc, **values).id  # type: ignore[arg-type]  # test facade


def test_arrow_is_one_path_with_a_shaft_and_a_filled_head() -> None:
    doc = _doc()
    ref = ops.add_arrow(
        doc, start=(10, 50), end=(110, 50), style={"stroke": "#123456", "stroke-width": 4}
    )
    element = doc.resolve(ref.id)

    assert element.TAG == "path"
    d = element.get("d")
    assert d.count("M") == 2 and d.endswith("Z")  # shaft segment + closed head triangle
    # default head: 5x stroke width long, 3x wide -> base at x=90, half width 6
    assert "90 44" in d and "90 56" in d
    # the shaft stops inside the head (no seam, no overshoot)
    assert "L 94 50" in d
    # the head is filled with the stroke colour, so a plain arrow is one solid colour
    assert element.style.get("fill") == "#123456"
    assert element.style.get("stroke") == "#123456"
    assert element.style.get("stroke-linejoin") == "round"


def test_arrow_spec_is_stored_for_re_editing() -> None:
    doc = _doc()
    element = doc.resolve(_arrow(doc, head_length=18, head_width=10))
    spec = json.loads(element.get("data-arrow-spec"))
    assert spec == {
        "start": [10.0, 50.0],
        "end": [110.0, 50.0],
        "head_length": 18.0,
        "head_width": 10.0,
    }


def test_an_explicit_fill_none_gives_an_open_head() -> None:
    doc = _doc()
    style = {"stroke": "#123456", "stroke-width": 3, "fill": "none"}
    element = doc.resolve(_arrow(doc, style=style))
    assert element.style.get("fill") == "none"


def test_a_default_arrow_is_black_and_stroked() -> None:
    doc = _doc()
    element = doc.resolve(ops.add_arrow(doc, start=(0, 0), end=(50, 0)).id)
    assert element.style.get("stroke") == "#000000"
    assert element.style.get("fill") == "#000000"
    assert element.style.get("stroke-width") == "1"


def test_a_head_longer_than_the_shaft_is_refused() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument, match="swallow the shaft"):
        ops.add_arrow(
            doc,
            start=(0, 0),
            end=(20, 0),
            head_length=25,
            head_width=8,
            style={"stroke": "#000", "stroke-width": 1},
        )


def test_a_zero_length_arrow_is_refused() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument, match="distinct start and end"):
        ops.add_arrow(doc, start=(5, 5), end=(5, 5), style={"stroke": "#000", "stroke-width": 1})


def test_edit_arrow_re_aims_the_tip() -> None:
    doc = _doc()
    target = _arrow(doc)
    before = get_bbox(doc, target)

    ops.edit_arrow(doc, target, end=(60.0, 150.0))
    after = get_bbox(doc, target)
    element = doc.resolve(target)

    assert after is not None and before is not None
    assert after["height"] > 90  # now a vertical arrow
    assert after["width"] < before["width"]
    spec = json.loads(element.get("data-arrow-spec"))
    assert spec["end"] == [60.0, 150.0]
    assert spec["start"] == [10.0, 50.0]  # omitted end keeps its stored value


def test_edit_arrow_drives_the_default_head_from_the_stroke_width() -> None:
    doc = _doc()
    target = _arrow(doc)  # stroke width 4 -> default head 20 long
    ops.edit_arrow(doc, target, style={"stroke-width": 8})
    d = doc.resolve(target).get("d")
    assert "70 38" in d and "70 62" in d  # base at 110 - 40, half width 12


def test_an_explicit_head_keeps_its_size_when_only_the_stroke_changes() -> None:
    doc = _doc()
    target = _arrow(doc, head_length=18, head_width=10)
    ops.edit_arrow(doc, target, style={"stroke-width": 8})
    d = doc.resolve(target).get("d")
    assert "92 45" in d and "92 55" in d  # base at 110 - 18, half width 5


def test_edit_arrow_refuses_a_plain_path() -> None:
    doc = _doc()
    ref = ops.add_path(doc, d="M 0 0 L 10 10", style={"stroke": "#000", "stroke-width": 1})
    with pytest.raises(InvalidArgument, match="not a parametric arrow"):
        ops.edit_arrow(doc, ref.id, end=(20.0, 20.0))


def test_edit_arrow_on_a_missing_node_is_a_not_found() -> None:
    doc = _doc()
    with pytest.raises(NodeNotFound):
        ops.edit_arrow(doc, "no-such-node", end=(1.0, 1.0))


def test_editing_the_raw_path_demotes_the_arrow() -> None:
    doc = _doc()
    target = _arrow(doc)
    ops.edit_path(doc, target, d="M 0 0 L 5 5")
    assert doc.resolve(target).get("data-arrow-spec") is None
    with pytest.raises(InvalidArgument, match="not a parametric arrow"):
        ops.edit_arrow(doc, target, end=(40.0, 40.0))


def test_bulk_add_is_atomic() -> None:
    doc = _doc()
    good = ops.arrows.ArrowSpec(start=(0, 0), end=(60, 0))
    bad = ops.arrows.ArrowSpec(start=(0, 0), end=(10, 0), head_length=30)
    with pytest.raises(InvalidArgument, match="swallow the shaft"):
        ops.add_arrows(doc, specs=[good, bad], style={"stroke": "#000", "stroke-width": 2})
    assert find(doc, types=["path"]) == []  # nothing was half-added
