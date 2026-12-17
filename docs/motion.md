# Motion — animated SVG in svg-mcp

**Status:** implemented (2026-12-14; port of `nakkas` / anim-mcp).

Motion becomes a feature of the existing document model rather than a second
service. A `Track` registry on the `Document` is the single source of truth: the
stylesheet, the inline binding, the SMIL children and the frozen-frame sampler
are all derived from it. The Animator therefore gets the house theme,
`add_math`, `add_labels`, `audit_document` and `import_svg` by construction —
the same guarantees the Illustrator already has.

## Why

The Animator's second runtime (`anim-mcp`, a fork of `arikusi/nakkas`) had no
theme engine. An animated figure it produced for the wiki came out on a light
ground, in a sans font, with eight invented hex colours — because nothing in
that server knew what the house style was. The Illustrator had no such problem:
`load_theme(name="house", variant="dark")` supplies the ground, the ink and the
type, and `audit_document` gates the result.

Porting closes that gap at the root, and retires a Node runtime, a second MCP
connection and a second upload directory.

## What is ported, and what is not

| From nakkas / anim-mcp | Here |
|---|---|
| CSS `@keyframes` + SMIL semantics (`src/schemas/animations.ts`) | ported as a `Track` model |
| keyframe normalisation, timing/easing/fill-mode, value interpolation (`src/eyes/`) | ported to Python; expectations reused as unit tests |
| frozen-frame sampling and filmstrip | ported, re-based on the inkex DOM |
| save guard (`src/save-guard.ts`, 134 LOC) | **not ported** — `validate.py` already rejects scripts, event handlers, external refs and `@import` |
| `SVGConfig` element renderer (`src/renderer/`, 2.2k LOC) | **not ported** — replaced by the document primitives |
| zod schemas, artifact ids, HTTP transport, `describe_animation_schema` | **not ported** — replaced by FastMCP schemas, `document_id`, the server, and tool docstrings |

## Design principles

1. **The registry is truth.** Emission and sampling both read the same `Track`
   objects. The generated CSS is never parsed back — the re-derivation nakkas
   needed (`sampler.ts` re-implements offset normalisation, easing and unit
   handling) disappears.
2. **Keyframes in the sheet, binding inline.** CSS requires `@keyframes` in a
   stylesheet, but `animation-name`/`-duration`/… are ordinary properties and
   are carried in the target's `style=""`. No per-node animation classes, so no
   collision with theme classes and no class bookkeeping.
3. **Motion materialises at serialise time.** `Document.to_svg()` is the single
   choke point for both export and render (`serialize/__init__.py`), so motion is
   applied there. A `restyle(..., replace=True)` that wipes a node's inline
   style cannot lose its animation, and preview equals export.
4. **One container, filters in the prompt.** The deployment already runs
   `SVG_MCP_PROFILE=""` (all 193 tools registered) with each model's OWUI
   `toolFilter` as the gate. No new profile is added; the Animator's frontmatter
   gains the motion tools.
5. **Tokens are values.** A keyframe may name a theme token (`fill: "series-2"`,
   `stroke: "ink"`); it is resolved at materialisation, so an animated figure
   cannot drift off the house palette.

## Data model — `src/svg_mcp/model/motion.py`

```python
@dataclass(frozen=True, slots=True)
class Keyframe:
    offset: float | Literal["from", "to"]      # 0..1 or keyword; normalised on ingest
    properties: Mapping[str, str]              # camelCase or kebab-case → kebab internally

@dataclass(frozen=True, slots=True)
class Track:
    name: str                                  # CSS ident, unique in the document
    target: str                                # resolved node id (not a name that can drift)
    keyframes: tuple[Keyframe, ...]
    duration: float                            # seconds
    easing: str = "ease"
    delay: float = 0.0
    iterations: int | Literal["infinite"] = 1
    direction: Literal["normal", "reverse", "alternate", "alternate-reverse"] = "normal"
    fill: Literal["none", "forwards", "backwards", "both"] = "none"
    origin: Literal["center"] | tuple[float, float] | None = None
    kind: Literal["css", "smil"] = "css"
    smil: Mapping[str, str] = field(default_factory=dict)
```

