# pages/page_voice_input.py
# 语音录入 —— 千问本地语音转文字
# 流程：录音结束 → VoiceEdit 同名 wav → 模型转写 → 同名 txt
#       上传音频 → 直接转写原文件（不复制）→ VoiceEdit/{原名}_01.txt
#       → 本页文案编辑区 + 「转写结果」记录卡
# 记录卡「跳转文本页」把文字送进独立的「文本编辑」页继续整理
#
# v9.18：原右半列的语音克隆（CosyVoice3）已拆到「音频处理」页的独立页签，
#        本页只留「录音 + 转写结果」，与那边不再联动。

import os
from collections import deque
from html import escape

from PyQt5.QtCore import QObject, QRunnable, QThreadPool, Qt, QTimer, QSize, QRectF, QUrl, QEvent, pyqtSignal
from PyQt5.QtGui import (
    QIcon, QPixmap, QPainter, QColor, QBrush, QPainterPath, QDesktopServices, QPen,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QSizePolicy, QApplication, QPlainTextEdit, QTextEdit,
    QFileDialog, QScrollArea, QFrame,
)

from pages.shared_log_panel import SharedLogPanel
from styles.file_drop import file_drop_style, paint_drop_hint
from styles.style_all import (
    PAGE_COLUMN_GAP, PAGE_ROW_GAP,
    theme,
    tk,
    make_card,
    restyle_card_title,
    restyle_card_frame,
    apply_btn_download,
    CARD_LEFT_GAP,
    CARD_RIGHT_GAP,
    CARD_TOP_GAP,
    CARD_BOTTOM_GAP,
)
from utils.voice_input import (
    RecordWorker,
    ASR,
    LiveAsrSession,
    TranscribeWorker,
    TranscribeFileWorker,
    SAMPLE_RATE,
    MODEL_CHOICES,
    scan_local_models,
    pick_default_model,
    voice_deps_ok,
    work_dir as voice_edit_work_dir,
    save_recording_wav,
    save_transcript_beside,
    save_transcript_versioned,
    audio_duration_sec,
    list_voice_edit_records,
    delete_voice_edit_record,
    ve_op_msg,
)
from utils.qthread_util import stop_qthread
from MarkdownViewer.cosy_speak import VOICE_CHOICES, selected_voice, mini_ready, MINI_VOICES


def _record_kind(audio_path: str = "", txt_path: str = "") -> str:
    """rec=本页录音，file=上传文件转写。"""
    for p in (audio_path, txt_path):
        name = os.path.basename(p or "").lower()
        if name.startswith("rec_") or name.startswith("out_"):
            return "rec"
    return "file"


def _kind_prefix(kind: str) -> str:
    return "文传" if kind == "file" else "录音"


def _file_record_title(audio_path: str = "", txt_path: str = "") -> str:
    """文传记录标题：原文件名，去掉扩展名和 _01 版本后缀。"""
    audio = (audio_path or "").strip()
    if audio:
        stem = os.path.splitext(os.path.basename(audio))[0].strip()
        return stem or os.path.basename(audio)
    name = os.path.basename((txt_path or "").strip())
    stem, _ext = os.path.splitext(name)
    if len(stem) > 3 and stem[-3] == "_" and stem[-2:].isdigit():
        stem = stem[:-3]
    stem = (stem or "").strip()
    return stem or name or "文传"


def _record_title(kind: str, seq: int, audio_path: str = "", txt_path: str = "") -> str:
    if kind == "file":
        return _file_record_title(audio_path, txt_path)
    try:
        n = int(seq or 0)
    except (TypeError, ValueError):
        n = 0
    return f"录音{n:02d}" if n > 0 else "录音"


def _fmt_rec_dur(sec: float) -> str:
    """录音长度：不足 1 小时 MM:SS，否则 HH:MM:SS。"""
    try:
        raw = float(sec or 0)
    except (TypeError, ValueError):
        raw = 0.0
    s = max(0, int(round(raw)))
    if s == 0 and raw > 0:
        s = 1
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _rec_media_icon(kind: str, color: str, size: int = 16) -> QIcon:
    """播放三角 / 暂停双竖。"""
    size = max(14, int(size))
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    c = QColor(color)
    s = float(size)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(c))
    if kind == "pause":
        w, gap = s * 0.16, s * 0.14
        y, h = s * 0.22, s * 0.56
        p.drawRoundedRect(QRectF(s * 0.30, y, w, h), 1.4, 1.4)
        p.drawRoundedRect(QRectF(s * 0.30 + w + gap, y, w, h), 1.4, 1.4)
    else:
        path = QPainterPath()
        path.moveTo(s * 0.32, s * 0.20)
        path.lineTo(s * 0.32, s * 0.80)
        path.lineTo(s * 0.82, s * 0.50)
        path.closeSubpath()
        p.drawPath(path)
    p.end()
    return QIcon(pm)


