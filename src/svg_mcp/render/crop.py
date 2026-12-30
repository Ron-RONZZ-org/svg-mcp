"""Render-time crop/zoom: rewrite an SVG's viewBox for a focused preview render."""

from __future__ import annotations

from lxml import etree

from ..model.errors import InvalidArgument

_SVG_NS = "http://www.w3.org/2000/svg"
_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)


def _float_attr(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip().removesuffix("px")
    try:
        return float(text)
    except ValueError:
        return None


def _svg_viewbox(root: etree._Element) -> tuple[float, float, float, float]:
    viewbox = str(root.get("viewBox") or "").replace(",", " ").split()
    if len(viewbox) == 4:
        try:
            x, y, width, height = (float(part) for part in viewbox)
        except ValueError:
            pass
        else:
            if width > 0 and height > 0:
                return x, y, width, height
    width_attr = _float_attr(root.get("width"))
    height_attr = _float_attr(root.get("height"))
    if width_attr and height_attr and width_attr > 0 and height_attr > 0:
        return 0.0, 0.0, width_attr, height_attr
    raise InvalidArgument("the SVG has no readable viewBox or width/height to crop")


def crop_svg(
    svg: str,
    *,
    crop: dict[str, float] | None = None,
    zoom: dict[str, object] | None = None,
) -> str:
    """Return ``svg`` with its viewBox replaced by a crop rectangle or a zoom window.

    ``crop`` is ``{x, y, width, height}`` in the SVG's user units. ``zoom`` is
    ``{factor, center?}``: the viewBox shrinks around ``center`` (default: the current canvas
    centre) by ``factor``. Only one of the two may be given.
    """
    if crop is not None and zoom is not None:
        raise InvalidArgument("pass either crop or zoom, not both")
    if crop is None and zoom is None:
        return svg
    try:
        root = etree.fromstring(svg.encode("utf-8"), parser=_XML_PARSER)
    except Exception as exc:
        raise InvalidArgument(f"cannot parse SVG for crop: {exc}") from exc
    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise InvalidArgument("the root element is not <svg>")
    view_x, view_y, view_w, view_h = _svg_viewbox(root)
    if crop is not None:
        x = float(crop.get("x", 0.0))
        y = float(crop.get("y", 0.0))
        width = float(crop.get("width", 0.0))
        height = float(crop.get("height", 0.0))
        if width <= 0 or height <= 0:
            raise InvalidArgument("crop width and height must be positive")
    else:
        assert zoom is not None
        factor = float(zoom.get("factor", 0.0))  # type: ignore[arg-type]
        if factor <= 0:
            raise InvalidArgument("zoom factor must be positive")
        center = zoom.get("center")
        if center is not None:
            if not isinstance(center, list | tuple) or len(center) != 2:
                raise InvalidArgument("zoom center must be [x, y]")
            cx, cy = float(center[0]), float(center[1])
        else:
            cx, cy = view_x + view_w / 2, view_y + view_h / 2
        width = view_w / factor
        height = view_h / factor
        x = cx - width / 2
        y = cy - height / 2
    root.set("viewBox", f"{x:g} {y:g} {width:g} {height:g}")
    root.set("width", f"{width:g}")
    root.set("height", f"{height:g}")
    return str(etree.tostring(root, encoding="unicode"))
