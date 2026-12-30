"""Import/adapt tooling: style queries, bulk restyling, canvas, text, markers, sanitisation."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.attribution import add_attribution
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.background import set_background
from svg_mcp.ops.construct import add_text, add_text_run, sanitize_svg_text
from svg_mcp.ops.themes import load_theme
from svg_mcp.query import get_bbox
from svg_mcp.query.select import canonical_paint, find
from svg_mcp.render.crop import crop_svg
from svg_mcp.serialize import export_svg
from svg_mcp.typeset import measure_text

WIKI_FILE = "https://librescience.org/wiki/File:Test.svg"
CC = "https://creativecommons.org/licenses/by-sa/4.0/"


def _doc(width: float = 400, height: float = 300) -> Document:
    doc = Document.create(width, height)
    load_theme(doc, "house", variant="dark")
    return doc


# --- find style predicates -------------------------------------------------


def test_find_matches_canonical_paint_and_stroke_width() -> None:
    assert canonical_paint("#ABC") == canonical_paint("#aabbcc") == "#aabbcc"
    doc = _doc()
    black = ops.add_rect(doc, x=0, y=0, width=10, height=10, style={"fill": "#000000"})
    grey = ops.add_rect(
        doc, x=20, y=0, width=10, height=10, style={"fill": "rgb(255,255,255)", "stroke-width": 3}
    )
    assert [row["id"] for row in find(doc, fill="#000")] == [black.id]
    assert [row["id"] for row in find(doc, fill="#FFFFFF")] == [grey.id]
    assert [row["id"] for row in find(doc, paint="#fff")] == [grey.id]
    assert [row["id"] for row in find(doc, stroke_width={"gt": 2})] == [grey.id]
    assert find(doc, stroke_width={"lt": 1}) == []
    row = find(doc, fill="#000")[0]
    assert {"id", "tag", "name", "parent", "fill", "stroke", "stroke_width"} <= set(row)


def test_find_attrs_globs_and_defs_opt_in() -> None:
    doc = _doc()
    shape = ops.add_rect(doc, x=0, y=0, width=10, height=10, style={"fill": "none"})
    ops.restyle(doc, shape.id, {"marker-end": "url(#dot)"})
    assert [row["id"] for row in find(doc, attrs={"marker-end": "url(#*)"})] == [shape.id]

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
        '<defs><linearGradient id="g">'
        '<stop id="s" offset="0" stop-color="#000000"/></linearGradient>'
        '<marker id="m"><path id="mp" d="M0,0L1,1" fill="#000000"/></marker></defs>'
        '<rect id="r" width="10" height="10" fill="#000000"/></svg>'
    )
    imported = ops.load_svg_document(svg=svg)
    default_ids = {row["id"] for row in find(imported, fill="#000000")}
    assert default_ids == {"r"}
    with_defs = {row["id"] for row in find(imported, fill="#000000", include_defs=True)}
    assert {"r", "mp"} <= with_defs
    stops = find(imported, types=["stop"], include_defs=True)
    assert [row["id"] for row in stops] == ["s"]


# --- restyle_matching -------------------------------------------------------


def test_restyle_matching_maps_paint_sets_and_removes() -> None:
    doc = _doc()
    a = ops.add_rect(doc, x=0, y=0, width=10, height=10, style={"fill": "#000000"})
    b = ops.add_rect(
        doc,
        x=20,
        y=0,
        width=10,
        height=10,
        style={"fill": "#000000", "stroke": "#000000"},
    )
    dry = ops.restyle_matching(
        doc, where={"paint": "#000000"}, paint_map={"#000": "#f4f9fd"}, dry_run=True
    )
    assert dry["matched"] == 2 and dry["changed"] == 2 and dry["dry_run"] is True
    assert "fill:#000000" in doc.resolve(a.id).get("style")

    changed = ops.restyle_matching(doc, where={"paint": "#000000"}, paint_map={"#000": "#f4f9fd"})
    assert changed["changed"] == 2
    assert "fill:#f4f9fd" in doc.resolve(a.id).get("style")
    b_style = doc.resolve(b.id).get("style") or ""
    assert "fill:#f4f9fd" in b_style and "stroke:#f4f9fd" in b_style

    ops.restyle_matching(doc, targets=[a.id], set_style={"stroke": "#b8c4cc"}, remove=["fill"])
    assert "fill" not in (doc.resolve(a.id).get("style") or "")
    assert "stroke:#b8c4cc" in doc.resolve(a.id).get("style")


def test_restyle_matching_reaches_defs_stops_only_with_include_defs() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
        '<defs><linearGradient id="g">'
        '<stop id="s" offset="0" stop-color="#000000"/></linearGradient></defs>'
        '<rect id="r" width="10" height="10" fill="url(#g)"/></svg>'
    )
    doc = ops.load_svg_document(svg=svg)
    ops.restyle_matching(doc, where={"paint": "#000000"}, paint_map={"#000000": "#ffffff"})
    assert "#000000" in export_svg(doc)  # stop untouched without include_defs
    res = ops.restyle_matching(
        doc,
        where={"paint": "#000000"},
        paint_map={"#000000": "#ffffff"},
        include_defs=True,
    )
    assert res["changed"] == 1
    assert "#ffffff" in export_svg(doc)


def test_restyle_matching_refuses_geometry_and_bad_predicates() -> None:
    doc = _doc()
    rect = ops.add_rect(doc, x=0, y=0, width=10, height=10)
    for key in ("d", "transform", "id", "href", "data-x"):
        with pytest.raises(InvalidArgument, match="non-presentation"):
            ops.restyle_matching(doc, targets=[rect.id], remove=[key])
    with pytest.raises(InvalidArgument, match="unknown where predicate"):
        ops.restyle_matching(doc, where={"bogus": 1})
    with pytest.raises(InvalidArgument):
        ops.restyle_matching(doc)
    with pytest.raises(InvalidArgument):
        ops.restyle_matching(doc, where={"fill": "#000"}, targets=[rect.id])


# --- set_canvas -------------------------------------------------------------


def test_set_canvas_extend_centres_and_repaints_ground() -> None:
    doc = _doc(541, 601)
    set_background(doc, color="#123456")
    result = ops.set_canvas(doc, width=1180, height=649, anchor="center")
    assert result["viewBox"] == f"{-(1180 - 541) / 2:g} {-(649 - 601) / 2:g} 1180 649"
    assert doc.viewbox() == (-(1180 - 541) / 2, -(649 - 601) / 2, 1180, 649)
    ground = doc.resolve(str(result["ground_id"]))
    assert float(ground.get("width")) == 1180 and float(ground.get("height")) == 649
    assert "#123456" in (ground.get("style") or "") or ground.get("fill") == "#123456"

    doc2 = Document.create(100, 100)
    assert (
        ops.set_canvas(doc2, width=200, height=100, anchor="top-left")["viewBox"] == "0 0 200 100"
    )


def test_set_canvas_explicit_viewbox_and_scale() -> None:
    doc = Document.create(100, 100)
    assert ops.set_canvas(doc, viewbox="-50 -20 300 200")["viewBox"] == "-50 -20 300 200"
    assert (doc.svg.get("width"), doc.svg.get("height")) == ("300", "200")
    scaled = ops.set_canvas(doc, width=600, height=400, mode="scale")
    assert scaled["viewBox"] == "-50 -20 300 200"
    assert (scaled["width"], scaled["height"]) == ("600", "400")
    with pytest.raises(InvalidArgument):
        ops.set_canvas(doc, mode="scale")
    with pytest.raises(InvalidArgument, match="anchor"):
        ops.set_canvas(doc, width=10, height=10, anchor="bottom")
    with pytest.raises(InvalidArgument):
        ops.set_canvas(doc, width=10, height=10, mode="bogus")


# --- edit_texts -------------------------------------------------------------


def test_edit_texts_batch_updates_and_is_atomic() -> None:
    doc = _doc()
    t1 = add_text(doc, x=10, y=30, content="one", name="t1")
    t2 = add_text(doc, x=10, y=60, content="two", name="t2")
    refs = ops.edit_texts(
        doc,
        [
            ops.TextEdit(target=t1.id, x=20, y=40, content="ONE"),
            ops.TextEdit(target=t2.id, style={"fill": "#ff0000"}),
        ],
    )
    assert [ref.id for ref in refs] == [t1.id, t2.id]
    assert doc.resolve(t1.id).get("x") == "20"
    assert "".join(doc.resolve(t1.id).itertext()) == "ONE"
    assert "#ff0000" in doc.resolve(t2.id).get("style")

    rect = ops.add_rect(doc, x=0, y=0, width=5, height=5)
    with pytest.raises(InvalidArgument, match="not text"):
        ops.edit_texts(
            doc,
            [
                ops.TextEdit(target=t1.id, content="CHANGED"),
                ops.TextEdit(target=rect.id, content="nope"),
            ],
        )
    assert "".join(doc.resolve(t1.id).itertext()) == "ONE"  # nothing applied


# --- bake_transforms + text bbox -------------------------------------------


def test_bake_transforms_moves_text_tspan_and_shapes() -> None:
    doc = _doc(400, 200)
    text = add_text(doc, x=10, y=30, content="hi")
    tspan = add_text_run(doc, parent=text.id, text="there", x=12, y=32)
    ops.translate_node(doc, text.id, dx=5, dy=7)  # composed BEFORE translate? simple translate
    ops.set_transform(doc, text.id, "translate(5,7)")
    result = ops.bake_transforms(doc, text_only=True)
    assert result["baked"] == 1
    assert doc.resolve(text.id).get("transform") is None
    assert float(doc.resolve(text.id).get("x")) == 15
    assert float(doc.resolve(text.id).get("y")) == 37
    assert float(doc.resolve(tspan.id).get("x")) == 17
    assert float(doc.resolve(tspan.id).get("y")) == 39

    rect = ops.add_rect(doc, x=1, y=2, width=10, height=10)
    ops.set_transform(doc, rect.id, "translate(20,-2)")
    ops.bake_transforms(doc, targets=[rect.id])
    assert float(doc.resolve(rect.id).get("x")) == 21
    assert float(doc.resolve(rect.id).get("y")) == 0
    assert doc.resolve(rect.id).get("transform") is None


def test_bake_transforms_skips_rotation_and_paths_with_reason() -> None:
    doc = _doc()
    rect = ops.add_rect(doc, x=0, y=0, width=10, height=10)
    ops.set_transform(doc, rect.id, "rotate(45)")
    path = ops.add_path(doc, d="M0,0L10,10")
    ops.set_transform(doc, path.id, "translate(3,3)")
    result = ops.bake_transforms(doc, targets=[rect.id, path.id])
    assert result["baked"] == 0
    reasons = {item["id"]: item["reason"] for item in result["skipped"]}
    assert reasons[rect.id] == "non-translation transform"
    assert "no translatable" in reasons[path.id]


def test_group_bbox_includes_transformed_text_and_generic_fonts() -> None:
    # Generic CSS families resolve to installed faces for measurement.
    width, height = measure_text("CNS", font_family="sans-serif", font_size=14)
    assert width > 0 and height > 0

    doc = Document.create(300, 120)
    group = ops.create_group(doc, name="labels", transform="translate(20,10)")
    add_text(
        doc,
        x=10,
        y=40,
        content="Label",
        parent=group.id,
        style={"font-family": "sans-serif", "font-size": "14px", "fill": "#f4f9fd"},
    )
    box = get_bbox(doc, group.id)
    assert box is not None
    assert box["x"] >= 20 + 10 - 1
    assert box["y"] >= 10 + 40 - 16
    assert audit_document(doc)["ok"] is True


# --- audit skips defs -------------------------------------------------------


def test_audit_ignores_marker_geometry_inside_defs() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
        '<defs><marker id="m" orient="auto">'
        '<path id="mp" d="M-2,-2L2,2L-2,2Z" fill="#000000"/></marker></defs>'
        '<rect id="r" x="10" y="10" width="20" height="20" fill="#000000"/></svg>'
    )
    doc = ops.load_svg_document(svg=svg)
    audit = audit_document(doc)
    assert audit["ok"] is True
    assert not any(error["code"] == "shape-outside-canvas" for error in audit["errors"])


# --- import sanitisation ----------------------------------------------------


def test_import_tolerates_xml_declaration_and_strips_doctype(tmp_path: Path) -> None:
    source = (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
        '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80">'
        '<rect id="r" x="1" y="1" width="10" height="10" fill="#abcdef"/></svg>'
    )
    inline = ops.load_svg_document(svg=source)
    assert inline.svg.getElementById("r") is not None
    assert any("DOCTYPE stripped" in note for note in inline.import_notes)

    target = tmp_path / "decl.svg"
    target.write_bytes(b"\xef\xbb\xbf" + source.encode("utf-8"))
    from_path = ops.load_svg_document(path=str(target))
    assert from_path.svg.getElementById("r") is not None
    assert "#abcdef" in export_svg(from_path)


def test_import_refuses_entity_declarations_and_strips_doctype_subset() -> None:
    with pytest.raises(InvalidArgument, match="ENTITY"):
        sanitize_svg_text('<!ENTITY x "boom"><svg/>')
    clean, notes = sanitize_svg_text(
        '<!DOCTYPE svg [<!ENTITY x "boom">]><svg xmlns="http://www.w3.org/2000/svg"/>'
    )
    assert "DOCTYPE" not in clean and "ENTITY" not in clean
    assert notes == ["DOCTYPE stripped during sanitisation"]
    clean_decl, _ = sanitize_svg_text("<?xml version='1.0'?><svg/>")
    assert clean_decl == "<svg/>"


# --- bake_markers -----------------------------------------------------------


def _marker_svg() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
        "<defs>"
        '<marker id="dot" refX="0" refY="0" markerUnits="strokeWidth" orient="auto">'
        '<circle r="2" cx="0" cy="0" fill="#000000"/></marker>'
        "</defs>"
        '<path id="line" d="M 10,10 L 50,10" stroke="#000000" stroke-width="2" '
        'fill="none" marker-start="url(#dot)" marker-end="url(#dot)"/>'
        '<polyline id="poly" points="10,50 30,50 50,50" stroke="#000000" stroke-width="1" '
        'fill="none" style="marker-mid:url(#dot)"/>'
        "</svg>"
    )


def test_bake_markers_materialises_instances_and_prunes_defs() -> None:
    doc = ops.load_svg_document(svg=_marker_svg())
    result = ops.bake_markers(doc)
    assert result["baked"] == 3  # start + end on the line, one mid on the polyline
    assert result["pruned"] == ["dot"]
    assert doc.svg.getElementById("dot") is None
    assert doc.svg.getElementById("line").get("style") is None
    groups = [element for element in doc.svg.iter() if element.get("data-baked-marker") == "dot"]
    assert len(groups) == 3
    anchors = [group.transform.apply_to_point((0, 0)) for group in groups]
    expected = [(10.0, 10.0), (50.0, 10.0), (30.0, 50.0)]
    for want in expected:
        assert any(
            math.hypot(float(a[0]) - want[0], float(a[1]) - want[1]) < 1e-6 for a in anchors
        ), anchors
    # stroke-width 2 scales the dot's radius 2 to 4 user units
    line_group = next(g for g in groups if float(g.transform.apply_to_point((0, 0))[0]) == 50)
    origin = line_group.transform.apply_to_point((0, 0))
    scale_probe = line_group.transform.apply_to_point((2, 0))
    assert math.hypot(scale_probe[0] - origin[0], scale_probe[1] - origin[1]) == pytest.approx(4.0)
    assert not any(item["reason"] for item in result["skipped"])
    # No marker references remain and the audit passes.
    assert "marker-" not in (doc.svg.tostring().decode("utf-8"))
    assert audit_document(doc)["ok"] is True


def test_bake_markers_reports_missing_reference() -> None:
    doc = ops.load_svg_document(
        svg=(
            '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
            '<path id="p" d="M0,0L10,0" stroke="#000" marker-end="url(#nope)"/></svg>'
        )
    )
    result = ops.bake_markers(doc)
    assert result["baked"] == 0
    assert result["skipped"] and "missing marker" in result["skipped"][0]["reason"]


# --- render crop/zoom -------------------------------------------------------


def test_crop_svg_rewrites_viewbox_for_crop_and_zoom() -> None:
    base = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" viewBox="0 0 200 100">'
        '<rect width="200" height="100" fill="red"/></svg>'
    )
    cropped = crop_svg(base, crop={"x": 10, "y": 20, "width": 50, "height": 40})
    assert 'viewBox="10 20 50 40"' in cropped
    assert 'width="50"' in cropped and 'height="40"' in cropped
    zoomed = crop_svg(base, zoom={"factor": 4})
    assert 'viewBox="75 37.5 50 25"' in zoomed
    offset_zoom = crop_svg(base, zoom={"factor": 2, "center": [0, 0]})
    assert 'viewBox="-50 -25 100 50"' in offset_zoom

    from svg_mcp.render.base import RenderRequest
    from svg_mcp.render.resvg_py import ResvgPyRenderer

    renderer = ResvgPyRenderer()
    rendered = renderer.render(RenderRequest(svg=cropped))
    assert (rendered.width, rendered.height) == (50, 40)
    zoomed_result = renderer.render(RenderRequest(svg=zoomed))
    assert (zoomed_result.width, zoomed_result.height) == (50, 25)
    with pytest.raises(InvalidArgument):
        crop_svg(base, crop={"x": 0, "y": 0, "width": 10, "height": 10}, zoom={"factor": 2})
    with pytest.raises(InvalidArgument):
        crop_svg(base, zoom={"factor": 0})


# --- regression replay: a small imported artwork adapted end to end ---------


def test_adapt_pipeline_replay(tmp_path: Path) -> None:
    source = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
        '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="160" viewBox="0 0 200 160">'
        '<defs><marker id="dot" refX="0" refY="0" orient="auto">'
        '<path d="M-2,0A2,2 0 1,1 2,0A2,2 0 1,1 -2,0Z" fill="#000000"/></marker></defs>'
        '<rect id="body" x="10" y="10" width="180" height="140" fill="#ffffff" stroke="#caa7a7"/>'
        '<path id="nerve" d="M30,30 L170,30" fill="none" stroke="#3aa0d2" stroke-width="1" '
        'marker-end="url(#dot)"/>'
        '<g id="labels" transform="translate(5,0)">'
        '<text id="label" x="30" y="100" transform="translate(-5,0)" '
        'style="font-family:DejaVu Sans;font-size:12px;fill:#000000">Nerve</text>'
        "</g>"
        "</svg>"
    )
    path = tmp_path / "adapt.svg"
    path.write_text(source, encoding="utf-8")
    doc = ops.load_svg_document(path=str(path))
    assert any("DOCTYPE stripped" in note for note in doc.import_notes)
    doc.import_notes.clear()
    load_theme(doc, "house", variant="dark")
    ops.set_background(doc)

    res = ops.restyle_matching(
        doc,
        where={"paint": "#000000"},
        paint_map={"#000000": "#f4f9fd"},
    )
    assert res["changed"] == 1  # the label's fill (the marker def is in <defs>)
    ops.restyle_matching(doc, where={"fill": "#ffffff"}, paint_map={"#ffffff": "#1d3a4c"})
    ops.restyle_matching(doc, where={"stroke": "#000000"}, paint_map={"#000000": "#f4f9fd"})
    ops.bake_transforms(doc, text_only=True)
    assert doc.resolve("label").get("transform") is None
    assert doc.resolve("label").get("x") == "25"
    baked = ops.bake_markers(doc)
    assert baked["baked"] == 1
    # The baked marker geometry is now ordinary artwork: recolour it like any other node.
    after_bake = ops.restyle_matching(
        doc, where={"paint": "#000000"}, paint_map={"#000000": "#f4f9fd"}
    )
    assert after_bake["changed"] >= 1
    canvas = ops.set_canvas(doc, width=400, height=240, anchor="center")
    assert canvas["viewBox"] == "-100 -40 400 240"
    add_attribution(
        doc,
        author="Rong Martin-Siebler ZHOU and Veramiko AI",
        file_url=WIKI_FILE,
        licence="CC BY-SA-4.0",
        licence_url=CC,
        lead="Adapted from Someone by",
    )
    audit = audit_document(doc)
    assert audit["ok"] is True, audit["errors"]
    assert not any(warning["code"] == "credit-size" for warning in audit["warnings"])
    svg = export_svg(doc)
    assert "#f4f9fd" in svg and "#1d3a4c" in svg
