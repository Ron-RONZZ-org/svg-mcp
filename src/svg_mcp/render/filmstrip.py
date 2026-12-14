"""Filmstrip composition: N frame PNGs → one labelled strip PNG (Pillow).

The strip is a debugging artefact for the model, not a deliverable: the SVG stays the figure.
Composing with Pillow (already a dependency) avoids a second resvg pass over a wrapper SVG.
"""

from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

_GAP = 4
_LABEL_BAND = 20
_LABEL_COLOUR = (102, 102, 102, 255)


def _label_font(size: int = 11) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def compose_frames(pngs: list[bytes], labels: list[str]) -> tuple[bytes, int, int]:
    """Lay frames out left to right with a time label under each; returns (png, width, height).

    Raises:
        ValueError: no frames were supplied.
    """
    if not pngs:
        raise ValueError("compose_frames needs at least one frame")
    if len(labels) != len(pngs):
        raise ValueError("compose_frames needs one label per frame")
    images = [Image.open(BytesIO(png)).convert("RGBA") for png in pngs]
    width = max(image.width for image in images)
    height = max(image.height for image in images)
    strip_width = len(images) * width + (len(images) - 1) * _GAP
    strip = Image.new("RGBA", (strip_width, height + _LABEL_BAND), (255, 255, 255, 255))
    draw = ImageDraw.Draw(strip)
    font = _label_font()
    for index, (image, label) in enumerate(zip(images, labels, strict=True)):
        left = index * (width + _GAP)
        strip.alpha_composite(image, (left, 0))
        text_width = draw.textlength(label, font=font)
        draw.text(
            (left + (width - text_width) / 2, height + 3),
            label,
            font=font,
            fill=_LABEL_COLOUR,
        )
    out = BytesIO()
    strip.save(out, format="PNG")
    return out.getvalue(), strip_width, height + _LABEL_BAND


__all__ = ["compose_frames"]