`Document` gains `self.motion: MotionRegistry` beside `theme_css` and `styles`
(`model/document.py:83-90`). The registry validates on `add`: unique name, target
exists, at least two stops, offsets in range, known direction/fill/timing,
positive duration. Failures raise `MotionError` — a new subclass in
`model/errors.py` — naming the field and the offending value.

Tracks are keyed by the target's **id**, so renaming a node (`set_name`) cannot
orphan its motion, and `delete_node` is detected in the
audit rather than silently keeping a dead track.

## Serialisation

### Stylesheet

`ops/resources.py::_sync_stylesheet` gains one block, emitted **after** imported
CSS, theme blocks and named styles:

```css
@keyframes m-rise{0%{opacity:0;transform:translate(0,16px)}100%{opacity:1;transform:translate(0,0)}}
```

The block bypasses the theme pipeline deliberately: `theme/css.py:143` rejects
at-rules, so `@keyframes` can never pass through `parse_css`. Identifiers are
prefixed `m-` and validated as CSS idents, so they cannot collide with the
theme's `house-*` namespaces. Values are sanitised (`{}` and `</style>` removed)
as in `animation-renderer.ts:39-57`.

### Inline binding

For each target with tracks, materialisation writes longhand properties into the
node's style (comma-joined for several tracks on one node):

```
animation-name:m-rise,m-pulse; animation-duration:0.9s,1.6s;
animation-timing-function:ease-out,ease-in-out; animation-delay:0.3s,0s;
animation-iteration-count:1,infinite; animation-direction:normal,alternate;
animation-fill-mode:both,none
```

Longhands are used rather than the `animation` shorthand for the same reason
nakkas did: a missing component must not reset the others.

### SMIL

`kind="smil"` tracks materialise as child elements (`animate`,
`animateTransform`, `animateMotion`) marked `data-svgmcp-smil`; re-materialising
clears that marker's children first, so serialising twice cannot stack them.

### Round-trip stamp

`Document.to_svg()` writes `data-svgmcp-motion` on the root — a JSON array of the
tracks — mirroring `data-svgmcp-themes` (`model/document.py:23,361`).
`Document.from_svg` restores the registry, dropping any track whose target no
longer exists and recording an import note. Consequences:

- `export_svg` → `import_svg` round-trips motion, so a fetched figure can be
  re-timed or re-coloured rather than rebuilt;
- `render_filmstrip` works on an imported animation;
- a genuine foreign SVG keeps its CSS (playable) but is otherwise opaque: its
  animations cannot be sampled, which is the same limitation SMIL has.

## Sampling — `src/svg_mcp/ops/motion_sample.py`

resvg renders the base state only (no CSS animation, no SMIL), so a frame means
evaluating the tracks and baking the result onto a clone.

| piece | ported from | notes |
|---|---|---|
| `timeline(doc)`, `all_infinite(doc)` | `eyes/sampler.ts:50-68` | `max(delay + duration × count)` |
| `progress_at(track, t)` | `eyes/sampler.ts:97-137` | delay, iteration count, direction, fill-mode |
| `resolve_easing(spec)` | `eyes/easing.ts` | cubic-bezier (Newton + bisection), `steps()` |
| `lerp_value(a, b, t)` | `eyes/interpolate.ts` | transform lists → numbers with units → hex colour → discrete |
| `to_svg_transform(s)` | `eyes/interpolate.ts:111-145` | `translateX/scaleY` → SVG syntax; resvg drops the attribute otherwise |
| `origin_of(element)` | **not ported** | inkex supplies a real bbox; nakkas hand-derived it per element type (`eyes/sampler.ts:185-230`) |

`bake(doc, t)`:

1. `clone = copy.deepcopy(doc.svg)` — ids survive, so registry lookups work.
2. For every CSS track with a value at `t`, resolve the node in the clone and apply:
   - `transform` — set the **attribute**; when the value rotates or scales, wrap it
     as `translate(ox,oy) … translate(-ox,-oy)` about the origin, and drop
     `transform-origin`/`transform-box` from the clone (CSS `transform` replaces the
     attribute during an animation, so this is the faithful state);
   - everything else — set the attribute when it is one (`opacity`, `fill`,
     `stroke`, `fill-opacity`, `stroke-opacity`, `stroke-width`,
     `stroke-dashoffset`, `visibility`, `font-size`, `filter`, `clip-path`), else
     append to the clone's inline style. resvg reads both, so there is no
     "unsupported property" list except SMIL.
