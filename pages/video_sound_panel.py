"""Source selection and asynchronous inspection for the video processing card."""
import os
import shutil
import subprocess

from PyQt5.QtCore import Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtWidgets import (QWidget, QLabel, QPushButton, QComboBox, QSlider,
                             QVBoxLayout, QHBoxLayout, QFileDialog, QSizePolicy)
from styles.style_all import apply_std_button
from utils.video_audio_extract import ExtractCancelled, is_video_file, ffmpeg_bin, _hidden_proc_kwargs
from utils.video_audio_replace import duration, replace_sound


class _Probe(QThread):
    def __init__(self, path, video, parent):
        super().__init__(parent)
        self.path, self.video = path, video
        self.seconds = 0
        self.error = ""

    def run(self):
        try:
            self.seconds = duration(self.path, self.video, self.isInterruptionRequested)
        except Exception as exc:
            self.error = str(exc)


class ReplaceJob(QThread):
    tick = pyqtSignal(int)
    ok = pyqtSignal(str, str, str)
    bad = pyqtSignal(str, str)

    def __init__(self, panel, folder, parent):
        super().__init__(parent)
        self.src = panel.paths[True]
        self.sound = panel.paths[False]
        self.mode = panel.policy.currentData()
        self.volume = panel.volume.value()
        self.folder = folder

    def request_stop(self):
        self.requestInterruption()

    def run(self):
        try:
            dest = replace_sound(self.src, self.sound, self.folder, self.mode, self.volume,
                                 self.tick.emit, self.isInterruptionRequested)
            self.ok.emit(self.src, dest, "")
        except ExtractCancelled:
            self.bad.emit(self.src, "已停下")
        except Exception as exc:
            self.bad.emit(self.src, str(exc) or "换音失败")


class SoundPanel(QWidget):
    changed = pyqtSignal()
    message = pyqtSignal(str)

    def __init__(self, video_filter, parent):
        super().__init__(parent)
        self.video_filter = video_filter
        self.paths = {True: "", False: ""}
        self.seconds = {}
        self.jobs = set()
        self.latest = {}
        self.player = None
        self.preview_proc = None
        self.preview_timer = QTimer(self)
        self.preview_timer.timeout.connect(self._preview_tick)
        self.listen = apply_std_button(QPushButton("试听"))
        self.listen.setEnabled(False)
        self.listen.clicked.connect(self.preview)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        options = QHBoxLayout()
        self.policy = QComboBox()
        for title, key in (("保持视频时长", "keep"), ("循环音频", "loop"),
                           ("取较短时长", "short"), ("音频自动变速", "fit")):
            self.policy.addItem(title, key)
        self.policy.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        options.addWidget(self.policy, 3)
        options.addWidget(QLabel("音量"))
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 200)
        self.volume.setValue(100)
        options.addWidget(self.volume, 2)
        value = QLabel("100%")
        value.setMinimumWidth(value.sizeHint().width())
        self.volume.valueChanged.connect(lambda n: value.setText(f"{n}%"))
        options.addWidget(value)
        layout.addLayout(options)

    def pick(self, video):
        filt = self.video_filter if video else (
            "音频或视频 (*.mp3 *.aac *.m4a *.flac *.wav *.ogg *.opus *.wma *.ac3 *.mka *.mp4 *.mkv *.mov *.avi *.webm *.m4v *.flv *.ts *.wmv);;所有文件 (*.*)")
        path, _ = QFileDialog.getOpenFileName(self, "选择原视频" if video else "选择声音来源", "", filt)
        if path:
            self.select(video, path)

    def drop(self, paths):
        if len(paths) == 2 and not is_video_file(paths[0]) and is_video_file(paths[1]):
            paths = paths[::-1]
        if len(paths) == 2 and is_video_file(paths[0]):
            self.select(True, paths[0])
            self.select(False, paths[1])
        elif len(paths) == 1:
            video = is_video_file(paths[0]) and not self.paths[True]
            self.select(video, paths[0])
        else:
            self.message.emit("请拖入一个文件，或依次拖入原视频和新音频")

    def clear_selection(self, *, include_audio):
        if include_audio:
            self.stop_preview()
            self.listen.setEnabled(False)
        for video in ((True, False) if include_audio else (True,)):
            job = self.latest.pop(video, None)
            if job:
                job.requestInterruption()
            self.paths[video] = ""
            self.seconds.pop(video, None)
        self.changed.emit()

    def select(self, video, path):
        if not video and not self.isEnabled():
            return
        if not video:
            self.stop_preview()
            self.listen.setEnabled(False)
        prior = self.latest.get(video)
        if prior:
            prior.requestInterruption()
        self.paths[video] = path
        self.seconds.pop(video, None)
        job = _Probe(path, video, self)
        self.latest[video] = job
        self.changed.emit()
        self.jobs.add(job)
        job.finished.connect(self._probed)
        job.start()

    def _probed(self):
        job = self.sender()
        self.jobs.discard(job)
        job.deleteLater()
        video = job.video
        if self.latest.get(video) is not job or job.isInterruptionRequested():
            return
        self.latest.pop(video)
        if job.seconds:
            self.seconds[video] = job.seconds
            if not video:
                self.listen.setEnabled(True)
        else:
            self.message.emit(("原视频" if video else "新音频") + "：" + job.error)
        self.changed.emit()

    def _preview_tick(self):
        proc = self.preview_proc
        if proc and proc.poll() is not None:
            self.stop_preview()
            if proc.returncode:
                self.message.emit("试听失败，请检查声音来源和播放设备")

    def preview(self):
        if self.preview_proc:
            self.stop_preview()
            return
        # Use the same decoders as the export path, including for video soundtracks.
        ffmpeg = ffmpeg_bin()
        exe = shutil.which("ffplay", path=os.path.dirname(ffmpeg)) if ffmpeg else None
        exe = exe or shutil.which("ffplay")
        if exe:
            try:
                self.preview_proc = subprocess.Popen(
                    [exe, "-v", "error", "-nodisp", "-autoexit", "-vn", "-ast", "a:0",
                     "-af", f"volume={self.volume.value()/100:.2f}", "-i", self.paths[False]],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    **_hidden_proc_kwargs())
            except OSError:
                pass
            else:
                self.listen.setText("停止")
                self.preview_timer.start(150)
                return
        try:
            from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
            if self.player is None:
                self.player = QMediaPlayer(self)
                self.player.stateChanged.connect(
                    lambda state: self.listen.setText("停止" if state == QMediaPlayer.PlayingState else "试听"))
                self.player.error.connect(lambda _: self.message.emit("试听失败：" + self.player.errorString()))
            if self.player.state() == QMediaPlayer.PlayingState:
                self.stop_preview()
                return
            self.player.setMedia(QMediaContent(QUrl.fromLocalFile(self.paths[False])))
            self.player.play()
        except (ImportError, RuntimeError, OSError) as exc:
            self.message.emit("试听不可用：" + str(exc))

    def stop_preview(self):
        self.preview_timer.stop()
        if self.preview_proc:
            proc, self.preview_proc = self.preview_proc, None
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            self.listen.setText("试听")
        if self.player:
            self.player.stop()

    def hideEvent(self, event):
        self.stop_preview()
        super().hideEvent(event)

    def shutdown(self):
        self.stop_preview()
        for job in self.jobs:
            job.requestInterruption()
        for job in self.jobs:
            job.wait()
