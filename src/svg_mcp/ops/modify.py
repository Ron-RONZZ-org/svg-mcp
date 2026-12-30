"""Modification ops: transform, restyle, rename, reparent, reorder, delete."""

from __future__ import annotations

import re
from typing import Literal

import inkex

from ..model.document import Document
from ..model.errors import InvalidArgument
from ..model.handles import NodeRef, names_node
from ..query.select import (
    PAINT_PROPERTIES,
    PRESENTATION_KEYS,
    canonical_paint,
    find_elements,
    own_style,
)
from .paint import resolve_paint_refs

Style = dict[str, str]
Point = tuple[float, float]

_WHERE_KEYS = frozenset(
    {
        "types",
        "name",
        "name_contains",
        "has_class",
        "within",
        "fill",
        "stroke",
        "paint",
        "stroke_width",
        "attrs",
    }
)


def _ref(element: object) -> NodeRef:
    return NodeRef(
        id=str(element.get_id()),  # type: ignore[attr-defined]
        tag=str(element.TAG),  # type: ignore[attr-defined]
        name=getattr(element, "label", None),
    )


@names_node
def set_name(doc: Document, target: str, name: str) -> NodeRef:
    element = doc.resolve(target)
    element.label = name
    return _ref(element)


def delete_node(doc: Document, target: str) -> str:
    element = doc.resolve(target)
    node_id = str(element.get_id())
    element.delete()
    return node_id


def delete_nodes(doc: Document, targets: list[str]) -> list[str]:
    """Delete several nodes in one call; returns the deleted ids.

    All targets are resolved BEFORE anything is deleted, so a bad/ambiguous target aborts the whole
    call (nothing is removed) rather than leaving a half-applied delete.
    """
    elements = [doc.resolve(t) for t in targets]
    deleted: list[str] = []
    for element in elements:
        deleted.append(str(element.get_id()))
        element.delete()
    return deleted


def set_transform(doc: Document, target: str, transform: str) -> NodeRef:
    """REPLACE a node's local transform (unlike apply_transform, which composes onto it).

    Pass an empty string (or ``"none"``) to clear the transform entirely.
    """
    element = doc.resolve(target)
    element.transform = inkex.Transform("" if transform == "none" else transform)
    return _ref(element)


def restyle(doc: Document, target: str, style: Style, *, replace: bool = False) -> NodeRef:
    """Merge ``style`` into the node's presentation (or replace it wholesale).

    ``@name`` paint shorthands on fill/stroke are resolved to ``url(#id)``, just like at creation.
    """
    element = doc.resolve(target)
    resolved = resolve_paint_refs(doc, style) or {}
    if replace:
        element.style = inkex.Style(resolved)
    else:
        merged = element.style
        merged.update(resolved)
        element.style = merged
    return _ref(element)


def restyle_many(doc: Document, edits: list[tuple[str, Style, bool]]) -> list[NodeRef]:
    """Apply many ``(target, style, replace)`` restyles in one call (a wholesale styling pass)."""
    return [restyle(doc, target, style, replace=replace) for target, style, replace in edits]


