# MediaWorkbench v0.1 — Code & Feature Review

Assessment of the first version (`app.py`, `processing.py`), based on reading the code.

## What's done well

- **Architecture**: clean split between `processing.py` (pure, testable command-building) and `app.py` (UI only). Covered by tests.
- **QProcess instead of `subprocess` with a shell**: non-blocking, cancellable, no shell-quoting bugs. Cancel button and the "output must not overwrite source" guard show real-usage thinking.
- **Live command preview** (`app.py:297`): demystifies the tool — users see `-auto-orient -strip -quality 72` and learn the CLI by using the GUI.
- Small UX touches: aspect-ratio lock, auto-suggested non-clobbering output names, size-delta reporting ("95.7% smaller"), dependency check in the corner.

## Issues to fix

1. **ffmpeg/ffprobe are checked but never used.** The status bar implies video support that doesn't exist. Either hide those checks until video lands, or it's a broken promise. (Video is the natural v0.2 — the `ImageJob`/`build_args` pattern generalizes to it.)
2. **Dead duplicated lines** at `app.py:233-235`: `setText("Processed image preview")` twice with a `setPixmap(QPixmap())` between them. One `setText` after clearing the pixmap suffices.
3. **PNG quality mapping is misleading**: `-define png:compression-level` barely changes file size (a few %), so the slider feels broken when output is PNG. Consider `-quality` for PNG too (maps to zlib level+filter in IM7), or accept it and label it clearly as "effort, not size".
4. **GIF in the open filter but not the format combo**: animated GIFs are silently flattened to the first frame on conversion. Either handle animation or drop `.gif` from `IMAGE_FILTER`.
5. **Dropping a file on the *output* pane loads it as a new source** (`app.py:104`) — surprising behavior. The after-pane should not accept drops.
6. **Large images**: `QPixmap(str(path))` loads the full file into memory before scaling. `QImageReader.setScaledSize()` keeps previews cheap on huge photos.

## Verdict

Ship it as an image tool. The name and ffmpeg checks promise video — that should be the honest v0.2.
