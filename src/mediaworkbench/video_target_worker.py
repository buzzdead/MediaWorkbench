"""Cancellable target-size video encoder, run outside the GUI process."""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from .video import VideoJob, build_ffmpeg_args


TWO_PASS_ENCODERS = {"libx264", "libx265", "libvpx-vp9", "libaom-av1"}


def video_target_worker_args(job: VideoJob, ffmpeg: str = "ffmpeg") -> list[str]:
    args = [
        "-m", "mediaworkbench.video_target_worker",
        "--ffmpeg", ffmpeg,
        "--source", str(job.source),
        "--destination", str(job.destination),
        "--container", job.container,
        "--video-codec", job.video_codec,
        "--encoder", job.encoder or "",
        "--bitrate", str(job.video_bitrate_kbps),
        "--width", str(job.width),
        "--height", str(job.height),
        "--max-height", str(job.max_height),
        "--resize-mode", job.resize_mode,
        "--crop-aspect", job.crop_aspect,
        "--frame-rate", str(job.frame_rate),
        "--audio-mode", job.audio_mode,
        "--subtitle-mode", job.subtitle_mode,
        "--trim-start", str(job.trim_start_ms),
        "--trim-end", str(job.trim_end_ms),
        "--duration", str(job.expected_duration_ms),
        "--hardware-backend", job.hardware_backend,
        "--target-bytes", str(job.target_bytes or 0),
    ]
    if job.hardware_device:
        args.extend(["--hardware-device", job.hardware_device])
    return args


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MediaWorkbench target-size video worker")
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--container", required=True)
    parser.add_argument("--video-codec", required=True)
    parser.add_argument("--encoder", required=True)
    parser.add_argument("--bitrate", type=int, required=True)
    parser.add_argument("--width", type=int, default=0)
    parser.add_argument("--height", type=int, default=0)
    parser.add_argument("--max-height", type=int, default=0)
    parser.add_argument("--resize-mode", default="fit")
    parser.add_argument("--crop-aspect", default="Original")
    parser.add_argument("--frame-rate", type=int, default=0)
    parser.add_argument("--audio-mode", default="AAC")
    parser.add_argument("--subtitle-mode", default="Remove")
    parser.add_argument("--trim-start", type=int, default=0)
    parser.add_argument("--trim-end", type=int, default=0)
    parser.add_argument("--duration", type=int, required=True)
    parser.add_argument("--hardware-backend", default="CPU")
    parser.add_argument("--hardware-device")
    parser.add_argument("--target-bytes", type=int, required=True)
    return parser.parse_args()


child: subprocess.Popen[str] | None = None


def stop_child(_signum: int, _frame: object) -> None:
    if child and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            child.kill()
    raise SystemExit(130)


def run_encode(command: list[str], pass_index: int, pass_count: int, duration_ms: int) -> int:
    """Run FFmpeg and map each pass onto one continuous progress timeline."""
    global child
    duration_us = max(1, duration_ms) * 1000
    with tempfile.TemporaryFile(mode="w+t") as errors:
        child = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=errors,
            text=True, bufsize=1,
        )
        assert child.stdout is not None
        for line in child.stdout:
            key, separator, value = line.strip().partition("=")
            if separator and key == "out_time_us":
                try:
                    raw = min(max(0, int(value)), duration_us)
                    adjusted = ((pass_index - 1) * duration_us + raw) // pass_count
                    print(f"out_time_us={adjusted}", flush=True)
                except ValueError:
                    pass
            elif key not in {"out_time_ms", "out_time"}:
                print(line, end="", flush=True)
        code = child.wait()
        if code:
            errors.seek(0)
            sys.stderr.write(errors.read())
        return code


def main() -> int:
    args = parse_args()
    signal.signal(signal.SIGTERM, stop_child)
    signal.signal(signal.SIGINT, stop_child)
    job = VideoJob(
        source=args.source,
        destination=args.destination,
        container=args.container,
        video_codec=args.video_codec,
        max_height=args.max_height,
        width=args.width,
        height=args.height,
        resize_mode=args.resize_mode,
        crop_aspect=args.crop_aspect,
        frame_rate=args.frame_rate,
        audio_mode=args.audio_mode,
        subtitle_mode=args.subtitle_mode,
        trim_start_ms=args.trim_start,
        trim_end_ms=args.trim_end,
        expected_duration_ms=args.duration,
        hardware_backend=args.hardware_backend,
        encoder=args.encoder,
        hardware_device=args.hardware_device,
        target_bytes=args.target_bytes,
        video_bitrate_kbps=args.bitrate,
    )
    if job.encoder not in TWO_PASS_ENCODERS:
        return run_encode(
            [args.ffmpeg, *build_ffmpeg_args(job, progress=True)], 1, 1, args.duration,
        )

    with tempfile.TemporaryDirectory(prefix="mwb-video-pass-") as pass_directory:
        passlog = str(Path(pass_directory) / "ffmpeg2pass")
        first = replace(
            job, destination=Path("/dev/null"), pass_number=1,
            passlogfile=passlog, discard_output=True,
        )
        code = run_encode(
            [args.ffmpeg, *build_ffmpeg_args(first, progress=True)], 1, 2, args.duration,
        )
        if code:
            return code
        second = replace(job, pass_number=2, passlogfile=passlog)
        return run_encode(
            [args.ffmpeg, *build_ffmpeg_args(second, progress=True)], 2, 2, args.duration,
        )


if __name__ == "__main__":
    raise SystemExit(main())
