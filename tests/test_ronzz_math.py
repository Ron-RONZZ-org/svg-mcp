"""The math facade: path-only output and the baseline contract."""

from __future__ import annotations

import importlib.util

import pytest

from svg_mcp.math import math_path
from svg_mcp.model.document import Document
from svg_mcp.ops.math import add_math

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


def test_add_math_accepts_a_parent_group() -> None:
    from svg_mcp.ops.construct import create_group

    doc = Document.create(300, 200)
    group = create_group(doc, name="plane")
    ref = add_math(doc, tex=r"S", x=10, y=20, size=18, parent="plane")
    element = doc.resolve(ref.id)
    assert element.getparent().get_id() == group.id
    assert element.get("data-math") == "1"
