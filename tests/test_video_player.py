from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.video_player import format_milliseconds, format_timecode, parse_timecode


class VideoPlayerTests(unittest.TestCase):
    def test_formats_short_and_long_times(self) -> None:
        self.assertEqual(format_milliseconds(0), "0:00")
        self.assertEqual(format_milliseconds(65_999), "1:05")
        self.assertEqual(format_milliseconds(3_661_000), "1:01:01")

    def test_round_trips_precise_timecode(self) -> None:
        self.assertEqual(format_timecode(3_661_234), "01:01:01.234")
        self.assertEqual(parse_timecode("01:01:01.234"), 3_661_234)
        self.assertEqual(parse_timecode("1:02.5"), 62_500)

    def test_rejects_invalid_timecode(self) -> None:
        with self.assertRaises(ValueError):
            parse_timecode("00:99:00")


if __name__ == "__main__":
    unittest.main()
