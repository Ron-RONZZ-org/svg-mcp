"""Same-origin/allowlist URL policy, no-remote-content and preview inlining."""

from __future__ import annotations

import base64

import pytest

from svg_mcp import remote
from svg_mcp.model.document import Document
from svg_mcp.ops.audit import audit_document
from svg_mcp.urlpolicy import (
    UrlPolicy,
    classify_content_uri,
    policy_from_settings,
    resolved_remote_url,
)
from svg_mcp.validate import validate_svg_result

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">{}</svg>'


def _codes(result: dict[str, object]) -> set[str]:
    return {str(item["code"]) for item in result["errors"]}  # type: ignore[index]


def test_root_relative_is_same_origin_automatically() -> None:
    kind, reason = classify_content_uri("/wiki/Special:Redirect/file/Diagram.svg")
    assert (kind, reason) == ("remote", "")
    assert resolved_remote_url("/images/a/b/Diagram.svg") == (
        "https://librescience.org/images/a/b/Diagram.svg"
    )


def test_absolute_same_origin_allowed_and_other_origin_rejected() -> None:
    assert classify_content_uri("https://librescience.org/images/x.svg")[0] == "remote"
    assert classify_content_uri("https://example.com/x.svg")[0] == "reject"
    assert classify_content_uri("//example.com/x.svg")[0] == "reject"


def test_allowlist_accepts_origin_and_prefix_and_needs_exact_origin() -> None:
    origin_policy = UrlPolicy(allowlist=("https://example.com",))
    assert classify_content_uri("https://example.com/any/path.svg", origin_policy)[0] == "remote"
    assert classify_content_uri("https://example.com.evil.org/x.svg", origin_policy)[0] == "reject"

    prefix_policy = UrlPolicy(allowlist=("https://cdn.example.org/media/",))
    assert classify_content_uri("https://cdn.example.org/media/d.svg", prefix_policy)[0] == "remote"
    assert classify_content_uri("https://cdn.example.org/other/d.svg", prefix_policy)[0] == "reject"


def test_no_remote_content_turns_off_even_same_origin() -> None:
    policy = UrlPolicy(no_remote_content=True)
    assert classify_content_uri("/wiki/Special:Redirect/file/D.svg", policy)[0] == "reject"
    assert classify_content_uri("#frag", policy)[0] == "fragment"
    assert classify_content_uri("data:image/png;base64,AAAA", policy)[0] == "inline"


def test_path_restrictions_optional() -> None:
    policy = UrlPolicy(path_restrictions=("/images/",))
    assert classify_content_uri("/images/a/b.svg", policy)[0] == "remote"
    assert classify_content_uri("/wiki/Special:Redirect/file/D.svg", policy)[0] == "reject"


def test_svg_data_uri_is_rejected() -> None:
    assert classify_content_uri("data:image/svg+xml;base64,AAAA")[0] == "reject"


def test_validate_same_origin_and_allowlist() -> None:
    root = validate_svg_result(SVG.format('<image href="/wiki/Special:Redirect/file/D.svg"/>'))
    assert root["ok"] is True
    other = validate_svg_result(SVG.format('<image href="https://example.com/d.svg"/>'))
    assert "external-href" in _codes(other)
    allowed = validate_svg_result(
        SVG.format('<image href="https://example.com/d.svg"/>'), allowlist=["https://example.com"]
    )
    assert allowed["ok"] is True
    disabled = validate_svg_result(
        SVG.format('<image href="/wiki/Special:Redirect/file/D.svg"/>'), no_remote_content=True
    )
    assert "external-href" in _codes(disabled)


def test_validate_css_url_uses_policy() -> None:
    ok = validate_svg_result(SVG.format("<style>rect { fill: url(/images/p.svg); }</style>"))
    assert ok["ok"] is True
    bad = validate_svg_result(
        SVG.format("<style>rect { fill: url(https://evil.example/x.svg); }</style>")
    )
    assert "style-block-external-url" in _codes(bad)


def test_policy_from_settings_overrides() -> None:
    policy = policy_from_settings(
        None,
        allowlist=["https://a.example"],
        no_remote_content=True,
        site_origin="https://w.example",
    )
    assert policy.no_remote_content is True
    assert policy.site_origin == "https://w.example"
    assert policy.allowlist == ("https://a.example",)


def test_audit_policy_flags_and_allows_same_origin_image() -> None:
    doc = Document.create(900, 500)
    from svg_mcp.ops.construct import add_image

    add_image(doc, x=10, y=10, width=100, height=100, href="/wiki/Special:Redirect/file/D.svg")
    ok = audit_document(doc, mediawiki=True)
    assert ok["ok"] is True
    disabled = audit_document(doc, mediawiki=True, no_remote_content=True)
    assert any(err["code"] == "external-href" for err in disabled["errors"])


def test_inline_remote_images_replaces_allowed_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    svg = SVG.format('<image href="https://example.com/d.svg" x="0" y="0" width="1" height="1"/>')
    payload = b'<svg xmlns="http://www.w3.org/2000/svg"/>'

    def fake_fetch(url: str, *, timeout: float, max_bytes: int) -> tuple[str, bytes]:
        assert url == "https://example.com/d.svg"
        return "image/svg+xml", payload

    monkeypatch.setattr(remote, "_fetch", fake_fetch)
    out, notes = remote.inline_remote_images(svg, UrlPolicy(allowlist=("https://example.com",)))
    encoded = base64.b64encode(payload).decode()
    assert f"data:image/svg+xml;base64,{encoded}" in out
    assert any("preview inlined" in note for note in notes)

    unchanged, skipped = remote.inline_remote_images(svg, UrlPolicy(no_remote_content=True))
    assert unchanged == svg and skipped == []
