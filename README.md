# MediaWorkbench

A small, local-first Qt workbench for practical ImageMagick image operations
and FFmpeg video conversion.

## Screenshots

### Image workflow

![MediaWorkbench image comparison and batch optimization](docs/images/image-workflow.webp)

### Video workflow

![MediaWorkbench video conversion, trimming, and hardware encoding](docs/images/video-workflow.webp)

## Current features

- Drag-and-drop or file-picker input
- Multi-image selection with representative preview navigation
- Thumbnail filmstrip with selection, reorder, removal, and per-image save status
- Wipe comparison canvas with optional side-by-side mode
- Fit and actual-pixel zoom with synchronized panning
- Batch output folders, naming templates, progress and cancellation
- Atomic output replacement with partial-file cleanup on failure or cancellation
- PNG, JPEG, WebP, AVIF, GIF, BMP and TIFF input
- Debounced live before/after preview using the selected output codec
- Live output-size estimate and file-size comparison
- Non-blocking whole-batch size and reduction estimate in the comparison canvas
- Inline warning when an output is predicted to be larger than its source
- Scale slider, common presets, and exact scrubbable dimensions
- Optional aspect-ratio linking and one-click size reset
- Explicit Fit within, Fill & crop, and Stretch resize policies
- Convert to PNG, JPEG, WebP or AVIF
- Format-aware quality or PNG compression control
- Pixel-identical PNG lossless mode
- Optional `pngquant`-backed Smaller file mode with visual-quality control
- White or black transparency backgrounds when converting to JPEG
- Optional metadata stripping
- Context-aware image and video presets stored in the normal Linux config directory
- Persistent last-used recipe, output folder, and comparison mode
- Save-time target size or target percentage reduction for lossy formats
- Per-file results dialog with copyable batch report and encoder errors
- Collapsible Advanced panel with a visible, copyable command
- Asynchronous processing and cancellation
- Memory-bounded source thumbnails and safe active-job shutdown
- Dependency detection for ImageMagick, FFmpeg and FFprobe
- Automatic image/video context switching (mixed batches are rejected for now)
- FFprobe inspection of container, streams, dimensions, FPS, duration and size
- Video conversion to MP4, MKV, WebM or MOV
- H.264, H.265, VP9, AV1 and video-stream-copy modes
- CRF quality, maximum resolution and frame-rate controls
- Exact custom video dimensions with Fit within, Fill & crop, and Stretch policies
- Centered 16:9, 4:3, square, and 9:16 aspect-ratio cropping
- Copy, AAC, Opus or removed audio
- Generated FFmpeg command, cancellable queue, atomic output and result reports
- Embedded playback with first-frame poster, play/pause, seeking and time display
- Persistent volume with mute and volume controls
- Optional dual-handle trimming with precise timecodes and Set In/Set Out controls
- Playback constrained to the trim selection and millisecond-precise FFmpeg recipes
- Duration-based video progress with encoded time, percentage, speed and ETA
- Responsive cancellation that removes incomplete video outputs
- Automatic GPU detection backed by FFmpeg encoder and physical-device checks
- Selectable CPU, NVIDIA NVENC, AMD VA-API and Intel QSV/VA-API encoding
- Disabled unsupported codec/backend combinations and visible effective backend
- Backend-correct CRF/CQ/QP controls with speed-versus-efficiency guidance
- Safe CPU retry when Automatic selects a GPU encoder that fails at runtime
- Absolute MiB and percentage-reduction targets for video output
- Accurate CPU two-pass targeting and faster approximate GPU targeting
- Continuous progress and cancellation across target-size encoding passes
- Remove, copy, or convert subtitle streams for the selected container
- Container-aware codec controls and source-specific copy compatibility warnings
- Current-frame PNG and atomic numbered PNG-sequence export
- Palette-optimized GIF and animated WebP export
- Frame exports reuse the selected trim, crop, resize, and frame-rate recipe
- Conventional File/Help menus, keyboard shortcuts, accessible control names, and built-in help
- Copyable system diagnostics with tool versions, GPU devices, and encoder mappings
- Bounded processing history under `$XDG_STATE_HOME/mediaworkbench`
- Startup cleanup of the exact atomic temporary output recorded before an interrupted job

