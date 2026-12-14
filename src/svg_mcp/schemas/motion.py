"""Input schemas for the motion tools."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class KeyframeSpec(BaseModel):
    """One stop of a CSS ``@keyframes`` rule.

    `properties` are CSS declarations (camelCase or kebab-case keys); a value may be a theme
    token (``series-2``, ``ink``) where the renderer accepts colours.
    """

    offset: float | Literal["from", "to"] = Field(
        description="Position in the animation: 0–1, 0–100 (%), or 'from'/'to'."
    )
    properties: dict[str, str] = Field(
        min_length=1,
        description="CSS property → value at this stop, e.g. {'opacity': '0', "
        "'transform': 'translateY(16px)'}.",
    )
