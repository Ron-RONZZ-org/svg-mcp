# Motion — animated SVG

Motion is authored as **tracks on the document**, not as hand-written CSS. A track is a
`@keyframes` animation (or a SMIL element) bound to one node; the server writes the stylesheet
and the binding for you, and can freeze any instant into an image so you can *see* the motion.

The deliverable is still one standalone `.svg`: CSS `@keyframes` and SMIL, no JavaScript. A
reader's browser plays it; resvg (and so every `render_document` preview) paints only the base
state, which is why sampling matters.

## The loop

1. Build (or `import_svg`) the finished still first, and look at it. An animation of a wrong
   drawing is a wrong animation.
2. `add_animation(targets=…, keyframes=…, duration=…)` per moving thing.
3. `render_filmstrip(document_id, frames=6)` and **look at the strip**. A single render proves
   nothing about movement.
4. `render_document(document_id, at=1.2)` when you need one exact instant (layout, a still).
5. `audit_document` — dangling tracks, jumping loops and off-canvas frames are reported.
6. `export_svg(path="/exports/<kebab-case>.svg")`.

## A track

```text
add_animation(
  targets="piston", duration="1.6s",
  keyframes=[
    {"offset": "from", "properties": {"transform": "translate(0, 40px)"}},
    {"offset": "to",   "properties": {"transform": "translate(0, 0px)"}},
  ],
  easing="ease-out", iterations="infinite", direction="alternate",
  transform_origin="center")
```

- `offset` is 0–1, 0–100 (%), or `"from"`/`"to"`.
- `properties` are CSS declarations in camelCase or kebab-case. Values may name theme tokens
  where a colour is expected (`fill: "series-2"`).
- `transform_origin` matters for **rotate and scale** (the default is the node's bounding-box
  centre); a translate is origin-independent. The emitter writes the anchor into **every**
  keyframe stop (`transform-box:view-box;transform-origin:<x>px <y>px`; `"center"` is resolved
  from the live node exactly as the sampler resolves it), so a browser scales a bar from its
  baseline and turns a dial about its centre. Do not hand-write `transform-origin` into the
  keyframes unless you intend to override the track's origin.
- `targets` takes one handle or a list; `stagger=0.12` offsets the list (a build-up in one
  call). A group animates as a whole.
- Re-adding a name **replaces** that track, so iterate freely; `list_animations` shows what is
  live, and `delete_animation(name)` removes one.
- Several tracks on one node compose (e.g. a draw-on and a pulse): each is a separate track.

## Timing that reads

| motion | duration | easing |
|---|---|---|
| entrance, reveal | 0.6–1.0 s | `ease-out` |
| draw-on | 0.8–1.5 s | `ease-in-out` |
| back-and-forth loop | 1.2–2.4 s per direction | `ease-in-out` |
| continuous rotation or travel | 3–8 s per cycle | `linear` |
| stagger between siblings | 0.1–0.15 s | — |

Keep the piece to 4–8 s. A loop must close: the last frame has to equal the first. For a
ping-pong, `direction="alternate"` closes automatically; for a one-way loop the first and last
keyframes must match, and the audit warns when they do not (`motion-loop-jump`).

A **continuous spin** (`rotate(0deg)` → `rotate(360deg)` under `direction="normal"`, `linear`)
is closed: a full turn is the start state again, and the audit treats angles modulo 360°. Do not
put `alternate` on a spin — it winds up then unwinds, which reads as a bounce. `alternate` is
only for genuinely back-and-forth motion.

## Draw-on (`dash="auto"`)

A stroke that draws itself is a dashed path whose offset runs to zero:

```text
add_animation(targets="outline", dash="auto", duration="1.2s", easing="ease-in-out")
```

`dash="auto"` measures the path (by integration, not chord flattening, so the tip is not left
unpainted), sets `stroke-dasharray`, and animates `stroke-dashoffset` from the length to 0. The
length is re-measured whenever the path changes, so editing the geometry keeps the draw-on
honest. The target must be a `<path>`; pass a number instead of `"auto"` to pin a length.

## SMIL — when CSS cannot express it

CSS cannot follow an arbitrary path, and it replaces the whole `transform` attribute. For those
cases use `add_smil_animation`:

| what | call |
|---|---|
| an element travelling along a path | `kind="animateMotion", path="M …", rotate="auto", dur="4s"` |
| rotate / scale / translate on a node | `kind="animateTransform", type="rotate", from_value="0", to_value="360"` |
| one presentation attribute | `kind="animate", attribute_name="opacity", from_value="0", to_value="1"` |

`REPEAT_COUNT`: `repeat_count="indefinite"` loops; `fill_mode="freeze"` holds the last state.
Frames are sampled for `animateMotion`, `animateTransform` and attribute `<animate>`. A **path
morph** (`attribute_name="d"`) cannot be sampled — the filmstrip shows the base path, and the
audit reports `motion-smil-unsampled`. If you need a shape to change, prefer cross-fading two
shapes or animating a transform.

## What the audit checks

- `motion-dangling` (error) — a track's target was deleted.
- `motion-static-transform` (warning) — the node has a static `transform` and a transform
  track; CSS replaces it during playback, so fold that offset into the keyframes.
- `motion-loop-jump` (warning) — an infinite one-way loop whose ends differ.
- `motion-text-travel` (warning) — a labels travel in a loop; labels should stay put while read.
- `motion-off-canvas` (warning) — a node leaves the canvas at a sampled time.
- `motion-smil-unsampled` (note) — a `d` morph, which no frame can show.
- `motion-many` (note) — more than four concurrent tracks.
- `motion-scale-origin` (warning) — a `<rect>` scale track uses the default centre origin;
  set `transform_origin` to the baseline (`scaleY`) or edge (`scaleX`) so bars stay on their axis.
- `motion-css-origin` (error) — the emitted `@keyframes` (and the node style) name no
  `transform-origin` for a rotate/scale/skew track, so a browser would use the canvas origin
  `(0, 0)`. The filmstrip cannot see this (it bakes from the track metadata); audit catches it.

## Export and round-trip

`export_svg` writes the `@keyframes`, the inline bindings and any SMIL children into the SVG, plus
a `data-svgmcp-motion` stamp carrying the tracks. `import_svg` reads that stamp back, so an
exported animation can be re-imported, re-timed (`add_animation` with the same name replaces it)
or re-coloured. A foreign SVG keeps its own CSS (the browser plays it), but its animations are
opaque to the sampler.

Filmstrips and `at=` renders are inspection only — never upload a strip; the SVG is the figure.
