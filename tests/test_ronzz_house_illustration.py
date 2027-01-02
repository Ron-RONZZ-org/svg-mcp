"""House illustration theme: dark variant, canvas-relative type, ground, theme-aware ink."""

from __future__ import annotations

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.labels import add_labels
from svg_mcp.ops.math import add_math
from svg_mcp.ops.typography import canvas_scale_size
from svg_mcp.schemas.labels import LabelSpec
from svg_mcp.serialize import export_svg
from svg_mcp.session import DocumentStore

TAG = "{http://www.w3.org/2000/svg}"


def _doc(width: float = 800, height: float = 600) -> tuple[str, Document]:
    return DocumentStore().create(width, height)


def _style(element: object) -> dict[str, str]:
    raw = str(getattr(element, "get", lambda _name: None)("style") or "")
    parsed: dict[str, str] = {}
    for part in raw.split(";"):
        if ":" in part:
            key, value = part.split(":", 1)
            parsed[key.strip()] = value.strip()
    return parsed


def _find(doc: Document, tag: str, exact: str | None = None) -> list[object]:
    found = []
    for element in doc.svg.iter():
        if str(element.tag).rsplit("}", 1)[-1] != tag:
            continue
        if exact is not None and str(element.get("style") or "").find(exact) < 0:
            continue
        found.append(element)
    return found


def _stylesheet(doc: Document) -> str:
    svg = export_svg(doc)
    start = svg.index("<style")
    return svg[start : svg.index("</style>", start)]


def test_house_declares_a_dark_variant() -> None:
    _, doc = _doc()
    result = ops.load_theme(doc, "house", variant="dark")
    assert result.variant == "dark"
    meta = doc.theme_meta["house"]
    assert meta.tokens["--canvas"] == "#0f2230"
    assert meta.tokens["--ink"] == "#f4f9fd"
    assert "house-ground" in meta.class_names
    assert ".house-ground" in _stylesheet(doc)


def test_background_uses_the_variant_canvas_and_flips_back() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house", variant="dark")
    ref = ops.set_background(doc)
    element = doc.resolve(ref.id)
    assert element.get("data-ground") == "1"
    assert "house-ground" in str(element.get("class") or "")
    assert "fill" not in _style(element)  # the class paints it
    assert "#0f2230" in _stylesheet(doc)

    ops.set_theme_variant(doc, None)
    assert "#ffffff" in _stylesheet(doc)
    assert "#0f2230" not in _stylesheet(doc)


def test_explicit_background_colour_wins() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house", variant="dark")
    ref = ops.set_background(doc, color="#000000")
    assert _style(doc.resolve(ref.id))["fill"] == "#000000"


def test_background_is_scenery_for_text_audit_and_labels() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house", variant="dark")
    ground = ops.set_background(doc)
    # the ground is the first drawable child, so it paints behind everything
    drawable = [
        child for child in doc.svg if str(child.tag).rsplit("}", 1)[-1] not in {"defs", "style"}
    ]
    assert drawable[0] is doc.resolve(ground.id)

    ops.add_text(doc, x=40, y=60, content="over the ground", role="title")
    add_labels(
        doc,
        [LabelSpec(text="a label", x=400, y=300, anchor="middle")],
        style={"font-size": "32px"},
    )
    report = audit_document(doc)
    assert report["ok"] is True
    assert not any(w["code"] == "text-over-artwork" for w in report["warnings"])


def test_large_canvas_text_follows_the_type_scale() -> None:
    _, doc = _doc(800, 800)
    ops.load_theme(doc, "house", variant="dark")
    assert canvas_scale_size(doc, "title", "title") == 50  # 800 / 16
    assert canvas_scale_size(doc, "label", "label") == 40  # 800 / 20
    assert canvas_scale_size(doc, "caption", "caption") == 33  # 800 / 24 rounded

    ref = ops.add_text(doc, x=40, y=60, content="Title", role="title")
    assert _style(doc.resolve(ref.id))["font-size"] == "50px"