class _RecordCard(QFrame):
    """单条转写记录卡：录音/文传序号 + 时长 + 一行正文 + 复制 / 跳转 / 删除。"""

    edit_requested = pyqtSignal(str)
    copy_requested = pyqtSignal(str)
    remove_requested = pyqtSignal(object)
    select_requested = pyqtSignal(object)

    def __init__(self, seq: int, duration_sec: float, text: str, audio_path: str, owner, parent=None, txt_path: str = "", kind: str = "rec"):
        super().__init__(parent)
        self._owner = owner
        self.seq = seq
        self.kind = "file" if kind == "file" else "rec"
        self.duration_sec = float(duration_sec or 0)
        self.text = text
        self.audio_path = audio_path or ""
        self.txt_path = (txt_path or "").strip()
        self.title = _record_title(self.kind, seq, self.audio_path, self.txt_path)
        self._playing = False
        self.setObjectName("VoiceRecordCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

        v = QVBoxLayout(self)
        v.setContentsMargins(10, 4, 10, 4)
        v.setSpacing(4)

        # 头行：录音01 / 文件名 · 时长 …… 复制 / 跳转文本页 / 删除（录音不再放播放）
        head = QHBoxLayout()
        head.setSpacing(8)
        self.lbl_seq = QLabel(self.title)
        self.lbl_seq.setObjectName("VRecSeq")
        self.lbl_seq.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.lbl_dur = QLabel(_fmt_rec_dur(self.duration_sec))
        self.lbl_dur.setObjectName("VRecTime")
        self.lbl_dur.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        head.addWidget(self.lbl_dur, 0)
        self.btn_play = None
        if self.kind == "file":
            self.lbl_seq.setMinimumWidth(0)
            self.lbl_seq.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            head.insertWidget(0, self.lbl_seq, 1)
            self.lbl_dur.hide()
        else:
            head.insertWidget(0, self.lbl_seq, 0)
            head.addStretch(1)

        self.btn_copy = QPushButton("复制")
        self.btn_copy.setObjectName("VRecCopy")
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.setFocusPolicy(Qt.NoFocus)
        self.btn_copy.clicked.connect(lambda: self.copy_requested.emit(self.text))
        head.addWidget(self.btn_copy, 0)

        self.btn_edit = QPushButton("跳转文本页")
        self.btn_edit.setObjectName("VRecEdit")
        self.btn_edit.setCursor(Qt.PointingHandCursor)
        self.btn_edit.setFocusPolicy(Qt.NoFocus)
        self.btn_edit.clicked.connect(lambda: self.edit_requested.emit(self.text))
        head.addWidget(self.btn_edit, 0)

        self.btn_del = QPushButton("✕")
        self.btn_del.setObjectName("VRecDel")
        self.btn_del.setCursor(Qt.PointingHandCursor)
        self.btn_del.setFocusPolicy(Qt.NoFocus)
        self.btn_del.clicked.connect(lambda: self.remove_requested.emit(self))
        head.addWidget(self.btn_del, 0)
        v.addLayout(head)

        # 正文：只留一行，超出右端切掉。横向 Ignored，避免长文把卡片撑出视口。
        self.lbl_text = QLabel("")
        self.lbl_text.setObjectName("VRecText")
        self.lbl_text.setWordWrap(False)
        self.lbl_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_text.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.lbl_text.setMinimumWidth(0)
        self.lbl_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._fit_text_height()
        v.addWidget(self.lbl_text, 0)
        self._elide_text()
        for w in (self.lbl_seq, self.lbl_dur, self.lbl_text):
            w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.lbl_text.setTextInteractionFlags(Qt.NoTextInteraction)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and not self._hit_action_btn(e.pos()):
            self.select_requested.emit(self)
            e.accept()
            return
        super().mousePressEvent(e)

    def _hit_action_btn(self, pos) -> bool:
        w = self.childAt(pos)
        while w is not None and w is not self:
            if w in (self.btn_copy, self.btn_edit, self.btn_del):
                return True
            w = w.parentWidget()
        return False

    def restyle(self):
        owner = self._owner
        if owner is not None and hasattr(owner, "_restyle_record_card"):
            owner._restyle_record_card(self)

    def showEvent(self, event):
        super().showEvent(event)
        self._elide_seq()
        self._elide_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide_seq()
        self._elide_text()

    def _elide_seq(self):
        lab = getattr(self, "lbl_seq", None)
        if lab is None:
            return
        raw = (self.title or "").strip()
        if self.kind != "file":
            lab.setText(raw)
            return
        fm = lab.fontMetrics()
        w = max(0, lab.width())
        if w < 16:
            return
        lab.setText(fm.elidedText(raw, Qt.ElideRight, w) if raw else "")

    def _fit_text_height(self):
        lab = getattr(self, "lbl_text", None)
        if lab is None:
            return
        lab.setFixedHeight(max(14, lab.fontMetrics().height()))

    def _elide_text(self):
        lab = getattr(self, "lbl_text", None)
        if lab is None:
            return
        self._fit_text_height()
        raw = " ".join((self.text or "").replace("\r", " ").split())
        fm = lab.fontMetrics()
        w = lab.width()
        if w < 20:
            w = max(20, self.width() - 24)
        lab.setText(fm.elidedText(raw, Qt.ElideRight, w) if raw else "")

    def set_playing(self, playing: bool):
        self._playing = bool(playing)
        self.refresh_play_icon()

    def refresh_play_icon(self):
        btn = getattr(self, "btn_play", None)
        if btn is None:
            return
        if getattr(self, "kind", "rec") == "file":
            btn.hide()
            dur = getattr(self, "lbl_dur", None)
            if dur is not None:
                dur.hide()
            return
        has_audio = bool(self.audio_path and os.path.isfile(self.audio_path))
        btn.setEnabled(has_audio)
        color = tk("accent") if has_audio else tk("text_mut")
        kind = "pause" if self._playing else "play"
        btn.setIcon(_rec_media_icon(kind, color, 16))


class _RecordsHost(QWidget):
    """转写结果滚动内容：点卡片之间的空白处取消选中。"""

    blank_clicked = pyqtSignal()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            w = self.childAt(e.pos())
            while w is not None and w is not self:
                if isinstance(w, _RecordCard):
                    super().mousePressEvent(e)
                    return
                w = w.parentWidget()
            self.blank_clicked.emit()
            e.accept()
            return
        super().mousePressEvent(e)


class _EmptyRecordsHint(QLabel):
    """转写结果为空时的占位提示。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("VoiceRecordsEmpty")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.setStyleSheet(
            f"QLabel#VoiceRecordsEmpty{{color:{tk('text_dim')};"
            f"font-size:12px;background:transparent;border:none;padding:6px 2px;}}"
        )


class _PageBodyScroll(QScrollArea):
    """整页纵向滚动区：隐藏滚动条，滚轮直接翻页（内容超出一屏时用）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollArea > QWidget > QWidget{background:transparent;}"
        )
        try:
            self.viewport().setAutoFillBackground(False)
            self.viewport().setStyleSheet("background:transparent;")
        except Exception:
            pass

    def wheelEvent(self, e):
        bar = self.verticalScrollBar()
        if bar is not None and bar.maximum() > 0:
            delta = e.angleDelta().y() or e.angleDelta().x()
            if delta:
                bar.setValue(bar.value() - delta)
                e.accept()
                return
        super().wheelEvent(e)


class _HoldButton(QPushButton):
    def hitButton(self, pos):
        # While held, releasing outside the button still ends this recording.
        return self.isDown() or super().hitButton(pos)


class _Waveform(QWidget):
    def __init__(self):
        super().__init__()
        self.samples = deque(maxlen=80)
        self.setFixedHeight(32)
        self.setAccessibleName("麦克风输入波形")

    def paintEvent(self, event):
        painter = QPainter(self)
        mid = self.height() // 2
        painter.setPen(QColor(tk("border")))
        painter.drawLine(0, mid, self.width(), mid)
        painter.setPen(QPen(QColor(tk("accent")), 2))
        step = self.width() / self.samples.maxlen
        x = self.width() - (len(self.samples) - 0.5) * step
        for low, high in self.samples:
            top = mid - round(min(1, max(0, high) ** 0.5) * (mid - 1))
            bottom = mid + round(min(1, max(0, -low) ** 0.5) * (mid - 1))
            painter.drawLine(round(x), top, round(x), bottom)
            x += step


_MEDIA_EXTENSIONS = ".wav .mp3 .flac .m4a .aac .ogg .opus .wma .mp4 .m4v .webm .mkv".split()


