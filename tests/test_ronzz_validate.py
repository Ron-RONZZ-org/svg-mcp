"""The upload-safety check rejects active content and external references."""

from __future__ import annotations

from svg_mcp.validate import validate_svg_result, validate_svg_text

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">{}</svg>'


def _codes(svg: str) -> set[str]:
    return {issue.code for issue in validate_svg_text(svg)}


def test_script_is_rejected() -> None:
    assert "banned-element" in _codes(SVG.format("<script>alert(1)</script>"))


def test_event_handler_is_rejected() -> None:
    assert "event-handler" in _codes(SVG.format('<rect onload="x()"/>'))


def test_external_href_is_rejected() -> None:
    assert "external-href" in _codes(SVG.format('<image href="https://example.com/x.png"/>'))


def test_a_hyperlink_is_allowed() -> None:
    # MediaWiki's SVG upload check allows an <a> to link to http(s); so does this validator.
    for scheme in ("https", "http"):
        svg = SVG.format(f'<a href="{scheme}://example.com/licence"><text>credit</text></a>')
        assert "external-href" not in _codes(svg), scheme


def test_a_relative_hyperlink_is_rejected() -> None:
    svg = SVG.format('<a href="licence.html"><text>credit</text></a>')
    assert "external-href" in _codes(svg)


def test_a_javascript_hyperlink_is_rejected() -> None:
    svg = SVG.format('<a href="javascript:alert(1)"><text>credit</text></a>')
    assert "external-href" in _codes(svg)


def test_embedded_svg_document_is_rejected() -> None:
    svg = SVG.format('<image href="data:image/svg+xml;base64,AAAA"/>')
    assert "svg-image" in _codes(svg)


def test_a_safe_document_passes() -> None:
    result = validate_svg_result(SVG.format(""))
    assert result["ok"] is True
