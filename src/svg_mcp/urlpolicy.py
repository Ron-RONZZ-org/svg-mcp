"""Content-URL policy shared by validation, audit, svg-mcp tools and render previews.

Rules (default):
- fragments (``#…``) and embedded raster data URIs are always allowed;
- root-relative and relative paths are treated as same-origin and allowed automatically;
- absolute http(s) URLs are allowed when their origin matches ``site_origin``;
- extra trusted origins / URL prefixes may be listed in ``allowlist``;
- optional ``path_restrictions`` limits the resolved path prefixes;
- ``no_remote_content=True`` turns every non-fragment, non-raster reference off.

The policy is deliberately URL-level (origin + optional path prefix), so a safe origin can serve
any path and a repo can be tightened later with ``path_restrictions``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urljoin, urlsplit

#: Placeholder used only to parse/resolve root-relative and relative paths when no site origin
#: is configured. Never fetched.
_PLACEHOLDER_ORIGIN = "https://same-origin.invalid"

#: Default publication origin for this instance's figures (override with SVG_MCP_SITE_ORIGIN).
DEFAULT_SITE_ORIGIN = "https://librescience.org"

_SAFE_DATA = re.compile(r"^data:image/(?:png|jpe?g|gif|webp|avif)(?:;|,)", re.IGNORECASE)
_SVG_DATA = re.compile(r"^data:image/svg\+xml(?:;|,)", re.IGNORECASE)
_HTTP = re.compile(r"^https?://", re.IGNORECASE)

UriKind = Literal["fragment", "inline", "remote", "reject"]


@dataclass(frozen=True, slots=True)
class UrlPolicy:
    """How content references in a document are classified."""

    site_origin: str | None = DEFAULT_SITE_ORIGIN
    allowlist: tuple[str, ...] = ()
    path_restrictions: tuple[str, ...] = ()
    no_remote_content: bool = False

    def __post_init__(self) -> None:
        if self.site_origin is not None:
            origin = origin_of(self.site_origin)
            if origin is None:
                raise ValueError(f"site_origin must be an http(s) origin, got {self.site_origin!r}")
            object.__setattr__(self, "site_origin", origin)


def _origin_parts(url: str) -> tuple[str, str, int] | None:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    scheme = parts.scheme.lower()
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, parts.hostname.lower(), port


def origin_of(url: str) -> str | None:
    """Normalise an absolute http(s) URL to ``scheme://host[:port]`` (default port omitted)."""
    parts = _origin_parts(url)
    if parts is None:
        return None
    scheme, host, port = parts
    default = 443 if scheme == "https" else 80
    suffix = "" if port == default else f":{port}"
    return f"{scheme}://{host}{suffix}"


