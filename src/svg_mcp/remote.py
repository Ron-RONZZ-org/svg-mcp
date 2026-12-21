"""Preview-time resolution of allowed remote content references.

The exported SVG keeps its ``<image href>`` (same-origin or allowlisted); a raster preview needs
the bytes, so render calls inline the allowed references as data URIs before handing the SVG to
resvg. Only URLs accepted by :mod:`svg_mcp.urlpolicy` are fetched; fetches are bounded by size
and timeout and cached in memory for the life of the process.
"""

from __future__ import annotations

import base64
from collections import OrderedDict
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from lxml import etree

from .urlpolicy import UrlPolicy, resolved_remote_url

_XLINK = "http://www.w3.org/1999/xlink"
_CACHE: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
_CACHE_LIMIT = 32
_UA = "svg-mcp/remote-preview"


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1].lower()


def _href(element: etree._Element) -> str:
    return str(element.get("href") or element.get(f"{{{_XLINK}}}href") or "")


def _set_href(element: etree._Element, value: str) -> None:
    if element.get("href") is not None:
        element.set("href", value)
    else:
        element.set(f"{{{_XLINK}}}href", value)


def _fetch(url: str, *, timeout: float, max_bytes: int) -> tuple[str, bytes] | str:
    cached = _CACHE.get(url)
    if cached is not None:
        _CACHE.move_to_end(url)
        return cached
    try:
        request = Request(url, headers={"User-Agent": _UA, "Accept": "image/*"})
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 — URL policy checked by caller
            content_type = str(response.headers.get("Content-Type", "")).split(";", 1)[0].strip()
            data = response.read(max_bytes + 1)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        return f"could not fetch {url}: {exc}"
    if len(data) > max_bytes:
        return f"remote content {url} exceeds the {max_bytes}-byte cap"
    mime = content_type or "application/octet-stream"
    if not mime.startswith("image/"):
        mime = (
            "image/svg+xml"
            if (mime in ("text/xml", "application/xml") or data.lstrip().startswith(b"<svg"))
            else mime
        )
    if not mime.startswith("image/"):
        return f"remote content {url} is not an image ({mime or 'unknown type'})"
    _CACHE[url] = (mime, data)
    while len(_CACHE) > _CACHE_LIMIT:
        _CACHE.popitem(last=False)
    return mime, data


def inline_remote_images(
    svg: str,
    policy: UrlPolicy,
    *,
    timeout: float = 10.0,
    max_bytes: int = 2_000_000,
) -> tuple[str, list[str]]:
    """Inline allowed remote ``<image>`` references as data URIs for preview rendering.

    Returns ``(svg, notes)``; failures and disallowed/unresolvable references stay untouched and
    are reported in ``notes`` (never raises).
    """
    if policy.no_remote_content or "<image" not in svg:
        return svg, []
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(svg.encode("utf-8"), parser=parser)
    except etree.XMLSyntaxError:
        return svg, []
    notes: list[str] = []
    changed = False
    for element in root.iter():
        if _local(element.tag) != "image":
            continue
        href = _href(element).strip()
        if not href or href.startswith("#") or href.lower().startswith("data:"):
            continue
        url = resolved_remote_url(href, policy)
        if url is None:
            continue
        if url.startswith("https://same-origin.invalid/") or "same-origin.invalid" in url:
            note = f"remote reference {href} cannot be resolved (no site_origin configured)"
            if note not in notes:
                notes.append(note)
            continue
        fetched = _fetch(url, timeout=timeout, max_bytes=max_bytes)
        if isinstance(fetched, str):
            if fetched not in notes:
                notes.append(fetched)
            continue
        mime, data = fetched
        encoded = base64.b64encode(data).decode("ascii")
        _set_href(element, f"data:{mime};base64,{encoded}")
        changed = True
        note = f"preview inlined remote reference {href}"
        if note not in notes:
            notes.append(note)
    if not changed:
        return svg, notes
    try:
        out = etree.tostring(root, encoding="unicode")
    except Exception as exc:  # pragma: no cover - defensive
        return svg, [f"remote preview inlining failed: {exc}"]
    return out, notes


__all__ = ["inline_remote_images"]
