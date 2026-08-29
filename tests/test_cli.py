from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.cli import build_parser, destination_for, run_wizard


class CliTests(unittest.TestCase):
    def test_parses_scriptable_recipe(self) -> None:
        args = build_parser().parse_args([
            "photo.png", "--format", "webp", "--quality", "76",
            "--scale", "50", "--target-kib", "200",
        ])
        self.assertEqual(args.format, "webp")
        self.assertEqual(args.quality, 76)
        self.assertEqual(args.target_kib, 200)

    def test_default_destination_uses_batch_template(self) -> None:
        args = build_parser().parse_args(["photo.png", "--format", "jpeg"])
        destination = destination_for(Path("photo.png"), args, 1, set())
        self.assertEqual(destination, Path("photo-processed.jpg"))

    def test_webp_destination_uses_canonical_suffix(self) -> None:
        args = build_parser().parse_args(["photo.png", "--format", "webp"])
        self.assertEqual(
            destination_for(Path("photo.png"), args, 1, set()),
            Path("photo-processed.webp"),
        )

    def test_guided_wizard_builds_reviewed_recipe(self) -> None:
        args = build_parser().parse_args(["photo.png"])
        answers = iter([
            "1,2,3,4",  # actions
            "3",        # WebP
            "3",        # 75%
            "5",        # target reduction
            "50",       # 50%
            "",         # default output
            "y",        # run
        ])
        from io import StringIO
        output = StringIO()
        self.assertTrue(run_wizard(args, lambda _prompt: next(answers), output))
        self.assertEqual(args.format, "webp")
        self.assertEqual(args.scale, 75)
        self.assertEqual(args.target_reduction, 50)
        self.assertFalse(args.keep_metadata)
        self.assertIn("Review", output.getvalue())

    def test_guided_wizard_can_cancel(self) -> None:
        args = build_parser().parse_args(["photo.png"])
        from io import StringIO
        self.assertFalse(run_wizard(args, lambda _prompt: "q", StringIO()))


if __name__ == "__main__":
    unittest.main()
