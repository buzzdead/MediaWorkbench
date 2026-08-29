import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.presets import Preset, PresetStore, SCHEMA_VERSION


class PresetStoreTests(unittest.TestCase):
    def test_round_trip_has_versioned_schema(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            store = PresetStore(path)
            store.save([Preset("Web", {"format": "WebP", "quality": 78})])
            document = json.loads(path.read_text())
            self.assertEqual(document["version"], SCHEMA_VERSION)
            self.assertEqual(store.load(), [Preset("Web", {"format": "WebP", "quality": 78})])

    def test_upsert_is_case_insensitive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = PresetStore(Path(directory) / "presets.json")
            store.upsert(Preset("Web", {"quality": 70}))
            presets = store.upsert(Preset("web", {"quality": 80}))
            self.assertEqual(len(presets), 1)
            self.assertEqual(presets[0].recipe["quality"], 80)

    def test_version_one_presets_migrate_as_images(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            path.write_text(
                '{"version": 1, "presets": [{"name": "Legacy", '
                '"recipe": {"format": "WebP", "quality": 75}}]}'
            )
            self.assertEqual(
                PresetStore(path).load(),
                [Preset("Legacy", {"format": "WebP", "quality": 75}, "image")],
            )

    def test_video_preset_round_trip_and_shared_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = PresetStore(Path(directory) / "presets.json")
            store.upsert(Preset("Web", {"format": "WebP"}, "image"))
            presets = store.upsert(Preset(
                "Web", {"container": "WebM", "codec": "VP9", "quality": 31}, "video",
            ))
            self.assertEqual(len(presets), 2)
            self.assertEqual({preset.media_kind for preset in presets}, {"image", "video"})

    def test_rejects_fields_from_the_other_media_kind(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            path.write_text(
                '{"version": 2, "presets": [{"name": "Bad", "media_kind": "video", '
                '"recipe": {"format": "PNG"}}]}'
            )
            with self.assertRaises(ValueError):
                PresetStore(path).load()

    def test_rejects_unknown_recipe_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            path.write_text('{"version": 1, "presets": [{"name": "Bad", "recipe": {"oops": true}}]}')
            with self.assertRaises(ValueError):
                PresetStore(path).load()

    def test_rejects_future_schema(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            path.write_text('{"version": 99, "presets": []}')
            with self.assertRaises(ValueError):
                PresetStore(path).load()


if __name__ == "__main__":
    unittest.main()
