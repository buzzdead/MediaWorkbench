"""Iterative target-size encoder, run outside the GUI process."""

from __future__ import annotations

import argparse
from dataclasses import replace
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from .processing import ImageJob, OUTPUT_SUFFIXES, build_magick_args
from .worker import worker_args


def target_worker_args(job: ImageJob) -> list[str]:
    args = [
        "-m", "mediaworkbench.target_worker", "--source", str(job.source),
        "--destination", str(job.destination), "--format", job.output_format,
        "--width", str(job.width), "--height", str(job.height),
        "--target-bytes", str(job.target_bytes or 1), "--resize-mode", job.resize_mode,
    ]
    if job.resize:
        args.append("--resize")
    if not job.preserve_aspect:
        args.append("--force-size")
    if job.strip_metadata:
        args.append("--strip")
    if job.png_lossy:
        args.append("--png-lossy")
    if job.background:
        args.extend(["--background", job.background])
    return args


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MediaWorkbench target-size worker")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--format", choices=tuple(OUTPUT_SUFFIXES), required=True)
    parser.add_argument("--width", type=int, default=0)
    parser.add_argument("--height", type=int, default=0)
    parser.add_argument("--target-bytes", type=int, required=True)
    parser.add_argument("--resize", action="store_true")
    parser.add_argument("--force-size", action="store_true")
    parser.add_argument("--resize-mode", choices=("fit", "fill", "stretch"), default="fit")
    parser.add_argument("--strip", action="store_true")
    parser.add_argument("--png-lossy", action="store_true")
    parser.add_argument("--background")
    return parser.parse_args()


child: subprocess.Popen[bytes] | None = None


def stop_child(_signum: int, _frame: object) -> None:
    if child and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            child.kill()
    raise SystemExit(130)


def encode(job: ImageJob) -> int:
    global child
    command = (
        [sys.executable, *worker_args(job)]
        if job.png_lossy else ["magick", *build_magick_args(job)]
    )
    child = subprocess.Popen(command, stderr=subprocess.PIPE)
    _stdout, stderr = child.communicate()
    if child.returncode:
        if stderr:
            sys.stderr.buffer.write(stderr)
        return child.returncode
    return 0


def main() -> int:
    args = parse_args()
    signal.signal(signal.SIGTERM, stop_child)
    signal.signal(signal.SIGINT, stop_child)
    base = ImageJob(
        source=args.source, destination=args.destination, output_format=args.format,
        resize=args.resize, width=args.width, height=args.height,
        preserve_aspect=not args.force_size, strip_metadata=args.strip,
        png_lossy=args.png_lossy, resize_mode=args.resize_mode,
        background=args.background,
    )
    low, high = 1, 100
    best: Path | None = None
    best_distance: int | None = None
    last_error = 1
    for _ in range(6):
        if low > high:
            break
        quality = (low + high) // 2
        descriptor, candidate_name = tempfile.mkstemp(
            prefix=".mwb-target-", suffix=OUTPUT_SUFFIXES[args.format],
            dir=args.destination.parent,
        )
        os.close(descriptor)
        candidate = Path(candidate_name)
        code = encode(replace(base, destination=candidate, quality=quality))
        last_error = code
        if code == 0 and candidate.exists() and candidate.stat().st_size:
            size = candidate.stat().st_size
            distance = abs(size - args.target_bytes)
            if best_distance is None or distance < best_distance:
                if best and best.exists():
                    best.unlink()
                best = candidate
                best_distance = distance
            else:
                candidate.unlink(missing_ok=True)
            if size <= args.target_bytes:
                low = quality + 1
            else:
                high = quality - 1
        else:
            candidate.unlink(missing_ok=True)
            low = quality + 1 if args.png_lossy else low
            high = high if args.png_lossy else quality - 1
    if not best:
        return last_error or 1
    os.replace(best, args.destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
