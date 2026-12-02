# pages/page_yun.py
# 文件传输站。界面按 pages/yun/web 来：纸色底、文件色块、绿色配对卡。
# 收件箱在公共保存目录下的 yunData。本页只连本机管理端。

from __future__ import annotations

import functools
import os
import queue
import re
import shutil
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QApplication, QBoxLayout, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from utils.logger import get_logger
from utils import yun_discover, yun_host
from utils.yun_qr import qr_matrix

log = get_logger(__name__)


def _guarded(fn):
    """界面槽函数出错只记日志、不往外抛，避免拖垮整个程序。"""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except Exception:
            log.exception("文件传输站操作失败 %s", fn.__name__)
            try:
                self._status("操作没有完成，请重试。")
            except Exception:
                pass
    return wrapper

_INK = "#192c2c"
_MUTED = "#526461"
_LINE = "#d4dcd4"
_PAPER = "#f6f6ef"
_CARD = "#ffffff"
_PAIR = "#e6f2d1"
_TILES = {
    "music": "#c4a0f2",
    "image": "#f6bd47",
    "video": "#fc9a91",
    "document": "#90c7ef",
    "data": "#b5d969",
}
_DOTS = {
    "music": "#8b48c9",
    "image": "#ad7009",
    "video": "#c64449",
    "document": "#377da8",
    "data": "#648324",
}
_CATEGORIES = (
    ("all", "全部"),
    ("music", "音乐"),
    ("image", "图片"),
    ("video", "视频"),
    ("document", "文档"),
    ("data", "数据"),
)
_CAT_NAME = dict(_CATEGORIES)
_AVATAR_GROUPS = ("水果", "角色", "动物", "物品")
_AVATAR_NAMES = (
    "苹果 梨 橙子 柠檬 香蕉 葡萄 西瓜 草莓 菠萝 樱桃 水蜜桃 猕猴桃 牛油果 椰子 芒果 哈密瓜 龙头 星星 番茄 蓝莓",
    "击剑手 魔法师 宇航员 海盗旗 厨师 侦探 忍者 画家 农夫 飞行员 国王 弓箭 潜水面镜 机器人 幽灵 小丑 消防员 攀岩者 精灵 歌手",
    "小猫 小狗 兔子 棕熊 熊猫 狐狸 青蛙 企鹅 考拉 狮子 奶牛 小鹿 老鼠 小猪 老虎 鲸鱼 大象 灰狼 猫头鹰 乌龟",
    "相机 手柄 红皮书 钥匙 茶杯 灯泡 火箭 收音机 沙漏 雨伞 背包 电视 指南针 试管 铅笔 闹钟 礼盒 帆船 耳机 摇杆",
)
_AVATAR_NAMES = tuple(tuple(line.split()) for line in _AVATAR_NAMES)
_OFFICE = re.compile(r"\.(docx|xlsx|pptx|odt|ods|odp)$", re.I)
_ATLAS = None
_ATLAS_TRIED = False


def _size_text(n) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    if n < 1024:
        return f"{n} B"
    if n < 1048576:
        return f"{n / 1024:.1f} KB"
    if n < 1073741824:
        return f"{n / 1048576:.1f} MB"
    return f"{n / 1073741824:.2f} GB"


def _when(stamp) -> str:
    try:
        return datetime.fromtimestamp(int(stamp)).strftime("%Y/%m/%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


def _clock(left: int) -> str:
    return f"{left // 60}:{left % 60:02d}"


def _read_text(path: Path):
    raw = path.read_bytes()[:65537]
    sample = raw[:65536]
    truncated = len(raw) > 65536
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = sample.decode("utf-16", errors="replace")
    else:
        try:
            text = sample.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = sample.decode("gb18030", errors="replace")
    return text, truncated


def _atlas() -> QPixmap:
    global _ATLAS, _ATLAS_TRIED
    if not _ATLAS_TRIED:
        _ATLAS_TRIED = True
        pix = QPixmap(str(yun_host.YUN_DIR / "web" / "avatars.png"))
        _ATLAS = pix if not pix.isNull() else QPixmap()
    return _ATLAS


def _avatar_slot(seed):
    match = re.match(r"[0-9a-fA-F]+", str(seed or ""))
    if not match:
        return None
    return int(match.group(0), 16) % 80


def _avatar_title(seed) -> str:
    slot = _avatar_slot(seed)
    if slot is None:
        return "历史设备"
    row, col = divmod(slot, 20)
    try:
        return f"{_AVATAR_GROUPS[row]} · {_AVATAR_NAMES[row][col]}"
    except IndexError:
        return ""


def _avatar_pixmap(seed, size: int) -> QPixmap:
    slot = _avatar_slot(seed)
    atlas = _atlas()
    if slot is None or atlas.isNull():
        pix = QPixmap(size, size)
        pix.fill(QColor("#e7eadd"))
        painter = QPainter(pix)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#778679"))
        scale = size / 48
        painter.drawRect(int(18 * scale), int(9 * scale), max(1, int(12 * scale)), max(1, int(12 * scale)))
        painter.drawRect(int(12 * scale), int(27 * scale), max(1, int(24 * scale)), max(1, int(12 * scale)))
        painter.end()
        return pix
    row, col = divmod(slot, 20)
    chip = atlas.copy(col * 48, row * 48, 48, 48)
    if chip.isNull():
        return _avatar_pixmap("", size)
    return chip.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def _avatar(seed, size: int) -> QLabel:
    label = QLabel()
    label.setFixedSize(size, size)
    label.setPixmap(_avatar_pixmap(seed, size))
    title = _avatar_title(seed)
    if title:
        label.setToolTip(title)
    label.setStyleSheet("background:transparent;border:none;")
    return label


def _dot_icon(color: str):
    from PyQt5.QtGui import QIcon
    pix = QPixmap(8, 8)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(0, 0, 8, 8)
    painter.end()
    return QIcon(pix)


def _primary_css() -> str:
    return (
        "QPushButton{background:#192c2c;color:white;border:1px solid #192c2c;"
        "border-radius:8px;padding:8px 15px;font-size:14px;font-weight:600;}"
        "QPushButton:hover{background:#34514b;}"
        "QPushButton:disabled{background:#8ea09a;color:#f4f6f1;}"
    )


def _paste_css() -> str:
    return (
        "QPushButton{background:#d9fa82;color:#192c2c;border:1px solid #192c2c;"
        "border-radius:8px;padding:8px 16px;font-size:14px;font-weight:700;}"
        "QPushButton:hover{background:#c6ee5a;}"
        "QPushButton:disabled{color:#526461;background:#e7eed0;}"
    )


def _outline_css() -> str:
    return (
        "QPushButton{background:#ffffff;color:#192c2c;border:1px solid #d4dcd4;"
        "border-radius:8px;padding:8px 15px;font-size:14px;font-weight:600;}"
        "QPushButton:hover{border-color:#758a7d;}"
        "QPushButton:disabled{color:#8aa099;background:#e8ede4;border-color:#d4dcd4;}"
    )


def _link_css() -> str:
    return (
        "QPushButton{background:transparent;color:#192c2c;border:none;"
        "padding:5px 0;font-size:14px;text-decoration:underline;}"
        "QPushButton:hover{color:#34514b;}"
    )


def _action_css(danger: bool = False) -> str:
    hover = "background:#fff1ec;color:#852c23;" if danger else "background:#ffffff;"
    return (
        "QPushButton{background:#f7f4ea;color:#182125;border:1px solid #8d948c;"
        "border-radius:4px;padding:2px 0;font-size:12px;font-weight:600;}"
        f"QPushButton:hover{{{hover}}}"
    )


def _button(text: str, css: str) -> QPushButton:
    button = QPushButton(text)
    button.setCursor(Qt.PointingHandCursor)
    button.setFocusPolicy(Qt.NoFocus)
    button.setStyleSheet(css)
    return button


def _confirm(parent, title: str, text: str, yes: str, no: str = "取消") -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
    box.setDefaultButton(QMessageBox.No)
    yes_btn = box.button(QMessageBox.Yes)
    no_btn = box.button(QMessageBox.No)
    if yes_btn is not None:
        yes_btn.setText(yes)
    if no_btn is not None:
        no_btn.setText(no)
    return box.exec_() == QMessageBox.Yes


class _ElideLabel(QLabel):
    def __init__(self, text: str, color: str = _INK):
        super().__init__()
        self._full = text
        self._color = color
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumHeight(QFontMetrics(self.font()).height() + 2)

    def sizeHint(self):
        return QSize(24, self.minimumHeight())

    def minimumSizeHint(self):
        return QSize(0, self.minimumHeight())

    def set_color(self, color: str):
        self._color = color
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(QColor(self._color))
        text = self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(0, self.width()))
        painter.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.end()


class _NoteLine(_ElideLabel):
    clicked = pyqtSignal()

    def __init__(self, text: str):
        super().__init__(text)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class _Worker(QThread):
    result = pyqtSignal(object, object, object)

    def __init__(self):
        super().__init__()
        self._jobs = queue.Queue()
        self._stop = False

    def submit(self, token, fn):
        if self._stop:
            return
        self._jobs.put((token, fn))

    def stop(self):
        self._stop = True
        self._jobs.put((None, None))

    def run(self):
        while not self._stop:
            try:
                token, fn = self._jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            if token is None or fn is None:
                break
            try:
                value = fn()
                error = None
            except Exception as exc:
                value = None
                error = getattr(exc, "message", None) or str(exc)
            self.result.emit(token, value, error)


class _QrView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._matrix = None
        self.setFixedSize(132, 132)

    def set_matrix(self, matrix):
        self._matrix = matrix
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        matrix = self._matrix
        if not matrix:
            painter.end()
            return
        count = len(matrix)
        quiet = 4
        span = count + quiet * 2
        cell = min(self.width(), self.height()) / span
        left = (self.width() - cell * span) / 2
        top = (self.height() - cell * span) / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#182923"))
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if not dark:
                    continue
                painter.drawRect(QRectF(
                    left + (x + quiet) * cell,
                    top + (y + quiet) * cell,
                    cell + 0.35,
                    cell + 0.35,
                ))
        painter.end()


class _PageScroll(QScrollArea):
    def sizeHint(self):
        return QSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)


