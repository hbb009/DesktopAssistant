# pages/page_yun.py
# 中转站桌面页。半透明面板继承主窗口的实时背板。
# 收件箱在公共保存目录下的 yunData。本页只连本机管理端。

from __future__ import annotations

import functools
import os
from styles.action_buttons import compact_folder_button
import queue
import re
import shutil
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt, QThread, QTimer, QUrl, QVariantAnimation, pyqtSignal
from PyQt5 import sip
from PyQt5.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PyQt5.QtGui import QColor, QDesktopServices, QFontMetrics, QIcon, QPainter, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import (
    QApplication, QButtonGroup, QStackedWidget, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QLayout,
    QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from styles.file_drop import FileDropPlaceholder
from styles.style_all import theme, PAGE_COLUMN_GAP, PAGE_ROW_GAP, SegmentButton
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
            log.exception("中转站操作失败 %s", fn.__name__)
            try:
                self._status("操作没有完成，请重试。")
            except Exception:
                pass
    return wrapper

# Each pair contains a dark and a light value. Keep templates on live widgets
# so existing rows, including files loaded asynchronously, can change themes.
_COLORS = {
    "ink": ("#f5f6fa", "#202631"),
    "muted": ("#c1c6d1", "#535f72"),
    "disabled": ("#9da5b4", "#687488"),
    "panel": ("rgba(255,255,255,15)", "rgba(255,255,255,138)"),
    "row": ("rgba(255,255,255,16)", "rgba(60,77,111,12)"),
    "edge": ("rgba(255,255,255,34)", "rgba(53,67,97,36)"),
    "field": ("rgba(255,255,255,23)", "rgba(255,255,255,195)"),
    "hover": ("rgba(255,255,255,43)", "rgba(74,105,170,27)"),
    "dialog": ("#282b32", "#f5f6fa"),
    "focus": ("#67adff", "#1675de"),
    "link": ("#87bfff", "#0a62ba"),
    "primary": ("#0879e7", "#0671d9"),
    "primary_hover": ("#0a84ff", "#0879e7"),
    "selected": ("rgba(164,183,224,66)", "rgba(255,255,255,243)"),
    "danger": ("#ff918e", "#be2824"),
    "danger_bg": ("rgba(255,69,58,36)", "rgba(255,69,58,23)"),
    "success": ("#74e99d", "#146941"),
    "success_bg": ("rgba(48,209,88,42)", "rgba(48,209,88,30)"),
    "scroll": ("rgba(235,235,245,90)", "rgba(41,51,69,85)"),
    "file_ink": ("#111c30", "#202631"),
    "file_meta": ("#263049", "#535f72"),
    "file_btn": ("rgba(255,255,255,68)", "rgba(60,77,111,12)"),
    "music": ("#ba9aff", "rgba(149,92,239,35)"),
    "image": ("#ffe14a", "rgba(255,204,0,72)"),
    "video": ("#ff849b", "rgba(248,78,109,35)"),
    "document": ("#75baff", "rgba(35,136,246,35)"),
    "data": ("#53d6ad", "rgba(28,181,130,34)"),
}
_TOKEN = re.compile(r"@([a-z_]+)")


def _station_color(color):
    if color.startswith("@"):
        return _COLORS[color[1:]][0 if theme.is_dark else 1]
    return color


def _station_style(widget, css):
    widget._station_template = css
    css = _TOKEN.sub(lambda m: _station_color(m[0]), css)
    if widget.styleSheet() != css:
        widget.setStyleSheet(css)


def _panel(card, name):
    card.setObjectName(name)
    card.setAttribute(Qt.WA_StyledBackground, True)
    _station_style(card, f"QFrame#{name}{{background:@panel;border:1px solid @edge;border-radius:14px;}}")


def _heading(text):
    label = QLabel(text)
    _station_style(label, "color:@ink;background:transparent;font-size:16px;font-weight:600;")
    return label


_INK = "@ink"
_DOTS = {"music": "#af82ff", "image": "#f5c400", "video": "#ff637e",
         "document": "#409cff", "data": "#30c58d"}
_CATEGORIES = (
    ("all", "全部"),
    ("music", "音乐"),
    ("image", "图片"),
    ("video", "视频"),
    ("document", "文档"),
    ("data", "数据"),
)
_CAT_NAME = dict(_CATEGORIES)
_FILE_CARD_W = 138
_FILE_CARD_H = 88
_FILE_BTN = 27
_FILE_BTN_FONT = 14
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



def _unique_dest(folder, name: str) -> Path:
    """在 folder 下为 name 找一个不占用的路径：name、name(1)、name(2)…，不覆盖已有文件。"""
    folder = Path(folder)
    raw = Path(str(name) or "文件").name
    if raw in {".", "..", ""}:
        raw = "文件"
    dest = folder / raw
    if not dest.exists():
        return dest
    stem, ext = dest.stem, dest.suffix
    index = 1
    while True:
        cand = folder / f"{stem}({index}){ext}"
        if not cand.exists():
            return cand
        index += 1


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
    _station_style(label, "background:transparent;border:none;")
    return label


_ON_GREEN = "#22c55e"


def _mix_color(left: QColor, right: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(left.red() + (right.red() - left.red()) * t),
        int(left.green() + (right.green() - left.green()) * t),
        int(left.blue() + (right.blue() - left.blue()) * t),
    )


class _PowerSwitch(QWidget):
    """左右滑动开关。接通时滑块在右，轨道为绿色。"""

    toggled = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._on = False
        self._knob = 0.0
        self._press_x = None
        self._press_knob = 0.0
        self._moved = False
        self.setFixedSize(36, 20)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName("中转站开关")
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.valueChanged.connect(self._apply_knob)

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool, animate: bool = True):
        on = bool(on)
        self._on = on
        end = 1.0 if on else 0.0
        self._anim.stop()
        if not animate or abs(self._knob - end) < 0.01:
            self._knob = end
            self.update()
            return
        self._anim.setStartValue(float(self._knob))
        self._anim.setEndValue(end)
        self._anim.start()

    def _apply_knob(self, value):
        self._knob = float(value)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        off = QColor("#626874" if theme.is_dark else "#abb1bc")
        on = QColor(_ON_GREEN if self.isEnabled() else _station_color("@disabled"))
        painter.setBrush(_mix_color(off, on, self._knob))
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        diameter = self.height() - 4
        x = 2 + self._knob * (self.width() - 4 - diameter)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(x, 2, diameter, diameter))
        painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._press_x = event.x()
            self._press_knob = self._knob
            self._moved = False
            self._anim.stop()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_x is None or not (event.buttons() & Qt.LeftButton):
            return
        span = max(1, self.width() - self.height())
        self._knob = min(1.0, max(0.0, self._press_knob + (event.x() - self._press_x) / span))
        self._moved = abs(event.x() - self._press_x) >= 3
        self.update()

    def mouseReleaseEvent(self, event):
        if self._press_x is None or event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if self._moved:
            target = self._knob >= 0.5
        else:
            target = not self._on
        self._press_x = None
        if target == self._on:
            self.set_on(self._on)
            return
        self.toggled.emit(target)
        event.accept()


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
    return _paste_css()


def _paste_css() -> str:
    return (
        "QPushButton{background:#f79428;color:#402100;border:1px solid #da7610;"
        "border-radius:9px;padding:6px 14px;font-size:14px;font-weight:600;}"
        "QPushButton:enabled:hover{background:#ffab47;}"
        "QPushButton:pressed{background:#e8871d;}"
        "QPushButton:disabled{background:@row;color:@disabled;border-color:@edge;}"
    )


