from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.history import HistoryStore
from mediaworkbench.queue import FileResult


class HistoryTests(unittest.TestCase):
    def test_records_and_bounds_results(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / "history.json", limit=2)
            source = Path(directory) / "source.png"
            source.write_bytes(b"source")
            for index in range(3):
                store.record([FileResult(
                    source, Path(directory) / f"out-{index}.png", 6, index + 1,
                )])
            entries = store.load()
            self.assertEqual(len(entries), 2)
            self.assertTrue(str(entries[-1]["destination"]).endswith("out-2.png"))

    def test_ignores_malformed_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.json"
            path.write_text("not json")
            self.assertEqual(HistoryStore(path).load(), [])


if __name__ == "__main__":
    unittest.main()
