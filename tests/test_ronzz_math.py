"""The math facade: path-only output and the baseline contract."""

from __future__ import annotations

import importlib.util

import pytest

from svg_mcp.math import math_path

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("matplotlib") is None, reason="the math extra is not installed"
)


def test_formula_is_one_path_with_no_text_or_references() -> None:
    rendered = math_path(r"$F = m a$", 16.0)
    assert rendered.d.startswith("M ")
    assert "<" not in rendered.d
    assert "href" not in rendered.d
    assert "use" not in rendered.d


def test_delimiters_are_accepted() -> None:
    bare = math_path(r"F = m a", 16.0)
    delimited = math_path(r"$F = m a$", 16.0)
    assert bare.d == delimited.d


def test_fraction_and_radical_are_typeset() -> None:
    for tex in (r"$\frac{1}{2}$", r"$v=\sqrt{2gh}$", r"$\sum_{i=1}^{n} x_i$"):
        rendered = math_path(tex, 16.0)
        assert rendered.d
        assert rendered.x1 > rendered.x0


def test_anchor_shift_maps_the_ink_extent_onto_the_anchor_point() -> None:
    from svg_mcp.math import MathPath
    from svg_mcp.ops.math import _anchor_shift

    rendered = MathPath(d="M 0 0", x0=2.0, y0=-8.0, x1=12.0, y1=2.0, tex="x")
    assert _anchor_shift(rendered, "start") == 0.0
    assert _anchor_shift(rendered, "middle") == -7.0  # centre of [2, 12]
    assert _anchor_shift(rendered, "end") == -12.0


def test_add_math_middle_anchor_centres_the_formula_on_x() -> None:
    from svg_mcp.model.document import Document
    from svg_mcp.ops.math import add_math
    from svg_mcp.query import get_bbox

    doc = Document.create(400, 200)
    ref = add_math(doc, tex=r"x^2+y^2", x=200.0, y=100.0, size=30.0, anchor="middle")
    bbox = get_bbox(doc, ref.id)
    assert bbox is not None
    assert abs(bbox["x"] + bbox["width"] / 2 - 200.0) < 0.01

    end_ref = add_math(doc, tex=r"x^2+y^2", x=200.0, y=140.0, size=30.0, anchor="end")
    end_bbox = get_bbox(doc, end_ref.id)
    assert end_bbox is not None
    assert abs(end_bbox["x"] + end_bbox["width"] - 200.0) < 0.01


def test_add_math_start_anchor_keeps_the_origin_at_x() -> None:
    from svg_mcp.model.document import Document
    from svg_mcp.ops.math import add_math
    from svg_mcp.query import get_bbox

    doc = Document.create(400, 200)
    plain = add_math(doc, tex=r"r", x=50.0, y=100.0, size=30.0)
    anchored = add_math(doc, tex=r"r", x=50.0, y=100.0, size=30.0, anchor="start")
    assert get_bbox(doc, plain.id) == get_bbox(doc, anchored.id)


def test_add_math_rejects_an_unknown_anchor() -> None:
    from svg_mcp.model.document import Document
    from svg_mcp.model.errors import InvalidArgument
    from svg_mcp.ops.math import add_math

    doc = Document.create(400, 200)
    with pytest.raises(InvalidArgument, match="anchor must be"):
        add_math(doc, tex="r", x=50.0, y=100.0, size=30.0, anchor="top")  # type: ignore[arg-type]


def test_le_and_ge_aliases_are_typeset_as_their_mathtext_spellings() -> None:
    assert math_path(r"x \le y", 16.0).d == math_path(r"x \leq y", 16.0).d
    assert math_path(r"x \ge y", 16.0).d == math_path(r"x \geq y", 16.0).d
    # the alias rewrite must not touch commands that merely start with \le/\ge
    assert math_path(r"\left(\frac{a}{b}\right)", 16.0).d
    assert math_path(r"\leq", 16.0).d == math_path(r"\le", 16.0).d


def test_unknown_command_names_mathtext_and_the_docs() -> None:
    from svg_mcp.model.errors import InvalidArgument

    with pytest.raises(InvalidArgument) as excinfo:
        math_path(r"\notacommand{x}", 16.0)
    message = str(excinfo.value)
    assert "matplotlib's mathtext" in message
    assert "restricted TeX subset" in message
    assert "https://matplotlib.org/stable/users/explain/text/mathtext.html" in message
