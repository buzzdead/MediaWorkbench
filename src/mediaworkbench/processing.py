from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil


OUTPUT_SUFFIXES = {
    "PNG": ".png",
    "JPEG": ".jpg",
    "WebP": ".webp",
    "AVIF": ".avif",
}


@dataclass(frozen=True)
class ImageJob:
    source: Path
    destination: Path | str
    output_format: str
    resize: bool = False
    width: int = 0
    height: int = 0
    preserve_aspect: bool = True
    quality: int = 82
    strip_metadata: bool = True
    png_lossy: bool = False
    resize_mode: str = "fit"
    background: str | None = None
    target_bytes: int | None = None


def target_size_bytes(source_bytes: int, mode: str, value: int) -> int | None:
    if mode == "Target size":
        return max(1, value * 1024)
    if mode == "Target reduction":
        return max(1, round(source_bytes * (1 - max(1, min(99, value)) / 100)))
    return None


@dataclass(frozen=True)
class PreviewPlan:
    args: list[str]
    width: int
    height: int
    is_full_size: bool


def dependency_status() -> dict[str, str | None]:
    return {name: shutil.which(name) for name in ("magick", "pngquant", "ffmpeg", "ffprobe")}


def suggested_output(source: Path, output_format: str) -> Path:
    suffix = OUTPUT_SUFFIXES[output_format]
    candidate = source.with_name(f"{source.stem}-processed{suffix}")
    index = 2
    while candidate.exists():
        candidate = source.with_name(f"{source.stem}-processed-{index}{suffix}")
        index += 1
    return candidate


def conflict_safe_path(destination: Path) -> Path:
    """Return destination or a numbered sibling without overwriting anything."""
    if not destination.exists():
        return destination
    counter = 2
    while True:
        candidate = destination.with_name(f"{destination.stem}-{counter}{destination.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def batch_output_path(
    source: Path,
    output_dir: Path,
    output_format: str,
    template: str = "{name}-processed",
    index: int = 1,
    reserved: set[Path] | None = None,
) -> Path:
    """Return a conflict-safe batch destination constrained to output_dir."""
    suffix = OUTPUT_SUFFIXES[output_format]
    try:
        stem = template.format(name=source.stem, index=index)
    except (KeyError, ValueError) as error:
        raise ValueError("Naming supports only {name} and {index}") from error
    stem = Path(stem).name.strip()
    if not stem or stem in {".", ".."}:
        raise ValueError("Naming template must produce a filename")
    reserved = reserved if reserved is not None else set()
    candidate = output_dir / f"{stem}{suffix}"
    counter = 2
    while candidate.exists() or candidate in reserved:
        candidate = output_dir / f"{stem}-{counter}{suffix}"
        counter += 1
    reserved.add(candidate)
    return candidate


def build_magick_args(job: ImageJob) -> list[str]:
    args = [str(job.source), "-auto-orient"]
    if job.resize:
        if job.width <= 0 and job.height <= 0:
            raise ValueError("A resize width or height is required")
        width = str(job.width) if job.width > 0 else ""
        height = str(job.height) if job.height > 0 else ""
        geometry = f"{width}x{height}"
        if job.resize_mode == "fill" and job.width > 0 and job.height > 0:
            args.extend(["-resize", f"{geometry}^", "-gravity", "center", "-extent", geometry])
        else:
            if job.resize_mode == "stretch" or (
                not job.preserve_aspect and job.width > 0 and job.height > 0
            ):
                geometry += "!"
            args.extend(["-resize", geometry])
    if job.output_format == "JPEG" and job.background:
        args.extend(["-background", job.background, "-alpha", "remove", "-alpha", "off"])
    if job.strip_metadata:
        args.append("-strip")
    if job.output_format == "PNG":
        level = round(max(0, min(100, job.quality)) * 9 / 100)
        args.extend(["-define", f"png:compression-level={level}"])
    else:
        args.extend(["-quality", str(max(1, min(100, job.quality)))])
    args.append(str(job.destination))
    return args


def preview_plan(job: ImageJob, max_dimension: int = 4096, max_pixels: int = 8_000_000) -> PreviewPlan:
    """Build an encoded stdout preview, capped to keep interaction responsive."""
    target_width = job.width if job.width > 0 else 0
    target_height = job.height if job.height > 0 else 0
    if target_width <= 0 or target_height <= 0:
        raise ValueError("Preview jobs require known output dimensions")

    dimension_scale = max_dimension / max(target_width, target_height)
    pixel_scale = (max_pixels / (target_width * target_height)) ** 0.5
    scale = min(1.0, dimension_scale, pixel_scale)
    preview_width = max(1, round(target_width * scale))
    preview_height = max(1, round(target_height * scale))
    preview_job = ImageJob(
        source=job.source,
        destination=f"{job.output_format.lower()}:-",
        output_format=job.output_format,
        resize=True,
        width=preview_width,
        height=preview_height,
        preserve_aspect=job.preserve_aspect,
        quality=job.quality,
        strip_metadata=job.strip_metadata,
        png_lossy=job.png_lossy,
        resize_mode=job.resize_mode,
        background=job.background,
    )
    return PreviewPlan(
        args=build_magick_args(preview_job),
        width=preview_width,
        height=preview_height,
        is_full_size=scale == 1.0,
    )


def pngquant_quality(quality: int) -> str:
    maximum = max(1, min(100, quality))
    return f"{max(0, maximum - 20)}-{maximum}"