3. Strip the `animation-*` declarations from the clone: a frame must not animate.
4. Add one note when the document contains SMIL tracks (their elements show the
   base state), and one per track whose origin cannot be derived.

Origin: shapes and groups use `element.bounding_box()` (local frame, own
transform excluded — exactly what `transform-origin` means). Text has no shaped
bbox, so its origin is the anchor point, with `measure_text` as the fallback; if
neither is available the track is skipped for that frame and a note is emitted.

**The emitted CSS carries the same origin.** `MotionRegistry.css(resolve_origin)`
appends `transform-box:view-box` and `transform-origin:<x>px <y>px` to every stop
of a CSS track whose transform uses rotate/scale/skew (`css_anchor_properties`,
`model/motion.py`). `Document.motion_css()` supplies the resolver, so `"center"`
is resolved through `origin_of` — the emitted stylesheet and the baked frame agree
by construction. Without this a browser applies the SVG default origin `(0, 0)`:
bars scaled from the top of the canvas, a dial needle swinging round the canvas
corner — while the filmstrip, which bakes from the metadata origin, looked right.
An explicit `transform-origin` in a keyframe stop is left untouched (it overrides).

Frame times: `t_i = i·T/frames` when every track is infinite (so `t=T` is not
duplicated), otherwise inclusive across `[0, T]`.

### SMIL sampling

`animateMotion`, `animateTransform` and `<animate>` on a presentation attribute
are evaluated, not merely noted:

- `animateMotion` — the path is flattened once (the same helper as `dash="auto"`)
  and cumulative arc length gives the point at `t/dur` under `calcMode="linear"`
  (the default) and `"paced"`; `rotate="auto"` also writes the tangent as a
  rotation about that point. The result is a `transform` on the clone.
- `animateTransform` — `translate`/`scale`/`rotate` interpolate like their CSS
  counterparts and reuse the same origin wrapper.
- `<animate>` on a presentation attribute — scalar or hex-colour interpolation,
  written to the attribute (or the inline style).
- `<animate>` on `d` (path morphing) is **not** sampled: it needs command-by-command
  interpolation, so the clone keeps the base path. It is the only remaining
  unsampled case, and the frame reports it.

This is what makes the filmstrip trustworthy for a motion-path figure: recipe 4 is
SMIL, and without sampling every frame would show the base state.

## Draw-on and `dash="auto"`

A draw-on track sets `strokeDasharray` and `strokeDashoffset` to the path's
length. Rather than making the model measure it, `add_animation(dash="auto")`
computes the length **at materialisation**, so editing the path later re-computes
it on the next serialise.