## Run on Arch Linux

```bash
sudo pacman -S imagemagick ffmpeg pyside6 qt6-multimedia-ffmpeg
cd ~/Documents/LinuxApps/MediaWorkbench
python run.py
```

Install `pngquant` to enable PNG **Smaller file** mode:

```bash
sudo pacman -S pngquant
```

Install FFmpeg to enable the video workflow. It remains optional when using
MediaWorkbench only for images.

```bash
sudo pacman -S ffmpeg
```

The repository includes a development launcher that adds `src` to Python's
module search path. An editable installation also works:

```bash
python -m pip install --user -e .
mediaworkbench
mwb --help
mwb --version
```

Presets are stored at
`$XDG_CONFIG_HOME/mediaworkbench/presets.json` (normally
`~/.config/mediaworkbench/presets.json`). The schema is versioned and can be
backed up, synchronized, or copied like any other Linux application config.
Version 1 image-only files migrate automatically; version 2 keeps image and
video recipes separate while allowing them to use the same display name.

## Terminal usage

`mwb` is the terminal counterpart to the GUI. It uses the same job and
command-building model and does not need a background service.

With no parameters to learn, it opens a guided workflow:

```bash
mwb photo.png
```

Choose one or several actions by number, configure only those actions, review
the recipe, and run it. Passing any flags keeps `mwb` fully non-interactive for
scripts.

```bash
# Convert, resize and optimize in one operation
mwb photo.png --format webp --width 1920 --quality 78

# Aim for a 50% reduction (six save-time quality probes at most)
mwb photo.png --format webp --target-reduction 50

# Process a batch into a directory
mwb *.jpg --format avif --quality 70 --output ~/Pictures/Processed

# Lossy palette PNG with an approximate 300 KiB target
mwb screenshot.png --format png --png-lossy --target-kib 300
```

Run `mwb --help` for naming, resize policy, metadata, background, and overwrite
options. Target modes are approximate because codecs produce discrete sizes;
the reported result always uses the actual output size.

## Test

```bash
python -m unittest discover -s tests -v
```

## Source layout

- `processing.py` contains immutable jobs and ImageMagick command construction.
- `queue.py` contains the pure batch source, status, override, and result model.
- `preview.py` contains the comparison canvas and asynchronous preview/estimate runner.
- `widgets.py` contains the filmstrip and reusable controls.
- `runner.py` owns sequential, cancellable, atomic save execution.
- `worker.py` contains subprocess pipelines that need more than one external tool.
- `target_worker.py` performs bounded, cancellable image target-size searches.
- `video_target_worker.py` performs cancellable one- or two-pass video targeting.
- `presets.py` owns the versioned Linux config file.
- `cli.py` provides the Qt-free `mwb` command.
- `video.py` contains FFprobe metadata parsing and pure FFmpeg job construction.
- `hardware.py` detects usable GPU encoders and resolves safe backend choices.
- `history.py` stores a bounded, atomic processing history in the XDG state directory.
- `recovery.py` journals and safely removes an interrupted atomic output on next launch.
- `app.py` wires those components into the main window.

## Packaging and release

The project uses a conventional `src` layout and builds an installable wheel
containing the GUI and CLI launchers, desktop entry, AppStream metadata, and
scalable icon. `packaging/arch/mediaworkbench-git/` contains the AUR-ready VCS
package; the adjacent stable package is generated from each tagged release.
Both install ImageMagick, FFmpeg, PySide6, and Qt's FFmpeg multimedia backend
as required dependencies, with pngquant optional for smaller lossy PNG output.

Run the local release gate before tagging:

```bash
bash scripts/check-release.sh
```

GitHub Actions repeats unit, desktop-metadata, and wheel checks. A `v*` tag
builds wheel and source distributions and attaches them to a GitHub release.

Version 3's image and video workflows are feature-complete. The next work is
V4 desktop integration, packaging, and release polish.
