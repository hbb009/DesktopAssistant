"""Local video cache browser. The list follows the cache while this page is open."""
from styles.action_buttons import mark_action, refresh_delete_icon, square_delete_button
import os
import time
from threading import Event
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import (Qt, QObject, QRunnable, QThreadPool, QTemporaryDir,
                          QUrl, QSize, QTimer, QItemSelectionModel, pyqtSignal)
from PyQt5.QtGui import QPixmap, QDesktopServices, QIcon, QPainter, QPainterPath, QPen, QColor
from PyQt5.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QCheckBox, QLabel, QTableWidget, QTableWidgetItem, QAbstractItemView,
    QHeaderView, QMessageBox, QApplication, QSizePolicy)

from styles.style_all import theme, tk
from utils.chrome_cache import scan, thumbnail, export_clip, delete_clip, CacheWatch


class _CacheNote(QLabel):
    """只在绘制时缩短长路径，提示和无障碍文本仍使用完整内容。"""

    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(32)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def clear(self):
        self.setText("")

    def paintEvent(self, event):
        rect = self.contentsRect()
        text = self.text().replace("\n", " ").replace("\r", " ")
        short = self.fontMetrics().elidedText(text, Qt.ElideMiddle, rect.width())
        if short == self.text():
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, short)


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


def _pixels(clip):
    try:
        width, height = clip.resolution.lower().split("x")
        return int(width) * int(height)
    except ValueError:
        return 0


