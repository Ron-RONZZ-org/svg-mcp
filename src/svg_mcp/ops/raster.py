"""Measure a raster diagram before redrawing it in SVG: colours, boxes, straight runs, silhouettes.

The output is *geometry to redraw from* — proportions and attachment points — not a traced copy.
``trace_raster`` refuses photo-like input: a traced photograph is still the photograph.
Pillow only (no numpy / OpenCV): a mask is a flat ``bytearray`` and components are a flood fill.
"""

from __future__ import annotations

import base64
import math
import urllib.request
from pathlib import Path
from typing import Any, cast

from PIL import Image, ImageDraw

from ..model.errors import InvalidArgument

MAX_ANALYSIS_PIXELS = 400_000
PHOTO_COLOUR_FLOOR = 1024


def _load_rgb(source: str) -> Image.Image:
    """Open a local path or an https URL as RGB (clear errors either way)."""
    if source.startswith(("http://", "https://")):
        if not source.startswith("https://"):
            raise InvalidArgument("only https URLs are fetched (pass a local path for local files)")
        try:
            with urllib.request.urlopen(source, timeout=30) as response:  # noqa: S310
                data = response.read()
        except Exception as exc:
            raise InvalidArgument(f"cannot fetch {source}: {exc}") from exc
        from io import BytesIO

        return Image.open(BytesIO(data)).convert("RGB")
    path = Path(source).expanduser()
    if not path.is_file():
        raise InvalidArgument(f"no such raster file: {source}")
    try:
        with Image.open(path) as handle:
            return handle.convert("RGB")
    except Exception as exc:
        raise InvalidArgument(f"cannot open {source} as an image: {exc}") from exc


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b, strict=True)))


