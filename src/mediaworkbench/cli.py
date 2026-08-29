"""Scriptable and guided MediaWorkbench command-line interface."""

from __future__ import annotations

import argparse
from dataclasses import replace
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Callable, TextIO

from . import __version__
from .processing import (
    ImageJob, OUTPUT_SUFFIXES, batch_output_path, build_magick_args,
    target_size_bytes,
)
from .target_worker import target_worker_args
from .worker import worker_args


class WizardCancelled(Exception):
    pass


def ask_choice(
    title: str,
    options: list[str],
    default: int,
    input_fn: Callable[[str], str],
    output: TextIO,
) -> int:
    print(f"\n{title}", file=output)
    for index, option in enumerate(options, 1):
        marker = " (default)" if index == default else ""
        print(f"  {index}. {option}{marker}", file=output)
    while True:
        answer = input_fn(f"Choose 1-{len(options)} [{default}]: ").strip().lower()
        if answer in {"q", "quit"}:
            raise WizardCancelled
        if not answer:
            return default
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return int(answer)
        print("Please enter one of the listed numbers, or q to quit.", file=output)


def source_format(source: Path) -> str:
    return {
        ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg",
        ".webp": "webp", ".avif": "avif",
    }.get(source.suffix.lower(), "webp")


def run_wizard(
    args: argparse.Namespace,
    input_fn: Callable[[str], str] = input,
    output: TextIO = sys.stdout,
) -> bool:
    """Mutate parsed defaults into a reviewed recipe. Return False if cancelled."""
    try:
        count = len(args.inputs)
        print(f"\nMediaWorkbench · {count} {'image' if count == 1 else 'images'}", file=output)
        print("Select everything you want to change:", file=output)
        print("  1. Convert format\n  2. Resize\n  3. Optimize\n  4. Strip metadata", file=output)
        while True:
            raw_actions = input_fn("Actions, comma-separated [1,3]: ").strip().lower()
            if raw_actions in {"q", "quit"}:
                raise WizardCancelled
            raw_actions = raw_actions or "1,3"
            try:
                actions = {int(part.strip()) for part in raw_actions.split(",")}
            except ValueError:
                actions = set()
            if actions and actions.issubset({1, 2, 3, 4}):
                break
            print("Use a list such as 1,2,3 — or q to quit.", file=output)

        args.format = source_format(args.inputs[0])
        args.keep_metadata = 4 not in actions
        if 1 in actions:
            format_choice = ask_choice(
                "Output format", ["PNG", "JPEG", "WebP", "AVIF"], 3,
                input_fn, output,
            )
            args.format = ("png", "jpeg", "webp", "avif")[format_choice - 1]

        if 2 in actions:
            resize_choice = ask_choice(
                "Resize", ["25%", "50%", "75%", "Custom percentage", "Exact width"], 3,
                input_fn, output,
            )
            if resize_choice <= 3:
                args.scale = (25, 50, 75)[resize_choice - 1]
            elif resize_choice == 4:
                args.scale = float(input_fn("Scale percentage: ").strip())
            else:
                args.width = int(input_fn("Width in pixels: ").strip())

        if 3 in actions:
            if args.format == "png":
                png_choice = ask_choice(
                    "PNG mode", ["Lossless", "Smaller file (pngquant)"], 2,
                    input_fn, output,
                )
                args.png_lossy = png_choice == 2
            if args.format != "png" or args.png_lossy:
                optimize_choice = ask_choice(
                    "Optimization", [
                        "Balanced quality (82)", "Smaller file (70)",
                        "High quality (92)", "Target size", "Target reduction",
                        "Custom quality",
                    ], 1, input_fn, output,
                )
                if optimize_choice <= 3:
                    args.quality = (82, 70, 92)[optimize_choice - 1]
                elif optimize_choice == 4:
                    args.target_kib = int(input_fn("Target size in KiB: ").strip())
                elif optimize_choice == 5:
                    args.target_reduction = int(input_fn("Target reduction percentage: ").strip())
                else:
                    args.quality = int(input_fn("Quality, 1-100: ").strip())
            else:
                effort = ask_choice(
                    "Lossless compression effort", ["Fast (25)", "Balanced (65)", "Maximum (95)"], 2,
                    input_fn, output,
                )
                args.quality = (25, 65, 95)[effort - 1]

        default_destination = destination_for(args.inputs[0], args, 1, set())
        output_label = "Output directory" if count > 1 else "Output file"
        entered_output = input_fn(f"\n{output_label} [{default_destination}]: ").strip()
        if entered_output:
            args.output = Path(entered_output).expanduser()

        resize_summary = (
            f"{args.scale:g}%" if args.scale != 100 else
            f"{args.width or 'auto'} × {args.height or 'auto'} px" if args.width or args.height else
            "unchanged"
        )
        optimization = (
            f"target {args.target_kib} KiB" if args.target_kib else
            f"target {args.target_reduction}% reduction" if args.target_reduction else
            f"quality/effort {args.quality}"
        )
        print("\nReview", file=output)
        print(f"  Format:       {args.format.upper()}", file=output)
        print(f"  Resize:       {resize_summary}", file=output)
        print(f"  Optimization: {optimization}", file=output)
        print(f"  Metadata:     {'keep' if args.keep_metadata else 'strip'}", file=output)
        print(f"  Output:       {args.output or default_destination}", file=output)
        confirmation = input_fn("\nRun now? [Y/n]: ").strip().lower()
        if confirmation in {"n", "no", "q", "quit"}:
            raise WizardCancelled
        return True
    except (WizardCancelled, EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=output)
        return False
    except ValueError:
        print("\nCancelled: expected a number.", file=output)
        return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mwb", description="Convert, resize and optimize images locally",
    )
    parser.add_argument("--version", action="version", version=f"MediaWorkbench {__version__}")
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--format", choices=("png", "jpeg", "webp", "avif"), default="webp")
    parser.add_argument("--quality", type=int, default=82, metavar="1-100")
    parser.add_argument("--png-lossy", action="store_true", help="Use pngquant for smaller PNG files")
    parser.add_argument("--scale", type=float, default=100, metavar="PERCENT")
    parser.add_argument("--width", type=int, default=0)
    parser.add_argument("--height", type=int, default=0)
    parser.add_argument("--resize-mode", choices=("fit", "fill", "stretch"), default="fit")
    parser.add_argument("--keep-metadata", action="store_true")
    parser.add_argument("--background", choices=("white", "black"), default="white")
    targets = parser.add_mutually_exclusive_group()
    targets.add_argument("--target-kib", type=int)
    targets.add_argument("--target-reduction", type=int, metavar="PERCENT")
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument("--name", default="{name}-processed", help="Batch naming template")
    parser.add_argument("--force", action="store_true", help="Replace an existing output")
    return parser


