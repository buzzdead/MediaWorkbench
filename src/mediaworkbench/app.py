from __future__ import annotations

from dataclasses import replace
from importlib import resources
from pathlib import Path
import shlex
import subprocess
import sys

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, QSize, Qt, QTimer, QUrl, qVersion
from PySide6.QtGui import (
    QAction, QCloseEvent, QDesktopServices, QDragEnterEvent, QDropEvent, QImageReader,
    QIcon, QKeySequence, QPixmap, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
    QDialog, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QProgressBar, QSlider,
    QStatusBar, QTableWidget, QTableWidgetItem, QTextEdit, QToolButton,
    QVBoxLayout, QWidget,
)

from .preview import ComparisonCanvas, PreviewRunner
from .hardware import (
    AUTOMATIC, BACKEND_LABELS, CPU, capabilities_from,
    detect_hardware, resolve_backend,
)
from .history import HistoryStore
from .presets import Preset, PresetStore
from .processing import (
    ImageJob, OUTPUT_SUFFIXES, batch_output_path, build_magick_args, conflict_safe_path, dependency_status,
    pngquant_quality, suggested_output, target_size_bytes,
)
from .queue import BatchQueue, FileResult, format_result_report
from .recovery import RecoveryJournal
from .runner import SaveRunner
from .video import (
    CONTAINER_AUDIO_MODES, CONTAINER_SUFFIXES, CONTAINER_VIDEO_CODECS,
    VIDEO_SUFFIXES, FrameExportJob, VideoInfo, VideoJob, build_ffmpeg_args,
    build_frame_export_args, compatibility_issues, probe_video,
    target_video_bitrate_kbps, video_output_path, video_target_size_bytes,
)
from .video_player import VideoPlayerWidget, format_milliseconds
from .widgets import FilmstripDelegate, FilmstripWidget, ScrubSpinBox
from . import __version__

MEDIA_FILTER = (
    "Media (*.png *.jpg *.jpeg *.webp *.avif *.gif *.bmp *.tif *.tiff "
    "*.mp4 *.mkv *.webm *.mov *.m4v *.avi)"
)
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.avif *.gif *.bmp *.tif *.tiff)"
VIDEO_FILTER = "Videos (*.mp4 *.mkv *.webm *.mov *.m4v *.avi)"
FORMAT_SUFFIX = {"PNG": ".png", "JPEG": ".jpg", "WebP": ".webp", "AVIF": ".avif"}


