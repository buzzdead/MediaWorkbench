"""Bounded, crash-safe processing history in the Linux XDG state directory."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

from .queue import FileResult


def default_history_path() -> Path:
    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return state_home / "mediaworkbench" / "history.json"


class HistoryStore:
    def __init__(self, path: Path | None = None, limit: int = 100) -> None:
        self.path = path or default_history_path()
        self.limit = max(1, limit)

    def load(self) -> list[dict[str, object]]:
        try:
            document = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(document, dict) or document.get("version") != 1:
            return []
        entries = document.get("entries", [])
        return [entry for entry in entries if isinstance(entry, dict)][-self.limit:]

    def record(self, results: list[FileResult]) -> None:
        if not results:
            return
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        entries = self.load()
        entries.extend({
            "timestamp": timestamp,
            "source": str(result.source),
            "destination": str(result.destination) if result.destination else "",
            "source_bytes": result.source_bytes,
            "output_bytes": result.output_bytes,
            "error": result.error,
        } for result in results)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".history-", suffix=".json", dir=self.path.parent,
        )
        try:
            with os.fdopen(descriptor, "w") as temporary:
                json.dump({"version": 1, "entries": entries[-self.limit:]}, temporary, indent=2)
                temporary.write("\n")
            os.replace(temporary_name, self.path)
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise
