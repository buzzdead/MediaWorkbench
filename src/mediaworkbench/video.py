"""Pure video metadata and FFmpeg command construction."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess


VIDEO_SUFFIXES = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi"}
CONTAINER_SUFFIXES = {"MP4": ".mp4", "MKV": ".mkv", "WebM": ".webm", "MOV": ".mov"}
VIDEO_CODECS = {
    "H.264": "libx264",
    "H.265": "libx265",
    "VP9": "libvpx-vp9",
    "AV1": "libaom-av1",
    "Copy": "copy",
}
CONTAINER_VIDEO_CODECS = {
    "MP4": {"H.264", "H.265", "AV1", "Copy"},
    "MKV": set(VIDEO_CODECS),
    "WebM": {"VP9", "AV1", "Copy"},
    "MOV": {"H.264", "H.265", "Copy"},
}
CONTAINER_AUDIO_MODES = {
    "MP4": {"AAC", "Copy", "Remove"},
    "MKV": {"AAC", "Opus", "Copy", "Remove"},
    "WebM": {"Opus", "Copy", "Remove"},
    "MOV": {"AAC", "Copy", "Remove"},
}
CONTAINER_SUBTITLE_CODECS = {
    "MP4": "mov_text",
    "MKV": "srt",
    "WebM": "webvtt",
    "MOV": "mov_text",
}
BITMAP_SUBTITLE_CODECS = {"dvb_subtitle", "dvd_subtitle", "hdmv_pgs_subtitle", "xsub"}
CONTAINER_COPIED_VIDEO_CODECS = {
    "MP4": {"h264", "hevc", "av1", "mpeg4"},
    "MKV": None,
    "WebM": {"vp8", "vp9", "av1"},
    "MOV": {"h264", "hevc", "prores", "mpeg4"},
}
CONTAINER_COPIED_AUDIO_CODECS = {
    "MP4": {"aac", "mp3", "ac3", "eac3", "alac"},
    "MKV": None,
    "WebM": {"opus", "vorbis"},
    "MOV": {"aac", "mp3", "ac3", "alac", "pcm_s16le", "pcm_s24le"},
}
CROP_ASPECTS = {
    "Original": None,
    "16:9": (16, 9),
    "4:3": (4, 3),
    "1:1": (1, 1),
    "9:16": (9, 16),
}


@dataclass(frozen=True)
class VideoInfo:
    path: Path
    container: str
    duration: float
    size_bytes: int
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str | None
    audio_channels: int
    audio_bitrate_kbps: int
    subtitle_streams: int
    subtitle_codecs: tuple[str, ...]


@dataclass(frozen=True)
class VideoJob:
    source: Path
    destination: Path | str
    container: str = "MP4"
    video_codec: str = "H.264"
    crf: int = 23
    max_height: int = 0
    width: int = 0
    height: int = 0
    resize_mode: str = "fit"
    crop_aspect: str = "Original"
    frame_rate: int = 0
    audio_mode: str = "AAC"
    trim_start_ms: int = 0
    trim_end_ms: int = 0
    expected_duration_ms: int = 0
    hardware_backend: str = "CPU"
    encoder: str | None = None
    hardware_device: str | None = None
    fallback_encoder: str | None = None
    target_bytes: int | None = None
    video_bitrate_kbps: int = 0
    pass_number: int = 0
    passlogfile: str | None = None
    discard_output: bool = False
    subtitle_mode: str = "Remove"


@dataclass(frozen=True)
class FrameExportJob:
    source: Path
    destination: Path | str
    output_mode: str = "Still PNG"
    frame_time_ms: int = 0
    trim_start_ms: int = 0
    trim_end_ms: int = 0
    expected_duration_ms: int = 0
    frames_per_second: float = 1.0
    max_height: int = 0
    width: int = 0
    height: int = 0
    resize_mode: str = "fit"
    crop_aspect: str = "Original"


def parse_rate(value: str | None) -> float:
    if not value or value in {"0/0", "N/A"}:
        return 0.0
    numerator, separator, denominator = value.partition("/")
    try:
        return float(numerator) / float(denominator) if separator else float(value)
    except (ValueError, ZeroDivisionError):
        return 0.0


def parse_probe(path: Path, document: dict[str, object]) -> VideoInfo:
    streams = document.get("streams", [])
    if not isinstance(streams, list):
        streams = []
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if not isinstance(video, dict):
        raise ValueError("No video stream found")
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    subtitle_codecs = tuple(
        str(item.get("codec_name") or "unknown")
        for item in streams if item.get("codec_type") == "subtitle"
    )
    format_info = document.get("format", {})
    if not isinstance(format_info, dict):
        format_info = {}
    return VideoInfo(
        path=path,
        container=str(format_info.get("format_long_name") or format_info.get("format_name") or "Unknown"),
        duration=float(format_info.get("duration") or video.get("duration") or 0),
        size_bytes=int(format_info.get("size") or path.stat().st_size),
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps=parse_rate(str(video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/0")),
        video_codec=str(video.get("codec_name") or "unknown"),
        audio_codec=str(audio.get("codec_name")) if isinstance(audio, dict) and audio.get("codec_name") else None,
        audio_channels=int(audio.get("channels") or 0) if isinstance(audio, dict) else 0,
        audio_bitrate_kbps=(
            round(int(audio.get("bit_rate") or 0) / 1000) if isinstance(audio, dict) else 0
        ),
        subtitle_streams=len(subtitle_codecs),
        subtitle_codecs=subtitle_codecs,
    )


def probe_video(path: Path, ffprobe: str = "ffprobe") -> VideoInfo:
    result = subprocess.run(
        [
            ffprobe, "-v", "error", "-show_format", "-show_streams",
            "-of", "json", str(path),
        ],
        check=True, capture_output=True, text=True, timeout=20,
    )
    return parse_probe(path, json.loads(result.stdout))


def parse_progress_time(value: str) -> int:
    """Parse FFmpeg HH:MM:SS.microseconds progress timestamps to milliseconds."""
    try:
        hours, minutes, seconds = value.split(":")
        return round((int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1000)
    except (ValueError, TypeError) as error:
        raise ValueError(f"Invalid FFmpeg progress timestamp: {value}") from error


def video_target_size_bytes(source_bytes: int, mode: str, value: int) -> int | None:
    if mode == "Target size":
        return value * 1024 * 1024
    if mode == "Target reduction":
        return round(source_bytes * (100 - value) / 100)
    return None


def target_video_bitrate_kbps(
    target_bytes: int, duration_ms: int, audio_bitrate_kbps: int = 0,
) -> int:
    if target_bytes <= 0 or duration_ms <= 0:
        raise ValueError("Target size requires a positive size and video duration")
    # Reserve two percent for the container and stream metadata.
    total_kbps = target_bytes * 8 * 0.98 / duration_ms
    video_kbps = round(total_kbps - max(0, audio_bitrate_kbps))
    if video_kbps < 50:
        raise ValueError("Target size is too small for this duration and audio setting")
    return video_kbps


def compatibility_issues(job: VideoJob, info: VideoInfo | None = None) -> list[str]:
    issues: list[str] = []
    if job.video_codec not in CONTAINER_VIDEO_CODECS[job.container]:
        issues.append(f"{job.container} does not support {job.video_codec} output")
    if job.audio_mode not in CONTAINER_AUDIO_MODES[job.container]:
        issues.append(f"{job.container} does not support {job.audio_mode} audio")
    if info and job.video_codec == "Copy":
        allowed_video = CONTAINER_COPIED_VIDEO_CODECS[job.container]
        if allowed_video is not None and info.video_codec not in allowed_video:
            issues.append(f"{info.video_codec} video cannot be copied into {job.container}")
    if info and info.audio_codec and job.audio_mode == "Copy":
        allowed_audio = CONTAINER_COPIED_AUDIO_CODECS[job.container]
        if allowed_audio is not None and info.audio_codec not in allowed_audio:
            issues.append(f"{info.audio_codec} audio cannot be copied into {job.container}")
    if job.subtitle_mode not in {"Remove", "Copy", "Convert"}:
        issues.append(f"Unknown subtitle mode: {job.subtitle_mode}")
    elif info and info.subtitle_codecs and job.subtitle_mode == "Copy" and job.container != "MKV":
        native = CONTAINER_SUBTITLE_CODECS[job.container]
        incompatible = [codec for codec in info.subtitle_codecs if codec != native]
        if incompatible:
            issues.append(
                f"{job.container} cannot copy {', '.join(incompatible)} subtitles; choose Convert"
            )
    elif info and job.subtitle_mode == "Convert":
        bitmap = [codec for codec in info.subtitle_codecs if codec in BITMAP_SUBTITLE_CODECS]
        if bitmap:
            issues.append(f"Bitmap subtitles cannot be converted to text: {', '.join(bitmap)}")
    return issues


def build_video_filters(job: VideoJob) -> list[str]:
    """Build software filters in crop-then-resize order."""
    filters: list[str] = []
    if job.crop_aspect not in CROP_ASPECTS:
        raise ValueError(f"Unknown crop aspect: {job.crop_aspect}")
    ratio = CROP_ASPECTS[job.crop_aspect]
    if ratio:
        numerator, denominator = ratio
        filters.append(
            "crop="
            f"trunc(min(iw\\,ih*{numerator}/{denominator})/2)*2:"
            f"trunc(min(ih\\,iw*{denominator}/{numerator})/2)*2"
        )

    if bool(job.width) != bool(job.height):
        raise ValueError("Custom video size requires both width and height")
    if job.width and job.height:
        if job.width < 2 or job.height < 2 or job.width % 2 or job.height % 2:
            raise ValueError("Video width and height must be even numbers of at least 2 pixels")
        if job.resize_mode == "fit":
            filters.append(
                f"scale=w={job.width}:h={job.height}:"
                "force_original_aspect_ratio=decrease:force_divisible_by=2"
            )
        elif job.resize_mode == "fill":
            filters.extend([
                f"scale=w={job.width}:h={job.height}:"
                "force_original_aspect_ratio=increase:force_divisible_by=2",
                f"crop={job.width}:{job.height}",
            ])
        elif job.resize_mode == "stretch":
            filters.append(f"scale={job.width}:{job.height}")
        else:
            raise ValueError(f"Unknown video resize mode: {job.resize_mode}")
    elif job.max_height > 0:
        filters.append(f"scale=-2:min({job.max_height}\\,ih)")
    return filters


def frame_export_suffix(mode: str) -> str:
    return {
        "Still PNG": ".png",
        "PNG sequence": "",
        "Animated GIF": ".gif",
        "Animated WebP": ".webp",
    }[mode]


def build_frame_export_args(job: FrameExportJob, progress: bool = False) -> list[str]:
    if job.output_mode not in {"Still PNG", "PNG sequence", "Animated GIF", "Animated WebP"}:
        raise ValueError(f"Unknown frame export mode: {job.output_mode}")
    if job.frames_per_second <= 0:
        raise ValueError("Frame rate must be greater than zero")
    if job.trim_start_ms < 0 or job.trim_end_ms < 0:
        raise ValueError("Export times cannot be negative")
    if job.trim_end_ms and job.trim_end_ms <= job.trim_start_ms:
        raise ValueError("Export end must be after export start")
    args = ["-hide_banner", "-nostdin", "-y", "-i", str(job.source)]
    if job.output_mode == "Still PNG":
        args.extend(["-ss", f"{max(0, job.frame_time_ms) / 1000:.3f}"])
    else:
        if job.trim_start_ms:
            args.extend(["-ss", f"{job.trim_start_ms / 1000:.3f}"])
        if job.trim_end_ms:
            args.extend(["-t", f"{(job.trim_end_ms - job.trim_start_ms) / 1000:.3f}"])
    if job.output_mode == "Animated GIF":
        args.append("-an")
    else:
        args.extend(["-map", "0:v:0", "-an"])
    filters = build_video_filters(VideoJob(
        job.source, job.destination, max_height=job.max_height,
        width=job.width, height=job.height,
        resize_mode=job.resize_mode, crop_aspect=job.crop_aspect,
    ))
    if job.output_mode != "Still PNG":
        filters.append(f"fps={job.frames_per_second:g}")
    if job.output_mode == "Animated GIF":
        chain = ",".join(filters)
        prefix = f"{chain}," if chain else ""
        args.extend([
            "-filter_complex",
            f"[0:v:0]{prefix}split[gif_a][gif_b];[gif_a]palettegen=max_colors=256[palette];"
            "[gif_b][palette]paletteuse=dither=sierra2_4a[gif_out]",
            "-map", "[gif_out]",
            "-loop", "0",
        ])
    else:
        if filters:
            args.extend(["-vf", ",".join(filters)])
        if job.output_mode == "Still PNG":
            args.extend(["-frames:v", "1", "-c:v", "png"])
        elif job.output_mode == "PNG sequence":
            args.extend(["-c:v", "png", "-start_number", "1"])
        else:
            args.extend(["-c:v", "libwebp_anim", "-quality", "80", "-loop", "0"])
    if progress:
        args.extend(["-progress", "pipe:1", "-nostats"])
    destination = Path(job.destination)
    if job.output_mode == "PNG sequence":
        destination = destination / "frame-%06d.png"
    args.append(str(destination))
    return args


def build_ffmpeg_args(job: VideoJob, progress: bool = False) -> list[str]:
    issues = compatibility_issues(job)
    if issues:
        raise ValueError("; ".join(issues))
    codec = job.encoder or VIDEO_CODECS[job.video_codec]
    args = ["-hide_banner", "-nostdin", "-y"]
    if codec.endswith("_vaapi"):
        if not job.hardware_device:
            raise ValueError("VA-API encoding requires a render device")
        args.extend(["-vaapi_device", job.hardware_device])
    elif codec.endswith("_qsv") and job.hardware_device:
        args.extend(["-qsv_device", job.hardware_device])
    args.extend(["-i", str(job.source)])
    if job.trim_start_ms < 0 or job.trim_end_ms < 0:
        raise ValueError("Trim times cannot be negative")
    if job.trim_end_ms and job.trim_end_ms <= job.trim_start_ms:
        raise ValueError("Trim end must be after trim start")
    if job.trim_start_ms:
        args.extend(["-ss", f"{job.trim_start_ms / 1000:.3f}"])
    if job.trim_end_ms:
        duration_ms = job.trim_end_ms - job.trim_start_ms
        args.extend(["-t", f"{duration_ms / 1000:.3f}"])
    args.extend(["-map", "0:v:0"])
    if not job.discard_output:
        args.extend(["-map", "0:a?"])
        if job.subtitle_mode != "Remove":
            args.extend(["-map", "0:s?"])
    args.extend(["-c:v", codec])
    if codec != "copy":
        quality = str(max(0, min(63, job.crf)))
        if job.video_bitrate_kbps > 0:
            args.extend(["-b:v", f"{job.video_bitrate_kbps}k"])
            if codec in {"libx264", "libx265"}:
                args.extend(["-preset", "medium"])
        elif codec in {"libx264", "libx265"}:
            args.extend(["-crf", quality, "-preset", "medium"])
        elif codec.endswith("_nvenc"):
            args.extend(["-rc", "vbr", "-cq", quality, "-b:v", "0", "-preset", "p5"])
        elif codec.endswith("_vaapi"):
            args.extend(["-qp", quality])
        elif codec.endswith("_qsv"):
            args.extend(["-global_quality", quality, "-preset", "medium"])
        else:
            args.extend(["-crf", quality, "-b:v", "0"])
    if job.pass_number:
        if job.pass_number not in {1, 2} or not job.passlogfile:
            raise ValueError("Two-pass encoding requires pass 1 or 2 and a pass log")
        args.extend(["-pass", str(job.pass_number), "-passlogfile", job.passlogfile])
    filters = build_video_filters(job)
    if filters and codec == "copy":
        raise ValueError("Video stream copy cannot be combined with resizing")
    if codec.endswith("_vaapi"):
        filters.extend(["format=nv12", "hwupload"])
    if filters:
        args.extend(["-vf", ",".join(filters)])
    if job.frame_rate > 0:
        if codec == "copy":
            raise ValueError("Video stream copy cannot change frame rate")
        args.extend(["-r", str(job.frame_rate)])
    if job.discard_output:
        args.extend(["-an", "-f", "null"])
    elif job.audio_mode == "Remove":
        args.append("-an")
    elif job.audio_mode == "Copy":
        args.extend(["-c:a", "copy"])
    elif job.audio_mode == "Opus":
        args.extend(["-c:a", "libopus", "-b:a", "160k"])
    else:
        args.extend(["-c:a", "aac", "-b:a", "192k"])
    if not job.discard_output and job.subtitle_mode == "Copy":
        args.extend(["-c:s", "copy"])
    elif not job.discard_output and job.subtitle_mode == "Convert":
        args.extend(["-c:s", CONTAINER_SUBTITLE_CODECS[job.container]])
    if not job.discard_output and job.container in {"MP4", "MOV"}:
        args.extend(["-movflags", "+faststart"])
    if progress:
        args.extend(["-progress", "pipe:1", "-nostats"])
    args.append(str(job.destination))
    return args


def video_output_path(
    source: Path,
    output_dir: Path,
    container: str,
    template: str = "{name}-processed",
    index: int = 1,
    reserved: set[Path] | None = None,
) -> Path:
    try:
        stem = template.format(name=source.stem, index=index)
    except (KeyError, ValueError) as error:
        raise ValueError("Naming supports only {name} and {index}") from error
    stem = Path(stem).name.strip()
    if not stem or stem in {".", ".."}:
        raise ValueError("Naming template must produce a filename")
    reserved = reserved if reserved is not None else set()
    candidate = output_dir / f"{stem}{CONTAINER_SUFFIXES[container]}"
    counter = 2
    while candidate.exists() or candidate in reserved:
        candidate = output_dir / f"{stem}-{counter}{CONTAINER_SUFFIXES[container]}"
        counter += 1
    reserved.add(candidate)
    return candidate
