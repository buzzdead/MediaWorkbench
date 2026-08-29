"""Recovery journal for an interrupted atomic output."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile


def default_recovery_path() -> Path:
    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return state_home / "mediaworkbench" / "active-output.json"


class RecoveryJournal:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_recovery_path()

    def register(self, temporary: Path) -> None:
        temporary = temporary.resolve()
        if not temporary.name.startswith(".mediaworkbench-"):
            raise ValueError("Refusing to journal an unrelated temporary path")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(
            prefix=".recovery-", suffix=".json", dir=self.path.parent,
        )
        try:
            with os.fdopen(descriptor, "w") as stream:
                json.dump({"version": 1, "temporary": str(temporary)}, stream)
                stream.write("\n")
            os.replace(name, self.path)
        except BaseException:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise

    def clear(self, temporary: Path | None = None) -> None:
        if temporary and self.path.exists():
            try:
                document = json.loads(self.path.read_text())
                if Path(str(document.get("temporary", ""))) != temporary.resolve():
                    return
            except (OSError, json.JSONDecodeError):
                pass
        try:
            self.path.unlink()
        except OSError:
            pass

    def recover(self) -> Path | None:
        try:
            document = json.loads(self.path.read_text())
            temporary = Path(str(document.get("temporary", "")))
        except (OSError, json.JSONDecodeError):
            self.clear()
            return None
        if not temporary.is_absolute() or not temporary.name.startswith(".mediaworkbench-"):
            self.clear()
            return None
        try:
            if temporary.is_dir():
                shutil.rmtree(temporary)
            elif temporary.exists():
                temporary.unlink()
        finally:
            self.clear()
        return temporary
