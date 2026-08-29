from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile


SCHEMA_VERSION = 2
IMAGE_RECIPE_KEYS = {
    "format", "format_mode", "quality", "scale_mode", "scale", "width",
    "height", "preserve_aspect", "resize_policy", "strip_metadata",
    "naming", "jpeg_background", "encoding_mode", "target_value",
}
VIDEO_RECIPE_KEYS = {
    "container", "codec", "quality", "size_preset", "width", "height",
    "resize_mode", "crop_aspect", "frame_rate", "audio", "subtitles",
    "hardware", "encoding_mode", "target_value", "naming",
}
RECIPE_KEYS = {
    "image": IMAGE_RECIPE_KEYS,
    "video": VIDEO_RECIPE_KEYS,
}


def default_config_dir() -> Path:
    root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return root / "mediaworkbench"


@dataclass(frozen=True)
class Preset:
    name: str
    recipe: dict[str, object]
    media_kind: str = "image"


class PresetStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_config_dir() / "presets.json"

    def load(self) -> list[Preset]:
        if not self.path.exists():
            return []
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Could not read presets: {error}") from error
        if not isinstance(document, dict) or document.get("version") not in (1, SCHEMA_VERSION):
            raise ValueError(f"Unsupported preset schema; expected version 1 or {SCHEMA_VERSION}")
        version = document["version"]
        raw_presets = document.get("presets")
        if not isinstance(raw_presets, list):
            raise ValueError("Preset file must contain a presets list")
        presets: list[Preset] = []
        for raw in raw_presets:
            if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
                raise ValueError("Every preset needs a name")
            media_kind = raw.get("media_kind", "image") if version >= 2 else "image"
            if media_kind not in RECIPE_KEYS:
                raise ValueError(f"Preset {raw['name']!r} has an invalid media kind")
            recipe = raw.get("recipe")
            if not isinstance(recipe, dict) or not set(recipe).issubset(RECIPE_KEYS[media_kind]):
                raise ValueError(f"Preset {raw['name']!r} contains an invalid recipe")
            presets.append(Preset(raw["name"].strip(), dict(recipe), media_kind))
        return [preset for preset in presets if preset.name]

    def save(self, presets: list[Preset]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "version": SCHEMA_VERSION,
            "presets": [
                {
                    "name": preset.name,
                    "media_kind": preset.media_kind,
                    "recipe": preset.recipe,
                }
                for preset in sorted(
                    presets, key=lambda item: (item.media_kind, item.name.casefold()),
                )
            ],
        }
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".presets-", suffix=".json", dir=self.path.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(document, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(temporary, self.path)
        finally:
            if temporary.exists():
                temporary.unlink()

    def upsert(self, preset: Preset) -> list[Preset]:
        presets = [
            item for item in self.load()
            if not (
                item.media_kind == preset.media_kind
                and item.name.casefold() == preset.name.casefold()
            )
        ]
        presets.append(preset)
        self.save(presets)
        return sorted(presets, key=lambda item: (item.media_kind, item.name.casefold()))

    def delete(self, name: str, media_kind: str = "image") -> list[Preset]:
        presets = [
            item for item in self.load()
            if not (
                item.media_kind == media_kind
                and item.name.casefold() == name.casefold()
            )
        ]
        self.save(presets)
        return presets