def human_size(size: int | float) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.source: Path | None = None
        self.batch = BatchQueue()
        self.source_index = 0
        self.source_size = QSize()
        self.source_format = ""
        self.source_has_alpha = False
        self.media_kind = "image"
        self.video_info: dict[Path, VideoInfo] = {}
        self.video_thumbnails: dict[Path, QPixmap] = {}
        self.video_thumbnail_queue: list[Path] = []
        self.video_trim = (0, 0, False)
        self.dimension_updating = False
        self.scrubbing = False
        self.settings = QSettings()
        self.history_store = HistoryStore()
        self.recovery_journal = RecoveryJournal()
        recovered_output = self.recovery_journal.recover()
        self.preset_store = PresetStore()
        self.presets: list[Preset] = []
        self.loading_preset = False
        self.has_saved_recipe = self.settings.contains("recipe/format")
        self.last_output_directory: Path | None = None
        process_environment = QProcessEnvironment.systemEnvironment()
        source_root = str(Path(__file__).resolve().parents[1])
        existing_pythonpath = process_environment.value("PYTHONPATH")
        process_environment.insert(
            "PYTHONPATH", f"{source_root}:{existing_pythonpath}" if existing_pythonpath else source_root,
        )
        self.processing_active = False
        self.close_after_cancel = False
        self.setWindowTitle("MediaWorkbench")
        self.resize(1080, 760)
        self.setAcceptDrops(True)
        self.build_ui()
        self.build_menus()
        self.setup_accessibility()
        self.check_dependencies()
        self.video_thumbnail_process = QProcess(self)
        self.video_thumbnail_process.finished.connect(self.video_thumbnail_finished)
        self.video_thumbnail_source: Path | None = None
        self.preview_runner = PreviewRunner(self.magick, process_environment, self)
        self.preview_runner.preview_started.connect(self.preview_started)
        self.preview_runner.preview_ready.connect(self.preview_ready)
        self.preview_runner.preview_failed.connect(self.preview_failed)
        self.preview_runner.backend_failed.connect(self.preview_backend_failed)
        self.preview_runner.aggregate_started.connect(self.aggregate_started)
        self.preview_runner.aggregate_ready.connect(self.aggregate_ready)
        self.preview_runner.aggregate_failed.connect(self.aggregate_failed)
        self.save_runner = SaveRunner(
            self.magick, process_environment, self, ffmpeg=self.ffmpeg,
            recovery=self.recovery_journal,
        )
        self.save_runner.job_started.connect(self.save_job_started)
        self.save_runner.job_succeeded.connect(self.save_job_succeeded)
        self.save_runner.job_failed.connect(self.save_job_failed)
        self.save_runner.progress_changed.connect(self.save_progress_changed)
        self.save_runner.video_progress.connect(self.video_encode_progress)
        self.save_runner.backend_fallback.connect(self.video_backend_fallback)
        self.save_runner.completed.connect(self.save_completed)
        self.restore_settings()
        self.load_presets()
        self.format_changed(self.format.currentText())
        self.refresh_ui()
        if recovered_output:
            self.statusBar().showMessage(
                f"Removed interrupted temporary output: {recovered_output.name}", 8000,
            )
        self.delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.filmstrip)
        self.delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.delete_shortcut.activated.connect(self.remove_selected_source)

    def build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        self.open_action = QAction("&Open media…", self)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_action.triggered.connect(self.choose_sources)
        file_menu.addAction(self.open_action)
        self.add_action = QAction("&Add media…", self)
        self.add_action.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.add_action.triggered.connect(lambda: self.choose_sources(append=True))
        file_menu.addAction(self.add_action)
        file_menu.addSeparator()
        self.save_action = QAction("&Save", self)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_action.triggered.connect(self.run_save)
        file_menu.addAction(self.save_action)
        file_menu.addSeparator()
        quit_action = QAction("&Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        help_menu = self.menuBar().addMenu("&Help")
        help_action = QAction("MediaWorkbench &Help", self)
        help_action.setShortcut(QKeySequence.StandardKey.HelpContents)
        help_action.triggered.connect(self.show_help)
        help_menu.addAction(help_action)
        config_action = QAction("Open configuration folder", self)
        config_action.triggered.connect(self.open_config_folder)
        help_menu.addAction(config_action)
        history_action = QAction("Processing history", self)
        history_action.triggered.connect(self.show_history)
        help_menu.addAction(history_action)
        system_action = QAction("System information", self)
        system_action.triggered.connect(self.show_system_information)
        help_menu.addAction(system_action)
        help_menu.addSeparator()
        about_action = QAction("&About MediaWorkbench", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

    def setup_accessibility(self) -> None:
        names = {
            self.open_button: "Open media files",
            self.preset_menu_button: "Preset actions",
            self.config_button: "Open configuration folder",
            self.filmstrip: "Media file queue",
            self.comparison: "Before and after image comparison",
            self.video_preview: "Video preview and trim controls",
            self.output: "Output file or folder",
            self.browse: "Choose output location",
            self.save: "Save processed media",
            self.cancel: "Cancel active processing",
            self.video_command: "Generated FFmpeg command",
            self.command: "Generated ImageMagick command",
            self.video_export_button: "Export frames or animation",
        }
        for widget, name in names.items():
            widget.setAccessibleName(name)
        self.progress.setAccessibleName("Processing progress")
        self.video_hardware.setAccessibleDescription(
            "Select automatic, CPU, or an available graphics hardware encoder"
        )

    def show_help(self) -> None:
        dialog = QMessageBox(self)
        dialog.setWindowTitle("MediaWorkbench Help")
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setText("Convert and export images or video without uploading them.")
        dialog.setInformativeText(
            "Open or drop one media type, choose a recipe, inspect the generated command, "
            "then Save. Image batches share one recipe. Video tools include trimming, "
            "hardware encoding, target sizing, subtitles, and frame/animation export.\n\n"
            "Keyboard: Ctrl+O open · Ctrl+Shift+O add · Ctrl+S save · Delete remove · "
            "F1 help · Ctrl+Q quit.\n\n"
            "Automatic hardware mode may retry once on CPU. Explicit hardware choices never "
            "fall back silently. Existing files are kept and receive a numbered output name."
        )
        dialog.exec()

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "About MediaWorkbench",
            f"<b>MediaWorkbench {__version__}</b><br><br>"
            "A local-first graphical workbench for ImageMagick and FFmpeg.<br>"
            "Licensed under GPL-3.0-or-later.",
        )

    def show_history(self) -> None:
        entries = list(reversed(self.history_store.load()))
        dialog = QDialog(self)
        dialog.setWindowTitle("Processing history")
        dialog.resize(900, 460)
        layout = QVBoxLayout(dialog)
        table = QTableWidget(len(entries), 5)
        table.setHorizontalHeaderLabels(["Time", "Source", "Output", "Size", "Result"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for row, entry in enumerate(entries):
            output_bytes = entry.get("output_bytes")
            error = str(entry.get("error") or "")
            cells = [
                str(entry.get("timestamp", "")).replace("T", " ").replace("+00:00", " UTC"),
                str(entry.get("source", "")),
                str(entry.get("destination", "")) or "—",
                human_size(int(output_bytes)) if isinstance(output_bytes, int) else "—",
                error or "Saved",
            ]
            for column, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if error:
                    item.setToolTip(error)
                table.setItem(row, column, item)
        if not entries:
            table.setRowCount(1)
            empty = QTableWidgetItem("No processing history yet")
            table.setItem(0, 0, empty)
            table.setSpan(0, 0, 1, 5)
        layout.addWidget(table)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def show_system_information(self) -> None:
        lines = [
            f"MediaWorkbench {__version__}",
            f"Python {sys.version.split()[0]}",
            f"Qt {qVersion()} / PySide6 {pyside_version}",
            "",
            "Local tools",
        ]
        for name, executable in (
            ("ImageMagick", self.magick),
            ("pngquant", self.pngquant),
            ("FFmpeg", self.ffmpeg),
            ("FFprobe", self.ffprobe),
        ):
            if not executable:
                lines.append(f"- {name}: not installed")
                continue
            try:
                result = subprocess.run(
                    [executable, "-version"], capture_output=True, text=True, timeout=3,
                )
                first_line = (result.stdout or result.stderr).splitlines()[0]
            except (OSError, subprocess.SubprocessError, IndexError):
                first_line = executable
            lines.append(f"- {name}: {first_line}")
        lines.extend(["", "Encoding backends"])
        for label, backend in self.hardware_capabilities.backends.items():
            encoders = ", ".join(f"{codec}={encoder}" for codec, encoder in backend.encoders.items())
            device = f" · {backend.device}" if backend.device else ""
            lines.append(f"- {label}{device}: {encoders}")
        if not self.hardware_capabilities.backends:
            lines.append("- No usable video encoders detected")

        dialog = QDialog(self)
        dialog.setWindowTitle("System information")
        dialog.resize(780, 480)
        layout = QVBoxLayout(dialog)
        report = QTextEdit()
        report.setReadOnly(True)
        report.setPlainText("\n".join(lines))
        report.setAccessibleName("Copyable MediaWorkbench system information")
        layout.addWidget(report)
        actions = QHBoxLayout()
        copy = QPushButton("Copy")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(report.toPlainText()))
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        actions.addWidget(copy)
        actions.addStretch()
        actions.addWidget(close)
        layout.addLayout(actions)
        dialog.exec()

    @property
    def sources(self) -> list[Path]:
        return self.batch.sources

    @property
    def source_status(self) -> dict[Path, str]:
        return self.batch.statuses

    @property
    def image_overrides(self) -> dict[Path, dict[str, object]]:
        return self.batch.overrides

    @property
    def batch_jobs(self) -> list[ImageJob]:
        return self.save_runner.jobs

    @property
    def batch_position(self) -> int:
        return self.save_runner.position

    @property
    def batch_saved(self) -> int:
        return self.save_runner.saved

    @property
    def batch_failures(self) -> list[str]:
        return self.save_runner.failures

    def build_ui(self) -> None:
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(13)

        title_row = QHBoxLayout()
        heading = QLabel("MediaWorkbench")
        heading.setObjectName("heading")
        subtitle = QLabel("Convert, resize and optimize locally")
        subtitle.setObjectName("muted")
        self.open_button = QPushButton("Open media")
        self.open_button.clicked.connect(self.choose_sources)
        title_row.addWidget(heading)
        title_row.addWidget(subtitle)
        title_row.addStretch()
        self.preset_label = QLabel("Preset")
        self.preset_label.setObjectName("muted")
        title_row.addWidget(self.preset_label)
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(170)
        self.preset_combo.currentIndexChanged.connect(self.preset_selected)
        title_row.addWidget(self.preset_combo)
        self.preset_menu_button = QToolButton()
        self.preset_menu_button.setText("⋯")
        self.preset_menu_button.setToolTip("Preset actions")
        self.preset_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        preset_menu = QMenu(self.preset_menu_button)
        self.save_preset_action = preset_menu.addAction("Save current as preset…")
        self.save_preset_action.triggered.connect(self.save_preset)
        self.delete_preset_action = preset_menu.addAction("Delete selected preset…")
        self.delete_preset_action.triggered.connect(self.delete_preset)
        self.preset_menu_button.setMenu(preset_menu)
        title_row.addWidget(self.preset_menu_button)
        self.config_button = QToolButton()
        self.config_button.setText("⚙")
        self.config_button.setToolTip("Open MediaWorkbench config folder")
        self.config_button.clicked.connect(self.open_config_folder)
        title_row.addWidget(self.config_button)
        title_row.addWidget(self.open_button)
        outer.addLayout(title_row)

        self.filmstrip = FilmstripWidget()
        self.filmstrip_delegate = FilmstripDelegate(self.filmstrip)
        self.filmstrip.setItemDelegate(self.filmstrip_delegate)
        self.filmstrip.currentRowChanged.connect(self.filmstrip_selected)
        self.filmstrip_delegate.remove_requested.connect(self.remove_source)
        self.filmstrip_delegate.result_requested.connect(self.show_source_result)
        self.filmstrip.order_changed.connect(self.sync_source_order)
        self.filmstrip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.filmstrip.customContextMenuRequested.connect(self.show_filmstrip_context_menu)
        self.filmstrip_context_menu = QMenu(self.filmstrip)
        self.remove_selected_action = self.filmstrip_context_menu.addAction("Remove selected")
        self.remove_selected_action.setShortcut(QKeySequence(Qt.Key.Key_Delete))
        self.remove_selected_action.triggered.connect(self.remove_selected_source)
        self.clear_all_action = self.filmstrip_context_menu.addAction("Clear all")
        self.clear_all_action.triggered.connect(self.confirm_clear_sources)
        self.filmstrip.hide()
        outer.addWidget(self.filmstrip)

        comparison_toolbar = QHBoxLayout()
        self.compare_label = QLabel("Compare")
        comparison_toolbar.addWidget(self.compare_label)
        self.compare_group = QButtonGroup(self)
        self.wipe_mode = QPushButton("Wipe")
        self.side_mode = QPushButton("Side by side")
        for button in (self.wipe_mode, self.side_mode):
            button.setCheckable(True)
            button.setObjectName("segment")
            self.compare_group.addButton(button)
        self.wipe_mode.setChecked(True)
        self.wipe_mode.clicked.connect(lambda: self.set_compare_mode("wipe"))
        self.side_mode.clicked.connect(lambda: self.set_compare_mode("side"))
        comparison_toolbar.addWidget(self.wipe_mode)
        comparison_toolbar.addWidget(self.side_mode)
        self.preview_info = QLabel("Drop images anywhere to begin")
        self.preview_info.setObjectName("muted")
        comparison_toolbar.addWidget(self.preview_info)
        comparison_toolbar.addStretch()
        self.zoom_label = QLabel("Zoom")
        comparison_toolbar.addWidget(self.zoom_label)
        self.zoom_group = QButtonGroup(self)
        self.fit_zoom = QPushButton("Fit")
        self.actual_zoom = QPushButton("100%")
        for button in (self.fit_zoom, self.actual_zoom):
            button.setCheckable(True)
            button.setObjectName("segment")
            self.zoom_group.addButton(button)
        self.fit_zoom.setChecked(True)
        self.fit_zoom.clicked.connect(lambda: self.set_zoom_mode(False))
        self.actual_zoom.clicked.connect(lambda: self.set_zoom_mode(True))
        comparison_toolbar.addWidget(self.fit_zoom)
        comparison_toolbar.addWidget(self.actual_zoom)
        self.zoom_readout = QLabel()
        self.zoom_readout.setObjectName("muted")
        self.zoom_readout.setFixedWidth(48)
        self.zoom_readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.zoom_readout.hide()
        comparison_toolbar.addWidget(self.zoom_readout)
        outer.addLayout(comparison_toolbar)

        self.comparison = ComparisonCanvas()
        self.comparison.files_dropped.connect(lambda paths: self.load_sources(paths, append=bool(self.sources)))
        self.comparison.zoom_changed.connect(self.zoom_changed)
        outer.addWidget(self.comparison, 1)

        self.video_preview = VideoPlayerWidget()
        self.video_preview.setObjectName("comparisonCanvas")
        self.video_preview.playback_error.connect(
            lambda message: self.statusBar().showMessage(message, 6000)
        )
        self.video_preview.trim_changed.connect(self.video_trim_changed)
        self.video_preview.thumbnail_ready.connect(self.video_thumbnail_ready)
        self.video_preview.hide()
        outer.addWidget(self.video_preview, 1)

        controls = QFrame()
        self.controls_panel = controls
        controls.setObjectName("panel")
        panel = QVBoxLayout(controls)
        panel.setContentsMargins(16, 14, 16, 14)
        panel.setSpacing(12)

        output_controls = QHBoxLayout()
        controls_leading_width = 400
        controls_trailing_width = 600
        output_prefix = QWidget()
        output_prefix.setObjectName("inlineControls")
        output_prefix.setFixedWidth(controls_leading_width)
        output_prefix_layout = QHBoxLayout(output_prefix)
        output_prefix_layout.setContentsMargins(0, 0, 0, 0)
        format_row_label = QLabel("Format")
        format_row_label.setObjectName("muted")
        format_row_label.setFixedWidth(48)
        output_prefix_layout.addWidget(format_row_label)
        self.format = QComboBox()
        self.format.addItems(["PNG", "JPEG", "WebP", "AVIF"])
        self.format.currentTextChanged.connect(self.format_changed)
        output_prefix_layout.addWidget(self.format)
        self.png_mode = QComboBox()
        self.png_mode.addItems(["Lossless", "Smaller file"])
        self.png_mode.setToolTip("Smaller file uses lossy palette quantization via pngquant")
        self.png_mode.currentTextChanged.connect(self.png_mode_changed)
        output_prefix_layout.addWidget(self.png_mode)
        self.jpeg_background = QComboBox()
        self.jpeg_background.addItems(["White background", "Black background"])
        self.jpeg_background.setToolTip("JPEG cannot preserve transparency")
        self.jpeg_background.currentTextChanged.connect(self.jpeg_background_changed)
        self.jpeg_background.hide()
        output_prefix_layout.addWidget(self.jpeg_background)
        output_prefix_layout.addSpacing(16)
        self.quality_label = QLabel("Quality")
        # Keep the row stable while leaving room for "Compression effort".
        self.quality_label.setFixedWidth(132)
        output_prefix_layout.addWidget(self.quality_label)
        output_controls.addWidget(output_prefix)
        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(1, 100)
        self.quality_values = {"png_lossless": 65, "png_lossy": 82, "lossy": 82}
        self.active_quality_context = "png_lossless"
        self.quality.setValue(self.quality_values[self.active_quality_context])
        self.quality.valueChanged.connect(self.quality_changed)
        output_controls.addWidget(self.quality, 1)
        output_suffix = QWidget()
        output_suffix.setObjectName("inlineControls")
        output_suffix.setFixedWidth(controls_trailing_width)
        output_suffix_layout = QHBoxLayout(output_suffix)
        output_suffix_layout.setContentsMargins(0, 0, 0, 0)
        self.quality_value = QLabel(str(self.quality.value()))
        self.quality_value.setObjectName("sliderValue")
        self.quality_value.setFixedWidth(54)
        self.quality_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        output_suffix_layout.addWidget(self.quality_value)
        self.estimate = QLabel("Preview size —")
        self.estimate.setObjectName("estimate")
        self.estimate.setFixedWidth(260)
        output_suffix_layout.addWidget(self.estimate)
        self.estimate.hide()
        output_suffix_layout.addStretch()
        output_controls.addWidget(output_suffix)
        panel.addLayout(output_controls)

        resize_row = QHBoxLayout()
        resize_prefix = QWidget()
        resize_prefix.setObjectName("inlineControls")
        resize_prefix.setFixedWidth(controls_leading_width)
        resize_prefix_layout = QHBoxLayout(resize_prefix)
        resize_prefix_layout.setContentsMargins(0, 0, 0, 0)
        scale_row_label = QLabel("Scale")
        scale_row_label.setObjectName("muted")
        scale_row_label.setFixedWidth(48)
        resize_prefix_layout.addWidget(scale_row_label)
        self.mode_group = QButtonGroup(self)
        self.scale_mode = QPushButton("Scale %")
        self.exact_mode = QPushButton("Exact size")
        for button in (self.scale_mode, self.exact_mode):
            button.setCheckable(True)
            button.setObjectName("segment")
            button.setMinimumHeight(34)
            self.mode_group.addButton(button)
        self.scale_mode.setFixedWidth(78)
        self.exact_mode.setFixedWidth(92)
        self.scale_mode.setChecked(True)
        self.scale_mode.clicked.connect(self.mode_changed)
        self.exact_mode.clicked.connect(self.mode_changed)
        resize_prefix_layout.addWidget(self.scale_mode)
        resize_prefix_layout.addWidget(self.exact_mode)
        resize_prefix_layout.addStretch()
        # Fills the label slot so the row matches the quality row's rhythm.
        self.dimension_readout = QLabel()
        self.dimension_readout.setObjectName("dimensionReadout")
        self.dimension_readout.setFixedWidth(130)
        self.dimension_readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        resize_prefix_layout.addWidget(self.dimension_readout)
        resize_row.addWidget(resize_prefix)
        self.scale_controls = QWidget()
        self.scale_controls.setObjectName("inlineControls")
        scale_controls_layout = QHBoxLayout(self.scale_controls)
        scale_controls_layout.setContentsMargins(0, 0, 0, 0)
        scale_controls_layout.setSpacing(10)
        self.scale = QSlider(Qt.Orientation.Horizontal)
        self.scale.setRange(1, 100)
        self.scale.setValue(100)
        self.scale.valueChanged.connect(self.scale_changed)
        scale_controls_layout.addWidget(self.scale, 1)
        resize_row.addWidget(self.scale_controls, 1)

        self.exact_controls = QWidget()
        self.exact_controls.setObjectName("inlineControls")
        exact_controls_layout = QHBoxLayout(self.exact_controls)
        exact_controls_layout.setContentsMargins(0, 0, 0, 0)
        exact_controls_layout.setSpacing(8)
        exact_controls_layout.addStretch()
        self.width = ScrubSpinBox()
        self.height = ScrubSpinBox()
        for spin in (self.width, self.height):
            spin.setRange(1, 65535)
            spin.setSuffix(" px")
            spin.setFixedWidth(118)
        self.width.valueChanged.connect(self.width_changed)
        self.height.valueChanged.connect(self.height_changed)
        for spin in (self.width, self.height):
            spin.scrub_started.connect(self.scrub_started)
            spin.scrub_finished.connect(self.scrub_finished)
        exact_controls_layout.addWidget(QLabel("W"))
        exact_controls_layout.addWidget(self.width)
        self.aspect = QToolButton()
        self.aspect.setCheckable(True)
        self.aspect.setChecked(True)
        self.aspect.setText("🔗")
        self.aspect.setToolTip("Width and height are linked")
        self.aspect.setAccessibleName("Preserve aspect ratio")
        self.aspect.toggled.connect(self.aspect_changed)
        self.aspect.setFixedSize(38, 34)
        exact_controls_layout.addWidget(self.aspect)
        exact_controls_layout.addWidget(QLabel("H"))
        exact_controls_layout.addWidget(self.height)
        self.resize_policy = QComboBox()
        self.resize_policy.addItem("Fit within", "fit")
        self.resize_policy.addItem("Fill & crop", "fill")
        self.resize_policy.addItem("Stretch", "stretch")
        self.resize_policy.setToolTip("How exact dimensions are applied")
        self.resize_policy.currentIndexChanged.connect(self.resize_policy_changed)
        self.resize_policy.setFixedWidth(120)
        exact_controls_layout.addWidget(self.resize_policy)
        self.exact_batch_hint = QLabel("Same box for every image")
        self.exact_batch_hint.setObjectName("muted")
        self.exact_batch_hint.setToolTip("Exact dimensions intentionally apply to every image in the batch")
        exact_controls_layout.addWidget(self.exact_batch_hint)
        resize_row.addWidget(self.exact_controls, 1)

        self.resize_suffix = QWidget()
        self.resize_suffix.setObjectName("inlineControls")
        self.resize_suffix.setFixedWidth(controls_trailing_width)
        resize_suffix_layout = QHBoxLayout(self.resize_suffix)
        resize_suffix_layout.setContentsMargins(0, 0, 0, 0)
        resize_suffix_layout.setSpacing(8)
        self.scale_value = QLabel("100%")
        self.scale_value.setObjectName("sliderValue")
        self.scale_value.setFixedWidth(54)
        self.scale_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        resize_suffix_layout.addWidget(self.scale_value)
        self.reset_size = QToolButton()
        self.reset_size.setText("↺")
        self.reset_size.setToolTip("Reset to original dimensions")
        self.reset_size.clicked.connect(self.reset_dimensions)
        self.reset_size.setFixedSize(38, 34)
        resize_suffix_layout.addWidget(self.reset_size)
        resize_suffix_layout.addStretch()
        self.preset_buttons: list[QPushButton] = []
        for percentage in (25, 50, 75):
            button = QPushButton(f"{percentage}%")
            button.setObjectName("chip")
            button.setFixedWidth(60)
            button.clicked.connect(lambda _checked=False, value=percentage: self.set_scale(value))
            resize_suffix_layout.addWidget(button)
            self.preset_buttons.append(button)
        web = QPushButton("Web 1920w")
        web.setObjectName("chip")
        web.setFixedWidth(112)
        web.clicked.connect(self.set_web_preset)
        resize_suffix_layout.addWidget(web)
        self.preset_buttons.append(web)
        resize_row.addWidget(self.resize_suffix)
        panel.addLayout(resize_row)
        outer.addWidget(controls)

        self.video_controls_panel = self.build_video_controls()
        self.video_controls_panel.hide()
        outer.addWidget(self.video_controls_panel)

        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("Advanced  ▸")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.toggled.connect(self.toggle_advanced)
        outer.addWidget(self.advanced_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced = QFrame()
        self.advanced.setObjectName("panel")
        advanced_layout = QGridLayout(self.advanced)
        self.strip = QCheckBox("Strip metadata")
        self.strip.setChecked(self.settings.value("stripMetadata", True, type=bool))
        self.strip.setToolTip("Removes EXIF, GPS, comments and embedded profiles")
        self.strip.toggled.connect(self.advanced_changed)
        advanced_layout.addWidget(self.strip, 0, 0)
        advanced_layout.addWidget(QLabel("Size goal"), 0, 1)
        self.encoding_mode = QComboBox()
        self.encoding_mode.addItems(["Quality", "Target size", "Target reduction"])
        self.encoding_mode.setToolTip("Target modes use several save-time encodes and are slower")
        self.encoding_mode.currentTextChanged.connect(self.target_mode_changed)
        advanced_layout.addWidget(self.encoding_mode, 0, 2)
        self.target_value = ScrubSpinBox()
        self.target_value.setRange(1, 100000)
        self.target_value.setValue(500)
        self.target_value.valueChanged.connect(self.target_value_changed)
        advanced_layout.addWidget(self.target_value, 0, 3)
        advanced_layout.addWidget(QLabel("Generated command"), 1, 0)
        self.command = QTextEdit()
        self.command.setReadOnly(True)
        self.command.setMaximumHeight(62)
        advanced_layout.addWidget(self.command, 1, 1)
        copy = QPushButton("Copy")
        copy.clicked.connect(self.copy_command)
        advanced_layout.addWidget(copy, 1, 3)
        self.advanced.hide()
        outer.addWidget(self.advanced)

        save_row = QHBoxLayout()
        self.output_label = QLabel("Save as")
        save_row.addWidget(self.output_label)
        self.output = QLineEdit()
        self.output.textChanged.connect(self.update_command)
        self.output.editingFinished.connect(self.normalize_output_extension)
        self.browse = QPushButton("Browse")
        self.browse.clicked.connect(self.choose_output)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.cancel_batch)
        self.cancel.hide()
        self.save = QPushButton("Save")
        self.save.setObjectName("primary")
        self.save.clicked.connect(self.run_save)
        save_row.addWidget(self.output, 1)
        save_row.addWidget(self.browse)
        save_row.addWidget(self.cancel)
        save_row.addWidget(self.save)
        outer.addLayout(save_row)
        batch_options = QHBoxLayout()
        self.naming_label = QLabel("Naming")
        self.naming = QLineEdit("{name}-processed")
        self.naming.setToolTip("Available placeholders: {name} and {index}")
        self.naming.textChanged.connect(self.batch_naming_changed)
        batch_options.addWidget(self.naming_label)
        batch_options.addWidget(self.naming, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.hide()
        batch_options.addWidget(self.progress, 1)
        self.batch_options_widget = QWidget()
        self.batch_options_widget.setObjectName("inlineControls")
        self.batch_options_widget.setLayout(batch_options)
        outer.addWidget(self.batch_options_widget)
        self.deps = QLabel()
        self.deps.setObjectName("muted")
        outer.addWidget(self.deps)

        self.setCentralWidget(root)
        self.setStatusBar(QStatusBar())
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #11151b; color: #e8edf3; font-size: 14px; }
            QLabel, QCheckBox, #inlineControls { background: transparent; }
            #heading { font-size: 24px; font-weight: 700; }
            #preview, #panel { background: #181e27; border: 1px solid #303946; border-radius: 10px; }
            #filmstrip { background: #151b23; border: 1px solid #293442; border-radius: 9px; padding: 5px; outline: none; }
            #filmstrip::item { border: 1px solid transparent; border-radius: 7px; padding: 3px; }
            #filmstrip::item:selected { background: #263b5e; border-color: #5595f5; }
            #comparisonCanvas { background: #0c1117; border: 1px solid #303946; border-radius: 10px; }
            #muted { color: #95a2b3; }
            #dimensionReadout { color: #95a2b3; }
            #sliderValue { background: #222c39; border: 1px solid #3d4a5b; border-radius: 10px; padding: 2px 6px; font-weight: 600; }
            #estimate { color: #6ee7b7; min-width: 150px; }
            QPushButton, QToolButton { background: #293341; border: 1px solid #3d4a5b; border-radius: 7px; padding: 7px 12px; }
            QPushButton:hover, QToolButton:hover { background: #344153; }
            QPushButton:disabled, QToolButton:disabled { color: #6e7885; }
            #primary { background: #2d6cdf; border-color: #4382ed; font-weight: 600; padding: 8px 22px; }
            #segment { padding: 7px 10px; }
            #segment:checked { background: #2d6cdf; border-color: #4382ed; }
            #chip { padding: 4px 12px; border-radius: 12px; }
            QLineEdit, QSpinBox, QComboBox, QTextEdit { background: #0e1217; border: 1px solid #354151; border-radius: 6px; padding: 6px; }
            QSlider::groove:horizontal { height: 6px; background: #0e1217; border: 1px solid #303946; border-radius: 3px; }
            QSlider::sub-page:horizontal { background: #2d6cdf; border-radius: 3px; }
            QSlider::handle:horizontal { width: 16px; height: 16px; margin: -6px 0; border-radius: 9px; background: #e8edf3; border: 2px solid #62a0ff; }
            QSlider::handle:horizontal:hover { background: #ffffff; }
            QSlider::handle:horizontal:pressed { background: #62a0ff; }
            QProgressBar { background: #0e1217; border: 1px solid #354151; border-radius: 6px; text-align: center; min-height: 26px; }
            QProgressBar::chunk { background: #2d6cdf; border-radius: 5px; }
        """)

    def build_video_controls(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QGridLayout(panel)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(12)

        layout.addWidget(QLabel("Container"), 0, 0)
        self.video_container = QComboBox()
        self.video_container.addItems(["MP4", "MKV", "WebM", "MOV"])
        self.video_container.currentTextChanged.connect(self.video_container_changed)
        layout.addWidget(self.video_container, 0, 1)

        layout.addWidget(QLabel("Video codec"), 0, 2)
        self.video_codec = QComboBox()
        self.video_codec.addItems(["H.264", "H.265", "VP9", "AV1", "Copy"])
        self.video_codec.currentTextChanged.connect(self.video_recipe_changed)
        layout.addWidget(self.video_codec, 0, 3)
        self.video_compatibility = QLabel("Compatible settings")
        self.video_compatibility.setObjectName("muted")
        layout.addWidget(self.video_compatibility, 0, 4, 1, 5)

        self.video_quality_label = QLabel("Quality (CRF)")
        layout.addWidget(self.video_quality_label, 3, 2)
        self.video_crf = QSlider(Qt.Orientation.Horizontal)
        self.video_crf.setRange(0, 51)
        self.video_crf.setValue(23)
        self.video_crf.valueChanged.connect(self.video_recipe_changed)
        layout.addWidget(self.video_crf, 3, 3, 1, 5)
        self.video_crf_value = QLabel("23")
        self.video_crf_value.setObjectName("sliderValue")
        self.video_crf_value.setFixedWidth(54)
        self.video_crf_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.video_crf_value, 3, 8)

        layout.addWidget(QLabel("Size"), 1, 0)
        self.video_resolution = QComboBox()
        self.video_resolution.addItem("Original", 0)
        self.video_resolution.addItem("1080p maximum", 1080)
        self.video_resolution.addItem("720p maximum", 720)
        self.video_resolution.addItem("480p maximum", 480)
        self.video_resolution.addItem("Custom", "custom")
        self.video_resolution.currentIndexChanged.connect(self.video_size_changed)
        layout.addWidget(self.video_resolution, 1, 1)

        self.video_custom_size = QWidget()
        custom_size = QHBoxLayout(self.video_custom_size)
        custom_size.setContentsMargins(0, 0, 0, 0)
        custom_size.setSpacing(6)
        self.video_width = ScrubSpinBox()
        self.video_height = ScrubSpinBox()
        for dimension in (self.video_width, self.video_height):
            dimension.setRange(2, 16384)
            dimension.setSingleStep(2)
            dimension.setSuffix(" px")
            dimension.setFixedWidth(92)
        self.video_width.setValue(1920)
        self.video_height.setValue(1080)
        self.video_width.valueChanged.connect(self.video_dimension_changed)
        self.video_height.valueChanged.connect(self.video_dimension_changed)
        custom_size.addWidget(self.video_width)
        custom_size.addWidget(QLabel("×"))
        custom_size.addWidget(self.video_height)
        custom_size.addWidget(QLabel("Mode"))
        self.video_resize_mode = QComboBox()
        self.video_resize_mode.addItem("Fit within", "fit")
        self.video_resize_mode.addItem("Fill & crop", "fill")
        self.video_resize_mode.addItem("Stretch", "stretch")
        self.video_resize_mode.currentIndexChanged.connect(self.video_recipe_changed)
        custom_size.addWidget(self.video_resize_mode)
        layout.addWidget(self.video_custom_size, 1, 2, 1, 4)
        self.video_custom_size.hide()

        layout.addWidget(QLabel("Crop aspect"), 1, 6)
        self.video_crop_aspect = QComboBox()
        self.video_crop_aspect.addItems(["Original", "16:9", "4:3", "1:1", "9:16"])
        self.video_crop_aspect.setToolTip("Center-crop the source to an aspect ratio before resizing")
        self.video_crop_aspect.currentTextChanged.connect(self.video_recipe_changed)
        layout.addWidget(self.video_crop_aspect, 1, 7, 1, 2)

        layout.addWidget(QLabel("Frame rate"), 2, 0)
        self.video_fps = QComboBox()
        for label, value in (("Original", 0), ("60 fps", 60), ("30 fps", 30), ("24 fps", 24)):
            self.video_fps.addItem(label, value)
        self.video_fps.currentIndexChanged.connect(self.video_recipe_changed)
        layout.addWidget(self.video_fps, 2, 1)

        layout.addWidget(QLabel("Audio"), 2, 2)
        self.video_audio = QComboBox()
        self.video_audio.addItems(["AAC", "Copy", "Opus", "Remove"])
        self.video_audio.currentTextChanged.connect(self.video_recipe_changed)
        layout.addWidget(self.video_audio, 2, 3)
        layout.addWidget(QLabel("Subtitles"), 2, 4)
        self.video_subtitles = QComboBox()
        self.video_subtitles.addItems(["Remove", "Copy", "Convert"])
        self.video_subtitles.setToolTip("Copy unchanged, convert to the container's native text format, or remove")
        self.video_subtitles.currentTextChanged.connect(self.video_recipe_changed)
        layout.addWidget(self.video_subtitles, 2, 5)
        layout.addWidget(QLabel("Hardware"), 2, 6)
        self.video_hardware = QComboBox()
        self.video_hardware.addItems(BACKEND_LABELS)
        self.video_hardware.setFixedWidth(170)
        self.video_hardware.currentTextChanged.connect(self.hardware_selection_changed)
        layout.addWidget(self.video_hardware, 2, 7)
        self.video_hardware_effective = QLabel("→ CPU")
        self.video_hardware_effective.setObjectName("muted")
        layout.addWidget(self.video_hardware_effective, 2, 8)

        layout.addWidget(QLabel("Size goal"), 3, 0)
        self.video_encoding_mode = QComboBox()
        self.video_encoding_mode.addItems(["Quality", "Target size", "Target reduction"])
        self.video_encoding_mode.setToolTip(
            "CPU target modes use two passes; GPU targets use a faster approximate pass"
        )
        self.video_encoding_mode.currentTextChanged.connect(self.video_target_mode_changed)
        layout.addWidget(self.video_encoding_mode, 3, 1)
        self.video_target_value = ScrubSpinBox()
        self.video_target_value.setRange(1, 100000)
        self.video_target_value.setValue(25)
        self.video_target_value.setSuffix(" MiB")
        self.video_target_value.setFixedWidth(112)
        self.video_target_value.valueChanged.connect(self.video_recipe_changed)
        self.video_target_value.hide()
        layout.addWidget(self.video_target_value, 3, 3)
        self.video_target_hint = QLabel("Calculated from each video's selected duration")
        self.video_target_hint.setObjectName("muted")
        self.video_target_hint.hide()
        layout.addWidget(self.video_target_hint, 3, 4, 1, 5)

        layout.addWidget(QLabel("Generated command"), 4, 0)
        self.video_command = QTextEdit()
        self.video_command.setReadOnly(True)
        self.video_command.setMaximumHeight(62)
        layout.addWidget(self.video_command, 4, 1, 1, 7)
        command_actions = QWidget()
        command_actions_layout = QHBoxLayout(command_actions)
        command_actions_layout.setContentsMargins(0, 0, 0, 0)
        command_actions_layout.setSpacing(6)
        self.video_export_button = QPushButton("Export…")
        self.video_export_button.setToolTip("Save the current frame, an image sequence, GIF, or animated WebP")
        self.video_export_button.clicked.connect(self.export_video_frames)
        command_actions_layout.addWidget(self.video_export_button)
        copy = QPushButton("Copy")
        copy.clicked.connect(
            lambda: QApplication.clipboard().setText(self.video_command.toPlainText())
        )
        command_actions_layout.addWidget(copy)
        layout.addWidget(command_actions, 4, 8)
        return panel

    def check_dependencies(self) -> None:
        status = dependency_status()
        self.magick = status["magick"]
        self.pngquant = status["pngquant"]
        self.ffmpeg = status["ffmpeg"]
        self.ffprobe = status["ffprobe"]
        try:
            self.hardware_capabilities = (
                detect_hardware(self.ffmpeg) if self.ffmpeg
                else capabilities_from(frozenset(), [], False)
            )
        except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired):
            self.hardware_capabilities = capabilities_from(frozenset(), [], False)
        self.refresh_hardware_options()
        visible = {name: status[name] for name in ("magick", "pngquant", "ffmpeg", "ffprobe")}
        self.deps.setText("   ".join(f"{name} {'✓' if path else '✗'}" for name, path in visible.items()))
        if not self.magick:
            self.statusBar().showMessage("ImageMagick is required: sudo pacman -S imagemagick")

    def current_recipe(self) -> dict[str, object]:
        if self.media_kind == "video":
            return self.current_video_recipe()
        return {
            "format": self.format.currentText(),
            "format_mode": self.png_mode.currentText(),
            "quality": self.quality.value(),
            "scale_mode": "scale" if self.scale_mode.isChecked() else "exact",
            "scale": self.scale.value(),
            "width": self.width.value(),
            "height": self.height.value(),
            "preserve_aspect": self.aspect.isChecked(),
            "resize_policy": self.resize_policy.currentData(),
            "strip_metadata": self.strip.isChecked(),
            "naming": self.naming.text(),
            "jpeg_background": self.jpeg_background.currentIndex(),
            "encoding_mode": self.encoding_mode.currentText(),
            "target_value": self.target_value.value(),
        }

    def current_video_recipe(self) -> dict[str, object]:
        return {
            "container": self.video_container.currentText(),
            "codec": self.video_codec.currentText(),
            "quality": self.video_crf.value(),
            "size_preset": self.video_resolution.currentData(),
            "width": self.video_width.value(),
            "height": self.video_height.value(),
            "resize_mode": self.video_resize_mode.currentData(),
            "crop_aspect": self.video_crop_aspect.currentText(),
            "frame_rate": self.video_fps.currentData(),
            "audio": self.video_audio.currentText(),
            "subtitles": self.video_subtitles.currentText(),
            "hardware": self.video_hardware.currentText(),
            "encoding_mode": self.video_encoding_mode.currentText(),
            "target_value": self.video_target_value.value(),
            "naming": self.naming.text(),
        }

    def load_presets(self, selected: str | None = None) -> None:
        try:
            self.presets = self.preset_store.load()
        except ValueError as error:
            self.presets = []
            self.statusBar().showMessage(str(error), 8000)
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem("Custom", None)
        for preset in self.presets:
            if preset.media_kind == self.media_kind:
                self.preset_combo.addItem(preset.name, preset.name)
        index = self.preset_combo.findData(selected) if selected else 0
        self.preset_combo.setCurrentIndex(max(0, index))
        self.preset_combo.blockSignals(False)
        self.delete_preset_action.setEnabled(self.preset_combo.currentData() is not None)

    def preset_selected(self, index: int) -> None:
        name = self.preset_combo.itemData(index)
        self.delete_preset_action.setEnabled(bool(name))
        if not name:
            return
        preset = next((
            item for item in self.presets
            if item.media_kind == self.media_kind and item.name == name
        ), None)
        if preset:
            self.apply_recipe(preset.recipe)

    def apply_recipe(self, recipe: dict[str, object]) -> None:
        if self.media_kind == "video":
            self.apply_video_recipe(recipe)
            return
        self.loading_preset = True
        try:
            if value := recipe.get("format"):
                self.format.setCurrentText(str(value))
            if value := recipe.get("format_mode"):
                self.png_mode.setCurrentText(str(value))
            if "jpeg_background" in recipe:
                self.jpeg_background.setCurrentIndex(int(recipe["jpeg_background"]))
            if "quality" in recipe:
                self.quality.setValue(int(recipe["quality"]))
            if recipe.get("scale_mode") == "exact":
                self.exact_mode.setChecked(True)
            else:
                self.scale_mode.setChecked(True)
            if "scale" in recipe:
                self.scale.setValue(int(recipe["scale"]))
            self.dimension_updating = True
            if "width" in recipe:
                self.width.setValue(int(recipe["width"]))
            if "height" in recipe:
                self.height.setValue(int(recipe["height"]))
            self.dimension_updating = False
            if "preserve_aspect" in recipe:
                self.aspect.setChecked(bool(recipe["preserve_aspect"]))
            if value := recipe.get("resize_policy"):
                index = self.resize_policy.findData(value)
                if index >= 0:
                    self.resize_policy.setCurrentIndex(index)
            if "strip_metadata" in recipe:
                self.strip.setChecked(bool(recipe["strip_metadata"]))
            if "naming" in recipe:
                self.naming.setText(str(recipe["naming"]))
            if value := recipe.get("encoding_mode"):
                self.encoding_mode.setCurrentText(str(value))
            if "target_value" in recipe:
                self.target_value.setValue(int(recipe["target_value"]))
        finally:
            self.loading_preset = False
        self.refresh_ui()
        self.schedule_preview()

    def apply_video_recipe(self, recipe: dict[str, object]) -> None:
        self.loading_preset = True
        try:
            if value := recipe.get("container"):
                self.video_container.setCurrentText(str(value))
            if value := recipe.get("codec"):
                self.video_codec.setCurrentText(str(value))
            if "quality" in recipe:
                self.video_crf.setValue(int(recipe["quality"]))
            if "size_preset" in recipe:
                index = self.video_resolution.findData(recipe["size_preset"])
                if index >= 0:
                    self.video_resolution.setCurrentIndex(index)
            if "width" in recipe:
                self.video_width.setValue(int(recipe["width"]))
            if "height" in recipe:
                self.video_height.setValue(int(recipe["height"]))
            if value := recipe.get("resize_mode"):
                index = self.video_resize_mode.findData(value)
                if index >= 0:
                    self.video_resize_mode.setCurrentIndex(index)
            if value := recipe.get("crop_aspect"):
                self.video_crop_aspect.setCurrentText(str(value))
            if "frame_rate" in recipe:
                index = self.video_fps.findData(recipe["frame_rate"])
                if index >= 0:
                    self.video_fps.setCurrentIndex(index)
            if value := recipe.get("audio"):
                self.video_audio.setCurrentText(str(value))
            if value := recipe.get("subtitles"):
                self.video_subtitles.setCurrentText(str(value))
            if value := recipe.get("hardware"):
                self.video_hardware.setCurrentText(str(value))
            if value := recipe.get("encoding_mode"):
                self.video_encoding_mode.setCurrentText(str(value))
            if "target_value" in recipe:
                self.video_target_value.setValue(int(recipe["target_value"]))
            if "naming" in recipe:
                self.naming.setText(str(recipe["naming"]))
            self.video_recipe_changed()
        finally:
            self.loading_preset = False
        self.refresh_ui()

    def save_preset(self) -> None:
        name, accepted = QInputDialog.getText(self, "Save preset", "Preset name")
        name = name.strip()
        if not accepted or not name:
            return
        try:
            self.presets = self.preset_store.upsert(Preset(
                name, self.current_recipe(), self.media_kind,
            ))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not save preset", str(error))
            return
        self.load_presets(name)
        self.statusBar().showMessage(f"Saved {self.media_kind} preset {name}", 3000)

    def delete_preset(self) -> None:
        name = self.preset_combo.currentData()
        if not name:
            return
        answer = QMessageBox.question(self, "Delete preset?", f"Delete preset “{name}”?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.presets = self.preset_store.delete(name, self.media_kind)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not delete preset", str(error))
            return
        self.load_presets()

    def open_config_folder(self) -> None:
        self.preset_store.path.parent.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.preset_store.path.parent)))

    def mark_recipe_custom(self) -> None:
        if self.loading_preset or self.preset_combo.currentIndex() == 0:
            return
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(0)
        self.preset_combo.blockSignals(False)
        self.delete_preset_action.setEnabled(False)

    def restore_settings(self) -> None:
        size = self.settings.value("windowSize")
        if isinstance(size, QSize) and size.isValid():
            self.resize(size)
        for context, fallback in self.quality_values.items():
            self.quality_values[context] = self.settings.value(f"quality/{context}", fallback, type=int)
        self.format.setCurrentText(self.settings.value("recipe/format", "PNG", type=str))
        self.png_mode.setCurrentText(self.settings.value("recipe/pngMode", "Lossless", type=str))
        context = (
            "png_lossless" if self.png_mode.currentText() == "Lossless" else "png_lossy"
        ) if self.format.currentText() == "PNG" else "lossy"
        self.switch_quality_context(context)
        self.quality.setValue(self.quality_values[self.active_quality_context])
        self.scale.setValue(self.settings.value("recipe/scale", 100, type=int))
        if self.settings.value("recipe/sizeMode", "scale", type=str) == "exact":
            self.exact_mode.setChecked(True)
        self.aspect.setChecked(self.settings.value("recipe/preserveAspect", True, type=bool))
        resize_policy = self.settings.value("recipe/resizePolicy", "fit", type=str)
        index = self.resize_policy.findData(resize_policy)
        if index >= 0:
            self.resize_policy.setCurrentIndex(index)
        self.naming.setText(self.settings.value("recipe/naming", "{name}-processed", type=str))
        self.jpeg_background.setCurrentIndex(self.settings.value("recipe/jpegBackground", 0, type=int))
        self.encoding_mode.setCurrentText(self.settings.value("recipe/encodingMode", "Quality", type=str))
        self.target_value.setValue(self.settings.value("recipe/targetValue", 500, type=int))
        self.wipe_mode.setChecked(self.settings.value("view/comparison", "wipe", type=str) == "wipe")
        self.side_mode.setChecked(not self.wipe_mode.isChecked())
        self.comparison.set_mode("wipe" if self.wipe_mode.isChecked() else "side")
        self.video_container.setCurrentText(self.settings.value("video/container", "MP4", type=str))
        self.video_codec.setCurrentText(self.settings.value("video/codec", "H.264", type=str))
        self.video_crf.setValue(self.settings.value("video/crf", 23, type=int))
        if self.settings.contains("video/sizePreset"):
            video_size_preset = self.settings.value("video/sizePreset", 0)
        else:
            legacy_height = self.settings.value("video/maxHeight", 0, type=int)
            video_size_preset = legacy_height
        index = self.video_resolution.findData(video_size_preset)
        self.video_resolution.setCurrentIndex(max(0, index))
        self.video_width.setValue(self.settings.value("video/width", 1920, type=int))
        self.video_height.setValue(self.settings.value("video/height", 1080, type=int))
        resize_mode = self.settings.value("video/resizeMode", "fit", type=str)
        index = self.video_resize_mode.findData(resize_mode)
        self.video_resize_mode.setCurrentIndex(max(0, index))
        self.video_crop_aspect.setCurrentText(
            self.settings.value("video/cropAspect", "Original", type=str)
        )
        self.video_encoding_mode.setCurrentText(
            self.settings.value("video/encodingMode", "Quality", type=str)
        )
        self.video_target_value.setValue(
            self.settings.value("video/targetValue", 25, type=int)
        )
        video_fps = self.settings.value("video/frameRate", 0, type=int)
        index = self.video_fps.findData(video_fps)
        self.video_fps.setCurrentIndex(max(0, index))
        self.video_audio.setCurrentText(self.settings.value("video/audio", "AAC", type=str))
        self.video_subtitles.setCurrentText(
            self.settings.value("video/subtitles", "Remove", type=str)
        )
        self.video_hardware.setCurrentText(
            self.settings.value("video/hardware", AUTOMATIC, type=str)
        )
        self.refresh_hardware_options()
        self.video_preview.volume.setValue(self.settings.value("video/volume", 70, type=int))
        self.video_preview.mute.setChecked(self.settings.value("video/muted", False, type=bool))
        saved_output = self.settings.value("outputDirectory", "", type=str)
        self.last_output_directory = Path(saved_output).expanduser() if saved_output else None

    def save_settings(self) -> None:
        self.settings.setValue("windowSize", self.size())
        for context, value in self.quality_values.items():
            self.settings.setValue(f"quality/{context}", value)
        self.settings.setValue("recipe/format", self.format.currentText())
        self.settings.setValue("recipe/pngMode", self.png_mode.currentText())
        self.settings.setValue("recipe/scale", self.scale.value())
        self.settings.setValue("recipe/sizeMode", "scale" if self.scale_mode.isChecked() else "exact")
        self.settings.setValue("recipe/preserveAspect", self.aspect.isChecked())
        self.settings.setValue("recipe/resizePolicy", self.resize_policy.currentData())
        self.settings.setValue("recipe/naming", self.naming.text())
        self.settings.setValue("recipe/jpegBackground", self.jpeg_background.currentIndex())
        self.settings.setValue("recipe/encodingMode", self.encoding_mode.currentText())
        self.settings.setValue("recipe/targetValue", self.target_value.value())
        self.settings.setValue("view/comparison", self.comparison.mode)
        self.settings.setValue("video/container", self.video_container.currentText())
        self.settings.setValue("video/codec", self.video_codec.currentText())
        self.settings.setValue("video/crf", self.video_crf.value())
        self.settings.setValue("video/sizePreset", self.video_resolution.currentData())
        self.settings.setValue("video/width", self.video_width.value())
        self.settings.setValue("video/height", self.video_height.value())
        self.settings.setValue("video/resizeMode", self.video_resize_mode.currentData())
        self.settings.setValue("video/cropAspect", self.video_crop_aspect.currentText())
        self.settings.setValue("video/encodingMode", self.video_encoding_mode.currentText())
        self.settings.setValue("video/targetValue", self.video_target_value.value())
        self.settings.setValue("video/frameRate", self.video_fps.currentData())
        self.settings.setValue("video/audio", self.video_audio.currentText())
        self.settings.setValue("video/subtitles", self.video_subtitles.currentText())
        self.settings.setValue("video/hardware", self.video_hardware.currentText())
        self.settings.setValue("video/volume", self.video_preview.volume.value())
        self.settings.setValue("video/muted", self.video_preview.mute.isChecked())
        if self.output.text().strip():
            output_path = Path(self.output.text()).expanduser()
            output_directory = output_path if len(self.sources) > 1 else output_path.parent
            self.settings.setValue("outputDirectory", str(output_directory))
        self.settings.sync()

    def choose_sources(self, _checked: bool = False, append: bool = False) -> None:
        media_filter = (
            VIDEO_FILTER if append and self.sources and self.media_kind == "video" else
            IMAGE_FILTER if append and self.sources and self.media_kind == "image" else
            MEDIA_FILTER
        )
        title = (
            "Add videos" if media_filter == VIDEO_FILTER else
            "Add images" if media_filter == IMAGE_FILTER else
            "Open media"
        )
        filenames, _ = QFileDialog.getOpenFileNames(self, title, str(Path.home()), media_filter)
        if filenames:
            self.load_sources([Path(filename) for filename in filenames], append=append)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if not self.processing_active and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        if self.processing_active:
            return
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.load_sources(paths, append=bool(self.sources))
            event.acceptProposedAction()

    def load_display_pixmap(self, path: Path, full_size: bool = False) -> tuple[QPixmap, bool]:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if not full_size and max(size.width(), size.height()) > 2000:
            factor = 2000 / max(size.width(), size.height())
            reader.setScaledSize(QSize(max(1, round(size.width() * factor)), max(1, round(size.height() * factor))))
        image = reader.read()
        return QPixmap.fromImage(image), image.hasAlphaChannel()

    def rebuild_filmstrip(self) -> None:
        selected = self.source
        self.filmstrip.blockSignals(True)
        self.filmstrip.clear()
        for path in self.sources:
            self.filmstrip.add_path(
                path, self.source_status.get(path, ""), bool(self.image_overrides.get(path)),
                self.video_thumbnails.get(path),
            )
        self.filmstrip.add_plus_tile("videos" if self.media_kind == "video" else "images")
        self.filmstrip.setVisible(bool(self.sources))
        if selected in self.sources:
            self.filmstrip.setCurrentRow(self.sources.index(selected))
        elif self.sources:
            self.filmstrip.setCurrentRow(0)
        self.filmstrip.blockSignals(False)

    def filmstrip_selected(self, row: int) -> None:
        if row == len(self.sources):
            self.choose_sources(append=True)
            self.filmstrip.blockSignals(True)
            self.filmstrip.setCurrentRow(self.source_index)
            self.filmstrip.blockSignals(False)
            return
        if 0 <= row < len(self.sources) and row != self.source_index:
            self.show_source(row)

    def sync_source_order(self) -> None:
        selected = self.source
        reordered = [
            Path(value) for row in range(self.filmstrip.count())
            if (value := self.filmstrip.item(row).data(Qt.ItemDataRole.UserRole))
        ]
        self.batch.reorder(reordered)
        if selected in self.sources:
            self.source_index = self.sources.index(selected)
        self.rebuild_filmstrip()
        self.refresh_ui()

    def remove_source(self, row: int) -> None:
        if self.processing_active or not 0 <= row < len(self.sources):
            return
        self.batch.remove(row)
        if not self.sources:
            self.clear_sources()
            return
        self.source_index = min(row, len(self.sources) - 1)
        self.rebuild_filmstrip()
        self.show_source(self.source_index)

    def remove_selected_source(self) -> None:
        if self.sources:
            self.remove_source(self.filmstrip.currentRow() if self.filmstrip.currentRow() >= 0 else self.source_index)

    def show_filmstrip_context_menu(self, position) -> None:
        if self.processing_active or not self.sources:
            return
        item = self.filmstrip.itemAt(position)
        clicked_media = bool(item and item.data(Qt.ItemDataRole.UserRole))
        if clicked_media:
            self.filmstrip.setCurrentItem(item)
        selected_row = self.filmstrip.currentRow()
        can_remove = (
            clicked_media or item is None
        ) and 0 <= selected_row < len(self.sources)

        self.remove_selected_action.setEnabled(can_remove)
        self.clear_all_action.setEnabled(bool(self.sources))
        self.filmstrip_context_menu.exec(
            self.filmstrip.viewport().mapToGlobal(position)
        )

    def confirm_clear_sources(self) -> None:
        if self.processing_active or not self.sources:
            return
        count = len(self.sources)
        noun = "video" if self.media_kind == "video" else "image"
        if count > 1 or self.batch.results:
            answer = QMessageBox.question(
                self,
                f"Clear {count} {noun}s?",
                f"Remove all {count} {noun}s from this queue?\n\n"
                "The original files will not be deleted.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.clear_sources()
        self.statusBar().showMessage(f"Cleared {noun} queue", 3000)

    def navigate_sources(self, delta: int) -> None:
        if self.sources and not self.processing_active:
            self.show_source((self.source_index + delta) % len(self.sources))

    def set_source_status(self, path: Path, status: str) -> None:
        self.batch.set_status(path, status)
        if path in self.sources:
            item = self.filmstrip.item(self.sources.index(path))
            if item:
                item.setData(Qt.ItemDataRole.UserRole + 1, status)
                self.filmstrip.viewport().update()

    def set_compare_mode(self, mode: str) -> None:
        self.comparison.set_mode(mode)

    def set_zoom_mode(self, actual_pixels: bool) -> None:
        if self.source and actual_pixels:
            pixmap, _alpha = self.load_display_pixmap(self.source, full_size=True)
            self.comparison.set_images(before=pixmap)
        elif self.source:
            pixmap, _alpha = self.load_display_pixmap(self.source)
            self.comparison.set_images(before=pixmap)
        self.comparison.set_zoom(actual_pixels)

    def zoom_changed(self, zoom: float) -> None:
        arbitrary = zoom not in (0, 1)
        self.zoom_readout.setText(f"{round(zoom * 100)}%" if arbitrary else "")
        self.zoom_readout.setVisible(self.media_kind == "image" and arbitrary)
        if arbitrary:
            self.fit_zoom.setChecked(False)
            self.actual_zoom.setChecked(False)

    def scrub_started(self) -> None:
        self.scrubbing = True
        self.preview_runner.pause()

    def scrub_finished(self) -> None:
        self.scrubbing = False
        self.schedule_preview()

    def load_sources(self, paths: list[Path], append: bool = False) -> None:
        valid: list[Path] = []
        videos: list[Path] = []
        animated: list[str] = []
        for path in paths:
            path = Path(path)
            if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES:
                videos.append(path)
                continue
            reader = QImageReader(str(path))
            if path.is_file() and reader.canRead() and reader.imageCount() > 1:
                animated.append(path.name)
            elif path.is_file() and reader.canRead():
                valid.append(path)
        if videos and valid:
            QMessageBox.warning(
                self, "Choose one media type",
                "Mixed image and video batches are not supported.",
            )
            return
        if videos:
            if not self.ffmpeg or not self.ffprobe:
                QMessageBox.warning(self, "FFmpeg required", "Video work requires both ffmpeg and ffprobe.")
                return
            if append and self.sources and self.media_kind != "video":
                QMessageBox.warning(self, "Choose one media type", "Finish or clear the image batch before adding videos.")
                return
            self.load_video_sources(videos, append)
            return
        if not valid:
            message = "Animated images are not supported yet." if animated else "None of the selected files could be read as images."
            QMessageBox.warning(self, "Unsupported images", message)
            return
        if animated:
            self.statusBar().showMessage(f"Skipped {len(animated)} animated image(s)", 5000)
        if append and self.sources and self.media_kind != "image":
            QMessageBox.warning(self, "Choose one media type", "Finish or clear the video batch before adding images.")
            return
        self.set_media_kind("image")
        previous_count = len(self.sources)
        if append:
            self.batch.append(valid)
        else:
            self.batch.replace(valid)
            self.source_index = 0
        self.rebuild_filmstrip()
        self.show_source(self.source_index, reset_recipe=not append and not self.has_saved_recipe)
        if not append and self.source:
            if len(self.sources) == 1:
                suggested = suggested_output(self.source, self.format.currentText())
                if self.last_output_directory:
                    suggested = self.last_output_directory / suggested.name
                self.output.setText(str(suggested))
            else:
                self.output.setText(str(self.last_output_directory or self.source.parent / "Processed"))
        if append and previous_count <= 1 < len(self.sources) and self.source:
            self.output.setText(str(self.last_output_directory or self.source.parent / "Processed"))
            self.refresh_ui()

    def load_video_sources(self, paths: list[Path], append: bool = False) -> None:
        previous_count = len(self.sources)
        self.set_media_kind("video")
        if append:
            self.batch.append(paths)
        else:
            self.batch.replace(paths)
            self.source_index = 0
            self.source = None
            self.video_trim = (0, 0, False)
        self.rebuild_filmstrip()
        self.queue_video_thumbnails(paths)
        self.show_video_source(self.source_index)
        if not append and self.source:
            if len(self.sources) == 1:
                directory = self.last_output_directory or self.source.parent
                suffix = CONTAINER_SUFFIXES[self.video_container.currentText()]
                self.output.setText(str(directory / f"{self.source.stem}-processed{suffix}"))
            else:
                self.output.setText(str(self.last_output_directory or self.source.parent / "Processed"))
        elif append and previous_count <= 1 < len(self.sources) and self.source:
            self.output.setText(str(self.last_output_directory or self.source.parent / "Processed"))
        self.refresh_ui()

    def set_media_kind(self, kind: str) -> None:
        changed = self.media_kind != kind
        self.media_kind = kind
        video = kind == "video"
        if not video:
            self.video_preview.pause()
        self.comparison.setVisible(not video)
        self.video_preview.setVisible(video)
        self.controls_panel.setVisible(not video)
        self.video_controls_panel.setVisible(video)
        self.advanced_toggle.setVisible(not video)
        self.advanced.setVisible(not video and self.advanced_toggle.isChecked())
        for widget in (
            self.compare_label, self.wipe_mode, self.side_mode, self.zoom_label,
            self.fit_zoom, self.actual_zoom,
        ):
            widget.setVisible(not video)
        self.zoom_readout.setVisible(not video and bool(self.zoom_readout.text()))
        for widget in (self.preset_label, self.preset_combo, self.preset_menu_button):
            widget.show()
        if changed:
            self.load_presets()

    def video_thumbnail_ready(self, source: str, pixmap: QPixmap) -> None:
        path = Path(source)
        if path not in self.sources or pixmap.isNull():
            return
        self.video_thumbnails[path] = pixmap
        self.filmstrip.update_thumbnail(path, pixmap)

    def queue_video_thumbnails(self, paths: list[Path]) -> None:
        for path in paths:
            if (
                path not in self.video_thumbnails
                and path != self.video_thumbnail_source
                and path not in self.video_thumbnail_queue
            ):
                self.video_thumbnail_queue.append(path)
        self.start_next_video_thumbnail()

    def start_next_video_thumbnail(self) -> None:
        if (
            not self.ffmpeg
            or self.video_thumbnail_process.state() != QProcess.ProcessState.NotRunning
            or not self.video_thumbnail_queue
        ):
            return
        self.video_thumbnail_source = self.video_thumbnail_queue.pop(0)
        self.video_thumbnail_process.start(self.ffmpeg, [
            "-hide_banner", "-loglevel", "error", "-ss", "0",
            "-i", str(self.video_thumbnail_source), "-frames:v", "1", "-an",
            "-vf", "scale=176:116:force_original_aspect_ratio=decrease",
            "-f", "image2pipe", "-vcodec", "png", "pipe:1",
        ])

    def video_thumbnail_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        path = self.video_thumbnail_source
        data = bytes(self.video_thumbnail_process.readAllStandardOutput())
        self.video_thumbnail_source = None
        pixmap = QPixmap()
        if path and exit_code == 0 and pixmap.loadFromData(data):
            self.video_thumbnails[path] = pixmap
            self.filmstrip.update_thumbnail(path, pixmap)
        self.start_next_video_thumbnail()

    def show_video_source(self, index: int) -> None:
        if not self.sources:
            return
        self.source_index = index % len(self.sources)
        path = self.sources[self.source_index]
        try:
            info = self.video_info.get(path) or probe_video(path, self.ffprobe or "ffprobe")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            QMessageBox.warning(self, "Could not inspect video", str(error))
            return
        self.video_info[path] = info
        self.source = path
        self.source_size = QSize(info.width, info.height)
        self.source_format = info.video_codec.upper()
        self.source_has_alpha = False
        duration_minutes, duration_seconds = divmod(info.duration, 60)
        audio = f"{info.audio_codec.upper()} · {info.audio_channels} ch" if info.audio_codec else "No audio"
        subtitle = f" · {info.subtitle_streams} subtitle stream(s)" if info.subtitle_streams else ""
        details = (
            f"{info.container}\n"
            f"{info.video_codec.upper()} · {info.width} × {info.height} · {info.fps:.2f} fps · "
            f"{int(duration_minutes):02d}:{duration_seconds:05.2f}\n"
            f"{audio}{subtitle} · {human_size(info.size_bytes)}"
        )
        self.video_preview.set_source(path, path.name, details, self.video_trim)
        self.preview_info.setText(
            f"{path.name} · {info.width} × {info.height} · {info.fps:.2f} fps · {human_size(info.size_bytes)}"
        )
        self.filmstrip.blockSignals(True)
        self.filmstrip.setCurrentRow(self.source_index)
        self.filmstrip.scrollToItem(self.filmstrip.currentItem())
        self.filmstrip.blockSignals(False)
        self.refresh_container_compatibility()
        self.refresh_ui()
        self.statusBar().showMessage(f"Inspected {path.name}", 3000)

    def clear_sources(self) -> None:
        self.preview_runner.reset()
        self.video_thumbnail_queue.clear()
        if self.video_thumbnail_process.state() != QProcess.ProcessState.NotRunning:
            self.video_thumbnail_process.kill()
            self.video_thumbnail_process.waitForFinished(500)
        self.video_thumbnail_source = None
        self.batch.clear()
        self.video_info.clear()
        self.video_trim = (0, 0, False)
        self.source = None
        self.source_size = QSize()
        self.source_format = ""
        self.source_index = 0
        self.filmstrip.clear()
        self.filmstrip.hide()
        self.comparison.clear()
        self.video_preview.clear()
        self.set_media_kind("image")
        self.preview_info.setStyleSheet("color: #95a2b3;")
        self.preview_info.setText("Drop images anywhere to begin")
        self.output.clear()
        self.estimate.setText("Preview size —")
        self.refresh_ui()

    def show_source(self, index: int, reset_recipe: bool = False) -> None:
        if not self.sources:
            return
        if self.media_kind == "video":
            self.show_video_source(index)
            return
        self.source_index = index % len(self.sources)
        path = self.sources[self.source_index]
        reader = QImageReader(str(path))
        if not reader.canRead():
            QMessageBox.warning(self, "Unsupported image", f"Could not read:\n{path}")
            return
        self.source = path
        self.source_size = reader.size()
        self.dimension_updating = True
        if reset_recipe:
            self.scale.setValue(100)
        if self.scale_mode.isChecked() or reset_recipe:
            factor = self.scale.value() / 100
            self.width.setValue(max(1, round(self.source_size.width() * factor)))
            self.height.setValue(max(1, round(self.source_size.height() * factor)))
        self.dimension_updating = False
        detected = reader.format().data().decode(errors="replace").upper()
        if detected == "JPG":
            detected = "JPEG"
        self.source_format = detected
        if reset_recipe:
            format_index = self.format.findText(detected)
            self.format.setCurrentIndex(format_index if format_index >= 0 else 0)
            self.format_changed(self.format.currentText())
            if len(self.sources) == 1:
                self.output.setText(str(suggested_output(path, self.format.currentText())))
            else:
                self.output.setText(str(path.parent / "Processed"))
        details = f"{detected} · {self.source_size.width()} × {self.source_size.height()} · {human_size(path.stat().st_size)}"
        pixmap, self.source_has_alpha = self.load_display_pixmap(
            path, full_size=self.actual_zoom.isChecked(),
        )
        self.comparison.set_images(before=pixmap, after=QPixmap())
        self.preview_info.setStyleSheet("color: #95a2b3;")
        self.preview_info.setText(f"{path.name} · {details} → rendering preview…")
        self.filmstrip.blockSignals(True)
        self.filmstrip.setCurrentRow(self.source_index)
        self.filmstrip.scrollToItem(self.filmstrip.currentItem())
        self.filmstrip.blockSignals(False)
        self.refresh_ui()
        self.schedule_preview()
        self.statusBar().showMessage(f"Previewing {path.name}", 3000)

    def mode_changed(self) -> None:
        self.mark_recipe_custom()
        if self.scale_mode.isChecked():
            self.scale_changed(self.scale.value())
        self.refresh_ui()
        self.schedule_preview()

    def scale_changed(self, value: int) -> None:
        self.mark_recipe_custom()
        self.scale_value.setText(f"{value}%")
        if self.source and self.scale_mode.isChecked():
            self.dimension_updating = True
            self.width.setValue(max(1, round(self.source_size.width() * value / 100)))
            self.height.setValue(max(1, round(self.source_size.height() * value / 100)))
            self.dimension_updating = False
        self.refresh_ui()
        self.schedule_preview()

    def set_scale(self, value: int) -> None:
        self.scale_mode.setChecked(True)
        self.scale.setValue(value)
        self.scale_changed(value)

    def set_web_preset(self) -> None:
        if not self.source:
            return
        self.exact_mode.setChecked(True)
        self.dimension_updating = True
        width = min(1920, self.source_size.width())
        self.width.setValue(width)
        self.height.setValue(max(1, round(width * self.source_size.height() / self.source_size.width())))
        self.dimension_updating = False
        self.refresh_ui()
        self.schedule_preview()

    def width_changed(self, value: int) -> None:
        if self.dimension_updating:
            return
        self.mark_recipe_custom()
        if self.aspect.isChecked() and self.source_size.width() > 0:
            self.dimension_updating = True
            self.height.setValue(max(1, round(value * self.source_size.height() / self.source_size.width())))
            self.dimension_updating = False
        self.refresh_ui()
        self.schedule_preview()

    def height_changed(self, value: int) -> None:
        if self.dimension_updating:
            return
        self.mark_recipe_custom()
        if self.aspect.isChecked() and self.source_size.height() > 0:
            self.dimension_updating = True
            self.width.setValue(max(1, round(value * self.source_size.width() / self.source_size.height())))
            self.dimension_updating = False
        self.refresh_ui()
        self.schedule_preview()

    def aspect_changed(self, linked: bool) -> None:
        self.mark_recipe_custom()
        self.aspect.setText("🔗" if linked else "⛓")
        self.aspect.setToolTip("Width and height are linked" if linked else "Width and height are independent")
        self.update_command()
        self.schedule_preview()

    def reset_dimensions(self) -> None:
        if not self.source:
            return
        self.scale_mode.setChecked(True)
        self.scale.setValue(100)
        self.scale_changed(100)

    def quality_changed(self, value: int) -> None:
        self.mark_recipe_custom()
        self.quality_values[self.active_quality_context] = value
        self.quality_value.setText(str(value))
        self.update_command()
        self.schedule_preview()

    def switch_quality_context(self, context: str) -> None:
        if context == self.active_quality_context:
            return
        self.active_quality_context = context
        self.quality.setValue(self.quality_values[context])

    def png_mode_changed(self) -> None:
        self.mark_recipe_custom()
        lossy = self.png_mode.currentText() == "Smaller file"
        self.switch_quality_context("png_lossy" if lossy else "png_lossless")
        self.quality_label.setText("Visual quality" if lossy else "Compression effort")
        self.quality.setToolTip(
            "Higher preserves more colors; lower can substantially reduce file size"
            if lossy else "Higher spends more time on lossless compression; pixels are unchanged"
        )
        if lossy and not self.pngquant:
            self.statusBar().showMessage("pngquant is required for Smaller file mode", 5000)
        self.refresh_ui()
        self.schedule_preview()

    def jpeg_background_changed(self) -> None:
        self.mark_recipe_custom()
        self.update_command()
        self.schedule_preview()

    def resize_policy_changed(self) -> None:
        self.mark_recipe_custom()
        self.refresh_ui()
        self.schedule_preview()

    def format_changed(self, output_format: str) -> None:
        self.mark_recipe_custom()
        self.png_mode.setVisible(output_format == "PNG")
        self.jpeg_background.setVisible(output_format == "JPEG")
        if output_format == "PNG":
            self.png_mode_changed()
        else:
            self.switch_quality_context("lossy")
            self.quality_label.setText("Quality")
            self.quality.setToolTip("Higher preserves more detail and usually creates a larger file")
        if output_format == "JPEG" and self.source_has_alpha:
            self.statusBar().showMessage("JPEG cannot preserve transparency; a background will be applied", 5000)
        if self.source and len(self.sources) <= 1 and self.output.text():
            self.output.setText(str(Path(self.output.text()).with_suffix(FORMAT_SUFFIX[output_format])))
        self.update_command()
        self.schedule_preview()

    def target_mode_changed(self, mode: str) -> None:
        self.mark_recipe_custom()
        reduction = mode == "Target reduction"
        self.target_value.setRange(1, 95 if reduction else 100000)
        self.target_value.setSuffix(" %" if reduction else " KiB")
        if reduction and self.target_value.value() > 95:
            self.target_value.setValue(50)
        elif mode == "Target size" and self.target_value.value() <= 95:
            self.target_value.setValue(500)
        self.target_value.setVisible(mode != "Quality")
        self.refresh_ui()
        self.schedule_preview()

    def target_value_changed(self) -> None:
        self.mark_recipe_custom()
        self.update_command()
        if self.encoding_mode.currentText() != "Quality":
            self.comparison.set_summary("Target calculated when saving · slower", "warning")

    def advanced_changed(self, checked: bool) -> None:
        self.mark_recipe_custom()
        self.settings.setValue("stripMetadata", checked)
        self.update_command()
        self.schedule_preview()

    def toggle_advanced(self, visible: bool) -> None:
        self.advanced.setVisible(visible)
        self.advanced_toggle.setText("Advanced  ▾" if visible else "Advanced  ▸")

    def copy_command(self) -> None:
        QApplication.clipboard().setText(self.command.toPlainText())
        self.statusBar().showMessage("Command copied", 2000)

    def batch_naming_changed(self) -> None:
        self.mark_recipe_custom()
        try:
            if self.source and len(self.sources) > 1:
                if self.media_kind == "video":
                    video_output_path(
                        self.source, Path(self.output.text()).expanduser(),
                        self.video_container.currentText(), self.naming.text(), self.source_index + 1,
                    )
                else:
                    batch_output_path(
                        self.source, Path(self.output.text()).expanduser(),
                        self.format.currentText(), self.naming.text(), self.source_index + 1,
                    )
            self.naming.setStyleSheet("")
            self.update_command()
        except ValueError as error:
            self.naming.setStyleSheet("border-color: #ef6461;")
            self.statusBar().showMessage(str(error), 4000)

    def video_container_changed(self, container: str) -> None:
        if self.media_kind == "video" and self.source and len(self.sources) == 1 and self.output.text():
            self.output.setText(str(
                Path(self.output.text()).with_suffix(CONTAINER_SUFFIXES[container])
            ))
        self.video_recipe_changed()

    def video_size_changed(self, *_args) -> None:
        custom = self.video_resolution.currentData() == "custom"
        if custom and self.source_size.width() > 0 and self.source_size.height() > 0:
            for control, value in (
                (self.video_width, self.source_size.width()),
                (self.video_height, self.source_size.height()),
            ):
                control.blockSignals(True)
                control.setValue(max(2, value - value % 2))
                control.blockSignals(False)
        self.video_custom_size.setVisible(custom)
        self.video_recipe_changed()

    def video_dimension_changed(self, value: int) -> None:
        control = self.sender()
        if value % 2 and control in (self.video_width, self.video_height):
            control.blockSignals(True)
            control.setValue(value + 1)
            control.blockSignals(False)
        self.video_recipe_changed()

    def video_target_mode_changed(self, mode: str) -> None:
        target_active = mode != "Quality"
        if target_active and self.video_codec.currentText() == "Copy":
            self.video_codec.setCurrentText("H.264")
        reduction = mode == "Target reduction"
        self.video_target_value.blockSignals(True)
        self.video_target_value.setRange(1, 95 if reduction else 100000)
        self.video_target_value.setSuffix(" %" if reduction else " MiB")
        if reduction and self.video_target_value.value() > 95:
            self.video_target_value.setValue(50)
        elif mode == "Target size" and self.video_target_value.value() <= 95:
            self.video_target_value.setValue(25)
        self.video_target_value.blockSignals(False)
        self.video_quality_label.setVisible(not target_active)
        self.video_crf.setVisible(not target_active)
        self.video_crf_value.setVisible(not target_active)
        self.video_target_value.setVisible(target_active)
        self.video_target_hint.setVisible(target_active)
        self.video_recipe_changed()

    def video_recipe_changed(self, *_args) -> None:
        self.mark_recipe_custom()
        copy_video = self.video_codec.currentText() == "Copy"
        if copy_video:
            self.video_resolution.blockSignals(True)
            self.video_fps.blockSignals(True)
            self.video_crop_aspect.blockSignals(True)
            self.video_resolution.setCurrentIndex(0)
            self.video_fps.setCurrentIndex(0)
            self.video_crop_aspect.setCurrentText("Original")
            self.video_encoding_mode.blockSignals(True)
            self.video_encoding_mode.setCurrentText("Quality")
            self.video_encoding_mode.blockSignals(False)
            self.video_resolution.blockSignals(False)
            self.video_fps.blockSignals(False)
            self.video_crop_aspect.blockSignals(False)
            self.video_quality_label.show()
            self.video_crf.show()
            self.video_crf_value.show()
            self.video_target_value.hide()
            self.video_target_hint.hide()
        self.video_crf_value.setText(str(self.video_crf.value()))
        self.video_crf.setEnabled(not copy_video)
        self.video_crf_value.setEnabled(not copy_video)
        self.video_resolution.setEnabled(not copy_video)
        custom_size = self.video_resolution.currentData() == "custom"
        self.video_custom_size.setVisible(custom_size)
        self.video_custom_size.setEnabled(not copy_video)
        self.video_crop_aspect.setEnabled(not copy_video)
        self.video_fps.setEnabled(not copy_video)
        self.refresh_container_compatibility()
        self.refresh_hardware_options()
        self.update_video_command()
        if self.media_kind == "video":
            self.refresh_ui()

    def refresh_container_compatibility(self) -> None:
        if not hasattr(self, "video_compatibility"):
            return
        container = self.video_container.currentText()
        allowed_video = CONTAINER_VIDEO_CODECS[container]
        allowed_audio = CONTAINER_AUDIO_MODES[container]
        for combo, allowed in (
            (self.video_codec, allowed_video),
            (self.video_audio, allowed_audio),
        ):
            model = combo.model()
            for index in range(combo.count()):
                item = model.item(index) if hasattr(model, "item") else None
                if item:
                    item.setEnabled(combo.itemText(index) in allowed)
        if self.video_codec.currentText() not in allowed_video:
            replacement = "VP9" if container == "WebM" else "H.264"
            self.video_codec.blockSignals(True)
            self.video_codec.setCurrentText(replacement)
            self.video_codec.blockSignals(False)
        if self.video_audio.currentText() not in allowed_audio:
            replacement = "Opus" if container == "WebM" else "AAC"
            self.video_audio.blockSignals(True)
            self.video_audio.setCurrentText(replacement)
            self.video_audio.blockSignals(False)

        info = self.video_info.get(self.source) if self.source else None
        has_subtitles = bool(info and info.subtitle_streams)
        self.video_subtitles.setEnabled(has_subtitles)
        if info and not has_subtitles and self.video_subtitles.currentText() != "Remove":
            self.video_subtitles.blockSignals(True)
            self.video_subtitles.setCurrentText("Remove")
            self.video_subtitles.blockSignals(False)
        check_job = VideoJob(
            Path("source"), Path("output"), container=container,
            video_codec=self.video_codec.currentText(),
            audio_mode=self.video_audio.currentText(),
            subtitle_mode=self.video_subtitles.currentText(),
        )
        issues = compatibility_issues(check_job, info)
        if issues:
            self.video_compatibility.setText(" · ".join(issues))
            self.video_compatibility.setStyleSheet("color: #f0b35b;")
        elif info and not has_subtitles:
            self.video_compatibility.setText("Compatible · no subtitle streams")
            self.video_compatibility.setStyleSheet("color: #95a2b3;")
        else:
            self.video_compatibility.setText("Compatible settings")
            self.video_compatibility.setStyleSheet("color: #6ee7b7;")

    def refresh_hardware_options(self) -> None:
        if not hasattr(self, "video_hardware"):
            return
        capabilities = getattr(
            self, "hardware_capabilities",
            capabilities_from(frozenset(), [], False),
        )
        codec = self.video_codec.currentText()
        model = self.video_hardware.model()
        for index, label in enumerate(BACKEND_LABELS):
            item = model.item(index) if hasattr(model, "item") else None
            enabled = label == AUTOMATIC or capabilities.supports(label, codec)
            if item:
                item.setEnabled(enabled)
        selection = self.video_hardware.currentText()
        if selection != AUTOMATIC and not capabilities.supports(selection, codec):
            self.video_hardware.blockSignals(True)
            self.video_hardware.setCurrentText(AUTOMATIC)
            self.video_hardware.blockSignals(False)
            selection = AUTOMATIC
        self.video_hardware.setEnabled(codec != "Copy")
        try:
            resolved = resolve_backend(capabilities, selection, codec)
            self.video_hardware_effective.setText(f"→ {resolved.label}")
            accelerated = resolved.label != CPU
            quality_kind = (
                "CQ" if resolved.encoder.endswith("_nvenc") else
                "QP" if resolved.encoder.endswith("_vaapi") else
                "global" if resolved.encoder.endswith("_qsv") else "CRF"
            )
            if self.video_encoding_mode.currentText() == "Quality":
                self.video_quality_label.setText(f"Quality ({quality_kind})")
            self.video_hardware.setToolTip(
                f"Using {resolved.encoder}. "
                + (
                    "GPU encoding is faster but may produce larger files than CPU encoding at similar quality."
                    if accelerated else "CPU encoding usually gives the best compression efficiency."
                )
            )
        except ValueError:
            self.video_hardware_effective.setText("Unavailable")
            self.video_quality_label.setText("Quality")
            self.video_hardware.setToolTip("No compatible encoder is available for this codec")

    def hardware_selection_changed(self, *_args) -> None:
        self.mark_recipe_custom()
        self.refresh_hardware_options()
        self.update_video_command()
        if self.media_kind == "video":
            self.refresh_ui()

    def video_trim_changed(self, start_ms: int, end_ms: int, enabled: bool) -> None:
        self.video_trim = (start_ms, end_ms, enabled)
        if enabled and self.video_codec.currentText() == "Copy":
            self.statusBar().showMessage(
                "Stream-copy trimming is limited to keyframes; choose a codec for frame-accurate output",
                7000,
            )
        self.update_video_command()

    def make_video_job(self, source: Path, destination: Path | str) -> VideoJob:
        trim_start, trim_end, trim_enabled = self.video_trim
        info = self.video_info.get(source)
        if not info:
            info = probe_video(source, self.ffprobe or "ffprobe")
            self.video_info[source] = info
        source_duration = max(1, round(info.duration * 1000))
        if trim_enabled:
            trim_end = min(trim_end, source_duration)
            if trim_start >= trim_end:
                raise ValueError(f"Trim range does not overlap {source.name}")
            expected_duration = trim_end - trim_start
        else:
            trim_start, trim_end = 0, 0
            expected_duration = source_duration
        resolved = resolve_backend(
            self.hardware_capabilities,
            self.video_hardware.currentText(),
            self.video_codec.currentText(),
        )
        fallback_encoder = None
        if self.video_hardware.currentText() == AUTOMATIC and resolved.label != CPU:
            cpu = self.hardware_capabilities.backends.get(CPU)
            if cpu:
                fallback_encoder = cpu.encoders.get(self.video_codec.currentText())
        proportional_source_bytes = round(
            source.stat().st_size * expected_duration / source_duration
        )
        target_bytes = video_target_size_bytes(
            proportional_source_bytes,
            self.video_encoding_mode.currentText(),
            self.video_target_value.value(),
        )
        if not info.audio_codec or self.video_audio.currentText() == "Remove":
            audio_bitrate = 0
        elif self.video_audio.currentText() == "AAC":
            audio_bitrate = 192
        elif self.video_audio.currentText() == "Opus":
            audio_bitrate = 160
        else:
            audio_bitrate = info.audio_bitrate_kbps or 192
        video_bitrate = (
            target_video_bitrate_kbps(target_bytes, expected_duration, audio_bitrate)
            if target_bytes else 0
        )
        job = VideoJob(
            source=source,
            destination=destination,
            container=self.video_container.currentText(),
            video_codec=self.video_codec.currentText(),
            crf=self.video_crf.value(),
            max_height=(
                int(self.video_resolution.currentData())
                if str(self.video_resolution.currentData()).isdigit() else 0
            ),
            width=self.video_width.value() if self.video_resolution.currentData() == "custom" else 0,
            height=self.video_height.value() if self.video_resolution.currentData() == "custom" else 0,
            resize_mode=str(self.video_resize_mode.currentData()),
            crop_aspect=self.video_crop_aspect.currentText(),
            frame_rate=int(self.video_fps.currentData() or 0),
            audio_mode=self.video_audio.currentText(),
            trim_start_ms=trim_start,
            trim_end_ms=trim_end,
            expected_duration_ms=expected_duration,
            hardware_backend=resolved.label,
            encoder=resolved.encoder,
            hardware_device=resolved.device,
            fallback_encoder=fallback_encoder,
            target_bytes=target_bytes,
            video_bitrate_kbps=video_bitrate,
            subtitle_mode=self.video_subtitles.currentText(),
        )
        issues = compatibility_issues(job, info)
        if issues:
            raise ValueError("; ".join(issues))
        return job

    def current_video_job(self) -> VideoJob | None:
        if not self.source or not self.output.text().strip():
            return None
        if len(self.sources) > 1:
            try:
                destination = video_output_path(
                    self.source, Path(self.output.text()).expanduser(),
                    self.video_container.currentText(), self.naming.text(), self.source_index + 1,
                )
            except ValueError:
                return None
        else:
            destination = Path(self.output.text()).expanduser().with_suffix(
                CONTAINER_SUFFIXES[self.video_container.currentText()]
            )
        return self.make_video_job(self.source, destination)

    def update_video_command(self) -> None:
        if self.media_kind != "video":
            return
        try:
            job = self.current_video_job()
            if not job:
                self.video_command.clear()
                return
            self.video_command.setPlainText(shlex.join(["ffmpeg", *build_ffmpeg_args(job)]))
        except ValueError as error:
            self.video_command.setPlainText(str(error))

    def output_dimensions(self) -> tuple[int, int]:
        if self.source and self.scale_mode.isChecked():
            factor = self.scale.value() / 100
            return (
                max(1, round(self.source_size.width() * factor)),
                max(1, round(self.source_size.height() * factor)),
            )
        return self.width.value(), self.height.value()

    def dimensions_for(self, source: Path) -> tuple[int, int]:
        size = QImageReader(str(source)).size()
        if self.scale_mode.isChecked():
            factor = self.scale.value() / 100
            return max(1, round(size.width() * factor)), max(1, round(size.height() * factor))
        return self.output_dimensions()

    def make_job(self, source: Path, destination: Path | str) -> ImageJob:
        source_size = QImageReader(str(source)).size()
        width, height = self.dimensions_for(source)
        resized = width != source_size.width() or height != source_size.height()
        output_format = self.format.currentText()
        background = None
        if output_format == "JPEG":
            background = "white" if self.jpeg_background.currentIndex() == 0 else "black"
        return ImageJob(
            source=source,
            destination=destination,
            output_format=output_format,
            resize=resized,
            width=width,
            height=height,
            preserve_aspect=self.aspect.isChecked(),
            quality=self.quality.value(),
            strip_metadata=self.strip.isChecked(),
            png_lossy=output_format == "PNG" and self.png_mode.currentText() == "Smaller file",
            resize_mode=self.resize_policy.currentData() if self.exact_mode.isChecked() else "fit",
            background=background,
            target_bytes=target_size_bytes(
                source.stat().st_size, self.encoding_mode.currentText(), self.target_value.value(),
            ),
        )

    def current_job(self) -> ImageJob | None:
        if not self.source or not self.output.text().strip():
            return None
        if len(self.sources) > 1:
            try:
                destination = batch_output_path(
                    self.source, Path(self.output.text()).expanduser(), self.format.currentText(),
                    self.naming.text(), self.source_index + 1,
                )
            except ValueError:
                return None
        else:
            destination = Path(self.output.text()).expanduser()
            try:
                destination = destination.with_suffix(OUTPUT_SUFFIXES[self.format.currentText()])
            except ValueError:
                return None
        return self.make_job(self.source, destination)

    def normalize_output_extension(self) -> None:
        if len(self.sources) != 1 or not self.output.text().strip():
            return
        if self.media_kind == "video":
            normalized = Path(self.output.text()).expanduser().with_suffix(
                CONTAINER_SUFFIXES[self.video_container.currentText()]
            )
            if str(normalized) != self.output.text():
                self.output.setText(str(normalized))
            return
        try:
            normalized = Path(self.output.text()).expanduser().with_suffix(
                OUTPUT_SUFFIXES[self.format.currentText()]
            )
        except ValueError:
            return
        if str(normalized) != self.output.text():
            self.output.setText(str(normalized))

    def refresh_ui(self) -> None:
        if self.media_kind == "video":
            self.refresh_video_ui()
            return
        exact = self.exact_mode.isChecked()
        self.scale_controls.setVisible(not exact)
        self.exact_controls.setVisible(exact)
        self.resize_suffix.setFixedWidth(48 if exact else 600)
        self.scale_value.setVisible(not exact)
        self.dimension_readout.setVisible(not exact)
        for button in self.preset_buttons:
            button.setVisible(not exact)
            button.setEnabled(bool(self.source))
        self.scale.setEnabled(bool(self.source))
        target_capable = not (
            self.format.currentText() == "PNG" and self.png_mode.currentText() == "Lossless"
        )
        if not target_capable and self.encoding_mode.currentText() != "Quality":
            self.encoding_mode.blockSignals(True)
            self.encoding_mode.setCurrentText("Quality")
            self.encoding_mode.blockSignals(False)
        self.encoding_mode.setEnabled(target_capable)
        target_active = target_capable and self.encoding_mode.currentText() != "Quality"
        self.target_value.setVisible(target_active)
        self.quality.setEnabled(not target_active)
        self.quality_value.setEnabled(not target_active)
        self.width.setEnabled(bool(self.source))
        self.height.setEnabled(bool(self.source))
        self.aspect.setEnabled(bool(self.source) and self.resize_policy.currentData() != "stretch")
        width, height = self.output_dimensions()
        self.dimension_readout.setText(f"→ {width} × {height}" if self.source and not exact else "")
        changed = bool(self.source) and (width != self.source_size.width() or height != self.source_size.height())
        # Keep its layout slot reserved so moving to/from 100% cannot shift the row.
        self.reset_size.setEnabled(changed)
        idle = not self.save_runner.active
        backend_ready = bool(self.magick) and not (
            self.format.currentText() == "PNG"
            and self.png_mode.currentText() == "Smaller file"
            and not self.pngquant
        )
        self.save.setEnabled(bool(self.source and backend_ready) and idle and not self.processing_active)
        count = len(self.sources)
        self.filmstrip.setVisible(count > 0)
        self.open_button.setVisible(count == 0)
        self.exact_batch_hint.setVisible(count > 1 and exact)
        is_batch = count > 1
        self.output_label.setText("Output folder" if is_batch else "Save as")
        self.naming_label.setVisible(is_batch)
        self.naming.setVisible(is_batch)
        self.batch_options_widget.setVisible(is_batch or self.progress.isVisible())
        self.save.setText(f"Save all {count}" if is_batch else "Save")
        self.save_action.setEnabled(self.save.isEnabled())
        self.update_command()

    def refresh_video_ui(self) -> None:
        count = len(self.sources)
        idle = not self.save_runner.active
        self.save.setEnabled(bool(self.source and self.ffmpeg) and idle and not self.processing_active)
        self.filmstrip.setVisible(count > 0)
        self.open_button.setVisible(count == 0)
        is_batch = count > 1
        self.output_label.setText("Output folder" if is_batch else "Save as")
        self.naming_label.setVisible(is_batch)
        self.naming.setVisible(is_batch)
        self.batch_options_widget.setVisible(is_batch or self.progress.isVisible())
        self.save.setText(f"Save all {count}" if is_batch else "Save video")
        self.video_export_button.setEnabled(bool(self.source) and idle and not self.processing_active)
        self.save_action.setEnabled(self.save.isEnabled())
        self.update_video_command()

    def update_command(self) -> None:
        if self.media_kind == "video":
            self.update_video_command()
            return
        job = self.current_job()
        if not job:
            self.command.clear()
        elif job.target_bytes:
            target = ["mwb", str(job.source), "--format", job.output_format.lower()]
            if job.png_lossy:
                target.append("--png-lossy")
            if job.resize:
                target.extend(["--width", str(job.width), "--height", str(job.height)])
                target.extend(["--resize-mode", job.resize_mode])
            if not job.strip_metadata:
                target.append("--keep-metadata")
            if job.output_format == "JPEG" and job.background:
                target.extend(["--background", job.background])
            if self.encoding_mode.currentText() == "Target reduction":
                target.extend(["--target-reduction", str(self.target_value.value())])
            else:
                target.extend(["--target-kib", str(self.target_value.value())])
            target.extend(["--output", str(job.destination)])
            self.command.setPlainText(shlex.join(target))
        elif job.png_lossy:
            magick_job = ImageJob(
                job.source, "png:-", "PNG", job.resize, job.width, job.height,
                job.preserve_aspect, 0, job.strip_metadata, False, job.resize_mode,
            )
            quant = ["pngquant", "--quality", pngquant_quality(job.quality), "--speed", "1", "--force", "--output", str(job.destination), "-"]
            self.command.setPlainText(f"{shlex.join(['magick', *build_magick_args(magick_job)])} | {shlex.join(quant)}")
        else:
            self.command.setPlainText(shlex.join(["magick", *build_magick_args(job)]))

    def aggregate_jobs_for_current_recipe(self) -> tuple[ImageJob, ...]:
        if not self.sources or self.encoding_mode.currentText() != "Quality":
            return ()
        output_target = f"{self.format.currentText().lower()}:-"
        return tuple(self.make_job(source, output_target) for source in self.sources)

    def schedule_preview(self) -> None:
        if self.media_kind == "video":
            return
        if self.scrubbing or not self.source or not getattr(self, "magick", None):
            return
        self.preview_runner.request(self.current_job(), self.aggregate_jobs_for_current_recipe())
        if self.encoding_mode.currentText() != "Quality":
            self.comparison.set_summary("Target calculated when saving · slower", "warning")

    def preview_started(self, job: ImageJob) -> None:
        self.preview_info.setStyleSheet("color: #95a2b3;")
        self.preview_info.setText(f"{job.source.name} · rendering preview…")

    def preview_failed(self, job: ImageJob, error: str, exit_code: int) -> None:
        self.preview_info.setText("Preview unavailable")
        message = (
            "Selected PNG quality cannot be met; lower quality or use Lossless"
            if job.png_lossy and exit_code == 99 else error or "Preview failed"
        )
        self.statusBar().showMessage(message, 5000)

    def preview_ready(self, job: ImageJob, plan, data: bytes) -> None:
        pixmap = QPixmap()
        if not pixmap.loadFromData(data):
            self.preview_info.setText("Qt cannot display this format preview")
            self.estimate.setText(f"Preview {human_size(len(data))}")
            return
        if plan.is_full_size:
            reduction = (1 - len(data) / job.source.stat().st_size) * 100
            comparison = f"{reduction:.0f}% smaller" if reduction >= 0 else f"{-reduction:.0f}% larger — try WebP"
            self.estimate.setStyleSheet(f"color: {'#6ee7b7' if reduction >= 0 else '#f0b35b'};")
            self.estimate.setText(f"{human_size(len(data))} · {comparison}")
            change = (len(data) / job.source.stat().st_size - 1) * 100
            suggestion = " · try WebP" if change > 0 and job.output_format != "WebP" else ""
            self.preview_info.setStyleSheet(f"color: {'#f0b35b' if change > 0 else '#aab6c6'};")
            self.preview_info.setText(
                f"{job.source.name} · {self.source_format} · {self.source_size.width()} × {self.source_size.height()} · "
                f"{human_size(job.source.stat().st_size)} → {job.output_format} · {human_size(len(data))} ({change:+.0f}%){suggestion}"
            )
        else:
            self.estimate.setStyleSheet("color: #d6ad60;")
            self.estimate.setText(f"Preview {human_size(len(data))} · final size pending")
            self.preview_info.setStyleSheet("color: #d6ad60;")
            self.preview_info.setText(
                f"{job.source.name} · {self.source_format} · {self.source_size.width()} × {self.source_size.height()} · "
                f"{human_size(job.source.stat().st_size)} → preview {human_size(len(data))} · final size pending"
            )
        self.comparison.set_images(after=pixmap)

    def preview_backend_failed(self, message: str) -> None:
        self.preview_info.setText("Preview backend could not start")
        self.statusBar().showMessage(message, 5000)

    def aggregate_started(self, count: int) -> None:
        label = "image" if count == 1 else "images"
        self.comparison.set_summary(f"{count} {label} · calculating total…")

    def aggregate_ready(self, count: int, source_bytes: int, output_bytes: int) -> None:
        if not source_bytes:
            self.comparison.set_summary("")
            return
        change = (output_bytes / source_bytes - 1) * 100
        label = "image" if count == 1 else "images"
        direction = f"{abs(change):.0f}% {'larger' if change > 0 else 'smaller'}"
        self.comparison.set_summary(
            f"{count} {label} · {human_size(source_bytes)} → {human_size(output_bytes)} · {direction}",
            "warning" if change > 0 else "good",
        )

    def aggregate_failed(self) -> None:
        self.comparison.set_summary("Total size estimate unavailable", "warning")

    def choose_output(self) -> None:
        job = self.current_video_job() if self.media_kind == "video" else self.current_job()
        initial = str(job.destination) if job else str(Path.home())
        if len(self.sources) > 1:
            directory = QFileDialog.getExistingDirectory(self, "Choose output folder", self.output.text() or str(Path.home()))
            if directory:
                self.output.setText(directory)
        else:
            label = "Save processed video" if self.media_kind == "video" else "Save processed image"
            filename, _ = QFileDialog.getSaveFileName(self, label, initial)
            if filename:
                self.output.setText(filename)

    def export_video_frames(self) -> None:
        if not self.source or not self.ffmpeg or self.save_runner.active:
            return
        modes = ["Still PNG", "PNG sequence", "Animated GIF", "Animated WebP"]
        mode, accepted = QInputDialog.getItem(
            self, "Export frames", "Output type", modes, 0, False,
        )
        if not accepted:
            return
        frames_per_second = 1.0
        if mode != "Still PNG":
            frames_per_second, accepted = QInputDialog.getDouble(
                self, "Export frame rate", "Frames per second", 10.0, 0.1, 60.0, 2,
            )
            if not accepted:
                return

        if mode == "PNG sequence":
            parent_name = QFileDialog.getExistingDirectory(
                self, "Choose image-sequence folder", str(self.source.parent),
            )
            if not parent_name:
                return
            destination = conflict_safe_path(Path(parent_name) / f"{self.source.stem}-frames")
        else:
            suffix = {"Still PNG": ".png", "Animated GIF": ".gif", "Animated WebP": ".webp"}[mode]
            initial = self.source.with_name(f"{self.source.stem}-frame{suffix}")
            filename, _filter = QFileDialog.getSaveFileName(
                self, f"Export {mode}", str(initial),
                f"{suffix[1:].upper()} (*{suffix})",
            )
            if not filename:
                return
            destination = conflict_safe_path(Path(filename).with_suffix(suffix))

        info = self.video_info.get(self.source)
        if not info:
            return
        source_duration = max(1, round(info.duration * 1000))
        trim_start, trim_end, trim_enabled = self.video_trim
        if trim_enabled:
            trim_end = min(trim_end, source_duration)
            expected_duration = max(1, trim_end - trim_start)
        else:
            trim_start, trim_end = 0, 0
            expected_duration = source_duration
        size_data = self.video_resolution.currentData()
        job = FrameExportJob(
            source=self.source,
            destination=destination,
            output_mode=mode,
            frame_time_ms=min(self.video_preview.player.position(), max(0, source_duration - 1)),
            trim_start_ms=trim_start,
            trim_end_ms=trim_end,
            expected_duration_ms=1 if mode == "Still PNG" else expected_duration,
            frames_per_second=frames_per_second,
            max_height=int(size_data) if str(size_data).isdigit() else 0,
            width=self.video_width.value() if size_data == "custom" else 0,
            height=self.video_height.value() if size_data == "custom" else 0,
            resize_mode=str(self.video_resize_mode.currentData()),
            crop_aspect=self.video_crop_aspect.currentText(),
        )
        try:
            build_frame_export_args(job)
        except ValueError as error:
            QMessageBox.warning(self, "Invalid frame export", str(error))
            return
        self.start_save_jobs([job])

    def run_save(self) -> None:
        if self.media_kind == "video":
            self.run_video_save()
            return
        if not self.source or not self.magick or not self.output.text().strip():
            return
        self.normalize_output_extension()
        jobs: list[ImageJob] = []
        if len(self.sources) > 1:
            output_dir = Path(self.output.text()).expanduser()
            reserved: set[Path] = set()
            try:
                for index, source in enumerate(self.sources, 1):
                    destination = batch_output_path(
                        source, output_dir, self.format.currentText(),
                        self.naming.text(), index, reserved,
                    )
                    jobs.append(self.make_job(source, destination))
            except ValueError as error:
                QMessageBox.warning(self, "Invalid naming pattern", str(error))
                return
        else:
            job = self.current_job()
            if not job:
                return
            destination = Path(job.destination)
            if destination.resolve() == job.source.resolve():
                QMessageBox.warning(self, "Choose another filename", "The output must not overwrite the source image.")
                return
            if destination.exists():
                safe_destination = conflict_safe_path(destination)
                job = replace(job, destination=safe_destination)
                self.output.setText(str(safe_destination))
                self.statusBar().showMessage(
                    f"Existing file kept; saving as {safe_destination.name}", 6000,
                )
            jobs.append(job)

        self.start_save_jobs(jobs)

    def run_video_save(self) -> None:
        if not self.source or not self.ffmpeg or not self.output.text().strip():
            return
        self.normalize_output_extension()
        jobs: list[VideoJob] = []
        if len(self.sources) > 1:
            output_dir = Path(self.output.text()).expanduser()
            reserved: set[Path] = set()
            try:
                for index, source in enumerate(self.sources, 1):
                    destination = video_output_path(
                        source, output_dir, self.video_container.currentText(),
                        self.naming.text(), index, reserved,
                    )
                    jobs.append(self.make_video_job(source, destination))
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                QMessageBox.warning(self, "Invalid video recipe", str(error))
                return
        else:
            try:
                job = self.current_video_job()
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                QMessageBox.warning(self, "Invalid video recipe", str(error))
                return
            if not job:
                return
            destination = Path(job.destination)
            if destination.resolve() == job.source.resolve():
                QMessageBox.warning(self, "Choose another filename", "The output must not overwrite the source video.")
                return
            if destination.exists():
                safe_destination = conflict_safe_path(destination)
                job = replace(job, destination=safe_destination)
                self.output.setText(str(safe_destination))
                self.statusBar().showMessage(
                    f"Existing file kept; saving as {safe_destination.name}", 6000,
                )
            try:
                build_ffmpeg_args(job)
            except ValueError as error:
                QMessageBox.warning(self, "Invalid video recipe", str(error))
                return
            jobs.append(job)
        try:
            for prepared in jobs:
                build_ffmpeg_args(prepared)
        except ValueError as error:
            QMessageBox.warning(self, "Invalid video recipe", str(error))
            return
        self.start_save_jobs(jobs)

    def start_save_jobs(self, jobs: list[ImageJob | VideoJob | FrameExportJob]) -> None:
        try:
            for job in jobs:
                Path(job.destination).parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.critical(self, "Cannot create output folder", str(error))
            return
        self.batch.begin_run()
        self.rebuild_filmstrip()
        self.set_processing_active(True)
        self.cancel.show()
        video_jobs = bool(jobs and isinstance(jobs[0], (VideoJob, FrameExportJob)))
        self.progress.setRange(0, len(jobs) * 1000 if video_jobs else len(jobs))
        self.progress.setValue(0)
        self.progress.setFormat(f"0 / {len(jobs)}" if video_jobs else "%v / %m")
        self.progress.show()
        self.batch_options_widget.show()
        self.save_runner.start(jobs)

    def save_job_started(self, current: int, total: int, job: ImageJob | VideoJob | FrameExportJob) -> None:
        self.statusBar().showMessage(f"Saving {current} of {total} · {job.source.name}")

    def save_job_succeeded(self, job: ImageJob | VideoJob | FrameExportJob, destination: Path) -> None:
        self.batch.record_success(job.source, destination)
        self.set_source_status(job.source, "success")

    def save_job_failed(self, job: ImageJob | VideoJob | FrameExportJob, message: str) -> None:
        self.batch.record_failure(job.source, message, Path(job.destination))
        self.set_source_status(job.source, "failure")

    def save_progress_changed(self, completed: int, total: int) -> None:
        if self.media_kind == "video":
            self.progress.setRange(0, total * 1000)
            self.progress.setValue(completed * 1000)
            self.progress.setFormat(f"{completed} / {total}")
        else:
            self.progress.setRange(0, total)
            self.progress.setValue(completed)

    def video_encode_progress(
        self, job: VideoJob | FrameExportJob, output_ms: int, duration_ms: int, speed: float,
    ) -> None:
        total = max(1, len(self.save_runner.jobs))
        fraction = min(1.0, output_ms / duration_ms) if duration_ms else 0.0
        percent = round(fraction * 100)
        overall = round((self.save_runner.position + fraction) * 1000)
        self.progress.setRange(0, total * 1000)
        self.progress.setValue(overall)
        details = [
            f"{self.save_runner.position + 1} / {total}", f"{percent}%",
            format_milliseconds(output_ms),
        ]
        if speed > 0:
            details.append(f"{speed:.1f}×")
            remaining_ms = max(0, duration_ms - output_ms)
            details.append(f"~{format_milliseconds(round(remaining_ms / speed))} left")
        self.progress.setFormat(" · ".join(details))
        self.statusBar().showMessage(
            f"Encoding {job.source.name} · " + " · ".join(details[1:]),
        )

    def video_backend_fallback(self, job: VideoJob, message: str) -> None:
        self.video_hardware_effective.setText("→ CPU fallback")
        self.statusBar().showMessage(
            f"{job.hardware_backend} failed for {job.source.name}; retrying safely on CPU · {message}",
            10000,
        )

    def show_source_result(self, row: int) -> None:
        if 0 <= row < len(self.sources):
            result = self.batch.results.get(self.sources[row])
            if result:
                self.show_results([result])

    def show_results(self, results: list[FileResult] | None = None) -> None:
        ordered = results or [
            self.batch.results[source]
            for source in self.sources if source in self.batch.results
        ]
        if not ordered:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Processing results")
        dialog.setMinimumWidth(720)
        layout = QVBoxLayout(dialog)
        table = QTableWidget(len(ordered), 4)
        table.setHorizontalHeaderLabels(["File", "Before", "After", "Result"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for row, result in enumerate(ordered):
            change = result.change_percent
            cells = [
                result.source.name,
                human_size(result.source_bytes),
                human_size(result.output_bytes) if result.output_bytes is not None else "—",
                f"{change:+.1f}%" if change is not None else (result.error or "Failed"),
            ]
            for column, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if result.error:
                    item.setToolTip(result.error)
                table.setItem(row, column, item)
        layout.addWidget(table)
        actions = QHBoxLayout()
        copy = QPushButton("Copy report")
        copy.clicked.connect(
            lambda: QApplication.clipboard().setText(format_result_report(ordered))
        )
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        actions.addWidget(copy)
        actions.addStretch()
        actions.addWidget(close)
        layout.addLayout(actions)
        self.results_dialog = dialog
        dialog.show()

    def cancel_batch(self) -> None:
        self.save_runner.cancel()

    def save_completed(self, saved: int, total: int, failures: list[str], cancelled: bool) -> None:
        self.cancel.hide()
        self.progress.hide()
        self.set_processing_active(False)
        self.refresh_ui()
        completed_results = [
            self.batch.results[source]
            for source in self.sources if source in self.batch.results
        ]
        try:
            self.history_store.record(completed_results)
        except OSError as error:
            self.statusBar().showMessage(f"Could not update processing history: {error}", 6000)
        if cancelled:
            self.statusBar().showMessage(f"Cancelled after saving {saved} of {total} files", 8000)
        elif failures:
            self.statusBar().showMessage(f"Saved {saved} of {total} files", 8000)
        else:
            noun = "file" if total == 1 else "files"
            self.statusBar().showMessage(f"Saved {saved} {noun}", 8000)
        if (total > 1 or failures) and self.batch.results:
            QTimer.singleShot(0, self.show_results)
        if self.close_after_cancel:
            self.close_after_cancel = False
            self.close()
    def set_processing_active(self, active: bool) -> None:
        self.processing_active = active
        self.open_button.setEnabled(not active)
        self.open_action.setEnabled(not active)
        self.add_action.setEnabled(not active)
        self.save_action.setEnabled(not active and self.save.isEnabled())
        self.filmstrip.setEnabled(not active)
        self.controls_panel.setEnabled(not active)
        self.video_controls_panel.setEnabled(not active)
        self.video_preview.setEnabled(not active)
        if active and self.media_kind == "video":
            self.video_preview.pause()
        self.advanced_toggle.setEnabled(not active)
        self.advanced.setEnabled(not active)
        self.output.setEnabled(not active)
        self.browse.setEnabled(not active)
        self.naming.setEnabled(not active)
        self.comparison.setAcceptDrops(not active)
        if active:
            self.save.setEnabled(False)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.processing_active:
            answer = QMessageBox.question(
                self, "Cancel active processing?",
                "MediaWorkbench is still saving images. Cancel the queue and close?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.close_after_cancel = True
            self.cancel_batch()
            event.ignore()
            return
        self.save_settings()
        self.preview_runner.shutdown()
        self.video_preview.shutdown()
        if self.video_thumbnail_process.state() != QProcess.ProcessState.NotRunning:
            self.video_thumbnail_process.kill()
            self.video_thumbnail_process.waitForFinished(500)
        event.accept()

def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MediaWorkbench")
    app.setApplicationDisplayName("MediaWorkbench")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("MediaWorkbench")
    app.setDesktopFileName("io.github.buzzdead.MediaWorkbench")
    icon_path = resources.files("mediaworkbench").joinpath(
        "assets/io.github.buzzdead.MediaWorkbench.svg"
    )
    app.setWindowIcon(QIcon(str(icon_path)))
    window = MainWindow()
    window.show()
    candidates = [Path(argument).expanduser() for argument in sys.argv[1:]]
    candidates = [candidate for candidate in candidates if candidate.is_file()]
    if candidates:
        QTimer.singleShot(0, lambda: window.load_sources(candidates))
    return app.exec()