def image_dimensions(source: Path) -> tuple[int, int]:
    result = subprocess.run(
        ["magick", "identify", "-format", "%w %h", str(source)],
        check=True, capture_output=True, text=True,
    )
    width, height = result.stdout.split()
    return int(width), int(height)


def validate(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if not 1 <= args.quality <= 100:
        parser.error("--quality must be between 1 and 100")
    if args.scale <= 0:
        parser.error("--scale must be greater than zero")
    if args.scale != 100 and (args.width or args.height):
        parser.error("use either --scale or --width/--height, not both")
    if args.target_kib is not None and args.target_kib <= 0:
        parser.error("--target-kib must be greater than zero")
    if args.target_reduction is not None and not 1 <= args.target_reduction <= 95:
        parser.error("--target-reduction must be between 1 and 95")
    if (args.target_kib or args.target_reduction) and args.format == "png" and not args.png_lossy:
        parser.error("PNG target modes require --png-lossy")
    if len(args.inputs) > 1 and args.output and args.output.suffix:
        parser.error("--output must be a directory when processing multiple inputs")


def destination_for(
    source: Path, args: argparse.Namespace, index: int, reserved: set[Path],
) -> Path:
    output_format = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP", "avif": "AVIF"}[args.format]
    if len(args.inputs) == 1 and args.output and args.output.suffix:
        return args.output.expanduser().with_suffix(OUTPUT_SUFFIXES[output_format])
    output_dir = (args.output or source.parent).expanduser()
    return batch_output_path(source, output_dir, output_format, args.name, index, reserved)


def make_job(source: Path, destination: Path, args: argparse.Namespace) -> ImageJob:
    output_format = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP", "avif": "AVIF"}[args.format]
    width, height = args.width, args.height
    resize = bool(width or height or args.scale != 100)
    if args.scale != 100:
        original_width, original_height = image_dimensions(source)
        width = max(1, round(original_width * args.scale / 100))
        height = max(1, round(original_height * args.scale / 100))
    target_mode = "Target size" if args.target_kib is not None else (
        "Target reduction" if args.target_reduction is not None else "Quality"
    )
    target_value = args.target_kib if args.target_kib is not None else (args.target_reduction or 0)
    return ImageJob(
        source=source, destination=destination, output_format=output_format,
        resize=resize, width=width, height=height, quality=args.quality,
        strip_metadata=not args.keep_metadata,
        png_lossy=output_format == "PNG" and args.png_lossy,
        resize_mode=args.resize_mode,
        background=args.background if output_format == "JPEG" else None,
        target_bytes=target_size_bytes(source.stat().st_size, target_mode, target_value),
    )


def execute(job: ImageJob) -> tuple[int, str]:
    destination = Path(job.destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".mediaworkbench-", suffix=OUTPUT_SUFFIXES[job.output_format],
        dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    process_job = replace(job, destination=temporary)
    if job.target_bytes:
        command = [sys.executable, *target_worker_args(process_job)]
    elif job.png_lossy:
        command = [sys.executable, *worker_args(process_job)]
    else:
        command = ["magick", *build_magick_args(process_job)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode == 0 and temporary.exists() and temporary.stat().st_size:
        os.replace(temporary, destination)
    else:
        temporary.unlink(missing_ok=True)
    return result.returncode, result.stderr.strip()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw_arguments)
    guided = bool(raw_arguments) and all(not item.startswith("-") for item in raw_arguments)
    if guided and sys.stdin.isatty() and sys.stdout.isatty() and not run_wizard(args):
        return 0
    validate(args, parser)
    if not shutil.which("magick"):
        parser.error("ImageMagick is required (Arch: sudo pacman -S imagemagick)")
    if args.png_lossy and not shutil.which("pngquant"):
        parser.error("--png-lossy requires pngquant (Arch: sudo pacman -S pngquant)")
    for source in args.inputs:
        if not source.is_file():
            parser.error(f"input does not exist: {source}")
    reserved: set[Path] = set()
    failures = 0
    for index, source in enumerate(args.inputs, 1):
        destination = destination_for(source, args, index, reserved)
        if destination.exists() and not args.force:
            print(f"mwb: refusing to overwrite {destination}; use --force", file=sys.stderr)
            failures += 1
            continue
        job = make_job(source, destination, args)
        code, error = execute(job)
        if code:
            print(f"mwb: {source.name}: {error or 'encoder failed'}", file=sys.stderr)
            failures += 1
        else:
            change = (destination.stat().st_size / source.stat().st_size - 1) * 100
            print(f"{source} -> {destination} ({change:+.1f}%)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
