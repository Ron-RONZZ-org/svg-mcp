"""Semantic round-trip stamps on math and 3D solids.

A canvas/re-import consumer should be able to tell a typeset formula or a wireframe solid from a
plain path: both carry the construction parameters beside the flattened geometry, and the
accessible label names the formula/solid.
"""

from __future__ import annotations

import json

import pytest

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.ops.math import add_math
from svg_mcp.ops.solids import add_box3d, add_cone3d, add_cylinder3d, add_sphere3d
from svg_mcp.query.inspect import get_params
from svg_mcp.serialize import export_svg
from svg_mcp.validate import validate_svg_text

pytestmark = pytest.mark.skipif(
    __import__("importlib").util.find_spec("matplotlib") is None,
    reason="the math extra is not installed",
)


def test_math_carries_its_source_tex_and_size_through_export() -> None:
    doc = Document.create(400, 200)
    ref = add_math(doc, tex=r"$F = m a$", x=20, y=80, size=24, name="newton")
    element = doc.resolve(ref.id)
    assert element.get("data-math") == "1"
    assert element.get("aria-label") == "F = m a"
    spec = json.loads(str(element.get("data-math-spec")))
    assert spec == {"tex": "F = m a", "size": 24.0}

    svg = export_svg(doc)
    assert "data-math-spec" in svg
    assert 'aria-label="F = m a"' in svg
    assert not [issue for issue in validate_svg_text(svg) if issue.severity == "error"]

    imported = ops.load_svg_document(svg=svg)
    params = get_params(imported, "newton")
    assert params["kind"] == "math"
    assert params["parametric"] is True
    assert params["params"] == {"tex": "F = m a", "size": 24.0}


def test_a_solid_is_one_grouped_object_with_its_construction_params() -> None:
    doc = Document.create(300, 300)
    result = add_box3d(
        doc,
        origin=(0.0, 0.0, 0.0),
        u=(60.0, 0.0, 0.0),
        v=(0.0, 40.0, 0.0),
        w=(0.0, 0.0, 50.0),
        origin_screen=(100.0, 200.0),
        name_prefix="cube",
    )
    group = doc.resolve(str(result["group"]))
    assert group.get("data-solid") is not None
    assert group.get("aria-label") == "box3d cube"
    assert all(doc.resolve(node).getparent() is group for node in result["nodes"])
    assert all(doc.resolve(node).get("data-solid-part") for node in result["nodes"])

    spec = json.loads(str(group.get("data-solid")))
    assert spec["kind"] == "box3d"
    assert spec["params"]["u"] == [60.0, 0.0, 0.0]

    svg = export_svg(doc)
    assert not [issue for issue in validate_svg_text(svg) if issue.severity == "error"]
    imported = ops.load_svg_document(svg=svg)
    params = get_params(imported, "cube")
    assert params["kind"] == "solid"
    assert params["parametric"] is True
    assert params["params"]["kind"] == "box3d"


def test_every_solid_kind_is_stamped() -> None:
    doc = Document.create(300, 300)
    box = add_sphere3d(
        doc, center=(0.0, 0.0, 0.0), radius=40.0, origin_screen=(150, 150), name_prefix="ball"
    )
    cone = add_cone3d(
        doc,
        base_center=(0.0, 0.0, 0.0),
        radius=40.0,
        apex=(0.0, 0.0, 80.0),
        origin_screen=(60, 200),
        name_prefix="hat",
    )
    cylinder = add_cylinder3d(
        doc,
        base_center=(0.0, 0.0, 0.0),
        radius=40.0,
        height=80.0,
        origin_screen=(220, 200),
        name_prefix="can",
    )
    kinds = {
        name: json.loads(str(doc.resolve(str(result["group"])).get("data-solid")))["kind"]
        for name, result in (("ball", box), ("hat", cone), ("can", cylinder))
    }
    assert kinds == {"ball": "sphere3d", "hat": "cone3d", "can": "cylinder3d"}
