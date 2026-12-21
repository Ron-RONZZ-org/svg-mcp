# Interactive SVG figures in svg-mcp

The InteractiveSvg MediaWiki extension (`{{#interactive-svg:File.svg}}`) reads two group
labels: `inkscape:label="hotspot-<key>"` (the marker that receives hover/focus/tap) and
`inkscape:label="bubble-<key>"` (the info card, base opacity 0). svg-mcp carries this contract
as first-class tools so the model never hand-builds the nesting, CSS or animation.

## Tools

| Tool | Purpose |
|---|---|
| `add_hotspot(key, x, y, number, …)` | creates `hotspot-<key>` with disc, number, ring, transparent hit bridge, optional pulse track (`m-pulse-ring-<key>`). |
| `add_bubble(hotspot, title, bullets=[…], …)` | creates **nested** `bubble-<key>` inside the hotspot; wraps bullets by font metrics; writes base `opacity:0` + the hover/focus/active-key CSS into the document stylesheet. |
| `add_popup_tour(keys=[…], duration=12)` | adds staggered opacity tracks named `m-tour-bubble-<key>`; the extension stops any track whose name contains `tour` in inline embeds while raw SVG still plays the tour. |
| `add_svg_embed(href, x, y, width, height, …)` | places an allowed-origin diagram as `<image href="…">` only (no vector/base64 inlining). |

The bubble CSS is regenerated from the live DOM on every sync:

```css
#bubble-id { pointer-events: none; }
#hotspot-id:hover #bubble-id,
#hotspot-id:focus-within #bubble-id,
.isvg-svg[data-interactive-active="key"] #bubble-id {
  pointer-events: auto; opacity: 1 !important;
}
```

Nesting the bubble inside its hotspot is what makes the popup stay open while the pointer is
over it: the extension clears its active key on the hotspot's `mouseleave`, and a descendant
bubble keeps the pointer inside the hotspot subtree. The invisible hit circle in `add_hotspot`
bridges the gap between the marker and the card edge.

## Remote content policy

`safeUri` equivalent: `src/svg_mcp/urlpolicy.py`:

- fragments `#…` and embedded raster data URIs (`data:image/png|jpeg|gif|webp|avif`) always
  allowed;
- root-relative `/…` and relative paths are same-origin automatically;
- absolute `http(s)` URLs must match `site_origin` (default `https://librescience.org`) or an
  `allowlist` entry (origin or URL prefix);
- `path_restrictions` is optional and empty by default;
- `no_remote_content=true` (`SVG_MCP_NO_REMOTE_CONTENT=1` or per-call argument) rejects every
  non-fragment, non-raster reference.

`add_bubble(diagram={href, height, …})` and `add_svg_embed` validate `href` against this policy
and emit only `<image href>`; the File: SVG is uploaded once and referenced, so the main figure
source stays readable.

Render previews inline allowed remote images as data URIs (with timeout, byte cap and cache) so
the referenced diagram is visible in `render_document` / `render_filmstrip`. A static
MediaWiki File page renders an SVG through `<img>`, where external references may not load;
interactive inline embeds and the raw SVG view are the supported surfaces for referenced
diagrams.

## Audit behaviour

- text collisions between different `bubble-<key>` groups are ignored (only one bubble shows at
  a time); two texts in the same bubble still collide;
- warnings: `interactive-hotspot-missing`, `interactive-bubble-not-nested`,
  `interactive-duplicate-hotspot`.
