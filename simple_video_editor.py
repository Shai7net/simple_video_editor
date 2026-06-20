import os
import shutil
import subprocess
import sys
import traceback
from dataclasses import dataclass

try:
    from PySide6.QtCore import Qt, QUrl, QThread, Signal, QSettings
    from PySide6.QtGui import QAction, QKeySequence
    from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
    from PySide6.QtMultimediaWidgets import QVideoWidget
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QFileDialog, QMessageBox,
        QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QComboBox,
        QLineEdit, QTextEdit, QCheckBox, QGroupBox, QProgressBar
    )
except ModuleNotFoundError as e:
    print("Missing dependency: PySide6")
    print("Install with: python -m pip install PySide6")
    raise e

APP_TITLE = "Simple Video Editor (Trim + FPS/Format/Resize/Rotate)"

FORMATS = {
    "MP4 (H.264 + AAC)": {"ext": "mp4", "vcodec": "libx264", "acodec": "aac"},
    "MKV (H.264 + AAC)": {"ext": "mkv", "vcodec": "libx264", "acodec": "aac"},
    "MOV (H.264 + AAC)": {"ext": "mov", "vcodec": "libx264", "acodec": "aac"},
    "WEBM (VP9 + Opus)": {"ext": "webm", "vcodec": "libvpx-vp9", "acodec": "libopus"},
    "GIF (No audio)": {"ext": "gif", "vcodec": None, "acodec": None},
    "MP3 (Audio)": {"ext": "mp3", "vcodec": None, "acodec": "libmp3lame"},
    "M4A (AAC Audio)": {"ext": "m4a", "vcodec": None, "acodec": "aac"},
    "WAV (PCM Audio)": {"ext": "wav", "vcodec": None, "acodec": "pcm_s16le"},
    "FLAC (Audio)": {"ext": "flac", "vcodec": None, "acodec": "flac"},
}
FPS_PRESETS = ["Same as source", "12", "15", "24", "25", "30", "48", "50", "60"]
VIDEO_FORMAT_KEYS = [k for k, v in FORMATS.items() if v["vcodec"] is not None or v["ext"] == "gif"]
VIDEO_EXTENSIONS = "*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.wmv *.mpeg *.mpg"
AUDIO_EXTENSIONS = "*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma"

RESIZE_PRESETS = [
    "Original",
    "25%",
    "50%",
    "75%",
    "150%",
    "200%",
    "Max side...",  # user enters one number (e.g. 512)
]

ROTATE_PRESETS = [
    "None",
    "90 deg CW",
    "90 deg CCW",
    "180 deg",
]

def which_or_raise(name: str) -> str:
    p = shutil.which(name)
    if not p:
        raise FileNotFoundError(f"'{name}' not found in PATH. Install FFmpeg and add it to PATH.")
    return p

def ms_to_ts(ms: int) -> str:
    if ms < 0:
        ms = 0
    s, milli = divmod(ms, 1000)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}.{milli:03d}"

def sanitize_filename(name: str, fallback: str = "output") -> str:
    bad = '<>:"/\\|?*'
    cleaned = "".join("_" if c in bad else c for c in name).strip().strip(".")
    return cleaned or fallback

def probe_wh(ffprobe_path: str, input_path: str) -> tuple[int, int]:
    cmd = [
        ffprobe_path, "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=s=x:p=0",
        input_path
    ]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out = (p.stdout or "").strip()
        if "x" in out:
            w, h = out.split("x", 1)
            return int(w), int(h)
    except Exception:
        pass
    return 0, 0

def probe_stream_types(ffprobe_path: str, input_path: str) -> tuple[bool, bool]:
    cmd = [
        ffprobe_path, "-v", "error",
        "-show_entries", "stream=codec_type",
        "-of", "csv=p=0",
        input_path
    ]
    has_video = False
    has_audio = False
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for line in (p.stdout or "").splitlines():
            codec_type = line.strip().lower()
            if codec_type == "video":
                has_video = True
            elif codec_type == "audio":
                has_audio = True
    except Exception:
        pass
    return has_video, has_audio

