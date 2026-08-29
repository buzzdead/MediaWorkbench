from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


def path_size(path: Path) -> int:
    if path.is_dir():
        return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
    return path.stat().st_size


@dataclass(frozen=True)
class FileResult:
    source: Path
    destination: Path | None
    source_bytes: int
    output_bytes: int | None = None
    error: str = ""

    @property
    def succeeded(self) -> bool:
        return self.output_bytes is not None and not self.error

    @property
    def change_percent(self) -> float | None:
        if self.output_bytes is None or self.source_bytes <= 0:
            return None
        return (self.output_bytes / self.source_bytes - 1) * 100


def format_result_report(results: list[FileResult]) -> str:
    """Return a compact, copyable plain-text batch report."""
    lines = ["MediaWorkbench results"]
    for result in results:
        if result.succeeded:
            change = result.change_percent or 0
            destination = result.destination.name if result.destination else "—"
            lines.append(
                f"{result.source.name}: {result.source_bytes} -> {result.output_bytes} bytes "
                f"({change:+.1f}%) [{destination}]"
            )
        else:
            error = " ".join(result.error.split()) or "Unknown encoder error"
            lines.append(f"{result.source.name}: FAILED — {error}")
    return "\n".join(lines)


@dataclass
class BatchQueue:
    sources: list[Path] = field(default_factory=list)
    statuses: dict[Path, str] = field(default_factory=dict)
    overrides: dict[Path, dict[str, object]] = field(default_factory=dict)
    results: dict[Path, FileResult] = field(default_factory=dict)

    def replace(self, paths: list[Path]) -> None:
        self.sources[:] = list(dict.fromkeys(Path(path) for path in paths))
        self.statuses.clear()
        self.statuses.update({path: "" for path in self.sources})
        self.overrides.clear()
        self.overrides.update({path: {} for path in self.sources})
        self.results.clear()

    def append(self, paths: list[Path]) -> None:
        known = set(self.sources)
        for candidate in paths:
            path = Path(candidate)
            if path in known:
                continue
            known.add(path)
            self.sources.append(path)
            self.statuses[path] = ""
            self.overrides[path] = {}

    def reorder(self, paths: list[Path]) -> None:
        requested = [Path(path) for path in paths]
        if len(requested) != len(self.sources) or set(requested) != set(self.sources):
            raise ValueError("Reordered sources must contain every queued source exactly once")
        self.sources[:] = requested

    def remove(self, index: int) -> Path:
        path = self.sources.pop(index)
        self.statuses.pop(path, None)
        self.overrides.pop(path, None)
        self.results.pop(path, None)
        return path

    def clear(self) -> None:
        self.sources.clear()
        self.statuses.clear()
        self.overrides.clear()
        self.results.clear()

    def begin_run(self) -> None:
        self.results.clear()
        for path in self.sources:
            self.statuses[path] = ""

    def set_status(self, path: Path, status: str) -> None:
        if path not in self.sources:
            raise KeyError(path)
        self.statuses[path] = status

    def record_success(self, source: Path, destination: Path) -> FileResult:
        result = FileResult(
            source=source,
            destination=destination,
            source_bytes=source.stat().st_size,
            output_bytes=path_size(destination),
        )
        self.results[source] = result
        self.set_status(source, "success")
        return result

    def record_failure(self, source: Path, error: str, destination: Path | None = None) -> FileResult:
        result = FileResult(
            source=source,
            destination=destination,
            source_bytes=source.stat().st_size,
            error=error,
        )
        self.results[source] = result
        self.set_status(source, "failure")
        return result