def test_icon_canvas_keeps_the_stylesheet_ramp() -> None:
    _, doc = _doc(64, 64)
    ops.load_theme(doc, "house")
    assert canvas_scale_size(doc, "label", "label") is None
    ref = ops.add_text(doc, x=4, y=12, content="x", role="label")
    assert "font-size" not in _style(doc.resolve(ref.id))


def test_math_defaults_to_the_canvas_scale_and_theme_ink() -> None:
    _, doc = _doc(800, 800)
    ops.load_theme(doc, "house", variant="dark")
    ref = add_math(doc, tex=r"w", x=200, y=300)
    style = _style(doc.resolve(ref.id))
    assert style["fill"] == "#f4f9fd"
    assert style["stroke"] == "none"
    # the path is typeset at 800/20 = 40 units: the transform carries the position, the path
    # height is the glyph extent, so assert the canvas-derived helper instead of the path size.
    assert canvas_scale_size(doc, "label", "math") == 40


def test_label_leader_follows_the_label_ink() -> None:
    _, doc = _doc(800, 800)
    ops.load_theme(doc, "house", variant="dark")
    ops.add_rect(doc, x=380, y=280, width=80, height=40, name="block")
    # the label points inside the block, so it is displaced and gets a leader
    add_labels(
        doc,
        [LabelSpec(text="displaced", x=420, y=300, anchor="middle")],
        leader=True,
    )
    lines = _find(doc, "line")
    assert lines, "the displaced label should have a leader"
    assert any(_style(line).get("stroke") == "#f4f9fd" for line in lines)


def test_illustrator_profile_exposes_the_new_tools() -> None:
    from svg_mcp.profile import active_profile

    allowed = active_profile("illustrator")
    assert allowed is not None
    assert {"set_background", "set_theme_variant"} <= set(allowed)


# --- the plot palette and the legend role ------------------------------------


def _lab(hex_colour: str) -> tuple[float, float, float]:
    """CIELAB (D65) for a #rrggbb string — enough to measure whether two hues read alike."""
    r, g, b = (int(hex_colour[i : i + 2], 16) / 255.0 for i in (1, 3, 5))

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    r, g, b = linear(r), linear(g), linear(b)
    x = 0.4124 * r + 0.3576 * g + 0.1805 * b
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = 0.0193 * r + 0.1192 * g + 0.9505 * b

    def split(value: float) -> float:
        return value ** (1.0 / 3.0) if value > 0.008856 else 7.787 * value + 16.0 / 116.0

    fx, fy, fz = split(x / 0.95047), split(y / 1.0), split(z / 1.08883)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def _delta_e(first: str, second: str) -> float:
    return sum((a - b) ** 2 for a, b in zip(_lab(first), _lab(second), strict=True)) ** 0.5


def test_the_first_five_series_colours_stay_distinguishable() -> None:
    """The documented palette (slots 1-5) must not put two near-identical hues side by side:
    slots 2 and 3 were both dark orange (ΔE 5.7) until 2027-01-02."""
    for variant in (None, "dark"):
        _, doc = _doc()
        ops.load_theme(doc, "house", variant=variant)
        tokens = doc.theme_meta["house"].tokens
        palette = [(slot, tokens[f"--series-{slot}"]) for slot in range(1, 6)]
        for index, (slot, colour) in enumerate(palette):
            for other_slot, other in palette[index + 1 :]:
                distance = _delta_e(colour, other)
                assert distance >= 20.0, (
                    f"{variant or 'light'}: series {slot} {colour} and series {other_slot} "
                    f"{other} are only ΔE {distance:.1f} apart"
                )


def test_house_serves_its_own_legend_without_the_default_fallback() -> None:
    from svg_mcp.ops.annotate import LegendItem

    _, doc = _doc()
    ops.load_theme(doc, "house")
    placed = ops.add_legend(
        doc, entries=[LegendItem(label="Series one", swatch="series-1")], x=40, y=80
    )
    assert str(doc.resolve(placed.ref.id).get("class") or "").split() == ["house-legend"]
    stylesheet = _stylesheet(doc)
    assert ".house-legend" in stylesheet
    assert ".house-legend text" in stylesheet
    assert ".default-legend" not in stylesheet
    assert "default" not in doc.theme_meta  # the fallback theme was never installed
