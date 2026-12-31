"""Path geometry — re-exported from svgMathGeometry.

The implementation lives in the shared package so the SVG toolchain and the
Libre Science Simulate server use one geometry implementation.
"""

from __future__ import annotations

from svgMathGeometry.geom import (
    Cubic,
    Point,
    offset_cubic_subpath,
    rounded_polygon_outline,
    squircle_outline,
    superellipse_outline,
    variable_width_outline,
)

__all__ = [
    "Cubic",
    "Point",
    "offset_cubic_subpath",
    "rounded_polygon_outline",
    "squircle_outline",
    "superellipse_outline",
    "variable_width_outline",
]
