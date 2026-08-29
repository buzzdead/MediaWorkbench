from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.hardware import (
    AMD, AUTOMATIC, CPU, INTEL, NVIDIA, capabilities_from, parse_encoder_names,
    resolve_backend,
)


class HardwareTests(unittest.TestCase):
    def test_parses_ffmpeg_encoder_table(self) -> None:
        names = parse_encoder_names(" V....D h264_nvenc  NVIDIA\n V..... libx264 H.264\n")
        self.assertEqual(names, {"h264_nvenc", "libx264"})

    def test_compiled_encoder_does_not_imply_present_gpu(self) -> None:
        capabilities = capabilities_from(
            frozenset({"libx264", "h264_nvenc"}), [], nvidia_device=False,
        )
        self.assertIn(CPU, capabilities.backends)
        self.assertNotIn(NVIDIA, capabilities.backends)

    def test_amd_device_enables_only_available_vaapi_codecs(self) -> None:
        capabilities = capabilities_from(
            frozenset({"libx264", "h264_vaapi", "hevc_vaapi"}),
            [("0x1002", "/dev/dri/renderD128")], False,
        )
        self.assertTrue(capabilities.supports(AMD, "H.264"))
        self.assertFalse(capabilities.supports(AMD, "AV1"))
        resolved = resolve_backend(capabilities, AUTOMATIC, "H.264")
        self.assertEqual((resolved.label, resolved.encoder), (AMD, "h264_vaapi"))

    def test_intel_prefers_qsv_over_vaapi(self) -> None:
        capabilities = capabilities_from(
            frozenset({"libx265", "hevc_qsv", "hevc_vaapi"}),
            [("0x8086", "/dev/dri/renderD129")], False,
        )
        self.assertEqual(
            resolve_backend(capabilities, INTEL, "H.265").encoder,
            "hevc_qsv",
        )

    def test_explicit_unavailable_backend_is_rejected(self) -> None:
        capabilities = capabilities_from(frozenset({"libx264"}), [], False)
        with self.assertRaises(ValueError):
            resolve_backend(capabilities, NVIDIA, "H.264")


if __name__ == "__main__":
    unittest.main()
