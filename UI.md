# MediaWorkbench — V2 Plan

Status: the UI rounds are done — live preview, wipe comparison with grab-pill
divider, Fit/100% zoom with checkerboard, filmstrip with + tile and badges,
symmetric size readout (`162.8 KB → 162.6 KB (0%)`), batch totals. The UI is
right-sized for current capabilities; no further visual work before V2 features.

## V2 roadmap, with commentary

### 1. Refactor into modules — completed

`widgets.py` owns the reusable controls and filmstrip, `preview.py` owns the
comparison canvas plus asynchronous preview/aggregate runner, `queue.py`
provides the tested pure source/status/result model, and `runner.py` owns atomic
batch execution and cancellation. `app.py` has dropped from roughly 1,700 to
1,100 lines without changing behavior.

`app.py` has outgrown a single file. Split along the seams that already exist:

- `processing.py` — job model + command building (already pure, keep it that way)
- `worker.py` — subprocess plumbing (already split)
- `queue.py` (new) — batch model: sources, selection, per-image state, results
- `preview.py` (new) — preview scheduling, debounce, proxy plan, wipe/zoom canvas
- `widgets.py` (new) — ScrubSpinBox, chips, segmented toggles, filmstrip
- `app.py` — MainWindow wiring only

Keep it to ~5 files; don't fragment further. When `queue.py` exists as a pure
model, add tests for it (collision handling, naming patterns, result tracking) —
only `processing.py` is tested today.

### 2. Saved presets + Linux config persistence — completed

- JSON file at `~/.config/mediaworkbench/presets.json`, with a `"version": 1`
  field in the schema from day one (future migrations will need it).
- A preset captures the whole recipe: format, format-mode, quality, resize
  mode + values, strip, naming pattern. Not the output folder (that's session
  state, not recipe).
- UI: one dropdown in the controls bar + a small "save current as preset"
  button. The config folder can be opened directly; Linux users can copy the
  versioned JSON file themselves when they actually need to share it.
- Bonus: persist last-used settings via `QSettings` so the app reopens as left.

### 3. Target file size / target % reduction — completed

This is the trickiest item on the list; the naive version will feel broken.

- Implementation is binary search on quality: encode, measure, adjust — typically
  4–6 `magick` runs per image. Lossy formats only (JPEG/WebP/AVIF).
- **Lossless PNG cannot hit a target size via quality** — the slider there is
  compression effort, not size. For PNG, either disable target-size or fall back
  to pngquant color quantization (lossy). Don't pretend otherwise in the UI.
- Target % reduction is just `target_bytes = source_bytes × (1 − p)` — same code
  path, one extra label.
- Cost: N encodes × batch size. Show it as a distinct mode (radio:
  `Quality | Target size`), grey out the quality slider when active, and note
  "slower" in the UI. The existing live-preview debounce/throttle work pays off
  here.
- Live preview with target size: don't run the search on every keystroke —
  only on Save, or behind an explicit "estimate" action.

### 4. Detailed batch results — completed

Don't build a window. After Save all:

- A compact results dialog/popover: per-file `name · before → after (Δ%)`, errors
  with the stderr tail, one "Copy report" button. That's it.
- The ✓/✗ filmstrip badges stay as the at-a-glance layer; clicking a badge opens
  the detail. Progressive disclosure, not a new screen.

### 5. Per-image overrides — weakest ROI, descope or defer

Honest assessment: this has the worst complexity-to-value ratio on the list.
It interacts with everything — presets (does a preset replace overrides?),
target size (per-image searches), results display, and the queue model.

- If done: overrides limited to **format + quality only** (not resize), stored
  as a sparse dict on the queue item, dot badge on the thumb, "reset to global"
  in the context menu. Nothing more.
- Perfectly acceptable to ship V2 without this and revisit in 2.1.

### 6. oxipng (2.1) — reframe it

Not a new "backend". oxipng is a **post-encode optimizer pass** on the output
file — same shape as the existing pngquant pipe in `worker.py`. Model it as
`optimizers: list[str]` on the job, applied after encode. That keeps
`build_magick_args` untouched.

### 7. `mwb` terminal command — completed

Once the refactor (item 1) is done, this is nearly free: `argparse` over the
same `processing.py` job model, no Qt import on the CLI path. It's the strongest
argument for doing the refactor first. Interactive mode (TUI) is the part to
defer — scriptable CLI first. A dependency-free guided prompt now also opens
when images are supplied without flags; this is intentionally lighter than a
full-screen TUI.

## Non-negotiables for V2

- No new dependencies beyond PySide6 + the external binaries already shelled
  out to (magick, pngquant, later oxipng).
- Every feature above lands with tests on the pure-logic side (preset
  schema round-trip, target-size search math, queue results).
- Update `README.md` and the roadmap docs as each item lands.

## Suggested order

1. Refactor (unblocks everything, including the CLI)
2. Presets + QSettings
3. Batch results detail
4. Target size (lossy only)
5. `mwb` CLI (if pulled into V2)
6. Per-image overrides — only if 1–5 stay clean
