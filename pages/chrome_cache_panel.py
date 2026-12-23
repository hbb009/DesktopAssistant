"""Local, on-demand video cache browser."""
import os
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import (Qt, QObject, QRunnable, QThreadPool, QTemporaryDir,
                          QUrl, QSettings, QSize, pyqtSignal)
from PyQt5.QtGui import QPixmap, QDesktopServices, QIcon, QPainter, QPainterPath, QPen, QColor
from PyQt5.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QCheckBox, QLabel, QTableWidget, QTableWidgetItem, QAbstractItemView,
    QHeaderView, QLineEdit, QFileDialog, QMessageBox)

from utils.app_paths import records_file
from styles.style_all import theme, tk
from utils.chrome_cache import scan, thumbnail, export_clip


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
        self.busy = self.started = False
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
        top.addWidget(self.profile)
        self.only_x = QCheckBox("仅看 X")
        self.only_x.setCursor(Qt.PointingHandCursor)
        self.only_x.toggled.connect(self.apply_filter)
        top.addWidget(self.only_x)
        self.hidden_keys = set()
        self.show_hidden = QCheckBox("显示已隐藏")
        self.show_hidden.hide()
        self.show_hidden.toggled.connect(self.apply_filter)
        top.addWidget(self.show_hidden)
        self.restore = QPushButton("全部恢复")
        self.restore.setMinimumHeight(28)
        self.restore.hide()
        self.restore.clicked.connect(self.restore_rows)
        top.addWidget(self.restore)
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
        self.refresh.setStyleSheet("""
            QPushButton {padding:0;border:none;border-radius:8px;background:rgba(66,139,255,28);}
            QPushButton:hover {background:rgba(66,139,255,52);}
            QPushButton:pressed {background:rgba(66,139,255,80);}
            QPushButton:focus {border:1px solid #559aff;}
            QPushButton:disabled {background:transparent;}
        """)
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
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("选择保存目录")
        self.folder.setMinimumHeight(32)
        self.save = QPushButton("保存选中")
        self.save.setObjectName("ExportCard")
        bottom.addWidget(self.folder, 1)
        self.save.setMinimumSize(108, 32)
        bottom.addWidget(self.save)
        self.refresh.clicked.connect(self.reload)
        self.profile.currentIndexChanged.connect(self.reload)
        self.save.clicked.connect(lambda: self.extract(False))
        table.cellDoubleClicked.connect(self.preview_row)
        theme.changed.connect(self.restyle)
        self.restyle()
        table.itemSelectionChanged.connect(self.buttons)
        self.buttons()

    def restyle(self, *_):
        dark = theme.is_dark
        self.only_x.setStyleSheet(f"QCheckBox {{color:{tk('text')}; spacing:5px; font-size:13px;}}")
        self.show_hidden.setStyleSheet(self.only_x.styleSheet())
        icon = QPixmap(40, 40)
        icon.setDevicePixelRatio(2)
        icon.fill(Qt.transparent)
        painter = QPainter(icon)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#80baff" if dark else "#1768cf"), 1.9,
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.translate(10, 10)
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
        self.refresh.setIcon(QIcon(icon))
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
            QPushButton#RemoveClip {{color:{danger};background:transparent;border:none;
                padding:0;font-size:12px;border-radius:6px;}}
            QPushButton#RemoveClip:hover {{background:rgba(222,93,93,30);}}
        """)

    def preview_row(self, row, column):
        if column < 6 and not self.busy and not self.clips[row].status:
            self.table.clearSelection()
            self.table.selectRow(row)
            self.extract(True)

    def settings(self):
        settings = QSettings(records_file("chrome_cache_hidden.ini"), QSettings.IniFormat)
        settings.beginGroup(self.profile.currentText() or "Default")
        return settings

    @staticmethod
    def clip_key(clip):
        # 新分片写入后时间或大小会变化，重新显示该画质。
        return f"{clip.media_id}_{clip.resolution}_{int(clip.stamp*1000)}_{clip.size}"

    def remove_row(self, clip):
        if self.busy:
            return
        row = next((i for i, c in enumerate(self.clips) if c is clip), None)
        if row is None:
            return
        settings = self.settings()
        key = self.clip_key(clip)
        if key in self.hidden_keys:
            settings.remove(key)
        else:
            settings.setValue(key, True)
        settings.sync()
        if settings.status() != QSettings.NoError:
            self.note.setText("无法保存隐藏状态，请检查记录目录权限。")
            return
        self.hidden_keys = set(settings.childKeys())
        self.table.cellWidget(row, 6).findChild(QPushButton).setText(
            "恢复" if key in self.hidden_keys else "隐藏")
        self.apply_filter()

    def restore_rows(self):
        if self.busy:
            return
        settings = self.settings()
        settings.remove("")
        settings.sync()
        if settings.status() != QSettings.NoError:
            self.note.setText("恢复失败，请检查记录目录权限。")
            return
        self.reload()

    def apply_filter(self):
        self.table.clearSelection()
        only_x = self.only_x.isChecked()
        count = 0
        for row, clip in enumerate(self.clips):
            hidden = self.clip_key(clip) in self.hidden_keys
            filtered = only_x and clip.source.lower() not in (
                "x", "x.com", "twitter.com", "video.twimg.com")
            count += int(hidden and not filtered)
            self.table.setRowHidden(row, filtered or (hidden and not self.show_hidden.isChecked()))
            status = clip.status or "可保存"
            self.table.item(row, 5).setText("已隐藏 · " + status if hidden else status)
        self.show_hidden.setText(f"显示已隐藏 ({count})")
        self.show_hidden.setVisible(bool(count) or self.show_hidden.isChecked())
        self.restore.setVisible(bool(self.hidden_keys))
        self.table.scrollToTop()
        self.summary()
        self.buttons()

    def summary(self):
        visible = [c for row, c in enumerate(self.clips) if not self.table.isRowHidden(row)]
        count = sum(not c.status for c in visible)
        if visible:
            self.note.setText(f"{count} / {len(visible)} 档可保存 · Ctrl 多选，双击预览")
        elif any(self.clip_key(c) in self.hidden_keys and
                 (not self.only_x.isChecked() or c.source.lower() in
                  ("x", "x.com", "twitter.com", "video.twimg.com")) for c in self.clips):
            self.note.setText("缓存已隐藏，勾选“显示已隐藏”即可查看。")
        elif self.only_x.isChecked():
            self.note.setText("暂无 X 视频缓存，取消勾选可查看全部。")
        else:
            self.note.setText("暂无记录，请完整播放视频后重新扫描。")

    def showEvent(self, event):
        super().showEvent(event)
        if not self.started:
            self.started = True
            video = getattr(self.home.main, "page_douyin", None)
            edit = getattr(getattr(video, "page_other", None), "save_edit", None)
            self.folder.setText((edit.text().strip() if edit else "") or str(Path.home() / "Downloads"))
        if not event.spontaneous():
            self.reload()

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "选择视频保存目录", self.folder.text())
        if folder:
            self.folder.setText(folder)

    def selected(self):
        return [self.clips[i.row()] for i in self.table.selectionModel().selectedRows()
                if i.row() < len(self.clips) and not self.table.isRowHidden(i.row())
                and not self.clips[i.row()].status]

    def buttons(self):
        count = len(self.selected())
        self.save.setEnabled(not self.busy and count > 0)
        self.save.setText(f"保存选中 ({count})" if count else "保存选中")
        self.show_hidden.setEnabled(not self.busy)
        self.only_x.setEnabled(bool(self.clips) and not self.busy)
        for w in (self.profile, self.refresh, self.folder, self.restore):
            w.setEnabled(not self.busy)

    def start(self, fn):
        self.busy = True
        for button in self.table.findChildren(QPushButton, "RemoveClip"):
            button.setEnabled(False)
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
        self.table.setRowCount(0)
        self.clips = []
        self.buttons()
        path = self.profile.currentData()
        if not path:
            self.note.setText("未找到支持的 Chrome 缓存，请先在 Chrome 播放视频。")
            return
        self.note.setText("正在读取本地缓存…")

        self.hidden_keys = set(self.settings().childKeys())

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
                          f"{c.size / 1048576:.2f} MB", c.status or "可保存"]
                for col, value in enumerate(fields):
                    item = QTableWidgetItem(value)
                    item.setTextAlignment(Qt.AlignCenter)
                    if c.status:
                        item.setFlags(Qt.ItemIsEnabled)
                    self.table.setItem(row, col, item)
                cell = QFrame()
                line = QHBoxLayout(cell)
                line.setContentsMargins(4, 0, 4, 0)
                delete = QPushButton("恢复" if self.clip_key(c) in self.hidden_keys else "隐藏")
                delete.setObjectName("RemoveClip")
                delete.setAccessibleName(f"切换隐藏状态  {fields[1]} {fields[3]}")
                delete.setCursor(Qt.PointingHandCursor)
                delete.setFixedHeight(28)
                delete.setEnabled(not self.busy)
                delete.clicked.connect(lambda checked=False, clip=c: self.remove_row(clip))
                line.addWidget(delete)
                self.table.setCellWidget(row, 6, cell)
            self.apply_filter()

    def extract(self, preview):
        clips = self.selected()
        if self.busy or not clips or (preview and len(clips) != 1):
            return
        if preview and not self.temp.isValid():
            self.note.setText("无法创建临时预览目录")
            return
        folder = self.temp.path() if preview else self.folder.text().strip()
        if not folder:
            self.choose()
            folder = self.folder.text().strip()
            if not folder:
                return
        if preview and (clips[0].media_id, clips[0].resolution) in self.previews:
            self.play(self.previews[clips[0].media_id, clips[0].resolution])
            return

        def save(send):
            errors = []
            for i, clip in enumerate(clips):
                send("正在生成预览…" if preview else f"正在保存 {i+1} / {len(clips)}")
                try:
                    out = export_clip(clip, folder)
                    if preview:
                        return (clip, out)
                except Exception as exc:
                    errors.append(f"{clip.media_id}  {exc}")
            return len(clips) - len(errors), errors, folder

        self.start(save)

    def play(self, path):
        ok = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self.note.setText("已打开临时预览" if ok else "无法启动默认播放器")

    def finish(self, result):
        self.busy = False
        for button in self.table.findChildren(QPushButton, "RemoveClip"):
            button.setEnabled(True)
        self.buttons()
        if isinstance(result, Exception):
            self.note.setText("读取失败，请退出 Chrome 后重新扫描。" if isinstance(result, PermissionError)
                              else f"扫描失败：{result}")
        elif result is not None:
            if len(result) == 2:
                clip, path = result
                self.previews[clip.media_id, clip.resolution] = path
                self.play(path)
            else:
                count, errors, folder = result
                self.note.setText(f"已保存 {count} 个，失败 {len(errors)} 个")
                if errors:
                    QMessageBox.warning(self, "提取失败", "\n".join(errors[:6]))

