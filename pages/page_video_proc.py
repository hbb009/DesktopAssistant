# pages/page_video_proc.py
# 视频处理：把视频拖进来，抽出音轨，存到公共保存的「其它视频」。
# 左半列：上面三分之一是操作，下面三分之二是结果。
# 右半列：目录映射（新建映射、映射记录），顶对齐。

from styles.action_buttons import compact_folder_button, mark_action
import os

from PyQt5.QtCore import Qt, QEvent, QSize, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QSizePolicy, QFileDialog, QScrollArea, QFrame, QListWidget, QListWidgetItem,
    QAbstractItemView, QAbstractScrollArea, QButtonGroup, QGraphicsOpacityEffect, QRadioButton, QAction, QToolButton,
)

from styles.file_drop import FileDropPlaceholder
from styles.style_all import (
    CARD_SECTION_HEADER_H,
    PAGE_COLUMN_GAP, PAGE_ROW_GAP,
    theme, tk, make_card, restyle_card_title, restyle_card_frame,
    apply_std_button, apply_simple_record, apply_medium_button,
    CARD_LEFT_GAP, CARD_RIGHT_GAP, CARD_TOP_GAP,
)
from pages.dir_link_panel import DirLinkPanel
from pages.video_sound_panel import ReplaceJob, SoundPanel
from utils.logger import get_logger
from utils.video_audio_extract import (
    FORMATS, ExtractCancelled, ExtractError, extract_to_file, ffmpeg_bin,
    is_video_file, other_video_save_dir,
)

log = get_logger(__name__)

_VIDEO_FILTER = (
    "视频 (*.mp4 *.mkv *.mov *.avi *.webm *.flv *.wmv *.m4v "
    "*.ts *.m2ts *.mts *.mpeg *.mpg *.3gp *.rmvb *.vob);;所有文件 (*.*)"
)


def _collect(paths):
    """文件直接收；文件夹只看里面一层。返回 (视频列表, 跳过的名字)。"""
    videos = []
    skipped = []
    seen = set()

    def add(path):
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            return
        seen.add(key)
        videos.append(path)

    for raw in paths or []:
        path = os.path.abspath(raw)
        if os.path.isdir(path):
            found = False
            try:
                names = sorted(os.listdir(path))
            except OSError:
                skipped.append(os.path.basename(path) or path)
                continue
            for name in names:
                child = os.path.join(path, name)
                if is_video_file(child):
                    add(child)
                    found = True
            if not found:
                skipped.append(os.path.basename(path) or path)
        elif is_video_file(path):
            add(path)
        else:
            skipped.append(os.path.basename(path) or path)
    return videos, skipped


class _MediaDrop(FileDropPlaceholder):
    """Shared video/audio picker; the same surface receives mouse, keyboard and drops."""
    clicked = pyqtSignal()
    HEIGHT = 64

    def __init__(self, hint):
        super().__init__("video_proc", hint)
        self.setFixedHeight(self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.path = ""
        self.time_text = ""

    def show_file(self, path, seconds, pending):
        self.path = path
        if seconds:
            minutes, tenths = divmod(round(seconds * 10), 600)
            hours, minutes = divmod(minutes, 60)
            prefix = f"{hours:02}:" if hours else ""
            self.time_text = f"{prefix}{minutes:02}:{tenths / 10:04.1f}"
        else:
            self.time_text = "读取时长中…" if pending else "时长不可用"
        self.setAccessibleName(f"{os.path.basename(path)} {self.time_text}" if path else self._title)
        self.setToolTip(path or self._title)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            event.accept()
            self.clicked.emit()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat():
                self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        if self._active or not self.path:
            return super().paintEvent(event)
        QFrame.paintEvent(self, event)
        painter = QPainter(self)
        font = self.font()
        font.setPixelSize(14)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(tk("text")))
        name = painter.fontMetrics().elidedText(os.path.basename(self.path), Qt.ElideMiddle,
                                                max(1, self.width() - 24))
        painter.drawText(0, 9, self.width(), 24, Qt.AlignCenter, name)
        font.setPixelSize(13)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor(tk("text_mut")))
        painter.drawText(0, 32, self.width(), 22, Qt.AlignCenter, self.time_text)
        painter.end()


