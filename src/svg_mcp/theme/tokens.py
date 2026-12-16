"""Theme-token resolution for inline styles and motion keyframes.

A style value or keyframe may name a serving theme token instead of a literal: ``"ink"``,
``"--ink"`` or ``"var(--ink)"`` (with an optional fallback, ``var(--ink, #fff)``). The resolved
token table on each :class:`~svg_mcp.model.document.ThemeMeta` already reflects the active
variant, so one lookup handles a variant switch; every render and export resolves the tokens
again rather than baking a stale literal into the document.
"""

from __future__ import annotations

from collections.abc import Mapping

from ..model.errors import InvalidArgument, ThemeError
from .css import resolve_var_value

TokenTable = Mapping[str, str]

#: Properties whose value is an enumerated CSS keyword, not a token name. ``paint-order: stroke``
#: must stay the keyword even though a theme defines a colour token called ``--stroke``; an
#: explicit ``var(--stroke)`` or ``--stroke`` still resolves everywhere.
_KEYWORD_ONLY_PROPERTIES = frozenset(
    {
        "paint-order",
        "fill-rule",
        "clip-rule",
        "stroke-linecap",
        "stroke-linejoin",
        "text-anchor",
        "font-style",
        "font-weight",
        "dominant-baseline",
        "text-decoration",
        "visibility",
        "display",
        "overflow",
        "mix-blend-mode",
        "transform-origin",
        "transform-box",
        "marker-start",
        "marker-mid",
        "marker-end",
    }
)


def resolve_token_value(
    value: str,
    tokens: TokenTable,
    *,
    field: str = "value",
    allow_bare: bool = True,
) -> str:
    """Resolve a single token reference, or return ``value`` unchanged when it is not one.

    ``var(...)`` must resolve (an unknown token with no fallback is an error); a bare name or
    ``--name`` resolves only when the serving themes define that token *and* the property accepts
    a token value, so ordinary CSS keywords and colours pass through untouched.
    """
    if not isinstance(value, str):
        return value
    if "var(" in value:
        try:
            return resolve_var_value(value, tokens, field=field)
        except ThemeError as exc:
            raise InvalidArgument(f"theme token in {field}: {exc}") from exc
    stripped = value.strip()
    if not allow_bare and not stripped.startswith("--"):
        return value
    key = stripped if stripped.startswith("--") else f"--{stripped}"
    if key in tokens:
        return tokens[key]
    return value


def resolve_style_tokens(style: dict[str, str] | None, tokens: TokenTable) -> dict[str, str] | None:
    """Resolve theme tokens in every value of a presentation style dict."""
    if not style or not tokens:
        return style
    return {
        key: resolve_token_value(
            value,
            tokens,
            field=key,
            allow_bare=key not in _KEYWORD_ONLY_PROPERTIES,
        )
        if isinstance(value, str)
        else value
        for key, value in style.items()
    }


def bare_tokens_allowed(property_name: str) -> bool:
    """Whether a bare token name may resolve for this CSS/SVG presentation property."""
    return property_name not in _KEYWORD_ONLY_PROPERTIES