def _outline_css() -> str:
    return (
        "QPushButton{background:@field;color:@ink;border:1px solid @edge;"
        "border-radius:9px;padding:6px 12px;font-size:14px;font-weight:400;}"
        "QPushButton:hover{background:@hover;}"
        "QPushButton:pressed{background:@selected;}"
        "QPushButton:disabled{color:@disabled;background:@row;}"
    )


def _link_css() -> str:
    return (
        "QPushButton{background:transparent;color:@link;border:none;padding:1px 0;font-size:13px;}"
        "QPushButton:hover{text-decoration:underline;}"
    )


def _inbox_scroll_css() -> str:
    return "QScrollArea{background:transparent;border:none;}"


def _action_css(danger: bool = False) -> str:
    hover = "background:#ffe4e6;color:#a31127;" if danger else "background:#ffffff;color:#0054bc;"
    return (
        "QPushButton{background:@file_btn;color:@file_ink;border:1px solid @edge;"
        "border-radius:8px;padding:2px 0;font-size:12px;font-weight:600;}"
        f"QPushButton:hover{{{hover}}}"
    )


def _button(text: str, css: str) -> QPushButton:
    button = QPushButton(text)
    button.setCursor(Qt.PointingHandCursor)
    button.setFocusPolicy(Qt.NoFocus)
    _station_style(button, css)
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
        painter.setPen(QColor(_station_color(self._color)) if self._color else self.palette().windowText().color())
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
        return QSize(0, max(0, self.minimumHeight()))

    def minimumSizeHint(self):
        return QSize(0, 0)


# 沿用移动端的分页图形，底色与下载助手的三枚页签一致。
_PANE_PATHS = (
    "M2 7V6a2 2 0 0 1 2-2h5l3 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7Zm0 3h20",
    "M5 17a9 8 0 1 1 5 2l-6 2zM8 10h8m-8 4h5",
    "M12 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-7M9 12 19 2l3 3-10 10-4 1z",
)


