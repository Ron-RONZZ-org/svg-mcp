"""Render a chart from the pinned ``chart-ir/1`` contract.

The extractor decides what the chart IS — its kind, marker, scale and ticks. This module only
maps that decision onto the chart facades; it never infers a scale from the numbers, because a
consumer that guesses is a second, silent extractor.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any, cast

import jsonschema

from ..model.document import Document
from ..model.errors import InvalidArgument
from .annotate import LegendItem, PlacedLegend, add_legend
from .chart import (
    AxesSpec,
    BarData,
    FitLine,
    HistogramData,
    LineData,
    PlacedChart,
    PointSeries,
    ScatterData,
    Series,
    TickFormat,
    add_chart,
)

CONTRACT = "chart-ir/1"

_SCHEMA_NAME = "chart-ir.schema.json"


@lru_cache(maxsize=1)
def schema() -> dict[str, Any]:
    """The pinned schema, read once from the installed package."""
    resource = files("svg_mcp.contract").joinpath(_SCHEMA_NAME)
    return cast(dict[str, Any], json.loads(resource.read_text(encoding="utf-8")))


def validate_ir(ir: dict[str, Any]) -> None:
    """Refuse anything the contract does not describe, naming the field that failed."""
    try:
        jsonschema.validate(ir, schema())
    except jsonschema.ValidationError as error:
        where = "/".join(str(part) for part in error.absolute_path) or "<root>"
        raise InvalidArgument(f"chart IR is invalid at {where}: {error.message}") from error
    _validate_shape(ir)


def _validate_shape(ir: dict[str, Any]) -> None:
    chart = ir["chart"]
    kind = chart["kind"]
    series = ir["series"]
    if kind == "bar":
        categories = chart["categories"]
        for index, entry in enumerate(series):
            if len(entry["values"]) != len(categories):
                raise InvalidArgument(
                    f"chart IR is invalid at series/{index}/values: expected "
                    f"{len(categories)} values (one per category), got {len(entry['values'])}"
                )
            errors = entry.get("errors")
            if errors is not None and len(errors) != len(entry["values"]):
                raise InvalidArgument(
                    f"chart IR is invalid at series/{index}/errors: expected "
                    f"{len(entry['values'])} error bars, got {len(errors)}"
                )
    elif kind == "histogram":
        edges = chart["bin_edges"]
        if any(right <= left for left, right in zip(edges, edges[1:], strict=False)):
            raise InvalidArgument(
                "chart IR is invalid at chart/bin_edges: bin edges must be strictly ascending"
            )
        expected = len(edges) - 1
        for index, entry in enumerate(series):
            if len(entry["counts"]) != expected:
                raise InvalidArgument(
                    f"chart IR is invalid at series/{index}/counts: expected {expected} "
                    f"counts (one per bin), got {len(entry['counts'])}"
                )


def _tick_format(spec: dict[str, Any]) -> TickFormat | None:
    fields: dict[str, Any] = {}
    if spec.get("decimals") is not None:
        fields["decimals"] = int(spec["decimals"])
    if spec.get("factor") is not None:
        fields["factor"] = float(spec["factor"])
    return TickFormat(**fields) if fields else None


def _ticks(spec: dict[str, Any]) -> list[float] | None:
    ticks = spec.get("ticks")
    return [float(value) for value in ticks] if ticks else None


def _axes(ir: dict[str, Any]) -> AxesSpec:
    x = ir["x"]
    y = ir["y"]
    return AxesSpec(
        y_min=None if y.get("min") is None else float(y["min"]),
        y_max=None if y.get("max") is None else float(y["max"]),
        x_min=None if x.get("min") is None else float(x["min"]),
        x_max=None if x.get("max") is None else float(x["max"]),
        scale=y.get("scale", "linear"),
        x_scale=x.get("scale", "linear"),
        ticks=_ticks(y),
        x_ticks=_ticks(x),
        tick_format=_tick_format(y),
        x_tick_format=_tick_format(x),
    )


def _point_series(ir: dict[str, Any]) -> list[PointSeries]:
    built: list[PointSeries] = []
    for entry in ir["series"]:
        fields: dict[str, Any] = {
            "name": entry["name"],
            "points": [(float(x), float(y)) for x, y in entry["points"]],
        }
        if entry.get("labels") is not None:
            fields["labels"] = list(entry["labels"])
        if entry.get("errors") is not None:
            fields["errors"] = [float(value) for value in entry["errors"]]
        built.append(PointSeries(**fields))
    return built


def _bar_series(ir: dict[str, Any]) -> list[Series]:
    built: list[Series] = []
    for entry in ir["series"]:
        fields: dict[str, Any] = {
            "name": entry["name"],
            "values": [float(value) for value in entry["values"]],
        }
        if entry.get("errors") is not None:
            fields["errors"] = [float(value) for value in entry["errors"]]
        built.append(Series(**fields))
    return built


def _fit(ir: dict[str, Any]) -> FitLine | None:
    raw = ir.get("fit")
    if raw is None:
        return None
    return FitLine.model_validate(
        {"from": raw["from"], "to": raw["to"], "label": raw.get("label", "")}
    )


def _data(ir: dict[str, Any]) -> BarData | ScatterData | LineData | HistogramData:
    chart = ir["chart"]
    kind = chart["kind"]
    if kind == "bar":
        return BarData(categories=list(chart["categories"]), series=_bar_series(ir))
    if kind == "histogram":
        entry = ir["series"][0]
        return HistogramData(
            counts=[float(value) for value in entry["counts"]],
            edges=[float(value) for value in chart["bin_edges"]],
        )
    marker = chart.get("marker", "circle")
    fields: dict[str, Any] = {
        "series": _point_series(ir),
        "marker": marker,
        "open": bool(chart.get("open", False)),
        "point_labels": bool(chart.get("point_labels", False)),
    }
    if chart.get("marker_size") is not None:
        fields["marker_size"] = float(chart["marker_size"])
    if kind == "line":
        return LineData(points=marker != "none", **fields)
    fit = _fit(ir)
    if fit is not None:
        fields["fit"] = fit
    return ScatterData(**fields)


@dataclass(frozen=True, slots=True)
class ChartFromIR:
    """What the renderer added: the chart, and the legend when the contract carried one."""

    chart: PlacedChart
    legend: PlacedLegend | None


def add_chart_from_ir(
    doc: Document,
    ir: dict[str, Any],
    *,
    x: float | None = None,
    y: float | None = None,
    width: float | None = None,
    height: float | None = None,
    parent: str | None = None,
    name: str | None = None,
    legend: bool = True,
) -> ChartFromIR:
    """Draw a ``chart-ir/1`` object as one house-styled chart (and its key)."""
    validate_ir(ir)
    chart = ir["chart"]
    placed = add_chart(
        doc,
        kind=chart["kind"],
        data=_data(ir),
        x=x,
        y=y,
        width=width if width is not None else ir.get("width"),
        height=height if height is not None else ir.get("height"),
        title=chart.get("title"),
        x_label=ir["x"].get("label", ""),
        y_label=ir["y"].get("label", ""),
        axes=_axes(ir),
        parent=parent,
        name=name,
    )
    entries = ir.get("legend") or []
    placed_legend = None
    if legend and entries:
        placed_legend = add_legend(
            doc,
            entries=[
                LegendItem(
                    label=entry["label"],
                    swatch=entry.get("swatch") or "series-1",
                    form=entry.get("form"),
                )
                for entry in entries
            ],
            parent=parent,
        )
    return ChartFromIR(chart=placed, legend=placed_legend)