def restyle_matching(
    doc: Document,
    *,
    where: dict[str, object] | None = None,
    targets: list[str] | None = None,
    paint_map: dict[str, str] | None = None,
    set_style: Style | None = None,
    remove: list[str] | None = None,
    include_defs: bool = False,
    dry_run: bool = False,
) -> dict[str, object]:
    """Recolour or edit presentation properties on every node matching a predicate.

    ``where`` accepts the same predicates as ``find`` (types, within, fill, stroke, paint,
    stroke_width, attrs, name, name_contains, has_class). ``targets`` selects explicit nodes
    instead (mutually exclusive with ``where``).

    Mutations, applied to each matched node's OWN declarations (never inherited values):
      - ``paint_map`` rewrites any paint-valued property (fill, stroke, stop-color, colour, …)
        whose canonical value is a key to the mapped value;
      - ``set_style`` merges presentation properties (paint shorthands resolved like restyle);
      - ``remove`` deletes the named presentation keys from the node's style/attributes.
    Geometry and identity properties are refused. ``dry_run`` reports what would change without
    modifying the document.
    """
    if where is not None and targets is not None:
        raise InvalidArgument("pass either where or targets, not both")
    if where is None and targets is None:
        raise InvalidArgument("restyle_matching needs either where or targets")
    if where is not None:
        unknown = sorted(set(where) - _WHERE_KEYS)
        if unknown:
            raise InvalidArgument(f"unknown where predicate(s): {', '.join(unknown)}")
    remove_keys = list(remove or [])
    illegal = sorted(key for key in remove_keys if key not in PRESENTATION_KEYS)
    if illegal:
        raise InvalidArgument(
            "refusing to remove non-presentation key(s): "
            + ", ".join(illegal)
            + " (geometry and identity attributes are protected)"
        )
    canon_map: dict[str, str] = {}
    for source, target_value in (paint_map or {}).items():
        key = canonical_paint(source)
        if key is not None:
            canon_map[key] = target_value
    resolved_set = resolve_paint_refs(doc, set_style) if set_style else None
    if targets is not None:
        elements = [doc.resolve(target) for target in targets]
    else:
        assert where is not None
        elements = find_elements(
            doc,
            include_defs=include_defs,
            **where,  # type: ignore[arg-type]
        )

    by_key: dict[str, int] = {}
    changed_nodes: list[str] = []
    for element in elements:
        inline = dict(element.style)
        own = own_style(element)
        modified = False

        def bump(key: str) -> None:
            by_key[key] = by_key.get(key, 0) + 1

        if canon_map:
            for prop in PAINT_PROPERTIES:
                if prop in inline:
                    current = str(inline[prop])
                    mapped = canon_map.get(canonical_paint(current) or "")
                    if mapped is not None and mapped != current:
                        inline[prop] = mapped
                        modified = True
                        bump(prop)
                elif prop in element.attrib:
                    current = str(element.get(prop))
                    mapped = canon_map.get(canonical_paint(current) or "")
                    if mapped is not None and mapped != current:
                        if not dry_run:
                            element.set(prop, mapped)
                        modified = True
                        bump(prop)

        if resolved_set:
            for key, value in resolved_set.items():
                if inline.get(key) == value or own.get(key) == value:
                    continue
                inline[key] = value
                modified = True
                bump(key)

        if remove_keys:
            for key in remove_keys:
                if key in inline:
                    del inline[key]
                    modified = True
                    bump(key)
                if key in element.attrib:
                    if not dry_run:
                        element.attrib.pop(key, None)
                    modified = True
                    bump(key)

        if modified:
            changed_nodes.append(str(element.get_id()))
            if not dry_run:
                if inline:
                    element.style = inkex.Style(inline)
                else:
                    element.attrib.pop("style", None)

    return {
        "matched": len(elements),
        "changed": len(changed_nodes),
        "by_key": by_key,
        "nodes": changed_nodes[:50],
        "skipped": [],
        "dry_run": dry_run,
    }


_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_TRANSLATE_TAGS: dict[str, tuple[str, ...]] = {
    "text": ("x", "y"),
    "tspan": ("x", "y"),
    "flowroot": ("x", "y"),
    "rect": ("x", "y"),
    "use": ("x", "y"),
    "image": ("x", "y"),
    "circle": ("cx", "cy"),
    "ellipse": ("cx", "cy"),
    "line": ("x1", "y1", "x2", "y2"),
}
_AXIS_DELTA = {"x": 0, "y": 1, "cx": 0, "cy": 1, "x1": 0, "y1": 1, "x2": 0, "y2": 1}