def _pane_icon(index):
    color = ("#ff4166", "#14b8ac", "#ad4bfa")[index]
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
           f'<rect width="32" height="32" rx="8" fill="{color}"/>'
           f'<path transform="translate(4 4)" d="{_PANE_PATHS[index]}" fill="none" stroke="white" '
           'stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round"/></svg>')
    pix = QPixmap(28, 28)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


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
        # 挂进主窗口后对象名会改成 PageRoot。两种名字都不要自己铺底，免得和顶栏错色。
        _station_style(self, "QWidget#YunPage, QWidget#PageRoot{background:transparent;}")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._category = "all"
        self._thumb_network = QNetworkAccessManager(self)
        self._thumbnail_labels = {}
        self._thumb_network.finished.connect(self._thumbnail_finished)
        self._thumb_network.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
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
        self._last_download_dir = ""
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
        # 只有主机列表和各分页的内容区滚动，标题、身份和分页栏保持原位。
        self._body = QWidget()
        self._body.setObjectName("YunBody")
        _station_style(self._body,
            "QWidget#YunBody{background:transparent;color:@ink;font-family:'Microsoft YaHei','Segoe UI';}"
            "*{color:@ink;}QLabel{color:@ink;background:transparent;}"
        )
        root.addWidget(self._body)
        main_box = QVBoxLayout(self._body)
        main_box.setContentsMargins(0, 0, 0, 0)
        main_box.setSpacing(PAGE_ROW_GAP)
        self.lbl_connection = QLabel("正在连接")
        self.lbl_connection.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        _station_style(self.lbl_connection, "color:@muted;background:transparent;font-size:13px;")
        main_box.addWidget(self._build_gate(), 0, Qt.AlignHCenter)
        main_box.addWidget(self._build_home())
        self.setAcceptDrops(True)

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
        self._show_gate("正在连接中转站…", "正在连接")
        self._apply_station_cache()
        theme.changed.connect(self._refresh_station_theme)

    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)
        if getattr(self, "_theme_pending", False):
            self._refresh_station_theme()

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)

    def _refresh_station_theme(self, *_):
        self._theme_pending = not self.isVisible()
        if self._theme_pending:
            return
        for widget in [self, *self.findChildren(QWidget)]:
            css = getattr(widget, "_station_template", None)
            if css is not None:
                _station_style(widget, css)
            if isinstance(widget, _ElideLabel):
                widget.update()
        self._paint_filters()
        self._align_file_tools()
        if getattr(self, "btn_stop", None) is not None:
            self.btn_stop.update()
            self._sync_power()

    def _build_gate(self) -> QWidget:
        self.gate = QFrame()
        _station_style(self.gate,
            "QFrame#YunGate{background:@field;border:1px solid @edge;border-radius:18px;}"
        )
        self.gate.setObjectName("YunGate")
        self.gate.setMaximumWidth(460)
        box = QVBoxLayout(self.gate)
        box.setContentsMargins(22, 22, 22, 22)
        box.setSpacing(10)
        title = QLabel("连接中转站")
        _station_style(title, "color:@ink;background:transparent;font-size:37px;font-weight:700;")
        self.lbl_gate = QLabel("正在连接中转站…")
        self.lbl_gate.setWordWrap(True)
        _station_style(self.lbl_gate, "color:@muted;background:transparent;font-size:14px;")
        self.btn_start = _button("启动中转站", _primary_css())
        self.btn_start.clicked.connect(self._boot)
        box.addWidget(title)
        box.addWidget(self.lbl_gate)
        box.addSpacing(8)
        box.addWidget(self.btn_start, 0, Qt.AlignLeft)
        return self.gate

    def _build_home(self) -> QWidget:
        self.home = QWidget()
        _station_style(self.home, "background:transparent;")
        home = QVBoxLayout(self.home)
        home.setContentsMargins(0, 0, 0, 0)
        home.setSpacing(PAGE_ROW_GAP)

        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        self.who = QWidget()
        who_row = QHBoxLayout(self.who)
        who_row.setContentsMargins(0, 0, 0, 0)
        who_row.setSpacing(8)
        self.btn_folder = _button("本机数据", _outline_css())
        self.btn_folder.clicked.connect(self._open_folder)
        self.chk_keep7 = QCheckBox("存放7天")
        _station_style(self.chk_keep7, "QCheckBox{color:@ink;background:transparent;font-size:13px;}")
        self.chk_keep7.setEnabled(False)
        self._saving_retention = False
        self.chk_keep7.clicked.connect(self._change_retention)
        self.who_name = QLabel("正在连接…")
        self.who_name.setWordWrap(True)
        self.who_name.setMinimumWidth(0)
        self.who_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        _station_style(self.who_name, "color:@muted;background:transparent;font-size:13px;")
        self._people = QWidget()
        _station_style(self._people, "background:transparent;")
        self._people_row = QHBoxLayout(self._people)
        self._people_row.setContentsMargins(0, 0, 0, 0)
        self._people_row.setSpacing(6)
        self._people_row.addStretch(1)
        who_row.addWidget(self.btn_folder, 0, Qt.AlignVCenter)
        who_row.addWidget(self.chk_keep7, 0, Qt.AlignVCenter)
        who_row.addWidget(self.who_name, 1, Qt.AlignVCenter)
        who_row.addWidget(self._people, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.btn_stop = _PowerSwitch()
        self.btn_stop.toggled.connect(self._on_power)
        self._power_closing = False
        status = QWidget()
        _station_style(status, "background:transparent;")
        status_row = QHBoxLayout(status)
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(4)
        status_row.addWidget(self.lbl_connection, 0, Qt.AlignVCenter)
        status_row.addWidget(self.btn_stop, 0, Qt.AlignVCenter)
        who_row.addWidget(status, 0, Qt.AlignVCenter)
        title_row.addWidget(self.who, 1)
        home.addLayout(title_row)

        roles = QHBoxLayout()
        roles.setSpacing(PAGE_COLUMN_GAP)
        self.session = self._build_session()
        self.manage = self._build_manage()
        roles.addWidget(self.session, 7)
        roles.addWidget(self.manage, 5)
        home.addLayout(roles)

        self.lbl_feedback = _ElideLabel("", "@muted")
        self.lbl_feedback.hide()
        home.addWidget(self.lbl_feedback)

        strip = QFrame()
        strip.setObjectName("YunPanes")
        _station_style(strip, "QFrame#YunPanes{background:rgba(145,150,165,40);border:none;border-radius:16px;}")
        buttons = QHBoxLayout(strip)
        buttons.setContentsMargins(2, 2, 2, 2)
        buttons.setSpacing(4)
        self.pane_group = QButtonGroup(self)
        self.panes = QStackedWidget()
        self.panes.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.files_page = self._build_files()
        self.notes_page = self._build_notes()
        self.meet = self._build_input()
        for label, panel in (("文件箱", self.files_page), ("信息箱", self.notes_page), ("写字板", self.meet)):
            index = self.panes.addWidget(panel)
            button = SegmentButton(label)
            button.setCursor(Qt.PointingHandCursor)
            _station_style(button,
                "QPushButton{background:transparent;color:@muted;border:none;"
                "border-radius:15px;font-size:14px;font-weight:500;padding:0;}"
                "QPushButton:hover{background:rgba(151,163,184,70);color:@ink;}"
                "QPushButton:checked{background:rgba(151,163,184,95);color:@ink;}"
            )
            button.setAccessibleName(label)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.StrongFocus)
            button.setFixedSize(108, 30)
            button.setIcon(_pane_icon(index))
            button.setIconSize(QSize(14, 14))
            self.pane_group.addButton(button, index)
            buttons.addWidget(button, 1)
        self.pane_group.button(0).setChecked(True)
        self.pane_group.buttonClicked[int].connect(self.panes.setCurrentIndex)
        self.panes.currentChanged.connect(self._pane_changed)
        home.addWidget(strip, 0, Qt.AlignLeft)
        home.addWidget(self.panes, 1)
        self.home.hide()
        return self.home

    def _pane_changed(self, index):
        self.pane_group.button(index).setChecked(True)
        if self.panes.currentWidget() is self.files_page:
            QTimer.singleShot(0, self._reflow_files)
        elif self.panes.currentWidget() is self.notes_page:
            QTimer.singleShot(0, self._pin_notes)

    def _build_session(self) -> QFrame:
        card = QFrame()
        _panel(card, "YunSession")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(9)
        box.addWidget(_heading("局域网主机"))
        head = QHBoxLayout()
        head.setSpacing(8)
        self.btn_create = _button("创建", _primary_css())
        self.btn_create.setMinimumWidth(self.btn_create.fontMetrics().horizontalAdvance("已创建") + 36)
        self.btn_create.clicked.connect(self._create_host)
        self.btn_exit_room = _button("退出", _outline_css())
        self.btn_exit_room.clicked.connect(self._stop_announce)
        self.btn_exit_room.hide()
        self.chk_no_pw = QCheckBox("免密码")
        _station_style(self.chk_no_pw, "QCheckBox{color:@ink;background:transparent;font-size:13px;}")
        self.chk_no_pw.setChecked(True)
        self.edit_room_pw = QLineEdit()
        self.edit_room_pw.setPlaceholderText("密码")
        self.edit_room_pw.setMaxLength(4)
        self.edit_room_pw.setFixedWidth(72)
        _station_style(self.edit_room_pw, self._field_css())
        self.edit_room_pw.setEnabled(False)
        self.chk_no_pw.toggled.connect(self._toggle_room_pw)
        self.edit_room_pw.editingFinished.connect(self._password_edited)
        head.addWidget(self.btn_create, 0, Qt.AlignVCenter)
        head.addWidget(self.btn_exit_room, 0, Qt.AlignVCenter)
        self.lbl_host_state = QLabel("")
        _station_style(self.lbl_host_state, "color:@muted;background:transparent;font-size:12px;")
        self.lbl_host_state.hide()
        box.addWidget(self.lbl_host_state)
        head.addStretch(1)
        head.addWidget(self.chk_no_pw, 0, Qt.AlignVCenter)
        head.addWidget(self.edit_room_pw, 0, Qt.AlignVCenter)
        self.lbl_host_empty = QLabel("单机使用时，无需创建主机")
        self.lbl_host_empty.setWordWrap(True)
        _station_style(self.lbl_host_empty, "color:@muted;background:transparent;font-size:13px;")
        self._host_list = QWidget()
        _station_style(self._host_list, "background:transparent;")
        self._host_rows = QVBoxLayout(self._host_list)
        self._host_rows.setContentsMargins(0, 0, 0, 0)
        self._host_rows.setSpacing(6)
        self._host_rows.addWidget(self.lbl_host_empty)
        self._host_rows.addStretch(1)
        scroll = _PageScroll()
        scroll.setObjectName("YunHostScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.NoFocus)
        scroll.setMinimumHeight(76)
        _station_style(scroll, _inbox_scroll_css())
        _station_style(scroll.viewport(), "background:transparent;")
        scroll.setWidget(self._host_list)
        self._host_scroll = scroll
        box.addLayout(head)
        box.addWidget(scroll, 1)
        return card

    def _build_input(self) -> QFrame:
        # 原来的「输入」卡：现在只放写字板。
        card = QFrame()
        _panel(card, "YunInput")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)
        heading = _heading("写字板")
        box.addWidget(heading)
        self.meet_doc = QPlainTextEdit()
        self.meet_doc.setPlaceholderText("在这里输入共享文字…")
        self._doc_rev = -1
        self._doc_dirty = False
        self._doc_warned = False
        self._doc_sent = None
        self._doc_timer = QTimer(self)
        self._doc_timer.setSingleShot(True)
        self._doc_timer.setInterval(500)
        self._doc_timer.timeout.connect(self._push_doc)
        self.meet_doc.textChanged.connect(self._doc_edited)
        self.meet_doc.setMinimumHeight(150)
        self.meet_doc.setFrameShape(QFrame.NoFrame)
        self.meet_doc.document().setDocumentMargin(0)
        _station_style(self.meet_doc,
            "QPlainTextEdit,QPlainTextEdit:focus{background:transparent;color:@ink;"
            "border:none;border-radius:0;padding:0;font-size:15px;}"
        )
        box.addWidget(self.meet_doc, 1)
        return card

    def _build_pair(self) -> QFrame:
        # 无外框：淡绿色已铺满右侧整卡。状态、加大的二维码、其下换行的地址。
        card = QFrame()
        card.setObjectName("YunPair")
        _station_style(card,
            "QFrame#YunPair{background:transparent;border:none;}"
            "QFrame#YunPair QLabel{background:transparent;}"
        )
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)
        qr_wrap = QFrame()
        qr_wrap.setObjectName("YunQrPaper")
        qr_wrap.setStyleSheet("QFrame#YunQrPaper{background:#ffffff;border:none;border-radius:10px;}")
        qr_box = QVBoxLayout(qr_wrap)
        qr_box.setContentsMargins(3, 3, 3, 3)
        self.qr = _QrView()
        self.qr.setFixedSize(114, 114)
        qr_box.addWidget(self.qr)
        qr_wrap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        box.addWidget(qr_wrap, 0, Qt.AlignHCenter)
        self.lbl_addr = QLabel("")
        self.lbl_addr.setWordWrap(True)
        self.lbl_addr.setFixedWidth(126)
        self.lbl_addr.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        _station_style(self.lbl_addr,
            "color:@ink;font-family:Consolas,monospace;font-size:12px;"
        )
        box.addWidget(self.lbl_addr)
        self._qr_wrap = qr_wrap
        return card

    def _build_files(self) -> QWidget:
        page = QFrame()
        _panel(page, "YunFiles")
        page.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        page_box = QVBoxLayout(page)
        page_box.setContentsMargins(14, 12, 14, 12)
        page_box.setSpacing(10)

        head = QHBoxLayout()
        title = _heading("文件箱")
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索文件名")
        self.search.setMinimumWidth(112)
        self.search.setMaximumWidth(210)
        _station_style(self.search, self._field_css(vertical_padding=0))
        self.search.textChanged.connect(self._search_changed)
        head.addWidget(title)
        self.upload_hint = QLabel()
        self.upload_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.upload_hint.setTextFormat(Qt.PlainText)
        self.upload_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        _station_style(self.upload_hint, "color:@muted;background:transparent;font-size:13px;")
        head.addWidget(self.upload_hint, 1)
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self._reset_upload_hint)
        self._reset_upload_hint()
        self.btn_pick = _button("上传文件", _primary_css())
        self.btn_pick.clicked.connect(self._pick_files)
        page_box.addLayout(head)
        strip = QFrame()
        self.file_filters = strip
        strip.setObjectName("YunFilters")
        _station_style(strip, "QFrame#YunFilters{background:@row;border:1px solid @edge;border-radius:11px;}")
        filters = QHBoxLayout(strip)
        filters.setContentsMargins(2, 2, 2, 2)
        filters.setSpacing(2)
        self._filter_btns = {}
        for key, label in _CATEGORIES:
            chip = SegmentButton(label)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setFocusPolicy(Qt.NoFocus)
            chip.setIconSize(QSize(8, 8))
            chip.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
            chip.clicked.connect(lambda _=False, name=key: self._set_category(name))
            self._filter_btns[key] = chip
            filters.addWidget(chip)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        tools.addWidget(strip, 0, Qt.AlignVCenter)
        tools.addStretch(1)
        tools.addWidget(self.search, 0, Qt.AlignVCenter)
        tools.addWidget(self.btn_pick, 0, Qt.AlignVCenter)
        page_box.addLayout(tools)
        self._paint_filters()
        self._align_file_tools()
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        _station_style(self.bar,
            "QProgressBar{background:@row;border:none;border-radius:3px;}"
            "QProgressBar::chunk{background:@focus;border-radius:3px;}"
        )
        self.bar.hide()
        page_box.addWidget(self.bar)

        self.lbl_inbox_status = QLabel("")
        self.lbl_inbox_status.setWordWrap(True)
        _station_style(self.lbl_inbox_status, "color:@muted;background:transparent;font-size:13px;")
        self.lbl_inbox_status.hide()
        self.btn_open_download = _button("打开目录", _link_css())
        self.btn_open_download.setFixedHeight(22)
        compact_folder_button(self.btn_open_download, description="打开公共目录")
        self.btn_open_download.clicked.connect(self._open_download_dir)
        self.btn_open_download.hide()
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(10)
        status_row.addWidget(self.lbl_inbox_status, 1)
        status_row.addWidget(self.btn_open_download, 0, Qt.AlignTop)
        status_host = QWidget()
        _station_style(status_host, "background:transparent;")
        status_host.setLayout(status_row)
        status_host.hide()
        self._download_status_host = status_host
        page_box.addWidget(status_host)
        self.lbl_file_empty = FileDropPlaceholder("yun", "还没有文件", detail="点击「上传文件」或直接拖入")
        page_box.addWidget(self.lbl_file_empty, 1)
        self._file_host = QWidget()
        _station_style(self._file_host, "background:transparent;")
        self._file_grid = QGridLayout(self._file_host)
        self._file_grid.setContentsMargins(0, 0, 0, 0)
        self._file_grid.setSizeConstraint(QLayout.SetNoConstraint)
        self._file_grid.setHorizontalSpacing(8)
        self._file_grid.setVerticalSpacing(8)
        file_scroll = _PageScroll()
        file_scroll.setWidgetResizable(True)
        file_scroll.setFrameShape(QFrame.NoFrame)
        file_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        file_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        file_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        file_scroll.setMinimumHeight(_FILE_CARD_H)
        _station_style(file_scroll, _inbox_scroll_css())
        _station_style(file_scroll.viewport(), "background:transparent;")
        file_scroll.setWidget(self._file_host)
        file_scroll.hide()
        self._file_scroll = file_scroll
        page_box.addWidget(file_scroll, 1)
        self.btn_more = _button("显示更早的文件", _outline_css())
        self.btn_more.clicked.connect(lambda: self._load_more("file"))
        self.btn_more.hide()
        page_box.addWidget(self.btn_more, 0, Qt.AlignLeft)
        return page

    def _build_notes(self) -> QFrame:
        card = QFrame()
        _panel(card, "YunNotes")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = _heading("信息箱")
        self.draft = QPlainTextEdit()
        self.draft.setPlaceholderText("输入、搜索或粘贴信息…")
        self.draft.document().setDocumentMargin(1)
        self.draft.setMinimumHeight(39)
        self.draft.setMaximumHeight(39)
        self.draft.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.draft.setMinimumWidth(160)
        _station_style(self.draft,
            "QPlainTextEdit{background:@field;color:@ink;border:1px solid @edge;"
            "border-radius:9px;padding:6px 10px;font-size:14px;}"
            "QPlainTextEdit:focus{border:1px solid @focus;}"
        )
        self.draft.textChanged.connect(self._grow_draft)
        self.draft.textChanged.connect(self._search_changed)
        self.btn_send_text = _button("添加", _primary_css())
        self.btn_send_text.setFixedSize(72, 39)
        self.btn_send_text.clicked.connect(self._send_text)
        self.btn_paste = _button("粘贴", _paste_css())
        self.btn_paste.setFixedSize(72, 39)
        self.btn_paste.clicked.connect(self._paste_text)
        self._posting_text = False
        self.draft.textChanged.connect(self._sync_text_actions)
        QApplication.clipboard().dataChanged.connect(self._sync_text_actions)
        self._sync_text_actions()
        title.setFixedHeight(39)
        head.addWidget(title, 0, Qt.AlignTop)
        head.addSpacing(8)
        head.addWidget(self.draft, 1, Qt.AlignTop)
        head.addWidget(self.btn_send_text, 0, Qt.AlignTop)
        head.addWidget(self.btn_paste, 0, Qt.AlignTop)
        self.lbl_note_status = QLabel("点击任意一条即可复制全文。")
        self.lbl_note_status.setWordWrap(True)
        _station_style(self.lbl_note_status, "color:@muted;background:transparent;font-size:13px;")
        self._note_host = QWidget()
        _station_style(self._note_host, "background:transparent;")
        self._note_rows = QVBoxLayout(self._note_host)
        self._note_rows.setContentsMargins(0, 0, 0, 0)
        self._note_rows.setSpacing(5)
        note_scroll = _PageScroll()
        note_scroll.setWidgetResizable(True)
        note_scroll.setFrameShape(QFrame.NoFrame)
        note_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        note_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        note_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        note_scroll.setMinimumHeight(96)
        _station_style(note_scroll, _inbox_scroll_css())
        _station_style(note_scroll.viewport(), "background:transparent;")
        note_scroll.setWidget(self._note_host)
        note_scroll.hide()
        self._note_scroll = note_scroll
        self._note_pin = False
        note_scroll.verticalScrollBar().rangeChanged.connect(self._pin_notes)
        self.lbl_note_empty = QLabel("还没有信息。")
        _station_style(self.lbl_note_empty, "color:@muted;background:transparent;font-size:13px;")
        self.btn_note_more = _button("显示更早的信息", _outline_css())
        self.btn_note_more.clicked.connect(lambda: self._load_more("text"))
        self.btn_note_more.hide()
        box.addLayout(head)
        box.addWidget(self.lbl_note_status)
        box.addWidget(self.lbl_note_empty, 1, Qt.AlignCenter)
        box.addWidget(note_scroll, 1)
        box.addWidget(self.btn_note_more, 0, Qt.AlignLeft)
        return card

    def _build_manage(self) -> QFrame:
        card = QFrame()
        _panel(card, "YunManage")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(12)
        head = QVBoxLayout()
        head.addWidget(_heading("本机身份"))
        head.setSpacing(8)
        self.edit_nick = QLineEdit(self._display_name())
        self.edit_nick.setPlaceholderText("显示名称")
        self.edit_nick.setMaxLength(40)
        _station_style(self.edit_nick, self._field_css())
        self.btn_random_nick = _button("随机名", _outline_css())
        self.btn_random_nick.clicked.connect(self._random_nick)
        self.btn_random_avatar = _button("随机头像", _outline_css())
        self.btn_random_avatar.clicked.connect(self._random_avatar)
        self.edit_nick.editingFinished.connect(self._nick_edited)
        head.addWidget(self.edit_nick)
        head.addWidget(self.btn_random_nick)
        head.addWidget(self.btn_random_avatar)
        head.addStretch(1)
        self._device_host = QWidget()
        _station_style(self._device_host, "background:transparent;")
        self._device_grid = QGridLayout(self._device_host)
        self._device_grid.setContentsMargins(0, 0, 0, 0)
        self._device_grid.setHorizontalSpacing(8)
        self._device_grid.setVerticalSpacing(8)
        self.lbl_members = QLabel("房间里的角色")
        _station_style(self.lbl_members, "color:@ink;background:transparent;font-size:15px;font-weight:700;")
        self.lbl_members.hide()
        self._device_host.hide()
        split = QHBoxLayout()
        split.setSpacing(PAGE_COLUMN_GAP)
        split.addLayout(head, 1)
        self.pair = self._build_pair()
        split.addWidget(self.pair, 0, Qt.AlignTop)
        box.addLayout(split)
        box.addWidget(self.lbl_members)
        box.addWidget(self._device_host)
        card.hide()
        return card

    @staticmethod
    def _field_css(vertical_padding=8) -> str:
        return (
            "QLineEdit{background:@field;color:@ink;border:1px solid @edge;"
            f"border-radius:9px;padding:{vertical_padding}px 10px;font-size:14px;}}"
            "QLineEdit:focus{border:1px solid @focus;}"
            "QLineEdit:disabled{background:@row;color:@disabled;}"
        )

    def _chip_css(self, on: bool) -> str:
        bg = "@selected" if on else "transparent"
        fg = "@ink" if on else "@muted"
        return (
            f"QPushButton{{background:{bg};color:{fg};border:none;"
            "border-radius:8px;padding:5px 12px;font-size:13px;}"
            "QPushButton:hover{background:@hover;color:@ink;}"
        )

    def _align_file_tools(self):
        height = self.btn_pick.sizeHint().height()
        self.file_filters.setFixedHeight(height)
        self.search.setFixedHeight(height)

    def _paint_filters(self):
        for key, button in self._filter_btns.items():
            on = key == self._category
            _station_style(button, self._chip_css(on))
            if key == "all":
                button.setIcon(QIcon())
                continue
            color = _DOTS[key]
            button.setIcon(_dot_icon(color))

    def _show_gate(self, message: str, connection: str):
        self._sync_text_actions()
        self.btn_pick.setEnabled(False)
        self.gate.hide()
        self.home.show()
        self.lbl_gate.setText(message)
        self.lbl_connection.setText(connection)
        self._sync_power()
        self.manage.show()
        self.pair.show()
        if connection == "正在连接":
            self._set_who("正在连接…")
        elif connection == "等待连接":
            self._set_who("连接失败，请重试")
        else:
            self._set_who(connection)
        self.btn_start.setEnabled(not self._booting)
        if message and connection not in ("正在连接", "已停止", "已离开"):
            self._say(message)

    def _show_home(self):
        self._sync_text_actions()
        self.btn_pick.setEnabled(not self._uploading)
        self.gate.hide()
        self.home.show()
        if yun_host.remote_active():
            self.lbl_connection.setText("● 已加入")
        else:
            self.lbl_connection.setText("● 已连接")
        self._sync_power()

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
                "中转站 on_enter %.0fms online=%s booting=%s",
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
        self._cancel_thumbnails()
        QApplication.instance().removeEventFilter(self)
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
            yun_host.shutdown(timeout=0.6)
        except Exception:
            log.exception("关闭中转站失败")
        worker = getattr(self, "_worker", None)
        if worker is not None:
            worker.stop()
            worker.wait(600)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and self._cards and obj is self._file_scroll.viewport():
            QTimer.singleShot(0, self._reflow_files)
        if event.type() in (QEvent.DragLeave, QEvent.Drop):
            self._upload_drag(False)
        if event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            if isinstance(obj, QWidget) and obj.window() is self.window() and (obj is self or self.isAncestorOf(obj)):
                urls = event.mimeData().urls()
                paths = [url.toLocalFile() for url in urls if url.isLocalFile()]
                if paths:
                    if self._online and not self._uploading and any(Path(p).is_file() for p in paths):
                        if event.type() != QEvent.Drop:
                            self._upload_drag(True)
                        event.setDropAction(Qt.CopyAction)
                        event.accept()
                        if event.type() == QEvent.Drop:
                            self._send_paths(paths)
                    else:
                        event.ignore()
                    return True
        if obj is self.draft and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
                self._send_text()
                return True
        return super().eventFilter(obj, event)

    def _grow_draft(self):
        height = self.draft.blockCount() * self.draft.fontMetrics().lineSpacing() + 18
        self.draft.setMaximumHeight(max(39, min(160, height)))

    def _boot(self):
        if self._closing or self._booting:
            return
        yun_host.clear_remote()
        self._stopped = False
        self._booting = True
        self._show_gate("正在连接中转站…", "正在连接")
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
            if not _confirm(self, "创建主机", "创建后会离开对方的中转站，改由本机接收文件。", "创建"):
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
                            self._say("房间密码要等中转站重新打开才会生效。")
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
        self.btn_create.setEnabled(not self._booting and not self._joining and not self._uploading)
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
        _station_style(card,
            "QFrame#YunHost{background:@row;border:1px solid @edge;border-radius:10px;}"
            "QFrame#YunHost QLabel{background:transparent;color:@ink;}"
        )
        row = QHBoxLayout(card)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(8)
        ip = str(host.get("ip") or "")
        port = int(host.get("port") or 0)
        label = str(host.get("name") or "我的电脑")
        if ip and port:
            label = f"{label}  {ip}:{port}"
        name = _ElideLabel(label)
        name.setToolTip(label)
        _station_style(name, "color:@ink;background:transparent;font-size:13px;")
        row.addWidget(name, 1)
        if host.get("mine"):
            tag = QLabel("本机")
            _station_style(tag, "color:@muted;background:transparent;font-size:12px;")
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
        _station_style(edit, self._field_css())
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
            extra = "本程序打开的中转站会停掉。" if yun_host.owned() else "本机如果另有中转站在跑，不会被关掉。"
            if not _confirm(self, "加入其它电脑", "加入后，这个页面会改去连接对方的中转站。\n" + extra, "加入"):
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
        self._sync_text_actions()
        self.btn_pick.setEnabled(False)
        self._clear_station_views()
        self._set_create_button()
        self.lbl_connection.setText("正在加入")
        self._sync_power()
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
        self._set_who(message)
        self.lbl_connection.setText("已离开")
        self._sync_power()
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
        """换主机时先清掉上一边的文件箱、信息箱和写字板。"""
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
            self._say("写字板最多 64000 个字符。")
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

    def _change_retention(self, enabled):
        if enabled and not _confirm(
            self, "存放7天",
            "开启后，本机文件箱和信息箱中已存满7天的文件和信息将自动永久删除，"
            "包括现有内容。写字板不受影响。", "开启并清理",
        ):
            self.chk_keep7.setChecked(False)
            return
        self._saving_retention = True
        self.chk_keep7.setEnabled(False)
        self._submit(("retention", enabled, False),
                     lambda: yun_host.post_json("/api/admin/retention", {"keep7": enabled}))

    def _open_folder(self):
        self._submit(("folder", 0, False), lambda: yun_host.post_json("/api/admin/folder", {}))

    def _upload_drag(self, active):
        if getattr(self, "_dragging_files", False) == active:
            return
        self._dragging_files = active
        self.lbl_file_empty.set_active(active)
        prop = "@focus" if active else "@muted"
        _station_style(self.upload_hint, f"color:{prop};background:transparent;font-size:13px;")
        if active:
            self._hint_timer.stop()
            self.upload_hint.setText("松开即可上传文件")
        else:
            self._reset_upload_hint()

    def _reset_upload_hint(self):
        self.upload_hint.setText("可将一个或多个文件拖到此处上传")
        self.upload_hint.setToolTip("")

    def _upload_result(self, message, detail=""):
        self.upload_hint.setText(message)
        self.upload_hint.setToolTip(detail)
        self._hint_timer.start(8000 if detail else 5000)

    def _pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "上传文件")
        self._send_paths(paths)

    def _send_paths(self, paths):
        files = [Path(raw) for raw in (paths or []) if Path(raw).is_file()]
        if not files:
            if paths:
                self._upload_result("请拖入文件。")
            return
        if not self._online:
            self._upload_result("中转站还没连上。")
            return
        if self._uploading:
            return
        self.panes.setCurrentWidget(self.files_page)
        self._uploading = True
        self._set_create_button()
        self._hint_timer.stop()
        self.upload_hint.setToolTip("")
        self.upload_hint.setText(f"正在上传 {len(files)} 个文件…")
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

    def _sync_text_actions(self):
        ready = self._online and not self._posting_text and not self._joining and not self._booting
        text = self.draft.toPlainText()
        self.btn_send_text.setEnabled(ready and 0 < len(text) <= 64000 and bool(text.strip()))
        clipboard = QApplication.clipboard().text() if ready else ""
        self.btn_paste.setEnabled(ready and 0 < len(clipboard) <= 64000 and bool(clipboard.strip()))

    def _send_text(self):
        self._post_text(self.draft.toPlainText(), clear_draft=True)

    def _paste_text(self):
        self._post_text(QApplication.clipboard().text() or "", clear_draft=False)

    def _post_text(self, text: str, clear_draft: bool):
        if self._posting_text:
            return
        if not str(text).strip():
            self._note("请先输入信息。" if clear_draft else "剪贴板是空的。")
            self.draft.setFocus()
            return
        if len(text) > 64000:
            self._note("一条信息最多 64000 个字符。")
            return
        if not self._online:
            self._note("中转站还没连上。")
            return
        self._posting_text = True
        self._sync_text_actions()
        sent = text if clear_draft else ""

        def run():
            yun_host.post_json("/api/text", {"text": text})
            return sent

        self._submit(("text", 0, False), run)

    def _say(self, text: str):
        text = text or ""
        self.lbl_feedback._full = " ".join(text.splitlines())
        self.lbl_feedback.setToolTip(text)
        self.lbl_feedback.update()
        self.lbl_feedback.setVisible(bool(text))

    def _note(self, text: str):
        self.lbl_note_status.setText(text or "")

    def _status(self, text: str):
        self.lbl_inbox_status.setText(text or "")
        self.lbl_inbox_status.setVisible(bool(text))
        self._sync_inbox_status_row()

    def _sync_inbox_status_row(self):
        host = getattr(self, "_download_status_host", None)
        if host is None:
            return
        button = getattr(self, "btn_open_download", None)
        visible = not self.lbl_inbox_status.isHidden() or (button is not None and not button.isHidden())
        host.setVisible(visible)

    def _open_download_dir(self):
        folder = (getattr(self, "_last_download_dir", "") or "").strip()
        if not folder:
            try:
                from utils.app_paths import public_save_base
                folder = public_save_base() or ""
            except Exception:
                log.exception("读取公共目录失败")
                folder = ""
        path = Path(folder) if folder else None
        if path is None or not path.is_dir():
            self._status("公共目录不可用。")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            try:
                os.startfile(str(path))
            except OSError:
                log.exception("打开公共目录失败")
                self._status("无法打开目录。")

    def _on_progress(self, sent: int, total: int, label: str):
        if total <= 0:
            return
        self.bar.setValue(min(100, int(sent * 100 / total)))
        self.upload_hint.setToolTip(label)
        step = label.partition(" ")[0]
        self.upload_hint.setText(f"正在保存 {step}…" if sent >= total else f"正在上传 {step}…")

    def _on_result(self, token, value, error):
        if self._closing:
            return
        name = token[0] if isinstance(token, tuple) else token
        if name == "retention":
            self._saving_retention = False
            if self._admin and not yun_host.remote_active():
                self.chk_keep7.setEnabled(True)
                self.chk_keep7.setChecked(not token[1] if error else value["keep7"])
                if error:
                    self._say(error)
            return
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
            elif info.get("where") == "file":
                hint = self.upload_hint
                short = hint.fontMetrics().elidedText(message, Qt.ElideMiddle, hint.width())
                self._upload_result(short, message if short != message else "")
            else:
                self._status(message)
            folder = str(info.get("open_dir") or "").strip()
            if folder:
                self._last_download_dir = folder
                self.btn_open_download.show()
                self._sync_inbox_status_row()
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
        elif name == "stop":
            self._power_closing = False
            self._say(error)
            self._sync_power()
        elif name == "boot":
            self._booting = False
            self._online = False
            self._show_gate(error, "等待连接")
        elif name == "upload":
            self._uploading = False
            self._set_create_button()
            self.btn_pick.setEnabled(self._online)
            self.bar.hide()
            self._upload_result("上传失败，悬停查看详情", error)
        elif name == "text":
            self._posting_text = False
            self._sync_text_actions()
            self._note(error)
        elif name == "doc":
            self._doc_dirty = True
            missing = "找不到" in (error or "")
            self._doc_timer.setInterval(2000 if missing else 500)
            self._doc_timer.start()
            if missing:
                if not self._doc_warned:
                    self._doc_warned = True
                    self._say("写字板要等中转站重新打开才会生效。")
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
                self._sync_power()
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
            self._show_gate(info.get("message") or "中转站没有启动。", "等待连接")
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
                log.info("对方中转站是旧版，没有角色列表和邀请码接口；右侧主机控件冻结，本机头像仍显示")
        if append_kind in ("", "file"):
            self._take_list("file", payload.get("files"), append_kind == "file")
        if append_kind in ("", "text"):
            self._take_list("text", payload.get("notes"), append_kind == "text")
        doc_error = str(payload.get("doc_error") or "")
        if doc_error:
            if "找不到" in doc_error and not self._doc_warned:
                self._doc_warned = True
                self._say("写字板要等中转站重新打开才会生效。")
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
        if not self._saving_retention:
            self.chk_keep7.setChecked(self._admin and bool(me.get("keep7")))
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
            self._set_who("文件存于「本机数据」")
        else:
            self._set_who("文件在对方电脑")
        # 至少先画出本机头像；完整角色列表由 _set_devices 补上。
        if not getattr(self, "_devices_data", None):
            self._set_devices([])
        url = str(me.get("url") or "")
        host = urlsplit(url).netloc
        if host and not host.startswith("127.0.0.1") and host != "localhost":
            self._show_address(host)
        else:
            self.lbl_addr.setText("")

    def _show_address(self, address):
        # 长地址在端口前换行，避免固定宽度裁掉两端数字。
        if self.lbl_addr.fontMetrics().horizontalAdvance(address) > self.lbl_addr.width():
            host, sep, port = address.rpartition(":")
            if sep and port.isdigit():
                address = host + "\n:" + port
        self.lbl_addr.setText(address)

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
        self.btn_folder.setVisible(True)
        self.btn_folder.setEnabled(not on)
        self.chk_keep7.setEnabled(not on and not self._saving_retention)
        self.btn_folder.setToolTip(tip if on else "")
        self.btn_stop.setVisible(True)
        self._sync_power()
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
            self._show_address(shown)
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
        self._cancel_thumbnails()
        self._clear_grid(self._file_grid)
        self._cards = []
        searching = bool(self.search.text().strip() or self._category != "all")
        if not self._file_items:
            self._file_host.hide()
            self.lbl_file_empty.setText("没有匹配的记录" if searching else "还没有文件")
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

    def _set_who(self, text: str):
        """存放位置和断开说明合成一句。其它状态只显示自己的文字。"""
        text = (text or "").strip()
        if text.startswith("文件存于") or text.startswith("文件在"):
            text = text.rstrip("。") + "。15 分钟无操作会断开"
        self.who_name.setText(text)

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

    def _load_thumbnail(self, label, item):
        url, cookie = yun_host.thumbnail_request(item["id"])
        request = QNetworkRequest(QUrl(url))
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        request.setAttribute(QNetworkRequest.CookieLoadControlAttribute, QNetworkRequest.Manual)
        if cookie:
            request.setRawHeader(b"Cookie", ("yun_device=" + cookie).encode("ascii"))
        reply = self._thumb_network.get(request)
        self._thumbnail_labels[reply] = label

    def _cancel_thumbnails(self):
        # abort() 可以同步发出 finished。先解除旧卡引用，再撤销请求。
        pending = tuple(self._thumbnail_labels)
        self._thumbnail_labels.clear()
        for reply in pending:
            if reply.isRunning():
                reply.abort()

    def _thumbnail_finished(self, reply):
        label = self._thumbnail_labels.pop(reply, None)
        try:
            if label is None or self._closing or sip.isdeleted(label):
                return
            if reply.error() == QNetworkReply.NoError:
                pix = QPixmap()
                if pix.loadFromData(reply.readAll(), "PNG"):
                    label.setPixmap(pix.scaled(label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        finally:
            reply.deleteLater()

    def _file_card(self, item: dict) -> QFrame:
        category = str(item.get("category") or "data")
        tile = "@" + (category if category in _DOTS else "data")
        card = QFrame()
        card.setObjectName("YunFile")
        card.setAttribute(Qt.WA_StyledBackground, True)
        _station_style(card,
            f"QFrame#YunFile{{background:{tile};border:1px solid @edge;border-radius:12px;}}"
            "QFrame#YunFile QLabel{color:@ink;background:transparent;}"
        )
        card.setFixedSize(_FILE_CARD_W, _FILE_CARD_H)
        card.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        box = QHBoxLayout(card)
        box.setContentsMargins(6, 5, 6, 5)
        box.setSpacing(4)
        content = QVBoxLayout()
        content.setSpacing(2)
        meta = QLabel(f"{_CAT_NAME.get(category, '')}  {_size_text(item.get('size'))}")
        meta.setFixedHeight(18)
        _station_style(meta, "color:@file_meta;font-size:11px;background:transparent;")
        content.addWidget(meta)
        title = str(item.get("name") or "")
        if category == "image":
            thumb = QLabel()
            thumb.setFixedSize(86, 30)
            thumb.setAlignment(Qt.AlignCenter)
            thumb.setToolTip(title)
            content.addWidget(thumb, 0, Qt.AlignCenter)
            self._load_thumbnail(thumb, item)
        else:
            content.addStretch(1)
        name = _ElideLabel(title, "@file_ink")
        name.setFixedHeight(18)
        name.setToolTip(f"{title}\n{item.get('sender') or ''} · {_when(item.get('created'))}")
        content.addWidget(name)
        box.addLayout(content, 1)

        actions = QVBoxLayout()
        actions.setSpacing(2)
        actions.addStretch(1)
        for icon, label, callback in (("×", "删除", self._delete_item), ("↓", "下载", self._download_item)):
            button = QPushButton(icon)
            button.setCursor(Qt.PointingHandCursor)
            button.setFocusPolicy(Qt.NoFocus)
            _station_style(button,
                _action_css(label == "删除") + "QPushButton{padding:0;font-size:%dpx;}" % _FILE_BTN_FONT
            )
            button.setFixedSize(_FILE_BTN, _FILE_BTN)
            button.setAccessibleName(label + " " + title)
            button.setToolTip(label + " " + title)
            button.clicked.connect(lambda _, fn=callback: fn(item))
            actions.addWidget(button, 0, Qt.AlignHCenter)
        actions.addStretch(1)
        box.addLayout(actions)
        return card

    def _note_row(self, item: dict) -> QFrame:
        frame = QFrame()
        frame.setObjectName("YunNote")
        _station_style(frame, self._note_frame_css(False))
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
            "QPushButton{background:@field;color:@danger;border:1px solid @edge;"
            "border-radius:10px;padding:0 10px;font-size:12px;font-weight:600;"
            "min-height:28px;max-height:28px;}"
            "QPushButton:hover{background:@danger_bg;border-color:@danger;}"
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
        bg = "@success_bg" if copied else "@row"
        return (
            f"QFrame#YunNote{{background:{bg};border:1px solid @edge;border-radius:9px;}}"
        )

    def _copy_note(self, item: dict, frame: QFrame, label: _ElideLabel):
        text = str(item.get("text") or "")
        if not text:
            self._open_item(item)
            return
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(text)
        self._note("已复制整条信息。")
        _station_style(frame, self._note_frame_css(True))
        label.set_color("@success")

        def restore():
            try:
                _station_style(frame, self._note_frame_css(False))
                label.set_color(_INK)
            except RuntimeError:
                pass

        QTimer.singleShot(1100, restore)

    def _reflow_files(self):
        cards = [card for card in self._cards if card is not None]
        if not cards:
            return
        scroll = getattr(self, "_file_scroll", None)
        # The grid can retain its previous minimum width while the window shrinks.
        # Measure the actual clipped viewport instead of the previous card row.
        width = scroll.viewport().width() if scroll is not None else 0
        if width < 40:
            width = self.files_page.width()
        if width < 40:
            width = max(136, self._body.width() - 40)
        card_w = _FILE_CARD_W
        card_h = _FILE_CARD_H
        gap = 8
        if width < card_w:
            card_w = max(1, width)
        cols = max(1, (width + gap) // (card_w + gap))
        card_w = max(1, (width - gap*(cols-1)) // cols)
        rows = (len(cards) + cols - 1) // cols
        height = rows * card_h + max(0, rows - 1) * gap
        sig = (id(cards[0]), len(cards), cols, card_w, height)
        if sig == self._file_sig and self._file_host.height() == height:
            return
        self._file_sig = sig
        while self._file_grid.count():
            self._file_grid.takeAt(0)
        for card in cards:
            card.setFixedSize(card_w, card_h)
        for index, card in enumerate(cards):
            self._file_grid.addWidget(card, index // cols, index % cols, Qt.AlignLeft | Qt.AlignTop)
        for col in range(12):
            self._file_grid.setColumnStretch(col, 1 if col == cols else 0)
        for row in range(rows + 4):
            self._file_grid.setRowStretch(row, 0)
        self._file_host.setMinimumHeight(height)
        self._file_host.setFixedHeight(height)
        if scroll is not None:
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
        _station_style(card,
            "QFrame#YunPerson{background:@row;border:1px solid @edge;border-radius:8px;}"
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
                "QPushButton{background:@field;color:@danger;border:1px solid @edge;"
                "border-radius:8px;padding:0;font-size:12px;font-weight:700;}"
                "QPushButton:hover{background:@danger_bg;border-color:@danger;}"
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
        """已加入对方的中转站时，预览和打开都要去对方取文件。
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
        dialog.setWindowTitle(title or "中转站")
        _station_style(dialog,
            "QDialog{background:@dialog;color:@ink;}"
            "QLabel{color:@ink;background:transparent;}"
            "QPlainTextEdit{background:@field;color:@ink;border:1px solid @edge;"
            "border-radius:9px;padding:10px;font-size:14px;}"
        )
        box = QVBoxLayout(dialog)
        box.setContentsMargins(20, 20, 20, 20)
        box.setSpacing(12)
        head = QHBoxLayout()
        heading = QLabel(title)
        heading.setWordWrap(True)
        _station_style(heading, "color:@ink;font-size:20px;font-weight:700;")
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
        _station_style(msg, "color:@muted;font-size:13px;")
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
        _station_style(slider,
            "QSlider::groove:horizontal{height:4px;background:@edge;border-radius:2px;}"
            "QSlider::handle:horizontal{width:12px;margin:-5px 0;background:@primary;border-radius:6px;}"
            "QSlider::sub-page:horizontal{background:@focus;}"
        )
        clock = QLabel("0:00")
        _station_style(clock, "color:@muted;font-size:12px;")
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
        _station_style(label, "color:@muted;font-size:14px;")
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
        try:
            from utils.app_paths import public_save_base
            folder = (public_save_base() or "").strip()
        except Exception:
            log.exception("读取公共目录失败")
            folder = ""
        if not folder:
            self._status("公共目录不可用，未保存")
            return
        item_id = int(item.get("id") or 0)

        def run():
            dest_dir = Path(folder)
            dest_dir.mkdir(parents=True, exist_ok=True)
            target = _unique_dest(dest_dir, suggested)
            if kind == "text":
                target.write_text(str(item.get("text") or ""), encoding="utf-8")
            elif remote:
                yun_host.download_file(item_id, target)
            else:
                shutil.copy2(src, target)
            return {
                "message": f"已保存到 {target}",
                "refresh": False,
                "open_dir": str(dest_dir),
            }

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

    def _sync_power(self):
        """开关跟着中转站开停。只有「已连接」和接通的轨道用同一种绿。"""
        switch = getattr(self, "btn_stop", None)
        if switch is None:
            return
        text = self.lbl_connection.text()
        connected = text.endswith("已连接")
        _station_style(
            self.lbl_connection,
            "color:%s;background:transparent;font-size:13px;font-weight:%s;"
            % (_ON_GREEN if connected else "@muted", "600" if connected else "400"),
        )
        remote = bool(self._members_readonly) or yun_host.remote_active() or text.endswith("已加入") or text == "正在加入"
        if remote:
            switch.setEnabled(False)
            switch.set_on(False)
            switch.setToolTip("加入对方主机时不可用")
            return
        switch.setEnabled(True)
        if self._power_closing or self._stopped:
            switch.set_on(False)
            switch.setToolTip("启动中转站")
            return
        running = bool(self._online or self._booting or text == "正在连接")
        switch.set_on(running)
        switch.setToolTip("关闭中转站" if running else "启动中转站")

    def _on_power(self, want_on: bool):
        if want_on:
            self._power_closing = False
            if not self._online and not self._booting:
                self._boot()
            else:
                self._sync_power()
            return
        if not _confirm(self, "停止中转站", "停止中转站会断开所有设备。确认当前传输都已完成？", "停止"):
            self.btn_stop.set_on(True)
            return
        self._power_closing = True
        self.btn_stop.set_on(False)

        def run():
            yun_host.post_json("/api/admin/stop", {})
            return {}

        self._submit(("stop", 0, False), run)

    def _stop_station(self):
        self._on_power(False)

    def _mark_stopped(self):
        self._stop_announce()
        self._online = False
        self._power_closing = False
        self._stopped = True
        self._admin = False
        self._invite_url = ""
        self._expires = 0
        self.qr.set_matrix(None)
        self._show_gate("中转站已停止。点下面的按钮可以重新启动。", "已停止")

    def _finish_upload(self, info: dict):
        self._uploading = False
        self._set_create_button()
        self.btn_pick.setEnabled(self._online)
        self.bar.hide()
        failed = info.get("failed") or []
        done = info.get("done", 0)
        if failed:
            self._upload_result(f"已上传 {done} 个，失败 {len(failed)} 个 · 悬停查看详情", "\n".join(failed))
        else:
            self._upload_result(f"上传完成，共 {done} 个文件")
        if self._online:
            self._sync(reset=True)

    def _finish_text(self, value: str):
        self._posting_text = False
        self._sync_text_actions()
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
