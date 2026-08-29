# MediaWorkbench Development Roadmap

## Version 1 — Basic Image Application

Status: **Completed**

The first usable image-processing application built around ImageMagick.

- Open or drop a single image
- Inspect format, dimensions, and file size
- Live before-and-after preview
- Resize by percentage or exact dimensions
- Convert between PNG, JPEG, WebP, and AVIF
- Adjust output quality or lossless PNG compression effort
- Strip metadata
- Show and copy the generated command
- Save without overwriting the source accidentally
- Detect ImageMagick, FFmpeg, FFprobe, and pngquant

## Version 2 — Useful Multi-Image Application

Status: **Completed**

A practical image utility for individual files and repeatable batch jobs.

Implemented:

- Select or drop multiple images
- Navigate representative previews
- Apply one transformation recipe to every selected image
- Batch output folder and naming templates
- Conflict-safe filenames
- Sequential processing queue, progress, and cancellation
- Atomic output replacement and partial-file cleanup
- PNG Lossless and Smaller file modes
- pngquant-backed palette optimization
- Fit within, Fill and crop, and Stretch resize policies
- JPEG transparency background handling
- Memory-bounded source previews
- Safer process shutdown and error handling
- Reusable widgets and comparison canvas split into dedicated modules
- Pure batch queue/result model with unit coverage
- Preview/aggregate and atomic save execution extracted from the main window
- Versioned reusable presets in the normal Linux config directory
- Persistent last-used recipe, output folder, and comparison settings
- Lossy target file size and target percentage reduction with save-time search
- Compact per-file result reports opened from filmstrip status badges
- Copyable batch report with bounded encoder error details
- Scriptable, non-interactive `mwb` terminal command using the shared job model
- Guided `mwb image.png` terminal workflow with numbered choices and review

Deliberately deferred:

- Per-image format/quality overrides, due to their high interaction complexity
- `oxipng` as an optional PNG post-encode optimizer in V2.1
- Preset sharing/import/export; presets are currently ordinary Linux config JSON

## Later V2.x — Image Finishing Operations

MediaWorkbench should remain a processing workbench rather than become a full
image editor, but a small non-destructive operation stack would add substantial
practical value after the V2 foundations are stable.

- Selective blur, pixelation, and solid redaction over marked regions
- Whole-image sharpen, denoise, grayscale, and basic color adjustments
- Watermarks, simple text overlays, borders, and padding
- Reorderable operations included in presets and generated commands
- Region-specific operations stored per image rather than applied blindly to a batch

This work depends on the recipe/job refactor and should not delay the core V2
release.

## Version 3 — Image and Video Application

Status: **Complete**

Extend the shared job system with FFmpeg and FFprobe-backed video and audio
operations while keeping the context-aware interface.

Implemented in the first slice:

- Automatic image/video detection with separate context controls
- FFprobe inspection of container, codecs, resolution, duration, FPS, audio and subtitles
- MP4, MKV, WebM and MOV output
- H.264, H.265, VP9, AV1 and stream-copy video modes
- CRF quality, maximum-resolution and frame-rate controls
- Copy, AAC, Opus and remove-audio modes
- Generated FFmpeg commands
- Shared cancellable queue, atomic outputs, conflict protection and result reports
- Persistent last-used video recipe
- Context-aware reusable video presets with automatic image-preset schema migration
- Video batches using one shared recipe; mixed-media batches intentionally rejected
- Embedded video playback with play/pause, seeking, elapsed/total time, volume and mute
- Asynchronously generated first-frame poster displayed before playback
- Optional dual-handle trimming with precise timecodes and Set In/Set Out controls
- Selection-constrained playback and millisecond FFmpeg trim commands
- FFmpeg duration-based progress with encoded timestamp, percentage and batch position
- Live encoding speed and estimated time remaining
- Responsive video cancellation with atomic partial-output cleanup
- Automatic hardware capability detection using FFmpeg encoders and actual GPU devices
- Selectable Automatic, CPU, NVIDIA NVENC, AMD VA-API and Intel QSV/VA-API modes
- H.264, H.265, VP9 and AV1 compatibility filtering per available backend
- Backend-specific CRF, CQ, QP and global-quality command generation
- Visible effective backend with compression-efficiency guidance
- One-time CPU retry when an automatically selected GPU encoder fails at runtime
- Original, maximum-height and exact custom video sizing
- Fit within, Fill and crop, and Stretch policies for exact video dimensions
- Centered 16:9, 4:3, 1:1 and 9:16 aspect-ratio crops composed before resizing
- Absolute MiB and percentage-reduction video targets derived from selected duration
- Accurate two-pass target encoding for CPU codecs with continuous progress
- Fast approximate one-pass target encoding for supported GPU backends
- Cancellable target workers with atomic cleanup and automatic CPU fallback
- Remove, copy, or container-native conversion of subtitle streams
- Source-aware warnings for incompatible copied video, audio, and subtitle codecs
- Disabled invalid video/audio choices for MP4, MKV, WebM, and MOV
- Current-playhead PNG still-frame export
- Atomic, numbered PNG sequence export at a chosen frame rate
- Palette-optimized animated GIF export
- Animated WebP export
- Frame and animation exports inherit trim, crop, and dimension settings

Version 3 is feature-complete. Further video effects and arbitrary visual crop
selection remain candidates for a later version rather than release blockers.

## Version 4 — Polished Distributable Application

Status: **In progress — Linux packaging foundation implemented**

Turn MediaWorkbench into a reliable public application that other Linux users
can install, understand, and maintain.

- Stable application identity, bundled scalable icon, and version metadata ✓
- AUR-ready `mediaworkbench-git` package for `yay` or another AUR helper ✓
- Pacman-compatible package structure and dependency declarations ✓
- Potential Flatpak and AppImage distribution
- Desktop entry, file associations, and Open With integration ✓
- Accessible keyboard shortcuts, menus, and screen-reader labels ✓
- Unit and real-tool coverage across malformed state, batches, image/video codecs, and cancellation ✓
- Localization support
- User documentation and built-in help/about dialogs ✓
- Versioning, changelog, wheel validation, and release automation ✓
- Versioned, shareable XDG preset configuration with schema validation ✓
- Atomic output recovery and bounded XDG processing history ✓
- Copyable dependency, version, GPU-device, and encoder diagnostics ✓
- AMD VA-API, CPU fallback, target sizing, cancellation, and codec smoke tests ✓
- Public GPL license, contribution guide, and repository release workflow ✓
- Separate persistent Images and Videos workspaces (deferred; the current queue can now be cleared without touching files)

## Guiding Architecture

All versions should share the same processing model:

```text
Input files → transformation recipe → backend selection → job queue → outputs
```

The graphical interface and `mwb` terminal command call the same job and backend
APIs. ImageMagick, pngquant, FFmpeg, and future specialized
tools remain replaceable processing engines beneath one consistent interface.