def _parent_path(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path.strip("/") else ""


def _entry_matches(url: str, entry: str) -> bool:
    raw = entry.strip()
    if not raw:
        return False
    if "://" not in raw and not raw.startswith("//"):
        # A bare host or host/path is treated as https://<entry>.
        raw = "https://" + raw.lstrip("/")
    target_origin = origin_of(url)
    if target_origin is None:
        return False
    if raw.startswith("//"):
        raw = "https:" + raw
    entry_origin = origin_of(raw)
    if entry_origin is None or entry_origin != target_origin:
        return False
    entry_parts = urlsplit(raw)
    entry_path = entry_parts.path or "/"
    if entry_path in ("", "/"):
        return True
    wanted = entry_path.rstrip("/")
    actual = urlsplit(url).path
    return actual == wanted or actual.startswith(wanted + "/")


def _path_allowed(path: str, restrictions: tuple[str, ...]) -> bool:
    if not restrictions:
        return True
    return any(path.startswith(prefix) for prefix in restrictions)


def classify_content_uri(
    uri: object,
    policy: UrlPolicy | None = None,
    *,
    base: str | None = None,
) -> tuple[UriKind, str]:
    """Classify a content URI (href/xlink:href/src, CSS url()).

    Returns ``(kind, reason)`` where kind is ``fragment``, ``inline``, ``remote`` or ``reject``.
    ``base`` optionally overrides the resolution origin (e.g. the document's public URL).
    """
    rules = policy or UrlPolicy()
    raw = str(uri).strip()
    if raw == "" or raw.startswith("#"):
        return "fragment", ""
    if raw.lower().startswith("data:"):
        if _SVG_DATA.match(raw):
            return (
                "reject",
                "embedded SVG documents are not allowed; reference a File: SVG or a raster",
            )
        if _SAFE_DATA.match(raw):
            return "inline", ""
        return "reject", "only raster data URIs are allowed inline"
    if rules.no_remote_content:
        return "reject", "remote content is disabled (no_remote_content=true)"

    if raw.startswith("//"):
        scheme_source = base or rules.site_origin or _PLACEHOLDER_ORIGIN
        scheme = urlsplit(scheme_source).scheme or "https"
        raw = f"{scheme}:{raw}"
    if _HTTP.match(raw):
        resolved = raw
        parsed = urlsplit(resolved)
        if not parsed.hostname:
            return "reject", "URL has no host"
        is_same_origin = bool(
            rules.site_origin and origin_of(resolved) == origin_of(rules.site_origin)
        )
        allowlisted = any(_entry_matches(resolved, entry) for entry in rules.allowlist)
        if not (is_same_origin or allowlisted):
            return "reject", f"origin is not same-origin or allowlisted: {raw[:80]}"
    elif raw.startswith("/") or ":" not in urlsplit(raw).scheme:
        # Root-relative or relative path: same-origin by construction.
        origin = base or rules.site_origin or _PLACEHOLDER_ORIGIN
        resolved = urljoin(
            origin.rstrip("/") + "/", raw.lstrip("/") if raw.startswith("/") else raw
        )
        # Normalise root-relative resolution (urljoin('/' + raw) would drop the path).
        if raw.startswith("/"):
            resolved = origin.rstrip("/") + raw
    else:
        return "reject", f"unsupported URI scheme: {raw[:80]}"

    path = urlsplit(resolved).path or "/"
    if not _path_allowed(path, rules.path_restrictions):
        return "reject", f"path is outside the configured path restrictions: {path[:80]}"
    return "remote", ""


def content_uri_allowed(uri: object, policy: UrlPolicy | None = None) -> bool:
    """True when ``uri`` is an allowed content reference."""
    kind, _reason = classify_content_uri(uri, policy)
    return kind != "reject"


def resolved_remote_url(
    uri: object,
    policy: UrlPolicy | None = None,
    *,
    base: str | None = None,
) -> str | None:
    """Return the absolute URL to fetch for an allowed remote reference, else None."""
    kind, _reason = classify_content_uri(uri, policy, base=base)
    if kind != "remote":
        return None
    raw = str(uri).strip()
    rules = policy or UrlPolicy()
    if raw.startswith("//"):
        scheme = urlsplit(base or rules.site_origin or _PLACEHOLDER_ORIGIN).scheme or "https"
        raw = f"{scheme}:{raw}"
    if _HTTP.match(raw):
        return raw
    origin = base or rules.site_origin or _PLACEHOLDER_ORIGIN
    if raw.startswith("/"):
        return origin.rstrip("/") + raw
    return urljoin(origin.rstrip("/") + "/", raw)


def policy_from_settings(
    settings: object,
    *,
    allowlist: list[str] | tuple[str, ...] | None = None,
    no_remote_content: bool | None = None,
    site_origin: str | None = None,
    path_restrictions: list[str] | tuple[str, ...] | None = None,
) -> UrlPolicy:
    """Build a policy from svg-mcp settings, with optional per-call overrides."""
    get = getattr(settings, "get", None)
    if callable(get):
        site = get("site_origin", None)
        allowed = get("allowlist", ())
        restricted = get("path_restrictions", ())
        disabled = get("no_remote_content", False)
    else:

        def attr(name: str, default: object) -> object:
            return getattr(settings, name, default) if settings is not None else default

        site = attr("site_origin", DEFAULT_SITE_ORIGIN)
        allowed = attr("allowlist", ())
        restricted = attr("path_restrictions", ())
        disabled = attr("no_remote_content", False)
    return UrlPolicy(
        site_origin=site_origin if site_origin is not None else (str(site) if site else None),
        allowlist=tuple(str(x) for x in (allowlist if allowlist is not None else allowed)),
        path_restrictions=tuple(
            str(x) for x in (path_restrictions if path_restrictions is not None else restricted)
        ),
        no_remote_content=(
            bool(no_remote_content) if no_remote_content is not None else bool(disabled)
        ),
    )


__all__ = [
    "DEFAULT_SITE_ORIGIN",
    "UriKind",
    "UrlPolicy",
    "classify_content_uri",
    "content_uri_allowed",
    "origin_of",
    "policy_from_settings",
    "resolved_remote_url",
]
