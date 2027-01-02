"""The chart-IR contract on the consumer side: pinned schema, render, and house styling."""

from __future__ import annotations

import json
from importlib.resources import files

import pytest

from svg_mcp import ops
from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.chart import (
    AxesSpec,
    ChartDatum,
    PointSeries,
    ScatterData,
    TickFormat,
    datum_anchor,
    format_tick,
    resolve_axis,
)
from svg_mcp.serialize import export_svg
from svg_mcp.session import DocumentStore

TAG = "{http://www.w3.org/2000/svg}"


def _ir() -> dict:
    resource = files("svg_mcp.contract").joinpath("chart-ir.example.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def _doc() -> tuple[str, Document]:
    return DocumentStore().create(800, 600)


def test_the_pinned_example_is_valid_and_renders() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house")
    result = ops.add_chart_from_ir(doc, _ir())
    assert result.chart.w > 0 and result.chart.h > 0
    assert result.legend is not None
    text = export_svg(doc)
    assert "Li" in text  # the per-point label
    assert "Best fit line" in text  # the legend entry
    assert "house-series-1" in text  # the house palette class, not the default's
    assert "house-fit" in text
    # A chart's generated axis labels may carry a unit such as cm³·mol⁻¹; the hand-rolled-math
    # rule is about prose, not about a label the facade wrote from its axis spec.
    report = audit_document(doc)
    assert not [item for item in report["errors"] if item["code"] == "math-in-text"]


def test_the_house_theme_serves_the_ronzz_palette() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house")
    meta = doc.theme_meta["house"]
    assert meta.tokens["--series-1"] == "#1f4e79"
    assert meta.tokens["--series-2"] == "#b45309"
    assert meta.tokens["--series-3"] == "#7a3e9d"
    assert meta.tokens["--chart-grid"] == "#dcdcdc"


def test_an_unknown_contract_field_is_refused_with_its_path() -> None:
    _, doc = _doc()
    ir = _ir()
    ir["series"][0]["marker"] = "circle"  # per-series marker is not in the contract
    with pytest.raises(InvalidArgument, match="series/0"):
        ops.add_chart_from_ir(doc, ir)


def test_an_unknown_major_is_refused() -> None:
    _, doc = _doc()
    ir = _ir()
    ir["contract"] = "chart-ir/2"
    with pytest.raises(InvalidArgument, match="contract"):
        ops.add_chart_from_ir(doc, ir)


def test_a_log_x_axis_spaces_the_decades_equally() -> None:
    _, doc = _doc()
    placed = ops.add_chart(
        doc,
        kind="scatter",
        data=ScatterData(
            series=[PointSeries(name="elements", points=[(1.0, 1.0), (10.0, 2.0), (100.0, 3.0)])]
        ),
        axes=AxesSpec(x_scale="log", scale="linear", x_ticks=[1.0, 10.0, 100.0]),
    )
    chart = doc.resolve(placed.ref.id)
    first, second, third = (
        datum_anchor(doc, chart, ChartDatum(series=0, index=index)) for index in range(3)
    )
    assert first is not None and second is not None and third is not None
    assert first[0] < second[0] < third[0]
    assert second[0] - first[0] == pytest.approx(third[0] - second[0], rel=0.02)


def test_the_axis_tick_fit_is_logarithmic() -> None:
    axis = resolve_axis([1.0, 100.0], log=True, ticks=[1.0, 10.0, 100.0], axis="x")
    assert [tick for tick in axis.ticks] == [1.0, 10.0, 100.0]


def test_a_display_factor_divides_the_labels_only() -> None:
    assert format_tick(5e-9, TickFormat(decimals=0, factor=1e-9)) == "5"
    assert format_tick(5e-9, TickFormat(factor=2e-9)) == "2.5"


def test_a_bar_carries_its_interval() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house")
    ops.add_chart(
        doc,
        kind="bar",
        data=ops.BarData(
            categories=["a", "b"],
            series=[ops.Series(name="mean", values=[1.0, 2.0], errors=[0.2, 0.3])],
        ),
    )
    text = export_svg(doc)
    assert "house-error" in text
    # Two whiskers, each a line plus two caps.
    assert text.count("house-error") >= 2


def test_a_whisker_belongs_to_one_reading() -> None:
    with pytest.raises(Exception, match="error bars"):
        ops.BarData(
            categories=["a", "b"],
            series=[ops.Series(name="mean", values=[1.0, 2.0], errors=[0.2])],
        )


def _bar_ir() -> dict:
    return {
        "contract": "chart-ir/1",
        "chart": {
            "kind": "bar",
            "categories": ["low", "high"],
            "title": "Detection rate",
        },
        "x": {"label": "Condition"},
        "y": {"label": "Detection rate", "scale": "linear", "ticks": [0.0, 0.5, 1.0]},
        "series": [
            {
                "name": "detection",
                "values": [0.41, 0.63],
                "errors": [0.07, 0.06],
                "source_colour": "#1f4e79",
            }
        ],
        "legend": [{"label": "detection", "swatch": "series-1", "form": "rect"}],
    }


def _histogram_ir() -> dict:
    return {
        "contract": "chart-ir/1",
        "chart": {
            "kind": "histogram",
            "bin_edges": [0.0, 1.0, 2.0, 3.0],
            "title": "Distribution",
        },
        "x": {"label": "Value", "scale": "linear", "ticks": [0.0, 1.0, 2.0, 3.0]},
        "y": {"label": "Count", "scale": "linear", "ticks": [0.0, 2.0, 4.0, 6.0]},
        "series": [{"name": "sample", "counts": [2.0, 6.0, 4.0], "source_colour": "#1f4e79"}],
    }


def test_a_bar_ir_renders_with_categories_and_error_bars() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house")
    result = ops.add_chart_from_ir(doc, _bar_ir())
    assert result.chart.w > 0 and result.chart.h > 0
    assert result.legend is not None
    text = export_svg(doc)
    assert "low" in text and "high" in text
    assert "house-series-1" in text
    assert "house-error" in text
    report = audit_document(doc)
    assert not [item for item in report["errors"] if item["code"] == "math-in-text"]


def test_a_histogram_ir_renders_prebinned_counts() -> None:
    _, doc = _doc()
    ops.load_theme(doc, "house")
    result = ops.add_chart_from_ir(doc, _histogram_ir())
    assert result.chart.w > 0 and result.chart.h > 0
    text = export_svg(doc)
    assert "Distribution" in text
    assert "house-series-1" in text
    assert 'data-prim="histogram"' in text


def test_a_bar_ir_with_wrong_value_count_is_refused() -> None:
    _, doc = _doc()
    ir = _bar_ir()
    ir["series"][0]["values"] = [0.41]
    with pytest.raises(InvalidArgument, match="series/0/values"):
        ops.add_chart_from_ir(doc, ir)


def test_a_histogram_ir_with_wrong_count_length_is_refused() -> None:
    _, doc = _doc()
    ir = _histogram_ir()
    ir["series"][0]["counts"] = [1.0, 2.0]
    with pytest.raises(InvalidArgument, match="series/0/counts"):
        ops.add_chart_from_ir(doc, ir)
