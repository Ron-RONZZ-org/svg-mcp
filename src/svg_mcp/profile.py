"""Tool profiles: a curated subset of the 180+ tools for a focused model.

The server registers every tool when no profile is set (upstream behaviour). A profile keeps
only the named tools and swaps in a focused instruction block, so a model is not asked to pick
from the whole catalogue. The model's own MCP tool filter remains a second, optional gate.
"""

from __future__ import annotations

#: The illustration workflow: build with facades/primitives, place labels and math, audit,
#: render, export. Charts, diagrams, effects and the live preview are deliberately absent.
ILLUSTRATOR: frozenset[str] = frozenset(
    {
        # session / document
        "create_session",
        "end_session",
        "create_document",
        "load_theme",
        "set_theme_variant",
        "set_background",
        "set_canvas",
        "list_documents",
        "current_context",
        "export_svg",
        "render_document",
        "render_svg",
        "import_svg",
        # primitives
        "add_rect",
        "add_circle",
        "add_line",
        "add_arrow",
        "add_arrows",
        "add_arrow_on_path",
        "edit_arrow",
        "add_path",
        "add_paths",
        "add_loads",
        "add_text",
        "create_group",
        "add_image",
        # layout sections
        "add_section",
        "edit_section",
        "pin_node",
        "reflow_layout",
        "set_layout_policy",
        # structure
        "translate_node",
        "rotate_node",
        "scale_node",
        "reparent",
        "space_vertical",
        "duplicate",
        "delete_node",
        "delete_nodes",
        "edit_text",
        "edit_texts",
        "edit_text_block",
        "restyle",
        "restyle_matching",
        "bake_transforms",
        "bake_markers",
        "find",
        "outline",
        "describe_node",
        "path_point",
        # shape extras
        "boolean",
        "offset_path",
        "add_variable_width_path",
        "add_squircle",
        "add_rounded_polygon",
        "add_pill",
        "define_clip",
        "define_mask",
        "apply_clip",
        "apply_mask",
        # 3D solids
        "add_box3d",
        "add_sphere3d",
        "add_cone3d",
        "add_cylinder3d",
        # annotations
        "add_labels",
        "add_callout",
        "add_legend",
        # interactive figures
        "add_hotspot",
        "add_bubble",
        "add_popup_tour",
        "add_svg_embed",
        # text / math
        "measure_text",
        "list_theme_tokens",
        "text_to_path",
        "list_fonts",
        "add_math",
        "add_attribution",
        # raster measurement (before redrawing a diagram)
        "raster_geometry",
        "trace_raster",
        "raster_overlay",
        # quality
        "audit_document",
        "validate_svg",
    }
)

PROFILES: dict[str, frozenset[str]] = {"illustrator": ILLUSTRATOR}

ILLUSTRATOR_INSTRUCTIONS = """\
svg-mcp is the illustration toolkit. Build the figure with tool calls; never hand-write SVG.

- `create_session` once, then `create_document`, then `load_theme(document_id, name="house")`.
  For a standalone illustration load `variant="dark"`, then `set_background()`; the ground rect
  takes the theme's `--canvas` and every role its `--ink`, so do not set colours per element.
- Prefer the facades: `add_box3d` / `add_sphere3d` / `add_cone3d` / `add_cylinder3d` for solids
  (wireframe; hidden edges are dashed); `add_callout` / `add_legend` for annotations.
- Labels: `add_labels` (real font metrics, collision placement, leader lines). Never place two
  labels by hand.
- Math: `add_math` for any formula inside the figure; never Unicode superscripts or bare
  operators in `<text>`.
- Arrows: `add_arrow(start=…, end=…)` draws a straight arrow as ONE node (shaft + filled head,
  head sized from the stroke width unless given); `edit_arrow` re-aims or resizes it.
- Loads: `add_loads(target=…, kind="distributed"|"point", …)` lands every arrow tip on the
  member's surface (default target = the solid `deformed-…` node; tails follow the member).
  `path_point` returns where a vertical/horizontal line meets a node's outline.
- Attribution: `add_attribution(author=…, file_url=…, licence=…, licence_url=…)` places the
  built-in credit at centre-bottom (two links: the File: page and the licence deed). Pass
  `source_line` for a completely redrawn port and `lead="Adapted from … by"` for a derivative.
- A theme's `[type_scale]` drives text/label/math size from the canvas; an explicit size wins.
- Revise in place: `edit_text`/`edit_texts` rewrite labels, `restyle` changes a node's paint,
  `restyle_matching` bulk-recolours every node matching a style/attribute predicate (`find`
  shares the predicates); `delete_node` / `delete_nodes` remove a node outright.
- Adapting imported SVG: `bake_transforms` folds translated text back into x/y, `bake_markers`
  materialises marker dots/arrowheads as real geometry, `set_canvas` extends or scales the
  canvas (and repaints the ground). Never hide an unwanted node with a near-zero scale —
  it stays in the file and keeps tripping the audit.
- Layout: put content in `add_section(layout=...)` groups (`parent=<section>` on constructors) then
  call `reflow_layout`; override a node with `edit_section` / `pin_node` instead of coordinates.
- `audit_document` after building: every error is fatal (canvas overflow, text collisions,
  hand-rolled math, upload-unsafe content); fix and re-audit.
- Interactive popups: `add_hotspot` + `add_bubble` (nested bubble, auto bullets, optional
  allowed-origin diagram via `<image href>`), optional `add_popup_tour`; `add_svg_embed` places a
  referenced SVG File as `<image href>`. Never inline diagram paths.
- `render_document` to see it, iterate, then `export_svg(path=...)` and `validate_svg`.
- `execute_code` may compute values, but the document is built with these tools.
"""


def active_profile(name: str | None) -> frozenset[str] | None:
    """The allowlist for ``name``, or ``None`` for the full tool set."""
    if not name:
        return None
    try:
        return PROFILES[name]
    except KeyError as exc:
        raise ValueError(
            f"unknown SVG_MCP_PROFILE {name!r}; known profiles: {', '.join(sorted(PROFILES))}"
        ) from exc


def instructions_for(name: str | None, default: str) -> str:
    if name == "illustrator":
        return ILLUSTRATOR_INSTRUCTIONS
    return default
