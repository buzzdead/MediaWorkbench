from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.processing import (
    ImageJob, batch_output_path, build_magick_args, conflict_safe_path, pngquant_quality,
    preview_plan, suggested_output, target_size_bytes,
)


class ProcessingTests(unittest.TestCase):
    def test_combines_resize_convert_quality_and_strip(self) -> None:
        job = ImageJob(
            Path("input.png"), Path("output.webp"), "WebP",
            resize=True, width=1920, height=1080, quality=78,
        )
        self.assertEqual(build_magick_args(job), [
            "input.png", "-auto-orient", "-resize", "1920x1080",
            "-strip", "-quality", "78", "output.webp",
        ])

    def test_forced_dimensions_add_bang(self) -> None:
        job = ImageJob(
            Path("in.jpg"), Path("out.jpg"), "JPEG", resize=True,
            width=100, height=200, preserve_aspect=False,
        )
        self.assertIn("100x200!", build_magick_args(job))

    def test_fill_resize_crops_to_requested_box(self) -> None:
        job = ImageJob(
            Path("in.jpg"), Path("out.jpg"), "JPEG", resize=True,
            width=300, height=300, resize_mode="fill",
        )
        args = build_magick_args(job)
        self.assertIn("300x300^", args)
        self.assertEqual(args[args.index("-extent") + 1], "300x300")

    def test_jpeg_background_removes_transparency(self) -> None:
        job = ImageJob(
            Path("in.png"), Path("out.jpg"), "JPEG", background="white",
        )
        args = build_magick_args(job)
        self.assertEqual(
            args[args.index("-background"):args.index("-strip")],
            ["-background", "white", "-alpha", "remove", "-alpha", "off"],
        )

    def test_png_uses_lossless_compression_level(self) -> None:
        job = ImageJob(Path("in.png"), Path("out.png"), "PNG", quality=100)
        self.assertIn("png:compression-level=9", build_magick_args(job))

    def test_target_size_modes(self) -> None:
        self.assertEqual(target_size_bytes(1_000_000, "Target size", 250), 256_000)
        self.assertEqual(target_size_bytes(1_000_000, "Target reduction", 40), 600_000)
        self.assertIsNone(target_size_bytes(1_000_000, "Quality", 80))

    def test_suggested_output_does_not_overwrite_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "photo.png"
            source.touch()
            (Path(directory) / "photo-processed.webp").touch()
            self.assertEqual(
                suggested_output(source, "WebP").name,
                "photo-processed-2.webp",
            )

    def test_conflict_safe_path_numbers_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "photo.webp"
            destination.touch()
            self.assertEqual(conflict_safe_path(destination).name, "photo-2.webp")

    def test_preview_is_encoded_in_selected_format_and_capped(self) -> None:
        job = ImageJob(
            Path("in.png"), Path("out.webp"), "WebP", resize=True,
            width=4000, height=2000, quality=72,
        )
        plan = preview_plan(job, max_dimension=1200)
        self.assertEqual((plan.width, plan.height), (1200, 600))
        self.assertFalse(plan.is_full_size)
        self.assertEqual(plan.args[-1], "webp:-")

    def test_preview_keeps_dimensions_when_resize_is_inferred_off(self) -> None:
        job = ImageJob(
            Path("in.png"), Path("out.png"), "PNG", resize=False,
            width=800, height=600,
        )
        plan = preview_plan(job)
        self.assertEqual((plan.width, plan.height), (800, 600))
        self.assertTrue(plan.is_full_size)

    def test_batch_output_uses_template_and_avoids_reserved_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            reserved: set[Path] = set()
            first = batch_output_path(
                Path("photo.png"), output_dir, "WebP", "{index}-{name}", 1, reserved,
            )
            second = batch_output_path(
                Path("photo.jpg"), output_dir, "WebP", "{index}-{name}", 1, reserved,
            )
            self.assertEqual(first.name, "1-photo.webp")
            self.assertEqual(second.name, "1-photo-2.webp")

    def test_batch_output_rejects_unknown_placeholder(self) -> None:
        with self.assertRaises(ValueError):
            batch_output_path(Path("photo.png"), Path("out"), "PNG", "{folder}")

    def test_pngquant_quality_has_bounded_range(self) -> None:
        self.assertEqual(pngquant_quality(82), "62-82")
        self.assertEqual(pngquant_quality(5), "0-5")


if __name__ == "__main__":
    unittest.main()
