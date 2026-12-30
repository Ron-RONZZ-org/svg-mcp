"""The built-in attribution block: one centred credit with File: and licence links."""

from __future__ import annotations

import pytest

from svg_mcp.model.document import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.attribution import add_attribution
from svg_mcp.ops.audit import audit_document
from svg_mcp.ops.themes import load_theme
from svg_mcp.validate import validate_svg_text

WIKI_FILE = "https://wikibase.ronzz.org/wiki/File:Test-Illustration.svg"
CC = "https://creativecommons.org/licenses/by-nc-sa/4.0/"
AUTHOR = "Rong Martin-Siebler ZHOU and Veramiko AI"
LICENCE = "CC BY-NC-SA-4.0"


def _doc() -> Document:
    doc = Document.create(800, 600)
    load_theme(doc, "house", variant="dark")
    return doc


def _credit(doc: Document, **overrides: str) -> dict[str, object]:
    values = {
        "author": AUTHOR,
        "file_url": WIKI_FILE,
        "licence": LICENCE,
        "licence_url": CC,
        "lead": "Illustration by",
    }
    values.update(overrides)
    return add_attribution(
        doc,
        author=values["author"],
        file_url=values["file_url"],
        licence=values["licence"],
        licence_url=values["licence_url"],
        lead=values["lead"],
        source_line=values.get("source_line"),
        wrap=bool(values.get("wrap", True)),
    )


def test_credit_is_centred_at_the_bottom_with_both_links() -> None:
    doc = _wide_doc()
    result = _credit(doc)

    assert result["x"] == 550
    assert result["y"] == 582  # 600 - 3% of 600
    assert result["text"] == f"Illustration by {AUTHOR}, {LICENCE}."

    group = doc.resolve(str(result["id"]))
    assert group.get("data-attribution") == "1"
    credit = doc.resolve(str(result["credit_id"]))
    assert "text-anchor:middle" in credit.get("style", "")
    links = [child for child in credit if child.tag == "{http://www.w3.org/2000/svg}a"]
    assert [link.get("href") for link in links] == [WIKI_FILE, CC]
    assert all(link.get("target") == "_blank" for link in links)
    assert "".join(credit.itertext()) == f"Illustration by {AUTHOR}, {LICENCE}."


def test_credit_is_valid_and_the_audit_skips_it() -> None:
    doc = _doc()
    _credit(doc)
    svg = doc.to_svg()
    assert [issue for issue in validate_svg_text(svg) if issue.severity == "error"] == []
    assert 'data-attribution="1"' in svg
    assert audit_document(doc)["ok"] is True


def test_a_second_call_replaces_the_block_and_updates_the_links() -> None:
    doc = _wide_doc()
    first = _credit(doc)
    second = _credit(doc, file_url=WIKI_FILE.replace("Test-", "Renamed-"))

    assert second["id"] == first["id"]
    blocks = [e for e in doc.svg.iter() if e.get("data-attribution") == "1"]
    assert len(blocks) == 2  # the reused group and its credit text
    credit = doc.resolve(str(second["credit_id"]))
    links = [child for child in credit if child.tag == "{http://www.w3.org/2000/svg}a"]
    assert links[0].get("href") == WIKI_FILE.replace("Test-", "Renamed-")


def test_source_line_sits_above_the_credit() -> None:
    doc = _doc()
    result = _credit(doc, source_line="Data: Smith (2020), retrieved from https://example.com")
    assert result["source_lines"] == ["Data: Smith (2020), retrieved from https://example.com"]
    source = doc.resolve(str(result["source_ids"][0]))
    credit = doc.resolve(str(result["credit_id"]))
    assert float(source.get("y")) < float(credit.get("y"))


def test_derivative_lead_wraps_the_adapted_phrase() -> None:
    doc = _wide_doc()
    result = _credit(doc, lead="Adapted from Smith (2020) by")
    credit = doc.resolve(str(result["credit_id"]))
    links = [child for child in credit if child.tag == "{http://www.w3.org/2000/svg}a"]
    assert "".join(links[0].itertext()) == f"Adapted from Smith (2020) by {AUTHOR}"


def test_author_is_required_and_urls_must_be_https() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument, match="author is required"):
        _credit(doc, author="  ")
    with pytest.raises(InvalidArgument, match="file_url must be an https URL"):
        _credit(doc, file_url="http://example.com/wiki/File:X.svg")
    with pytest.raises(InvalidArgument, match="licence_url must be an https URL"):
        _credit(doc, licence_url="ftp://example.com/by-nc-sa")