class ChromeCachePanel(QFrame):
    def __init__(self, home):
        super().__init__()
        self.home = home
        self.setObjectName("HomeQueue")
        self._mode = None
        self._gen = 0
        self._pending = None
        self._refresh_after = False
        self._watch = CacheWatch()
        self._spin_next = False
        self._images = {}
        self._metadata = {}
        self._thumb_gen = 0
        self._thumb_stop = Event()
        self._scan_stop = Event()
        self._retry_at = 0
        self._retry_delay = 2
        self._shown = None
        self.saved_paths = {}
        self.exporting = None
        self.clips = []
        self._groups = {}
        self._profile_key = None
        self.temp = QTemporaryDir()
        self.previews = {}
        self._recheck_at = time.monotonic() + 20
        self._poll = QTimer(self)
        self._poll.setInterval(1000)
        self._poll.timeout.connect(self._poll_cache)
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
        self.only_x.toggled.connect(lambda *_: self.apply_filter(scroll_top=True))
        top.addWidget(self.only_x)
        self.deleting = None
        self.note = _CacheNote()
        self.note.setObjectName("HomeHint")
        self.note.setProperty("showFullPath", True)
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
        table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        table.horizontalHeader().setMinimumHeight(32)
        table.horizontalHeader().setMinimumSectionSize(72)
        table.setHorizontalHeaderLabels(["预览", "缓存时间 / 来源", "时长", "分辨率", "大小", "状态", "操作"])
        table.verticalHeader().hide()
        table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        table.verticalHeader().setDefaultSectionSize(62)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setTextElideMode(Qt.ElideRight)
        table.setShowGrid(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        table.setColumnWidth(0, 86)
        table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Fixed)
        table.setColumnWidth(6, 96)
        layout.addWidget(table, 1)
        self.refresh.clicked.connect(lambda: self.reload())
        self.profile.currentIndexChanged.connect(lambda *_: self.reload())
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
            QPushButton:enabled:focus {{border-color:{focus};}}
            QPushButton:disabled {{background:rgba(128,138,154,24);}}
        """)
        self._refresh_icon()
        head, ink, line, _hover, selected, danger = (
            ("#353b46", "#dce6f6", "#3a404a", "#303640", "#3a506d", "#ffaaa9")
            if dark else
            ("#edf2f9", "#344962", "#e5eaf1", "#f3f7fc", "#dceafe", "#b1353c"))
        self.table.setStyleSheet(f"""
            QTableWidget#ChromeClips {{background:transparent;color:{tk('text')};
                border:none;outline:none;font-size:13px;selection-background-color:{selected};
                selection-color:{tk('text_strong')};}}
            QHeaderView, QHeaderView::section, QTableCornerButton::section {{
                background:{head};color:{ink};border:none;font-size:12px;font-weight:600;}}
            QHeaderView::section {{padding:6px 0;border-bottom:1px solid {line};}}
            QTableWidget::item {{border:none;border-bottom:1px solid {line};padding:0;}}
            QTableWidget::item:selected {{background:{selected};color:{tk('text_strong')};}}
            QPushButton#SaveClip {{background:#2466c4;color:white;border:none;
                padding:0;font-size:13px;border-radius:6px;}}
            QPushButton#SaveClip:hover {{background:#3179dd;}}
            QPushButton#SaveClip:pressed {{background:#17478f;}}
            QPushButton#SaveClip:disabled {{background:{head};color:{ink};}}
            QPushButton#RemoveClip {{color:{danger};background:transparent;border:none;
                padding:0;border-radius:6px;min-width:28px;max-width:28px;
                min-height:28px;max-height:28px;}}
            QPushButton#RemoveClip:hover {{background:rgba(222,93,93,30);}}
            QPushButton#RemoveClip:disabled {{background:transparent;}}
        """)
        for button in self.table.findChildren(QPushButton, "RemoveClip"):
            refresh_delete_icon(button)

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
        if 0 <= row < len(self.clips) and column < 6 and not self.busy and not self.clips[row].status:
            self.table.clearSelection()
            self.table.selectRow(row)
            self.extract(row, preview=True)

    def remove_row(self, clip):
        if self.busy:
            return
        clip = next((c for c in self.clips if self._identity(c) == self._identity(clip)), None)
        if clip is None:
            return
        root = self.profile.currentData()
        if not root:
            return
        variants = tuple(self._groups[clip.source, clip.media_id])
        qualities = dict.fromkeys(c.resolution for c in sorted(variants, key=_pixels, reverse=True))
        labels = "、".join(qualities)
        reply = QMessageBox.question(
            self, "删除全部画质的缓存",
            f"永久删除此视频全部画质的独立缓存文件？\n{clip.source} · {clip.seconds:.1f} 秒\n{labels}"
            "\n请先完全退出 Chrome。其他视频、共用数据块和已保存的视频会保留。"
            "\n再次播放时 Chrome 可能重新缓存。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes or self.busy or self.profile.currentData() != root:
            return
        self.deleting = variants
        self.note.setText("正在核对并删除缓存…")
        self.start(lambda send: delete_clip(root, clip, variants=variants))

    def apply_filter(self, scroll_top=False):
        self.table.clearSelection()
        only_x = self.only_x.isChecked()
        for row, clip in enumerate(self.clips):
            self.table.setRowHidden(row, only_x and clip.source.lower() not in
                                    ("x", "x.com", "twitter.com", "video.twimg.com"))
        if scroll_top:
            self.table.scrollToTop()
        self.summary()
        self.buttons()

    def summary(self):
        if any(not self.table.isRowHidden(row) for row in range(len(self.clips))):
            if self.note.text().startswith("暂无") or self.note.text().startswith("正在读取"):
                self.note.clear()
            return
        if self.only_x.isChecked():
            self.note.setText("暂无 X 视频缓存，取消勾选可查看全部。")
        else:
            self.note.setText("暂无记录。在 Chrome 播放视频后会自动出现。")

    def showEvent(self, event):
        super().showEvent(event)
        self._poll.start()
        if self.profile.count() == 0:
            if not event.spontaneous():
                self.reload()
            return
        path = self.profile.currentData()
        token = self._cache_token(path) if path else None
        if self._mode is None and (token != self._watch.token or time.monotonic() >= self._recheck_at):
            self.reload(auto=True)

    def hideEvent(self, event):
        self._poll.stop()
        super().hideEvent(event)

    @property
    def busy(self):
        return self._mode not in (None, "scan")

    def save_folder(self):
        video = getattr(getattr(self.home, "main", None), "page_douyin", None)
        edit = getattr(getattr(video, "page_other", None), "save_edit", None)
        return (edit.text().strip() if edit else "") or str(Path.home() / "Downloads")

    def buttons(self):
        self.only_x.setEnabled(bool(self.clips) and not self.busy)
        for w in (self.profile, self.refresh):
            w.setEnabled(not self.busy)

        for row, clip in enumerate(self.clips):
            cell = self.table.cellWidget(row, 6)
            if cell is not None:
                self._sync_play(cell, clip)
        for name in ("SaveClip", "RemoveClip"):
            for button in self.table.findChildren(QPushButton, name):
                button.setEnabled(not self.busy)

    def _cache_token(self, path):
        try:
            folder = Path(path)
            stat = (folder / "data_1").stat()
            # 外部分片文件的创建和删除可能早于索引文件更新时间的变化。
            directory_stamp = folder.stat().st_mtime_ns
        except OSError:
            return None
        return (str(folder), stat.st_mtime_ns, stat.st_size, directory_stamp)

    def _poll_cache(self):
        if self._mode or QApplication.activeModalWidget():
            return
        path = self.profile.currentData()
        now = time.monotonic()
        if now < self._retry_at:
            return
        token = self._cache_token(path) if path else None
        if token is None:
            self._retry_at = now + 5
            self.reload()
            return
        # Chrome 持续打开或原地补写时，目录和 data_1 的修改时间可能都没变化。
        if self._retry_at or self._watch.due(token, now) or now >= self._recheck_at:
            self.reload(auto=True)

    def _occupy(self, fn, mode):
        # 扫描会逐个探测完整文件。保存和预览直接开始，进行中的扫描结果作废。
        if self._mode is None or (self._mode == "scan" and mode != "scan"):
            if self._mode == "scan":
                self._scan_stop.set()
                self._stop_spin()
            self._run(fn, mode)
            return
        if mode == "scan":
            return
        self._pending = (fn, mode)

    def _run(self, fn, mode):
        self._mode = mode
        self._gen += 1
        gen = self._gen
        if mode == "scan":
            if self._spin_next:
                self._scan_timer.start()
                self._refresh_icon()
        else:
            self.buttons()
        job = Job(fn)
        job.events.update.connect(lambda result, g=gen: self._on_update(g, result))
        job.events.done.connect(lambda result, g=gen, m=mode: self._on_done(g, m, result))
        QThreadPool.globalInstance().start(job)

    def _stop_spin(self):
        if self._scan_timer.isActive():
            self._scan_timer.stop()
            self._scan_angle = 0
            self._refresh_icon()

    def _start_pending(self):
        if not self._pending or self._mode is not None:
            return
        fn, mode = self._pending
        self._pending = None
        self._run(fn, mode)

    def start(self, fn):
        self._occupy(fn, "work")

    def reload(self, auto=False):
        if self.busy:
            if not auto:
                self._refresh_after = True
            return
        if not auto:
            self._fill_profiles()
            if self.profile.currentText() != self._profile_key:
                self._watch.ack(None)
                self._apply_clips([])
                self._scan_stop.set()
        self._spin_next = not auto
        if self._mode:
            if not auto:
                self._refresh_after = True
            return
        self._scan_current()

    def _fill_profiles(self):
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

    def _scan_current(self):
        path = self.profile.currentData()
        if not path:
            self._watch.ack(None)
            self.note.setText("未找到支持的 Chrome 缓存，请先在 Chrome 播放视频。")
            return
        if not self.clips:
            self.note.setText("正在读取本地缓存…")
        self._scan_stop = stop = Event()
        self._occupy(lambda send: self._load(send, path, stop), "scan")

    def _load(self, send, path, stop):
        if not path:
            return None
        token = self._cache_token(path)
        clips = scan(path, cancelled=stop.is_set, metadata=self._metadata)
        if stop.is_set():
            return
        # 按同一视频最近一次缓存时间排列。
        clips.sort(key=lambda clip: -clip.stamp)
        send(("clips", path, token, clips))
        return None

    def _on_update(self, gen, result):
        if gen != self._gen or not isinstance(result, tuple) or result[0] != "clips":
            return
        _kind, path, token, clips = result
        if path != self.profile.currentData() or self._scan_stop.is_set():
            return
        self._retry_at, self._retry_delay = 0, 2
        if self.note.text().startswith(("读取失败", "扫描失败", "未找到支持", "正在核对")):
            self.note.clear()
        self._watch.ack(token)
        self._recheck_at = time.monotonic() + 20
        self._apply_clips(clips)
        self.summary()

    def _latest_stamp(self, clip):
        # 排序、显示和刷新都取整组最近时间，画质和操作仍指向最高分辨率。
        return max(c.stamp for c in self._groups[clip.source, clip.media_id])

    def _row_sig(self, clips):
        return tuple((c.source, c.media_id, c.resolution, c.extension, c.codec, c.status,
                      c.size, round(c.seconds, 2), int(self._latest_stamp(c)),
                      c.media_version, bool(c.image)) for c in clips)

    def _identity(self, clip):
        return (clip.source, clip.media_id, clip.resolution, clip.extension, clip.codec)

    def _apply_clips(self, clips):
        profile = self.profile.currentText()
        profile_changed = profile != self._profile_key
        self._profile_key = profile
        # 固定规则：仅显示最高分辨率，缺片也不降级。只有像素数相同时才比较完整性和大小。
        groups = {}
        for clip in clips:
            key = (clip.source, clip.media_id)
            groups.setdefault(key, []).append(clip)
        self._groups = groups
        clips = [max(group, key=lambda c: (_pixels(c), not c.status, c.size))
                 for group in groups.values()]
        sig = (profile, self._row_sig(clips))
        if sig == self._shown:
            self.clips = clips
            # 文件可能已在资源管理器中移走，缓存本身没有变化。
            for row, clip in enumerate(clips):
                if self.clip_key(clip) in self.saved_paths:
                    self._sync_status(row, clip)
            return
        same_rows = bool(clips) and list(groups) == [(c.source, c.media_id) for c in self.clips]
        if same_rows:
            self._shown = sig
            old, self.clips = self.clips, clips
            for row, clip in enumerate(clips):
                self._patch_row(row, clip)
            if profile_changed or any(self._thumb_key(a) != self._thumb_key(b) for a, b in zip(old, clips)):
                self._start_thumbs(clips)
            elif any(self.table.cellWidget(row, 0) is None and (b.image or (a.size, a.status) != (b.size, b.status))
                     for row, (a, b) in enumerate(zip(old, clips))):
                self._start_thumbs(clips, missing_only=True)
            return
        bar = self.table.verticalScrollBar()
        scroll = bar.value()
        selected = {self._identity(self.clips[row])
                    for row in {index.row() for index in self.table.selectionModel().selectedRows()}
                    if 0 <= row < len(self.clips)}
        self._shown = sig
        self.clips = clips
        self.table.setRowCount(len(clips))
        for row, c in enumerate(clips):
            self.table.removeCellWidget(row, 5)
            cell = QFrame()
            line = QHBoxLayout(cell)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            line.addStretch(1)
            play = QPushButton("播放")
            play.setObjectName("PlayClip")
            # 52×28 放不下全局左右 14px，汉字会被切掉。只上移 1px。
            play.setStyleSheet("QPushButton#PlayClip{padding:0;font-size:13px;}")
            mark_action(play)
            play.setFocusPolicy(Qt.TabFocus)
            play.setFixedSize(52, 28)
            play.clicked.connect(lambda checked=False, r=row: self.extract(r, preview=True))
            line.addWidget(play, 0, Qt.AlignVCenter)
            delete = square_delete_button("RemoveClip")
            delete.setEnabled(not self.busy)
            delete.clicked.connect(lambda checked=False, r=row: self.remove_row(self.clips[r]))
            line.addWidget(delete, 0, Qt.AlignVCenter)
            line.addStretch(1)
            self.table.setCellWidget(row, 6, cell)
            self._patch_row(row, c)
        self.apply_filter()
        selection = self.table.selectionModel()
        for row, clip in enumerate(clips):
            if self._identity(clip) in selected:
                selection.select(self.table.model().index(row, 0),
                                 QItemSelectionModel.Select | QItemSelectionModel.Rows)
        bar.setValue(min(scroll, bar.maximum()))
        self._start_thumbs(clips)

    def _cell(self, row, col, text, blocked):
        item = self.table.item(row, col)
        if item is None:
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignCenter)
            if blocked:
                item.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(row, col, item)
            return
        if item.text() != text:
            item.setText(text)
        selectable = bool(item.flags() & Qt.ItemIsSelectable)
        if blocked and selectable:
            item.setFlags(Qt.ItemIsEnabled)
        elif not blocked and not selectable:
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)

    def _patch_row(self, row, clip):
        when = datetime.fromtimestamp(self._latest_stamp(clip)).strftime("%m-%d %H:%M:%S")
        source = clip.source if len(clip.source) <= 16 else "…" + clip.source[-15:]
        blocked = bool(clip.status)
        self._cell(row, 0, "—", blocked)
        self._cell(row, 1, f"{when}\n{source}", blocked)
        self._cell(row, 2, f"{clip.seconds:.1f} 秒", blocked)
        self._cell(row, 3, clip.resolution.replace("x", " × "), blocked)
        self._cell(row, 4, f"{clip.size / 1048576:.2f} MB", blocked)
        self._sync_status(row, clip)
        cell = self.table.cellWidget(row, 6)
        self._sync_play(cell, clip)
        delete = cell.findChild(QPushButton, "RemoveClip")
        delete.setAccessibleName(f"删除全部画质的缓存 {when} {source}")

    def _sync_play(self, cell, clip):
        button = cell.findChild(QPushButton, "PlayClip")
        ready = not self.busy and not clip.status
        button.setEnabled(ready)
        button.setCursor(Qt.PointingHandCursor if ready else Qt.ArrowCursor)
        button.setToolTip(clip.status or "使用默认播放器播放缓存视频")

    def _sync_status(self, row, clip):
        item = self.table.item(row, 5)
        if item is not None:
            item.setToolTip("")
        if clip.status:
            self.table.removeCellWidget(row, 5)
            self._cell(row, 5, clip.status, True)
            return
        path = self.saved_paths.get(self.clip_key(clip))
        saved = bool(path and path.is_file())
        button = self.table.cellWidget(row, 5)
        text = item.text() if item else ""
        if saved and text == "已保存" and button is None:
            self._cell(row, 5, "已保存", False)
            item.setToolTip(str(path))
            return
        if not saved and text == "" and button is not None:
            self._cell(row, 5, "", False)
            return
        self._cell(row, 5, "", False)
        self.show_save_status(row, clip)

    def _thumb_key(self, clip):
        return (self.profile.currentText(),) + self._identity(clip) + (clip.media_version[0],)

    def _paint_thumb(self, row, data):
        pix = QPixmap()
        pix.loadFromData(data)
        label = QLabel()
        label.setAlignment(Qt.AlignCenter)
        label.setPixmap(pix.scaled(82, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.table.setCellWidget(row, 0, label)

    def _start_thumbs(self, clips, missing_only=False):
        self._thumb_stop.set()
        self._thumb_stop = stop = Event()
        self._thumb_gen += 1
        gen = self._thumb_gen
        missing = []
        for row, clip in enumerate(clips):
            if missing_only and self.table.cellWidget(row, 0) is not None:
                continue
            self.table.removeCellWidget(row, 0)
            key = self._thumb_key(clip)
            image = self._images.get(key)
            if image:
                self._paint_thumb(row, image)
            else:
                missing.append((row, clip, key))
        if not missing:
            return

        def load(send):
            for row, clip, key in missing:
                if stop.is_set():
                    break
                try:
                    image = thumbnail(clip)
                except Exception:
                    continue
                if image:
                    send((gen, row, key, image))
            return None

        job = Job(load)
        job.events.update.connect(self._on_thumb)
        QThreadPool.globalInstance().start(job)

    def _on_thumb(self, result):
        gen, row, key, data = result
        if gen != self._thumb_gen or not 0 <= row < len(self.clips):
            return
        if self._thumb_key(self.clips[row]) != key:
            return
        if len(self._images) >= 512 and key not in self._images:
            self._images.pop(next(iter(self._images)))
        self._images[key] = data
        self._paint_thumb(row, data)

    def clip_key(self, clip):
        return (self.profile.currentText(), self._identity(clip), clip.size, clip.media_version)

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
        button.setStyleSheet("QPushButton#SaveClip{padding:0;font-size:13px;}")
        mark_action(button)
        # 鼠标点击不转移焦点，避免 Qt 自动滚回表格原来的 currentIndex。
        button.setFocusPolicy(Qt.TabFocus)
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

    def _on_done(self, gen, mode, result):
        if gen != self._gen:
            return
        self._mode = None
        if mode == "scan":
            self._stop_spin()
            if isinstance(result, Exception) and not self._scan_stop.is_set():
                self._retry_at = time.monotonic() + self._retry_delay
                self._retry_delay = min(30, self._retry_delay * 2)
                self.note.setText("读取失败，请退出 Chrome 后再试。" if isinstance(result, PermissionError)
                                  else f"扫描失败：{result}")
            self.buttons()
            self._finish_idle()
            return
        self.buttons()
        if self.deleting is not None:
            variants, self.deleting = self.deleting, None
            if isinstance(result, Exception):
                QMessageBox.warning(self, "缓存删除失败", str(result))
            else:
                for clip in variants:
                    self.previews.pop(self.clip_key(clip), None)
                    self._images.pop(self._thumb_key(clip), None)
                QMessageBox.information(self, "缓存已删除", f"已清除该视频全部画质的独立缓存，共 {result:,} 字节。")
            self._refresh_after = False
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
                self.note.setText(f"已保存到 {result}")
        self._finish_idle()

    def _finish_idle(self):
        if self._mode is not None:
            return
        if self._pending:
            self._start_pending()
            return
        if self._refresh_after:
            self._refresh_after = False
            self.reload()
