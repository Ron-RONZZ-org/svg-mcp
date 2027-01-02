# The house illustration theme

Times-family type, ink outlines, flat fills. It serves the bare categories, so a plain shape is
an ink outline and a plain text node is serif ink.

## Roles

- `title` — the name of the whole picture.
- `subtitle` — a qualifier under a title.
- `label` — text on or beside a node.
- `caption` — a unit, a source, a note (muted).

Pass `role=` to `add_text`; the role carries family, weight and ink, and (through the
canvas-relative scale below) the size.

## Type scale

The theme declares a canvas-relative `[type_scale]` — a multiple of the canvas's SMALLER side:
`title` 1/16, `subtitle` 1/20, `label` 1/20, `caption` 1/24, `math` 1/20. `add_text(role=…)`,
`add_labels` and `add_math` apply it automatically when no explicit size is given and the
canvas's smaller side is at least 200 units. The stylesheet's px ramp is the icon-scale fallback
for smaller (pictogram/icon) canvases, NOT the size for an 800–1200 unit illustration. An
explicit `font-size`/`size` always wins.

## Ground and variants

The theme has a light base and a `dark` variant. For a standalone illustration load
`load_theme(..., variant="dark")` and call `set_background()`: the `.ground` rect takes
`--canvas` and every role takes `--ink`, so the whole figure flips without per-element colours.
Never leave a standalone illustration on a transparent canvas — the viewer's theme then becomes
the ground and dark ink can vanish.


## Series colours on the dark ground

`house-series-1…8` paint the palette from `--series-1…8`. The dark variant lifts those tokens
(navy `#5b9bd5`, amber `#e0912f`, purple `#b98ed6`, teal `#4fa392`, grey `#9aa9b3`, plum
`#cf7a9e`, grey-blue `#a3b0b8`, green `#57a08e` — each ≥ 5.2:1 on `#0f2230`; the base values
fall to 1.9–3.7:1). Read the resolved values with `list_theme_tokens(document_id)` instead of
hand-picking hexes.

A `house-series-N` class sets both `fill` and `stroke`. For a stroke-only line add
`style={"fill": "none"}` (inline style wins over the class); for a fill-only swatch add
`style={"stroke": "none"}`.

## Weight

`add_text(role="label", weight="bold")` (and `add_text_block`) sets `font-weight` without
hard-coding a size — the role still carries the canvas-relative size.

## Annotation roles

`legend` is served by this theme: `add_legend` (or a chart's own legend) dresses the key box with
`.house-legend` — canvas ground, hairline ink edge — and its text in the house serif at 11px, so no
default-theme fallback is installed for a legend. A `callout` still falls back to the bundled
default theme: the house theme has no callout card rule yet.
