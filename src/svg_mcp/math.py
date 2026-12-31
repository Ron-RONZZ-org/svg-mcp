"""Math typesetting — re-exported from svgMathGeometry.

The implementation lives in the shared package so the SVG toolchain and the
Libre Science Simulate server use one math typesetter.
"""

from __future__ import annotations

from svgMathGeometry.errors import InvalidArgument as _SharedInvalidArgument
from svgMathGeometry.math import (
    MATH_FONTSET,
    MATHTEXT_DOCS,
    MAX_TEX_CHARS,
    MathPath,
)
from svgMathGeometry.math import math_path as _math_path

from .model.errors import InvalidArgument

__all__ = ["MATH_FONTSET", "MATHTEXT_DOCS", "MAX_TEX_CHARS", "MathPath", "math_path"]


def math_path(tex: str, size: float, *, fontset: str = MATH_FONTSET) -> MathPath:
    """Render ``tex`` to a path-only fragment at ``size`` user units."""
    try:
        return _math_path(tex, size, fontset=fontset)
    except _SharedInvalidArgument as exc:
        raise InvalidArgument(str(exc)) from exc
