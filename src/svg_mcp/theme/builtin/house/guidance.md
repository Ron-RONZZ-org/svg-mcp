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