class _ExtractJob(QThread):
    tick = pyqtSignal(int)
    ok = pyqtSignal(str, str, str)
    bad = pyqtSignal(str, str)

    def __init__(self, src: str, fmt: str, dest_dir: str, parent=None):
        super().__init__(parent)
        self.src = src
        self.fmt = fmt
        self.dest_dir = dest_dir
        self._stop = False

    def request_stop(self):
        self._stop = True

    def run(self):
        try:
            dest, note = extract_to_file(
                self.src,
                self.fmt,
                on_progress=self.tick.emit,
                should_stop=lambda: self._stop,
                dest_dir=self.dest_dir,
            )
            self.ok.emit(self.src, dest, note or "")
        except ExtractCancelled:
            self.bad.emit(self.src, "已停下")
        except ExtractError as exc:
            self.bad.emit(self.src, str(exc))
        except Exception as exc:
            log.exception("抽出音轨失败")
            self.bad.emit(self.src, str(exc) or "抽出失败")


class _QuietLabel(QLabel):
    """宽度不进布局。长文件名只在自己的格子里省略，避免把「视频」列撑宽。"""

    def __init__(self, text="", parent=None, elide=Qt.ElideRight):
        super().__init__(parent)
        self._full = "" if text is None else str(text)
        self._elide = elide
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        QLabel.setText(self, self._full)

    def hasHeightForWidth(self):
        return False

    def sizeHint(self):
        return QSize(0, max(1, super().sizeHint().height()))

    def minimumSizeHint(self):
        return QSize(0, max(1, super().minimumSizeHint().height()))

    def setText(self, text):
        self._full = "" if text is None else str(text)
        self._apply()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()

    def _apply(self):
        shown = self._full
        width = self.width()
        if width > 8:
            shown = self.fontMetrics().elidedText(self._full, self._elide, width - 2)
        if shown != self.text():
            QLabel.setText(self, shown)


