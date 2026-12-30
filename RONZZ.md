# ronzz.ORG fork of svg-mcp

This is a **GPL-2.0-or-later** fork of [`georgeharker/svg-mcp`](https://github.com/georgeharker/svg-mcp)
(the svg-mcp MCP server). It remains under the upstream licence; the upstream `LICENSE` applies
to the whole tree, including the additions below.

## Why this fork

The Veramiko Illustrator model needs to build SVG through tools (not hand-written markup or
`execute_code`) and to typeset formulas inside figures; the wiki rejects upload-unsafe SVG. This
fork adds:

- **`add_math`** — TeX → one path-only `<path>` (matplotlib mathtext, STIX, baseline at `y=0`),
  stamped with `data-math-spec` (source TeX + size) and an `aria-label` so a re-import can tell it
  from a plain path.
- **`add_labels`** — real `measure_text` metrics, collision-aware placement, leader lines.
- **`add_arrow` / `add_arrows` / `edit_arrow`** — a straight arrow as one `<path>` (shaft +
  filled head in one node, head proportional to the stroke width, parameters stored in
  `data-arrow-spec` so `edit_arrow` re-aims it); the bulk form is atomic.
- **`add_attribution`** — the artwork's built-in credit line at centre-bottom, with two
  `<a>` links (the File: page and the licence deed). The caller supplies the author and
  licence (no organisation-specific defaults); `source_line` and `lead` cover a completely
  redrawn port and a derivative port.
- **`audit_document`** — canvas bounds, text collisions, text-over-artwork, hand-rolled math,
  upload safety, and a `document-too-large` warning when the serialized SVG exceeds the
  wiki's 2 MiB native-render limit; every error is fatal before export.
- **Embedded raster sizing** — `add_image(max_px=…)` downscales an embedded image (Pillow,
  Lanczos; JPEG stays JPEG, WebP stays WebP, the rest becomes PNG) before base64-encoding
  it, so a figure carrying a photo can stay under that ceiling; placement is untouched.
- **`validate_svg`** — static upload-safety check (scripts, event handlers, external `href`,
  `foreignObject`, embedded SVG documents). An `<a>` link to `http(s)` is allowed, matching
  MediaWiki's SVG upload check.
- **3D solids** — `add_box3d`, `add_sphere3d`, `add_cone3d`, `add_cylinder3d` (wireframe,
  hidden edges dashed; one shared orthographic projection). Each solid is one `<g data-solid=…>`
  carrying its construction parameters, so a re-import recognises the solid instead of seeing
  unrelated flattened paths.
- **Filesystem confinement** — `SVG_MCP_READ_DIRS` / `SVG_MCP_WRITE_DIRS`; file paths are
  disabled when unset. `/health` probes every write directory (create + remove a probe file)
  and answers 503 when one refuses writes (a stale bind mount), the configured directories are
  probed at start-up, a configured directory is never auto-created, and a failed write raises
  `WriteDirError` naming the errno cause. `SVG_MCP_WRITE_UID` / `SVG_MCP_WRITE_GID` chown the
  directories (mode `0o775`) and files a write creates — for a root container writing into a
  volume read by a host user.
- **Tool profiles** — `SVG_MCP_PROFILE=illustrator` registers a curated subset.
- **The `house` theme** — Times-family type, ink outlines, flat fills; a `dark` variant and a
  canvas-relative `[type_scale]` (text/label/math size from `min(canvas)`, not a fixed px ramp).
- **`set_background`** — a full-canvas `.ground` rect painted by the theme's `--canvas` (so it
  follows the variant), marked as scenery so label collision and the audit ignore it.
- **Import/adapt toolkit** — `find` gained paint predicates (`fill`/`stroke`/`paint`,
  `stroke_width` exact or range, attribute globs, `include_defs`); `restyle_matching` bulk-maps
  paint values / sets / removes presentation keys on every match; `edit_texts` batches text
  edits; `bake_transforms` folds translation transforms into x/y; `bake_markers` materialises
  marker instances as real geometry and prunes unreferenced marker defs; `set_canvas`
  extends/scales the canvas and repaints the ground; `import_svg` tolerates an XML declaration
  and strips DOCTYPE during sanitisation; `add_attribution(wrap=true)` wraps the credit at
  caption size instead of shrinking it; `render_document`/`render_svg` accept `crop`/`zoom`.
  `audit_document` skips `<defs>` template geometry in canvas checks; text bboxes resolve CSS
  generic font families (sans-serif/serif/monospace) to installed faces.
- **Motion** — `add_animation` / `add_smil_animation` / `list_animations` /
  `delete_animation` / `render_filmstrip` / `render_document(at=…)`. A track registry on the
  document emits the `@keyframes` block, the inline binding and the SMIL children, and bakes a
  frozen frame for preview (resvg runs no animation) — a port of `arikusi/nakkas` (the former
  `anim-mcp` service), including a `data-svgmcp-motion` stamp for export/import round-trips.
  CSS transform tracks emit their resolved `transform-origin`/`transform-box` into every
  keyframe stop (the audit's `motion-css-origin` guards it). Design: [`docs/motion.md`](docs/motion.md).

- **Remote content policy** — `audit_document`, `validate_svg` and the render previews share
  one URL policy (`urlpolicy.py`): fragments + embedded raster data URIs always; root-relative
  and relative paths are same-origin automatically; absolute URLs matching `site_origin`
  (default `https://librescience.org`) or the configured `allowlist` (origins or URL prefixes)
  are allowed; optional `path_restrictions`; `no_remote_content=true`
  (`SVG_MCP_NO_REMOTE_CONTENT`) disables every remote reference. Preview renders fetch allowed
  refs (timeout + byte cap + cache) so referenced File: SVGs are visible in `render_document`.
- **Interactive SVG tools** — `add_hotspot` (``inkscape:label="hotspot-<key>"`` marker with
  hit bridge + pulse), `add_bubble` (nested ``bubble-<key>`` card with auto-wrapped bullets,
  hover/focus CSS, optional allowed-origin ``<image href>`` diagram slot), `add_popup_tour`
  (staggered `m-tour-bubble-<key>` tracks) and `add_svg_embed` (``<image href>`` only). The
  audit ignores cross-bubble text overlaps and warns unparented/missing hotspot pairs. See
  [`docs/interactive.md`](docs/interactive.md).

## Upstream

`origin` (Forgejo) is the source of truth; `github` is a mirror for CI and upstream PRs. The
additions are kept as small, independent changes so they can be proposed upstream; unmerged
work stays in this fork. The planned upstream PRs are: filesystem confinement, `validate_svg`,
`add_labels`, `audit_document`, tool profiles, `add_math` and the 3D solids.

## Image

`Dockerfile.ronzz` builds the arm64 production image (`ghcr.io/ron-ronzz-org/svg-mcp`) with the
`math` extra and Liberation Serif/DejaVu fonts. `.github/workflows/ronzz-ci.yml` publishes the
image on `main` (PR CI gates the merge; the `tests` job runs only on tags/manual dispatches) and
deploys it when `MCP_DEPLOY_ENABLED=true`.