class _Body(QWidget):
    def __init__(self, page):
        super().__init__()
        self._page = page
        self.setObjectName("YunBody")
        self.setStyleSheet(
            "QWidget#YunBody{background:#f6f6ef;color:#192c2c;"
            "font-family:'Microsoft YaHei','Segoe UI';}"
            "*{color:#192c2c;}"
            "QLabel{color:#192c2c;background:transparent;}"
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._page._on_body_resize()


class PageYun(QWidget):
    progress = pyqtSignal(int, int, str)

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(720, 640)

    def __init__(self):
        super().__init__()
        self.setObjectName("YunPage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#YunPage{background:#f6f6ef;}")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._category = "all"
        self._file_items = []
        self._note_items = []
        self._file_key = ""
        self._note_key = ""
        self._expires = 0
        self._invite_url = ""
        self._online = False
        self._admin = False
        self._uploading = False
        self._closing = False
        self._stopped = False
        self._booting = False
        self._sync_job = 0
        self._drop_hot = False
        self._viewer = None
        self._me_info = {}
        self._local_identity = {}
        self._remote_misses = 0
        self._leave_notice = ""
        self._renewing = False
        self._fetching = False
        self._guest_view = False
        self._members_readonly = False
        self._cards = []
        self._file_sig = None
        self._file_paged = False
        self._note_paged = False
        self._devices = []
        self._device_sig = None
        self._device_key = None
        self._want_announce = False
        self._announcing = False
        self._posted_pw = None
        self._joining = False
        self._host_key = None
        self._announcer = yun_discover.HostAnnouncer()
        self._browser = yun_discover.HostBrowser()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._scroll = _PageScroll()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea{background:#f6f6ef;border:none;}")
        self._scroll.viewport().setStyleSheet("background:#f6f6ef;")
        root.addWidget(self._scroll)

        self._body = _Body(self)
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        main = QWidget()
        main.setStyleSheet("background:transparent;")
        main_box = QVBoxLayout(main)
        main_box.setContentsMargins(20, 28, 20, 36)
        main_box.setSpacing(18)
        self.lbl_connection = QLabel("正在连接")
        self.lbl_connection.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_connection.setStyleSheet("color:#526461;background:transparent;font-size:13px;")
        main_box.addWidget(self._build_gate(), 0, Qt.AlignHCenter)
        main_box.addWidget(self._build_home())
        body.addWidget(main)
        self._scroll.setWidget(self._body)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(lambda: self._sync(reset=True))
        self._poll = QTimer(self)
        self._poll.setInterval(4500)
        self._poll.timeout.connect(self._poll_tick)
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick_code)
        self._poll.start()
        self._clock.start()
        self._worker = _Worker()
        self._worker.result.connect(self._on_result)
        self._worker.start()
        self.progress.connect(self._on_progress)
        self._browser.start()
        self._host_timer = QTimer(self)
        self._host_timer.setInterval(1000)
        self._host_timer.timeout.connect(self._refresh_hosts)
        self._host_timer.start()
        self._show_gate("正在连接传输站…", "正在连接")
        self._apply_station_cache()

    def _build_gate(self) -> QWidget:
        self.gate = QFrame()
        self.gate.setStyleSheet(
            "QFrame#YunGate{background:#ffffff;border:1px solid #d4dcd4;border-radius:18px;}"
        )
        self.gate.setObjectName("YunGate")
        self.gate.setMaximumWidth(460)
        box = QVBoxLayout(self.gate)
        box.setContentsMargins(22, 22, 22, 22)
        box.setSpacing(10)
        title = QLabel("连接传输站")
        title.setStyleSheet("color:#192c2c;background:transparent;font-size:37px;font-weight:700;")
        self.lbl_gate = QLabel("正在连接传输站…")
        self.lbl_gate.setWordWrap(True)
        self.lbl_gate.setStyleSheet("color:#526461;background:transparent;font-size:14px;")
        self.btn_start = _button("启动传输站", _primary_css())
        self.btn_start.clicked.connect(self._boot)
        box.addWidget(title)
        box.addWidget(self.lbl_gate)
        box.addSpacing(8)
        box.addWidget(self.btn_start, 0, Qt.AlignLeft)
        return self.gate

    def _build_home(self) -> QWidget:
        self.home = QWidget()
        self.home.setStyleSheet("background:transparent;")
        home = QVBoxLayout(self.home)
        home.setContentsMargins(0, 0, 0, 0)
        home.setSpacing(18)

        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(8)
        heading = QHBoxLayout()
        heading.setSpacing(0)
        h1 = QLabel("文件传输站")
        h1.setStyleSheet("color:#192c2c;background:transparent;font-size:40px;font-weight:700;")
        dot = QLabel(".")
        dot.setStyleSheet("color:#608908;background:transparent;font-size:40px;font-weight:700;")
        heading.addWidget(h1)
        heading.addWidget(dot)
        heading.addStretch(1)
        titles.addLayout(heading)
        self.who = QWidget()
        who_row = QHBoxLayout(self.who)
        who_row.setContentsMargins(0, 0, 0, 0)
        who_row.setSpacing(8)
        self.who_name = QLabel("正在连接…")
        self.who_name.setWordWrap(False)
        self.who_name.setStyleSheet("color:#526461;background:transparent;font-size:12px;")
        self._people = QWidget()
        self._people.setStyleSheet("background:transparent;")
        self._people_row = QHBoxLayout(self._people)
        self._people_row.setContentsMargins(0, 0, 0, 0)
        self._people_row.setSpacing(6)
        self._people_row.addStretch(1)
        who_row.addWidget(self.who_name, 0, Qt.AlignVCenter)
        who_row.addStretch(1)
        who_row.addWidget(self._people, 0, Qt.AlignRight | Qt.AlignVCenter)
        who_row.addWidget(self.lbl_connection, 0, Qt.AlignVCenter)
        titles.addWidget(self.who)
        title_row.addLayout(titles, 1)
        home.addLayout(title_row)

        self._role_row = QBoxLayout(QBoxLayout.LeftToRight)
        self._send_row = QBoxLayout(QBoxLayout.LeftToRight)
        for band in (self._role_row, self._send_row):
            band.setSpacing(18)

        self.session = self._build_session()
        self.manage = self._build_manage()
        self._role_row.addWidget(self.session, 8)
        self._role_row.addWidget(self.manage, 5)

        self.sender = self._build_input()
        self.meet = self.sender
        self._send_row.addWidget(self.sender, 1, Qt.AlignTop)
        self.files_page = self._build_files()
        self.notes_page = self._build_notes()

        home.addLayout(self._role_row)
        home.addLayout(self._send_row)
        home.addWidget(self.files_page)
        home.addWidget(self.notes_page)
        self.home.hide()
        return self.home

    def _build_session(self) -> QFrame:
        card = QFrame()
        card.setObjectName("YunSession")
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        card.setStyleSheet(
            "QFrame#YunSession{background:#ffffff;border:1px solid #d4dcd4;border-radius:18px;}"
        )
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.btn_create = _button("创建", _primary_css())
        self.btn_create.clicked.connect(self._create_host)
        self.btn_exit_room = _button("退出", _outline_css())
        self.btn_exit_room.clicked.connect(self._stop_announce)
        self.btn_exit_room.hide()
        self.chk_no_pw = QCheckBox("免密码")
        self.chk_no_pw.setStyleSheet("QCheckBox{color:#192c2c;background:transparent;font-size:13px;}")
        self.chk_no_pw.setChecked(True)
        self.edit_room_pw = QLineEdit()
        self.edit_room_pw.setPlaceholderText("密码")
        self.edit_room_pw.setMaxLength(4)
        self.edit_room_pw.setFixedWidth(72)
        self.edit_room_pw.setStyleSheet(self._field_css())
        self.edit_room_pw.setEnabled(False)
        self.chk_no_pw.toggled.connect(self._toggle_room_pw)
        self.edit_room_pw.editingFinished.connect(self._password_edited)
        head.addWidget(self.btn_create, 0, Qt.AlignVCenter)
        head.addWidget(self.btn_exit_room, 0, Qt.AlignVCenter)
        self.lbl_host_state = QLabel("")
        self.lbl_host_state.setStyleSheet("color:#526461;background:transparent;font-size:12px;")
        self.lbl_host_state.hide()
        head.addWidget(self.lbl_host_state, 0, Qt.AlignVCenter)
        head.addStretch(1)
        head.addWidget(self.chk_no_pw, 0, Qt.AlignVCenter)
        head.addWidget(self.edit_room_pw, 0, Qt.AlignVCenter)
        self.lbl_host_empty = QLabel("单机使用时，无需创建主机")
        self.lbl_host_empty.setWordWrap(True)
        self.lbl_host_empty.setStyleSheet("color:#526461;background:transparent;font-size:13px;")
        self._host_list = QWidget()
        self._host_list.setStyleSheet("background:transparent;")
        self._host_rows = QVBoxLayout(self._host_list)
        self._host_rows.setContentsMargins(0, 0, 0, 0)
        self._host_rows.setSpacing(6)
        self._host_rows.addWidget(self.lbl_host_empty)
        self._host_rows.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("YunHostScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.NoFocus)
        scroll.setMinimumHeight(180)
        scroll.setStyleSheet("QScrollArea#YunHostScroll{background:transparent;border:none;}")
        scroll.viewport().setStyleSheet("background:transparent;")
        scroll.setWidget(self._host_list)
        self._host_scroll = scroll
        box.addLayout(head)
        box.addWidget(scroll, 1)
        return card

    def _build_input(self) -> QFrame:
        # 原来的「输入」卡：现在只放共享文本（拖放区和信息输入已分别移到文件箱、信息箱）。
        card = QFrame()
        card.setObjectName("YunInput")
        card.setStyleSheet("QFrame#YunInput{background:transparent;border:none;}")
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 0, 0, 4)
        box.setSpacing(8)
        heading = QLabel("共享文本")
        heading.setStyleSheet("color:#192c2c;background:transparent;font-size:20px;font-weight:700;")
        box.addWidget(heading)
        self.meet_doc = QPlainTextEdit()
        self.meet_doc.setPlaceholderText("共享文本…")
        self._doc_rev = -1
        self._doc_dirty = False
        self._doc_warned = False
        self._doc_sent = None
        self._doc_timer = QTimer(self)
        self._doc_timer.setSingleShot(True)
        self._doc_timer.setInterval(500)
        self._doc_timer.timeout.connect(self._push_doc)
        self.meet_doc.textChanged.connect(self._doc_edited)
        self.meet_doc.setMinimumHeight(220)
        self.meet_doc.setStyleSheet(
            "QPlainTextEdit{background:white;color:#192c2c;border:1px solid #d4dcd4;"
            "border-radius:9px;padding:10px;font-size:15px;}"
            "QPlainTextEdit:focus{border:2px solid #8ba684;}"
        )
        box.addWidget(self.meet_doc)
        self.lbl_feedback = QLabel("")
        self.lbl_feedback.setWordWrap(True)
        self.lbl_feedback.setStyleSheet("color:#192c2c;background:transparent;font-size:14px;")
        self.lbl_feedback.hide()
        box.addWidget(self.lbl_feedback)
        return card

    def _build_drop(self) -> QFrame:
        self.drop = QFrame()
        self.drop.setObjectName("YunDrop")
        self.drop.setAcceptDrops(True)
        self.drop.setMinimumHeight(64)
        drop_box = QVBoxLayout(self.drop)
        drop_box.setContentsMargins(6, 4, 6, 4)
        drop_box.setSpacing(4)
        hint = QLabel("点击或拖入文件/图片")
        hint.setAlignment(Qt.AlignCenter)
        hint.setWordWrap(False)
        hint.setStyleSheet("color:#192c2c;background:transparent;font-size:12px;font-weight:700;")
        self.btn_pick = _button("选择文件", _primary_css())
        self.btn_pick.clicked.connect(self._pick_files)
        drop_box.addStretch(1)
        drop_box.addWidget(hint)
        drop_box.addWidget(self.btn_pick, 0, Qt.AlignHCenter)
        drop_box.addStretch(1)
        hint.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.drop.dragEnterEvent = self._drop_enter
        self.drop.dragMoveEvent = self._drop_enter
        self.drop.dragLeaveEvent = self._drop_leave
        self.drop.dropEvent = self._drop_files
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.setStyleSheet(
            "QProgressBar{background:#e4eadc;border:none;border-radius:3px;}"
            "QProgressBar::chunk{background:#42634d;border-radius:3px;}"
        )
        self.bar.hide()
        self._paint_drop()
        return self.drop

    def _build_pair(self) -> QFrame:
        # 无外框：淡绿色已铺满右侧整卡。状态、加大的二维码、其下换行的地址。
        card = QFrame()
        card.setObjectName("YunPair")
        card.setStyleSheet(
            "QFrame#YunPair{background:transparent;border:none;}"
            "QFrame#YunPair QLabel{background:transparent;}"
        )
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)
        qr_wrap = QFrame()
        qr_wrap.setStyleSheet("background:white;border:1px solid #cbd9bb;border-radius:6px;")
        qr_box = QVBoxLayout(qr_wrap)
        qr_box.setContentsMargins(3, 3, 3, 3)
        self.qr = _QrView()
        self.qr.setFixedSize(114, 114)
        qr_box.addWidget(self.qr)
        box.addWidget(qr_wrap, 0, Qt.AlignLeft)
        self.lbl_addr = QLabel("")
        self.lbl_addr.setWordWrap(True)
        self.lbl_addr.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.lbl_addr.setStyleSheet(
            "color:#192c2c;font-family:Consolas,monospace;font-size:12px;"
        )
        box.addWidget(self.lbl_addr)
        self._qr_wrap = qr_wrap
        return card

    def _build_files(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet("background:transparent;")
        page_box = QVBoxLayout(page)
        page_box.setContentsMargins(0, 0, 0, 0)
        page_box.setSpacing(10)

        self._files_row = QBoxLayout(QBoxLayout.LeftToRight)
        self._files_row.setContentsMargins(0, 0, 0, 0)
        self._files_row.setSpacing(12)

        left = QWidget()
        left.setStyleSheet("background:transparent;")
        box = QVBoxLayout(left)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        head = QHBoxLayout()
        title = QLabel("文件箱")
        title.setStyleSheet("color:#192c2c;background:transparent;font-size:20px;font-weight:700;")
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索文件名")
        self.search.setFixedWidth(220)
        self.search.setStyleSheet(self._field_css())
        self.search.textChanged.connect(self._search_changed)
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.search)
        box.addLayout(head)
        filters = QHBoxLayout()
        filters.setSpacing(6)
        self._filter_btns = {}
        for key, label in _CATEGORIES:
            chip = _button(label, "")
            chip.setIconSize(QSize(8, 8))
            chip.clicked.connect(lambda _=False, name=key: self._set_category(name))
            self._filter_btns[key] = chip
            filters.addWidget(chip)
        filters.addStretch(1)
        box.addLayout(filters)
        self._paint_filters()
        box.addStretch(1)

        right = QWidget()
        right.setStyleSheet("background:transparent;")
        right.setMinimumWidth(120)
        side = QVBoxLayout(right)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(4)
        side.addWidget(self._build_drop(), 1)
        side.addWidget(self.bar)

        self._files_left = left
        self._files_right = right
        self._files_row.addWidget(left, 7)
        self._files_row.addWidget(right, 3)
        page_box.addLayout(self._files_row)

        self.lbl_inbox_status = QLabel("")
        self.lbl_inbox_status.setWordWrap(True)
        self.lbl_inbox_status.setStyleSheet("color:#526461;background:transparent;font-size:13px;")
        self.lbl_inbox_status.hide()
        page_box.addWidget(self.lbl_inbox_status)
        self.lbl_file_empty = QLabel("还没有文件。")
        self.lbl_file_empty.setStyleSheet("color:#526461;background:transparent;font-size:13px;")
        page_box.addWidget(self.lbl_file_empty)
        self._file_host = QWidget()
        self._file_host.setStyleSheet("background:transparent;")
        self._file_grid = QGridLayout(self._file_host)
        self._file_grid.setContentsMargins(0, 0, 0, 0)
        self._file_grid.setHorizontalSpacing(8)
        self._file_grid.setVerticalSpacing(8)
        file_scroll = _PageScroll()
        file_scroll.setWidgetResizable(True)
        file_scroll.setFrameShape(QFrame.NoFrame)
        file_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        file_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        file_scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollBar:vertical{width:10px;background:#f6e4d0;margin:0;border-radius:5px;}"
            "QScrollBar::handle:vertical{background:#e8833a;border-radius:5px;min-height:24px;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;width:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:#f6e4d0;}"
        )
        file_scroll.viewport().setStyleSheet("background:transparent;")
        file_scroll.setWidget(self._file_host)
        file_scroll.hide()
        self._file_scroll = file_scroll
        page_box.addWidget(file_scroll)
        self.btn_more = _button("显示更早的文件", _outline_css())
        self.btn_more.clicked.connect(lambda: self._load_more("file"))
        self.btn_more.hide()
        page_box.addWidget(self.btn_more, 0, Qt.AlignLeft)
        return page

    def _build_notes(self) -> QFrame:
        card = QFrame()
        card.setObjectName("YunNotes")
        card.setStyleSheet(
            "QFrame#YunNotes{background:#fffef9;border:1px solid #d4dcd4;border-radius:14px;}"
        )
        box = QVBoxLayout(card)
        box.setContentsMargins(8, 8, 8, 8)
        box.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("信息箱")
        title.setStyleSheet("color:#192c2c;background:transparent;font-size:20px;font-weight:700;")
        self.draft = QPlainTextEdit()
        self.draft.setPlaceholderText("输入、搜索或粘贴一条信息…")
        self.draft.setFixedHeight(39)
        self.draft.setMinimumWidth(160)
        self.draft.setStyleSheet(
            "QPlainTextEdit{background:white;color:#192c2c;border:1px solid #d4dcd4;"
            "border-radius:9px;padding:6px 10px;font-size:16px;}"
            "QPlainTextEdit:focus{border:2px solid #8ba684;}"
        )
        self.draft.installEventFilter(self)
        self.draft.textChanged.connect(self._grow_draft)
        self.draft.textChanged.connect(self._search_changed)
        self.btn_send_text = _button("添加", _primary_css())
        self.btn_send_text.setFixedHeight(39)
        self.btn_send_text.clicked.connect(self._send_text)
        self.btn_paste = _button("粘贴", _paste_css())
        self.btn_paste.setFixedHeight(39)
        self.btn_paste.setMinimumWidth(72)
        self.btn_paste.clicked.connect(self._paste_text)
        head.addWidget(title, 0, Qt.AlignTop)
        head.addStretch(1)
        head.addWidget(self.draft, 1, Qt.AlignTop)
        head.addWidget(self.btn_send_text, 0, Qt.AlignTop)
        head.addWidget(self.btn_paste, 0, Qt.AlignTop)
        self.lbl_note_status = QLabel("点击任意一条即可复制全文。")
        self.lbl_note_status.setWordWrap(True)
        self.lbl_note_status.setStyleSheet("color:#526461;background:transparent;font-size:13px;")
        self._note_host = QWidget()
        self._note_host.setStyleSheet("background:transparent;")
        self._note_rows = QVBoxLayout(self._note_host)
        self._note_rows.setContentsMargins(0, 0, 0, 0)
        self._note_rows.setSpacing(5)
        note_scroll = _PageScroll()
        note_scroll.setWidgetResizable(True)
        note_scroll.setFrameShape(QFrame.NoFrame)
        note_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        note_scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        note_scroll.viewport().setStyleSheet("background:transparent;")
        note_scroll.setWidget(self._note_host)
        note_scroll.setFixedHeight(self._note_view_height(6))
        note_scroll.hide()
        self._note_scroll = note_scroll
        self._note_pin = False
        note_scroll.verticalScrollBar().rangeChanged.connect(self._pin_notes)
        self.lbl_note_empty = QLabel("还没有信息。")
        self.lbl_note_empty.setStyleSheet("color:#526461;background:transparent;font-size:13px;")
        self.btn_note_more = _button("显示更早的信息", _outline_css())
        self.btn_note_more.clicked.connect(lambda: self._load_more("text"))
        self.btn_note_more.hide()
        box.addLayout(head)
        box.addWidget(self.lbl_note_status)
        box.addWidget(self.lbl_note_empty)
        box.addWidget(note_scroll)
        box.addWidget(self.btn_note_more, 0, Qt.AlignLeft)
        return card

    def _build_manage(self) -> QFrame:
        card = QFrame()
        card.setObjectName("YunManage")
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        card.setStyleSheet(
            "QFrame#YunManage{background:#eef5e3;border:1px solid #d4dcd4;border-radius:14px;}"
            "QFrame#YunManage QLabel{background:transparent;}"
        )
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.edit_nick = QLineEdit(self._display_name())
        self.edit_nick.setPlaceholderText("显示名称")
        self.edit_nick.setMaxLength(40)
        self.edit_nick.setStyleSheet(self._field_css())
        self.btn_random_nick = _button("随机名", _outline_css())
        self.btn_random_nick.clicked.connect(self._random_nick)
        self.btn_random_avatar = _button("随机头像", _outline_css())
        self.btn_random_avatar.clicked.connect(self._random_avatar)
        self.edit_nick.editingFinished.connect(self._nick_edited)
        head.addWidget(self.edit_nick, 1)
        head.addWidget(self.btn_random_nick, 0, Qt.AlignVCenter)
        head.addWidget(self.btn_random_avatar, 0, Qt.AlignVCenter)
        self._device_host = QWidget()
        self._device_host.setStyleSheet("background:transparent;")
        self._device_grid = QGridLayout(self._device_host)
        self._device_grid.setContentsMargins(0, 0, 0, 0)
        self._device_grid.setHorizontalSpacing(8)
        self._device_grid.setVerticalSpacing(8)
        self.btn_folder = _button("本机数据", _outline_css())
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_stop = _button("停止传输站", _outline_css())
        self.btn_stop.clicked.connect(self._stop_station)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self.btn_folder, 0, Qt.AlignVCenter)
        actions.addWidget(self.btn_stop, 0, Qt.AlignVCenter)
        actions.addStretch(1)
        self.lbl_transport = QLabel("15 分钟无操作会断开")
        self.lbl_transport.setWordWrap(True)
        self.lbl_transport.setStyleSheet("color:#526461;background:transparent;font-size:13px;")
        self.lbl_members = QLabel("房间里的角色")
        self.lbl_members.setStyleSheet("color:#192c2c;background:transparent;font-size:15px;font-weight:700;")
        self.lbl_members.hide()
        self._device_host.hide()
        box.addLayout(head)
        box.addWidget(self.lbl_members)
        box.addWidget(self._device_host)
        box.addLayout(actions)
        box.addWidget(self.lbl_transport)
        self.pair = self._build_pair()
        box.addWidget(self.pair)
        box.addStretch(1)
        card.hide()
        return card

    @staticmethod
    def _field_css() -> str:
        return (
            "QLineEdit{background:white;color:#192c2c;border:1px solid #d4dcd4;"
            "border-radius:9px;padding:8px 10px;font-size:14px;}"
            "QLineEdit:focus{border:2px solid #8ba684;}"
            "QLineEdit:disabled{background:#e8ede4;color:#8aa099;}"
        )

    def _chip_css(self, on: bool) -> str:
        if on:
            return (
                "QPushButton{background:#192c2c;color:white;border:1px solid #192c2c;"
                "border-radius:20px;padding:6px 11px;font-size:13px;}"
            )
        return (
            "QPushButton{background:transparent;color:#192c2c;border:1px solid #d4dcd4;"
            "border-radius:20px;padding:6px 11px;font-size:13px;}"
            "QPushButton:hover{border-color:#758a7d;}"
        )

    def _paint_filters(self):
        for key, button in self._filter_btns.items():
            on = key == self._category
            button.setStyleSheet(self._chip_css(on))
            if key == "all":
                button.setIcon(QIcon())
                continue
            color = _TILES[key] if on else _DOTS[key]
            button.setIcon(_dot_icon(color))

    def _paint_drop(self):
        if self._drop_hot:
            bg, border = "#e5f6bd", "#55722d"
        else:
            bg, border = "#f7f9f3", "#aebdb0"
        self.drop.setStyleSheet(
            f"QFrame#YunDrop{{background:{bg};border:1px dashed {border};border-radius:12px;}}"
            "QFrame#YunDrop QLabel{background:transparent;}"
        )

    def _show_gate(self, message: str, connection: str):
        self.gate.hide()
        self.home.show()
        self.lbl_gate.setText(message)
        self.lbl_connection.setText(connection)
        self.manage.show()
        self.pair.show()
        if connection == "正在连接":
            self.who_name.setText("正在连接…")
        self.btn_start.setEnabled(not self._booting)
        if message and connection not in ("正在连接", "已停止", "已离开"):
            self._say(message)

    def _show_home(self):
        self.gate.hide()
        self.home.show()
        if yun_host.remote_active():
            self.lbl_connection.setText("● 已加入")
        else:
            self.lbl_connection.setText("● 已连接")

    def _apply_station_cache(self) -> bool:
        if self._online or self._stopped or self._joining or yun_host.remote_active():
            return False
        cache = yun_host.station_cache()
        me = cache.get("me")
        if not isinstance(me, dict) or not me:
            return False
        invite = cache.get("invite") if isinstance(cache.get("invite"), dict) else {}
        matrix = cache.get("qr_matrix")
        qr_url = str(cache.get("qr_url") or "")
        self._apply_me(me)
        if invite:
            if matrix is not None and qr_url and qr_url == str(invite.get("url") or ""):
                self._apply_invite(invite, matrix=matrix)
            else:
                self._apply_invite(invite)
        return True

    def on_enter(self):
        import time as _t
        _t0 = _t.perf_counter()
        try:
            self._on_enter_inner()
        finally:
            log.info(
                "文件传输站 on_enter %.0fms online=%s booting=%s",
                (_t.perf_counter() - _t0) * 1000, self._online, self._booting,
            )

    def _on_enter_inner(self):
        if not self._online and not self._booting and not self._stopped:
            self._apply_station_cache()
        if yun_host.remote_active():
            if not self._online and not self._booting:
                self._online = True
                self._show_home()
            if self._online:
                self._sync(reset=True)
            return
        if self._stopped:
            return
        if not self._online and not self._uploading and not self._booting:
            self._boot()
        elif self._online:
            self._sync(reset=True)

    def shutdown(self):
        self._closing = True
        self._poll.stop()
        self._clock.stop()
        self._search_timer.stop()
        host_timer = getattr(self, "_host_timer", None)
        if host_timer is not None:
            host_timer.stop()
        announcer = getattr(self, "_announcer", None)
        if announcer is not None:
            announcer.stop()
        browser = getattr(self, "_browser", None)
        if browser is not None:
            browser.stop()
        viewer = self._viewer
        if viewer is not None:
            viewer.close()
        try:
            yun_host.clear_remote()
            yun_host.shutdown()
        except Exception:
            log.exception("关闭传输站失败")
        worker = getattr(self, "_worker", None)
        if worker is not None:
            worker.stop()
            worker.wait(2000)

    def eventFilter(self, obj, event):
        if obj is self.draft and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
                self._send_text()
                return True
        return super().eventFilter(obj, event)

    def _grow_draft(self):
        height = int(self.draft.document().size().height()) + 16
        self.draft.setFixedHeight(max(39, min(160, height)))

    def _on_body_resize(self):
        wide = self._body.width() >= 720
        direction = QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom
        bands = [self._role_row, self._send_row]
        files_row = getattr(self, "_files_row", None)
        if files_row is not None:
            bands.append(files_row)
        for band in bands:
            if band.direction() != direction:
                band.setDirection(direction)
        self._reflow_files()
        self._reflow_devices()

    def _drop_enter(self, event):
        if not event.mimeData().hasUrls():
            event.ignore()
            return
        event.acceptProposedAction()
        if not self._drop_hot:
            self._drop_hot = True
            self._paint_drop()

    def _drop_leave(self, _event):
        self._drop_hot = False
        self._paint_drop()

    def _drop_files(self, event):
        self._drop_hot = False
        self._paint_drop()
        event.acceptProposedAction()
        self._take_urls(event.mimeData().urls())

    def _boot(self):
        if self._closing or self._booting:
            return
        yun_host.clear_remote()
        self._stopped = False
        self._booting = True
        self._show_gate("正在连接传输站…", "正在连接")
        self._submit("boot", yun_host.ensure)

    def _already_hosting(self) -> bool:
        """本机已经创建过主机房间（正在广播，或已作为主机在线）。"""
        if yun_host.remote_active():
            return False
        if self._announcing:
            return True
        return bool(self._want_announce and self._online and self._admin)

    def _create_host(self):
        if self._closing or self._booting or self._uploading or self._joining:
            return
        if self._already_hosting():
            self._say("本机已是主机，不必再次创建。")
            self._set_create_button()
            return
        self._want_announce = True
        self._set_create_button()
        if yun_host.remote_active():
            if not _confirm(self, "创建主机", "创建后会离开对方的传输站，改由本机接收文件。", "创建"):
                self._want_announce = False
                self._refresh_hosts()
                return
            yun_host.clear_remote()
            self._online = False
            self._admin = False
            self._host_key = None
        if self._online and self._admin:
            self._push_announce()
            return
        self._stopped = False
        self._refresh_hosts()
        self._boot()

    def _display_name(self) -> str:
        edit = getattr(self, "edit_nick", None)
        name = edit.text().strip() if edit is not None else ""
        if not name:
            name = os.environ.get("USERNAME") or os.environ.get("COMPUTERNAME") or "我的电脑"
        return name[:40]

    def _chosen_password(self) -> str:
        if self.chk_no_pw.isChecked():
            return ""
        text = self.edit_room_pw.text().strip()[:32]
        if text:
            return text
        text = yun_discover.make_room_password(4)
        self.edit_room_pw.setText(text)
        return text

    def _toggle_room_pw(self, checked: bool):
        self.edit_room_pw.setEnabled(not checked)
        if checked:
            self.edit_room_pw.clear()
        elif not self.edit_room_pw.text().strip():
            self.edit_room_pw.setText(yun_discover.make_room_password(4))
        if self._announcing:
            self._push_announce()

    def _nick_edited(self):
        name = self._display_name()
        ident = self._ensure_local_identity()
        ident["name"] = name
        self._local_identity = ident
        if yun_host.remote_active():
            self._push_remote_profile()
        if self._announcing:
            self._push_announce()
        else:
            self._refresh_hosts()

    def _push_remote_profile(self):
        ident = self._ensure_local_identity()
        name = ident.get("name") or self._display_name()
        avatar = ident.get("avatar") or ""

        def run():
            return yun_host.update_profile(name=name, avatar=avatar or None)

        self._submit(("profile", 0, False), run)

    def _password_edited(self):
        if self._announcing:
            self._push_announce()

    def _random_nick(self):
        import random
        try:
            from utils.jubao_names import JUBAO_XIANPEN_NAMES
            names = [str(item) for item in JUBAO_XIANPEN_NAMES if str(item).strip()]
        except ImportError:
            names = []
        if not names:
            names = ["贺平生", "乔慧珠", "沈聚宝", "叶无心"]
        cur = self.edit_nick.text().strip()
        pool = [item for item in names if item != cur] or names
        self.edit_nick.setText(random.choice(pool))
        self._nick_edited()

    def _random_avatar(self):
        import random
        ident = self._ensure_local_identity()
        current = _avatar_slot(ident.get("avatar"))
        pool = [slot for slot in range(80) if slot != current]
        if not pool:
            pool = list(range(80))
        seed = "%08x" % random.choice(pool)
        try:
            yun_host.set_local_avatar(seed)
        except yun_host.YunError as exc:
            self._say(exc.message or "头像未能更换。")
            return
        ident = dict(ident)
        ident["avatar"] = seed
        ident["self"] = True
        if not ident.get("name"):
            ident["name"] = self._display_name()
        self._local_identity = ident
        self._device_key = None
        self._set_devices(getattr(self, "_devices_data", None) or [])
        if yun_host.remote_active():
            self._push_remote_profile()
        elif self._online and self._admin:
            self._submit(("profile", 0, False), lambda: yun_host.update_profile(avatar=seed))

    def _push_announce(self):
        try:
            url = self._invite_url
            if not url:
                return
            parts = urlsplit(url)
            host = parts.hostname or ""
            if host in ("", "127.0.0.1", "localhost"):
                return
            port = parts.port or yun_host.PORT
            password = self._chosen_password()
            need_pw = False
            if self._online and self._admin:
                if password != self._posted_pw:
                    try:
                        yun_host.post_json("/api/admin/password", {"password": password})
                        self._posted_pw = password
                        need_pw = bool(password)
                    except yun_host.YunError as exc:
                        text = exc.message or ""
                        if "找不到" in text:
                            self._say("房间密码要等传输站重新打开才会生效。")
                        else:
                            self._say(text)
                else:
                    need_pw = bool(password)
            self._announcer.update(self._display_name(), host, port, url, need_pw)
            self._announcer.start()
            self._announcing = True
            self._set_create_button()
        finally:
            self._refresh_hosts()

    def _stop_announce(self):
        self._want_announce = False
        self._announcing = False
        self._announcer.stop()
        self._set_create_button()
        self._refresh_hosts()

    def _local_host(self):
        if self._joining or yun_host.remote_active():
            return None
        if not self._announcing and not self._want_announce:
            return None
        name = self._display_name()
        url = self._invite_url or ""
        ip = ""
        port = 0
        if url:
            parts = urlsplit(url)
            host = parts.hostname or ""
            if host not in ("127.0.0.1", "localhost"):
                ip = host
                port = parts.port or yun_host.PORT
        return {
            "id": "self", "name": name, "ip": ip, "port": port, "url": url,
            "mine": True, "need_pw": bool(self._posted_pw),
        }

    def _set_create_button(self):
        if self._already_hosting() or (self._want_announce and not yun_host.remote_active() and (self._booting or self._online)):
            self.btn_create.setText("已创建")
            self.btn_create.setEnabled(False)
            self.btn_exit_room.setVisible(self._announcing)
            self.lbl_host_state.setText("本机已是主机")
            self.lbl_host_state.setVisible(True)
            return
        self.btn_create.setText("创建")
        self.btn_create.setEnabled(not self._booting and not self._joining)
        self.btn_exit_room.hide()
        self.lbl_host_state.clear()
        self.lbl_host_state.hide()

    def _refresh_hosts(self):
        if self._closing:
            return
        hosts = []
        local = self._local_host()
        if local is not None:
            hosts.append(local)
        for item in self._browser.snapshot():
            hosts.append(item)
        key = (yun_host.remote_endpoint(),) + tuple(
            (
                item.get("id"), item.get("name"), item.get("ip"), item.get("port"),
                item.get("url"), bool(item.get("mine")), bool(item.get("need_pw")),
            )
            for item in hosts
        )
        if key == self._host_key:
            return
        self._host_key = key
        while self._host_rows.count():
            item = self._host_rows.takeAt(0)
            widget = item.widget()
            if widget is None or widget is self.lbl_host_empty:
                continue
            widget.setParent(None)
            widget.deleteLater()
        if hosts:
            self.lbl_host_empty.hide()
            for host in hosts:
                self._host_rows.addWidget(self._host_row(host))
        else:
            self.lbl_host_empty.show()
            self._host_rows.addWidget(self.lbl_host_empty)
        self._host_rows.addStretch(1)

    def _host_row(self, host: dict) -> QFrame:
        card = QFrame()
        card.setObjectName("YunHost")
        card.setStyleSheet(
            "QFrame#YunHost{background:#f8faf4;border:1px solid #e0e4d9;border-radius:10px;}"
            "QFrame#YunHost QLabel{background:transparent;color:#192c2c;}"
        )
        row = QHBoxLayout(card)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(8)
        ip = str(host.get("ip") or "")
        port = int(host.get("port") or 0)
        label = str(host.get("name") or "我的电脑")
        if ip and port:
            label = f"{label}  {ip}:{port}"
        name = QLabel(label)
        name.setStyleSheet("color:#192c2c;background:transparent;font-size:13px;")
        row.addWidget(name, 1)
        if host.get("mine"):
            tag = QLabel("本机")
            tag.setStyleSheet("color:#526461;background:transparent;font-size:12px;")
            row.addWidget(tag, 0, Qt.AlignVCenter)
            change = _button("改密码", _outline_css())
            change.clicked.connect(self._change_password)
            row.addWidget(change, 0, Qt.AlignVCenter)
        else:
            joined = self._is_joined_host(host)
            button = _button("离开" if joined else "加入", _outline_css() if joined else _primary_css())
            if joined:
                button.setToolTip("离开这个房间")
                button.clicked.connect(self._leave_remote)
            else:
                if host.get("need_pw"):
                    button.setToolTip("需要房间密码")
                button.clicked.connect(
                    lambda _=False, url=host.get("url") or "", need=bool(host.get("need_pw")): self._join_link(url, need_pw=need)
                )
            row.addWidget(button, 0, Qt.AlignVCenter)
        return card

    def _is_joined_host(self, host: dict) -> bool:
        rhost, rport = yun_host.remote_endpoint()
        if not rhost or not rport:
            return False
        ip = str(host.get("ip") or "")
        try:
            port = int(host.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        if ip and port:
            return ip.casefold() == rhost.casefold() and port == rport
        url = str(host.get("url") or "")
        parts = urlsplit(url)
        name = parts.hostname or ""
        p = parts.port or yun_host.PORT
        return bool(name) and name.casefold() == rhost.casefold() and int(p) == rport

    def _ask_join_password(self):
        text, ok = QInputDialog.getText(self, "加入主机", "房间密码：")
        if not ok:
            return None
        text = text.strip()
        if not text:
            self._say("请输入房间密码。")
            return None
        return text[:32]

    def _change_password(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("房间密码")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        passwordless = self.chk_no_pw.isChecked() or not self.edit_room_pw.text().strip()
        chk = QCheckBox("免密码")
        chk.setChecked(False)
        if passwordless:
            edit = QLineEdit(yun_discover.make_room_password(4))
        else:
            edit = QLineEdit(self.edit_room_pw.text())
        edit.setPlaceholderText("密码")
        edit.setMaxLength(4)
        edit.setStyleSheet(self._field_css())
        edit.setEnabled(True)
        chk.toggled.connect(lambda on: edit.setEnabled(not on))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(chk)
        layout.addWidget(edit)
        layout.addWidget(buttons)
        edit.setFocus()
        edit.selectAll()
        if dialog.exec_() != QDialog.Accepted:
            return
        self.chk_no_pw.blockSignals(True)
        try:
            if chk.isChecked():
                self.chk_no_pw.setChecked(True)
                self.edit_room_pw.clear()
                self.edit_room_pw.setEnabled(False)
            else:
                text = edit.text().strip()[:4] or yun_discover.make_room_password(4)
                self.chk_no_pw.setChecked(False)
                self.edit_room_pw.setEnabled(True)
                self.edit_room_pw.setText(text)
        finally:
            self.chk_no_pw.blockSignals(False)
        self._posted_pw = None
        if self._announcing or (self._want_announce and self._online and self._admin):
            self._push_announce()

    def _join_link(self, link: str, name: str = "", need_pw: bool = False):
        if self._booting or self._uploading or self._joining:
            return
        link = (link or "").strip()
        if not link:
            return
        password = ""
        if need_pw:
            password = self._ask_join_password()
            if password is None:
                return
        name = (name or self._display_name()).strip()[:40]
        stopped_local = False
        if self._online and not yun_host.remote_active():
            extra = "本程序打开的传输站会停掉。" if yun_host.owned() else "本机如果另有传输站在跑，不会被关掉。"
            if not _confirm(self, "加入其它电脑", "加入后，这个页面会改去连接对方的传输站。\n" + extra, "加入"):
                return
            self._stop_announce()
            if yun_host.owned():
                yun_host.shutdown()
                stopped_local = True
                self._online = False
                self._admin = False
        elif yun_host.remote_active():
            self._stop_announce()
            yun_host.clear_remote()
            self._online = False
        else:
            self._stop_announce()
        self._joining = True
        self._clear_station_views()
        self._set_create_button()
        self.lbl_connection.setText("正在加入")
        avatar = str((self._ensure_local_identity() or {}).get("avatar") or "")
        self._submit(
            ("join", 1 if stopped_local else 0, False),
            lambda: yun_host.join_remote(link, name, password, avatar=avatar),
        )

    def _leave_remote(self):
        if not yun_host.remote_active():
            return
        self._depart_remote()
        self._boot()

    def _auto_leave_remote(self, message: str):
        """对方主机无响应时离开，恢复未加入时的界面。"""
        if not yun_host.remote_active() or self._closing:
            return
        self._leave_notice = message
        self._depart_remote()
        self._say(message)
        self.who_name.setText(message)
        self.lbl_connection.setText("已离开")
        if not self._closing:
            self._boot()

    def _depart_remote(self):
        yun_host.clear_remote()
        self._remote_misses = 0
        self._guest_view = False
        self._joining = False
        self._stop_announce()
        self._online = False
        self._admin = False
        self._stopped = False
        self._clear_station_views()
        self._host_key = None
        self._set_members_readonly(False)
        self._set_create_button()
        self._refresh_hosts()

    def _finish_join(self, me: dict):
        self._joining = False
        self._want_announce = False
        self._announcing = False
        self._stopped = False
        self._booting = False
        self._set_create_button()
        self._refresh_hosts()
        self._clear_station_views()
        self._apply_me(me if isinstance(me, dict) else {})
        self._sync(reset=True)

    def _missing_file(self) -> str:
        if yun_host.remote_active():
            return "这是对方电脑上的文件，请先下载。"
        return "原文件已移动或删除。"

    def _set_category(self, key: str):
        if key == self._category:
            return
        self._category = key
        self._paint_filters()
        self._status("")
        self._sync(reset=True)

    def _note_query(self) -> str:
        draft = getattr(self, "draft", None)
        return draft.toPlainText() if draft is not None else ""

    def _search_changed(self, _text=""):
        self._search_timer.start()

    def _poll_tick(self):
        if self._closing or self._joining or not self.isVisible() or self._uploading:
            return
        if not self._online:
            return
        self._sync(reset=False, known=True)

    def _tick_code(self):
        """二维码到期前在后台换码，界面上不再显示倒计时。"""
        if not self._online or not self._expires or self._closing or self._joining:
            return
        left = int(self._expires) - int(datetime.now().timestamp())
        if left <= 15 and not self._renewing:
            self._renewing = True
            self._renew_code()

    def _clear_station_views(self):
        """换主机时先清掉上一边的文件箱、信息箱和共享文本。"""
        self._old_host_noted = False
        self._me_info = {}
        self._devices_data = []
        self._doc_timer.stop()
        self._doc_dirty = False
        self._doc_rev = -1
        self._doc_sent = None
        self.meet_doc.blockSignals(True)
        self.meet_doc.setPlainText("")
        self.meet_doc.blockSignals(False)
        self._file_items = []
        self._note_items = []
        self._file_key = ""
        self._note_key = ""
        self._file_paged = False
        self._note_paged = False
        self._invite_url = ""
        self._expires = 0
        self.qr.set_matrix(None)
        self._device_key = None
        self._set_devices([])
        self._render_files()
        self._render_notes()

    def _doc_edited(self):
        self._doc_dirty = True
        self._doc_timer.setInterval(500)
        self._doc_timer.start()

    def _push_doc(self):
        if self._closing or self._joining or not self._online or not self._doc_dirty:
            return
        text = self.meet_doc.toPlainText()
        if len(text) > 64000:
            self._say("共享文本最多 64000 个字符。")
            return
        self._doc_sent = text
        self._doc_dirty = False

        def run():
            return yun_host.post_json("/api/doc", {"text": text})

        self._submit(("doc", 0, False), run)

    def _apply_doc(self, doc: dict):
        if not isinstance(doc, dict) or self._doc_dirty:
            return
        try:
            revision = int(doc.get("revision") or 0)
        except (TypeError, ValueError):
            return
        text = str(doc.get("text") or "")
        current = self.meet_doc.toPlainText()
        if revision == self._doc_rev and text == current:
            return
        if self._doc_rev < 0 and current and current != text:
            self._doc_rev = revision
            self._doc_dirty = True
            self._doc_timer.setInterval(500)
            self._doc_timer.start()
            return
        self._doc_rev = revision
        if text == self.meet_doc.toPlainText():
            return
        cursor = self.meet_doc.textCursor()
        pos = cursor.position()
        self.meet_doc.blockSignals(True)
        self.meet_doc.setPlainText(text)
        cursor = self.meet_doc.textCursor()
        cursor.setPosition(min(pos, len(text)))
        self.meet_doc.setTextCursor(cursor)
        self.meet_doc.blockSignals(False)

    def _finish_doc(self, value: dict):
        try:
            self._doc_rev = int((value or {}).get("revision") or 0)
        except (TypeError, ValueError):
            pass
        if self.meet_doc.toPlainText() != (self._doc_sent if self._doc_sent is not None else ""):
            self._doc_dirty = True
            self._doc_timer.start()
        else:
            self._doc_dirty = False

    def _sync(self, reset: bool, known: bool = False):
        if self._closing or self._joining or self._uploading:
            return
        if reset:
            self._file_paged = False
            self._note_paged = False
        fetch_files = reset or not self._file_paged
        fetch_notes = reset or not self._note_paged
        file_key = self._file_key if known and not reset else ""
        note_key = self._note_key if known and not reset else ""
        file_query = self.search.text()
        note_query = self._note_query()
        category = self._category
        self._sync_job += 1
        job = self._sync_job
        token = ("sync", job, "")

        def run():
            # 已加入对方时心跳要快，对方关机不要卡在 20 秒超时里。
            me_timeout = 3 if yun_host.remote_active() else 20
            me = yun_host.get_json("/api/me", timeout=me_timeout)
            admin = bool(isinstance(me, dict) and me.get("admin"))
            invite = {}
            devices = None
            members = None
            if admin:
                invite = yun_host.get_json("/api/admin/invite")
                devices = yun_host.get_json("/api/admin/devices")
            elif yun_host.remote_active():
                # 对方若是旧版程序，没有这两个接口，得到 None，访客页就不显示这两张卡。
                try:
                    members = yun_host.get_json_optional("/api/members")
                    got = yun_host.get_json_optional("/api/invite")
                    invite = got if isinstance(got, dict) else {}
                except yun_host.YunError:
                    log.warning("读取房间角色或邀请码失败", exc_info=True)
            files = notes = None
            doc = None
            doc_error = ""
            try:
                doc = yun_host.get_json("/api/doc")
            except yun_host.YunError as exc:
                doc_error = exc.message or ""
            if fetch_files:
                params = {"q": file_query, "kind": "file", "category": category}
                if file_key:
                    params["known"] = file_key
                files = yun_host.get_json("/api/items?" + urlencode(params))
            if fetch_notes:
                params = {"q": note_query, "kind": "text", "category": "all"}
                if note_key:
                    params["known"] = note_key
                notes = yun_host.get_json("/api/items?" + urlencode(params))
            return {
                "me": me, "invite": invite, "devices": devices, "members": members,
                "files": files, "notes": notes, "doc": doc, "doc_error": doc_error,
            }

        self._submit(token, run)

    def _load_more(self, kind: str):
        items = self._file_items if kind == "file" else self._note_items
        if not items or self._uploading:
            return
        if kind == "file":
            self._file_paged = True
            query = self.search.text()
            category = self._category
        else:
            self._note_paged = True
            query = self._note_query() if kind == "text" else self.search.text()
            category = "all"
        before = str(items[-1].get("id") or "")
        self._sync_job += 1
        job = self._sync_job
        token = ("sync", job, kind)

        def run():
            params = {"q": query, "kind": kind, "category": category, "before": before}
            data = yun_host.get_json("/api/items?" + urlencode(params))
            payload = {"files": None, "notes": None}
            payload["files" if kind == "file" else "notes"] = data
            return payload

        self._submit(token, run)

    def _renew_code(self):
        path = "/api/invite" if yun_host.remote_active() else "/api/admin/invite"
        self._submit(("renew", 0, False), lambda: yun_host.post_json(path, {}))

    def _open_folder(self):
        self._submit(("folder", 0, False), lambda: yun_host.post_json("/api/admin/folder", {}))

    def _pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择文件")
        self._send_paths(paths)

    def _take_urls(self, urls):
        paths = []
        for url in urls:
            if url.isLocalFile():
                paths.append(url.toLocalFile())
        self._send_paths(paths)

    def _send_paths(self, paths):
        files = [Path(raw) for raw in (paths or []) if Path(raw).is_file()]
        if not files:
            if paths:
                self._say("请拖入文件。")
            return
        if not self._online:
            self._say("传输站还没连上。")
            return
        if self._uploading:
            return
        self._uploading = True
        self.btn_pick.setEnabled(False)
        self.bar.show()
        self.bar.setValue(0)
        total = len(files)

        def run():
            failed = []
            done = 0
            for index, path in enumerate(files, 1):
                label = f"{index}/{total} {path.name}"

                def hook(sent, size, text=label):
                    self.progress.emit(sent, size, text)

                try:
                    yun_host.upload(path, hook)
                    done += 1
                except yun_host.YunError as exc:
                    failed.append(f"{path.name}：{exc.message}")
                except OSError as exc:
                    failed.append(f"{path.name}：{exc}")
            return {"done": done, "total": total, "failed": failed}

        self._submit(("upload", 0, False), run)

    def _send_text(self):
        self._post_text(self.draft.toPlainText(), clear_draft=True)

    def _paste_text(self):
        self._post_text(QApplication.clipboard().text() or "", clear_draft=False)

    def _post_text(self, text: str, clear_draft: bool):
        if not self.btn_send_text.isEnabled():
            return
        if not str(text).strip():
            self._note("请先输入信息。" if clear_draft else "剪贴板是空的。")
            self.draft.setFocus()
            return
        if len(text) > 64000:
            self._note("一条信息最多 64000 个字符。")
            return
        if not self._online:
            self._note("传输站还没连上。")
            return
        self.btn_send_text.setEnabled(False)
        self.btn_paste.setEnabled(False)
        sent = text if clear_draft else ""

        def run():
            yun_host.post_json("/api/text", {"text": text})
            return sent

        self._submit(("text", 0, False), run)

    def _say(self, text: str):
        text = text or ""
        self.lbl_feedback.setText(text)
        self.lbl_feedback.setVisible(bool(text))

    def _note(self, text: str):
        self.lbl_note_status.setText(text or "")

    def _status(self, text: str):
        self.lbl_inbox_status.setText(text or "")
        self.lbl_inbox_status.setVisible(bool(text))

    def _on_progress(self, sent: int, total: int, label: str):
        if total <= 0:
            return
        self.bar.setValue(min(100, int(sent * 100 / total)))
        if sent >= total:
            self._say(label + " · 正在保存到电脑…")
        else:
            self._say(label)

    def _on_result(self, token, value, error):
        if self._closing:
            return
        name = token[0] if isinstance(token, tuple) else token
        if error:
            self._fail(name, token, error)
            return
        if name == "boot":
            self._apply_boot(value or {})
        elif name == "sync":
            self._apply_sync(token, value or {})
        elif name == "renew":
            self._apply_invite(value or {})
        elif name == "upload":
            self._finish_upload(value or {})
        elif name == "text":
            self._finish_text(value or "")
        elif name == "join":
            self._finish_join(value or {})
        elif name == "rfetch":
            self._finish_fetch(value or {})
        elif name == "doc":
            self._finish_doc(value or {})
        elif name == "act":
            info = value or {}
            message = info.get("message") or ""
            if info.get("where") == "note":
                self._note(message)
            else:
                self._status(message)
            if info.get("refresh"):
                self._sync(reset=True)
            devices = (value or {}).get("devices")
            if devices is not None:
                self._set_devices(devices)
        elif name == "open":
            item = (value or {}).get("item") or {}
            self._status(f"已在电脑上打开“{item.get('name') or ''}”。")
        elif name == "stop":
            self._mark_stopped()
        elif name == "profile":
            if value:
                self._sync(reset=False, known=True)

    def _fail(self, name, token, error: str):
        if name == "sync":
            job = token[1] if isinstance(token, tuple) else 0
            if job != self._sync_job:
                return
            if yun_host.remote_active():
                self._remote_misses = getattr(self, "_remote_misses", 0) + 1
                if self._remote_misses >= 2:
                    self._auto_leave_remote("对方已关闭，已自动离开")
                return
            self._online = False
            self._show_gate(error, "连接中断 · 正在重试")
        elif name == "boot":
            self._booting = False
            self._online = False
            self._show_gate(error, "等待连接")
        elif name == "upload":
            self._uploading = False
            self.btn_pick.setEnabled(True)
            self.bar.hide()
            self._say(error)
        elif name == "text":
            self.btn_send_text.setEnabled(True)
            self.btn_paste.setEnabled(True)
            self._note(error)
        elif name == "doc":
            self._doc_dirty = True
            missing = "找不到" in (error or "")
            self._doc_timer.setInterval(2000 if missing else 500)
            self._doc_timer.start()
            if missing:
                if not self._doc_warned:
                    self._doc_warned = True
                    self._say("共享文本要等传输站重新打开才会生效。")
                return
            if error:
                self._say(error)
        elif name == "renew":
            self._renewing = False
        elif name == "profile":
            text = error or ""
            if text and "找不到" not in text:
                self._say(text)
        elif name == "join":
            self._joining = False
            self._set_create_button()
            stopped_local = isinstance(token, tuple) and len(token) > 1 and token[1] == 1
            self._say(error)
            if stopped_local or not self._online:
                self._stopped = False
                self._online = False
                if not self._closing:
                    self._boot()
            else:
                self.lbl_connection.setText("未加入")
        elif name == "rfetch":
            self._fetching = False
            self._status(error)
        elif name == "open":
            self._status(error)
            item = getattr(self, "_pending_open", None)
            if item:
                self._show_viewer(item)
        else:
            self._status(error)

    def _apply_boot(self, info: dict):
        self._booting = False
        if not info.get("ok"):
            self._online = False
            self._show_gate(info.get("message") or "传输站没有启动。", "等待连接")
            notice = self._leave_notice
            if notice:
                self._leave_notice = ""
                self._say(notice)
            return
        self._online = True
        self._show_home()
        notice = self._leave_notice
        if notice:
            self._leave_notice = ""
            self._say(notice)
        else:
            extra = info.get("message") or ""
            if extra and extra != "已连接":
                self._say(extra)
        self._sync(reset=True)

    @_guarded
    def _apply_sync(self, token, payload: dict):
        if self._joining:
            return
        job = token[1] if isinstance(token, tuple) else 0
        mark = token[2] if isinstance(token, tuple) and len(token) > 2 else ""
        append_kind = mark if isinstance(mark, str) else ""
        if job != self._sync_job:
            return
        self._remote_misses = 0
        if payload.get("me"):
            self._apply_me(payload["me"])
        if payload.get("invite"):
            self._apply_invite(payload["invite"])
        if payload.get("devices") is not None and not append_kind:
            self._set_devices(payload.get("devices") or [])
        if self._guest_view and not self._admin and not append_kind:
            members = payload.get("members")
            self.pair.setVisible(True)
            self.manage.setVisible(True)
            if isinstance(members, list):
                self._set_devices(members)
            elif not payload.get("invite") and payload.get("me") and not getattr(self, "_old_host_noted", False):
                self._old_host_noted = True
                log.info("对方传输站是旧版，没有角色列表和邀请码接口；右侧主机控件冻结，本机头像仍显示")
        if append_kind in ("", "file"):
            self._take_list("file", payload.get("files"), append_kind == "file")
        if append_kind in ("", "text"):
            self._take_list("text", payload.get("notes"), append_kind == "text")
        doc_error = str(payload.get("doc_error") or "")
        if doc_error:
            if "找不到" in doc_error and not self._doc_warned:
                self._doc_warned = True
                self._say("共享文本要等传输站重新打开才会生效。")
        elif payload.get("doc") is not None:
            self._apply_doc(payload.get("doc") or {})

    def _take_list(self, kind: str, data, append: bool):
        if not isinstance(data, dict) or data.get("unchanged"):
            return
        rows = list(data.get("items") or [])
        notes = kind == "text"
        if append:
            target = self._note_items if notes else self._file_items
            target.extend(rows)
        elif notes:
            self._note_items = rows
            self._note_key = str(data.get("pageKey") or "")
        else:
            self._file_items = rows
            self._file_key = str(data.get("pageKey") or "")
        button = self.btn_note_more if notes else self.btn_more
        button.setVisible(bool(data.get("more")))
        if notes:
            self._render_notes(append=append)
        else:
            self._render_files()

    def _apply_me(self, me: dict):
        self._online = True
        self._admin = me.get("admin") is True
        self._show_home()
        guest = yun_host.remote_active()
        if self._admin:
            self._guest_view = False
            self._set_members_readonly(False)
        else:
            self._guest_view = True
            self._set_members_readonly(True)
        self.pair.setVisible(True)
        self.manage.setVisible(True)
        self._set_create_button()
        self._refresh_hosts()
        self._me_info = me
        self._remember_local_identity(me)
        if self._admin:
            self.who_name.setText("文件存于「本机数据」")
        else:
            self.who_name.setText("文件在对方电脑")
        # 至少先画出本机头像；完整角色列表由 _set_devices 补上。
        if not getattr(self, "_devices_data", None):
            self._set_devices([])
        url = str(me.get("url") or "")
        host = urlsplit(url).netloc
        if host and not host.startswith("127.0.0.1") and host != "localhost":
            self.lbl_addr.setText(host)
        else:
            self.lbl_addr.setText("")

    def _set_members_readonly(self, on: bool):
        """访客仍看到与主机相同的右侧结构；仅主机能用的控件冻结（禁用+变灰），不隐藏。"""
        self._members_readonly = bool(on)
        tip = "加入对方主机时不可用" if on else ""
        self.edit_nick.setVisible(True)
        self.btn_random_nick.setVisible(True)
        self.btn_random_avatar.setVisible(True)
        self.edit_nick.setEnabled(True)
        self.btn_random_nick.setEnabled(True)
        self.btn_random_avatar.setEnabled(True)
        self.edit_nick.setToolTip("")
        self.btn_random_nick.setToolTip("")
        self.btn_random_avatar.setToolTip("换一个本机头像，已加入的房间会同步")
        for widget in (self.btn_folder, self.btn_stop):
            widget.setVisible(True)
            widget.setEnabled(not on)
            widget.setToolTip(tip if on else "")
        self.lbl_transport.setVisible(True)
        self.lbl_members.hide()
        self._device_host.hide()

    def _apply_invite(self, invite: dict, matrix=None):
        self._renewing = False
        url = str(invite.get("url") or "")
        try:
            self._expires = int(invite.get("expires") or 0)
        except (TypeError, ValueError):
            self._expires = 0
        host = urlsplit(url).hostname or ""
        if not url or host in ("127.0.0.1", "localhost"):
            self._invite_url = ""
            self.qr.set_matrix(None)
            self.lbl_addr.setText("没有局域网地址")
            self._tick_code()
            if self._want_announce:
                self._push_announce()
            return
        self._qr_wrap.show()
        shown = urlsplit(url).netloc
        if shown:
            self.lbl_addr.setText(shown)
        if url != self._invite_url:
            self._invite_url = url
            try:
                if matrix is None:
                    matrix = qr_matrix(url)
                self.qr.set_matrix(matrix)
            except Exception:
                log.exception("生成配对码失败")
                self.qr.set_matrix(None)
                self._say("配对码生成失败")
        if self._want_announce:
            self._push_announce()
        self._tick_code()

    def _clear_grid(self, grid: QGridLayout):
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _render_files(self):
        self._clear_grid(self._file_grid)
        self._cards = []
        searching = bool(self.search.text().strip() or self._category != "all")
        if not self._file_items:
            self._file_host.hide()
            self.lbl_file_empty.setText("没有匹配的记录。" if searching else "还没有文件。")
            self.lbl_file_empty.show()
            scroll = getattr(self, "_file_scroll", None)
            if scroll is not None:
                scroll.hide()
            self._file_sig = None
            return
        self.lbl_file_empty.hide()
        scroll = getattr(self, "_file_scroll", None)
        if scroll is not None:
            scroll.show()
        self._file_host.show()
        for item in self._file_items:
            self._cards.append(self._file_card(item))
        self._file_sig = None
        self._reflow_files()

    def _note_view_height(self, count: int) -> int:
        row = 42
        gap = 5
        rows = max(6, count)
        return min(420, rows * row + max(0, rows - 1) * gap)

    def _render_notes(self, append: bool = False):
        scroll = self._note_scroll
        bar = scroll.verticalScrollBar()
        old_val = bar.value()
        old_max = bar.maximum()
        near_bottom = old_max <= 2 or old_val >= old_max - 12
        while self._note_rows.count():
            item = self._note_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        searching = bool(self._note_query())
        if not self._note_items:
            self._note_pin = False
            scroll.hide()
            self.lbl_note_empty.setText("没有匹配的记录。" if searching else "还没有信息。")
            self.lbl_note_empty.show()
            return
        self._note_pin = near_bottom and not append
        self.lbl_note_empty.hide()
        scroll.show()
        self._note_rows.addStretch(1)
        for item in reversed(self._note_items):
            self._note_rows.addWidget(self._note_row(item))
        scroll.setFixedHeight(self._note_view_height(len(self._note_items)))

        def settle(follow=near_bottom and not append, prev=old_val, prev_max=old_max):
            try:
                host = scroll.widget()
                if host is not None and host.layout() is not None:
                    host.layout().activate()
                current = scroll.verticalScrollBar()
            except RuntimeError:
                return
            if follow:
                current.setValue(current.maximum())
                return
            growth = current.maximum() - prev_max
            current.setValue(max(0, min(current.maximum(), prev + growth)))

        QTimer.singleShot(0, settle)

    def _pin_notes(self, _minimum: int = 0, _maximum: int = 0):
        if not self._note_pin:
            return
        try:
            bar = self._note_scroll.verticalScrollBar()
        except RuntimeError:
            return
        if bar.value() != bar.maximum():
            bar.setValue(bar.maximum())

    def _file_card(self, item: dict) -> QFrame:
        category = str(item.get("category") or "data")
        tile = _TILES.get(category, _TILES["data"])
        card = QFrame()
        card.setObjectName("YunFile")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(
            f"QFrame#YunFile{{background:{tile};border:1px solid #d7d3c8;border-radius:8px;}}"
            "QFrame#YunFile QLabel{color:#182125;background:transparent;}"
        )
        card.setMinimumWidth(120)
        card.setMaximumWidth(160)
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        box = QVBoxLayout(card)
        box.setContentsMargins(6, 6, 6, 6)
        box.setSpacing(4)
        # 样式表会把普通 QLabel 的高度撑开，第一行文字就上下留出一大块空白。
        head_host = QWidget()
        head_host.setFixedHeight(18)
        head_host.setStyleSheet("background:transparent;")
        head = QHBoxLayout(head_host)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        kind = QLabel(_CAT_NAME.get(category, ""))
        kind.setFixedHeight(14)
        kind.setStyleSheet("color:#182125;font-size:11px;font-weight:700;background:transparent;")
        size = QLabel(_size_text(item.get("size")))
        size.setFixedHeight(14)
        size.setStyleSheet("color:#182125;font-size:11px;background:transparent;")
        title = str(item.get("name") or "")
        remove_btn = _button("×", _action_css(True))
        remove_btn.setFixedSize(18, 18)
        remove_btn.setToolTip("删除 " + title[:80])
        head.addWidget(kind, 0, Qt.AlignVCenter)
        head.addWidget(size, 0, Qt.AlignVCenter)
        head.addStretch(1)
        head.addWidget(remove_btn, 0, Qt.AlignTop)
        name = _ElideLabel(title, "#182125")
        name_h = max(16, name.minimumHeight())
        name.setFixedHeight(name_h)
        name.setToolTip(f"{title}\n{item.get('sender') or ''} · {_when(item.get('created'))}")
        if category == "image":
            open_text = "预览"
        elif category in ("music", "video"):
            open_text = "播放"
        else:
            open_text = "打开"
        actions = QHBoxLayout()
        actions.setSpacing(4)
        open_btn = _button(open_text, _action_css())
        open_btn.setFixedHeight(22)
        open_btn.setToolTip(open_text + " " + title[:80])
        save_btn = _button("↓", _action_css())
        save_btn.setFixedSize(40, 22)
        save_btn.setToolTip("下载 " + title[:80])
        open_btn.clicked.connect(lambda _=False, it=item: self._open_item(it))
        save_btn.clicked.connect(lambda _=False, it=item: self._download_item(it))
        remove_btn.clicked.connect(lambda _=False, it=item: self._delete_item(it))
        actions.addWidget(open_btn, 1)
        actions.addWidget(save_btn, 0)
        box.addWidget(head_host)
        box.addWidget(name)
        box.addLayout(actions)
        card.setFixedHeight(6 + 6 + 18 + 4 + name_h + 4 + 22)
        return card

    def _note_row(self, item: dict) -> QFrame:
        frame = QFrame()
        frame.setObjectName("YunNote")
        frame.setStyleSheet(self._note_frame_css(False))
        row = QHBoxLayout(frame)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(8)
        avatar = _avatar(item.get("sender_avatar"), 24)
        avatar.setAlignment(Qt.AlignCenter)
        sender = str(item.get("sender") or "")
        avatar.setToolTip(f"{sender} · {avatar.toolTip()}" if avatar.toolTip() else sender)
        line = " ".join(str(item.get("text") or item.get("excerpt") or "").split())
        text = _NoteLine(line or "（空）")
        text.setToolTip("点击复制整条信息")
        remove = _button("删除", (
            "QPushButton{background:#ffffff;color:#852c23;border:1px solid #e0e4d9;"
            "border-radius:6px;padding:0 10px;font-size:12px;font-weight:600;"
            "min-height:28px;max-height:28px;}"
            "QPushButton:hover{background:#fff1ec;border-color:#e7b2aa;}"
        ))
        remove.setFixedHeight(28)
        remove.setToolTip("删除这条信息")
        text.clicked.connect(lambda it=item, box=frame, lab=text: self._copy_note(it, box, lab))
        remove.clicked.connect(lambda _=False, it=item: self._delete_item(it))
        row.addWidget(avatar, 0, Qt.AlignVCenter)
        row.addWidget(text, 1, Qt.AlignVCenter)
        row.addWidget(remove, 0, Qt.AlignVCenter)
        return frame

    @staticmethod
    def _note_frame_css(copied: bool) -> str:
        bg = "#c4f2d9" if copied else "#f8faf4"
        return (
            f"QFrame#YunNote{{background:{bg};border:1px solid #e0e4d9;border-radius:6px;}}"
        )

    def _copy_note(self, item: dict, frame: QFrame, label: _ElideLabel):
        text = str(item.get("text") or "")
        if not text:
            self._open_item(item)
            return
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(text)
        self._note("已复制整条信息。")
        frame.setStyleSheet(self._note_frame_css(True))
        label.set_color("#174e39")

        def restore():
            try:
                frame.setStyleSheet(self._note_frame_css(False))
                label.set_color(_INK)
            except RuntimeError:
                pass

        QTimer.singleShot(1100, restore)

    def _reflow_files(self):
        cards = [card for card in self._cards if card is not None]
        if not cards:
            return
        scroll = getattr(self, "_file_scroll", None)
        width = self._file_host.width() if self._file_host.isVisible() else 0
        if width < 40 and scroll is not None:
            width = scroll.viewport().width()
        if width < 40:
            width = self.files_page.width()
        if width < 40:
            width = max(136, self._body.width() - 40)
        card_w = 148
        gap = 8
        if width < card_w:
            card_w = max(136, width)
        cols = max(1, (width + gap) // (card_w + gap))
        rows = (len(cards) + cols - 1) // cols
        card_h = cards[0].height() or 76
        height = rows * card_h + max(0, rows - 1) * gap
        visible = min(rows, 4)
        view_h = visible * card_h + max(0, visible - 1) * gap
        sig = (id(cards[0]), len(cards), cols, card_w, view_h)
        if sig == self._file_sig and self._file_host.height() == height:
            return
        self._file_sig = sig
        while self._file_grid.count():
            self._file_grid.takeAt(0)
        for card in cards:
            card.setFixedWidth(card_w)
        for index, card in enumerate(cards):
            self._file_grid.addWidget(card, index // cols, index % cols, Qt.AlignLeft | Qt.AlignTop)
        for col in range(12):
            self._file_grid.setColumnStretch(col, 1 if col == cols else 0)
        for row in range(rows + 4):
            self._file_grid.setRowStretch(row, 0)
        self._file_host.setMinimumHeight(height)
        self._file_host.setFixedHeight(height)
        if scroll is not None:
            scroll.setFixedHeight(view_h)
            scroll.setVerticalScrollBarPolicy(
                Qt.ScrollBarAsNeeded if rows > 4 else Qt.ScrollBarAlwaysOff
            )
            scroll.show()

    def _remember_local_identity(self, me: dict):
        """本机头像以本地站点资料为准。加入对方后远程会另发一个头像，不能覆盖西瓜。"""
        if yun_host.remote_active():
            return
        if not isinstance(me, dict):
            return
        avatar = str(me.get("avatar") or "")
        name = str(me.get("name") or "") or self._display_name()
        if not avatar:
            avatar = str((yun_host.local_profile() or {}).get("avatar") or "")
        if avatar or name:
            self._local_identity = {"name": name, "avatar": avatar, "self": True}

    def _ensure_local_identity(self) -> dict:
        ident = getattr(self, "_local_identity", None) or {}
        if ident.get("avatar"):
            return ident
        avatar = str((yun_host.local_profile() or {}).get("avatar") or "")
        name = ident.get("name") or self._display_name()
        if avatar or name:
            ident = {"name": name, "avatar": avatar, "self": True}
            self._local_identity = ident
        return ident

    def _self_member(self, me=None) -> dict:
        ident = self._ensure_local_identity()
        me = me if isinstance(me, dict) else (getattr(self, "_me_info", None) or {})
        return {
            "label": str(ident.get("name") or me.get("name") or self._display_name() or ""),
            "avatar": ident.get("avatar") or me.get("avatar"),
            "host": (not yun_host.remote_active()) and (me.get("admin") is True),
            "self": True,
        }

    def _is_self_member(self, dev: dict) -> bool:
        if dev.get("self"):
            return True
        ident = getattr(self, "_local_identity", None) or {}
        mine = str(ident.get("avatar") or "")
        theirs = str(dev.get("avatar") or "")
        if mine and theirs and mine == theirs:
            return True
        my_name = str(ident.get("name") or "")
        if my_name and str(dev.get("label") or "") == my_name and not dev.get("host"):
            return True
        if self._admin and not yun_host.remote_active():
            return bool(dev.get("host"))
        me = getattr(self, "_me_info", None) or {}
        mine = str(me.get("avatar") or "")
        if mine and theirs and mine == theirs:
            return True
        name = str(me.get("name") or "")
        return bool(name) and str(dev.get("label") or "") == name and not dev.get("host")

    def _order_members(self, devices):
        items = [dev for dev in (devices or []) if isinstance(dev, dict)]
        others = [dev for dev in items if not self._is_self_member(dev)]
        self_chip = self._self_member()
        if self_chip.get("avatar") or self_chip.get("label"):
            return [self_chip] + others
        own = [dev for dev in items if self._is_self_member(dev)]
        return own + others

    def _set_devices(self, devices):
        if not isinstance(devices, list):
            devices = []
        try:
            import json
            key = ("ro" if self._members_readonly else "rw") + json.dumps(devices, ensure_ascii=False, sort_keys=True)
        except TypeError:
            key = None
        if key is not None and key == self._device_key:
            return
        self._device_key = key
        self._devices_data = devices
        members = self._order_members(devices)
        self._devices = [self._person_chip(dev) for dev in members]
        self._paint_people(self._devices)
        self._device_host.setFixedHeight(0)
        self._device_sig = None

    def _person_chip(self, dev: dict) -> QFrame:
        card = QFrame()
        card.setObjectName("YunPerson")
        card.setStyleSheet(
            "QFrame#YunPerson{background:#f8faf4;border:1px solid #c5d0c2;border-radius:8px;}"
        )
        card.setFixedSize(42, 42)
        label = str(dev.get("label") or "")
        if self._is_self_member(dev):
            prefix = "本机 · "
        elif dev.get("host"):
            prefix = "主机 · "
        else:
            prefix = ""
        card.setToolTip(prefix + label)
        grid = QGridLayout(card)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(0)
        avatar = _avatar(dev.get("avatar"), 36)
        grid.addWidget(avatar, 0, 0, Qt.AlignCenter)
        # 管理员仍可在头像上解除配对；本机/主机头像没有 ×。
        if not self._members_readonly and not dev.get("host") and not dev.get("self") and dev.get("id"):
            button = _button("×", (
                "QPushButton{background:#ffffff;color:#852c23;border:1px solid #e0e4d9;"
                "border-radius:8px;padding:0;font-size:12px;font-weight:700;}"
                "QPushButton:hover{background:#fff1ec;border-color:#e7b2aa;}"
            ))
            button.setFixedSize(16, 16)
            button.setToolTip("解除配对")
            button.clicked.connect(lambda _=False, item=dev: self._revoke_device(item))
            grid.addWidget(button, 0, 0, Qt.AlignTop | Qt.AlignRight)
        return card

    def _paint_people(self, chips):
        while self._people_row.count():
            item = self._people_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._people_row.addStretch(1)
        for chip in chips:
            self._people_row.addWidget(chip, 0, Qt.AlignVCenter)

    def _reflow_devices(self):
        return

    @_guarded
    def _open_item(self, item: dict):
        preview = str(item.get("preview") or "")
        name = str(item.get("name") or "")
        if preview == "application/pdf":
            self._open_native(item)
            return
        if item.get("kind") == "text" or preview in ("note", "plain") or preview.startswith("image/"):
            self._show_viewer(item)
            return
        if preview.startswith("audio/") or preview.startswith("video/"):
            self._show_viewer(item)
            return
        if self._admin and _OFFICE.search(name):
            item_id = int(item.get("id") or 0)
            self._pending_open = item

            def run():
                yun_host.post_json(f"/api/admin/open/{item_id}", {})
                return {"item": item}

            self._submit(("open", 0, False), run)
            return
        self._show_viewer(item)

    @_guarded
    def _fetch_remote(self, item: dict, then: str):
        """已加入对方的传输站时，预览和打开都要去对方取文件。
        不能读本机收件箱：两边的条目编号会撞，会显示成本机另一份同编号的文件。"""
        if self._fetching:
            self._status("正在取预览，请稍候。")
            return
        self._fetching = True
        self._status("正在从对方电脑取预览…")
        item_id = int(item.get("id") or 0)
        name = str(item.get("name") or "")
        size = int(item.get("size") or 0)
        created = int(item.get("created") or 0)

        def run():
            res = yun_host.fetch_preview(item_id, name, size, created)
            return {"item": item, "res": res, "then": then}

        self._submit(("rfetch", 0, False), run)

    @_guarded
    def _finish_fetch(self, info: dict):
        self._fetching = False
        self._status("")
        if self._closing or not yun_host.remote_active():
            return
        item = info.get("item") or {}
        res = info.get("res") or {}
        if info.get("then") == "native":
            self._open_native(item, res.get("path"))
        else:
            self._show_viewer(item, res)

    @_guarded
    def _open_native(self, item: dict, path=None):
        if path is None and yun_host.remote_active() and item.get("kind") != "text":
            self._fetch_remote(item, "native")
            return
        if path is None:
            path = yun_host.local_file(int(item.get("id") or 0))
        if path is None:
            self._status(self._missing_file())
            return
        try:
            os.startfile(str(path))
        except OSError:
            self._status("电脑未能打开这个文件。")
            return
        self._status(f"已在电脑上打开“{item.get('name') or ''}”。")

    @_guarded
    def _show_viewer(self, item: dict, fetched=None):
        if self._viewer is not None:
            if self._raise_viewer():
                return
        preview = str(item.get("preview") or "")
        remote = yun_host.remote_active() and item.get("kind") != "text"
        fetchable = preview == "plain" or preview.startswith(("image/", "audio/", "video/"))
        if remote and fetched is None and fetchable:
            self._fetch_remote(item, "viewer")
            return
        fetched = fetched if isinstance(fetched, dict) else {}
        title = f"{item.get('sender') or ''} 的信息" if item.get("kind") == "text" else str(item.get("name") or "")
        dialog = QDialog(self)
        dialog.setWindowTitle(title or "文件传输站")
        dialog.setStyleSheet(
            "QDialog{background:#fffef9;color:#192c2c;}"
            "QLabel{color:#192c2c;background:transparent;}"
            "QPlainTextEdit{background:white;color:#192c2c;border:1px solid #d4dcd4;"
            "border-radius:9px;padding:10px;font-size:14px;}"
        )
        box = QVBoxLayout(dialog)
        box.setContentsMargins(20, 20, 20, 20)
        box.setSpacing(12)
        head = QHBoxLayout()
        heading = QLabel(title)
        heading.setWordWrap(True)
        heading.setStyleSheet("color:#192c2c;font-size:20px;font-weight:700;")
        close = _button("关闭", _outline_css())
        close.clicked.connect(dialog.accept)
        head.addWidget(heading, 1)
        head.addWidget(close, 0, Qt.AlignTop)
        box.addLayout(head)

        text_box = None
        truncated = False
        path = None
        if item.get("kind") != "text":
            if remote:
                path = fetched.get("path")
            else:
                path = yun_host.local_file(int(item.get("id") or 0))
        if item.get("kind") == "text" or preview in ("note", "plain"):
            if item.get("kind") == "text":
                body = str(item.get("text") or "")
            elif remote:
                body = str(fetched.get("text") or "")
                truncated = bool(fetched.get("truncated"))
            elif path is None:
                body = ""
                self._status(self._missing_file())
            else:
                try:
                    body, truncated = _read_text(path)
                except OSError as exc:
                    self._status(str(exc))
                    return
            text_box = QPlainTextEdit(body)
            text_box.setReadOnly(True)
            text_box.setMinimumHeight(220)
            box.addWidget(text_box, 1)
        elif preview.startswith("image/") and (path is not None or fetched.get("kind") == "bytes"):
            if fetched.get("kind") == "bytes":
                pix = QPixmap()
                pix.loadFromData(fetched.get("data") or b"")
            else:
                pix = QPixmap(str(path))
            if pix.isNull():
                box.addWidget(self._muted("此设备无法预览该格式，可下载原件后打开。"))
            else:
                if pix.width() > 640 or pix.height() > 420:
                    pix = pix.scaled(640, 420, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                image = QLabel()
                image.setPixmap(pix)
                image.setAlignment(Qt.AlignCenter)
                box.addWidget(image)
        elif (preview.startswith("audio/") or preview.startswith("video/")) and path is not None:
            self._add_player(dialog, box, path, preview.startswith("video/") and item.get("category") != "music")
        elif path is None and item.get("kind") != "text" and not remote:
            box.addWidget(self._muted(self._missing_file()))
        else:
            info = f"{_CAT_NAME.get(item.get('category'), '')} · {_size_text(item.get('size'))}。下载后，可用设备上的关联应用打开。"
            box.addWidget(self._muted(info))

        msg = QLabel("已显示前 64 KiB，下载可查看全文。" if truncated else "")
        msg.setWordWrap(True)
        msg.setStyleSheet("color:#526461;font-size:13px;")
        box.addWidget(msg)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        if text_box is not None:
            copy = _button("复制预览文字" if truncated else "复制全文", _primary_css())

            def do_copy():
                from PyQt5.QtWidgets import QApplication
                QApplication.clipboard().setText(text_box.toPlainText())
                msg.setText("已复制。")

            copy.clicked.connect(do_copy)
            buttons.addWidget(copy)
        save = _button("下载原件", _primary_css())
        save.clicked.connect(lambda: self._download_item(item, dialog))
        buttons.addWidget(save)
        if path is not None and not preview.startswith("image/"):
            native = _button("用系统打开", _outline_css())
            native.clicked.connect(lambda _=False, p=path: self._open_native(item, p))
            buttons.addWidget(native)
        if item.get("kind") == "text":
            remove = _button("删除信息", _outline_css())
            remove.clicked.connect(lambda: self._delete_item(item, dialog))
            buttons.addWidget(remove)
        buttons.addStretch(1)
        box.addLayout(buttons)
        dialog.resize(640, 460 if text_box is not None else 360)
        # 非模态：预览开着时截图等其它功能照常用（模态框会把遮罩的鼠标键盘全挡掉）。
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        self._viewer = dialog
        dialog.finished.connect(lambda _code=0, d=dialog: self._close_viewer(d))
        dialog.destroyed.connect(lambda _obj=None, d=dialog: self._close_viewer(d))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _raise_viewer(self) -> bool:
        """已有预览窗就把它提到前面。窗口已被销毁则清掉引用，返回 False。"""
        viewer = self._viewer
        try:
            if viewer.isMinimized():
                viewer.showNormal()
            viewer.show()
            viewer.raise_()
            viewer.activateWindow()
            return True
        except RuntimeError:
            self._viewer = None
            return False

    def _add_player(self, dialog, box, path: Path, video: bool):
        try:
            from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
        except Exception:
            log.exception("媒体预览不可用")
            box.addWidget(self._muted("此设备无法预览该格式，可下载原件后打开。"))
            return
        player = QMediaPlayer(dialog)
        player.setMedia(QMediaContent(QUrl.fromLocalFile(str(path))))
        if video:
            try:
                from PyQt5.QtMultimediaWidgets import QVideoWidget
                screen = QVideoWidget()
                screen.setMinimumHeight(240)
                player.setVideoOutput(screen)
                box.addWidget(screen)
            except Exception:
                log.exception("视频画面不可用")
                box.addWidget(self._muted("此设备无法预览该格式，可下载原件后打开。"))
        row = QHBoxLayout()
        toggle = _button("播放", _outline_css())
        slider = QSlider(Qt.Horizontal)
        slider.setStyleSheet(
            "QSlider::groove:horizontal{height:4px;background:#d4dcd4;border-radius:2px;}"
            "QSlider::handle:horizontal{width:12px;margin:-5px 0;background:#192c2c;border-radius:6px;}"
            "QSlider::sub-page:horizontal{background:#42634d;}"
        )
        clock = QLabel("0:00")
        clock.setStyleSheet("color:#526461;font-size:12px;")
        dragging = {"on": False}

        def play():
            if player.state() == QMediaPlayer.PlayingState:
                player.pause()
                toggle.setText("播放")
            else:
                player.play()
                toggle.setText("暂停")

        def on_duration(ms):
            slider.setRange(0, max(0, int(ms)))

        def on_position(ms):
            if not dragging["on"]:
                slider.setValue(int(ms))
            clock.setText(_clock(int(ms) // 1000))

        def on_error():
            box.addWidget(self._muted("此设备无法预览该格式，可下载原件后打开。"))

        toggle.clicked.connect(play)
        player.durationChanged.connect(on_duration)
        player.positionChanged.connect(on_position)
        player.error.connect(on_error)
        slider.sliderPressed.connect(lambda: dragging.__setitem__("on", True))
        slider.sliderReleased.connect(lambda: (player.setPosition(slider.value()), dragging.__setitem__("on", False)))
        dialog.finished.connect(player.stop)
        row.addWidget(toggle)
        row.addWidget(slider, 1)
        row.addWidget(clock)
        box.addLayout(row)
        player.play()
        toggle.setText("暂停")

    @staticmethod
    def _muted(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color:#526461;font-size:14px;")
        return label

    def _close_viewer(self, dialog=None):
        if dialog is None or self._viewer is dialog:
            self._viewer = None

    def _download_item(self, item: dict, parent=None):
        kind = item.get("kind")
        remote = yun_host.remote_active()
        src = None
        if kind == "text":
            suggested = f"文字-{item.get('id')}.txt"
        else:
            suggested = str(item.get("name") or "文件")
            if not remote:
                src = yun_host.local_file(int(item.get("id") or 0))
                if src is None:
                    self._status(self._missing_file())
                    return
        path, _ = QFileDialog.getSaveFileName(parent or self, "下载原件", suggested)
        if not path:
            return
        target = path
        item_id = int(item.get("id") or 0)

        def run():
            if kind == "text":
                Path(target).write_text(str(item.get("text") or ""), encoding="utf-8")
            elif remote:
                yun_host.download_file(item_id, target)
            else:
                shutil.copy2(src, target)
            return {"message": "已保存。", "refresh": False}

        self._submit(("act", 0, False), run)

    def _delete_item(self, item: dict, dialog=None):
        title = str(item.get("name") or item.get("excerpt") or item.get("text") or "这一条")
        title = " ".join(title.split())
        if len(title) > 100:
            title = title[:100] + "…"
        note = item.get("kind") == "text"
        warning = "文字将从所有设备的共享收件箱删除。" if note else "电脑存储的这一份文件也会删除。"
        if not _confirm(dialog or self, "删除", f"删除“{title}”？\n{warning}", "删除"):
            return
        item_id = int(item.get("id") or 0)

        def run():
            yun_host.post_json(f"/api/delete/{item_id}", {})
            return {"message": f"已删除“{title[:60]}”。", "refresh": True, "where": "note" if note else "file"}

        if dialog is not None:
            dialog.accept()
        self._submit(("act", 0, False), run)

    def _revoke_device(self, dev: dict):
        label = str(dev.get("label") or "这台设备")
        if not _confirm(self, "解除配对", f"解除与“{label}”的配对？", "解除"):
            return
        device_id = dev.get("id")
        avatar = dev.get("avatar")
        try:
            device_id = int(device_id)
        except (TypeError, ValueError):
            self._status("设备编号无效。")
            return

        def run():
            yun_host.post_json("/api/admin/revoke", {"id": device_id, "avatar": avatar})
            latest = yun_host.get_json("/api/admin/devices")
            return {"message": "已解除配对。", "refresh": False, "devices": latest}

        self._submit(("act", 0, False), run)

    def _stop_station(self):
        if not _confirm(self, "停止传输站", "停止传输站会断开所有设备。确认当前传输都已完成？", "停止"):
            return

        def run():
            yun_host.post_json("/api/admin/stop", {})
            return {}

        self._submit(("stop", 0, False), run)

    def _mark_stopped(self):
        self._stop_announce()
        self._online = False
        self._stopped = True
        self._admin = False
        self._invite_url = ""
        self._expires = 0
        self.qr.set_matrix(None)
        self._show_gate("传输站已停止。点下面的按钮可以重新启动。", "已停止")

    def _finish_upload(self, info: dict):
        self._uploading = False
        self.btn_pick.setEnabled(True)
        self.bar.hide()
        failed = info.get("failed") or []
        text = f"已保存 {info.get('done', 0)} / {info.get('total', 0)} 个文件。"
        if failed:
            text += "\n" + "\n".join(failed)
        self._say(text)
        if self._online:
            self._sync(reset=True)

    def _finish_text(self, value: str):
        self.btn_send_text.setEnabled(True)
        self.btn_paste.setEnabled(True)
        if value and self.draft.toPlainText() == value:
            self.draft.clear()
        self._note("已添加信息，点击该行可复制。")
        self.draft.setFocus()
        self._sync(reset=True)

    def _submit(self, token, fn):
        if self._closing:
            return
        if not isinstance(token, tuple):
            token = (token, 0, False)
        self._worker.submit(token, fn)