def calc_target_wh(src_w: int, src_h: int, resize_mode: str, max_side: int) -> tuple[int, int]:
    if not src_w or not src_h:
        return 0, 0
    if resize_mode == "Original":
        return src_w, src_h
    if resize_mode.endswith("%"):
        pct = float(resize_mode.replace("%", "").strip()) / 100.0
        w = int(src_w * pct)
        h = int(src_h * pct)
        # make even
        w = (w // 2) * 2
        h = (h // 2) * 2
        return max(2, w), max(2, h)
    if resize_mode == "Max side..." and max_side > 0:
        if src_w >= src_h:
            w = max_side
            h = int(round(src_h * (max_side / src_w)))
        else:
            h = max_side
            w = int(round(src_w * (max_side / src_h)))
        w = (w // 2) * 2
        h = (h // 2) * 2
        return max(2, w), max(2, h)
    return src_w, src_h

@dataclass
class ExportConfig:
    ffmpeg: str
    ffprobe: str
    input_path: str
    output_path: str
    in_ms: int
    out_ms: int
    fps: str | None
    fmt_key: str
    keep_audio: bool
    resize_mode: str
    max_side: int
    rotate_mode: str
    fast_copy: bool
    segments: list[tuple[int, int, str]]
    has_video: bool
    has_audio: bool

class FFmpegWorker(QThread):
    log = Signal(str)
    progress = Signal(int)          # 0..100
    done = Signal(bool, str, int)

    def __init__(self, cfg: ExportConfig):
        super().__init__()
        self.cfg = cfg

    def _build_filters(self) -> str | None:
        cfg = self.cfg
        if not cfg.has_video:
            return None
        filters = []

        # rotation
        if cfg.rotate_mode == "90 deg CW":
            filters.append("transpose=1")
        elif cfg.rotate_mode == "90 deg CCW":
            filters.append("transpose=2")
        elif cfg.rotate_mode == "180 deg":
            filters.append("transpose=1,transpose=1")

        # resize (keep aspect)
        if cfg.resize_mode != "Original":
            if cfg.resize_mode.endswith("%"):
                pct = float(cfg.resize_mode.replace("%", "").strip()) / 100.0
                filters.append(f"scale=trunc(iw*{pct}/2)*2:trunc(ih*{pct}/2)*2")
            elif cfg.resize_mode == "Max side..." and cfg.max_side > 0:
                m = int(cfg.max_side)
                filters.append(f"scale='if(gte(iw,ih),{m},-2)':'if(gte(iw,ih),-2,{m})'")

        # NOTE: fps handled via -r for simplicity
        return ",".join(filters) if filters else None

    def _build_cmd(self, seg_in_ms: int, seg_out_ms: int, seg_out_path: str) -> tuple[list[str], int]:
        cfg = self.cfg
        fmt = FORMATS[cfg.fmt_key]
        in_ts = ms_to_ts(seg_in_ms)
        dur_ms = max(0, seg_out_ms - seg_in_ms)

        # base cmd
        cmd = [cfg.ffmpeg, "-hide_banner", "-y", "-i", cfg.input_path]

        # accurate trim (after -i)
        if seg_in_ms > 0:
            cmd += ["-ss", in_ts]
        if dur_ms > 0:
            cmd += ["-t", ms_to_ts(dur_ms)]

        vf = self._build_filters()

        # can we stream copy?
        can_copy = (
            cfg.fast_copy
            and fmt["ext"] != "gif"
            and (fmt["vcodec"] is not None or fmt["acodec"] is not None)
            and cfg.fps is None
            and (vf is None)  # no rotate/resize
        )

        if fmt["ext"] == "gif":
            filters = []
            if cfg.fps:
                filters.append(f"fps={cfg.fps}")
            if vf:
                filters.append(vf)
            filters.append("scale=iw:-1:flags=lanczos")
            cmd += ["-vf", ",".join(filters), seg_out_path]
        elif fmt["vcodec"] is None:
            if can_copy:
                cmd += ["-vn", "-c:a", "copy", "-map", "0:a:0?"]
            else:
                cmd += ["-vn", "-map", "0:a:0?"]
                if fmt["acodec"] is not None:
                    cmd += ["-c:a", fmt["acodec"]]
                    if fmt["ext"] in ("mp3", "m4a"):
                        cmd += ["-b:a", "192k"]
            cmd += ["-progress", "pipe:1", "-nostats", seg_out_path]
        else:
            if vf:
                cmd += ["-vf", vf]

            if cfg.fps:
                cmd += ["-r", str(cfg.fps)]

            if can_copy:
                # super fast, but may cut on keyframes
                cmd += ["-c", "copy"]
                if not cfg.keep_audio:
                    cmd += ["-an"]
            else:
                cmd += ["-c:v", fmt["vcodec"], "-preset", "medium", "-crf", "20"]
                if cfg.keep_audio and fmt["acodec"] is not None:
                    cmd += ["-fflags", "+genpts", "-avoid_negative_ts", "make_zero"]
                    cmd += ["-c:a", fmt["acodec"], "-b:a", "192k"]
                else:
                    cmd += ["-an"]

            # progress
            cmd += ["-progress", "pipe:1", "-nostats", seg_out_path]

        return cmd, dur_ms

    def _run_segment(self, seg_idx: int, seg_count: int, seg_in_ms: int, seg_out_ms: int, seg_out_path: str) -> tuple[bool, int]:
        cmd, dur_ms = self._build_cmd(seg_in_ms, seg_out_ms, seg_out_path)
        self.log.emit(f"\n=== Segment {seg_idx}/{seg_count} ===")
        self.log.emit("Running:\n" + " ".join(cmd) + "\n")

        total_ms = max(1, dur_ms)

        try:
            p = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                universal_newlines=True,
                bufsize=1
            )
            assert p.stdout is not None
            for line in p.stdout:
                line = line.strip()
                if not line:
                    continue

                # ffmpeg -progress lines like: out_time_ms=12345678
                if line.startswith("out_time_ms="):
                    try:
                        out_time_ms = int(line.split("=", 1)[1])
                        seg_pct = int(max(0, min(100, (out_time_ms / (total_ms * 1000)) * 100)))
                        overall = int((((seg_idx - 1) + (seg_pct / 100.0)) / seg_count) * 100)
                        self.progress.emit(max(0, min(100, overall)))
                    except Exception:
                        pass
                    continue

                if line.startswith("progress=") and line.endswith("end"):
                    overall = int((seg_idx / seg_count) * 100)
                    self.progress.emit(max(0, min(100, overall)))

                self.log.emit(line)

            rc = p.wait()
            ok = (rc == 0) and os.path.isfile(seg_out_path)
            return ok, rc
        except Exception as e:
            self.log.emit(f"\nError: {e}")
            self.log.emit(traceback.format_exc())
            return False, -1

    def run(self):
        cfg = self.cfg
        segments = cfg.segments or [(cfg.in_ms, cfg.out_ms, cfg.output_path)]
        last_output = cfg.output_path

        for idx, (seg_in_ms, seg_out_ms, seg_out_path) in enumerate(segments, start=1):
            last_output = seg_out_path
            ok, rc = self._run_segment(idx, len(segments), seg_in_ms, seg_out_ms, seg_out_path)
            if not ok:
                self.done.emit(False, seg_out_path, rc)
                return

        self.progress.emit(100)
        self.done.emit(True, last_output, 0)

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(1080, 700)
        self.setAcceptDrops(True)

        try:
            self.ffmpeg = which_or_raise("ffmpeg")
            self.ffprobe = which_or_raise("ffprobe")
        except Exception as e:
            QMessageBox.critical(self, "FFmpeg Missing", str(e))
            raise

        self.settings = QSettings("ShaiTools", "SimpleVideoEditorHE")

        self.input_path = ""
        self.duration_ms = 0
        self.in_ms = 0
        self.out_ms = 0
        self.src_w = 0
        self.src_h = 0
        self.has_video = False
        self.has_audio = False
        self.current_segment_count = 1

        self._build_ui()
        self._build_player()
        self._load_settings()

    # Drag & drop
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            p = urls[0].toLocalFile()
            if p and os.path.isfile(p):
                self._load_media(p)

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        main = QHBoxLayout(root)

        # Left
        left = QVBoxLayout()
        main.addLayout(left, 2)

        self.video = QVideoWidget()
        self.video.setMinimumSize(700, 390)
        left.addWidget(self.video)

        controls = QHBoxLayout()
        left.addLayout(controls)

        self.btn_open = QPushButton("Open Media...")
        self.btn_play = QPushButton("Play")
        self.btn_stop = QPushButton("Stop")
        self.btn_set_in = QPushButton("Set Start (IN)")
        self.btn_set_out = QPushButton("Set End (OUT)")

        controls.addWidget(self.btn_open)
        controls.addWidget(self.btn_play)
        controls.addWidget(self.btn_stop)
        controls.addStretch(1)
        controls.addWidget(self.btn_set_in)
        controls.addWidget(self.btn_set_out)

        self.pos_slider = QSlider(Qt.Horizontal)
        self.pos_slider.setRange(0, 0)
        left.addWidget(self.pos_slider)

        time_row = QHBoxLayout()
        left.addLayout(time_row)
        self.lbl_time = QLabel("00:00:00.000 / 00:00:00.000")
        self.lbl_inout = QLabel("IN: 00:00:00.000    OUT: 00:00:00.000")
        time_row.addWidget(self.lbl_time)
        time_row.addStretch(1)
        time_row.addWidget(self.lbl_inout)

        inout_box = QGroupBox("Trim Range (IN/OUT)")
        left.addWidget(inout_box)
        inout_layout = QVBoxLayout(inout_box)

        self.in_slider = QSlider(Qt.Horizontal)
        self.out_slider = QSlider(Qt.Horizontal)
        self.in_slider.setRange(0, 0)
        self.out_slider.setRange(0, 0)
        inout_layout.addWidget(QLabel("IN"))
        inout_layout.addWidget(self.in_slider)
        inout_layout.addWidget(QLabel("OUT"))
        inout_layout.addWidget(self.out_slider)

        # Right
        right = QVBoxLayout()
        main.addLayout(right, 1)

        info_box = QGroupBox("Info")
        right.addWidget(info_box)
        info = QVBoxLayout(info_box)
        self.lbl_src = QLabel("Source: -")
        self.lbl_dst = QLabel("Target: -")
        info.addWidget(self.lbl_src)
        info.addWidget(self.lbl_dst)

        resize_box = QGroupBox("Resize (keep aspect ratio)")
        right.addWidget(resize_box)
        rz = QVBoxLayout(resize_box)

        self.cmb_resize = QComboBox()
        self.cmb_resize.addItems(RESIZE_PRESETS)
        self.ed_max_side = QLineEdit("512")
        self.ed_max_side.setPlaceholderText("e.g. 512")

        row_r1 = QHBoxLayout()
        row_r1.addWidget(QLabel("Mode:"))
        row_r1.addWidget(self.cmb_resize, 1)
        rz.addLayout(row_r1)

        row_r2 = QHBoxLayout()
        row_r2.addWidget(QLabel("Max side:"))
        row_r2.addWidget(self.ed_max_side, 1)
        rz.addLayout(row_r2)

        rotate_box = QGroupBox("Rotate")
        right.addWidget(rotate_box)
        rot = QVBoxLayout(rotate_box)
        self.cmb_rotate = QComboBox()
        self.cmb_rotate.addItems(ROTATE_PRESETS)
        rot.addWidget(self.cmb_rotate)

        export_box = QGroupBox("Export")
        right.addWidget(export_box)
        ex = QVBoxLayout(export_box)

        self.out_dir = QLineEdit(os.path.expanduser("~"))
        self.out_name = QLineEdit("output")
        self.cmb_fps = QComboBox()
        self.cmb_fps.addItems(FPS_PRESETS)
        self.cmb_fmt = QComboBox()
        self.cmb_fmt.addItems(list(FORMATS.keys()))
        self.chk_audio = QCheckBox("Keep source audio (if supported)")
        self.chk_audio.setChecked(True)

        self.chk_fast_copy = QCheckBox("Fast trim without re-encode (Stream Copy)")
        self.chk_fast_copy.setChecked(False)
        self.chk_auto_split = QCheckBox("Auto split by parts")
        self.chk_auto_split.setChecked(False)
        self.ed_split_parts = QLineEdit("5")
        self.ed_split_parts.setEnabled(False)
        self.ed_split_parts.setPlaceholderText("e.g. 5")

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Folder:"))
        row1.addWidget(self.out_dir, 1)
        self.btn_out_dir = QPushButton("Browse...")
        row1.addWidget(self.btn_out_dir)
        ex.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("File name:"))
        row2.addWidget(self.out_name, 1)
        ex.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("FPS:"))
        row3.addWidget(self.cmb_fps, 1)
        ex.addLayout(row3)

        row4 = QHBoxLayout()
        row4.addWidget(QLabel("Format:"))
        row4.addWidget(self.cmb_fmt, 1)
        ex.addLayout(row4)

        ex.addWidget(self.chk_audio)
        ex.addWidget(self.chk_fast_copy)
        row_split = QHBoxLayout()
        row_split.addWidget(self.chk_auto_split)
        row_split.addWidget(QLabel("Parts:"))
        row_split.addWidget(self.ed_split_parts, 1)
        ex.addLayout(row_split)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        ex.addWidget(self.progress)

        self.btn_export = QPushButton("Export")
        ex.addWidget(self.btn_export)

        self.btn_open_folder = QPushButton("Open Output Folder")
        ex.addWidget(self.btn_open_folder)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        right.addWidget(QLabel("Log:"))
        right.addWidget(self.log, 1)

        # wiring
        self.btn_open.clicked.connect(self.open_video_dialog)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_set_in.clicked.connect(self.set_in_from_playhead)
        self.btn_set_out.clicked.connect(self.set_out_from_playhead)

        self.pos_slider.sliderMoved.connect(self.seek)
        self.in_slider.sliderMoved.connect(self.on_in_slider)
        self.out_slider.sliderMoved.connect(self.on_out_slider)

        self.btn_out_dir.clicked.connect(self.pick_out_dir)
        self.btn_export.clicked.connect(self.export)
        self.btn_open_folder.clicked.connect(self.open_output_folder)

        self.cmb_resize.currentTextChanged.connect(self.on_resize_mode_changed)
        self.ed_max_side.textChanged.connect(lambda: self.refresh_target_label())
        self.cmb_rotate.currentTextChanged.connect(lambda: self.refresh_target_label())
        self.chk_auto_split.toggled.connect(self.on_auto_split_toggled)
        self.on_resize_mode_changed(self.cmb_resize.currentText())

        # shortcuts/actions
        act_open = QAction("Open", self)
        act_open.setShortcut(QKeySequence("Ctrl+O"))
        act_open.triggered.connect(self.open_video_dialog)
        self.addAction(act_open)

        act_export = QAction("Export", self)
        act_export.setShortcut(QKeySequence("Ctrl+E"))
        act_export.triggered.connect(self.export)
        self.addAction(act_export)

        act_play = QAction("Play/Pause", self)
        act_play.setShortcut(QKeySequence("Space"))
        act_play.triggered.connect(self.toggle_play)
        self.addAction(act_play)

        act_in = QAction("IN", self)
        act_in.setShortcut(QKeySequence("I"))
        act_in.triggered.connect(self.set_in_from_playhead)
        self.addAction(act_in)

        act_out = QAction("OUT", self)
        act_out.setShortcut(QKeySequence("O"))
        act_out.triggered.connect(self.set_out_from_playhead)
        self.addAction(act_out)

    def _build_player(self):
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.durationChanged.connect(self.on_duration)
        self.player.positionChanged.connect(self.on_position)
        self.player.playbackStateChanged.connect(self.on_state)

    def logln(self, s: str):
        self.log.append(s)

    def _load_settings(self):
        self.out_dir.setText(self.settings.value("out_dir", os.path.expanduser("~")))
        self.out_name.setText(self.settings.value("out_name", "output"))
        self.cmb_fmt.setCurrentText(self.settings.value("fmt", self.cmb_fmt.currentText()))
        self.cmb_fps.setCurrentText(self.settings.value("fps", self.cmb_fps.currentText()))
        self.cmb_resize.setCurrentText(self.settings.value("resize", self.cmb_resize.currentText()))
        self.ed_max_side.setText(self.settings.value("max_side", "512"))
        self.cmb_rotate.setCurrentText(self.settings.value("rotate", self.cmb_rotate.currentText()))
        self.chk_audio.setChecked(self.settings.value("keep_audio", True, bool))
        self.chk_fast_copy.setChecked(self.settings.value("fast_copy", False, bool))
        self.chk_auto_split.setChecked(self.settings.value("auto_split", False, bool))
        self.ed_split_parts.setText(self.settings.value("split_parts", "5"))
        self.on_auto_split_toggled(self.chk_auto_split.isChecked())

    def _save_settings(self):
        self.settings.setValue("out_dir", self.out_dir.text().strip())
        self.settings.setValue("out_name", self.out_name.text().strip())
        self.settings.setValue("fmt", self.cmb_fmt.currentText())
        self.settings.setValue("fps", self.cmb_fps.currentText())
        self.settings.setValue("resize", self.cmb_resize.currentText())
        self.settings.setValue("max_side", self.ed_max_side.text().strip())
        self.settings.setValue("rotate", self.cmb_rotate.currentText())
        self.settings.setValue("keep_audio", self.chk_audio.isChecked())
        self.settings.setValue("fast_copy", self.chk_fast_copy.isChecked())
        self.settings.setValue("auto_split", self.chk_auto_split.isChecked())
        self.settings.setValue("split_parts", self.ed_split_parts.text().strip())

    def on_auto_split_toggled(self, checked: bool):
        self.ed_split_parts.setEnabled(checked)

    def open_video_dialog(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Select Media",
            "",
            f"Media ({VIDEO_EXTENSIONS} {AUDIO_EXTENSIONS});;Video ({VIDEO_EXTENSIONS});;Audio ({AUDIO_EXTENSIONS});;All files (*.*)"
        )
        if p:
            self._load_media(p)

    def _load_media(self, path: str):
        self.input_path = path
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.pause()

        self.has_video, self.has_audio = probe_stream_types(self.ffprobe, path)
        self.src_w, self.src_h = probe_wh(self.ffprobe, path)
        if self.has_video and self.src_w and self.src_h:
            self.lbl_src.setText(f"Source: {self.src_w} x {self.src_h}")
        elif self.has_audio:
            self.lbl_src.setText("Source: Audio only")
        else:
            self.lbl_src.setText("Source: (could not read stream info)")
        self._apply_media_capabilities()
        self.refresh_target_label()
        self.logln(f"Loaded: {path}")

    def on_duration(self, d: int):
        self.duration_ms = max(0, d)
        self.pos_slider.setRange(0, self.duration_ms)
        self.in_slider.setRange(0, self.duration_ms)
        self.out_slider.setRange(0, self.duration_ms)
        self.in_ms = 0
        self.out_ms = self.duration_ms
        self.in_slider.setValue(self.in_ms)
        self.out_slider.setValue(self.out_ms)
        self.refresh_inout_label()

    def on_position(self, pos: int):
        if not self.pos_slider.isSliderDown():
            self.pos_slider.setValue(pos)
        self.lbl_time.setText(f"{ms_to_ts(pos)} / {ms_to_ts(self.duration_ms)}")

    def on_state(self, state):
        self.btn_play.setText("Pause" if state == QMediaPlayer.PlayingState else "Play")

    def toggle_play(self):
        if not self.input_path:
            QMessageBox.warning(self, "No media", "Open a video or audio file first (or drag & drop to the window).")
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def stop(self):
        self.player.stop()

    def seek(self, v: int):
        self.player.setPosition(v)

    def _clamp_inout(self):
        if self.out_ms < self.in_ms:
            self.out_ms = self.in_ms
        self.in_ms = max(0, min(self.in_ms, self.duration_ms))
        self.out_ms = max(0, min(self.out_ms, self.duration_ms))
        self.in_slider.blockSignals(True)
        self.out_slider.blockSignals(True)
        self.in_slider.setValue(self.in_ms)
        self.out_slider.setValue(self.out_ms)
        self.in_slider.blockSignals(False)
        self.out_slider.blockSignals(False)
        self.refresh_inout_label()

    def on_in_slider(self, v: int):
        self.in_ms = v
        self._clamp_inout()

    def on_out_slider(self, v: int):
        self.out_ms = v
        self._clamp_inout()

    def set_in_from_playhead(self):
        self.in_ms = self.player.position()
        self._clamp_inout()

    def set_out_from_playhead(self):
        self.out_ms = self.player.position()
        self._clamp_inout()

    def refresh_inout_label(self):
        self.lbl_inout.setText(f"IN: {ms_to_ts(self.in_ms)}    OUT: {ms_to_ts(self.out_ms)}")

    def on_resize_mode_changed(self, mode: str):
        self.ed_max_side.setEnabled(mode == "Max side...")
        self.refresh_target_label()

    def refresh_target_label(self):
        if not self.has_video:
            self.lbl_dst.setText("Target: Audio export")
            return
        resize_mode = self.cmb_resize.currentText()
        rotate_mode = self.cmb_rotate.currentText()
        max_side = 0
        if resize_mode == "Max side...":
            try:
                max_side = int(self.ed_max_side.text().strip())
            except Exception:
                max_side = 0

        w, h = calc_target_wh(self.src_w, self.src_h, resize_mode, max_side)

        # If rotated 90 deg, swap W/H display
        if rotate_mode in ("90 deg CW", "90 deg CCW") and w and h:
            w, h = h, w

        self.lbl_dst.setText(f"Target: {w} x {h}" if w and h else "Target: -")

    def pick_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Select Output Folder")
        if d:
            self.out_dir.setText(d)

    def open_output_folder(self):
        d = self.out_dir.text().strip()
        if d and os.path.isdir(d):
            os.startfile(d)
        else:
            QMessageBox.warning(self, "Invalid folder", "Output folder does not exist.")

    def export(self):
        if not self.input_path or not os.path.isfile(self.input_path):
            QMessageBox.warning(self, "No input", "Open a video or audio file first.")
            return

        out_dir = self.out_dir.text().strip()
        if not out_dir or not os.path.isdir(out_dir):
            QMessageBox.warning(self, "Invalid folder", "Choose a valid output folder.")
            return

        if self.out_ms <= self.in_ms:
            QMessageBox.warning(self, "Invalid range", "OUT must be greater than IN.")
            return

        raw_name = self.out_name.text().strip()
        name = sanitize_filename(raw_name or "output", fallback="output")
        if raw_name != name:
            self.logln(f"Adjusted file name to valid path: {name}")
            self.out_name.setText(name)
        fmt_key = self.cmb_fmt.currentText()
        ext = FORMATS[fmt_key]["ext"]
        out_path = os.path.join(out_dir, f"{name}.{ext}")
        segments = [(self.in_ms, self.out_ms, out_path)]

        fps_sel = self.cmb_fps.currentText()
        fps = None if fps_sel == "Same as source" else fps_sel
        if not self.has_video:
            fps = None

        resize_mode = self.cmb_resize.currentText()
        max_side = 0
        if self.has_video and resize_mode == "Max side...":
            try:
                max_side = int(self.ed_max_side.text().strip())
            except Exception:
                max_side = 0
            if max_side <= 0:
                QMessageBox.warning(self, "Invalid resize", "Max side must be a positive number (e.g. 512).")
                return

        rotate_mode = self.cmb_rotate.currentText() if self.has_video else "None"

        if self.chk_auto_split.isChecked():
            try:
                parts = int(self.ed_split_parts.text().strip())
            except Exception:
                parts = 0

            if parts < 2:
                QMessageBox.warning(self, "Auto split", "Parts must be 2 or higher.")
                return

            total_ms = self.out_ms - self.in_ms
            if total_ms < parts:
                QMessageBox.warning(self, "Auto split", "Selected range is too short for this many parts.")
                return

            digits = max(2, len(str(parts)))
            segments = []
            for i in range(parts):
                seg_in = self.in_ms + (total_ms * i) // parts
                seg_out = self.in_ms + (total_ms * (i + 1)) // parts
                seg_name = f"{name}_part{str(i + 1).zfill(digits)}.{ext}"
                seg_path = os.path.join(out_dir, seg_name)
                if seg_out > seg_in:
                    segments.append((seg_in, seg_out, seg_path))

            if len(segments) != parts:
                QMessageBox.warning(self, "Auto split", "Could not generate valid segments. Try fewer parts.")
                return

        self._save_settings()
        self.progress.setValue(0)
        self.btn_export.setEnabled(False)
        self.current_segment_count = len(segments)

        cfg = ExportConfig(
            ffmpeg=self.ffmpeg,
            ffprobe=self.ffprobe,
            input_path=self.input_path,
            output_path=out_path,
            in_ms=self.in_ms,
            out_ms=self.out_ms,
            fps=fps,
            fmt_key=fmt_key,
            keep_audio=self.chk_audio.isChecked(),
            resize_mode=resize_mode,
            max_side=max_side,
            rotate_mode=rotate_mode,
            fast_copy=self.chk_fast_copy.isChecked(),
            segments=segments,
            has_video=self.has_video,
            has_audio=self.has_audio,
        )

        self.worker = FFmpegWorker(cfg)
        self.worker.log.connect(self.logln)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.done.connect(self.on_export_done)
        self.worker.start()

    def on_export_done(self, ok: bool, out_path: str, rc: int):
        self.btn_export.setEnabled(True)
        if ok:
            self.progress.setValue(100)
            if self.current_segment_count > 1:
                QMessageBox.information(
                    self,
                    "Done",
                    f"Created {self.current_segment_count} files.\nLast file:\n{out_path}"
                )
            else:
                QMessageBox.information(self, "Done", f"Created file:\n{out_path}")
        else:
            QMessageBox.critical(self, "Failed", f"ffmpeg exited with code: {rc}\nCheck log.")

    def _apply_media_capabilities(self):
        is_video = self.has_video
        self.video.setVisible(is_video)
        self.cmb_resize.setEnabled(is_video)
        self.ed_max_side.setEnabled(is_video and self.cmb_resize.currentText() == "Max side...")
        self.cmb_rotate.setEnabled(is_video)
        self.cmb_fps.setEnabled(is_video)
        self.chk_audio.setEnabled(is_video and self.has_audio)
        if not (is_video and self.has_audio):
            self.chk_audio.setChecked(self.has_audio)

        current_fmt = self.cmb_fmt.currentText()
        self.cmb_fmt.blockSignals(True)
        self.cmb_fmt.clear()
        if is_video:
            self.cmb_fmt.addItems(list(FORMATS.keys()))
        else:
            for key, meta in FORMATS.items():
                if meta["vcodec"] is None and meta["acodec"] is not None:
                    self.cmb_fmt.addItem(key)
        if current_fmt in [self.cmb_fmt.itemText(i) for i in range(self.cmb_fmt.count())]:
            self.cmb_fmt.setCurrentText(current_fmt)
        self.cmb_fmt.blockSignals(False)

def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