class _HalfHost(QWidget):
    """左半列按页面宽度的一半摆。右半列顶对齐放目录映射。内容变宽时列宽不再跟着变。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pane = None
        self._right = None
        self._placing = False
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def hasHeightForWidth(self):
        return False

    def sizeHint(self):
        return QSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def set_pane(self, pane):
        self._pane = pane
        pane.setParent(self)
        pane.show()
        self._place()

    def set_right(self, pane):
        self._right = pane
        pane.setParent(self)
        pane.show()
        self._place()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def showEvent(self, event):
        super().showEvent(event)
        self._place()

    def _place(self):
        pane = self._pane
        right = self._right
        if (pane is None and right is None) or self._placing:
            return
        w = self.width()
        h = self.height()
        if w <= 1 or h <= 1:
            return
        lw = w // 2
        gap = PAGE_COLUMN_GAP
        rx = lw + gap
        rw = max(0, w - rx)
        same_left = pane is None or (
            pane.x() == 0 and pane.y() == 0 and pane.width() == lw and pane.height() == h
        )
        same_right = right is None or (
            right.x() == rx and right.y() == 0 and right.width() == rw and right.height() == h
        )
        if same_left and same_right:
            return
        self._placing = True
        try:
            if pane is not None:
                pane.setGeometry(0, 0, lw, h)
            if right is not None:
                right.setGeometry(rx, 0, rw, h)
        finally:
            self._placing = False


class _AudioRow(QWidget):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self._name = os.path.basename(path)
        self.setMinimumWidth(0)
        self.setMinimumHeight(28)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.lbl = _QuietLabel(self._name, elide=Qt.ElideMiddle)
        self.lbl.setToolTip(path)
        self.lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        lay.addWidget(self.lbl, 1)
        self.btn_play = QPushButton("播放")
        apply_std_button(self.btn_play)
        lay.addWidget(self.btn_play, 0)
        self.btn_play.clicked.connect(self.play)
        self.lbl.mousePressEvent = lambda _e: self.play()

    def sizeHint(self):
        return QSize(0, max(28, super().sizeHint().height()))

    def minimumSizeHint(self):
        return QSize(0, 28)

    def play(self):
        if not os.path.isfile(self.path):
            return
        try:
            os.startfile(self.path)
        except OSError:
            log.exception("打开音频失败")

class PageVideoProc(QWidget):
    """左半列锁在页面一半：上面三分之一拖入，下面三分之二是结果。右半列顶对齐放目录映射。"""

    _SECTION_HDR_H = CARD_SECTION_HEADER_H
    _ROW_TOP_PAD = max(2, CARD_TOP_GAP - 10)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAcceptDrops(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._prefs_dirty = None
        self._queue = []
        self._queued = set()
        self._worker = None
        self._stop_all = False
        self._rows = []
        self._theme_titles = []
        self._func_cards = []

        self._build_ui()
        self.combo_fmt.currentIndexChanged.connect(self._mark_dirty)
        theme.changed.connect(self.refresh_theme)
        self._refresh_ffmpeg_hint()
        self._set_status("● 空闲", busy=False)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = _HalfHost()
        col_left = QWidget()
        col_left.setMinimumWidth(0)
        col_left.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        left = QVBoxLayout(col_left)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(PAGE_ROW_GAP)
        card_left = make_card("CardVideoProcLeft")
        self._func_cards.append(card_left)
        cl = QVBoxLayout(card_left)
        cl.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, 8)
        cl.setSpacing(4)
        self.mode = QWidget()
        buttons = QHBoxLayout(self.mode)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(12)
        self.modes = QButtonGroup(self.mode)
        self.modes.setExclusive(True)
        for index, text in enumerate(("提取音频", "替换音频")):
            button = QRadioButton(text)
            button.setStyleSheet("""
                QRadioButton { background: transparent; spacing: 5px; font-size: 13px; }
                QRadioButton::indicator { width: 11px; height: 11px; border-radius: 6px;
                    background: #f4f4f4; border: 1px solid #92969a; }
                QRadioButton::indicator:checked { width: 5px; height: 5px;
                    background: white; border: 4px solid #0067c0; }
                QRadioButton::indicator:disabled { border-color: #8994a0; }
            """)
            button.setCursor(Qt.PointingHandCursor)
            self.modes.addButton(button, index)
            buttons.addWidget(button)
        self.modes.button(0).setChecked(True)
        self._install_section_head(cl, "视频", self.mode)
        self.sound = SoundPanel(_VIDEO_FILTER, self)
        self.sound.message.connect(self._log)
        self.sound.changed.connect(self._update_replace)

        row_fmt = QHBoxLayout()
        row_fmt.setContentsMargins(0, 0, 0, 0)
        row_fmt.setSpacing(6)
        self.lbl_fmt = lbl_fmt = QLabel("格式")
        lbl_fmt.setObjectName("CalcFieldLabel")
        row_fmt.addWidget(lbl_fmt, 0)
        self.combo_fmt = QComboBox()
        self.combo_fmt.setFixedHeight(30)
        self.combo_fmt.setMinimumWidth(0)
        self.combo_fmt.setMinimumContentsLength(0)
        self.combo_fmt.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_fmt.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        for key, label in FORMATS:
            self.combo_fmt.addItem(label, key)
        row_fmt.addWidget(self.combo_fmt, 1)
        cl.addLayout(row_fmt)

        self.lbl_status = _QuietLabel("● 空闲")
        self.lbl_status.setObjectName("StatusLbl")
        row_fmt.addWidget(self.lbl_status, 1)
        self.btn_clear = QToolButton()
        self.btn_clear.setText("×")
        self.btn_clear.setFixedSize(24, 24)
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setAutoRaise(True)
        self.btn_clear.clicked.connect(self._clear_selection)
        row_fmt.addWidget(self.btn_clear)

        self.drop_zone = _MediaDrop("点击选择视频，或拖入视频及文件夹")
        self.drop_zone.clicked.connect(self._on_pick)
        cl.addWidget(self.drop_zone)

        self.lbl_deps = _QuietLabel("")
        self.lbl_deps.setObjectName("ResultHint")
        self.lbl_deps.hide()
        cl.addWidget(self.lbl_deps)

        self.btn_replace = apply_medium_button(QPushButton("开始替换"))
        mark_action(self.btn_replace)
        self.btn_replace.clicked.connect(self._replace)
        self.cancel_task = QAction("取消当前任务和排队任务", self)
        self.cancel_task.triggered.connect(self._on_stop)
        self.lbl_status.addAction(self.cancel_task)
        self.lbl_status.setContextMenuPolicy(Qt.ActionsContextMenu)
        card_left.setMinimumWidth(0)
        card_left.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        left.addWidget(card_left, 0)

        self.replace_card = make_card("CardVideoProcSound")
        self._func_cards.append(self.replace_card)
        audio = QVBoxLayout(self.replace_card)
        audio.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, 8)
        audio.setSpacing(4)
        actions = QWidget()
        action_row = QHBoxLayout(actions)
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        action_row.addWidget(self.sound.listen)
        action_row.addWidget(self.btn_replace)
        self._install_section_head(audio, "替换音频", actions)
        audio.addWidget(self.sound)
        self.sound_drop = _MediaDrop("点击选择或拖入音频、含声音的视频")
        self.sound_drop.clicked.connect(lambda: self.sound.pick(False))
        audio.addWidget(self.sound_drop)
        self.replace_fade = QGraphicsOpacityEffect(self.replace_card)
        self.replace_fade.setOpacity(.55)
        self.replace_card.setGraphicsEffect(self.replace_fade)
        left.addWidget(self.replace_card, 0)

        card_right = make_card("CardVideoProcRight")
        self._func_cards.append(card_right)
        cr = QVBoxLayout(card_right)
        cr.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, 6)
        cr.setSpacing(4)
        self.btn_open_dir = QPushButton("打开目录")
        apply_std_button(self.btn_open_dir)
        compact_folder_button(self.btn_open_dir)
        self.btn_open_dir.clicked.connect(self._open_save_dir)
        self._install_section_head(cr, "处理结果", self.btn_open_dir)

        self.records_scroll = QScrollArea()
        self.records_scroll.setObjectName("VideoProcRecordsScroll")
        self.records_scroll.setWidgetResizable(True)
        self.records_scroll.setFrameShape(QFrame.NoFrame)
        self.records_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.records_scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        self.records_scroll.setMinimumSize(0, 32)
        self.records_scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.records_scroll.setAttribute(Qt.WA_StyledBackground, True)
        self.records_host = QWidget()
        self.records_host.setObjectName("VideoProcRecordsHost")
        self.records_host.setMinimumWidth(0)
        self.records_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.records_layout = QVBoxLayout(self.records_host)
        self.records_layout.setContentsMargins(0, 0, 0, 0)
        self.records_layout.setSpacing(6)
        self.records_layout.setAlignment(Qt.AlignTop)
        self.lbl_empty = _QuietLabel("还没有处理结果")
        self.lbl_empty.setObjectName("ResultHint")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.records_layout.addWidget(self.lbl_empty)
        self.records_layout.addStretch(1)
        self.records_scroll.setWidget(self.records_host)
        self.records_host.setAutoFillBackground(False)
        self.records_scroll.viewport().setAutoFillBackground(False)
        cr.addWidget(self.records_scroll, 1)

        sep = QFrame()
        sep.setObjectName("VideoProcRecordSep")
        sep.setFixedHeight(1)
        self._record_sep = sep
        cr.addWidget(sep)

        log_head = QLabel("操作记录")
        log_head.setProperty("role", "card-title")
        restyle_card_title(log_head)
        log_head.setFixedHeight(self._SECTION_HDR_H)
        log_head.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._theme_titles.append(log_head)
        cr.addWidget(log_head)

        self.log_list = QListWidget()
        self.log_list.setObjectName("VideoProcOpLog")
        self.log_list.setWordWrap(False)
        self.log_list.setTextElideMode(Qt.ElideRight)
        self.log_list.setSpacing(0)
        self.log_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.log_list.setFocusPolicy(Qt.NoFocus)
        self.log_list.setUniformItemSizes(True)
        self.log_list.setMinimumWidth(0)
        self.log_list.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.log_list.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        self.log_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._op_log_rows = 3
        cr.addWidget(self.log_list, 0)
        card_right.setMinimumWidth(0)
        card_right.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        left.addWidget(card_right, 2)

        col_right = QWidget()
        col_right.setMinimumWidth(0)
        col_right.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        right = QVBoxLayout(col_right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.dir_link = DirLinkPanel()
        buttons = (self.btn_replace, self.dir_link.btn_run)
        width = max(84, *(btn.sizeHint().width() for btn in buttons))
        for btn in buttons:
            btn.setFixedWidth(width)
        self.dir_link.cb_admin.toggled.connect(self._mark_dirty)
        right.addWidget(self.dir_link, 0, Qt.AlignTop)
        right.addStretch(1)

        body.set_pane(col_left)
        body.set_right(col_right)
        root.addWidget(body, 1)
        self._col_host = body
        self._arm_drop_targets(self)
        self._style_op_log()
        self.modes.button(1).toggled.connect(self._mode_changed)
        self._mode_changed(False)
        self.refresh_theme()

    def _replacing(self):
        return self.modes.button(1).isChecked()

    def _sync_controls(self):
        idle = self._worker is None
        active = self._replacing() and idle
        self.mode.setEnabled(idle)
        self.replace_card.setEnabled(active)
        self.replace_fade.setEnabled(not self._replacing())
        self.drop_zone.setEnabled(not self._replacing() or idle)
        self.btn_clear.setEnabled(idle)
        self.btn_replace.setEnabled(active and len(self.sound.seconds) == 2)
        for row in self._rows:
            row.use_video.setEnabled(active)
            row.use_audio.setEnabled(active)

    def _mode_changed(self, replacing):
        self.lbl_fmt.setVisible(not replacing)
        self.combo_fmt.setVisible(not replacing)
        self.lbl_status.setMinimumHeight(30)
        self.drop_zone.setText("点击选择或拖入原视频" if replacing else "点击选择视频，或拖入视频及文件夹")
        if not replacing:
            self.sound.stop_preview()
            self._set_status("● 空闲", False)
        self._sync_controls()
        for row in self._rows:
            row.use_video.setVisible(replacing)
            row.use_audio.setVisible(replacing)
        self._update_replace()

    def _clear_selection(self):
        if self._worker is None:
            self.sound.clear_selection(include_audio=self._replacing())

    def _update_replace(self):
        has_file = bool(self.sound.paths[True] or (self._replacing() and self.sound.paths[False]))
        self.btn_clear.setVisible(has_file)
        self.btn_clear.setEnabled(self._worker is None)
        tip = "清除已选视频和声音来源" if self._replacing() else "清除已选视频"
        self.btn_clear.setToolTip(tip)
        self.btn_clear.setAccessibleName(tip)
        for video, zone in ((True, self.drop_zone), (False, self.sound_drop)):
            zone.show_file(self.sound.paths[video], self.sound.seconds.get(video), video in self.sound.latest)
        ready = len(self.sound.seconds) == 2
        self.btn_replace.setEnabled(self._replacing() and ready and self._worker is None)
        if self._replacing() and self._worker is None:
            self._set_status("● 将替换原声，另存到「其它视频」" if ready else
                             "● 选择视频和声音来源，或使用下方记录", False)

    def _replace(self):
        if not self._replacing() or self._worker or len(self.sound.seconds) != 2:
            return
        self.sound.stop_preview()
        try:
            folder = self._save_dir()
        except (ExtractError, OSError) as exc:
            self._log(str(exc))
            return
        worker = ReplaceJob(self.sound, folder, self)
        if worker.mode == "short" and self.sound.seconds[False] < self.sound.seconds[True]:
            self._log("按音频长度裁剪，画面将重新编码")
        self._log("正在替换：" + os.path.basename(worker.src) + " ← " + os.path.basename(worker.sound))
        self._set_status("正在替换音频…", True)
        self._start_worker(worker)

    def _install_section_head(self, layout, title: str, trailing=None) -> None:
        head = QWidget()
        head.setFixedHeight(self._SECTION_HDR_H)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)
        lbl = QLabel(title)
        lbl.setProperty("role", "card-title")
        restyle_card_title(lbl)
        hl.addWidget(lbl, 0, Qt.AlignVCenter)
        hl.addStretch(1)
        if trailing is not None:
            hl.addWidget(trailing, 0, Qt.AlignRight | Qt.AlignVCenter)
        layout.insertWidget(0, head)
        self._theme_titles.append(lbl)

    def _arm_drop_targets(self, root) -> None:
        """整页接收拖入。子控件自己拒绝时，系统会先离开再进入，窗口就闪一下。

        目录映射自己收下拖放，不把它当成要抽音轨的视频。
        """
        skip = getattr(self, "dir_link", None)
        widgets = [root]
        try:
            widgets.extend(root.findChildren(QWidget))
        except Exception:
            pass
        for widget in widgets:
            if skip is not None and (widget is skip or skip.isAncestorOf(widget)):
                continue
            if getattr(widget, "_video_drop_armed", False):
                continue
            widget._video_drop_armed = True
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)

    def set_prefs_dirty_callback(self, cb):
        self._prefs_dirty = cb

    def _mark_dirty(self, *_args):
        cb = self._prefs_dirty
        if callable(cb):
            cb()

    def apply_settings(self, data: dict):
        fmt = str((data or {}).get("format") or "copy")
        idx = self.combo_fmt.findData(fmt)
        self.combo_fmt.blockSignals(True)
        self.combo_fmt.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_fmt.blockSignals(False)

    def apply_dir_link(self, data: dict):
        panel = getattr(self, "dir_link", None)
        if panel is not None:
            panel.apply_settings(data)

    def export_settings(self) -> dict:
        return {"format": self.combo_fmt.currentData() or "copy"}

    def export_dir_link(self) -> dict:
        panel = getattr(self, "dir_link", None)
        if panel is None:
            return {}
        return panel.export_settings()

    def shutdown(self):
        self._stop_all = True
        self._queue.clear()
        self._queued.clear()
        worker = self._worker
        if worker is not None:
            worker.request_stop()
            worker.wait(4000)
        self.sound.shutdown()

    def refresh_theme(self, *_args):
        for title in self._theme_titles:
            restyle_card_title(title)
        for card in self._func_cards:
            restyle_card_frame(card)
        self.btn_clear.setStyleSheet(
            f"QToolButton{{background:transparent;border:none;color:{tk('text_mut')};font-size:20px;}}"
            f"QToolButton:hover{{color:{tk('accent')};}}"
        )
        self._paint_status(self._worker is not None)
        self.lbl_deps.setStyleSheet(f"color:{tk('err')}; font-size:12px;")
        self.lbl_empty.setStyleSheet(f"color:{tk('text_mut')}; font-size:12px;")
        sep = self._record_sep
        sep.setStyleSheet(f"#{sep.objectName()}{{background:{tk('border')};border:none;}}")
        scroll = self.records_scroll
        scroll.setStyleSheet(
            f"#{scroll.objectName()}{{background:transparent;border:none;}}"
        )
        self._style_op_log()
        panel = getattr(self, "dir_link", None)
        if panel is not None:
            panel.refresh_theme()

    def _paint_status(self, busy: bool):
        color = tk("accent") if busy else tk("text_mut")
        self.lbl_status.setStyleSheet(f"color:{color}; font-size:13px;")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_op_log_row_h"):
            rows = max(1, min(8, 1 + (event.size().height() - 510) // (2 * self._op_log_row_h)))
            if rows != self._op_log_rows:
                self._op_log_rows = rows
                self.log_list.setFixedHeight(rows * self._op_log_row_h)

    def _style_op_log(self):
        lg = self.log_list
        apply_simple_record(lg)
        lg.setWordWrap(False)
        lg.setSpacing(0)
        lg.setFrameShape(QFrame.NoFrame)
        lg.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lg.setStyleSheet(
            "QListWidget#VideoProcOpLog{background:transparent;border:none;padding:0;}"
            "QListWidget#VideoProcOpLog::item{background:transparent;border:none;"
            "margin:0;padding:0px 4px 0px 0px;}"
            "QListWidget#VideoProcOpLog::item:hover,"
            "QListWidget#VideoProcOpLog::item:selected{"
            "background:transparent;border:none;}"
        )
        row_h = max(int(lg.fontMetrics().lineSpacing()) + 2, 18)
        self._op_log_row_h = row_h
        lg.setFixedHeight(row_h * self._op_log_rows)
        for i in range(lg.count()):
            item = lg.item(i)
            if item is not None:
                item.setSizeHint(QSize(10, row_h))

    def _refresh_ffmpeg_hint(self):
        if ffmpeg_bin():
            self.lbl_deps.hide()
            self.lbl_deps.setText("")
            return
        self.lbl_deps.setText("还没有 ffmpeg，无法处理视频。")
        self.lbl_deps.show()

    def _set_status(self, text: str, busy: bool):
        self.lbl_status.setText(text)
        if getattr(self, "_status_busy", None) != bool(busy):
            self._status_busy = bool(busy)
            self._paint_status(self._status_busy)
        self.cancel_task.setEnabled(busy)
        self.lbl_status.setToolTip("右键取消任务" if busy else "")

    def _log(self, text: str):
        item = QListWidgetItem(text)
        item.setToolTip(text)
        item.setSizeHint(QSize(10, getattr(self, "_op_log_row_h", 22)))
        self.log_list.addItem(item)
        self.log_list.scrollToBottom()

    def _fmt(self) -> str:
        return self.combo_fmt.currentData() or "copy"

    def _save_dir(self) -> str:
        prefs = getattr(self.window(), "_user_prefs", None)
        if not isinstance(prefs, dict):
            prefs = None
        return other_video_save_dir(prefs)

    def _open_save_dir(self):
        try:
            folder = self._save_dir()
        except ExtractError as exc:
            self._log(str(exc))
            return
        try:
            os.startfile(folder)
        except OSError:
            log.exception("打开其它视频目录失败")
            self._log("打不开其它视频目录")

    def eventFilter(self, obj, event):
        et = event.type()
        if et in (QEvent.DragLeave, QEvent.Drop):
            self.drop_zone.set_active(False)
            self.sound_drop.set_active(False)
        if et not in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            return super().eventFilter(obj, event)
        mime = event.mimeData() if hasattr(event, "mimeData") else None
        if mime is None or not mime.hasUrls():
            return super().eventFilter(obj, event)
        over_audio = obj is self.replace_card or self.replace_card.isAncestorOf(obj)
        if (over_audio and not self.replace_card.isEnabled()) or (self._replacing() and self._worker):
            self.sound_drop.set_active(False)
            self.drop_zone.set_active(False)
            event.ignore()
            return True
        if et == QEvent.Drop:
            paths = [url.toLocalFile() for url in mime.urls() if url.toLocalFile()]
            event.acceptProposedAction()
            if paths and self._replacing():
                if self._worker is None:
                    if len(paths) == 1 and obj is self.drop_zone and is_video_file(paths[0]):
                        self.sound.select(True, paths[0])
                    elif len(paths) == 1 and over_audio:
                        self.sound.select(False, paths[0])
                    else:
                        self.sound.drop(paths)
            elif paths:
                self._enqueue(paths)
            return True
        self.sound_drop.set_active(over_audio)
        self.drop_zone.set_active(not over_audio)
        event.acceptProposedAction()
        return True

    def _on_pick(self):
        if self._replacing():
            self.sound.pick(True)
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "选择视频", "", _VIDEO_FILTER)
        if paths:
            self._enqueue(paths)

    def _enqueue(self, paths):
        videos, skipped = _collect(paths)
        for name in skipped:
            self._log(f"跳过：{name}")
        added = 0
        for path in videos:
            key = os.path.normcase(os.path.abspath(path))
            if key in self._queued:
                continue
            self._queued.add(key)
            self._queue.append(path)
            added += 1
        if added:
            self._log(f"已加入 {added} 个视频")
        elif not skipped:
            self._log("没有可抽出的视频")
        self._pump()

    def _pump(self):
        if self._worker is not None or self._stop_all:
            return
        if not self._queue:
            self._set_status("● 空闲", busy=False)
            return
        self._refresh_ffmpeg_hint()
        if not ffmpeg_bin():
            self._log("没有找到 ffmpeg")
            self._queue.clear()
            self._queued.clear()
            self._set_status("● 空闲", busy=False)
            return
        try:
            folder = self._save_dir()
        except ExtractError as exc:
            self._log(str(exc))
            self._queue.clear()
            self._queued.clear()
            self._set_status("● 空闲", busy=False)
            return
        src = self._queue.pop(0)
        self.sound.select(True, src)
        name = os.path.basename(src)
        left = len(self._queue)
        text = "正在提取"
        if left:
            text += f" · 还剩 {left} 个"
        self._set_status(text, busy=True)
        self._log(f"正在抽出：{name}")
        worker = _ExtractJob(src, self._fmt(), folder, self)
        self._start_worker(worker)

    def _start_worker(self, worker):
        worker.tick.connect(self._on_tick)
        worker.ok.connect(self._on_ok)
        worker.bad.connect(self._on_bad)
        worker.finished.connect(self._on_finished)
        self._worker = worker
        self._sync_controls()
        worker.start()

    def _on_tick(self, pct: int):
        worker = self._worker
        if worker is None:
            return
        if isinstance(worker, ReplaceJob):
            self._set_status(f"正在替换音频  {pct}%", True)
            return
        left = len(self._queue)
        tail = f" · 还剩 {left} 个" if left else ""
        if pct >= 0:
            self._set_status(f"提取 {pct}%{tail}", busy=True)

    def _on_ok(self, _src: str, dest: str, note: str):
        self._add_row(dest, _src, isinstance(self._worker, ReplaceJob))
        self._log(f"已保存到其它视频：{os.path.basename(dest)}")
        if note:
            self._log(note)

    def _on_bad(self, src: str, message: str):
        if message == "已停下":
            return
        name = os.path.basename(src)
        self._log(f"{name}：{message}")

    def _on_finished(self):
        worker = self._worker
        self._worker = None
        self._sync_controls()
        if worker is not None:
            worker.deleteLater()
            key = os.path.normcase(os.path.abspath(worker.src))
            self._queued.discard(key)
        if self._stop_all:
            for path in self._queue:
                self._queued.discard(os.path.normcase(os.path.abspath(path)))
            self._queue.clear()
            self._stop_all = False
            self._set_status("● 空闲", busy=False)
        else:
            self._pump()
        self._update_replace()

    def _on_stop(self):
        if self._worker is None and not self._queue:
            return
        left = len(self._queue)
        for path in self._queue:
            self._queued.discard(os.path.normcase(os.path.abspath(path)))
        self._queue.clear()
        if self._worker is not None:
            self._stop_all = True
            self._worker.request_stop()
        else:
            self._set_status("● 空闲", busy=False)
        if left:
            self._log(f"已停下，剩下 {left} 个不再抽")
        else:
            self._log("已停下")

    def _add_row(self, path: str, source: str, replaced: bool):
        row = _AudioRow(path, self.records_host)
        row.use_video = apply_std_button(QPushButton("用视频" if replaced else "用原片"))
        row.use_audio = apply_std_button(QPushButton("用声音"))
        target = path if replaced else source
        row.use_video.setToolTip(target)
        row.use_video.clicked.connect(lambda: self.sound.select(True, target))
        row.use_audio.clicked.connect(lambda: self.sound.select(False, path))
        for btn in (row.use_video, row.use_audio):
            row.layout().insertWidget(row.layout().count() - 1, btn)
            btn.setVisible(self._replacing())
        self._arm_drop_targets(row)
        self._rows.append(row)
        self.lbl_empty.hide()
        self.records_layout.insertWidget(self.records_layout.count() - 1, row)
        if replaced:
            from PyQt5.QtCore import QTimer
            QTimer.singleShot(0, lambda: self.records_scroll.ensureWidgetVisible(row))
