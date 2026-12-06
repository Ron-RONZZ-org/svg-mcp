# The house illustration theme

Times-family type, ink outlines, flat fills. It serves the bare categories, so a plain shape is
an ink outline and a plain text node is serif ink.

## Roles

- `title` — the name of the whole picture.
- `subtitle` — a qualifier under a title.
- `label` — text on or beside a node.
- `caption` — a unit, a source, a note (muted).

Pass `role=` to `add_text` rather than an inline `font-size`; the audit reports sizes outside
the ramp when they are supplied. An explicit `style` still wins.