def _prepare(img: Image.Image) -> tuple[list[tuple[int, int, int]], int, int, int]:
    """Pixels of the analysis raster, its width/height and the integer downscale factor used."""
    width, height = img.size
    factor = 1
    while (width // factor) * (height // factor) > MAX_ANALYSIS_PIXELS:
        factor += 1
    if factor > 1:
        img = img.resize((width // factor, height // factor), Image.Resampling.NEAREST)
    pixels_of = getattr(img, "get_flattened_data", img.getdata)
    return list(pixels_of()), img.width, img.height, factor


def _palette(pixels: list[tuple[int, int, int]], colours: int) -> list[dict[str, object]]:
    counts: dict[tuple[int, int, int], int] = {}
    for rgb in pixels:
        counts[rgb] = counts.get(rgb, 0) + 1
    total = len(pixels)
    ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)[:colours]
    return [
        {"hex": _hex(rgb), "pixels": count, "share": round(count / total, 4)}
        for rgb, count in ranked
    ]


def _mask(
    pixels: list[tuple[int, int, int]],
    width: int,
    height: int,
    rgb: tuple[int, int, int],
    tolerance: float,
) -> bytearray:
    mask = bytearray(width * height)
    for index, pixel in enumerate(pixels):
        if _distance(pixel, rgb) <= tolerance:
            mask[index] = 1
    return mask


def _components(mask: bytearray, width: int, height: int) -> list[tuple[int, list[int]]]:
    """4-connected components: (area, [bbox x, y, w, h]) sorted by area, largest first."""
    seen = bytearray(width * height)
    found: list[tuple[int, list[int]]] = []
    for start in range(width * height):
        if not mask[start] or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        area = 0
        min_x = width
        max_x = -1
        min_y = height
        max_y = -1
        while stack:
            index = stack.pop()
            area += 1
            x = index % width
            y = index // width
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < width and 0 <= ny < height:
                    neighbour = ny * width + nx
                    if mask[neighbour] and not seen[neighbour]:
                        seen[neighbour] = 1
                        stack.append(neighbour)
        found.append((area, [min_x, min_y, max_x - min_x + 1, max_y - min_y + 1]))
    found.sort(key=lambda item: item[0], reverse=True)
    return found


def _runs(mask: bytearray, width: int, height: int, *, horizontal: bool) -> list[dict[str, float]]:
    """Straight run segments of a mask: long thin runs merged across adjacent lines."""
    lines = height if horizontal else width
    span = width if horizontal else height
    out: list[dict[str, float]] = []
    active: list[dict[str, float]] = []
    for line in range(lines):
        runs: list[tuple[int, int]] = []
        start = -1
        for position in range(span):
            index = line * width + position if horizontal else position * width + line
            filled = bool(mask[index])
            if filled and start < 0:
                start = position
            elif not filled and start >= 0:
                runs.append((start, position - 1))
                start = -1
        if start >= 0:
            runs.append((start, span - 1))
        next_active: list[dict[str, float]] = []
        for run_start, run_end in runs:
            matched = None
            for candidate in active:
                if run_start <= candidate["hi"] + 1 and run_end >= candidate["lo"] - 1:
                    matched = candidate
                    break
            if matched is None:
                entry = {
                    "lo": float(run_start),
                    "hi": float(run_end),
                    "line": float(line),
                    "last": float(line),
                }
                next_active.append(entry)
            else:
                active.remove(matched)
                matched["lo"] = min(matched["lo"], float(run_start))
                matched["hi"] = max(matched["hi"], float(run_end))
                matched["last"] = float(line)
                next_active.append(matched)
        for stale in active:
            out.append(stale)
        active = next_active
    out.extend(active)
    segments: list[dict[str, float]] = []
    for entry in out:
        length = entry["hi"] - entry["lo"] + 1
        thickness = entry["last"] - entry["line"] + 1
        if length < 8 or thickness > 12:
            continue
        if horizontal:
            segments.append(
                {
                    "x1": entry["lo"],
                    "y1": (entry["line"] + entry["last"]) / 2,
                    "x2": entry["hi"] + 1,
                    "y2": (entry["line"] + entry["last"]) / 2,
                    "thickness": thickness,
                }
            )
        else:
            segments.append(
                {
                    "x1": (entry["line"] + entry["last"]) / 2,
                    "y1": entry["lo"],
                    "x2": (entry["line"] + entry["last"]) / 2,
                    "y2": entry["hi"] + 1,
                    "thickness": thickness,
                }
            )
    return segments


def _photo_likeness(pixels: list[tuple[int, int, int]]) -> int:
    """Number of distinct colours, capped just past :data:`PHOTO_COLOUR_FLOOR`."""
    distinct: set[tuple[int, int, int]] = set()
    for rgb in pixels:
        distinct.add(rgb)
        if len(distinct) > PHOTO_COLOUR_FLOOR:
            return PHOTO_COLOUR_FLOOR + 1
    return len(distinct)


def _analyse(
    img: Image.Image,
    *,
    colours: int,
    tolerance: float,
    min_area: float,
    max_components: int,
) -> dict[str, object]:
    pixels, width, height, factor = _prepare(img)
    total = width * height
    palette = _palette(pixels, colours)
    background = cast(str, palette[0]["hex"]) if palette else "#ffffff"
    components: list[dict[str, object]] = []
    for entry in palette:
        entry_hex = cast(str, entry["hex"])
        rgb = tuple(int(entry_hex[i : i + 2], 16) for i in (1, 3, 5))
        mask = _mask(pixels, width, height, rgb, tolerance)  # type: ignore[arg-type]
        for area, (bx, by, bw, bh) in _components(mask, width, height):
            if area < min_area * total:
                continue
            fill = area / float(bw * bh)
            corner = 0.0
            if bw > 8 and bh > 8 and fill > 0.9:
                # a rounded rectangle loses (4 - pi) * r^2 of its box
                missing = max(0.0, bw * bh - area)
                corner = round(math.sqrt(missing / (4.0 - math.pi)), 2)
            components.append(
                {
                    "colour": entry["hex"],
                    "bbox": {
                        "x": round(bx * factor, 1),
                        "y": round(by * factor, 1),
                        "width": round(bw * factor, 1),
                        "height": round(bh * factor, 1),
                    },
                    "area": int(area * factor * factor),
                    "fill_ratio": round(fill, 3),
                    "corner_radius": round(corner * factor, 1),
                }
            )
    components.sort(key=lambda item: item["area"], reverse=True)  # type: ignore[arg-type,return-value]
    components = components[:max_components]

    background_rgb = tuple(int(background[i : i + 2], 16) for i in (1, 3, 5))
    ink_mask = bytearray(width * height)
    for index, pixel in enumerate(pixels):
        if _distance(pixel, background_rgb) > tolerance:  # type: ignore[arg-type]
            ink_mask[index] = 1
    segments = _runs(ink_mask, width, height, horizontal=True)
    segments += _runs(ink_mask, width, height, horizontal=False)
    segments = [
        {key: round(value * factor, 1) for key, value in segment.items()} for segment in segments
    ]
    ink_share = sum(ink_mask) / float(total)
    return {
        "width": img.width,
        "height": img.height,
        "analysis_scale": factor,
        "background": background,
        "palette": palette,
        "ink_share": round(ink_share, 4),
        "components": components,
        "segments": sorted(segments, key=lambda s: -(s["x2"] - s["x1"]) - (s["y2"] - s["y1"]))[
            :max_components
        ],
    }


def raster_geometry(
    source: str,
    *,
    colours: int = 6,
    tolerance: float = 30.0,
    min_area: float = 0.003,
    max_components: int = 24,
) -> dict[str, object]:
    """Measure a raster diagram: palette, flat-colour components (boxes), straight runs.

    Reports proportions and attachment points to redraw from — boxes as bounding boxes with a
    fill ratio and corner-radius estimate, straight horizontal/vertical runs (arrow arms,
    brackets) with their thickness. Coordinates are the source's pixels.

    Args:
        source: Local image path or an https URL.
        colours: How many dominant palette entries to analyse.
        tolerance: RGB distance within which a pixel counts as the entry's colour.
        min_area: Fraction of the image a component must cover to be reported.
        max_components: Cap on reported components and segments.
    """
    if colours < 1:
        raise InvalidArgument("colours must be at least 1")
    img = _load_rgb(source)
    return _analyse(
        img,
        colours=colours,
        tolerance=tolerance,
        min_area=min_area,
        max_components=max_components,
    )


# --- silhouette tracing ------------------------------------------------------


def _boundary(component: set[tuple[int, int]]) -> list[tuple[int, int]]:
    """Moore-neighbour boundary of a 4-connected pixel set, clockwise from the top-left pixel."""
    start = min(component, key=lambda point: (point[1], point[0]))
    # 8-neighbourhood clockwise starting from west
    directions = [(-1, 0), (-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1)]
    contour = [start]
    current = start
    backtrack = 0  # index of the direction we came from
    for _ in range(len(component) * 8 + 16):
        found = False
        for step in range(1, 9):
            index = (backtrack + step) % 8
            dx, dy = directions[index]
            candidate = (current[0] + dx, current[1] + dy)
            if candidate in component:
                contour.append(candidate)
                current = candidate
                backtrack = (index + 4) % 8  # step back 1 from the direction we moved
                found = True
                break
        if not found:
            break
        if current == start and len(contour) > 2:
            break
    return contour[:-1] if len(contour) > 1 else contour


def _simplify(points: list[tuple[int, int]], epsilon: float) -> list[tuple[int, int]]:
    """Ramer-Douglas-Peucker polyline simplification (iterative)."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last <= first + 1:
            continue
        (x1, y1), (x2, y2) = points[first], points[last]
        dx, dy = x2 - x1, y2 - y1
        norm = math.hypot(dx, dy) or 1.0
        best_index, best_distance = -1, -1.0
        for index in range(first + 1, last):
            px, py = points[index]
            distance = abs(dy * px - dx * py + x2 * y1 - y2 * x1) / norm
            if distance > best_distance:
                best_index, best_distance = index, distance
        if best_distance > epsilon:
            keep[best_index] = True
            stack.append((first, best_index))
            stack.append((best_index, last))
    return [point for point, flag in zip(points, keep, strict=True) if flag]


def trace_raster(
    source: str,
    *,
    colour: str | None = None,
    tolerance: float = 30.0,
    min_area: float = 0.003,
    simplify: float = 2.0,
    max_shapes: int = 12,
    allow_photo: bool = False,
) -> dict[str, object]:
    """Trace flat silhouette(s) of a raster into polygon path data (to redraw, never to copy).

    Each component of ``colour`` (default: the largest non-background colour) becomes a closed
    polygon simplified with Ramer–Douglas–Peucker. A photograph (> 1024 colours) is refused:
    tracing it reproduces the picture, it is not own-work vector art — redraw the subject, or
    pass ``allow_photo=True`` if you really mean to trace.

    Returns ``{width, height, paths: [{d, bbox, area, vertices}], vertex_count, photo_likeness}``.
    """
    img = _load_rgb(source)
    pixels, width, height, factor = _prepare(img)
    likeness = _photo_likeness(pixels)
    if likeness > PHOTO_COLOUR_FLOOR and not allow_photo:
        raise InvalidArgument(
            f"this raster has more than {PHOTO_COLOUR_FLOOR} colours — it looks like a photograph; "
            "tracing it would copy the picture, not draw own-work vector art. Redraw the subject, "
            "or pass allow_photo=True to trace anyway"
        )
    palette = _palette(pixels, 6)
    target = colour or next(
        (str(entry["hex"]) for entry in palette[1:]),
        str(palette[0]["hex"]) if palette else "#000000",
    )
    rgb = tuple(int(target[i : i + 2], 16) for i in (1, 3, 5))
    mask = _mask(pixels, width, height, rgb, tolerance)  # type: ignore[arg-type]
    total = width * height
    paths: list[dict[str, object]] = []
    vertex_count = 0
    for area, (bx, by, bw, bh) in _components(mask, width, height):
        if area < min_area * total or len(paths) >= max_shapes:
            continue
        component: set[tuple[int, int]] = {
            (x, y) for y in range(by, by + bh) for x in range(bx, bx + bw) if mask[y * width + x]
        }
        # keep only the connected piece belonging to this component
        seed = min(component, key=lambda point: (point[1], point[0]))
        piece: set[tuple[int, int]] = set()
        stack = [seed]
        while stack:
            point = stack.pop()
            if point in piece:
                continue
            piece.add(point)
            for neighbour in (
                (point[0] - 1, point[1]),
                (point[0] + 1, point[1]),
                (point[0], point[1] - 1),
                (point[0], point[1] + 1),
            ):
                if neighbour in component and neighbour not in piece:
                    stack.append(neighbour)
        contour = _boundary(piece)
        if len(contour) < 3:
            continue
        simplified = _simplify(contour, simplify)
        vertex_count += len(simplified)
        points = [(x * factor, y * factor) for x, y in simplified]
        d = "M " + " L ".join(f"{x:g},{y:g}" for x, y in points) + " Z"
        paths.append(
            {
                "d": d,
                "bbox": {
                    "x": round(bx * factor, 1),
                    "y": round(by * factor, 1),
                    "width": round(bw * factor, 1),
                    "height": round(bh * factor, 1),
                },
                "area": int(area * factor * factor),
                "vertices": len(simplified),
            }
        )
    if not paths:
        raise InvalidArgument(f"no component of colour {target} is large enough to trace")
    return {
        "width": img.width,
        "height": img.height,
        "colour": target,
        "paths": paths,
        "vertex_count": vertex_count,
        "photo_likeness": likeness,
    }


def raster_overlay(
    source: str,
    *,
    colours: int = 6,
    tolerance: float = 30.0,
    min_area: float = 0.003,
    simplify: float = 2.0,
    max_shapes: int = 12,
) -> dict[str, object]:
    """The source image with the measured geometry drawn back on it, as a base64 PNG.

    Boxes (component bboxes) in blue, straight runs in red, traced silhouettes in green — so a
    measurement can be CHECKED visually instead of trusted. Returns ``{width, height, png_base64,
    components, segments, paths}``; decode the base64 to view it.
    """
    img = _load_rgb(source).copy()
    geometry = _analyse(
        img, colours=colours, tolerance=tolerance, min_area=min_area, max_components=24
    )
    draw = ImageDraw.Draw(img)
    components = cast(list[dict[str, Any]], geometry["components"])
    for component in components:
        bbox = component["bbox"]
        draw.rectangle(
            [bbox["x"], bbox["y"], bbox["x"] + bbox["width"], bbox["y"] + bbox["height"]],
            outline=(64, 120, 220),
            width=2,
        )
    segments = cast(list[dict[str, Any]], geometry["segments"])
    for segment in segments:
        draw.line(
            [(segment["x1"], segment["y1"]), (segment["x2"], segment["y2"])],
            fill=(220, 60, 60),
            width=2,
        )
    traced = trace_raster(
        source,
        tolerance=tolerance,
        min_area=min_area,
        simplify=simplify,
        max_shapes=max_shapes,
        allow_photo=True,
    )
    traced_paths = cast(list[dict[str, Any]], traced["paths"])
    for path in traced_paths:
        numbers = [
            [float(value) for value in pair.split(",")]
            for pair in str(path["d"]).replace("M ", "").replace(" Z", "").split(" L ")
        ]
        draw.polygon([(x, y) for x, y in numbers], outline=(40, 160, 90))
    from io import BytesIO

    buffer = BytesIO()
    img.save(buffer, format="PNG")
    return {
        "width": img.width,
        "height": img.height,
        "png_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
        "components": components,
        "segments": segments,
        "paths": traced_paths,
    }