The helper walks `path.to_absolute()` left to right, carrying the previous point
(`Arc.to_curves(prev)` needs it): `M/L/H/V/Z` contribute a chord, `C/S/Q/T` are
integrated, and `A` is expanded to cubics first. Curve length is the integral of
`|B'(t)|`, evaluated by 8-point Gauss–Legendre quadrature — exact to about 1e-8
for a cubic or quadratic (an arc inherits inkex's cubic approximation, ~0.001 %). Fixed-step chord flattening is **not** good enough: it always
under-estimates, and for draw-on an under-estimate leaves the last stretch of the
stroke unpainted.

| cubic (~500 px) | true length | 12-step chords | error | undrawn tip |
|---|---|---|---|---|
| gentle arc | 544.718 | 544.323 | −0.073 % | 0.40 px |
| S-curve | 536.529 | 535.580 | −0.177 % | 0.95 px |
| tight loop | 467.555 | 464.472 | −0.659 % | 3.08 px |

An over-estimate is harmless — the dash runs past the end of the path, where
nothing is drawn — so the emitted length is also rounded **up** to 0.01 px as a
guard against floating-point rounding. Lengths are user units, which is what
`stroke-dasharray` expects; an explicit `dash_length` argument overrides the
computation.

## Filmstrip — `src/svg_mcp/ops/motion_filmstrip.py`

N frames → N bakes → N renders → one PNG, composed with Pillow (already a
dependency): a 4 px gap and a 20 px band carrying `t=0.00s`, `t=0.93s`, … in
DejaVu Sans 11 px. The strip is a debugging artefact, not a deliverable, so the
house theme does not apply to it; the deliverable is always the SVG.

Cost: 2–10 frames, each a deep copy, a serialise and a resvg render. Budget
below 2 s at 1280 px for six frames; if it exceeds that, the frame count drops
before anything else does.

## Tools

Names follow the existing surface (`add_*`, `list_*`, `delete_*`, `render_*`):

```python
add_animation(*, document_id, targets: str | list[str], keyframes: list[dict],
              duration: str | float, easing="ease", delay=0,
              iterations=1, direction="normal", fill="none",
              transform_origin="center" | [x, y] | None,
              stagger=0.0, name=None) -> list[dict]

add_smil_animation(*, document_id, target, kind, name=None,
                   attribute_name=None, from_value=None, to_value=None,
                   values=None, key_times=None, dur=None, repeat_count=None,
                   begin=None, calc_mode=None, additive=None, fill=None) -> dict
list_animations(*, document_id, target=None) -> dict
delete_animation(*, document_id, name) -> dict
render_filmstrip(*, document_id, frames=6, width=None, path=None) -> list[str | MCPImage]
render_document(..., at: float | None = None)      # existing tool, one new keyword
```

- `targets` accepts the handle grammar (`id:`, `name:`, `path:`), so a group can
  be animated as one node.
- `stagger` emits one track per target with `delay = base + i·stagger`; the
  build-up recipe is one call rather than N.
- `add_animation` **upserts by name**: re-adding a name replaces that track, the
  same way `define_style` redefines a style and `load_theme` reloads a theme.
  Iteration does not accumulate dead tracks.
- `outline` and `describe_node` gain an `animations` list for nodes that carry
  tracks, so the model can re-anchor without a separate call.
- `list_animations` reports `samplable` per track: `false` only for a `d` morph (and
  for a rotate/scale track whose origin cannot be derived). The model learns what
  the filmstrip cannot show *before* it renders, not from a note afterwards.
- Limits: frames 2–10, tracks ≤ 64, total stops ≤ 512, canvas ≤ 1600 (existing),
  serialised ≤ 2 MiB (existing).
- Errors: unknown target → `NodeNotFound`; fewer than two stops, bad offset,
  unknown enum, non-positive duration → `MotionError` naming the field; a
  filmstrip on a document with no tracks → `MotionError`.

## Audit

`validate.py` already covers upload safety and is stricter than the nakkas guard
(`validate.py:23-38`), so only motion-specific findings are added — read from the
registry, because `audit.py:47` resolves inline style only and never sees class
rules:

| code | severity | rule |
|---|---|---|
| `motion-dangling` | error | a track's target no longer exists |
| `motion-static-transform` | warning | the target has a static `transform` **and** a transform track (CSS replaces it) |
| `motion-loop-jump` | warning | a looping track whose sampled value at `T⁻` differs from `t = 0` (transforms compared semantically, rotation angles modulo 360°, so `0deg → 360deg` is closed) |
| `motion-text-travel` | warning | a text node carries a translate track under a loop; labels do not move while they are read |
| `motion-off-canvas` | warning | an element leaves the viewBox at any sampled time |
| `motion-smil-unsampled` | note | a SMIL track animates `d` (path morphing), which no frame can show |
| `motion-many` | note | more than four concurrent tracks |
| `motion-css-origin` | error | a rotate/scale/skew CSS track whose emitted `@keyframes` (and node style) name no `transform-origin` — parsed from the emitted CSS text, not the registry |

The `motion-smil-unsampled` finding is a standing property of the document, not a
transient render message: it survives until the morph is replaced, so a limitation
cannot be lost by skimming one filmstrip summary.

`motion-off-canvas` reuses `bake` and the audit's existing `_inside_canvas`
geometry, so "no frame where an element is half off the canvas" becomes
mechanical instead of a checklist item.

## Deployment and Open WebUI

No deployment shape change:

- **One container.** `svg-mcp` on `127.0.0.1:8095` already runs with
  `SVG_MCP_PROFILE=""`, registering the full catalogue; each model's OWUI
  `toolFilter` is the gate (`RonzzIT:Deployment/SVGMCP`). No profile is added for
  the Animator, and `Dockerfile.ronzz`'s `SVG_MCP_PROFILE=illustrator` stays a
  harmless image default that compose overrides.
- **One output directory.** `/exports` is already mounted read-write in
  `svg-mcp` and read-only in `mediawiki-mcp-writer`; `/animations` and the
  `anim-mcp` service are removed after the cut-over.
- **Animator model spec.** `tool_ids: [server:mcp:mediawiki-mcp, server:mcp:svg-mcp]`,
  with a `tool_filter` covering: the session/document set
  (`create_session`, `end_session`, `create_document`, `list_documents`,
  `current_context`, `load_theme`, `set_theme_variant`, `set_background`,
  `import_svg`, `export_svg`, `render_document`, `render_filmstrip`,
  `audit_document`, `validate_svg`), the primitives and structure ops it needs
  (`add_rect`, `add_circle`, `add_line`, `add_path`, `add_paths`, `add_text`,
  `create_group`, `add_image`, `add_squircle`, `add_pill`,
  `add_rounded_polygon`, `boolean`, `offset_path`, `add_variable_width_path`,
  `translate_node`, `rotate_node`, `scale_node`, `reparent`, `duplicate`,
  `delete_node`, `delete_nodes`, `edit_text`, `restyle`, `find`, `outline`,
  `describe_node`, `get_bbox`, `measure_text`, `list_fonts`, `text_to_path`,
  `define_clip`, `define_mask`, `apply_clip`, `apply_mask`), the annotations and
  maths (`add_labels`, `add_callout`, `add_legend`, `add_math`,
  `add_attribution`), the 3D solids, and the motion set (`add_animation`,
  `add_smil_animation`, `list_animations`, `delete_animation`) — plus the
  Illustrator's mediawiki-mcp set unchanged.
- **Restart needed.** OWUI caches the MCP tool list per process; restart
  `open-webui` after the image bump so the new tools appear.

## Prompt changes (`ronzz-LLM-prompt-hub`)

| file | change |
|---|---|
| `drawing/house-style.md` (+ generated `house-tokens.md`) | new shared definition of the figure house style; included by Illustrator, Animator, Plotter and Interactive |
| `drawing/animation-tools.md` | rewritten for the tools above; drops the `describe_animation_schema` step |
| `drawing/animation-recipes.md` | the seven recipes, retargeted to `add_animation(targets=…, stagger=…, dash="auto")` |
| `system-prompt/veramiko-animator.md` | workflow: theme and ground → `import_svg` first when a figure exists → build or verify the still → animate → `render_filmstrip` → `audit_document` → `export_svg`/`validate_svg` → upload; new `tool_ids`/`tool_filter`; `animation-provenance` and `upload-svg-export` includes |

The Animator remains allowed to build a simple schematic from primitives — "make
an animation of an ideal gas" has no figure to start from otherwise — but the
first move for an existing figure is `import_svg`, which is the capability the
merge exists to unlock.

### Skill reference (other clients)

`skills/svg-authoring/references/motion.md` ships in this release. The
`svg-authoring` skill is the canonical in-context guide for every client that reads
it — not just our own prompts — and motion must not be missing from it. The edit is
one reference file plus a row in the reference index (`SKILL.md:80-88`), a bullet
in the "decide the approach" list (`SKILL.md:44-48`), and the frontmatter
description. It changes the served skill's manifest digest, so it rides a release,
not a hotfix.

## File layout

Under `src/svg_mcp/`:

```
model/motion.py             ~420  Track/Keyframe, validation, registry, CSS + SMIL emission, stamp
ops/motion_sample.py        ~600  timeline, progress, easing, interpolation, origin, bake, SMIL
ops/motion_filmstrip.py     ~120  frame times, Pillow composition
ops/paths.py                ~+60  path length (dash="auto")
ops/audit.py                ~+120 six findings
server.py                   ~+220 five tools, render_document(at=)
skills/svg-authoring/references/motion.md  ~120  the skill reference for other clients
scripts/motion-browser-truth.py            ~180  manual browser calibration (not CI)
skills/svg-authoring/SKILL.md              ~+6   index row, workflow bullet, description
model/document.py, ops/resources.py, model/errors.py  ~+40  registry, sheet block, stamp
tests/                      ~+1000
```

Every file stays well under the 500-line convention.

## Testing

| layer | what |
|---|---|
| unit | easing values; `lerp_value` per value kind; `progress_at` across delay × direction × fill × iterations; origin for shape/group/text; `bake` idempotence; keyframe normalisation |
| emission | golden CSS for one track and for two tracks on one node; `load_theme` after `add_animation` keeps the keyframes; sheet order |
| round-trip | export → import restores the registry; a deleted target drops its track with a note |
| regression | `restyle(..., replace=True)` on an animated node keeps the binding |
| audit | each finding fires and clears |
| golden figure | the ideal-gas scene: ground `#0f2230`, serif type, fills from the series tokens, six-frame filmstrip, `audit_document` ok, export under 50 KB |
| browser truth | `scripts/motion-browser-truth.py` — translate, rotate-about-centre and `getTotalLength()`, compared with `bake()` (manual; needs Chromium) |
| user simulation | the same prompt through OWUI after deploy, comparing token compliance, size, filmstrip and wall-clock against the anim-mcp run |

CI runs the upstream suite (lint, mypy, pytest) on the GitHub mirror; the arm64
image is built by `ronzz-ci.yml` on merge. No full suite locally.

## Browser truth (run 2026-12-14)

`scripts/motion-browser-truth.py` freezes real animations inside headless Chromium
(Web Animations API) and compares them with `bake()`:

| check | browser | sampler | error |
|---|---|---|---|
| translate, t = 0 / 0.5 / 1 / 1.5 s | left 10 / 35 / 60 / 85 | same | 0.00 px |
| rotate 0→90° about the centre, same times | left 200 / 195.78 / 195.25 / 198.49 | same | 0.00 px |
| draw-on path length | 202.34 | 202.35 | 0.001 % |

The predecessor's browser test only covered translateX (origin-invariant), so the
origin path and the path length were never exercised there; both match here. The
check stays manual — it needs Chromium and does not change between runs.

## Migration

1. `feat/motion` branch in svg-mcp; PR on the GitHub mirror → `ci.yml`.
2. Shadow: keep the anim-mcp container; run the ideal-gas prompt on both.
3. Merge → image build → deploy the same image (no compose change beyond
   removing the `anim-mcp` service and its `/animations` mount).
4. Prompt hub PR → `build-prompts.py` → sync CI updates the OWUI model; restart
   `open-webui`.
5. Wiki: `RonzzIT:Runbook/AnimMCP` superseded note, `Deployment/AnimMCP`
   retired, `FigureGeneration` routing table and §21 updated, `AGENTS.md`
   service table updated.
6. Archive `ronzz-org/anim-mcp` (Forgejo + GitHub mirror). The nakkas chain ends
   here; the ported code is GPL-2.0-or-later and cannot flow back to an MIT
   upstream.

## Risks

| risk | mitigation |
|---|---|
| CSS transform semantics (origin, attribute replacement) | bbox origin from inkex; `motion-static-transform` warning; one browser-truth check |
| sampler disagrees with a browser | shared data (no CSS re-parsing) + unit matrix + the browser check |
| `@keyframes` vs the theme pipeline | separate block, bypassing `parse_css`; theme-reload test |
| text has no shaped bbox | anchor origin, `measure_text` fallback, note rather than a wrong frame |
| filmstrip cost (N copies × render) | caps on frames/tracks/stops; measure; drop frames first |
| `restyle`/`edit` clobbering motion | re-materialise at `to_svg` |
| session state replacing artifact ids | prompt guidance + `current_context` recovery |
| blast radius (one container serves three models) | the existing arrangement; the audit and validate are the gates, and each model's filter is its surface |

## Open items

- **Filmstrip cost** — six frames at 1280 px is budgeted under 2 s on the server;
  measure it and drop frames before anything else if it is over.
