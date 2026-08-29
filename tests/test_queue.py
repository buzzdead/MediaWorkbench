from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.queue import BatchQueue, FileResult, format_result_report


class BatchQueueTests(unittest.TestCase):
    def test_replace_deduplicates_and_initializes_state(self) -> None:
        queue = BatchQueue()
        queue.replace([Path("a.png"), Path("a.png"), Path("b.png")])
        self.assertEqual(queue.sources, [Path("a.png"), Path("b.png")])
        self.assertEqual(queue.statuses, {Path("a.png"): "", Path("b.png"): ""})
        self.assertEqual(queue.overrides, {Path("a.png"): {}, Path("b.png"): {}})

    def test_append_preserves_existing_state(self) -> None:
        queue = BatchQueue()
        queue.replace([Path("a.png")])
        queue.set_status(Path("a.png"), "success")
        queue.append([Path("a.png"), Path("b.png")])
        self.assertEqual(queue.sources, [Path("a.png"), Path("b.png")])
        self.assertEqual(queue.statuses[Path("a.png")], "success")

    def test_reorder_rejects_missing_sources(self) -> None:
        queue = BatchQueue()
        queue.replace([Path("a.png"), Path("b.png")])
        with self.assertRaises(ValueError):
            queue.reorder([Path("a.png")])

    def test_remove_cleans_related_state(self) -> None:
        queue = BatchQueue()
        queue.replace([Path("a.png"), Path("b.png")])
        queue.overrides[Path("a.png")] = {"quality": 70}
        self.assertEqual(queue.remove(0), Path("a.png"))
        self.assertNotIn(Path("a.png"), queue.overrides)

    def test_result_tracks_real_size_delta(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.png"
            output = Path(directory) / "output.webp"
            source.write_bytes(b"x" * 100)
            output.write_bytes(b"x" * 60)
            queue = BatchQueue()
            queue.replace([source])
            result = queue.record_success(source, output)
            self.assertTrue(result.succeeded)
            self.assertEqual(result.change_percent, -40)
            self.assertEqual(queue.statuses[source], "success")

    def test_failure_retains_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.png"
            source.write_bytes(b"x")
            queue = BatchQueue()
            queue.replace([source])
            result = queue.record_failure(source, "encoder failed")
            self.assertFalse(result.succeeded)
            self.assertEqual(result.error, "encoder failed")
            self.assertEqual(queue.statuses[source], "failure")

    def test_result_report_contains_deltas_and_failures(self) -> None:
        results = [
            FileResult(Path("a.png"), Path("a.webp"), 100, 60),
            FileResult(Path("b.png"), None, 100, error="encoder failed\nwith details"),
        ]
        report = format_result_report(results)
        self.assertIn("a.png: 100 -> 60 bytes (-40.0%)", report)
        self.assertIn("b.png: FAILED — encoder failed with details", report)


if __name__ == "__main__":
    unittest.main()