def _fmt_num(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _shift_numbers(value: str | None, delta: float, *, absent: float | None = None) -> str | None:
    """Shift every number in a coordinate attribute by ``delta``."""
    if value is None:
        return None if absent is None else _fmt_num(absent + delta)
    text = str(value)

    def replace(match: re.Match[str]) -> str:
        return _fmt_num(float(match.group(0)) + delta)

    return _NUMBER.sub(replace, text)


def _translation_only(transform: inkex.Transform) -> tuple[float, float] | None:
    """Return ``(dx, dy)`` when the transform is a pure translation, else None."""
    a, b, c, d, e, f = transform.to_hexad()
    tol = 1e-6
    if abs(a - 1.0) > tol or abs(d - 1.0) > tol or abs(b) > tol or abs(c) > tol:
        return None
    return float(e), float(f)


def bake_transforms(
    doc: Document,
    *,
    targets: list[str] | None = None,
    text_only: bool = False,
) -> dict[str, object]:
    """Fold translation-only ``transform`` attributes into coordinate attributes and clear them.

    Works on elements whose position is carried by translatable attributes: ``<text>``/``<tspan>``
    (``x``/``y``, and a text's ``<tspan>`` children's own ``x``/``y``), ``<rect>``/``<use>``/
    ``<image>`` (``x``/``y``), ``<circle>``/``<ellipse>`` (``cx``/``cy``) and ``<line>``
    (``x1``/``y1``/``x2``/``y2``). Path-like geometry (``d``/``points``) has no position
    attribute and is skipped with a reason. Only translation transforms are baked; rotation,
    scale, skew or a matrix are skipped untouched.

    With ``targets`` omitted, every suitable node in the document is considered (``text_only``
    restricts that sweep to text/tspan nodes). Returns
    ``{baked, nodes: [{id, tag, dx, dy}], skipped: [{id, reason}]}``.
    """
    if targets is not None:
        candidates = [doc.resolve(target) for target in targets]
    else:
        candidates = [
            element
            for element in doc.svg.descendants()
            if element is not doc.svg
            and (text_only or not Document._in_defs(element))
            and element.get("transform")
        ]
        if text_only:
            candidates = [
                element
                for element in candidates
                if isinstance(element, (inkex.TextElement, inkex.Tspan))
            ]

    baked: list[dict[str, str | float]] = []
    skipped: list[dict[str, str]] = []
    for element in candidates:
        node_id = str(element.get_id())
        transform_text = element.get("transform")
        if not transform_text:
            continue
        tag = str(element.tag).rsplit("}", 1)[-1]
        if text_only and not isinstance(element, (inkex.TextElement, inkex.Tspan)):
            skipped.append({"id": node_id, "reason": "not a text/tspan node"})
            continue
        delta = _translation_only(element.transform)
        if delta is None:
            skipped.append({"id": node_id, "reason": "non-translation transform"})
            continue
        dx, dy = delta
        keys = _TRANSLATE_TAGS.get(tag)
        if keys is None:
            skipped.append({"id": node_id, "reason": f"<{tag}> has no translatable position"})
            continue
        for key in keys:
            shift = dx if _AXIS_DELTA[key] == 0 else dy
            new_value = _shift_numbers(element.get(key), shift, absent=0.0)
            if new_value is not None:
                element.set(key, new_value)
        if isinstance(element, inkex.TextElement):
            for child in element:
                if not isinstance(child, inkex.Tspan):
                    continue
                for key in ("x", "y"):
                    if child.get(key) is not None:
                        child.set(
                            key, _shift_numbers(child.get(key), dx if key == "x" else dy) or ""
                        )
        element.attrib.pop("transform", None)
        baked.append({"id": node_id, "tag": tag, "dx": dx, "dy": dy})
    return {"baked": len(baked), "nodes": baked, "skipped": skipped}


def reparent(
    doc: Document,
    target: str,
    new_parent: str | None,
    index: int | None = None,
    keep_world_position: bool = False,
    above: str | None = None,
    below: str | None = None,
) -> NodeRef:
    """Move a node under a new parent (root if None), optionally at a child index.

    For stacking, prefer ``above``/``below`` (a sibling node id/name) over counting indices:
    SVG paints later siblings on top, so ``below=bezel`` places the node just before ``bezel``
    (rendered beneath it) and ``above=bezel`` just after (rendered on top). When ``above``/``below``
    is given the parent is taken from that reference node; ``new_parent``/``index`` are ignored.

    With ``keep_world_position``, the node's local transform is recomputed so it does not
    visually jump despite the change of ancestor transforms.
    """
    element = doc.resolve(target)
    if above is not None or below is not None:
        reference = doc.resolve(above if above is not None else below)  # type: ignore[arg-type]
        parent_element = reference.getparent()
        if parent_element is None:
            raise InvalidArgument("cannot place relative to the document root")
    else:
        parent_element = doc.resolve_parent(new_parent)
    if keep_world_position:
        world = element.composed_transform()
        parent_ctm = parent_element.composed_transform()
        element.transform = (-parent_ctm) @ world
    if above is not None:
        reference.addnext(element)
    elif below is not None:
        reference.addprevious(element)
    elif index is None:
        parent_element.add(element)
    else:
        parent_element.insert(index, element)
    return _ref(element)


def _compose(doc: Document, target: str, applied: object) -> NodeRef:
    """Compose ``applied`` onto a node's transform, in parent space (before its existing one)."""
    element = doc.resolve(target)
    element.transform = applied @ element.transform
    return _ref(element)


def translate_node(doc: Document, target: str, dx: float, dy: float) -> NodeRef:
    """Move a node by (dx, dy)."""
    transform = inkex.Transform()
    transform.add_translate(dx, dy)
    return _compose(doc, target, transform)


def rotate_node(doc: Document, target: str, degrees: float, center: Point | None = None) -> NodeRef:
    """Rotate a node by ``degrees``, optionally about a center point (else its local origin)."""
    transform = inkex.Transform()
    if center is not None:
        transform.add_rotate(degrees, center)
    else:
        transform.add_rotate(degrees)
    return _compose(doc, target, transform)


def scale_node(
    doc: Document,
    target: str,
    sx: float,
    sy: float | None = None,
    center: Point | None = None,
) -> NodeRef:
    """Scale a node by (sx, sy) — ``sy`` defaults to ``sx`` — optionally about an anchor point."""
    sy = sx if sy is None else sy
    transform = inkex.Transform()
    if center is not None:
        cx, cy = center
        transform.add_translate(cx, cy)
        transform.add_scale(sx, sy)
        transform.add_translate(-cx, -cy)
    else:
        transform.add_scale(sx, sy)
    return _compose(doc, target, transform)


def skew_node(doc: Document, target: str, axis: Literal["x", "y"], degrees: float) -> NodeRef:
    """Skew a node along the x or y axis by ``degrees``."""
    transform = inkex.Transform()
    if axis == "x":
        transform.add_skewx(degrees)
    else:
        transform.add_skewy(degrees)
    return _compose(doc, target, transform)


def apply_transform(doc: Document, target: str, transform: str) -> NodeRef:
    """Compose any raw SVG transform string (e.g. ``"rotate(45 100 100)"``) onto a node."""
    return _compose(doc, target, inkex.Transform(transform))


def ungroup(doc: Document, target: str) -> list[str]:
    """Dissolve a group/layer, baking its transform into its children (preserving their world
    position) and moving them into the group's parent. Returns the freed children's ids."""
    group = doc.resolve(target)
    parent = group.getparent()
    index = parent.index(group)
    group_transform = group.transform
    moved: list[str] = []
    for child in list(group):
        child.transform = group_transform @ child.transform
        parent.insert(index, child)
        index += 1
        moved.append(str(child.get_id()))
    group.delete()
    return moved


def to_front(doc: Document, target: str) -> NodeRef:
    """Raise a node to the top of its parent's stacking order (drawn last)."""
    element = doc.resolve(target)
    element.getparent().append(element)
    return _ref(element)


def to_back(doc: Document, target: str) -> NodeRef:
    """Lower a node to the bottom of its parent's stacking order (drawn first)."""
    element = doc.resolve(target)
    element.getparent().insert(0, element)
    return _ref(element)


def raise_node(doc: Document, target: str) -> NodeRef:
    """Raise a node one step up its parent's stacking order."""
    element = doc.resolve(target)
    parent = element.getparent()
    index = parent.index(element)
    if index < len(parent) - 1:
        parent.remove(element)
        parent.insert(index + 1, element)
    return _ref(element)


def lower_node(doc: Document, target: str) -> NodeRef:
    """Lower a node one step down its parent's stacking order."""
    element = doc.resolve(target)
    parent = element.getparent()
    index = parent.index(element)
    if index > 0:
        parent.remove(element)
        parent.insert(index - 1, element)
    return _ref(element)


@names_node
def duplicate(
    doc: Document, target: str, into: str | None = None, style: Style | None = None
) -> NodeRef:
    """Duplicate a node (fresh id, name suffixed ``-copy``); optionally move it and restyle it.

    The copy's friendly name gets a ``-copy`` suffix so it doesn't collide with the original
    under name-based resolution. The deep copy preserves geometry, parametric specs (so a copied
    squircle/star/… stays editable), and transform. Pass ``style`` to REPLACE the copy's top-level
    style in the same call (handy for cloning a shape in a different color); paint shorthands
    (``@name``) and ``url(#id)`` refs are resolved. Omit ``style`` to keep the original's style.
    """
    element = doc.resolve(target)
    copy = element.duplicate()
    label = getattr(copy, "label", None)
    if label:
        copy.label = f"{label}-copy"
    if into is not None:
        doc.resolve_parent(into).add(copy)
    if style is not None:
        copy.style = inkex.Style(resolve_paint_refs(doc, style) or {})
    return _ref(copy)
