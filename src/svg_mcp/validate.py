"""Static SVG safety checks used before a figure is uploaded to RonzzWikiBase.

MediaWiki refuses (or strips) active content on upload: scripts, event handlers, external
references, embedded SVG documents and ``foreignObject``. It makes one exception, mirrored
here: an ``<a>`` element may link to ``http(s)`` (the SVG upload check allows it), so a credit
line can point at its File: page and licence deed. This module reports those constructs from
the serialized SVG so a model can fix the document before the upload round-trip.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from lxml import etree

from .urlpolicy import DEFAULT_SITE_ORIGIN, UrlPolicy, classify_content_uri

Severity = Literal["error", "warning"]

XLINK = "http://www.w3.org/1999/xlink"

#: Elements MediaWiki will not serve in an uploaded SVG.
_BANNED_ELEMENTS = {"script", "foreignobject"}
#: Embedded SVG documents can carry scripts; raster data URIs are safe.
_SAFE_IMAGE_DATA = re.compile(r"^data:image/(?:png|jpe?g|gif|webp|avif)(?:;|,)", re.IGNORECASE)
#: MediaWiki allows an ``<a>`` to link to http(s); every other element stays self-contained.
_HTTP_HREF = re.compile(r"^https?://", re.IGNORECASE)
_CSS_EXTERNAL = re.compile(r"url\(\s*['\"]?(?!#)([^)'\"]+)", re.IGNORECASE)
_CSS_IMPORT = re.compile(r"@import\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Issue:
    severity: Severity
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "code": self.code, "message": self.message}


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1].lower()


def _href(element: etree._Element) -> str:
    return str(element.get("href") or element.get(f"{{{XLINK}}}href") or "")


def _css_issues(css: str, code_prefix: str, policy: UrlPolicy | None = None) -> list[Issue]:
    issues: list[Issue] = []
    if _CSS_IMPORT.search(css):
        issues.append(Issue("error", f"{code_prefix}-import", "CSS @import is not allowed"))
    for match in _CSS_EXTERNAL.finditer(css):
        target = match.group(1).strip()
        if target.startswith("data:font/"):
            continue
        kind, reason = classify_content_uri(target, policy)
        if kind == "reject":
            message = f"CSS url() points outside the document: {target}"
            if reason:
                message = f"{message} ({reason})"
            issues.append(Issue("error", f"{code_prefix}-external-url", message))
    return issues


def validate_svg_text(
    svg: str,
    *,
    policy: UrlPolicy | None = None,
    allowlist: list[str] | tuple[str, ...] | None = None,
    no_remote_content: bool | None = None,
    site_origin: str | None = None,
    path_restrictions: list[str] | tuple[str, ...] | None = None,
) -> list[Issue]:
    """Return every upload-safety issue in ``svg`` (empty means safe)."""
    if policy is None and any(
        value is not None
        for value in (allowlist, no_remote_content, site_origin, path_restrictions)
    ):
        policy = UrlPolicy(
            site_origin=site_origin if site_origin is not None else DEFAULT_SITE_ORIGIN,
            allowlist=tuple(allowlist or ()),
            path_restrictions=tuple(path_restrictions or ()),
            no_remote_content=bool(no_remote_content),
        )
    effective = policy or UrlPolicy()
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(svg.encode("utf-8"), parser=parser)
    except etree.XMLSyntaxError as exc:
        return [Issue("error", "xml", f"not well-formed XML: {exc}")]

    issues: list[Issue] = []
    if _local(root.tag) != "svg":
        issues.append(Issue("error", "root", "the root element is not <svg>"))

    for element in root.iter():
        tag = _local(element.tag)
        if tag in _BANNED_ELEMENTS:
            issues.append(
                Issue("error", "banned-element", f"<{tag}> is not allowed in an uploaded SVG")
            )
        for name, value in element.attrib.items():
            local = _local(name)
            if local.startswith("on"):
                issues.append(
                    Issue("error", "event-handler", f'event handler "{local}" is not allowed')
                )
            if local in {"href", "xlink:href", "src"}:
                href = str(value).strip()
                if not href:
                    continue
                if tag == "a":
                    # MediaWiki allows <a> links to http(s); relative links stay rejected.
                    if not (
                        href.startswith("#")
                        or _SAFE_IMAGE_DATA.match(href)
                        or _HTTP_HREF.match(href)
                    ):
                        issues.append(
                            Issue(
                                "error",
                                "external-href",
                                f"{local} points outside the document: {href[:80]}",
                            )
                        )
                    continue
                kind, reason = classify_content_uri(href, effective)
                if kind == "reject" and not (
                    tag == "image" and href.lower().startswith("data:image/svg+xml")
                ):
                    message = f"{local} points outside the document: {href[:80]}"
                    if reason:
                        message = f"{message} ({reason})"
                    issues.append(Issue("error", "external-href", message))
            if local == "style":
                issues.extend(_css_issues(str(value), "style", effective))
        if tag == "style" and element.text:
            issues.extend(_css_issues(element.text, "style-block", effective))
        if tag == "use":
            issues.append(
                Issue(
                    "warning",
                    "use-element",
                    "<use> may be rejected or resolved inconsistently on upload; inline the node",
                )
            )
        if tag == "defs":
            issues.append(
                Issue("warning", "defs-element", "<defs> is accepted, but inline paint is safer")
            )
        if tag == "image":
            href = _href(element).strip()
            if href.lower().startswith("data:image/svg+xml"):
                issues.append(
                    Issue(
                        "error",
                        "svg-image",
                        "an embedded SVG document is not allowed; embed a raster instead",
                    )
                )

    return issues


def validate_svg_result(
    svg: str,
    *,
    policy: UrlPolicy | None = None,
    allowlist: list[str] | tuple[str, ...] | None = None,
    no_remote_content: bool | None = None,
    site_origin: str | None = None,
    path_restrictions: list[str] | tuple[str, ...] | None = None,
) -> dict[str, object]:
    """A tool-shaped result for :func:`validate_svg_text`."""
    issues = validate_svg_text(
        svg,
        policy=policy,
        allowlist=allowlist,
        no_remote_content=no_remote_content,
        site_origin=site_origin,
        path_restrictions=path_restrictions,
    )
    errors = [issue for issue in issues if issue.severity == "error"]
    return {
        "ok": not errors,
        "errors": [issue.as_dict() for issue in errors],
        "warnings": [issue.as_dict() for issue in issues if issue.severity == "warning"],
    }
