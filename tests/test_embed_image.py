"""Embedded rasters: add_image(max_px=…) and the document-size audit warning."""

from __future__ import annotations

import base64
import os
import re
from io import BytesIO

import pytest
from PIL import Image

from svg_mcp import ops
from svg_mcp.model import Document
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.ops.audit import audit_document
from svg_mcp.serialize import export_svg
from svg_mcp.session import DocumentStore

_DATA_URI = re.compile(r"data:([^;]+);base64,([A-Za-z0-9+/=]+)")


def _doc() -> Document:
    return DocumentStore().create(800, 600)[1]


def _png_bytes(size: tuple[int, int], color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def _uri_bytes(svg: str) -> tuple[str, bytes]:
    match = _DATA_URI.search(svg)
    assert match is not None, "no data URI in the exported SVG"
    return match.group(1), base64.b64decode(match.group(2))


def test_max_px_downscales_the_embedded_pixels_and_keeps_the_placement(tmp_path) -> None:
    src = tmp_path / "big.png"
    src.write_bytes(_png_bytes((400, 200)))
    doc = _doc()

    img = ops.add_image(doc, x=10, y=20, width=300, height=150, path=str(src), max_px=64)
    svg = export_svg(doc)
    mime, raw = _uri_bytes(svg)

    assert mime == "image/png"
    with Image.open(BytesIO(raw)) as embedded:
        assert embedded.size == (64, 32)  # longest side capped, aspect kept
    assert img.tag == "image"
    assert 'width="300"' in svg and 'height="150"' in svg
    assert 'x="10"' in svg and 'y="20"' in svg


def test_an_image_already_within_max_px_is_embedded_unchanged(tmp_path) -> None:
    src = tmp_path / "small.png"
    original = _png_bytes((40, 20))
    src.write_bytes(original)
    doc = _doc()

    ops.add_image(doc, x=0, y=0, width=40, height=20, path=str(src), max_px=64)
    _, raw = _uri_bytes(export_svg(doc))

    assert raw == original


def test_jpeg_stays_jpeg_after_downscaling(tmp_path) -> None:
    src = tmp_path / "photo.jpg"
    out = BytesIO()
    Image.new("RGB", (600, 400), (10, 120, 200)).save(out, format="JPEG")
    src.write_bytes(out.getvalue())
    doc = _doc()

    ops.add_image(doc, x=0, y=0, width=300, height=200, path=str(src), max_px=100)
    mime, raw = _uri_bytes(export_svg(doc))

    assert mime == "image/jpeg"
    with Image.open(BytesIO(raw)) as embedded:
        assert embedded.format == "JPEG"
        assert embedded.size == (100, 67)


def test_max_px_needs_embedded_bytes() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument, match="max_px needs path or data_base64"):
        ops.add_image(doc, x=0, y=0, width=10, height=10, href="https://example/x.png", max_px=64)


def test_max_px_must_be_positive() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument, match="positive pixel count"):
        ops.add_image(
            doc, x=0, y=0, width=10, height=10, data_base64="QUJD", mime="image/png", max_px=0
        )


def test_undecodable_bytes_with_max_px_raise_a_clear_error() -> None:
    doc = _doc()
    with pytest.raises(InvalidArgument, match="cannot decode"):
        ops.add_image(
            doc,
            x=0,
            y=0,
            width=10,
            height=10,
            data_base64=base64.b64encode(b"not an image").decode("ascii"),
            mime="image/avif",
            max_px=64,
        )


def test_audit_warns_when_the_document_exceeds_the_native_render_limit(tmp_path) -> None:
    # Noise does not compress: the base64 data URI lands well over 2 MiB.
    src = tmp_path / "big.png"
    out = BytesIO()
    Image.frombytes("RGB", (900, 900), os.urandom(900 * 900 * 3)).save(out, format="PNG")
    src.write_bytes(out.getvalue())
    doc = _doc()
    ops.add_image(doc, x=0, y=0, width=400, height=400, path=str(src))

    report = audit_document(doc)

    codes = [w["code"] for w in report["warnings"]]
    assert "document-too-large" in codes
    assert len(export_svg(doc).encode("utf-8")) > 2 * 1024 * 1024


def test_audit_does_not_warn_for_a_small_embedded_image(tmp_path) -> None:
    src = tmp_path / "small.png"
    src.write_bytes(_png_bytes((120, 80)))
    doc = _doc()
    ops.add_image(doc, x=0, y=0, width=120, height=80, path=str(src))

    report = audit_document(doc)

    assert "document-too-large" not in [w["code"] for w in report["warnings"]]
