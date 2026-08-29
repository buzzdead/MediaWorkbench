# Changelog

All notable user-facing changes are recorded here. MediaWorkbench follows
[Semantic Versioning](https://semver.org/) once the first stable release is
published.

## [Unreleased]

### Fixed

- Add 128 px and 256 px PNG icon fallbacks for launchers that cannot render the
  scalable application icon.

## [0.3.0] - 2026-08-29

### Added

- Batch image conversion, resizing, optimization, target sizing, and presets.
- PNG lossless and pngquant-backed lossy workflows.
- Guided and scriptable `mwb` terminal interface.
- Video inspection, playback, trimming, conversion, and batch processing.
- CPU, NVIDIA NVENC, AMD VA-API, and Intel QSV/VA-API backend selection.
- CPU two-pass and GPU approximate target-size video encoding.
- Exact sizing, aspect cropping, subtitle handling, and compatibility guidance.
- Still-frame, PNG sequence, animated GIF, and animated WebP exports.
- Context-aware image and video presets with automatic migration of existing presets.
- Desktop entry, AppStream metadata, and scalable application icon.

### Safety

- Atomic output finalization and conflict-safe filenames.
- Responsive cancellation with incomplete-output cleanup.
- Automatic GPU-to-CPU retry only when Automatic hardware selection is active.