class _AudioDropButton(QPushButton):
    file_dropped = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        hint = "拖入一个音频文件，或点击选择"
        self.setAccessibleName(hint)
        self.setToolTip(hint)
        self.setAcceptDrops(True)
        self.setMinimumHeight(76)
        self.setCursor(Qt.PointingHandCursor)
        self._highlight = False
        self.restyle()

    def restyle(self):
        normal = file_drop_style("voice", active=self._highlight)
        active = file_drop_style("voice", active=True)
        self.setStyleSheet(
            f"QPushButton{{{normal}padding:0;}}"
            f"QPushButton:hover,QPushButton:focus{{{active}padding:0;}}"
        )

    def paintEvent(self, event):
        super().paintEvent(event)
        paint_drop_hint(self, "松开即可导入" if self._highlight else "拖入音频，或点击选择" if self.isEnabled() else "处理中", active=self._highlight)

    @staticmethod
    def _path(event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = urls[0].toLocalFile()
            if os.path.splitext(path)[1].lower() in _MEDIA_EXTENSIONS and os.path.isfile(path):
                return path
        return ""

    def dragEnterEvent(self, event):
        self._highlight = self.isEnabled() and bool(self._path(event))
        self.restyle()
        if self._highlight:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._highlight = False
        self.restyle()
        event.accept()

    def dropEvent(self, event):
        self._highlight = False
        self.restyle()
        path = self._path(event)
        if self.isEnabled() and path:
            event.acceptProposedAction()
            self.file_dropped.emit(path)
        else:
            event.ignore()


class _ScanSignals(QObject):
    ready = pyqtSignal(int, object, str)


class _VoiceScan(QRunnable):
    """只做文件及依赖探测。Qt 控件只在页面线程中操作。"""
    def __init__(self, generation, fn, callback, *args):
        super().__init__()
        self.generation = generation
        self.fn, self.args = fn, args
        self.signals = _ScanSignals()
        self.signals.ready.connect(callback, Qt.QueuedConnection)

    def run(self):
        try:
            result = self.fn(*self.args)
        except Exception as exc:
            self.signals.ready.emit(self.generation, None, str(exc) or type(exc).__name__)
        else:
            self.signals.ready.emit(self.generation, result, "")


def _inspect_voice_models(requested):
    local = scan_local_models()
    model = requested or (ASR if ASR in local or not local else local[0])
    capture = voice_deps_ok(model)
    # 缺少麦克风库时，上传文件仍可能可用。
    upload = capture if capture[0] else voice_deps_ok(model, recording=False)
    return model, local, capture, upload


class PageVoiceInput(QWidget):
    """说话 → 本地转写 → 记录卡（编辑/复制）→ 送到文本编辑页整理。"""

    # 录音模式
    MODE_HOLD = "hold"    # A：按住录音，松手结束
    MODE_CLICK = "click"  # B：点击开始，再点结束
    # 「录音」与「转写结果」两块的标题行统一高度，保证文字对齐
    _SECTION_HDR_H = 30
    # 两块卡片顶部留白：出厂 CARD_TOP_GAP 基础上减 10px
    _ROW_TOP_PAD = max(2, CARD_TOP_GAP - 10)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._state = "idle"  # idle | recording | transcribing
        self._capture_deps_ready = False
        self._file_deps = None
        self._deps_generation = 0
        self._records_generation = 0
        self._model_chosen = False
        self._record_queue = deque()
        self._record_timer = QTimer(self, singleShot=True, interval=10)
        self._record_timer.timeout.connect(self._insert_record_batch)
        self._deps_timer = QTimer(self, singleShot=True, interval=0)
        self._deps_timer.timeout.connect(self._check_dependencies)
        self._active_mode = None
        self._live = None
        self._preview_enabled = False
        self._closing = False
        self._recorder = None
        self._transcriber = None
        self._elapsed = 0
        self._rec_seq = 0
        self._file_seq = 0
        self._record_cards = []       # 现有记录卡
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._tick_elapsed)

        self._theme_titles = []
        self._func_cards = []
        self._prefs_dirty = None
        self._goto_editor_cb = None   # 主窗口注入：文字送到「文本编辑」页
        self._goto_paste_cb = None    # 兼容旧回调
        self._pending_audio_path = "" # 当前这条录音 wav / 上传的原文件路径
        self._pending_duration = 0.0  # 当前这条录音长度（秒）
        self._pending_from_upload = False  # 上传音频：不复制原文件，txt 用版本号
        self._player = None           # 转写记录卡播放线程
        self._playing_card = None
        self._selected_rec = None     # 点选的「录音」卡，供右栏播放按钮

        self._build_ui()
        self.combo_model.currentIndexChanged.connect(self.refresh_deps)
        theme.changed.connect(self.refresh_theme)
        self._refresh_record_btn()
        self._update_empty_hint()

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(900, 620)

    # ── 构建 ──────────────────────────────────────────────────────────
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 左列录入并查看转写，右列设置阅读器音色并显示操作记录。
        self.outer_scroll = _PageBodyScroll(self)
        root.addWidget(self.outer_scroll, 1)

        body = QWidget()
        body.setObjectName("VoicePageScrollHost")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body.setStyleSheet("#VoicePageScrollHost{background:transparent;border:none;}")
        cols = QHBoxLayout(body)
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(PAGE_COLUMN_GAP)

        col_left = QWidget()
        col_left.setObjectName("VoiceColLeft")
        col_left_lay = QVBoxLayout(col_left)
        col_left_lay.setContentsMargins(0, 0, 0, 0)
        col_left_lay.setSpacing(PAGE_ROW_GAP)

        # 录音和文件共用识别设置。
        card_left = make_card("CardVoiceLeft")
        self._func_cards.append(card_left)
        cl = QVBoxLayout(card_left)
        cl.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, 6)
        cl.setSpacing(4)
        self._install_section_head(cl, "识别设置")

        hm = QHBoxLayout()
        hm.setContentsMargins(0, 0, 0, 0)
        hm.setSpacing(6)
        lbl_m = QLabel("模型")
        lbl_m.setObjectName("CalcFieldLabel")
        lbl_m.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        hm.addWidget(lbl_m)
        self.combo_model = QComboBox()
        self.combo_model.setMinimumWidth(0)
        self.combo_model.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for key, label in MODEL_CHOICES:
            self.combo_model.addItem(label, key)
        self.combo_model.setCurrentIndex(self.combo_model.findData(ASR))
        hm.addWidget(self.combo_model, 1)

        cl.addLayout(hm)

        self.lbl_status = QLabel("就绪")
        cl.addWidget(self.lbl_status)
        self.waveform = _Waveform()
        cl.addWidget(self.waveform)

        # 依赖提示
        self.lbl_deps = QLabel("")
        self.lbl_deps.setWordWrap(True)
        self.lbl_deps.setObjectName("ResultHint")
        self.lbl_deps.setStyleSheet(f"color:{tk('err')}; font-size:12px;")
        self.lbl_deps.hide()
        cl.addWidget(self.lbl_deps)
        cl.addStretch(1)

        col_left_lay.addWidget(card_left, 0)

        self.record_buttons = {}
        record_row = QHBoxLayout()
        record_row.setSpacing(PAGE_COLUMN_GAP)
        for mode, title in ((self.MODE_HOLD, "录音 A"), (self.MODE_CLICK, "录音 B")):
            card = make_card("VoiceCapture" + mode)
            self._func_cards.append(card)
            layout = QVBoxLayout(card)
            layout.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, 8)
            layout.setSpacing(4)
            hint = "点击开始，再次点击结束" if mode == self.MODE_CLICK else ""
            self._install_section_head(layout, title, hint)
            if mode == self.MODE_HOLD:
                button = _HoldButton("按住/松开")
                button.pressed.connect(lambda: self._start_recording(self.MODE_HOLD))
                button.released.connect(lambda: self._stop_recording(self.MODE_HOLD))
            else:
                button = QPushButton("点击开始/结束")
                button.clicked.connect(self._on_click_record)
            button.setCursor(Qt.PointingHandCursor)
            apply_btn_download(button)
            self.record_buttons[mode] = button
            layout.addWidget(button)
            record_row.addWidget(card, 1)
        col_left_lay.addLayout(record_row)

        self.draft = QPlainTextEdit()
        self.draft.setReadOnly(True)
        self.draft.setAccessibleName("最近一段识别草稿")
        self.draft.setPlaceholderText("等待分段识别…")
        self.draft.setFixedHeight(54)
        self.draft.hide()
        col_left_lay.addWidget(self.draft)

        upload_card = make_card("VoiceUploadCard")
        self._func_cards.append(upload_card)
        upload = QVBoxLayout(upload_card)
        upload.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, 8)
        self._install_section_head(upload, "上传音频")
        self.btn_file = _AudioDropButton()
        self.btn_file.clicked.connect(self._on_pick_audio_file)
        self.btn_file.file_dropped.connect(self._start_file_transcribe)
        upload.addWidget(self.btn_file)
        col_left_lay.addWidget(upload_card)
        card_right = make_card("CardVoiceRight")
        self._func_cards.append(card_right)
        cr = QVBoxLayout(card_right)
        cr.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, 6)
        cr.setSpacing(4)
        self._install_section_head(cr, "转写结果")

        # 记录卡滚动区
        self.records_scroll = QScrollArea()
        self.records_scroll.setObjectName("VoiceRecordsScroll")
        self.records_scroll.setWidgetResizable(True)
        self.records_scroll.setFrameShape(QFrame.NoFrame)
        self.records_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.records_scroll.setAttribute(Qt.WA_StyledBackground, True)
        self.records_scroll.setStyleSheet(
            "#VoiceRecordsScroll{background:transparent;border:none;}"
            "#VoiceRecordsScroll > QWidget > QWidget{background:transparent;}"
        )
        try:
            self.records_scroll.viewport().setAutoFillBackground(False)
            self.records_scroll.viewport().setStyleSheet("background:transparent;")
        except Exception:
            pass
        self.records_host = _RecordsHost()
        self.records_host.setObjectName("VoiceRecordsHost")
        self.records_host.setAttribute(Qt.WA_StyledBackground, True)
        self.records_host.setMinimumWidth(0)
        self.records_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.records_host.setStyleSheet("#VoiceRecordsHost{background:transparent;border:none;}")
        self.records_host.blank_clicked.connect(self._clear_rec_sel)
        self.records_layout = QVBoxLayout(self.records_host)
        self.records_layout.setContentsMargins(0, 0, 0, 0)
        self.records_layout.setSpacing(6)
        self.records_layout.setAlignment(Qt.AlignTop)
        self.records_layout.addStretch(1)
        self.records_scroll.setWidget(self.records_host)
        try:
            self.records_scroll.viewport().installEventFilter(self)
            self.records_scroll.installEventFilter(self)
            self.records_host.installEventFilter(self)
        except Exception:
            pass
        cr.addWidget(self.records_scroll, 1)

        self.records_scroll.setMinimumHeight(115)
        col_left_lay.addWidget(card_right, 1)
        cols.addWidget(col_left, 3)
        voice_card = make_card("CardReaderVoices")
        self._func_cards.append(voice_card)
        voices = QVBoxLayout(voice_card)
        voices.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        voices.setSpacing(6)
        self._install_section_head(voices, "阅读器朗读音色")
        engine_row = QHBoxLayout()
        self.reader_engine = QComboBox()
        self.reader_engine.setAccessibleName("阅读器朗读引擎")
        self.reader_engine.setMinimumWidth(0)
        self.reader_engine.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.reader_engine.addItem("自动 · 优先 NeuTTS Mini 1", "auto")
        self.reader_engine.addItem("Qwen3-TTS", "qwen")
        engine_row.addWidget(self.reader_engine, 1)
        self._mini_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.mini_install = QPushButton("安装 NeuTTS")
        self.mini_install.clicked.connect(self._install_reader_mini)
        engine_row.addWidget(self.mini_install)
        voices.addLayout(engine_row)
        self._qwen_voices = {g: selected_voice({}, g) for g in VOICE_CHOICES}
        self._mini_voice = "wei"
        self._using_mini = False
        self.reader_voice_combos = {}
        for gender, choices in VOICE_CHOICES.items():
            row = QHBoxLayout()
            label = QLabel(gender + "声")
            label.setObjectName("CalcFieldLabel")
            combo = QComboBox()
            combo.setAccessibleName("阅读器" + gender + "声")
            combo.setMinimumWidth(0)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            for name, description in choices.items():
                combo.addItem(f"{name} · {description}", name)
            combo.setCurrentIndex(combo.findData(selected_voice({}, gender)))
            combo.currentIndexChanged.connect(self._reader_voice_changed)
            self.reader_voice_combos[gender] = combo
            label.setBuddy(combo)
            row.addWidget(label)
            row.addWidget(combo, 1)
            voices.addLayout(row)
        self.reader_engine.currentIndexChanged.connect(self._reader_engine_changed)
        self._sync_reader_engine()
        right_column = QVBoxLayout()
        right_column.setSpacing(PAGE_ROW_GAP)
        right_column.addWidget(voice_card)

        log_card = make_card("VoiceLogCard")
        self._func_cards.append(log_card)
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(CARD_LEFT_GAP, self._ROW_TOP_PAD, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        self.log_panel = SharedLogPanel(log_card)
        self.log_panel.title.setText("操作记录")
        self.log_panel.box.setLineWrapMode(QTextEdit.NoWrap)
        self.log_panel.box.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.log_panel.box.document().setMaximumBlockCount(80)
        self.log_panel.refresh_theme()
        log_layout.addWidget(self.log_panel)
        right_column.addWidget(log_card, 1)
        cols.addLayout(right_column, 2)

        self.outer_scroll.setWidget(body)

    def _install_section_head(self, layout, title: str, hint: str = "") -> QLabel:
        """在卡片 layout 顶端放一行等高的分区标题。

        左右两栏标题共用同一行高（_SECTION_HDR_H），文字垂直居中，
        保证「录音」与「转写结果」标题文字顶端对齐。
        """
        head = QWidget()
        head.setObjectName("CardTitleHead")
        head.setAttribute(Qt.WA_StyledBackground, True)
        head.setStyleSheet("#CardTitleHead{background:transparent;border:none;}")
        head.setFixedHeight(self._SECTION_HDR_H)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)

        lbl = QLabel(title)
        lbl.setProperty("role", "card-title")
        restyle_card_title(lbl)
        lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        hl.addWidget(lbl, 0, Qt.AlignVCenter)
        hl.addStretch(1)
        if hint:
            note = QLabel(hint)
            note.setObjectName("ResultHint")
            note.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            hl.addWidget(note)

        layout.insertWidget(0, head)
        self._theme_titles.append(lbl)
        return lbl

    def _install_reader_mini(self):
        try:
            os.startfile(os.path.join(self._mini_path, "2安装-模型.bat"), arguments="--neutts-only")
        except OSError:
            self.log_panel.box.append("请在程序目录运行 2安装-模型.bat 安装朗读模型。")

    def _sync_reader_engine(self):
        ready = mini_ready(self._mini_path)
        self.mini_install.setVisible(not ready)
        self.reader_engine.setItemText(0, "NeuTTS Mini 1" if ready else "自动 · 当前 Qwen3-TTS")
        self._using_mini = ready and self.reader_engine.currentData() == "auto"
        choices = MINI_VOICES if self._using_mini else VOICE_CHOICES
        for gender, combo in self.reader_voice_combos.items():
            blocked = combo.blockSignals(True)
            combo.clear()
            for name, desc in choices[gender].items():
                combo.addItem(f"{name} · {desc}", name)
            value = self._qwen_voices[gender]
            if self._using_mini:
                value = self._mini_voice if gender == "男" else "mei"
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.blockSignals(blocked)

    def _reader_engine_changed(self, index):
        self._sync_reader_engine()
        self._reader_voice_changed(index)

    def _reader_voice_changed(self, _index):
        if self._using_mini:
            self._mini_voice = self.reader_voice_combos["男"].currentData()
        else:
            self._qwen_voices = {g: c.currentData() for g, c in self.reader_voice_combos.items()}
        if self._prefs_dirty:
            self._prefs_dirty()

    def export_settings(self) -> dict:
        """写入 user.txt 的语音录入段。"""
        return {
            "model": str(self.combo_model.currentData() or ""),
            "reader_voices": dict(self._qwen_voices),
            "reader_engine": self.reader_engine.currentData(),
            "mini_voice": self._mini_voice,
        }

    def apply_settings(self, data: dict):
        """恢复模型及朗读音色。"""
        data = data or {}
        self._qwen_voices = {g: selected_voice(data, g) for g in VOICE_CHOICES}
        self._mini_voice = data.get("mini_voice", "wei")
        blocked = self.reader_engine.blockSignals(True)
        self.reader_engine.setCurrentIndex(int(data.get("reader_engine") == "qwen"))
        self.reader_engine.blockSignals(blocked)
        self._sync_reader_engine()
        if "model" in data:
            key = str(data.get("model") or "")
            idx = self.combo_model.findData(key)
            if idx >= 0:
                self._model_chosen = True
                self.combo_model.blockSignals(True)
                self.combo_model.setCurrentIndex(idx)
                self.combo_model.blockSignals(False)
                if self.isVisible():
                    self.refresh_deps()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_reader_engine()
        # 从「关于」装完依赖再切回来时，重新探测并更新红字提示
        self.refresh_deps()
        if self._state == "idle":
            self._reload_records_from_disk()

    def eventFilter(self, obj, ev):
        if ev is not None and ev.type() == QEvent.MouseButtonPress:
            try:
                if ev.button() == Qt.LeftButton and self._click_is_records_blank(obj, ev):
                    self._clear_rec_sel()
            except Exception:
                pass
        return super().eventFilter(obj, ev)

    def _click_is_records_blank(self, obj, ev) -> bool:
        """点在转写结果滚动区空白（不是某张记录卡）上。"""
        scroll = getattr(self, "records_scroll", None)
        host = getattr(self, "records_host", None)
        if scroll is None:
            return False
        vp = scroll.viewport()
        if obj not in (vp, scroll, host):
            return False
        w = None
        try:
            gpos = ev.globalPos()
            w = QApplication.widgetAt(gpos)
        except Exception:
            w = None
        while w is not None:
            if isinstance(w, _RecordCard):
                return False
            if w in (vp, scroll, host):
                return True
            w = w.parentWidget()
        return obj in (vp, scroll, host)

    def refresh_deps(self, index=None):
        if self._closing:
            return
        if index is not None:
            self._model_chosen = True
        self._deps_generation += 1
        self._file_deps = None
        self._capture_deps_ready = False
        self._refresh_record_btn()
        # 合并显示页面、恢复偏好和连续切换模型引起的重复刷新。
        self._deps_timer.start()

    def _check_dependencies(self):
        model = self.combo_model.currentData() if self._model_chosen else None
        QThreadPool.globalInstance().start(_VoiceScan(
            self._deps_generation, _inspect_voice_models, self._dependencies_ready, model))

    def _dependencies_ready(self, generation, result, error):
        if self._closing or generation != self._deps_generation:
            return
        if error:
            self._file_deps = (False, [error])
            self._show_deps(self._file_deps)
            return
        model, local, capture, self._file_deps = result
        combo = self.combo_model
        blocked = combo.blockSignals(True)
        try:
            for i, (key, label) in enumerate(MODEL_CHOICES):
                tag = "本地" if key in local else "需下载"
                combo.setItemText(i, f"{label}  [{tag}]")
            combo.setCurrentIndex(combo.findData(model))
        finally:
            combo.blockSignals(blocked)
        self._model_chosen = True
        self._show_deps(capture)

    def _show_deps(self, result):
        ok, missing = result
        self._capture_deps_ready = ok
        lbl = getattr(self, "lbl_deps", None)
        if lbl is not None:
            if ok:
                lbl.clear()
                lbl.hide()
            else:
                uniq = list(dict.fromkeys(missing or []))
                pkgs = " ".join(uniq)
                lbl.setText(f"缺少：{pkgs}")
                lbl.setStyleSheet(f"color:{tk('err')}; font-size:12px;")
                lbl.show()
        if self._state == "idle":
            self._refresh_record_btn()

    # ── 主题 ──────────────────────────────────────────────────────────
    def refresh_theme(self, *_):
        self.btn_file.restyle()
        self.waveform.update()
        for t in self._theme_titles:
            restyle_card_title(t)
        for c in self._func_cards:
            restyle_card_frame(c)
        if self._state == "idle":
            self.lbl_status.setStyleSheet(f"color:{tk('text_mut')}; font-size:13px;")
        lbl = getattr(self, "lbl_deps", None)
        if lbl is not None and lbl.isVisible():
            lbl.setStyleSheet(f"color:{tk('err')}; font-size:12px;")
        for card in self._record_cards:
            self._restyle_record_card(card)
        self.log_panel.refresh_theme()
        self._refresh_record_btn()

    def _restyle_record_card(self, card):
        """按主题刷写单张记录卡样式。"""
        if card is None:
            return
        name = "VoiceRecordCard"
        accent = tk("accent")
        hover = tk("accent_hover")
        border = tk("border")
        text = tk("text")
        kind = getattr(card, "kind", "rec")
        seq_col = tk("ok") if kind == "file" else tk("accent")
        time_col = tk("text_mut")
        rowbg = tk("row_bg")
        selected = card is getattr(self, "_selected_rec", None)
        # 选中只换颜色、不改线宽，避免 1px↔2px 把卡片撑一下抖动
        bd = accent if selected else border
        card.setStyleSheet(
            f"#VoiceRecordCard{{background:{rowbg};border:2px solid {bd};"
            f"border-radius:8px;}}"
            f"QLabel#VRecSeq{{background:transparent;color:{seq_col};"
            f"font-size:12px;font-weight:700;border:none;}}"
            f"QLabel#VRecTime{{background:transparent;color:{time_col};"
            f"font-size:11px;border:none;}}"
            f"QLabel#VRecText{{background:transparent;color:{text};"
            f"font-size:13px;border:none;padding:0;margin:0;}}"
            f"QPushButton#VRecEdit{{background:{accent};color:#ffffff;"
            f"border:none;border-radius:5px;padding:2px 10px;font-size:12px;}}"
            f"QPushButton#VRecEdit:hover{{background:{hover};}}"
            f"QPushButton#VRecCopy{{background:transparent;color:{time_col};"
            f"border:1px solid {border};border-radius:5px;"
            f"padding:1px 8px;font-size:12px;}}"
            f"QPushButton#VRecCopy:hover{{color:{text};border-color:{time_col};}}"
            f"QPushButton#VRecDel{{background:transparent;color:{time_col};"
            f"border:none;border-radius:5px;padding:1px 6px;font-size:12px;}}"
            f"QPushButton#VRecDel:hover{{color:{tk('err')};}}"
            f"QPushButton#VRecPlay{{background:transparent;border:none;padding:0;"
            f"border-radius:5px;}}"
            f"QPushButton#VRecPlay:hover{{background:rgba(148,163,184,0.18);}}"
            f"QPushButton#VRecPlay:disabled{{background:transparent;}}"
        )
        if hasattr(card, "refresh_play_icon"):
            card.refresh_play_icon()
        if hasattr(card, "_elide_seq"):
            card._elide_seq()
        if hasattr(card, "_elide_text"):
            card._elide_text()

    # ── 模型 ──────────────────────────────────────────────────────────
    # ── 日志 ──────────────────────────────────────────────────────────
    @staticmethod
    def _card_label(card) -> str:
        if card is None:
            return ""
        title = str(getattr(card, "title", "") or "").strip()
        if title:
            return title
        try:
            n = int(getattr(card, "seq", 0) or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            return ""
        return f"{_kind_prefix(getattr(card, 'kind', 'rec'))}{n:02d}"

    def _log(self, text: str, level: str = "info"):
        horizontal = self.log_panel.box.horizontalScrollBar()
        offset = horizontal.value()
        self.log_panel.append(escape(text), level=level)
        horizontal.setValue(offset)

    # ── 录音状态机 ────────────────────────────────────────────────────
    def _refresh_record_btn(self):
        idle = self._state == "idle"
        recording = self._state == "recording"
        self.combo_model.setEnabled(idle)
        self.btn_file.setEnabled(idle and self._file_deps is not None)
        for mode, button in self.record_buttons.items():
            active = recording and mode == self._active_mode
            button.setEnabled((idle and self._capture_deps_ready) or active)
        if recording:
            self.lbl_status.setText(f"● 录音中  {self._elapsed // 60:02d}:{self._elapsed % 60:02d}")
            color = "err"
        elif idle:
            self.lbl_status.setText("正在检查模型…" if self._file_deps is None else "就绪")
            color = "text_mut"
        else:
            self.lbl_status.setText("识别中…")
            color = "warn"
        self.lbl_status.setStyleSheet(f"color:{tk(color)}; font-size:13px;")

    def _on_click_record(self):
        if self._state == "idle":
            self._start_recording(self.MODE_CLICK)
        else:
            self._stop_recording(self.MODE_CLICK)

    def _start_recording(self, mode):
        if self._state != "idle" or self._closing:
            return
        if not self._capture_deps_ready:
            return
        self._active_mode = mode
        self._preview_enabled = self.combo_model.currentData() == ASR
        self.waveform.samples.clear()
        self.waveform.update()
        self.draft.clear()
        self.draft.setVisible(self._preview_enabled)
        self._state = "recording"
        self._elapsed = 0
        self._elapsed_timer.start()
        self._refresh_record_btn()

        self._recorder = RecordWorker(SAMPLE_RATE, parent=self, preview=self._preview_enabled)
        self._recorder.waveform.connect(self._on_waveform)
        self._recorder.preview_audio.connect(self._on_preview_audio)
        self._recorder.finished_audio.connect(self._on_audio_ready)
        self._recorder.fail.connect(self._on_fail)
        self._recorder.finished.connect(self._recorder.deleteLater)
        self._recorder.start()
        self._log("开始录音")

    def _on_waveform(self, samples):
        if self._state == "recording" and self.sender() is self._recorder:
            self.waveform.samples.extend(samples)
            self.waveform.update()

    def _on_preview_audio(self, audio):
        if self._state != "recording" or not self._preview_enabled or self.sender() is not self._recorder:
            return
        try:
            if self._live is None:
                self._live = LiveAsrSession(language=None, parent=self)
                self._live.draft.connect(self._show_draft)
                self._live.done.connect(self._on_done)
                self._live.fail.connect(self._on_preview_fail)
            self._live.feed(audio)
        except (OSError, ValueError) as exc:
            self._on_preview_fail(str(exc))

    def _show_draft(self, text):
        if self._state == "recording" and self.sender() is self._live:
            self.draft.setPlainText("草稿 · " + text)

    def _close_preview(self):
        if self._live is not None:
            self._live.close()
            self._live = None
        self._preview_enabled = False

    def _on_preview_fail(self, detail):
        self._close_preview()
        self.draft.hide()
        self._log(f"分段预览已关闭 · {detail}", level="warn")
        if self._pending_audio_path and self._state == "transcribing":
            self._transcribe_saved_file(self._pending_audio_path)

    def _stop_recording(self, mode):
        if self._state != "recording" or self._active_mode != mode:
            return
        if self._recorder is not None:
            self._recorder.stop()
        self._elapsed_timer.stop()
        self._state = "transcribing"
        self._refresh_record_btn()

    def _tick_elapsed(self):
        self._elapsed += 1
        if self._state == "recording":
            self._refresh_record_btn()

    def _on_fail(self, msg: str):
        self._pending_audio_path = ""
        self._pending_duration = 0.0
        self._pending_from_upload = False
        self._reset_idle()
        self._log(msg.replace("\n", " · "), level="err")

    def _on_audio_ready(self, audio, samplerate: int):
        """录音结束：先把 wav 落到 VoiceEdit，再调用模型转写。"""
        if self._closing:
            return
        if audio is None or len(audio) < 0.3 * samplerate:
            self._on_fail("录音太短，请重新录制")
            return
        wav_path = save_recording_wav(audio, samplerate)
        if not wav_path:
            self._on_fail(ve_op_msg("写入失败", extra="录音"))
            return
        self._log(ve_op_msg("写入", wav_path))
        self._pending_audio_path = wav_path
        self._pending_from_upload = False
        try:
            n = int(getattr(audio, "size", None) or len(audio))
            sr = float(samplerate or SAMPLE_RATE) or float(SAMPLE_RATE)
            self._pending_duration = (float(n) / sr) if n > 0 else 0.0
        except Exception:
            self._pending_duration = float(self._elapsed or 0)
        if self._pending_duration <= 0:
            self._pending_duration = audio_duration_sec(wav_path)
        self._log("已保存，识别中")
        self.lbl_status.setText("● 已保存，识别中")
        self.lbl_status.setStyleSheet(f"color:{tk('warn')}; font-size:13px;")

        model_size = self.combo_model.currentData() or pick_default_model()
        if self._live is not None:
            try:
                self._live.finish(wav_path)
            except OSError as exc:
                self._on_preview_fail(str(exc))
            return
        self._transcriber = TranscribeWorker(
            audio,
            samplerate,
            model_size=model_size,
            language=None,
            parent=self,
            force_cpu=True,
            use_subprocess=True,
        )
        self._run_transcriber()

    # ── 上传音频 ──────────────────────────────────────────────────────
    def _on_pick_audio_file(self):
        if self._state != "idle":
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择音频",
            voice_edit_work_dir(),
            "音频文件 (" + " ".join("*" + ext for ext in _MEDIA_EXTENSIONS) + ");;所有文件 (*.*)",
        )
        if path:
            self._start_file_transcribe(path)

    def _start_file_transcribe(self, path: str):
        path = (path or "").strip()
        if self._state != "idle":
            return
        if self._file_deps is None or self._closing:
            return
        ok, missing = self._file_deps
        if not ok:
            self._log("缺少：" + "、".join(missing), level="warn")
            return
        if not os.path.isfile(path):
            self._log("找不到所选音频文件", level="err")
            return
        self._pending_audio_path = path
        self._pending_from_upload = True
        self._pending_duration = audio_duration_sec(path)
        self._state = "transcribing"
        self._refresh_record_btn()
        self._log("开始识别 · " + os.path.basename(path))
        self.lbl_status.setText("● 识别中")
        self.lbl_status.setStyleSheet(f"color:{tk('warn')}; font-size:13px;")
        self._transcribe_saved_file(path)

    def _transcribe_saved_file(self, path):
        model_size = self.combo_model.currentData() or pick_default_model()
        self._transcriber = TranscribeFileWorker(
            path,
            model_size=model_size,
            language=None,
            parent=self,
            force_cpu=True,
        )
        self._run_transcriber()

    def _run_transcriber(self):
        self._transcriber.finished.connect(self._transcriber.deleteLater)
        self._transcriber.status.connect(self.lbl_status.setText)
        self._transcriber.done.connect(self._on_done)
        self._transcriber.fail.connect(self._on_fail)
        self._transcriber.start()

    def _on_done(self, text: str):
        text = (text or "").strip()
        audio_path = self._pending_audio_path or ""
        from_upload = bool(self._pending_from_upload)
        self._pending_audio_path = ""
        self._pending_duration = 0.0
        self._pending_from_upload = False
        txt_path = ""
        if text and audio_path:
            if from_upload:
                txt_path = save_transcript_versioned(text, audio_path)
            else:
                txt_path = save_transcript_beside(text, audio_path)
            if txt_path:
                self._log(ve_op_msg("写入", txt_path))
            else:
                self._log(ve_op_msg("写入失败", extra="转写文本"), level="err")
        self._reset_idle()
        self._reload_records_from_disk(force=True)
        want = "file" if from_upload else "rec"
        tag = _record_title(want, self._rec_seq + 1, audio_path, txt_path)
        if text:
            self._log(f"识别完成 · {tag}" if tag else "识别完成", level="ok")
        else:
            self._log("识别完成，无文字", level="warn")
        self.lbl_status.setText("● 识别完成" if text else "● 无文字")
        self.lbl_status.setStyleSheet(
            f"color:{tk('ok' if text else 'warn')}; font-size:13px;"
        )

    # ── 记录卡 ────────────────────────────────────────────────────────
    def _update_empty_hint(self):
        """空记录区不再放教程占位。"""
        hint = getattr(self, "_empty_hint", None)
        if hint is not None:
            hint.setVisible(False)

    def _records_disk_sig(self, rows):
        return tuple(
            (
                str(r.get("audio_path") or ""),
                str(r.get("txt_path") or ""),
                round(float(r.get("mtime") or 0), 2),
            )
            for r in rows
        )

    def _on_rec_card_selected(self, card):
        """点选转写记录（录音 / 文传均可）；取消选中请点空白处。"""
        if card is None or card not in self._record_cards:
            return
        if self._selected_rec is card:
            return
        self._selected_rec = card
        self._sync_rec_play_sel()

    def _clear_rec_sel(self):
        if self._selected_rec is None:
            self._sync_rec_play_sel()
            return
        self._selected_rec = None
        self._sync_rec_play_sel()

    def _sync_rec_play_sel(self):
        """重刷记录卡的选中描边。

        v9.18 起不再把选中路径同步给 CosVoice3 页签（原内嵌克隆面板已拆走）。
        """
        for c in self._record_cards:
            try:
                c.restyle()
            except Exception:
                pass

    def _reload_records_from_disk(self, *, force=False):
        """转写结果以 VoiceEdit 目录为准：开机、切回本页、识别完都从这里重建。"""
        if self._playing_card is not None and not force:
            return
        if self._closing:
            return
        self._records_generation += 1
        if force:
            self._records_sig = None
        QThreadPool.globalInstance().start(_VoiceScan(
            self._records_generation, list_voice_edit_records, self._records_ready))

    def _records_ready(self, generation, rows, error):
        if self._closing or generation != self._records_generation:
            return
        if error:
            self._log("读取转写记录失败：" + error, level="warn")
            return
        sig = self._records_disk_sig(rows)
        if sig != getattr(self, "_records_sig", None):
            self._records_sig = sig
            self._rebuild_record_cards(rows)

    def _rebuild_record_cards(self, rows):
        self._stop_record_player()
        self._selected_rec = None
        for card in list(self._record_cards):
            self.records_layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self._record_cards.clear()
        self._rec_seq = 0
        self._file_seq = 0
        self._record_timer.stop()
        self._record_queue = deque(rows)
        self._insert_record_batch()

    def _insert_record_batch(self):
        if self._closing:
            return
        for _ in range(min(4, len(self._record_queue))):
            rec = self._record_queue.popleft()
            self._add_record(
                rec.get("text") or "",
                audio_path=rec.get("audio_path") or "",
                duration_sec=rec.get("duration") or 0,
                txt_path=rec.get("txt_path") or "",
            )
        if self._record_queue:
            self._record_timer.start()
        else:
            self._update_empty_hint()
            QTimer.singleShot(0, self._scroll_records_to_bottom)

    def _add_record(self, text: str, audio_path: str = "", duration_sec: float = 0.0, txt_path: str = ""):
        """追加一张记录卡（录音 / 文传各自从 01 编号）。"""
        kind = _record_kind(audio_path, txt_path)
        if kind == "file":
            self._file_seq += 1
            seq = self._file_seq
        else:
            self._rec_seq += 1
            seq = self._rec_seq
        card = _RecordCard(
            seq, duration_sec, text, audio_path, self, txt_path=txt_path, kind=kind,
        )
        card.edit_requested.connect(self._on_record_edit)
        card.copy_requested.connect(self._on_record_copy)
        card.remove_requested.connect(self._on_record_remove)
        card.select_requested.connect(self._on_rec_card_selected)
        card.restyle()
        self._record_cards.append(card)
        n = self.records_layout.count()
        self.records_layout.insertWidget(max(0, n - 1), card)
        card.show()
        self._update_empty_hint()

    def _scroll_records_to_bottom(self):
        bar = self.records_scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())

    def _on_record_edit(self, text: str):
        """记录卡「跳转文本页」：把内容送进独立的「文本编辑」页。"""
        card = self.sender()
        tag = self._card_label(card)
        fn = self._goto_editor_cb
        if callable(fn):
            try:
                fn(text)
                self._log(f"已跳转文本页 · {tag}" if tag else "已跳转文本页")
                return
            except Exception:
                pass
        QApplication.clipboard().setText(text)
        self._log(f"已复制 {tag}" if tag else "已复制")

    def _on_record_copy(self, text: str):
        QApplication.clipboard().setText(text)
        card = self.sender()
        tag = self._card_label(card)
        self._log(f"已复制 {tag}" if tag else "已复制")

    def _on_record_remove(self, card):
        target = card if isinstance(card, _RecordCard) else None
        if target is None or target not in self._record_cards:
            return
        if target is self._playing_card:
            self._stop_record_player()
        tag = self._card_label(target)
        if self._selected_rec is target:
            self._selected_rec = None
        removed = delete_voice_edit_record(
            getattr(target, "audio_path", "") or "",
            getattr(target, "txt_path", "") or "",
        )
        if removed:
            self._log(ve_op_msg("删除", *removed))
        self._reload_records_from_disk(force=True)
        self._log(f"已删除 {tag}" if tag else "已删除记录")

    def _on_record_play(self, card):
        """播放 / 暂停当前这条录音。"""
        if card is None:
            return
        path = (getattr(card, "audio_path", "") or "").strip()
        if not path or not os.path.isfile(path):
            self._log("没有可播放的声音文件", level="warn")
            return
        if card is self._playing_card:
            self._stop_record_player()
            return
        self._play_record_path(card, path)

    def _mark_playing_card(self, card):
        self._playing_card = card
        for c in self._record_cards:
            c.set_playing(c is card)

    def _stop_record_player(self, *, wait: bool = False):
        p = self._player
        self._player = None
        self._mark_playing_card(None)
        if p is None:
            return
        try:
            if hasattr(p, "stop"):
                p.stop()
        except Exception:
            pass
        if not wait:
            return
        try:
            from utils.qthread_util import stop_qthread
            stop_qthread(p, name="voice-record-play", timeout_ms=400)
        except Exception:
            pass

    def _on_record_play_finished(self, worker=None):
        if worker is not None and self._player is not None and worker is not self._player:
            return
        if self._player is worker:
            self._player = None
        self._mark_playing_card(None)

    def _on_record_play_fail(self, msg: str, path: str, worker=None):
        if worker is not None and self._player is not None and worker is not self._player:
            return
        self._on_record_play_finished(worker)
        if path and os.path.isfile(path):
            try:
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
                return
            except Exception:
                pass
        self._log((msg or "播放失败").replace("\n", " · "), level="err")

    def _play_record_path(self, card, path: str):
        self._stop_record_player()
        if os.path.splitext(path)[1].lower() == ".wav":
            try:
                from utils.cosyvoice_clone import PlayWavWorker
                worker = PlayWavWorker(path, parent=self)
                self._player = worker
                worker.fail.connect(
                    lambda m, p=path, w=worker: self._on_record_play_fail(m, p, w)
                )
                worker.finished.connect(
                    lambda w=worker: self._on_record_play_finished(w)
                )
                self._mark_playing_card(card)
                worker.start()
                return
            except Exception:
                pass
        self._mark_playing_card(None)
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as e:
            self._log(f"无法播放：{e}", level="err")

    def _reset_idle(self):
        self._close_preview()
        if self._active_mode is not None:
            self.waveform.samples.clear()
            self.waveform.update()
            self.draft.hide()
        self._active_mode = None
        self._elapsed_timer.stop()
        self._state = "idle"
        self._recorder = None
        self._transcriber = None
        self._refresh_record_btn()

    # ── 主窗口回调注入 ───────────────────────────────────────────────
    def set_prefs_dirty_callback(self, fn):
        """主窗口注入：有变动时安排 user.txt 落盘。"""
        self._prefs_dirty = fn

    def set_goto_editor_callback(self, fn):
        """主窗口注入：把一段文字送进「文本编辑」页（record_mode 等）。"""
        self._goto_editor_cb = fn

    def set_goto_paste_callback(self, fn):
        """兼容主窗口注入（本页已无「送到粘贴助手」入口）。"""
        self._goto_paste_cb = fn

    def shutdown(self):
        self._closing = True
        self._deps_timer.stop()
        self._record_timer.stop()
        self._record_queue.clear()
        self._close_preview()
        try:
            self._elapsed_timer.stop()
        except Exception:
            pass
        try:
            self._stop_record_player(wait=True)
        except Exception:
            pass
        rec = self._recorder
        if rec is not None:
            try:
                rec.stop()
            except Exception:
                pass
            try:
                if rec.isRunning():
                    rec.wait(1500)
            except Exception:
                pass
        tr = self._transcriber
        if tr is not None:
            try:
                stop_qthread(tr, name="voice-transcribe")
            except Exception:
                pass
        self._state = "idle"
