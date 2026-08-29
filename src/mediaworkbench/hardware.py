"""FFmpeg hardware-encoder capability detection and backend resolution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess


AUTOMATIC = "Automatic"
CPU = "CPU"
NVIDIA = "NVIDIA NVENC"
AMD = "AMD VA-API"
INTEL = "Intel QSV/VA-API"
BACKEND_LABELS = (AUTOMATIC, CPU, NVIDIA, AMD, INTEL)

CPU_ENCODERS = {"H.264": "libx264", "H.265": "libx265", "VP9": "libvpx-vp9", "AV1": "libaom-av1"}
NVENC_ENCODERS = {"H.264": "h264_nvenc", "H.265": "hevc_nvenc", "AV1": "av1_nvenc"}
VAAPI_ENCODERS = {"H.264": "h264_vaapi", "H.265": "hevc_vaapi", "VP9": "vp9_vaapi", "AV1": "av1_vaapi"}
QSV_ENCODERS = {"H.264": "h264_qsv", "H.265": "hevc_qsv", "VP9": "vp9_qsv", "AV1": "av1_qsv"}


@dataclass(frozen=True)
class BackendCapability:
    label: str
    encoders: dict[str, str]
    device: str | None = None


@dataclass(frozen=True)
class HardwareCapabilities:
    encoders: frozenset[str]
    backends: dict[str, BackendCapability]

    def supports(self, label: str, codec: str) -> bool:
        if label == AUTOMATIC:
            return True
        backend = self.backends.get(label)
        return bool(backend and codec in backend.encoders)


@dataclass(frozen=True)
class ResolvedBackend:
    label: str
    encoder: str
    device: str | None = None


def parse_encoder_names(output: str) -> frozenset[str]:
    names = set()
    for line in output.splitlines():
        match = re.match(r"^\s*[A-Z.]{6}\s+(\S+)", line)
        if match:
            names.add(match.group(1))
    return frozenset(names)


def render_devices(sys_drm: Path = Path("/sys/class/drm")) -> list[tuple[str, str]]:
    devices: list[tuple[str, str]] = []
    for render in sorted(sys_drm.glob("renderD*")):
        try:
            vendor = (render / "device/vendor").read_text().strip().lower()
        except OSError:
            continue
        devices.append((vendor, f"/dev/dri/{render.name}"))
    return devices


def filtered_encoders(mapping: dict[str, str], available: frozenset[str]) -> dict[str, str]:
    return {codec: encoder for codec, encoder in mapping.items() if encoder in available}


def capabilities_from(
    encoders: frozenset[str], devices: list[tuple[str, str]], nvidia_device: bool,
) -> HardwareCapabilities:
    backends: dict[str, BackendCapability] = {}
    cpu = filtered_encoders(CPU_ENCODERS, encoders)
    if cpu:
        backends[CPU] = BackendCapability(CPU, cpu)
    if nvidia_device:
        available = filtered_encoders(NVENC_ENCODERS, encoders)
        if available:
            backends[NVIDIA] = BackendCapability(NVIDIA, available)
    for vendor, device in devices:
        if vendor == "0x1002" and AMD not in backends:
            available = filtered_encoders(VAAPI_ENCODERS, encoders)
            if available:
                backends[AMD] = BackendCapability(AMD, available, device)
        elif vendor == "0x8086" and INTEL not in backends:
            qsv = filtered_encoders(QSV_ENCODERS, encoders)
            available = qsv or filtered_encoders(VAAPI_ENCODERS, encoders)
            if available:
                backends[INTEL] = BackendCapability(INTEL, available, device)
    return HardwareCapabilities(encoders, backends)


def detect_hardware(ffmpeg: str = "ffmpeg") -> HardwareCapabilities:
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-encoders"], check=True,
        capture_output=True, text=True, timeout=15,
    )
    encoders = parse_encoder_names(result.stdout + result.stderr)
    return capabilities_from(
        encoders, render_devices(), Path("/dev/nvidia0").exists(),
    )


def resolve_backend(
    capabilities: HardwareCapabilities, selection: str, codec: str,
) -> ResolvedBackend:
    if codec == "Copy":
        return ResolvedBackend(CPU, "copy")
    labels = (NVIDIA, AMD, INTEL, CPU) if selection == AUTOMATIC else (selection,)
    for label in labels:
        backend = capabilities.backends.get(label)
        if backend and codec in backend.encoders:
            return ResolvedBackend(label, backend.encoders[codec], backend.device)
    raise ValueError(f"{selection} cannot encode {codec} on this system")
