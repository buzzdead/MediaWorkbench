"""Process helpers that need more than one external command."""

from __future__ import annotations

import argparse
from pathlib import Path
import signal
import subprocess
import sys

from .processing import ImageJob, build_magick_args, pngquant_quality


def worker_args(job: ImageJob, destination: str | None = None) -> list[str]:
    """Build arguments for invoking this module as a pngquant pipeline worker."""
    args = [
        "-m", "mediaworkbench.worker", "--source", str(job.source),
        "--destination", destination if destination is not None else str(job.destination),
        "--width", str(job.width), "--height", str(job.height),
        "--quality", str(job.quality),
    ]
    if job.resize:
        args.append("--resize")
    args.extend(["--resize-mode", job.resize_mode])
    if not job.preserve_aspect:
        args.append("--force-size")
    if job.strip_metadata:
        args.append("--strip")
    return args


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--quality", type=int, required=True)
    parser.add_argument("--resize", action="store_true")
    parser.add_argument("--force-size", action="store_true")
    parser.add_argument("--resize-mode", choices=("fit", "fill", "stretch"), default="fit")
    parser.add_argument("--strip", action="store_true")
    return parser.parse_args()


children: list[subprocess.Popen[bytes]] = []


def stop_children(_signum: int, _frame: object) -> None:
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        if child.poll() is None:
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                child.kill()
    raise SystemExit(130)


def main() -> int:
    args = parse_args()
    signal.signal(signal.SIGTERM, stop_children)
    signal.signal(signal.SIGINT, stop_children)
    intermediate = ImageJob(
        args.source, "png:-", "PNG", args.resize, args.width, args.height,
        not args.force_size, 0, args.strip, False, args.resize_mode,
    )
    magick = subprocess.Popen(["magick", *build_magick_args(intermediate)], stdout=subprocess.PIPE)
    children.append(magick)
    quant_args = ["pngquant", "--quality", pngquant_quality(args.quality), "--speed", "1", "--force"]
    if args.destination == "-":
        quant_args.append("-")
        output = None
    else:
        quant_args.extend(["--output", args.destination, "-"])
        output = subprocess.DEVNULL
    quant = subprocess.Popen(quant_args, stdin=magick.stdout, stdout=output)
    children.append(quant)
    if magick.stdout:
        magick.stdout.close()
    quant_code = quant.wait()
    magick_code = magick.wait()
    return quant_code or magick_code


if __name__ == "__main__":
    raise SystemExit(main())
