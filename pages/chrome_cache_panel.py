"""Local, on-demand video cache browser."""
import os
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import (Qt, QObject, QRunnable, QThreadPool, QTemporaryDir,
                          QUrl, QSize, QTimer, pyqtSignal)
from PyQt5.QtGui import QPixmap, QDesktopServices, QIcon, QPainter, QPainterPath, QPen, QColor
from PyQt5.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QCheckBox, QLabel, QTableWidget, QTableWidgetItem, QAbstractItemView,
    QHeaderView, QMessageBox)

from styles.style_all import theme, tk
from utils.chrome_cache import scan, thumbnail, export_clip, delete_clip


class Events(QObject):
    update = pyqtSignal(object)
    done = pyqtSignal(object)


class Job(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.events = Events()
        self.fn = fn

    def run(self):
        try:
            result = self.fn(self.events.update.emit)
        except Exception as exc:
            result = exc
        self.events.done.emit(result)


class ChromeCachePanel(QFrame):
    def __init__(self, home):
        super().__init__()
        self.home = home
        self.setObjectName("HomeQueue")
        self.busy = False
        self.saved_paths = {}
        self.exporting = None
        self.clips = []
        self.temp = QTemporaryDir()
        self.previews = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        top = QHBoxLayout()
        layout.addLayout(top)
        top.addWidget(QLabel("视频缓存"))
        self.profile = QComboBox()
        self.profile.setMinimumWidth(110)
        self.profile.hide()
        top.addWidget(self.profile)
        self.only_x = QCheckBox("仅看 X")
        self.only_x.setCursor(Qt.PointingHandCursor)
        self.only_x.toggled.connect(self.apply_filter)
        top.addWidget(self.only_x)
        self.deleting = None
        self.note = QLabel()
        self.note.setObjectName("HomeHint")
        self.note.setWordWrap(True)
        top.addWidget(self.note, 1)
        self.refresh = QPushButton()
        self.refresh.setAccessibleName("重新扫描")
        self.refresh.setToolTip("重新扫描")
        self.refresh.setCursor(Qt.PointingHandCursor)
        self.refresh.setFixedSize(32, 32)
        self.refresh.setIconSize(QSize(20, 20))
        self._scan_angle = 0
        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(50)
        self._scan_timer.timeout.connect(self._advance_refresh)
        top.addWidget(self.refresh, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.table = table = QTableWidget(0, 7)
        table.setObjectName("ChromeClips")
        table.setFrameShape(QFrame.NoFrame)
        table.horizontalHeader().setHighlightSections(False)
        table.horizontalHeader().setMinimumHeight(32)
        table.horizontalHeader().setMinimumSectionSize(58)
        table.setHorizontalHeaderLabels(["预览", "缓存时间 / 来源", "时长", "分辨率", "大小", "状态", "操作"])
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(62)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setShowGrid(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        table.setColumnWidth(0, 86)
        table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Fixed)
        table.setColumnWidth(6, 62)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        layout.addWidget(table, 1)
        self.refresh.clicked.connect(self.reload)
        self.profile.currentIndexChanged.connect(self.reload)
        table.cellDoubleClicked.connect(self.preview_row)
        theme.changed.connect(self.restyle)
        self.restyle()
        self.buttons()

    def restyle(self, *_):
        dark = theme.is_dark
        self.only_x.setStyleSheet(f"QCheckBox {{color:{tk('text')}; spacing:5px; font-size:13px;}}")
        base, hover, pressed, focus = (
            ("#25364c", "#365e89", "#153254", "#90c7ff") if dark else
            ("#edf4ff", "#c6dfff", "#91bdf5", "#175ba8"))
        self.refresh.setStyleSheet(f"""
            QPushButton {{padding:0;border:1px solid transparent;border-radius:8px;background:{base};}}
            QPushButton:enabled:hover {{background:{hover};border-color:{focus};}}
            QPushButton:enabled:pressed {{background:{pressed};border-color:{focus};}}
            QPushButton:enabled:focus {{border:2px solid {focus};}}
            QPushButton:disabled {{background:rgba(128,138,154,24);}}
        """)
        self._refresh_icon()
        head, ink, line, hover, selected, danger = (
            ("#353b46", "#dce6f6", "#3a404a", "#303640", "#3a506d", "#ffaaa9")
            if dark else
            ("#edf2f9", "#344962", "#e5eaf1", "#f3f7fc", "#dceafe", "#b1353c"))
        self.table.setStyleSheet(f"""
            QTableWidget#ChromeClips {{background:transparent;color:{tk('text')};
                border:none;outline:none;font-size:13px;selection-background-color:{selected};
                selection-color:{tk('text_strong')};}}
            QHeaderView, QHeaderView::section, QTableCornerButton::section {{
                background:{head};color:{ink};border:none;font-size:12px;font-weight:600;}}
            QHeaderView::section {{padding:5px 3px;border-bottom:1px solid {line};}}
            QTableWidget::item {{border:none;border-bottom:1px solid {line};}}
            QTableWidget::item:hover {{background:{hover};}}
            QTableWidget::item:selected {{background:{selected};color:{tk('text_strong')};}}
            QPushButton#SaveClip {{background:#2466c4;color:white;border:none;
                padding:0;font-size:13px;border-radius:6px;}}
            QPushButton#SaveClip:hover {{background:#3179dd;}}
            QPushButton#SaveClip:pressed {{background:#17478f;}}
            QPushButton#SaveClip:disabled {{background:{head};color:{ink};}}
            QPushButton#RemoveClip {{color:{danger};background:transparent;border:none;
                padding:0;font-size:12px;border-radius:6px;}}
            QPushButton#RemoveClip:hover {{background:rgba(222,93,93,30);}}
        """)

    def _advance_refresh(self):
        self._scan_angle = (self._scan_angle + 18) % 360
        self._refresh_icon()

    def _refresh_icon(self):
        scanning = self._scan_timer.isActive()
        if scanning:
            color = "#5eead4" if theme.is_dark else "#007568"
        else:
            color = "#b5dcff" if theme.is_dark else "#104d98"
        icon = QPixmap(40, 40)
        icon.setDevicePixelRatio(2)
        icon.fill(Qt.transparent)
        painter = QPainter(icon)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(color), 1.9,
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.translate(10, 10)
        painter.rotate(self._scan_angle)
        arrow = QPainterPath()
        arrow.moveTo(-7, -1.5)
        arrow.cubicTo(-5.5, -8, 3, -9.2, 7, -3)
        arrow.lineTo(7, -7)
        arrow.moveTo(7, -3)
        arrow.lineTo(3, -3)
        painter.drawPath(arrow)
        painter.rotate(180)
        painter.drawPath(arrow)
        painter.end()
        result = QIcon(icon)
        if scanning:
            result.addPixmap(icon, QIcon.Disabled)
        self.refresh.setIcon(result)

    def preview_row(self, row, column):
        if column < 6 and not self.busy and not self.clips[row].status:
            self.table.clearSelection()
            self.table.selectRow(row)
            self.extract(row, preview=True)

    def remove_row(self, clip):
        if self.busy or not any(c is clip for c in self.clips):
            return
        root = self.profile.currentData()
        if not root:
            return
        reply = QMessageBox.question(
            self, "删除视频缓存",
            f"永久删除 {clip.source} · {clip.resolution} · {clip.seconds:.1f} 秒的独立缓存文件？"
            "\n请先完全退出 Chrome。共用数据块、其他画质和已保存的视频会保留。"
            "\n再次播放时 Chrome 可能重新缓存。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        self.deleting = clip
        self.note.setText("正在核对并删除缓存…")
        self.start(lambda send: delete_clip(root, clip))

    def apply_filter(self):
        self.table.clearSelection()
        only_x = self.only_x.isChecked()
        for row, clip in enumerate(self.clips):
            self.table.setRowHidden(row, only_x and clip.source.lower() not in
                                    ("x", "x.com", "twitter.com", "video.twimg.com"))
        self.table.scrollToTop()
        self.summary()
        self.buttons()

    def summary(self):
        if any(not self.table.isRowHidden(row) for row in range(len(self.clips))):
            self.note.clear()
        elif self.only_x.isChecked():
            self.note.setText("暂无 X 视频缓存，取消勾选可查看全部。")
        else:
            self.note.setText("暂无记录，请完整播放视频后重新扫描。")

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self.reload()

    def save_folder(self):
        video = getattr(self.home.main, "page_douyin", None)
        edit = getattr(getattr(video, "page_other", None), "save_edit", None)
        return (edit.text().strip() if edit else "") or str(Path.home() / "Downloads")

    def buttons(self):
        self.only_x.setEnabled(bool(self.clips) and not self.busy)
        for w in (self.profile, self.refresh):
            w.setEnabled(not self.busy)

        for name in ("SaveClip", "RemoveClip"):
            for button in self.table.findChildren(QPushButton, name):
                button.setEnabled(not self.busy)

    def start(self, fn):
        self.busy = True
        self.buttons()
        job = Job(fn)
        job.events.update.connect(self.update_result)
        job.events.done.connect(self.finish)
        QThreadPool.globalInstance().start(job)

    def reload(self):
        if self.busy:
            return
        root = Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/User Data"
        previous = self.profile.currentText()
        self.profile.blockSignals(True)
        self.profile.clear()
        for name in ["Default"] + sorted(d.name for d in root.glob("Profile *")):
            path = root / name / "Cache/Cache_Data"
            if (path / "data_1").is_file():
                self.profile.addItem(name, path)
        self.profile.setCurrentText(previous)
        self.profile.blockSignals(False)
        self.profile.setVisible(self.profile.count() > 1)
        self.table.setRowCount(0)
        self.clips = []
        self.buttons()
        path = self.profile.currentData()
        if not path:
            self.note.setText("未找到支持的 Chrome 缓存，请先在 Chrome 播放视频。")
            return
        self.note.setText("正在读取本地缓存…")


        def load(send):
            clips = scan(path)
            # 同一媒体的不同画质按最近缓存时间成组，完整版本优先。
            latest = {}
            for c in clips:
                group = (c.source, c.media_id)
                latest[group] = max(latest.get(group, 0), c.stamp)
            clips.sort(key=lambda c: (-latest[c.source, c.media_id], c.media_id,
                                      bool(c.status), -c.size))
            send(clips)
            for row, clip in enumerate(clips):
                try:
                    image = thumbnail(clip)
                except Exception:
                    continue
                if image:
                    send((row, image))
            return None

        self._scan_timer.start()
        self._refresh_icon()
        self.start(load)

    def update_result(self, result):
        if isinstance(result, str):
            self.note.setText(result)
        elif isinstance(result, tuple):
            row, data = result
            pix = QPixmap()
            pix.loadFromData(data)
            label = QLabel()
            label.setAlignment(Qt.AlignCenter)
            label.setPixmap(pix.scaled(82, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.table.setCellWidget(row, 0, label)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        else:
            self.clips = result
            self.table.setRowCount(len(result))
            for row, c in enumerate(result):
                time_text = datetime.fromtimestamp(c.stamp).strftime("%m-%d %H:%M:%S")
                source = c.source if len(c.source) <= 16 else "…" + c.source[-15:]
                fields = ["—", f"{time_text}\n{source}",
                          f"{c.seconds:.1f} 秒", c.resolution.replace("x", " × "),
                          f"{c.size / 1048576:.2f} MB", c.status or ""]
                for col, value in enumerate(fields):
                    item = QTableWidgetItem(value)
                    item.setTextAlignment(Qt.AlignCenter)
                    if c.status:
                        item.setFlags(Qt.ItemIsEnabled)
                    self.table.setItem(row, col, item)
                if not c.status:
                    self.show_save_status(row, c)
                cell = QFrame()
                line = QHBoxLayout(cell)
                line.setContentsMargins(4, 0, 4, 0)
                delete = QPushButton("删除")
                delete.setObjectName("RemoveClip")
                delete.setAccessibleName(f"删除独立缓存 {fields[1]} {fields[3]}")
                delete.setCursor(Qt.PointingHandCursor)
                delete.setFixedHeight(28)
                delete.setEnabled(not self.busy)
                delete.clicked.connect(lambda checked=False, clip=c: self.remove_row(clip))
                line.addWidget(delete)
                self.table.setCellWidget(row, 6, cell)
            self.apply_filter()

    def clip_key(self, clip):
        return (self.profile.currentText(), clip.source, clip.media_id,
                clip.resolution, clip.size, clip.extension)

    def show_save_status(self, row, clip):
        item = self.table.item(row, 5)
        path = self.saved_paths.get(self.clip_key(clip))
        if path and path.is_file():
            self.table.removeCellWidget(row, 5)
            item.setText("已保存")
            item.setToolTip(str(path))
            return
        cell = QFrame()
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(2, 0, 2, 0)
        button = QPushButton("保存")
        button.setObjectName("SaveClip")
        button.setFixedSize(52, 28)
        button.setCursor(Qt.PointingHandCursor)
        button.setEnabled(not self.busy)
        button.clicked.connect(lambda checked=False: self.extract(row))
        layout.addWidget(button, 0, Qt.AlignCenter)
        self.table.setCellWidget(row, 5, cell)

    def extract(self, row, preview=False):
        if self.busy or not 0 <= row < len(self.clips):
            return
        clip = self.clips[row]
        if clip.status:
            return
        if preview:
            if not self.temp.isValid():
                self.note.setText("无法创建临时预览目录")
                return
            path = self.previews.get(self.clip_key(clip))
            if path and path.is_file():
                self.play(path)
                return
        folder = self.temp.path() if preview else self.save_folder()
        self.exporting = (row, preview)
        self.note.setText("正在生成预览…" if preview else "正在保存…")
        self.start(lambda send: export_clip(clip, folder))

    def play(self, path):
        ok = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self.note.setText("已打开临时预览" if ok else "无法启动默认播放器")

    def finish(self, result):
        if self._scan_timer.isActive():
            self._scan_timer.stop()
            self._scan_angle = 0
            self._refresh_icon()
        self.busy = False
        self.buttons()
        if self.deleting is not None:
            clip, self.deleting = self.deleting, None
            if isinstance(result, Exception):
                QMessageBox.warning(self, "缓存删除失败", str(result))
            else:
                self.previews.pop(self.clip_key(clip), None)
                QMessageBox.information(self, "缓存已删除", f"已删除 {result:,} 字节独立缓存文件。")
            self.reload()
            return
        if self.exporting is not None:
            row, preview = self.exporting
            self.exporting = None
            clip = self.clips[row]
            key = self.clip_key(clip)
            if isinstance(result, Exception):
                self.note.setText(("预览失败：" if preview else "保存失败：") + str(result))
            elif preview:
                self.previews[key] = result
                self.play(result)
            else:
                self.saved_paths[key] = result
                self.show_save_status(row, clip)
                self.note.clear()
            return
        if isinstance(result, Exception):
            self.note.setText("读取失败，请退出 Chrome 后重新扫描。" if isinstance(result, PermissionError)
                              else f"扫描失败：{result}")
