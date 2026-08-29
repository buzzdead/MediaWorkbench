from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mediaworkbench.video import (
    FrameExportJob, VideoJob, build_ffmpeg_args, build_frame_export_args,
    build_video_filters, compatibility_issues, parse_probe,
    parse_progress_time, target_video_bitrate_kbps, video_output_path,
    video_target_size_bytes,
)


class VideoTests(unittest.TestCase):
    def test_parses_video_audio_and_subtitles(self) -> None:
        info = parse_probe(Path("clip.mp4"), {
            "format": {"format_name": "mov,mp4", "duration": "12.5", "size": "1000"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "avg_frame_rate": "30000/1001"},
                {"codec_type": "audio", "codec_name": "aac", "channels": 2},
                {"codec_type": "subtitle", "codec_name": "mov_text"},
            ],
        })
        self.assertEqual((info.width, info.height), (1920, 1080))
        self.assertAlmostEqual(info.fps, 29.97, places=2)
        self.assertEqual((info.audio_codec, info.audio_channels, info.subtitle_streams), ("aac", 2, 1))
        self.assertEqual(info.subtitle_codecs, ("mov_text",))

    def test_builds_resize_quality_and_audio_command(self) -> None:
        args = build_ffmpeg_args(VideoJob(
            Path("in.mov"), Path("out.mp4"), crf=21, max_height=1080,
            frame_rate=30, audio_mode="AAC",
        ))
        self.assertIn("libx264", args)
        self.assertIn("scale=-2:min(1080\\,ih)", args)
        self.assertIn("+faststart", args)
        self.assertEqual(args[-1], "out.mp4")

    def test_stream_copy_rejects_filters(self) -> None:
        with self.assertRaises(ValueError):
            build_ffmpeg_args(VideoJob(Path("in.mkv"), Path("out.mkv"), video_codec="Copy", max_height=720))

    def test_builds_precise_trim_duration(self) -> None:
        args = build_ffmpeg_args(VideoJob(
            Path("in.mp4"), Path("out.mp4"), trim_start_ms=1250, trim_end_ms=4750,
        ))
        self.assertEqual(args[args.index("-ss") + 1], "1.250")
        self.assertEqual(args[args.index("-t") + 1], "3.500")

    def test_rejects_reversed_trim(self) -> None:
        with self.assertRaises(ValueError):
            build_ffmpeg_args(VideoJob(
                Path("in.mp4"), Path("out.mp4"), trim_start_ms=5000, trim_end_ms=1000,
            ))

    def test_progress_mode_and_timestamp_parser(self) -> None:
        args = build_ffmpeg_args(VideoJob(Path("in.mp4"), Path("out.mp4")), progress=True)
        self.assertIn("pipe:1", args)
        self.assertEqual(parse_progress_time("01:02:03.456000"), 3_723_456)

    def test_builds_nvenc_quality_arguments(self) -> None:
        args = build_ffmpeg_args(VideoJob(
            Path("in.mp4"), Path("out.mp4"), hardware_backend="NVIDIA NVENC",
            encoder="h264_nvenc", crf=24,
        ))
        self.assertIn("h264_nvenc", args)
        self.assertEqual(args[args.index("-cq") + 1], "24")
        self.assertNotIn("-crf", args)

    def test_builds_vaapi_device_upload(self) -> None:
        args = build_ffmpeg_args(VideoJob(
            Path("in.mp4"), Path("out.mp4"), hardware_backend="AMD VA-API",
            encoder="h264_vaapi", hardware_device="/dev/dri/renderD128",
        ))
        self.assertEqual(args[args.index("-vaapi_device") + 1], "/dev/dri/renderD128")
        self.assertIn("format=nv12,hwupload", args)
        self.assertIn("-qp", args)

    def test_builds_center_crop_before_fit_resize(self) -> None:
        filters = build_video_filters(VideoJob(
            Path("in.mp4"), Path("out.mp4"), crop_aspect="16:9",
            width=1280, height=720, resize_mode="fit",
        ))
        self.assertTrue(filters[0].startswith("crop="))
        self.assertEqual(
            filters[1],
            "scale=w=1280:h=720:force_original_aspect_ratio=decrease:force_divisible_by=2",
        )

    def test_fill_resize_scales_then_crops_exact_box(self) -> None:
        filters = build_video_filters(VideoJob(
            Path("in.mp4"), Path("out.mp4"), width=1080, height=1080,
            resize_mode="fill",
        ))
        self.assertIn("force_original_aspect_ratio=increase", filters[0])
        self.assertEqual(filters[1], "crop=1080:1080")

    def test_stretch_resize_uses_exact_dimensions(self) -> None:
        self.assertEqual(
            build_video_filters(VideoJob(
                Path("in.mp4"), Path("out.mp4"), width=640, height=480,
                resize_mode="stretch",
            )),
            ["scale=640:480"],
        )

    def test_custom_dimensions_must_be_even(self) -> None:
        with self.assertRaisesRegex(ValueError, "even"):
            build_video_filters(VideoJob(
                Path("in.mp4"), Path("out.mp4"), width=641, height=480,
            ))

    def test_stream_copy_rejects_aspect_crop(self) -> None:
        with self.assertRaises(ValueError):
            build_ffmpeg_args(VideoJob(
                Path("in.mkv"), Path("out.mkv"), video_codec="Copy",
                crop_aspect="1:1",
            ))

    def test_video_target_size_and_reduction(self) -> None:
        self.assertEqual(video_target_size_bytes(10_000_000, "Target size", 8), 8 * 1024 * 1024)
        self.assertEqual(video_target_size_bytes(10_000_000, "Target reduction", 40), 6_000_000)
        self.assertIsNone(video_target_size_bytes(10_000_000, "Quality", 23))

    def test_target_bitrate_reserves_audio_and_container(self) -> None:
        bitrate = target_video_bitrate_kbps(10_000_000, 10_000, 192)
        self.assertEqual(bitrate, 7648)

    def test_target_bitrate_rejects_impossible_goal(self) -> None:
        with self.assertRaisesRegex(ValueError, "too small"):
            target_video_bitrate_kbps(100_000, 60_000, 192)

    def test_bitrate_command_replaces_quality_mode(self) -> None:
        args = build_ffmpeg_args(VideoJob(
            Path("in.mp4"), Path("out.mp4"), encoder="libx264",
            video_bitrate_kbps=1500,
        ))
        self.assertEqual(args[args.index("-b:v") + 1], "1500k")
        self.assertNotIn("-crf", args)

    def test_first_pass_discards_audio_and_output(self) -> None:
        args = build_ffmpeg_args(VideoJob(
            Path("in.mp4"), Path("/dev/null"), encoder="libx264",
            video_bitrate_kbps=1500, pass_number=1,
            passlogfile="/tmp/mwb-pass", discard_output=True,
        ))
        self.assertIn("-an", args)
        self.assertIn("null", args)
        self.assertNotIn("+faststart", args)

    def test_converts_subtitles_for_mp4(self) -> None:
        args = build_ffmpeg_args(VideoJob(
            Path("in.mkv"), Path("out.mp4"), subtitle_mode="Convert",
        ))
        self.assertIn("0:s?", args)
        self.assertEqual(args[args.index("-c:s") + 1], "mov_text")

    def test_webm_rejects_h264_and_aac(self) -> None:
        issues = compatibility_issues(VideoJob(
            Path("in.mp4"), Path("out.webm"), container="WebM",
            video_codec="H.264", audio_mode="AAC",
        ))
        self.assertEqual(len(issues), 2)

    def test_copy_warns_for_incompatible_source_subtitle(self) -> None:
        info = parse_probe(Path("clip.mkv"), {
            "format": {"duration": "1", "size": "100"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 10, "height": 10},
                {"codec_type": "subtitle", "codec_name": "subrip"},
            ],
        })
        issues = compatibility_issues(VideoJob(
            Path("in.mkv"), Path("out.mp4"), subtitle_mode="Copy",
        ), info)
        self.assertIn("choose Convert", issues[0])

    def test_still_frame_uses_precise_position_and_one_frame(self) -> None:
        args = build_frame_export_args(FrameExportJob(
            Path("in.mp4"), Path("frame.png"), frame_time_ms=1250,
        ))
        self.assertEqual(args[args.index("-ss") + 1], "1.250")
        self.assertEqual(args[args.index("-frames:v") + 1], "1")
        self.assertEqual(args[-1], "frame.png")

    def test_png_sequence_uses_rate_and_numbered_destination(self) -> None:
        args = build_frame_export_args(FrameExportJob(
            Path("in.mp4"), Path("frames"), output_mode="PNG sequence",
            frames_per_second=2.5,
        ))
        self.assertIn("fps=2.5", args[args.index("-vf") + 1])
        self.assertEqual(args[-1], "frames/frame-%06d.png")

    def test_gif_builds_palette_filter(self) -> None:
        args = build_frame_export_args(FrameExportJob(
            Path("in.mp4"), Path("clip.gif"), output_mode="Animated GIF",
            frames_per_second=15,
        ))
        self.assertIn("palettegen", args[args.index("-filter_complex") + 1])
        self.assertEqual(args[-1], "clip.gif")

    def test_animated_webp_uses_animation_encoder(self) -> None:
        args = build_frame_export_args(FrameExportJob(
            Path("in.mp4"), Path("clip.webp"), output_mode="Animated WebP",
        ))
        self.assertIn("libwebp_anim", args)

    def test_video_output_path_uses_container_suffix(self) -> None:
        self.assertEqual(
            video_output_path(Path("clip.mov"), Path("out"), "WebM").as_posix(),
            "out/clip-processed.webm",
        )


if __name__ == "__main__":
    unittest.main()
