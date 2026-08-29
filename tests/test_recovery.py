from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.recovery import RecoveryJournal


class RecoveryTests(unittest.TestCase):
    def test_recovers_exact_journaled_partial(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            partial = root / ".mediaworkbench-partial.mp4"
            partial.write_bytes(b"partial")
            journal = RecoveryJournal(root / "state/recovery.json")
            journal.register(partial)
            self.assertEqual(journal.recover(), partial)
            self.assertFalse(partial.exists())
            self.assertFalse(journal.path.exists())

    def test_rejects_unrelated_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            journal = RecoveryJournal(root / "recovery.json")
            with self.assertRaises(ValueError):
                journal.register(root / "important.mp4")

    def test_clear_does_not_remove_different_active_entry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / ".mediaworkbench-first"
            second = root / ".mediaworkbench-second"
            journal = RecoveryJournal(root / "recovery.json")
            journal.register(first)
            journal.clear(second)
            self.assertTrue(journal.path.exists())


if __name__ == "__main__":
    unittest.main()