def test_re_adding_the_credit_resets_a_stale_group_transform() -> None:
    """A re-call REPLACES the block: a transform left on the reused group (from an earlier
    scale/translate) must not scale the freshly fitted credit, and must not compound."""
    from svg_mcp import ops

    doc = _doc()
    first = _credit(doc)
    ops.scale_node(doc, str(first["id"]), sx=0.5)
    assert doc.resolve(str(first["id"])).get("transform")  # the stale scale is there

    second = _credit(doc, lead="Adapted from Smith (2020) by")
    assert second["id"] == first["id"]  # the group is reused ...
    assert doc.resolve(str(second["id"])).get("transform") is None  # ... but untransformed


def test_credit_centres_inside_a_non_zero_origin_viewbox() -> None:
    """A viewBox starting at x=-160 is a real canvas: the credit centres in it, not at x=0."""
    doc = Document.create(600, 400, "-160 0 600 400")
    load_theme(doc, "house", variant="dark")
    result = _credit(doc)
    assert result["x"] == -160 + 600 / 2
    assert result["y"] == 400 - 12  # 3% of the smaller side


def _wide_doc() -> Document:
    doc = Document.create(1100, 600)
    load_theme(doc, "house", variant="dark")
    return doc


def test_default_wraps_at_caption_size_instead_of_shrinking() -> None:
    doc = _doc()  # 800 wide: one line is too wide at the caption size
    result = _credit(doc)
    assert result["size"] == result["caption_size"] == 25
    assert len(result["lines"]) >= 2

    credit = doc.resolve(str(result["credit_id"]))
    assert "".join(credit.itertext()) == f"Illustration by {AUTHOR}, {LICENCE}."
    hrefs = [element.get("href") for element in credit.iter() if element.tag.endswith("}a")]
    assert set(hrefs) == {WIKI_FILE, CC}
    codes = [warning["code"] for warning in audit_document(doc)["warnings"]]
    assert "credit-size" not in codes


def test_keep_size_wraps_on_a_narrower_canvas_instead_of_refusing() -> None:
    doc = _doc()  # 800 wide: wraps at the caption size rather than shrinking/refusing
    result = add_attribution(
        doc,
        author=AUTHOR,
        file_url=WIKI_FILE,
        licence=LICENCE,
        licence_url=CC,
        keep_size=True,
    )
    assert result["size"] == result["caption_size"] == 25
    assert len(result["lines"]) >= 2


def test_keep_size_refuses_to_shrink_with_wrap_disabled() -> None:
    doc = _doc()  # 800 wide: too narrow for this credit on one line at the caption size
    with pytest.raises(InvalidArgument) as excinfo:
        add_attribution(
            doc,
            author=AUTHOR,
            file_url=WIKI_FILE,
            licence=LICENCE,
            licence_url=CC,
            keep_size=True,
            wrap=False,
        )
    message = str(excinfo.value)
    assert "at the caption size 25" in message
    assert "a canvas at least" in message
    assert "drop keep_size" in message


def test_keep_size_refuses_when_even_a_wrapped_line_cannot_fit() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument) as excinfo:
        add_attribution(
            doc,
            author="X" * 200,
            file_url=WIKI_FILE,
            licence=LICENCE,
            licence_url=CC,
            keep_size=True,
        )
    message = str(excinfo.value)
    assert "at the caption size 25" in message
    assert "a canvas at least" in message


def test_keep_size_holds_the_caption_size_on_a_wide_enough_canvas() -> None:
    doc = _wide_doc()
    result = add_attribution(
        doc,
        author=AUTHOR,
        file_url=WIKI_FILE,
        licence=LICENCE,
        licence_url=CC,
        keep_size=True,
    )
    assert result["size"] == result["caption_size"] == 25


def test_the_audit_warns_when_the_credit_is_smaller_than_the_captions() -> None:
    doc = _doc()
    result = _credit(doc, wrap=False)
    assert result["size"] < result["caption_size"]
    codes = [warning["code"] for warning in audit_document(doc)["warnings"]]
    assert "credit-size" in codes


def test_no_credit_size_warning_when_the_credit_is_at_the_caption_size() -> None:
    doc = _wide_doc()
    add_attribution(
        doc,
        author=AUTHOR,
        file_url=WIKI_FILE,
        licence=LICENCE,
        licence_url=CC,
        keep_size=True,
    )
    codes = [warning["code"] for warning in audit_document(doc)["warnings"]]
    assert "credit-size" not in codes
