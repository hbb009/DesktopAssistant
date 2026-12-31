# -*- coding: utf-8 -*-
"""
page_paste.py  —  粘贴助手（提示词仓库）

集成于「桌面助手」主程序，作为侧边栏「粘贴助手」页面（PagePaste）。
记录文件：<项目根>/records/paste_helper.txt

功能：
  · 录入：主题 + 内容 + 七色选色 + 保存/更新
  · 剪贴板记录：单行显示，新的在最下面，最多 100 条；点击复制原文；录入状态单独一行，在主题上方
  · 单击仓库卡片会复制到系统剪贴板，但不写入本页第一行的复制记录
  · 白名单命中：录入区提示实时反馈（命中抖音 / B站 等）
  · Ctrl+Alt+1 把选中文本加入复制；Ctrl+Alt+2 从复制减去选中；Ctrl+Alt+3 互换
    用法直接写在三个按钮上。这三个操作发生在其它窗口，不靠悬停说明
  · 辅助粘贴滑动开关：关掉时三个按钮和 Ctrl+Alt+1/2/3 都不可用。
    打开后才注册热键，并强制关闭侧栏三个粘贴归属、临时冻结仓库卡片，
    状态显示「系统剪贴板」，内容框只同步系统剪贴板
  · 仓库：彩色主题卡片（流式排列，可拖拽改序）
  · 单击卡片：复制内容 + 选中 + 进入修改（填回录入区）
  · 再点同一张：只复制，不重刷表单（避免抖动）
  · 有内容且没写主题时，保存按钮显示「替换内容」；点它变成「替换中……」，再点一张已有卡才替换该卡内容。写了主题则点保存成为新卡
  · 右键卡片：删除
"""

from utils import hotkey_map as hkmap
from pages.hotkey_settings import ShortcutLink
import os
import re
import sys
import json
import ctypes
from datetime import datetime

try:
    import ctypes.wintypes as _wintypes
except Exception:  # pragma: no cover
    _wintypes = None

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from styles.style_all import (
    PAGE_COLUMN_GAP, PAGE_ROW_GAP, add_page_divider,
    theme, tk, apply_btn_download, make_card,
    sp,
)
from styles.side_nav_icons import paint_side_nav_icon
from styles.tool_widgets import ToolSwitch
from utils.logger import get_logger

from PyQt5 import sip
from PyQt5.QtCore import (
    Qt, QTimer, QPoint, QRect, QRectF, QSize, QMimeData, QEvent, QPointF,
    QAbstractNativeEventFilter, QCoreApplication, QObject, pyqtSignal, pyqtProperty,
    QPropertyAnimation, QEasingCurve,
)
from PyQt5.QtGui import (
    QFont, QFontMetrics, QColor, QDrag, QPixmap, QPainter, QPainterPath, QPen, QBrush,
    QIcon, QCursor, QLinearGradient, QRadialGradient,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QAbstractButton,
    QListView, QLineEdit, QTextEdit, QScrollArea, QFrame, QMessageBox,
    QSizePolicy, QApplication, QLayout, QButtonGroup, QAbstractScrollArea,
    QGraphicsOpacityEffect, QStyledItemDelegate, QToolTip,
)

log = get_logger(__name__)

# 色块基准边长（旧圆点 22px）；录入圆点 = 一半×1.5，筛选圆 = 30%/70%
_SWATCH_BASE = 22

# ── 路径 ─────────────────────────────────────────────────────────────────────
def _paste_record_file() -> str:
    try:
        from utils.app_paths import records_file
        return records_file("paste_helper.txt")
    except Exception:
        root = os.path.dirname(_HERE) if os.path.basename(_HERE).lower() == "pages" else _HERE
        return os.path.join(root, "records", "paste_helper.txt")


# 兼容旧引用：模块加载时定一次路径；写盘前也会再取
RECORD_FILE = _paste_record_file()

# 七种常用色：红、橙、黄、绿、青、蓝、紫
CARD_COLORS = [
    ("#ef4444", "红"),
    ("#f97316", "橙"),
    ("#eab308", "黄"),
    ("#22c55e", "绿"),
    ("#06b6d4", "青"),
    ("#3b82f6", "蓝"),
    ("#a855f7", "紫"),
]
DEFAULT_COLOR = CARD_COLORS[0][0]

# 「已复制」提示里的操作说明（单独一行，在主题上方）
_PASTE_SAVE_HINT = "填主题保存，留空可替换"
# 没有新状态时也占着这一行，避免提示出现时把下面的内容顶下去。
_PASTE_IDLE_HINT = "点右侧卡片载入，编辑后保存"
_HINT_FONT_PX = 14
# 与 ui_main._HISTORY_COPY_MIME 相同。带上后，第一行复制记录不记这一次。
_HISTORY_COPY_MIME = "application/x-desktop-assistant-history-copy"

# 卡片尺寸：一排稳放 4 个汉字，可排两行（固定，不随悬停变化）
# 边距须与 ThemeCard 内 layout margins 一致，否则会少算可用字宽
_CARD_MARGIN_X = 4
_CARD_MARGIN_Y = 2


def _card_font() -> QFont:
    """粘贴卡标题字体：14px / 600。"""
    f = QFont("微软雅黑", 10)
    f.setPixelSize(14)
    f.setWeight(QFont.DemiBold)
    return f


def _card_line_height() -> int:
    """标题行高：默认行距再收 2px（同提示词编辑器 _VTitle 的做法）。"""
    return max(10, int(QFontMetrics(_card_font()).lineSpacing()) - 2)


def _card_metrics():
    fm = QFontMetrics(_card_font())
    # 以四个汉字和两侧内边距确定最小列宽，剩余空间由布局平分。
    text_w = max(fm.horizontalAdvance("汉字汉字"), fm.boundingRect("汉字汉字").width())
    text_h = _card_line_height() * 2
    w = text_w + _CARD_MARGIN_X * 2 + 5
    h = text_h + _CARD_MARGIN_Y * 2
    return max(86, w), max(50, h)

MIME_CARD_ID = "application/x-paste-helper-card-id"
DRAG_THRESHOLD = 8  # 像素，超过才算拖拽，避免误触

# ── 全局热键：Ctrl+Alt+1 加入 / Ctrl+Alt+2 减去 / Ctrl+Alt+3 互换 ──
# 与截图/速存同一路：Windows RegisterHotKey + nativeEventFilter。
# 不用 keyboard 库（Qt 卸载期会 access violation）。
# 热键 id 避开速存 0x1002–0x1006、截图 0x1010。
# 不能只用 Shift+数字：RegisterHotKey 会全局吞掉该组合，
# 美式/中文键盘上 Shift+1=!、Shift+2=@、Shift+3=#，整个系统都打不出来。
# 也不用 Ctrl+Shift（中文输入法切语言）或 Ctrl+1（浏览器切标签）。
_PASTE_HK_ADD = 0x1020
_PASTE_HK_SUB = 0x1021
_PASTE_HK_SWAP = 0x1022
_PASTE_HK_SPEC = (
    (_PASTE_HK_ADD, 0x31, 1),
    (_PASTE_HK_SUB, 0x32, 2),
    (_PASTE_HK_SWAP, 0x33, 3),
)
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_NOREPEAT = 0x4000
_PASTE_HK_MODS = _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT
# 用法和快捷键在同一行显示。
_ASSIST_BTN_TEXT = {
    1: ("加入", "追加到末尾"),
    2: ("减去", "从剪贴板去掉"),
    3: ("互换", "和剪贴板对调"),
}
_ASSIST_HISTORY_LIMIT = 5
_VK_CONTROL, _VK_C, _VK_V = 0x11, 0x43, 0x56
_VK_SHIFT, _VK_LSHIFT, _VK_RSHIFT = 0x10, 0xA0, 0xA1
_VK_MENU = 0x12
_KEYEVENTF_KEYUP = 0x0002
_WM_HOTKEY = 0x0312
_WM_COPY, _WM_PASTE = 0x0301, 0x0303
_HK_RETRY_MS = (300, 700, 1500, 3000)
_COPIED_TITLE_COLOR = "#22c55e"
_WARN_TITLE_COLOR = "#f59e0b"
_ERR_TITLE_COLOR = "#ef4444"

try:
    from utils.pre_download import PLAT_LABEL as _PLAT_HINT_NAME
except Exception:
    _PLAT_HINT_NAME = {
        "douyin": "抖音",
        "qishui": "汽水音乐",
        "bilibili": "B站",
        "youtube": "YouTube",
        "jimeng": "即梦",
        "liblib": "LibTV",
        "xvideos": "XVideos",
        "pornhub": "Pornhub",
        "missav": "MissAV",
        "xcom": "x.com",
        "ehentai": "e-hentai",
        "pixiv": "Pixiv",
        "hitomi": "hitomi.la",
        "nhentai": "nhentai.net",
    }

try:
    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
except Exception:  # pragma: no cover
    _USER32 = None
try:
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
except Exception:  # pragma: no cover
    _KERNEL32 = None

_CF_UNICODETEXT = 13
if _USER32 is not None:
    try:
        _USER32.GetClipboardData.restype = ctypes.c_void_p
        _USER32.GetClipboardData.argtypes = [ctypes.c_uint]
        _USER32.OpenClipboard.argtypes = [ctypes.c_void_p]
        _USER32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
    except Exception:
        pass
if _KERNEL32 is not None:
    try:
        _KERNEL32.GlobalLock.restype = ctypes.c_void_p
        _KERNEL32.GlobalLock.argtypes = [ctypes.c_void_p]
        _KERNEL32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    except Exception:
        pass


def _win_register_hotkey(hotkey_id: int, vk: int, mods: int = 0):
    if _USER32 is None:
        return False, -1
    try:
        ok = bool(_USER32.RegisterHotKey(None, int(hotkey_id), int(mods), int(vk)))
    except Exception:
        return False, -1
    if ok:
        return True, 0
    try:
        return False, int(ctypes.get_last_error() or 0)
    except Exception:
        return False, 0


def _win_unregister_hotkey(hotkey_id: int) -> None:
    if _USER32 is None:
        return
    try:
        _USER32.UnregisterHotKey(None, int(hotkey_id))
    except Exception:
        pass


def _clip_seq() -> int:
    if _USER32 is None:
        return 0
    try:
        return int(_USER32.GetClipboardSequenceNumber() or 0)
    except Exception:
        return 0


def _unstick_modifiers() -> None:
    """热键触发时 Shift 仍按着，不松开就发不出 Ctrl+C。"""
    if _USER32 is None:
        return
    for vk in (_VK_SHIFT, _VK_LSHIFT, _VK_RSHIFT, _VK_CONTROL, _VK_MENU):
        try:
            if _USER32.GetAsyncKeyState(vk) & 0x8000:
                _USER32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
        except Exception:
            pass


def _keybd(vk: int, up: bool = False) -> None:
    if _USER32 is None:
        return
    try:
        _USER32.keybd_event(int(vk), 0, _KEYEVENTF_KEYUP if up else 0, 0)
    except Exception:
        pass


def _send_ctrl(vk: int) -> None:
    _keybd(_VK_CONTROL, False)
    _keybd(vk, False)
    _keybd(vk, True)
    _keybd(_VK_CONTROL, True)


def _focused_hwnd():
    if _USER32 is None or _wintypes is None:
        return 0
    try:
        fg = _USER32.GetForegroundWindow()
    except Exception:
        return 0
    try:
        class _GUITHREADINFO(ctypes.Structure):
            _fields_ = (
                ("cbSize", _wintypes.DWORD),
                ("flags", _wintypes.DWORD),
                ("hwndActive", _wintypes.HWND),
                ("hwndFocus", _wintypes.HWND),
                ("hwndCapture", _wintypes.HWND),
                ("hwndMenuOwner", _wintypes.HWND),
                ("hwndMoveSize", _wintypes.HWND),
                ("hwndCaret", _wintypes.HWND),
                ("rcCaret", _wintypes.RECT),
            )
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        tid = _USER32.GetWindowThreadProcessId(fg, None)
        if _USER32.GetGUIThreadInfo(tid, ctypes.byref(gti)):
            return int(gti.hwndFocus or fg or 0)
        return int(fg or 0)
    except Exception:
        return int(fg or 0)


def _send_wm(msg: int) -> None:
    if _USER32 is None:
        return
    hwnd = _focused_hwnd()
    if not hwnd:
        return
    try:
        _USER32.SendMessageW(hwnd, int(msg), 0, 0)
    except Exception:
        pass


def _hwnd_is_self(hwnd) -> bool:
    if not hwnd or _USER32 is None or _wintypes is None:
        return False
    try:
        pid = _wintypes.DWORD(0)
        _USER32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        return int(pid.value) == os.getpid()
    except Exception:
        return False


def _decode_clipboard_bytes(raw: bytes) -> str:
    """text/plain 可能是 UTF-8 / UTF-16 / GBK，按这个顺序试。"""
    if not raw:
        return ""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16").rstrip("\x00")
    even = raw if len(raw) % 2 == 0 else (raw[:-1] if raw.endswith(b"\x00") else raw)
    if len(even) >= 4 and len(even) % 2 == 0:
        odd_zeros = sum(1 for i in range(1, min(len(even), 40), 2) if even[i] == 0)
        if odd_zeros >= 4:
            try:
                return even.decode("utf-16-le").rstrip("\x00")
            except UnicodeDecodeError:
                pass
    raw8 = raw.rstrip(b"\x00")
    if not raw8:
        return ""
    try:
        return raw8.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw8.decode("gb18030")
    except UnicodeDecodeError:
        return raw8.decode("utf-8", errors="replace")


def _clipboard_cf_unicode() -> str:
    """Windows CF_UNICODETEXT（UTF-16），避免把 UTF-8 当系统 ANSI 读成问号。"""
    if os.name != "nt" or _USER32 is None or _KERNEL32 is None:
        return ""
    if not _USER32.OpenClipboard(None):
        return ""
    try:
        if not _USER32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return ""
        handle = _USER32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _KERNEL32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            text = ctypes.wstring_at(ptr) or ""
        finally:
            _KERNEL32.GlobalUnlock(handle)
        return text.replace("\r\n", "\n").replace("\r", "\n")
    except Exception:
        return ""
    finally:
        try:
            _USER32.CloseClipboard()
        except Exception:
            pass


def _clipboard_qt_bytes() -> str:
    cb = QApplication.clipboard()
    if cb is None:
        return ""
    md = cb.mimeData()
    if md is None:
        return cb.text() or ""
    for fmt in (
        'application/x-qt-windows-mime;value="Unicode"',
        "text/plain;charset=utf-8",
        "UTF8_STRING",
        "text/plain",
    ):
        try:
            if not md.hasFormat(fmt):
                continue
            raw = bytes(md.data(fmt))
        except Exception:
            continue
        if not raw:
            continue
        try:
            text = _decode_clipboard_bytes(raw)
        except Exception:
            continue
        if text:
            return text.replace("\r\n", "\n").replace("\r", "\n")
    return (md.text() or "").replace("\r\n", "\n").replace("\r", "\n")


def _read_clipboard_text() -> str:
    """读剪贴板纯文本：先 Unicode，再按 UTF-8 解 text/plain。"""
    text = ""
    try:
        text = _clipboard_cf_unicode()
    except Exception:
        text = ""
    if text:
        return text
    try:
        return _clipboard_qt_bytes()
    except Exception:
        return ""


def _clone_mime(md) -> QMimeData:
    out = QMimeData()
    if md is None:
        return out
    try:
        for fmt in md.formats():
            if fmt != "application/x-qt-image":
                out.setData(fmt, md.data(fmt))
        if md.hasImage():
            out.setImageData(md.imageData())
    except Exception:
        try:
            if md.hasText():
                out.setText(md.text() or "")
        except Exception:
            pass
    return out


def _normalize_sel_text(text: str) -> str:
    """QTextEdit.selectedText 用 U+2029 当换行。"""
    if not text:
        return ""
    return (
        text.replace("\u2029", "\n")
        .replace("\u2028", "\n")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )


def _clip_add(a: str, b: str) -> str:
    a = a or ""
    b = b or ""
    if not a:
        return b
    if not b:
        return a
    if a.endswith(b):
        return a
    if a.endswith(("\n", "\r", " ", "\t")) or b.startswith(("\n", "\r", " ", "\t")):
        return a + b
    return a + "\n" + b


def _clip_sub(a: str, b: str):
    """从 A 去掉 B。返回 (结果, 是否找到)。"""
    a = a or ""
    b = b or ""
    if not b:
        return a, False
    if b in a:
        return a.replace(b, ""), True
    bs = b.strip()
    if bs and bs in a:
        return a.replace(bs, ""), True
    return a, False


def _local_selected_text() -> str:
    w = QApplication.focusWidget()
    if w is None:
        return ""
    try:
        if isinstance(w, QTextEdit):
            return _normalize_sel_text(w.textCursor().selectedText() or "")
        if isinstance(w, QLineEdit):
            return _normalize_sel_text(w.selectedText() or "")
    except Exception:
        return ""
    return ""


def _replace_local_selection(text: str) -> bool:
    w = QApplication.focusWidget()
    if w is None:
        return False
    try:
        if isinstance(w, QTextEdit):
            cur = w.textCursor()
            if not cur.hasSelection():
                return False
            cur.insertText(text or "")
            return True
        if isinstance(w, QLineEdit):
            if not w.hasSelectedText():
                return False
            w.insert(text or "")
            return True
    except Exception:
        return False
    return False


class _PasteHotkeyBridge(QObject):
    """把 WM_HOTKEY 从 native filter 转到 Qt 主线程槽。"""
    fired = pyqtSignal(int)


class _PasteHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hid_to_op: dict, bridge: _PasteHotkeyBridge):
        super().__init__()
        self._map = {int(k): int(v) for k, v in (hid_to_op or {}).items()}
        self._bridge = bridge

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType not in ("windows_generic_MSG", "windows_dispatcher_MSG"):
                return False, 0
            if _wintypes is None:
                return False, 0
            msg = _wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY:
                op = self._map.get(int(msg.wParam))
                if op:
                    self._bridge.fired.emit(op)
                    return True, 0
        except Exception:
            log.exception("粘贴助手热键消息过滤失败")
        return False, 0


def _tok(name, fallback):
    try:
        v = tk(name)
        return v if v else fallback
    except Exception:
        return fallback


def _transparent_bg(w: QWidget) -> QWidget:
    """中间层容器透明底：避免吃到全局 QWidget 画布色，与 GroupBox 功能区色不一致。"""
    w.setAttribute(Qt.WA_StyledBackground, True)
    w.setAutoFillBackground(False)
    w.setStyleSheet("background: transparent;")
    return w



_ICON_BTN = 28
_ICON_GLYPH = 16


def _clipboard_icon(size: int, color: str) -> QIcon:
    """线框剪贴板（复制）。"""
    size = max(12, int(size))
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    s = float(size)
    pen = QPen(QColor(color), max(1.3, s * 0.09))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(s * 0.20, s * 0.28, s * 0.60, s * 0.58), s * 0.08, s * 0.08)
    p.drawRoundedRect(QRectF(s * 0.33, s * 0.12, s * 0.34, s * 0.22), s * 0.06, s * 0.06)
    p.drawLine(QPointF(s * 0.34, s * 0.50), QPointF(s * 0.66, s * 0.50))
    p.drawLine(QPointF(s * 0.34, s * 0.64), QPointF(s * 0.58, s * 0.64))
    p.end()
    return QIcon(pm)


def _trash_icon(size: int, color: str) -> QIcon:
    """线框垃圾桶（删除）。"""
    size = max(12, int(size))
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    s = float(size)
    pen = QPen(QColor(color), max(1.4, s * 0.09))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawLine(QPointF(s * 0.26, s * 0.32), QPointF(s * 0.74, s * 0.32))
    p.drawLine(QPointF(s * 0.38, s * 0.32), QPointF(s * 0.38, s * 0.22))
    p.drawLine(QPointF(s * 0.62, s * 0.32), QPointF(s * 0.62, s * 0.22))
    p.drawLine(QPointF(s * 0.34, s * 0.22), QPointF(s * 0.66, s * 0.22))
    p.drawLine(QPointF(s * 0.30, s * 0.32), QPointF(s * 0.34, s * 0.80))
    p.drawLine(QPointF(s * 0.70, s * 0.32), QPointF(s * 0.66, s * 0.80))
    p.drawLine(QPointF(s * 0.34, s * 0.80), QPointF(s * 0.66, s * 0.80))
    p.end()
    return QIcon(pm)


def _history_arrow(redo: bool, color: str) -> QPixmap:
    pixmap = QPixmap(18, 18)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if redo:
        painter.translate(18, 0)
        painter.scale(-1, 1)
    path = QPainterPath(QPointF(3, 7))
    path.lineTo(11, 7)
    path.cubicTo(16, 7, 16, 14, 11, 14)
    path.lineTo(7, 14)
    path.moveTo(6.5, 3.5)
    path.lineTo(3, 7)
    path.lineTo(6.5, 10.5)
    painter.drawPath(path)
    painter.end()
    return pixmap


def _icon_action_btn(object_name: str, icon: QIcon) -> QPushButton:
    b = QPushButton()
    b.setObjectName(object_name)
    b.setFixedSize(_ICON_BTN, _ICON_BTN)
    b.setIcon(icon)
    b.setIconSize(QSize(_ICON_GLYPH, _ICON_GLYPH))
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFlat(True)
    return b


# ── 存储 ─────────────────────────────────────────────────────────────────────
def _ensure_dir():
    global RECORD_FILE
    RECORD_FILE = _paste_record_file()
    os.makedirs(os.path.dirname(RECORD_FILE), exist_ok=True)


def _normalize_record(r: dict) -> dict:
    if "theme" not in r and "title" in r:
        r["theme"] = r.get("title") or ""
    if "color" not in r or not r.get("color"):
        r["color"] = DEFAULT_COLOR
    if "order" not in r:
        r["order"] = 0
    return r


_RECORD_CACHE = {"path": None, "mark": None, "records": None}


def _record_file_mark(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)), st.st_size)


def _load_records() -> list:
    path = RECORD_FILE
    mark = _record_file_mark(path)
    if mark is None:
        _RECORD_CACHE["path"] = path
        _RECORD_CACHE["mark"] = None
        _RECORD_CACHE["records"] = []
        return []
    if _RECORD_CACHE["path"] == path and _RECORD_CACHE["mark"] == mark and _RECORD_CACHE["records"] is not None:
        return [dict(r) for r in _RECORD_CACHE["records"]]
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(_normalize_record(json.loads(line)))
            except json.JSONDecodeError:
                continue
    # 旧数据无 order：按原文件顺序编号
    if records and all(int(r.get("order") or 0) == 0 for r in records):
        for i, r in enumerate(records):
            r["order"] = i
    _RECORD_CACHE["path"] = path
    _RECORD_CACHE["mark"] = mark
    _RECORD_CACHE["records"] = [dict(r) for r in records]
    return records


def _save_records(records: list):
    """原子写入 paste_helper.txt（写 .tmp 再 replace，避免半截损坏）。"""
    _ensure_dir()
    tmp = RECORD_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, RECORD_FILE)
    _RECORD_CACHE["path"] = RECORD_FILE
    _RECORD_CACHE["mark"] = _record_file_mark(RECORD_FILE)
    _RECORD_CACHE["records"] = [dict(r) for r in records]


def _sorted_by_order(records: list) -> list:
    return sorted(records, key=lambda r: int(r.get("order") or 0))


def _reindex(records: list) -> list:
    """按当前列表顺序重写 order：0..n-1"""
    for i, r in enumerate(records):
        r["order"] = i
    return records


# ── 流式布局 ─────────────────────────────────────────────────────────────────
class FlowLayout(QLayout):
    """
    卡片自动换行。

    注意：minimumSize / sizeHint 只按「单张卡片」算，绝不按
    heightForWidth(窄宽度) 把所有卡片竖着叠起来的高度上报——
    否则会一路顶到顶层窗口，把 minimumHeight 越撑越大，窗口再也缩不小
   （主程序里 wordWrap / FlowLayout 踩过的同类坑）。
    """

    def __init__(self, parent=None, margin=0, h_spacing=10, v_spacing=10):
        super().__init__(parent)
        self._h = h_spacing
        self._v = v_spacing
        self._items = []
        if parent is not None:
            self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._layout(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._layout(rect, False)

    def sizeHint(self):
        # 给滚动区一个「单行高度」的合理提示，不把整列卡片高度上报
        return self.minimumSize()

    def minimumSize(self):
        # 只取子项中最大的那一个，不累加、不按窄宽叠高
        s = QSize(0, 0)
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
            s = s.expandedTo(it.sizeHint())
        if s.width() <= 0 or s.height() <= 0:
            cw, ch = _card_metrics()
            s = QSize(cw, ch)
        l, t, r, b = self.getContentsMargins()
        return s + QSize(l + r, t + b)

    def _layout(self, rect, test_only):
        l, t, r, b = self.getContentsMargins()
        effective = rect.adjusted(l, t, -r, -b)
        if not self._items:
            return t + b
        if isinstance(self._items[0].widget(), QLabel):
            empty = self._items[0]
            if not test_only:
                empty.setGeometry(effective)
            return empty.minimumSize().height() + t + b
        width, height = _card_metrics()
        if effective.width() <= 0:
            return height + t + b
        span = effective.width() + self._h
        cols = max(1, span // (width + self._h))
        rows = (len(self._items) + cols - 1) // cols
        if not test_only:
            for i, item in enumerate(self._items):
                row, col = divmod(i, cols)
                x = col * span // cols
                cell = (col + 1) * span // cols - x - self._h
                item.setGeometry(QRect(effective.x() + x, effective.y() + row * (height + self._v),
                                       cell, height))
        return rows * height + (rows - 1) * self._v + t + b


# ── 颜色工具 ─────────────────────────────────────────────────────────────────
def _lighten(hex_color: str, factor: float = 0.14) -> str:
    c = QColor(hex_color)
    return QColor(
        min(255, int(c.red() + (255 - c.red()) * factor)),
        min(255, int(c.green() + (255 - c.green()) * factor)),
        min(255, int(c.blue() + (255 - c.blue()) * factor)),
    ).name()


# ── 自绘色块：录入圆点 / 筛选圆点 ─────────────────────────────────────────────
class EntrySwatch(QAbstractButton):
    """录入区色块：圆点；边长 = 旧圆点一半 × 1.5。

    选中态：圆点略放大 + 高对比描边（亮色用深环，避免白边在浅底上「变小」）。
    """

    # 旧基准 22 的一半 = 11，再 ×1.5 → 17
    SIZE = max(12, int(round((_SWATCH_BASE // 2) * 1.5)))  # 17
    # 槽位留足选中放大与描边，避免裁切
    SLOT = SIZE + 12  # 29

    def __init__(self, color_hex: str, parent=None):
        super().__init__(parent)
        self._color = color_hex
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(self.SLOT, self.SLOT)
        self.setProperty("swatch", color_hex)
        # 透明底：圆点外四角不套全局 QWidget 画布色
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        checked = self.isChecked()
        hover = self.underMouse()
        # 选中略放大（约 +12%），悬停略抬一点；描边画在外侧不吃填充面积
        if checked:
            scale = 1.14
        elif hover:
            scale = 1.06
        else:
            scale = 1.0
        half = self.SIZE / 2.0 * scale
        if checked:
            ring = QColor("#ffffff" if theme.is_dark else "#0f172a")
        else:
            ring = QColor(255,255,255,190 if hover else 45)
        p.setPen(QPen(ring, 2 if checked else 1))
        p.setBrush(QColor(self._color))
        p.drawEllipse(QRectF(cx-half, cy-half, 2*half, 2*half))
        p.end()

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


class CircleFilterSwatch(QAbstractButton):
    """
    仓库筛选色块：槽位固定，避免布局抖动。
    保持固定点击区域，为右侧搜索和计数留出宽度。
    """

    SLOT = 22
    R_OFF = 0.46
    R_ON = 0.70

    def __init__(self, color_hex: str, parent=None):
        super().__init__(parent)
        self._color = color_hex
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(self.SLOT, self.SLOT)
        self.setProperty("swatch", color_hex)
        # 透明底：圆外槽位不套全局 QWidget 画布色
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        checked = self.isChecked()
        ratio = self.R_ON if checked else self.R_OFF
        d = self.SLOT * ratio
        x = (self.width() - d) / 2.0
        y = (self.height() - d) / 2.0
        p.setBrush(QBrush(QColor(self._color)))

        is_dark = True
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            pass

        if checked:
            # 亮色用深环，避免白边在浅底上「削小」选中圆
            ring = QColor("#ffffff") if is_dark else QColor("#0f172a")
            pen = QPen(ring, 2.0)
        elif self.underMouse():
            if is_dark:
                pen = QPen(QColor(255, 255, 255, 200), 1.4)
            else:
                pen = QPen(QColor(15, 23, 42, 140), 1.4)
        else:
            if is_dark:
                pen = QPen(QColor(255, 255, 255, 60), 1.0)
            else:
                pen = QPen(QColor(15, 23, 42, 50), 1.0)
        p.setPen(pen)
        p.drawEllipse(QRectF(x, y, d, d))
        p.end()

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


# ── 录入区：七色选色条 ───────────────────────────────────────────────────────
class ColorPickerBar(QWidget):
    """七色圆点，单选。边长约为旧圆点一半 × 1.5。"""

    colorChanged = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        _transparent_bg(self)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._color = DEFAULT_COLOR

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.setSpacing(0)

        lay = QHBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)

        for i, (hex_c, name) in enumerate(CARD_COLORS):
            btn = EntrySwatch(hex_c)
            self._group.addButton(btn, i)
            lay.addWidget(btn, 0, Qt.AlignVCenter)

        lay.addStretch(1)
        wrap.addLayout(lay)
        self._group.buttonClicked.connect(self._on_clicked)
        first = self._group.button(0)
        if first:
            first.setChecked(True)

    def _on_clicked(self, btn):
        self._color = btn.property("swatch") or DEFAULT_COLOR
        self.colorChanged.emit(self._color)
        # 圆点自绘，勾选态在 paintEvent 里读 isChecked()
        for b in self._group.buttons():
            b.update()

    def color(self) -> str:
        return self._color or DEFAULT_COLOR

    def set_color(self, color: str):
        color = (color or DEFAULT_COLOR).lower()
        matched = False
        for b in self._group.buttons():
            hex_c = (b.property("swatch") or "").lower()
            if hex_c == color:
                b.setChecked(True)
                self._color = b.property("swatch")
                matched = True
            else:
                b.setChecked(False)
        if not matched:
            b0 = self._group.button(0)
            if b0:
                b0.setChecked(True)
                self._color = DEFAULT_COLOR
        for b in self._group.buttons():
            b.update()


# ── 仓库区：七色快速过滤（支持多色同时选中）────────────────────────────────
class ColorFilterBar(QWidget):
    """
    [筛选/取消] + 七色圆点（可多选）。
    · 无文字标签；按钮文案：无色选中时「筛选」，有色选中时「取消」
    · 点「取消」：清空所有颜色筛选
    · 选中后圆点放大，槽位尺寸不变
    """

    def __init__(self, on_change, parent=None):
        super().__init__(parent)
        _transparent_bg(self)
        self._on_change = on_change
        self._swatches = []  # CircleFilterSwatch 列表

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)

        self.btn_action = QPushButton("筛选")
        self.btn_action.setFixedHeight(26)
        self.btn_action.setMinimumWidth(52)
        self.btn_action.setCursor(Qt.PointingHandCursor)
        self.btn_action.setObjectName("ColorFilterAction")
        self.btn_action.clicked.connect(self._on_action_clicked)
        lay.addWidget(self.btn_action)

        for hex_c, name in CARD_COLORS:
            btn = CircleFilterSwatch(hex_c)
            btn.clicked.connect(self._on_swatch_clicked)
            self._swatches.append(btn)
            lay.addWidget(btn)

        lay.addStretch(1)
        self._sync_action_btn()

    def _action_qss(self, active: bool) -> str:
        """active=True 表示当前有颜色筛选，按钮显示「取消」。"""
        if active:
            return f"""
                QPushButton#ColorFilterAction {{
                    background: rgba(240,165,66,0.16);
                    border: 1px solid rgba(240,165,66,0.50);
                    border-radius: 6px;
                    color: {_tok('warn', '#f0a542')};
                    font-size: 12px;
                    font-weight: 700;
                    padding: 0 10px;
                }}
                QPushButton#ColorFilterAction:hover {{
                    background: rgba(240,165,66,0.28);
                }}
            """
        # 未筛选：半透明底，跟功能区同色系，不套全局画布色
        return f"""
            QPushButton#ColorFilterAction {{
                background: {_tok('hover_veil', 'rgba(255,255,255,0.05)')};
                border: 1px solid {_tok('border_soft', 'rgba(255,255,255,0.18)')};
                border-radius: 6px;
                color: {_tok('text_mut', '#9fb0d7')};
                font-size: 12px;
                font-weight: 600;
                padding: 0 10px;
            }}
            QPushButton#ColorFilterAction:hover {{
                background: {_tok('row_bg', 'rgba(255,255,255,0.09)')};
            }}
        """

    def selected_colors(self) -> list:
        """当前勾选的颜色 hex 列表（可多个）。"""
        return [
            b.property("swatch")
            for b in self._swatches
            if b.isChecked() and b.property("swatch")
        ]

    def _sync_action_btn(self):
        colors = self.selected_colors()
        active = len(colors) > 0
        self.btn_action.setText("取消" if active else "筛选")
        self.btn_action.setStyleSheet(self._action_qss(active))
        for b in self._swatches:
            b.update()

    def _emit(self):
        if callable(self._on_change):
            self._on_change(self.selected_colors())

    def _on_swatch_clicked(self):
        # 多选：每个色块独立勾选/取消，不互斥
        self._sync_action_btn()
        self._emit()

    def _on_action_clicked(self):
        if self.selected_colors():
            # 「取消」：清空所有颜色筛选
            self.clear()
            self._emit()
        # 无筛选时点「筛选」：无需操作（靠点色块开始筛）

    def clear(self):
        for b in self._swatches:
            b.setChecked(False)
            b.update()
        self._sync_action_btn()


# ── 主题卡片 ─────────────────────────────────────────────────────────────────
def _wrap_card_text(text: str, fm, width: int) -> list:
    """把标题按宽度逐字换行（最多两行，超出由卡片高度裁掉）。"""
    width = max(8, int(width))
    lines = []
    cur = ""
    for ch in (text or ""):
        trial = cur + ch
        if not cur or fm.horizontalAdvance(trial) <= width:
            cur = trial
        else:
            lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    return lines


class _CardTitle(QWidget):
    """粘贴卡标题：最多两行自动换行；行距比默认收 2px；配色走主题文字色
    （参考「图片处理 → 提高清晰度」的文字）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._fg = QColor("#d7def7")

    def set_title(self, text: str):
        self._text = (text or "").strip()
        self.update()
        self.updateGeometry()

    def set_color(self, color: str):
        try:
            c = QColor(color)
            if c.isValid():
                self._fg = c
        except Exception:
            pass
        self.update()

    def sizeHint(self):
        return QSize(4, _card_line_height() * 2)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        f = _card_font()
        p.setFont(f)
        p.setPen(self._fg)
        fm = QFontMetrics(f)
        step = _card_line_height()
        lines = _wrap_card_text(self._text, fm, self.width())[:2]
        if not lines:
            p.end()
            return
        total = step * len(lines)
        y0 = max(0, (self.height() - total) // 2)
        for i, ln in enumerate(lines):
            p.drawText(
                QRect(0, y0 + i * step, self.width(), step),
                Qt.AlignHCenter | Qt.AlignVCenter,
                ln,
            )
        p.end()


def _card_surface(color: str) -> str:
    tint = QColor(color)
    if not tint.isValid():
        tint = QColor(DEFAULT_COLOR)
    h, sat, v, _ = tint.getHsv()
    return QColor.fromHsv(h, round(sat * .88), round(v * .91)).name()


class ThemeCard(QFrame):
    """
    仓库卡片：只显示主题文字。
    · 单击 = 复制 + 进入修改
    · 拖拽 = 改顺序
    · 右键 = 删除
    热区：仅边框/亮度变化，尺寸始终不变。
    """

    def __init__(self, record, page, parent=None):
        super().__init__(parent)
        self._record = record
        self._page = page
        self._press_pos = None
        self._dragging = False
        self._selected = False

        self.setObjectName("ThemeCard")
        self.setAcceptDrops(True)
        self.setCursor(Qt.OpenHandCursor)
        # 等高卡片，列宽由仓库可用宽度决定。
        cw, ch = _card_metrics()
        self.setMinimumWidth(cw)
        self.setFixedHeight(ch)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        theme = (record.get("theme") or record.get("title") or "未命名").strip() or "未命名"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(_CARD_MARGIN_X, _CARD_MARGIN_Y, _CARD_MARGIN_X, _CARD_MARGIN_Y)
        lay.setSpacing(0)

        self.lbl_theme = _CardTitle()
        self.lbl_theme.set_title(theme)
        # 标题盖住整张卡。不接收鼠标，点击才落在卡片上，避免被当成点了空白而取消「替换中」
        self.lbl_theme.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.lbl_theme, 1)

        self._apply_style(record.get("color") or DEFAULT_COLOR, selected=False)
        self._watch_frozen = False

    def set_watch_frozen(self, frozen: bool):
        """辅助粘贴查看中：卡片还在，但不能点、拖、删。"""
        frozen = bool(frozen)
        self._watch_frozen = frozen
        if frozen:
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(0.4)
            self.setGraphicsEffect(effect)
            self.setCursor(Qt.ForbiddenCursor)
        else:
            self.setGraphicsEffect(None)
            self.setCursor(Qt.OpenHandCursor)

    def record_id(self):
        return self._record.get("id")

    def set_selected(self, selected: bool):
        # 状态未变则跳过：避免重复 setStyleSheet 引发卡片/流式布局闪动
        if self._selected == selected:
            return
        self._selected = selected
        self._apply_style(self._record.get("color") or DEFAULT_COLOR, selected=selected)

    def _apply_style(self, color: str, selected: bool = False):
        color = _card_surface(color)
        hover = _lighten(color, 0.10)
        # 边框始终同宽，只改颜色——选中时若宽度切换，流式排布会抖一下
        if selected:
            border = "#ffffff"
            hover_border = "#ffffff"
        else:
            border = "rgba(255,255,255,0.14)"
            hover_border = "rgba(255,255,255,0.55)"
        border_w = 2
        # 注意：hover 不改变 width/height/padding/margin，只改颜色与边框色
        self.setStyleSheet(f"""
            QFrame#ThemeCard {{
                background-color: {color};
                border: {border_w}px solid {border};
                border-radius: 9px;
            }}
            QFrame#ThemeCard:hover {{
                background-color: {hover};
                border: {border_w}px solid {hover_border};
            }}
        """)
        try:
            self.lbl_theme.set_color("#ffffff")
        except Exception:
            self.lbl_theme.set_color("#ffffff")

    def mousePressEvent(self, e):
        if getattr(self, "_watch_frozen", False):
            e.accept()
            return
        if e.button() == Qt.LeftButton:
            self._press_pos = e.pos()
            self._dragging = False
            self.setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        elif e.button() == Qt.RightButton:
            self._page._delete(self._record)
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if getattr(self, "_watch_frozen", False):
            return
        if not (e.buttons() & Qt.LeftButton) or self._press_pos is None:
            return
        if (e.pos() - self._press_pos).manhattanLength() < DRAG_THRESHOLD:
            return
        self._dragging = True
        self._start_drag()

    def mouseReleaseEvent(self, e):
        if getattr(self, "_watch_frozen", False):
            e.accept()
            return
        self.setCursor(Qt.OpenHandCursor)
        if e.button() == Qt.LeftButton and not self._dragging:
            # 单击：复制 + 选中 + 进入录入区编辑
            self._page._click_card(self._record)
        self._press_pos = None
        self._dragging = False
        super().mouseReleaseEvent(e)

    def _start_drag(self):
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_CARD_ID, str(self.record_id()).encode("utf-8"))
        drag.setMimeData(mime)

        # 半透明拖影（尺寸与卡片一致，不放大）
        pix = QPixmap(self.size())
        pix.fill(Qt.transparent)
        self.render(pix)
        painter = QPainter(pix)
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.fillRect(pix.rect(), QColor(0, 0, 0, 170))
        painter.end()
        drag.setPixmap(pix)
        drag.setHotSpot(self._press_pos if self._press_pos else QPoint(self.width() // 2, self.height() // 2))

        # 拖拽结束后可能仍会收到 release，保持 _dragging 避免误触发单击复制
        drag.exec_(Qt.MoveAction)
        self._dragging = True

    def dragEnterEvent(self, e):
        if getattr(self, "_watch_frozen", False):
            e.ignore()
            return
        if e.mimeData().hasFormat(MIME_CARD_ID):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if getattr(self, "_watch_frozen", False):
            e.ignore()
            return
        if e.mimeData().hasFormat(MIME_CARD_ID):
            e.acceptProposedAction()
            try:
                host = self._page.cards_host
                src_id = bytes(e.mimeData().data(MIME_CARD_ID)).decode("utf-8")
                if src_id == str(self.record_id()):
                    # 悬停在自身：不显示插入线（放下也是 no-op）
                    host.clear_drop_line()
                else:
                    host.show_drop_line_for_card(self, e.pos().x() > self.width() / 2)
            except Exception:
                pass
        else:
            e.ignore()

    def dropEvent(self, e):
        if getattr(self, "_watch_frozen", False):
            e.ignore()
            return
        if not e.mimeData().hasFormat(MIME_CARD_ID):
            e.ignore()
            return
        src_id = bytes(e.mimeData().data(MIME_CARD_ID)).decode("utf-8")
        tgt_id = str(self.record_id())
        if src_id and src_id != tgt_id:
            # 放到目标卡片的左/右半：决定插在前还是后
            insert_after = e.pos().x() > self.width() / 2
            self._page._reorder_cards(src_id, tgt_id, insert_after=insert_after)
        try:
            self._page.cards_host.clear_drop_line()
        except Exception:
            pass
        e.acceptProposedAction()


# ── 卡片容器（空白处也可接住拖放）────────────────────────────────────────────
class CardsDropHost(QWidget):
    def __init__(self, page, parent=None):
        super().__init__(parent)
        self._page = page
        self.setAcceptDrops(True)
        self.setObjectName("RecordsContainer")
        _transparent_bg(self)
        # 不把卡片总高度/总宽度当成窗口最小尺寸（交给外层 QScrollArea 滚动）
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        # 拖拽重排时显示的白色预插入线（QRect；None = 不显示）
        self._drop_line = None

    def minimumSizeHint(self):
        # 阻断 FlowLayout.heightForWidth 把「竖着叠满」的高度传给主窗口
        cw, ch = _card_metrics()
        return QSize(cw, ch)

    def sizeHint(self):
        lay = self.layout()
        if lay is not None and lay.hasHeightForWidth():
            w = max(self.width(), self.minimumSizeHint().width())
            return QSize(w, lay.heightForWidth(w))
        return self.minimumSizeHint()

    def _card_at(self, pos):
        w = self.childAt(pos)
        while w is not None and w is not self:
            if isinstance(w, ThemeCard):
                return w
            w = w.parentWidget()
        return None

    # ── 拖拽白色预插入线 ─────────────────────────────────────
    def _set_drop_line(self, rect):
        self._drop_line = rect
        self.update()

    def clear_drop_line(self):
        if self._drop_line is not None:
            self._drop_line = None
            self.update()

    def _flow_spacing(self) -> int:
        """卡片横向间距（跟随仓库 FlowLayout 的 h_spacing）。"""
        try:
            return int(getattr(self.layout(), "_h", None) or 4)
        except Exception:
            return 4

    def show_drop_line_for_card(self, card, after: bool):
        """在某张卡片前/后显示白色竖线，线放在与相邻卡缝隙的正中间。"""
        g = card.geometry()
        if not g.isValid() or g.isEmpty():
            self.clear_drop_line()
            return
        sp = self._flow_spacing()
        # after → 右边缘进半个间距；before → 左边缘进半个间距（落点相同，线居中在缝隙里）
        x = g.right() + sp // 2 if after else g.left() - sp // 2 - 1
        self._set_drop_line(QRect(x, g.top(), 2, g.height()))

    def _end_card_geom(self):
        """流程末尾卡片（最后一行右下角）的 geometry；无卡片返回 None。"""
        best = None
        for c in self.findChildren(ThemeCard):
            g = c.geometry()
            if not g.isValid() or g.isEmpty():
                continue
            if (
                best is None
                or g.bottom() > best.bottom()
                or (g.bottom() == best.bottom() and g.right() > best.right())
            ):
                best = g
        return best

    def show_drop_line(self, pos, src_id=None):
        """按鼠标位置计算插入线：在卡片左/右半 → 插其前/后；空白 → 插到末尾。
        没有有效插入位置（悬停源卡片自身 / 源卡片已在末尾）时隐藏。"""
        card = self._card_at(pos)
        if card is not None:
            if src_id is not None and src_id == str(card.record_id()):
                self.clear_drop_line()
                return
            self.show_drop_line_for_card(card, pos.x() > card.geometry().center().x())
            return
        end = self._end_card_geom()
        if end is None:
            self.clear_drop_line()
            return
        if src_id is not None:
            end_card = None
            for c in self.findChildren(ThemeCard):
                if c.geometry() == end:
                    end_card = c
                    break
            if end_card is not None and src_id == str(end_card.record_id()):
                # 源卡片本身已在末尾：插到末尾 = 无变化，不显示插入线
                self.clear_drop_line()
                return
        sp = self._flow_spacing()
        self._set_drop_line(QRect(end.right() + sp // 2, end.top(), 2, end.height()))

    def paintEvent(self, _e):
        super().paintEvent(_e)
        r = self._drop_line
        if r is None or r.width() <= 0 or r.height() <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(r, QColor(255, 255, 255))
        p.end()

    def mousePressEvent(self, e):
        # 仓库空白处左键 = 取消选中。查看系统剪贴板时仓库是冻住的。
        if getattr(self._page, "_assist_watch", False):
            e.accept()
            return
        if e.button() == Qt.LeftButton and self._card_at(e.pos()) is None:
            self._page._cancel_edit()
        super().mousePressEvent(e)

    def dragEnterEvent(self, e):
        if getattr(self._page, "_assist_watch", False):
            e.ignore()
            return
        if e.mimeData().hasFormat(MIME_CARD_ID):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if getattr(self._page, "_assist_watch", False):
            e.ignore()
            return
        if e.mimeData().hasFormat(MIME_CARD_ID):
            e.acceptProposedAction()
            src_id = bytes(e.mimeData().data(MIME_CARD_ID)).decode("utf-8")
            self.show_drop_line(e.pos(), src_id=src_id)
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self.clear_drop_line()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        if getattr(self._page, "_assist_watch", False):
            e.ignore()
            return
        if not e.mimeData().hasFormat(MIME_CARD_ID):
            e.ignore()
            return
        src_id = bytes(e.mimeData().data(MIME_CARD_ID)).decode("utf-8")
        card = self._card_at(e.pos())
        if card is not None:
            insert_after = e.pos().x() > card.geometry().center().x()
            self._page._reorder_cards(src_id, str(card.record_id()), insert_after=insert_after)
        else:
            self._page._reorder_to_end(src_id)
        self.clear_drop_line()
        e.acceptProposedAction()


class _AssistWatchButton(QAbstractButton):
    """辅助粘贴标题右侧：滑动开关。开=查看系统剪贴板。外观对齐侧栏开关。"""

    W, H = 36, 20

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setObjectName("AssistWatchBtn")
        on_color = "#22c55e"
        try:
            on_color = tk("ok") or on_color
        except Exception:
            pass
        self._on_c0 = QColor(on_color)
        self._on_c1 = QColor(on_color).darker(112)
        self._knob = 0.0
        self._anim = QPropertyAnimation(self, b"knobPos", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._slide)
        try:
            theme.changed.connect(self.update)
        except Exception:
            pass

    def getKnobPos(self):
        return self._knob

    def setKnobPos(self, v):
        self._knob = max(0.0, min(1.0, float(v)))
        self.update()

    knobPos = pyqtProperty(float, fget=getKnobPos, fset=setKnobPos)

    def _slide(self, on: bool):
        self._anim.stop()
        self._anim.setStartValue(self._knob)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        t = self._knob
        dark = True
        try:
            dark = bool(theme.is_dark)
        except Exception:
            pass
        track = QRectF(1.0, 2.0, w - 2.0, h - 4.0)
        radius = track.height() / 2.0
        if t < 0.02:
            if dark:
                base = QColor(255, 255, 255, 28)
                rim = QColor(255, 255, 255, 48)
            else:
                base = QColor(148, 163, 184, 90)
                rim = QColor(148, 163, 184, 140)
            p.setPen(QPen(rim, 1.0))
            p.setBrush(QBrush(base))
            p.drawRoundedRect(track, radius, radius)
        else:
            g = QLinearGradient(track.topLeft(), track.topRight())
            c0 = QColor(self._on_c0)
            c1 = QColor(self._on_c1)
            if t < 1.0:
                c0.setAlpha(int(80 + 175 * t))
                c1.setAlpha(int(80 + 175 * t))
            g.setColorAt(0, c0)
            g.setColorAt(1, c1)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawRoundedRect(track, radius, radius)
            hi = QLinearGradient(track.topLeft(), QPointF(track.left(), track.center().y()))
            hi.setColorAt(0, QColor(255, 255, 255, int(50 * t)))
            hi.setColorAt(1, QColor(255, 255, 255, 0))
            p.setBrush(QBrush(hi))
            p.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -track.height() * 0.35), radius, radius)

        pad = 3.0
        kn = h - 2.0 * pad
        x0 = pad
        x1 = w - pad - kn
        kx = x0 + (x1 - x0) * t
        knob = QRectF(kx, pad, kn, kn)
        sh = QRadialGradient(knob.center() + QPointF(0, 1), kn * 0.7)
        sh.setColorAt(0, QColor(0, 0, 0, 50))
        sh.setColorAt(1, QColor(0, 0, 0, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(sh))
        p.drawEllipse(knob.adjusted(-1, 0, 1, 2))
        kg = QLinearGradient(knob.topLeft(), knob.bottomLeft())
        kg.setColorAt(0, QColor("#FFFFFF"))
        kg.setColorAt(1, QColor("#F1F5F9"))
        p.setBrush(QBrush(kg))
        p.setPen(QPen(QColor(0, 0, 0, 28), 1.0))
        p.drawEllipse(knob)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 160)))
        p.drawEllipse(QRectF(kx + kn * 0.22, pad + kn * 0.15, kn * 0.45, kn * 0.28))
        p.end()


# ── 主页面 ───────────────────────────────────────────────────────────────────
class _StatusLine(QLabel):
    """剪贴板与下方两栏之间的一行提示。高度固定，文字再长也只在这一行里省略。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""
        font = QFont("微软雅黑")
        font.setPixelSize(_HINT_FONT_PX)
        font.setWeight(QFont.DemiBold)
        self.setFont(font)
        self.setFixedHeight(max(_HINT_FONT_PX + 4, QFontMetrics(font).height()))
        self.setWordWrap(False)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)

    def set_full_text(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full)
        self._refit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refit()

    def _refit(self):
        shown = QFontMetrics(self.font()).elidedText(
            self._full, Qt.ElideRight, max(0, self.contentsRect().width() - 2)
        )
        if self.text() != shown:
            self.setText(shown)


class _PasteHistoryFrameDelegate(QStyledItemDelegate):
    """最新一条复制记录画淡蓝外框。每条右侧有删除图标。"""

    deleteRequested = pyqtSignal(int)

    _ICON = 16
    _PAD_RIGHT = 6
    _HIT = 20
    ROW_HEIGHT = 28

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(self.ROW_HEIGHT)
        return size

    def __init__(self, parent=None):
        super().__init__(parent)
        self._view = parent if isinstance(parent, QListView) else None
        self._pressed_delete_row = -1
        self._hover_delete_row = -1
        self._suppress_click = False
        if self._view is not None:
            vp = self._view.viewport()
            if vp is not None:
                vp.installEventFilter(self)

    def consume_click(self) -> bool:
        flag = bool(self._suppress_click)
        self._suppress_click = False
        return flag

    def delete_rect(self, option_rect) -> QRect:
        r = QRect(option_rect)
        hit = self._HIT
        icon = self._ICON
        cx = r.right() - self._PAD_RIGHT - icon // 2
        cy = r.center().y()
        return QRect(cx - hit // 2, cy - hit // 2, hit, hit)

    def hit_delete(self, option_rect, pos) -> bool:
        if option_rect is None or pos is None:
            return False
        return self.delete_rect(option_rect).contains(pos)

    def _icon_color(self, hover: bool) -> str:
        return "#ef4444" if hover else "#f87171"

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        model = index.model()
        if model is not None and index.row() == model.rowCount() - 1:
            painter.save()
            try:
                painter.setRenderHint(QPainter.Antialiasing, True)
                painter.setClipRect(option.rect)
                color = QColor("#7dd3fc" if theme.is_dark else "#60a5fa")
                pen = QPen(color)
                pen.setWidthF(2.0)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                # 对齐列表样式：上下留 2px，圆角 4px。2px 线盖住原来的 1px 边。
                rect = QRectF(option.rect).adjusted(1.0, 3.0, -1.0, -3.0)
                if rect.width() > 4 and rect.height() > 4:
                    painter.drawRoundedRect(rect, 4.0, 4.0)
            finally:
                painter.restore()

        hover = index.row() == self._hover_delete_row
        icon = _trash_icon(self._ICON, self._icon_color(hover))
        hit = self.delete_rect(option.rect)
        glyph = QRect(0, 0, self._ICON, self._ICON)
        glyph.moveCenter(hit.center())
        painter.save()
        try:
            icon.paint(painter, glyph, Qt.AlignCenter)
        finally:
            painter.restore()

    def helpEvent(self, event, view, option, index):
        if event is not None and event.type() == QEvent.ToolTip:
            if self.hit_delete(option.rect, event.pos()):
                QToolTip.showText(event.globalPos(), "删除这条记录", view)
                return True
        return super().helpEvent(event, view, option, index)

    def _set_hover_row(self, row: int):
        if row == self._hover_delete_row:
            return
        view = self._view
        old = self._hover_delete_row
        self._hover_delete_row = row
        if view is None or view.model() is None:
            return
        vp = view.viewport()
        if vp is None:
            return
        model = view.model()
        for r in (old, row):
            if r is None or r < 0 or r >= model.rowCount():
                continue
            vp.update(view.visualRect(model.index(r, 0)))

    def eventFilter(self, obj, event):
        view = self._view
        # Qt 拆除列表时，视口仍可能收到 Leave 等事件。
        if view is None or sip.isdeleted(view):
            return False
        if obj is view.viewport() and event is not None:
            typ = event.type()
            if typ == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                idx = view.indexAt(event.pos())
                if idx.isValid() and self.hit_delete(view.visualRect(idx), event.pos()):
                    self._pressed_delete_row = idx.row()
                    self._suppress_click = True
                    return True
                self._pressed_delete_row = -1
            elif typ == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                idx = view.indexAt(event.pos())
                row = self._pressed_delete_row
                self._pressed_delete_row = -1
                if (
                    row >= 0
                    and idx.isValid()
                    and idx.row() == row
                    and self.hit_delete(view.visualRect(idx), event.pos())
                ):
                    self._suppress_click = True
                    self.deleteRequested.emit(row)
                    return True
            elif typ == QEvent.MouseMove:
                idx = view.indexAt(event.pos())
                hover = -1
                if idx.isValid() and self.hit_delete(view.visualRect(idx), event.pos()):
                    hover = idx.row()
                self._set_hover_row(hover)
            elif typ in (QEvent.Leave, QEvent.HoverLeave):
                self._set_hover_row(-1)
        return super().eventFilter(obj, event)



class PagePaste(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)
        # 页面本身不向外强加最小尺寸，由外层窗口 setMinimumSize 说了算
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._selected_id = None   # 仓库卡片选中（高亮），不等于录入编辑
        self._editing_id = None    # 仅双击进入「主题/内容」编辑时才有值
        self._all_records = []
        self._card_widgets = {}  # id -> ThemeCard
        self._filter_colors = set()  # 空集合=不限颜色；可多色同时筛选

        self._copied_live = False
        self._last_clip_text = None
        self._applying_clip = False
        self._ignore_clip = 0
        self._clip_op_busy = False
        self._clip_op = None
        self._hotkeys_ok = False
        self._hotkey_filter = None
        self._hotkey_bridge = None
        self._hotkey_bound_ids = ()
        self._clip_watch_connected = False
        self._assist_watch = False  # 辅助粘贴开关：只看系统剪贴板
        self._assist_undo = []
        self._assist_redo = []
        self._assist_history_mime = None
        self._entry_title_tone = "idle"
        self._entry_title_text = "录入"
        self._theme_mode = "draft"
        self._entry_frame_color = ""
        self._capture_pending = False  # 内容框正在显示外部复制，尚未保存
        self._replace_armed = False    # 已点「替换内容」，等用户再点一张已有卡

        self._build_ui()
        self._install_blank_click_filter()
        self._reload()
        self._bind_clipboard_watch()
        # 辅助粘贴默认关：热键等开关打开再注册，避免空占 Ctrl+Alt+1/2/3
        try:
            theme.changed.connect(self.restyle_theme)
        except Exception:
            pass

    # ===== 窗口高度 BUG 防护（与截图/速存/时区汇率页同一套路）=====
    # FlowLayout / wordWrap 会让整页 hasHeightForWidth()=True，Qt 拖窗口时抬高推荐高度。
    # 切断整页 HFW；内部滚动/换行照常。
    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        # 防止子控件（FlowLayout / 标签）把最小高度顶破窗口
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(1080, 720)

    # ── UI ───────────────────────────────────────────────────────────────────
    def _build_ui(self):
        page = QVBoxLayout(self)
        # 与系统总览一致：ContentRoot 已有左右内边距，页面不再叠第二层
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(PAGE_ROW_GAP // 2)
        self.clipboard_panel = self._build_clipboard_panel()
        page.addWidget(self.clipboard_panel)
        # 状态提示单独一行，高度固定。没有新内容时也显示一句说明，避免忽隐忽现把画面顶下去。
        self.entry_status = _StatusLine()
        self.entry_status.setObjectName("PasteFormHint")
        self.entry_status.setTextFormat(Qt.PlainText)
        self.entry_status.setContentsMargins(12, 0, 12, 0)
        page.addWidget(self.entry_status)

        columns = QHBoxLayout()
        columns.setSpacing(PAGE_COLUMN_GAP)
        entry = self._build_entry_panel()
        entry.setMinimumWidth(238)
        entry.setMaximumWidth(360)
        columns.addWidget(entry, 36)
        columns.addWidget(self._build_warehouse_panel(), 64)
        page.addLayout(columns, 1)

    def _style_capture_header(self):
        line = "rgba(255,255,255,28)" if theme.is_dark else "rgba(30,42,65,32)"
        muted = "#b5bac9" if theme.is_dark else "#535d70"
        self.capture_rule.setStyleSheet(f"background:{line};border:none;")
        self.capture_hint.setStyleSheet(f"color:{muted};background:transparent;border:none;font-size:13px;")

    def _build_clipboard_panel(self) -> QWidget:
        box = make_card("CardPasteClipboard")
        box.setAccessibleName("剪贴板")

        controls = _transparent_bg(QWidget())
        controls.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        options = QVBoxLayout(controls)
        options.setContentsMargins(3, 5, 3, 5)
        options.setSpacing(10)
        owner_row = QHBoxLayout()
        owner_row.setSpacing(8)
        owner_icon = QLabel()
        owner_icon.setPixmap(paint_side_nav_icon("paste", 28).pixmap(28, 28))
        owner_row.addWidget(owner_icon)
        caption = QLabel("剪贴板记录")
        caption.setStyleSheet("font-size:16px;font-weight:600;background:transparent;border:none;")
        owner_row.addWidget(caption, 1)
        self.capture_switch = ToolSwitch("记录复制的文本和选区内容", on_color="#FACC15")
        owner_row.addWidget(self.capture_switch)
        options.addLayout(owner_row)
        self.capture_rule = QFrame()
        self.capture_rule.setFixedHeight(1)
        options.addWidget(self.capture_rule)
        self.capture_hint = QLabel("开启后，自动记录复制的文本和选区内容。点击右侧记录可复制原文。")
        self.capture_hint.setWordWrap(True)
        self.capture_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        options.addWidget(self.capture_hint)
        self._style_capture_header()
        options.addStretch()

        self.clipboard_history = QListView()
        self.clipboard_history.setObjectName("PasteClipboardHistory")
        self._history_delegate = _PasteHistoryFrameDelegate(self.clipboard_history)
        self.clipboard_history.setItemDelegate(self._history_delegate)
        self.clipboard_history.setStyleSheet("""
            QListView#PasteClipboardHistory { padding:0; border:none; }
            QListView#PasteClipboardHistory::item { margin:2px 0; padding:0 26px 0 8px; }
        """)
        self.clipboard_history.setFixedHeight(6 * self._history_delegate.ROW_HEIGHT)
        self.clipboard_history.setAccessibleName("复制记录")
        self.clipboard_history.setMouseTracking(True)
        viewport = self.clipboard_history.viewport()
        self.clipboard_history.entered.connect(lambda _index: viewport.setCursor(Qt.PointingHandCursor))
        self.clipboard_history.viewportEntered.connect(viewport.unsetCursor)
        self.clipboard_history.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.clipboard_history.setUniformItemSizes(True)
        self.clipboard_history.setEditTriggers(QListView.NoEditTriggers)
        self.clipboard_history.setWordWrap(False)
        self.clipboard_history.setWrapping(False)
        self.clipboard_history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.clipboard_history.setTextElideMode(Qt.ElideRight)
        self.clipboard_history.setFrameShape(QFrame.NoFrame)
        self.clipboard_history.setAccessibleDescription("单击记录复制原文；点右侧删除图标可去掉该条")

        divider = QFrame()
        divider.setFixedWidth(1)
        divider.setStyleSheet("background: palette(mid); border: none;")
        body = QHBoxLayout(box)
        body.setContentsMargins(12, 8, 12, 8)
        body.setSpacing(0)
        controls.setFixedWidth(max(218, options.sizeHint().width() + 4))
        body.addWidget(controls)
        add_page_divider(body, divider, PAGE_COLUMN_GAP)
        body.addWidget(self.clipboard_history, 1)
        return box

    def _build_entry_panel(self) -> QWidget:
        """左列从上到下放录入、选色、保存和辅助粘贴。"""
        box = make_card("CardPasteEntry")
        box.setAccessibleName("录入")
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        form = QVBoxLayout(box)
        form.setContentsMargins(12, 9, 12, 10)
        form.setSpacing(8)

        self.inp_theme = QLineEdit()
        self.inp_theme.setObjectName("PasteThemeInput")
        self.inp_theme.setProperty("pasteEntry", "1")
        self.inp_theme.setPlaceholderText("主题")
        self.inp_theme.setFixedHeight(32)
        self.inp_theme.setTextMargins(0, 0, 0, 0)
        self.inp_theme.textChanged.connect(self._on_theme_edited)
        editor = QVBoxLayout()
        editor.setContentsMargins(0, 0, 0, 0)
        editor.setSpacing(0)
        editor.addWidget(self.inp_theme)

        self.inp_content = QTextEdit()
        self.inp_content.setObjectName("PasteContentEdit")
        self.inp_content.setProperty("pasteEntry", "1")
        self.inp_content.setPlaceholderText("内容")
        self.inp_content.setMinimumHeight(60)
        self.inp_content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # 不按文档内容调整自身尺寸，避免 setPlainText 后高度与空态不一致
        try:
            from PyQt5.QtWidgets import QAbstractScrollArea
            self.inp_content.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        except Exception:
            pass
        # 主题行有 10px 内边距和 QLineEdit 自带的 2px 留白，正文统一从 12px 起笔
        try:
            self.inp_content.document().setDocumentMargin(0)
        except Exception:
            pass
        self.inp_content.setViewportMargins(0, 0, 0, 0)
        # 竖向滚动条样式对齐截图工具「截图与操作记录」(recordStyle dashed 标准)
        # 内容不足时隐藏，避免空输入框右侧也常驻滚轨
        self.inp_content.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.inp_content.setLineWrapMode(QTextEdit.NoWrap)
        self.inp_content.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.inp_content.textChanged.connect(self._on_content_edited)
        editor.addWidget(self.inp_content, 1)
        form.addLayout(editor, 1)

        self.color_bar = ColorPickerBar()
        self.color_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.color_bar.colorChanged.connect(self._apply_entry_frame)
        form.addWidget(self.color_bar)

        self._row_btn_h = 28

        # 保存/更新 + 间距 + 复制图标 + 删除图标
        row_save = QHBoxLayout()
        row_save.setContentsMargins(0, 0, 0, 0)
        row_save.setSpacing(0)
        self.btn_save = QPushButton("保存")
        apply_btn_download(self.btn_save)
        self.btn_save.setFixedHeight(self._row_btn_h)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self._on_save_clicked)
        row_save.addWidget(self.btn_save, 1)
        row_save.addSpacing(8)

        # 图标槽位固定宽，隐藏时仍占位，避免「更新」按钮左右跳
        self.edit_icons = _transparent_bg(QWidget())
        self.edit_icons.setFixedWidth(_ICON_BTN + 6 + _ICON_BTN)
        self.edit_icons.setFixedHeight(_ICON_BTN)
        icons_l = QHBoxLayout(self.edit_icons)
        icons_l.setContentsMargins(0, 0, 0, 0)
        icons_l.setSpacing(6)

        try:
            copy_color = tk("text_mut")
        except Exception:
            copy_color = "#9fb0d7"
        del_color = "#f87171"

        self.btn_copy = _icon_action_btn("RecordCopyBtn", _clipboard_icon(_ICON_GLYPH, copy_color))
        self.btn_copy.clicked.connect(self._duplicate_selected)
        icons_l.addWidget(self.btn_copy)

        self.btn_delete = _icon_action_btn("RecordDelBtn", _trash_icon(_ICON_GLYPH, del_color))
        self.btn_delete.clicked.connect(self._delete_selected)
        icons_l.addWidget(self.btn_delete)

        row_save.addWidget(self.edit_icons, 0, Qt.AlignVCenter)
        form.addLayout(row_save)
        self._set_selection_actions_frozen(True)

        form.addWidget(self._build_assist_paste_panel())
        self._refresh_entry_frame()
        self._apply_entry_title_style()
        return box

    def _build_assist_paste_panel(self) -> QWidget:
        """保存下方：滑动开关、历史按钮和三个辅助粘贴操作。"""
        box = _transparent_bg(QWidget())
        box.setObjectName("PasteAssistBox")
        box.setStyleSheet("QWidget#PasteAssistBox{background:transparent;border:none;}")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(6)

        head = _transparent_bg(QWidget())
        head_l = QHBoxLayout(head)
        head_l.setContentsMargins(0, 0, 0, 0)
        head_l.setSpacing(6)
        self.lbl_assist_title = QLabel("辅助粘贴")
        self.lbl_assist_title.setObjectName("PasteAssistTitle")
        head_l.addWidget(self.lbl_assist_title, 1)
        shortcut_link = ShortcutLink("paste1")
        head_l.addWidget(shortcut_link)
        self.btn_assist_watch = _AssistWatchButton()
        self.btn_assist_watch.toggled.connect(self._on_assist_watch_toggled)
        head_l.addWidget(self.btn_assist_watch, 0, Qt.AlignVCenter)
        self.btn_assist_undo = QPushButton()
        self.btn_assist_redo = QPushButton()
        for button, label, undo in (
            (self.btn_assist_undo, "撤销", True),
            (self.btn_assist_redo, "重做", False),
        ):
            button.setFixedSize(24, 24)
            button.setIconSize(QSize(18, 18))
            button.setCursor(Qt.PointingHandCursor)
            button.setAccessibleName(label)
            button.setToolTip(f"{label}剪贴板修改")
            button.clicked.connect(lambda _checked=False, move_back=undo: self._step_assist_history(move_back))
            head_l.addWidget(button, 0, Qt.AlignVCenter)
        lay.addWidget(head)

        self._assist_btns = []
        self._assist_keys = []
        for op in (1, 2, 3):
            action, detail = _ASSIST_BTN_TEXT[op]
            btn = QPushButton(f"{action}   {detail}")
            btn.setObjectName("PasteAssistBtn")
            btn.setFixedHeight(30)
            btn.setToolTip("接到剪贴板末尾，无空行时自动换行" if op == 1 else detail)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(lambda _=False, n=op: self._on_clip_hotkey(n))
            self._assist_btns.append(btn)
            row = QHBoxLayout()
            row.setSpacing(5)
            row.addWidget(btn, 1)
            shortcut = "paste" + str(op)
            key = QLabel(hkmap.label(shortcut))
            key.setAlignment(Qt.AlignCenter)
            self._assist_keys.append(key)
            row.addWidget(key)
            shortcut_link.bind_label(key, shortcut)
            lay.addLayout(row)

        self._restyle_assist_panel()
        self._set_assist_ops_enabled(False)
        self._refresh_assist_history_buttons()
        return box

    def _on_assist_watch_toggled(self, on: bool):
        if on:
            self._enter_assist_watch()
        else:
            self._leave_assist_watch()

    def _enter_assist_watch(self):
        """打开开关：侧栏粘贴归属关掉，卡片冻住，录入区变成系统剪贴板查看。"""
        if getattr(self, "_assist_watch", False):
            return
        theme_w = getattr(self, "inp_theme", None)
        content_w = getattr(self, "inp_content", None)
        self._assist_watch_snap = {
            "content": content_w.toPlainText() if content_w is not None else "",
            "theme": theme_w.text() if theme_w is not None else "",
            "title": getattr(self, "_entry_title_text", "录入"),
            "tone": getattr(self, "_entry_title_tone", "idle"),
            "theme_mode": getattr(self, "_theme_mode", "draft"),
            "frame": getattr(self, "_entry_frame_color", ""),
            "capture": bool(getattr(self, "_capture_pending", False)),
            "replace": bool(getattr(self, "_replace_armed", False)),
            "editing": getattr(self, "_editing_id", None),
            "selected": getattr(self, "_selected_id", None),
            "copied": bool(getattr(self, "_copied_live", False)),
        }
        self._assist_watch = True
        self._replace_armed = False
        if content_w is not None:
            content_w.setReadOnly(True)
        if theme_w is not None:
            theme_w.setReadOnly(True)
        save = getattr(self, "btn_save", None)
        if save is not None:
            save.setEnabled(False)
        bar = getattr(self, "color_bar", None)
        if bar is not None:
            bar.setEnabled(False)
        self._set_selection_actions_frozen(True)
        self._set_cards_watch_frozen(True)
        self._apply_entry_title_style()
        self._set_assist_ops_enabled(True)
        self._bind_hotkeys()
        hkmap.sync_extra(self)
        mw = self._main_window()
        if mw is not None and hasattr(mw, "set_assist_watch_lock"):
            try:
                mw.set_assist_watch_lock(True)
            except Exception:
                log.exception("开启辅助粘贴时关闭剪贴板归属失败")
        self._show_system_clipboard_now()

    def _leave_assist_watch(self):
        """关掉开关：录入区和卡片回到打开前，侧栏粘贴归属按打开前恢复。"""
        if not getattr(self, "_assist_watch", False):
            return
        snap = getattr(self, "_assist_watch_snap", None) or {}
        self._assist_watch = False
        hkmap.sync_extra(self)
        self._clear_assist_history()
        self._set_assist_ops_enabled(False)
        self._unbind_hotkeys(keep_filter=True)
        theme_w = getattr(self, "inp_theme", None)
        content_w = getattr(self, "inp_content", None)
        if content_w is not None:
            content_w.setReadOnly(False)
        if theme_w is not None:
            theme_w.setReadOnly(False)
        save = getattr(self, "btn_save", None)
        if save is not None:
            save.setEnabled(True)
        bar = getattr(self, "color_bar", None)
        if bar is not None:
            bar.setEnabled(True)
        self._set_cards_watch_frozen(False)
        self._capture_pending = bool(snap.get("capture"))
        self._editing_id = snap.get("editing")
        self._selected_id = snap.get("selected")
        self._copied_live = bool(snap.get("copied"))
        self._entry_title_text = snap.get("title") or "录入"
        self._entry_title_tone = snap.get("tone") or "idle"
        mode = snap.get("theme_mode") or "draft"
        self._set_theme_mode(
            mode,
            color=snap.get("frame") or "",
            theme_text=snap.get("theme") if mode != "clip" else None,
        )
        if mode == "clip" and theme_w is not None:
            theme_w.blockSignals(True)
            try:
                theme_w.setText(snap.get("theme") or "")
            finally:
                theme_w.blockSignals(False)
        self._replace_armed = bool(snap.get("replace"))
        if content_w is not None:
            self._applying_clip = True
            try:
                content_w.setPlainText(snap.get("content") or "")
            finally:
                self._applying_clip = False
        self._apply_entry_title_style()
        self._mark_selected()
        self._sync_save_button()
        has_card = self._editing_id is not None or self._selected_id is not None
        self._set_selection_actions_frozen(not has_card)
        mw = self._main_window()
        if mw is not None and hasattr(mw, "set_assist_watch_lock"):
            try:
                mw.set_assist_watch_lock(False)
            except Exception:
                log.exception("关闭辅助粘贴时恢复剪贴板归属失败")

    def _set_cards_watch_frozen(self, frozen: bool):
        for card in (getattr(self, "_card_widgets", {}) or {}).values():
            try:
                card.set_watch_frozen(frozen)
            except Exception:
                pass

    def _show_system_clipboard_now(self):
        if not getattr(self, "_assist_watch", False):
            return
        try:
            text = _read_clipboard_text()
        except Exception:
            log.exception("读取系统剪贴板失败")
            return
        self._show_system_clipboard(text)

    def _show_system_clipboard(self, text: str):
        """查看模式下内容框同步系统剪贴板。"""
        if not getattr(self, "_assist_watch", False):
            return
        text = text or ""
        self._last_clip_text = text
        edit = getattr(self, "inp_content", None)
        if edit is None:
            return
        self._applying_clip = True
        try:
            if edit.toPlainText() != text:
                edit.setPlainText(text)
        finally:
            self._applying_clip = False
        self._apply_entry_title_style()

    def _set_assist_ops_enabled(self, on: bool):
        """开关关掉时三个操作按钮冻结：变淡、禁止光标、点了无效。"""
        on = bool(on)
        for btn in getattr(self, "_assist_btns", []) or []:
            btn.setEnabled(on)
            btn.setCursor(Qt.ForbiddenCursor if not on else Qt.PointingHandCursor)
            if on:
                btn.setGraphicsEffect(None)
            else:
                effect = QGraphicsOpacityEffect(btn)
                effect.setOpacity(0.4)
                btn.setGraphicsEffect(effect)

    def _restyle_assist_panel(self):
        title = getattr(self, "lbl_assist_title", None)
        mut = "#94a3b8"
        try:
            mut = tk("text_mut") or mut
        except Exception:
            pass
        size = sp(12)
        if title is not None:
            title.setStyleSheet(
                f"QLabel{{background:transparent;color:{mut};"
                f"font-size:{size}px;font-weight:600;}}"
            )
        dark = True
        try:
            dark = bool(theme.is_dark)
        except Exception:
            pass
        if dark:
            bg, border, fg = "rgba(255,255,255,0.06)", "rgba(255,255,255,0.22)", "#cfe0ff"
            hover, pressed = "rgba(255,255,255,0.10)", "rgba(255,255,255,0.14)"
            dis_fg, dis_bg, dis_bd = "rgba(207,224,255,0.38)", "rgba(255,255,255,0.03)", "rgba(255,255,255,0.10)"
        else:
            bg, border, fg = "#f8fafc", "#e2e8f0", "#334155"
            hover, pressed = "rgba(0,0,0,0.06)", "rgba(0,0,0,0.10)"
            dis_fg, dis_bg, dis_bd = "#94a3b8", "#f8fafc", "#e2e8f0"
        qss = (
            f"QPushButton{{background:{bg};border:1px solid {border};color:{fg};"
            f"border-radius:7px;padding:4px 8px;font-size:12px;font-weight:600;"
            f"text-align:left;}}"
            f"QPushButton:hover{{background:{hover};}}"
            f"QPushButton:pressed{{background:{pressed};}}"
            f"QPushButton:disabled{{color:{dis_fg};background:{dis_bg};border-color:{dis_bd};}}"
        )
        for btn in getattr(self, "_assist_btns", []) or []:
            btn.setStyleSheet(qss)
        history_qss = (
            f"QPushButton{{background:{bg};border:1px solid {border};border-radius:5px;padding:0;min-width:0;}}"
            f"QPushButton:hover{{background:{hover};}}"
            f"QPushButton:pressed{{background:{pressed};}}"
            f"QPushButton:focus{{border-color:{tk('accent')};}}"
            f"QPushButton:disabled{{background:{dis_bg};border-color:{dis_bd};}}"
        )
        for btn, redo in ((self.btn_assist_undo, False), (self.btn_assist_redo, True)):
            icon = QIcon(_history_arrow(redo, fg))
            icon.addPixmap(_history_arrow(redo, mut), QIcon.Disabled)
            btn.setIcon(icon)
            btn.setStyleSheet(history_qss)
        watch = getattr(self, "btn_assist_watch", None)
        if watch is not None:
            watch.update()

    def _build_warehouse_panel(self) -> QWidget:
        box = make_card("CardPasteWarehouse")
        box.setAccessibleName("仓库")

        outer = QVBoxLayout(box)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        tool = QHBoxLayout()
        tool.setSpacing(7)
        self.color_filter = ColorFilterBar(on_change=self._on_color_filter)
        tool.addWidget(self.color_filter)

        self.inp_search = QLineEdit()
        self.inp_search.setObjectName("CalcInput")
        self.inp_search.setPlaceholderText("搜索")
        self.inp_search.setFixedHeight(30)
        self.inp_search.textChanged.connect(self._on_search_changed)
        self.inp_search.setClearButtonEnabled(True)
        self.inp_search.setMinimumWidth(70)
        tool.addWidget(self.inp_search, 1)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("RecordDate")
        tool.addWidget(self.lbl_count)
        outer.addLayout(tool)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setObjectName("RecordsScroll")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # 滚动区自己吃掉内容高度，不把内容最小高度上报给窗口
        scroll.setMinimumHeight(0)
        scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        try:
            scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        except Exception:
            pass
        # 视口默认用调色板 Base 色 / 全局 QWidget 画布色，会与 RecordsBox 功能区色不一致
        scroll.viewport().setAutoFillBackground(False)
        scroll.setStyleSheet(
            "QScrollArea#RecordsScroll{background:transparent;border:none;}"
            "QScrollArea#RecordsScroll > QWidget > QWidget{background:transparent;}"
        )

        self.cards_host = CardsDropHost(self)
        self.cards_layout = FlowLayout(self.cards_host, margin=0, h_spacing=4, v_spacing=4)
        scroll.setWidget(self.cards_host)
        self._warehouse_scroll = scroll
        outer.addWidget(scroll, 1)

        # 仓库卡片区可压缩，录入区保持内容高度
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        return box

    # ── 刷新 ─────────────────────────────────────────────────────────────────
    def _reload(self):
        self._all_records = _load_records()
        self._refresh_cards()

    def _on_color_filter(self, colors):
        """colors: 选中的颜色 hex 列表，空列表表示不筛选。"""
        self._filter_colors = {(c or "").lower() for c in (colors or []) if c}
        self._refresh_cards()

    def _on_search_changed(self, text):
        self._refresh_cards()

    def _refresh_cards(self):
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        self._card_widgets = {}

        kw = (self.inp_search.text() or "").strip().lower()
        recs = _sorted_by_order(self._all_records)

        # 颜色多选筛选：卡片颜色属于任一勾选色即显示
        if self._filter_colors:
            recs = [
                r for r in recs
                if (r.get("color") or "").lower() in self._filter_colors
            ]

        if kw:
            recs = [
                r for r in recs
                if kw in (r.get("theme") or r.get("title") or "").lower()
                or kw in (r.get("content") or "").lower()
            ]

        self.lbl_count.setText(f"共 {len(recs)} 条")

        if not recs:
            if not self._all_records:
                empty_msg = "仓库为空"
            else:
                empty_msg = "没有匹配"
            empty = QLabel(empty_msg)
            empty.setObjectName("RecordEmpty")
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(120)
            self.cards_layout.addWidget(empty)
            return

        for record in recs:
            card = ThemeCard(record, page=self, parent=self.cards_host)
            if self._selected_id is not None and str(record.get("id")) == str(self._selected_id):
                card.set_selected(True)
            if getattr(self, "_assist_watch", False):
                card.set_watch_frozen(True)
            self.cards_layout.addWidget(card)
            self._card_widgets[str(record.get("id"))] = card
            # 新建卡片也挂上空白点击过滤器（卡片本身会被排除，不影响选中）
            card.installEventFilter(self)
            for child in card.findChildren(QWidget):
                child.installEventFilter(self)

    def _mark_selected(self):
        sid = str(self._selected_id) if self._selected_id is not None else None
        for rid, card in self._card_widgets.items():
            card.set_selected(sid is not None and rid == sid)

    def _active_card_id(self):
        """当前业务目标卡：优先编辑中的，否则仓库选中的。"""
        if self._editing_id is not None:
            return self._editing_id
        return self._selected_id

    # ── 空白点击 = 取消选中 ───────────────────────────────────────────────────
    def _install_blank_click_filter(self):
        """子控件点击冒泡检测：点到非交互空白处时取消选中。"""
        self.installEventFilter(self)
        for w in self.findChildren(QWidget):
            w.installEventFilter(self)

    def _press_hits_card(self) -> bool:
        """光标是否在某张内容卡上。卡内标题不吃鼠标时，事件可能冒到外层，不能据此取消替换。"""
        try:
            w = QApplication.widgetAt(QCursor.pos())
        except Exception:
            return False
        while w is not None:
            if isinstance(w, ThemeCard):
                return True
            w = w.parentWidget()
        return False

    def eventFilter(self, obj, event):
        if (
            not getattr(self, "_assist_watch", False)
            and event.type() == QEvent.MouseButtonPress
            and event.button() == Qt.LeftButton
            and (self._selected_id or self._editing_id or self._replace_armed)
            and not self._press_hits_card()
            and self._is_blank_deselect_target(obj)
        ):
            self._cancel_edit()
            return False
        return super().eventFilter(obj, event)

    def _is_blank_deselect_target(self, obj) -> bool:
        """判断这次点击是否落在“空白区”（非输入、非按钮、非卡片本体）。"""
        w = obj
        while w is not None:
            if isinstance(w, ThemeCard):
                return False
            if w in (
                self.clipboard_panel,
                self.btn_save, self.btn_copy, self.btn_delete,
                self.inp_theme, self.inp_content, self.inp_search,
            ):
                return False
            if isinstance(w, (QLineEdit, QTextEdit)):
                return False
            # 颜色圆点/圆点、以及其它功能按钮
            if isinstance(w, (QPushButton, QAbstractButton)):
                return False
            if w is self:
                break
            w = w.parentWidget()
        return True

    # ── 业务 ─────────────────────────────────────────────────────────────────
    def _show_hint(self, text: str):
        """在主题上方显示操作结果。"""
        t = (text or "").strip()
        if not t:
            return
        if not t.endswith("。") and not t.endswith("."):
            t = t + "。"
        self._set_entry_status(t, self._hint_tone(t))

    @staticmethod
    def _hint_tone(text: str) -> str:
        t = text or ""
        if t.startswith("已"):
            return "ok"
        err_keys = (
            "不能为空", "没有选中", "不在复制", "是空的",
            "失败", "找不到", "内容为空",
        )
        if any(k in t for k in err_keys):
            return "err"
        return "warn"

    def _main_window(self):
        w = self.window()
        if w is not None and hasattr(w, "_detect_pre_download_platform"):
            return w
        app = QApplication.instance()
        if app is None:
            return None
        try:
            for tl in app.topLevelWidgets():
                if hasattr(tl, "_detect_pre_download_platform"):
                    return tl
        except Exception:
            return None
        return None

    def _whitelist_plat_name(self, text: str) -> str:
        """命中预下载白名单时返回平台显示名（抖音 / B站 …），未命中空串。"""
        raw = text or ""
        mw = self._main_window()
        if not getattr(mw, "_clipboard_whitelist_enabled", False) or "https://" not in raw.lower():
            return ""
        detect = getattr(mw, "_detect_pre_download_platform", None) if mw is not None else None
        if not callable(detect):
            return ""
        try:
            plat = detect(raw) or ""
        except Exception:
            log.exception("粘贴助手白名单判定失败")
            return ""
        if not plat:
            return ""
        return _PLAT_HINT_NAME.get(plat, plat)

    def _status_with_plat(self, action: str, text: str) -> str:
        a = (action or "").rstrip("。.") + "。"
        plat = self._whitelist_plat_name(text)
        if plat:
            return f"{a}命中{plat}白名单。"
        return a

    def _set_entry_status(self, text: str, tone: str = "idle"):
        if getattr(self, "_assist_watch", False):
            self._apply_entry_title_style()
            return
        self._entry_title_text = text or "录入"
        self._entry_title_tone = tone or "idle"
        self._apply_entry_title_style()

    def _apply_entry_title_style(self):
        lbl = self.entry_status
        watching = self._assist_watch
        tone = self._entry_title_tone
        if watching:
            text = "系统剪贴板"
            color = tk("text_mut")
        elif tone == "idle":
            text = _PASTE_IDLE_HINT
            try:
                color = tk("text_mut") or "#94a3b8"
            except Exception:
                color = "#94a3b8"
        elif tone in ("copied", "ok"):
            text = self._entry_title_text
            color = _COPIED_TITLE_COLOR
        elif tone == "err":
            text = self._entry_title_text
            color = _ERR_TITLE_COLOR
        else:
            text = self._entry_title_text
            color = _WARN_TITLE_COLOR
        lbl.setStyleSheet(
            "background: transparent; color: "
            f"{color}; font-size: {_HINT_FONT_PX}px; font-weight: 600;"
        )
        lbl.set_full_text(text)
        lbl.show()

    def _set_entry_copied(self, copied: bool, plat: str = ""):
        """标题：已复制 / 已复制。命中某平台白名单。"""
        self._copied_live = bool(copied)
        if copied:
            head = f"已复制。命中{plat}白名单。" if plat else "已复制。"
            self._set_entry_status(head + _PASTE_SAVE_HINT, "ok")
        else:
            self._set_entry_status("录入", "idle")

    def _set_theme_mode(self, mode: str, color: str = "", theme_text=None):
        """clip=外部复制（主题可写、先留空）；card=点了卡片（标题和竖线用卡片色）；draft=可填主题。"""
        inp = getattr(self, "inp_theme", None)
        if inp is None:
            return
        self._theme_mode = mode
        if mode == "card":
            inp.setReadOnly(False)
            inp.setPlaceholderText("主题")
            inp.setCursor(Qt.IBeamCursor)
            if theme_text is not None:
                inp.setText(theme_text)
            self._apply_entry_frame(color or DEFAULT_COLOR)
            return
        if mode == "clip":
            inp.setReadOnly(False)
            inp.setPlaceholderText("主题")
            inp.setCursor(Qt.IBeamCursor)
            inp.blockSignals(True)
            inp.clear()
            inp.blockSignals(False)
            self._apply_entry_frame("")
            return
        inp.setReadOnly(False)
        inp.setPlaceholderText("主题")
        inp.setCursor(Qt.IBeamCursor)
        if theme_text is not None:
            inp.setText(theme_text)
        elif mode == "draft":
            inp.clear()
        self._apply_entry_frame("")

    def _apply_entry_frame(self, color: str = ""):
        """标题底色和内容左边线同步使用卡片色。"""
        self._entry_frame_color = (color or "").strip()
        self._refresh_entry_frame()

    def _refresh_entry_frame(self):
        theme_w = getattr(self, "inp_theme", None)
        content_w = getattr(self, "inp_content", None)
        if theme_w is None:
            return
        color = self._entry_frame_color or self.color_bar.color()
        edge = _card_surface(color)
        theme_w.setStyleSheet(
            f"QLineEdit#PasteThemeInput{{background-color:{edge};color:#ffffff;"
            "border:none;border-radius:5px;border-bottom-left-radius:0;padding:4px 10px;font-size:14px;font-weight:600;}"
        )
        if content_w is None:
            return
        content_w.setStyleSheet(
            f"QTextEdit#PasteContentEdit{{background:transparent;border:none;"
            "border-radius:0;padding:4px 10px 4px 12px;"
            f"color:{tk('text')};font-size:14px;}}"
            "QTextEdit#PasteContentEdit QScrollBar:horizontal{background:transparent;height:7px;margin:0;}"
            "QTextEdit#PasteContentEdit QScrollBar::handle:horizontal{background:#8994a6;border-radius:3px;min-width:26px;}"
            "QTextEdit#PasteContentEdit QScrollBar::add-line:horizontal,"
            "QTextEdit#PasteContentEdit QScrollBar::sub-line:horizontal{width:0;}"
        )

    def restyle_theme(self, *_args):
        self._style_capture_header()
        self._apply_entry_title_style()
        self._restyle_assist_panel()
        self._refresh_entry_frame()
        bar = getattr(self, "color_bar", None)
        if bar is not None:
            try:
                for b in bar._group.buttons():
                    b.update()
            except Exception:
                pass
        filt = getattr(self, "color_filter", None)
        if filt is not None:
            try:
                for b in getattr(filt, "_swatches", []) or []:
                    b.update()
            except Exception:
                pass
        view = getattr(self, "clipboard_history", None)
        if view is not None:
            vp = view.viewport()
            if vp is not None:
                vp.update()

    def _bind_clipboard_watch(self):
        if self._clip_watch_connected:
            return
        try:
            cb = QApplication.clipboard()
            if cb is None:
                return
            cb.dataChanged.connect(self._on_clipboard_changed)
            self._clip_watch_connected = True
        except Exception:
            log.exception("粘贴助手接入剪贴板监听失败")
            return
        self._clip_timer = QTimer(self)
        self._clip_timer.setSingleShot(True)
        self._clip_timer.setInterval(60)
        self._clip_timer.timeout.connect(self._on_clipboard_settled)

    def _on_clipboard_changed(self):
        if not self._assist_watch:
            return
        if not self._clip_op_busy:
            self._check_assist_history()
        if self._ignore_clip > 0 or self._clip_op_busy:
            return
        timer = getattr(self, "_clip_timer", None)
        if timer is not None:
            timer.start()

    def _on_clipboard_settled(self):
        if self._assist_watch and not self._ignore_clip and not self._clip_op_busy:
            self._show_system_clipboard_now()

    def begin_clip_ignore(self):
        self._ignore_clip = int(getattr(self, "_ignore_clip", 0) or 0) + 1

    def end_clip_ignore(self):
        self._ignore_clip = max(0, int(getattr(self, "_ignore_clip", 0) or 0) - 1)

    def _apply_clipboard_text(self, text: str):
        if getattr(self, "_assist_watch", False):
            self._show_system_clipboard(text)
            return
        text = text or ""
        self._last_clip_text = text
        if not text.strip():
            # 复制的是图/文件等非文本：不冲掉录入框，只把标题收回
            if self._copied_live:
                self._set_entry_copied(False)
            return
        focused = False
        try:
            focused = bool(self.inp_content.hasFocus())
        except Exception:
            focused = False
        try:
            current = self.inp_content.toPlainText()
        except Exception:
            current = ""
        # 正在改内容框时，不拿新的外部复制覆盖
        if focused and current != text:
            return
        # 同一段文字又报了一次：留着用户已写的主题、已点的替换卡
        if current == text and (self._capture_pending or self._editing_id is not None):
            return
        if current != text:
            self._applying_clip = True
            try:
                self.inp_content.setPlainText(text)
            finally:
                self._applying_clip = False
        # 新的外部复制落地：退出卡片编辑，主题留空但可以写
        self._capture_pending = True
        self._replace_armed = False
        self._editing_id = None
        self._selected_id = None
        self._set_selection_actions_frozen(True)
        self._mark_selected()
        try:
            self.color_bar.set_color(DEFAULT_COLOR)
        except Exception:
            pass
        self._set_theme_mode("clip")
        self._sync_save_button()
        self._set_entry_copied(True, plat=self._whitelist_plat_name(text))

    def _on_theme_edited(self):
        if self._applying_clip:
            return
        if self._replace_armed and self.inp_theme.text().strip():
            self._replace_armed = False
        self._sync_save_button()

    def _sync_save_button(self):
        """有内容且没主题 → 替换内容；点过之后 → 替换中……；写了主题 → 保存；正在改卡 → 更新。"""
        btn = getattr(self, "btn_save", None)
        if btn is None:
            return
        if self._replace_armed:
            btn.setText("替换中……")
            return
        theme = ""
        content = ""
        try:
            theme = self.inp_theme.text().strip()
        except Exception:
            theme = ""
        try:
            content = self.inp_content.toPlainText().strip()
        except Exception:
            content = ""
        btn.setEnabled(bool(content) and not self._assist_watch)
        if self._editing_id is not None and theme:
            btn.setText("更新")
            return
        if content and not theme:
            btn.setText("替换内容")
            return
        if self._editing_id is not None:
            btn.setText("更新")
            return
        btn.setText("保存")

    def _on_content_edited(self):
        if self._applying_clip:
            return
        if self._replace_armed and not self.inp_content.toPlainText().strip():
            self._replace_armed = False
        self._sync_save_button()
        if not self._capture_pending and not self._copied_live:
            return
        if self._replace_armed:
            return
        cur = self.inp_content.toPlainText()
        if cur == (self._last_clip_text or ""):
            return
        if self._copied_live:
            self._copied_live = False
            self._set_entry_status("正在编辑。" + _PASTE_SAVE_HINT, "warn")

    def _write_clipboard_mime(self, data: QMimeData) -> bool:
        self.begin_clip_ignore()
        try:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setMimeData(data)
                if cb.mimeData() is data:
                    return True
        except Exception:
            log.exception("粘贴助手写剪贴板失败")
        finally:
            if self._assist_watch:
                self._release_ignore_clip()
            else:
                QTimer.singleShot(80, self._release_ignore_clip)
        return False

    def _refresh_assist_history_buttons(self):
        ready = self._assist_watch and not self._clip_op_busy
        self.btn_assist_undo.setEnabled(ready and bool(self._assist_undo))
        self.btn_assist_redo.setEnabled(ready and bool(self._assist_redo))

    def _clear_assist_history(self):
        self._assist_undo.clear()
        self._assist_redo.clear()
        self._assist_history_mime = None
        self._refresh_assist_history_buttons()

    def _check_assist_history(self):
        # Qt 持有剪贴板时返回原 MIME 对象；其他复制即使文本相同也不会误认成历史项。
        if self._assist_history_mime is None:
            return
        cb = QApplication.clipboard()
        if cb is None or cb.mimeData() is not self._assist_history_mime:
            self._clear_assist_history()

    def _step_assist_history(self, undo: bool):
        if not self._assist_watch or self._clip_op_busy:
            return
        self._check_assist_history()
        source, target = (self._assist_undo, self._assist_redo) if undo else (self._assist_redo, self._assist_undo)
        if not source:
            self._show_system_clipboard_now()
            return
        saved, before, after = source[-1]
        if undo:
            data = _clone_mime(saved)
        else:
            data = QMimeData()
            data.setText(after)

        self._clip_op_busy = True
        written = self._write_clipboard_mime(data)
        self._clip_op_busy = False
        if written:
            target.append(source.pop())
            self._assist_history_mime = data
            self._show_system_clipboard(before if undo else after)
        else:
            self._check_assist_history()
            self._show_system_clipboard_now()
        self._refresh_assist_history_buttons()

    def _release_ignore_clip(self):
        self._ignore_clip = max(0, int(self._ignore_clip) - 1)

    # ── 全局热键 Ctrl+Alt+1/2/3 ───────────────────────────────────────────
    def _bind_hotkeys(self, _attempt: int = 0):
        if not getattr(self, "_assist_watch", False):
            self._unbind_hotkeys(keep_filter=True)
            return False
        if not sys.platform.startswith("win"):
            self._hotkeys_ok = False
            return False
        self._unbind_hotkeys(keep_filter=True)
        mods = _PASTE_HK_MODS
        bound = []
        all_ok = True
        for hid, vk, _op in _PASTE_HK_SPEC:
            if not hkmap.current[f"paste{_op}"]:
                continue
            ok, err = hkmap.register(_win_register_hotkey, hid, f"paste{_op}")
            if ok:
                bound.append(hid)
                continue
            all_ok = False
            log.warning("粘贴助手热键注册失败 id=0x%X winerr=%s", hid, err)
        self._hotkey_bound_ids = tuple(bound)
        self._hotkeys_ok = all_ok
        if bound and self._hotkey_filter is None:
            self._hotkey_bridge = _PasteHotkeyBridge(self)
            self._hotkey_bridge.fired.connect(self._on_clip_hotkey)
            hid_to_op = {hid: op for hid, _vk, op in _PASTE_HK_SPEC}
            self._hotkey_filter = _PasteHotkeyFilter(hid_to_op, self._hotkey_bridge)
            app = QCoreApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self._hotkey_filter)
        if not all_ok and _attempt < len(_HK_RETRY_MS):
            delay = int(_HK_RETRY_MS[_attempt])
            QTimer.singleShot(delay, lambda a=_attempt + 1: self._bind_hotkeys(a))
        elif bound:
            log.info("粘贴助手热键就绪 Ctrl+Alt+1/2/3 n=%s", len(bound))
        return self._hotkeys_ok

    def _unbind_hotkeys(self, keep_filter: bool = False):
        for hid in (_PASTE_HK_ADD, _PASTE_HK_SUB, _PASTE_HK_SWAP):
            _win_unregister_hotkey(hid)
        self._hotkey_bound_ids = ()
        self._hotkeys_ok = False
        if keep_filter:
            return
        # 过滤器可留：Qt 没有廉价的对称卸载，重绑时复用

    def hotkey_inventory(self):
        if not getattr(self, "_assist_watch", False):
            st = "off"
        else:
            st = "ok" if self._hotkeys_ok else "busy"
        return [
            {"group": "粘贴助手", "name": "选中加入复制", "key": hkmap.label('paste'+str(1)), "state": st},
            {"group": "粘贴助手", "name": "从复制减去选中", "key": hkmap.label('paste'+str(2)), "state": st},
            {"group": "粘贴助手", "name": "复制与选中互换", "key": hkmap.label('paste'+str(3)), "state": st},
        ]

    def rebind_hotkeys(self):
        for op, label in enumerate(self._assist_keys, 1):
            label.setText(hkmap.label("paste" + str(op)))
        if not getattr(self, "_assist_watch", False):
            self._unbind_hotkeys(keep_filter=True)
            ok = False
        else:
            ok = bool(self._bind_hotkeys())
        return [
            ("选中加入复制", hkmap.label('paste'+str(1)), ok),
            ("从复制减去选中", hkmap.label('paste'+str(2)), ok),
            ("复制与选中互换", hkmap.label('paste'+str(3)), ok),
        ]

    def shutdown(self):
        self._clip_op_busy = False
        self._clip_op = None
        self._clear_assist_history()
        self._unbind_hotkeys()
        timer = getattr(self, "_clip_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        if self._clip_watch_connected:
            try:
                cb = QApplication.clipboard()
                if cb is not None:
                    cb.dataChanged.disconnect(self._on_clipboard_changed)
            except Exception:
                pass
            self._clip_watch_connected = False

    def _on_clip_hotkey(self, op: int):
        if not getattr(self, "_assist_watch", False):
            return
        if self._clip_op_busy:
            return
        op = int(op or 0)
        if op not in (1, 2, 3):
            return
        self._begin_clip_op(op)

    def _form_selected_text(self) -> str:
        """录入区里的选中文本（点按钮时焦点在按钮上，不能只看 focusWidget）。"""
        for w in (getattr(self, "inp_content", None), getattr(self, "inp_theme", None)):
            if w is None:
                continue
            try:
                if isinstance(w, QTextEdit):
                    t = _normalize_sel_text(w.textCursor().selectedText() or "")
                elif isinstance(w, QLineEdit):
                    t = _normalize_sel_text(w.selectedText() or "")
                else:
                    continue
                if t:
                    return t
            except Exception:
                continue
        return _local_selected_text()

    def _replace_form_selection(self, text: str) -> bool:
        for w in (getattr(self, "inp_content", None), getattr(self, "inp_theme", None)):
            if w is None:
                continue
            try:
                if isinstance(w, QTextEdit):
                    cur = w.textCursor()
                    if cur.hasSelection():
                        cur.insertText(text or "")
                        return True
                elif isinstance(w, QLineEdit) and w.hasSelectedText():
                    w.insert(text or "")
                    return True
            except Exception:
                continue
        return _replace_local_selection(text)

    def _begin_clip_op(self, op: int):
        """Ctrl+Alt+1/2/3：取当前选中文本 B，与剪贴板 A 做加入/减去/互换。"""
        self._check_assist_history()
        self._clip_op_busy = True
        self._refresh_assist_history_buttons()
        a = ""
        saved = QMimeData()
        try:
            a = _read_clipboard_text()
            cb = QApplication.clipboard()
            if cb is not None:
                saved = _clone_mime(cb.mimeData())
        except Exception:
            pass
        self._clip_op = {
            "op": op,
            "a": a,
            "saved": saved,
            "seq": _clip_seq(),
            "session": self._assist_watch_snap,
        }
        # 本进程前台且控件里有选区：不必模拟 Ctrl+C
        try:
            fg = _USER32.GetForegroundWindow() if _USER32 is not None else 0
        except Exception:
            fg = 0
        if _hwnd_is_self(fg):
            local = self._form_selected_text()
            if local:
                self._finish_clip_op(local)
                return
        QTimer.singleShot(20, self._clip_op_capture)

    def _clip_op_capture(self):
        if not self._clip_op_busy:
            return
        _unstick_modifiers()
        _send_wm(_WM_COPY)
        QTimer.singleShot(70, self._clip_op_after_wm_copy)

    def _clip_op_after_wm_copy(self):
        if not self._clip_op_busy:
            return
        ctx = getattr(self, "_clip_op", None) or {}
        if _clip_seq() != int(ctx.get("seq") or 0):
            self._clip_op_read_b()
            return
        _unstick_modifiers()
        _send_ctrl(_VK_C)
        QTimer.singleShot(90, lambda: self._clip_op_read_b(False))

    def _clip_op_read_b(self, extra=False):
        if not self._clip_op_busy:
            return
        ctx = getattr(self, "_clip_op", None) or {}
        if not ctx:
            return
        b = ""
        try:
            b = _normalize_sel_text(_read_clipboard_text())
        except Exception:
            b = ""
        seq_now = _clip_seq()
        seq0 = int(ctx.get("seq") or 0)
        # 序列号没变：这次 Ctrl+C / WM_COPY 没写进剪贴板
        if seq_now == seq0:
            if not extra:
                QTimer.singleShot(120, lambda: self._clip_op_read_b(True))
                return
            self._clip_op_abort("没有选中文本")
            return
        if not (b or "").strip():
            self._clip_op_abort("没有选中文本")
            return
        self._finish_clip_op(b)

    def _clip_op_restore_saved(self):
        ctx = getattr(self, "_clip_op", None) or {}
        saved = ctx.get("saved")
        if isinstance(saved, QMimeData):
            data = _clone_mime(saved)
            if self._write_clipboard_mime(data):
                return data
        a = ctx.get("a")
        if a:
            data = QMimeData()
            data.setText(a)
            if self._write_clipboard_mime(data):
                return data
        return None

    def _clip_op_abort(self, hint: str):
        restored = self._clip_op_restore_saved()
        if self._assist_history_mime is not None:
            if restored is not None:
                self._assist_history_mime = restored
            else:
                self._check_assist_history()
        self._clip_op_busy = False
        self._clip_op = None
        self._refresh_assist_history_buttons()
        if hint:
            self._show_hint(hint)
            QTimer.singleShot(1400, self._restore_hint_after_op)

    def _restore_hint_after_op(self):
        text = self._last_clip_text or ""
        if text.strip():
            self._set_entry_copied(True, plat=self._whitelist_plat_name(text))
        else:
            self._set_entry_copied(False)

    def _commit_clip_op(self, text: str, hint: str):
        ctx = self._clip_op
        before = ctx["a"]
        if text == before:
            self._clip_op_abort("")
            return
        data = QMimeData()
        data.setText(text)
        if not self._write_clipboard_mime(data):
            self._clip_op_abort("写入剪贴板失败")
            return
        if self._assist_watch and ctx["session"] is self._assist_watch_snap:
            self._assist_undo.append((ctx["saved"], before, text))
            del self._assist_undo[:-_ASSIST_HISTORY_LIMIT]
            self._assist_redo.clear()
            self._assist_history_mime = data
        self._clip_op_busy = False
        self._clip_op = None
        self._refresh_assist_history_buttons()
        self._apply_clipboard_text(text)
        self._show_hint(self._status_with_plat(hint, text))
        QTimer.singleShot(1600, self._restore_hint_after_op)

    def _finish_clip_op(self, b: str):
        ctx = getattr(self, "_clip_op", None) or {}
        op = int(ctx.get("op") or 0)
        a = ctx.get("a") or ""
        b = _normalize_sel_text(b or "")
        if not b:
            self._clip_op_abort("没有选中文本")
            return
        if op == 1:
            self._commit_clip_op(_clip_add(a, b), "已加入选中文本")
            return
        if op == 2:
            if not a:
                self._clip_op_abort("复制是空的")
                return
            new, found = _clip_sub(a, b)
            if not found:
                self._clip_op_abort("选中内容不在复制里")
                return
            self._commit_clip_op(new, "已从复制中减去选中文本")
            return
        if op == 3:
            self._clip_op_do_swap(a, b)
            return
        self._clip_op_abort("")

    def _clip_op_do_swap(self, a: str, b: str):
        """选区换成 A，剪贴板换成 B。"""
        try:
            fg = _USER32.GetForegroundWindow() if _USER32 is not None else 0
        except Exception:
            fg = 0
        if _hwnd_is_self(fg) and self._replace_form_selection(a):
            self._commit_clip_op(b, "已互换复制与选中文本")
            return
        # 外进程：剪贴板先放 A，Ctrl+V 覆盖选区，再把剪贴板改成 B
        self._swap_b = b
        try:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(a or "")
        except Exception:
            log.exception("互换：写入 A 失败")
            self._clip_op_abort("互换失败")
            return
        QTimer.singleShot(40, self._clip_op_swap_ctrl_v)

    def _clip_op_swap_ctrl_v(self):
        if not self._clip_op_busy:
            return
        # 只走 Ctrl+V：WM_PASTE 在原生编辑框也会成功，再 Ctrl+V 会贴两次
        _unstick_modifiers()
        _send_ctrl(_VK_V)
        QTimer.singleShot(70, self._clip_op_swap_finish)

    def _clip_op_swap_finish(self):
        if not self._clip_op_busy:
            return
        b = getattr(self, "_swap_b", None)
        self._swap_b = None
        self._commit_clip_op(b or "", "已互换复制与选中文本")

    def _action_icon_colors(self, frozen: bool):
        if frozen:
            try:
                c = tk("text_faint") or "#64748B"
            except Exception:
                c = "#64748B"
            return c, c
        try:
            copy_c = tk("text_mut") or "#9fb0d7"
        except Exception:
            copy_c = "#9fb0d7"
        return copy_c, "#f87171"

    def _set_selection_actions_frozen(self, frozen: bool):
        """未选卡片：复制/删除保持可见但灰化冻结；选中后解冻。"""
        frozen = bool(frozen)
        self._actions_frozen = frozen
        if hasattr(self, "edit_icons"):
            self.edit_icons.setVisible(True)
        specs = (
            (self.btn_copy, "先点一张卡片后再复制", "复制为新卡片"),
            (self.btn_delete, "先点一张卡片后再删除", "删除此卡片"),
        )
        for btn, tip_frozen, tip_on in specs:
            btn.setVisible(True)
            btn.setEnabled(not frozen)
            btn.setCursor(Qt.ForbiddenCursor if frozen else Qt.PointingHandCursor)
            btn.setToolTip(tip_frozen if frozen else tip_on)
            try:
                st = btn.style()
                if st is not None:
                    st.unpolish(btn)
                    st.polish(btn)
            except Exception:
                pass
        copy_c, del_c = self._action_icon_colors(frozen)
        self.btn_copy.setIcon(_clipboard_icon(_ICON_GLYPH, copy_c))
        self.btn_delete.setIcon(_trash_icon(_ICON_GLYPH, del_c))

    def _clear_form(self):
        self._selected_id = None
        self._editing_id = None
        self._replace_armed = False
        self._capture_pending = False
        self.inp_theme.clear()
        self.inp_content.clear()
        self.color_bar.set_color(DEFAULT_COLOR)
        self.btn_save.setText("保存")
        self.btn_save.setEnabled(False)
        self._set_selection_actions_frozen(True)
        self._set_theme_mode("draft")
        self._set_entry_copied(False)
        self._mark_selected()

    def _bump_use_count(self, record_id):
        records = _load_records()
        for r in records:
            if r.get("id") == record_id:
                r["use_count"] = int(r.get("use_count") or 0) + 1
                break
        _save_records(records)
        self._all_records = records

    def _copy_text_without_history(self, text: str):
        """写入系统剪贴板，但不记入本页第一行的复制记录。"""
        data = QMimeData()
        data.setText(text or "")
        data.setData(_HISTORY_COPY_MIME, b"1")
        self._ignore_clip += 1
        try:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setMimeData(data)
        except Exception:
            log.exception("粘贴卡复制失败")
        QTimer.singleShot(80, self._release_ignore_clip)

    def _click_card(self, record):
        """单击卡片：复制内容 + 选中 + 进入主题/内容编辑。

        「替换中……」时：不打开这张卡，只把它的内容换成当前内容框里的文字。
        """
        if getattr(self, "_assist_watch", False):
            return
        if self._replace_armed:
            self._commit_replace(record)
            return
        content = record.get("content") or ""
        self._copy_text_without_history(content)
        self._bump_use_count(record.get("id"))

        rid = record.get("id")
        # 已在编辑同一张：只复制+提示，不重刷表单（避免抖动）
        if self._editing_id is not None and str(self._editing_id) == str(rid):
            self._selected_id = rid
            self._set_selection_actions_frozen(False)
            self._mark_selected()
            self._set_entry_copied(True, plat=self._whitelist_plat_name(content))
            return

        self._enter_edit(record, copied=True)

    def _enter_edit(self, record, copied: bool = False):
        self._capture_pending = False
        self._replace_armed = False
        same = (
            self._editing_id is not None
            and str(self._editing_id) == str(record.get("id"))
        )
        self._selected_id = record.get("id")
        self._editing_id = record.get("id")
        theme = record.get("theme") or record.get("title") or ""
        # 同卡重复进入时不要反复 setText/setPlainText（会重置光标并触发布局）
        if not same:
            self._applying_clip = True
            try:
                self.inp_content.setPlainText(record.get("content") or "")
            finally:
                self._applying_clip = False
            self.color_bar.set_color(record.get("color") or DEFAULT_COLOR)
        self._last_clip_text = record.get("content") or ""
        self._set_theme_mode(
            "card",
            color=record.get("color") or DEFAULT_COLOR,
            theme_text=theme if not same else None,
        )
        self.btn_save.setText("更新")
        self._sync_save_button()
        self._set_selection_actions_frozen(False)
        self._mark_selected()
        if copied:
            self._set_entry_copied(
                True, plat=self._whitelist_plat_name(record.get("content") or "")
            )
        else:
            self._set_entry_status("已选中卡片，改完后点更新。", "warn")
        # 点卡：只选中并填入数据，不进入主题/内容文本编辑（不抢光标、不闪烁插入符）
        # 用户若要改字，再自己点对应输入框即可
        self.inp_theme.clearFocus()
        self.inp_content.clearFocus()
        self.setFocus(Qt.OtherFocusReason)

    def _on_save_clicked(self):
        """保存 / 替换内容。替换要先点按钮，再点右侧的卡。"""
        if getattr(self, "_assist_watch", False) or getattr(self, "_saving", False):
            return
        if self._replace_armed:
            self._replace_armed = False
            self._sync_save_button()
            self._set_entry_status("已取消替换。", "warn")
            return
        theme = ""
        content = ""
        try:
            theme = self.inp_theme.text().strip()
            content = self.inp_content.toPlainText().strip()
        except Exception:
            theme = ""
            content = ""
        if content and not theme:
            self._replace_armed = True
            self._editing_id = None
            self._selected_id = None
            self._set_selection_actions_frozen(True)
            self._mark_selected()
            self._sync_save_button()
            self._set_entry_status("点右侧卡片替换内容", "warn")
            return
        self._save()

    def _commit_replace(self, record):
        """替换中：把当前内容写入这张已有卡，不打开它。"""
        content = ""
        try:
            content = self.inp_content.toPlainText().strip()
        except Exception:
            content = ""
        if not content:
            self._replace_armed = False
            self._sync_save_button()
            self._show_hint("内容不能为空")
            return
        records = _sorted_by_order(_load_records())
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        found = None
        for r in records:
            if str(r.get("id")) == str(record.get("id")):
                r["content"] = content
                r["date"] = now
                found = r
                break
        if found is None:
            self._replace_armed = False
            self._sync_save_button()
            self._show_hint("找不到要替换的卡片")
            return
        name = (found.get("theme") or found.get("title") or "此卡片").strip() or "此卡片"
        self._replace_armed = False
        self._after_record_write(records, f"已替换「{name}」")

    def _after_record_write(self, records, hint: str):
        self._saving = True
        try:
            _save_records(records)
        finally:
            self._saving = False
        self._selected_id = None
        self._editing_id = None
        self._replace_armed = False
        self._capture_pending = False
        self.inp_theme.blockSignals(True)
        self.inp_theme.clear()
        self.inp_theme.blockSignals(False)
        self.inp_content.clear()
        self.color_bar.set_color(DEFAULT_COLOR)
        self.btn_save.setText("保存")
        self.btn_save.setEnabled(False)
        self._set_selection_actions_frozen(True)
        self._set_theme_mode("draft")
        self._set_entry_copied(False)
        self._show_hint(hint)
        QTimer.singleShot(1400, lambda: self._set_entry_copied(False))
        self._all_records = records
        self._refresh_cards()

    def _save(self):
        theme = self.inp_theme.text().strip()
        content = self.inp_content.toPlainText().strip()
        color = self.color_bar.color()

        if not content:
            self._show_hint("内容不能为空")
            return

        if not theme:
            theme = content[:12] + ("…" if len(content) > 12 else "")

        records = _sorted_by_order(_load_records())
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        is_update = bool(self._editing_id)

        if is_update:
            found = False
            for r in records:
                if r.get("id") == self._editing_id:
                    r["theme"] = theme
                    r["title"] = theme
                    r["content"] = content
                    r["color"] = color
                    r["date"] = now
                    found = True
                    break
            if not found:
                is_update = False
                self._editing_id = None

        if not is_update:
            max_order = max((int(r.get("order") or 0) for r in records), default=-1)
            records.append({
                "id": datetime.now().strftime("%Y%m%d%H%M%S%f"),
                "theme": theme,
                "title": theme,
                "content": content,
                "color": color,
                "date": now,
                "use_count": 0,
                "order": max_order + 1,
            })

        self._after_record_write(records, "已更新" if is_update else "已保存")

    def _cancel_edit(self):
        """空白处：取消选中。替换中或外部复制还在时，不清内容框。"""
        if getattr(self, "_assist_watch", False):
            return
        if self._replace_armed or (self._capture_pending and self._editing_id is None):
            self._replace_armed = False
            self._selected_id = None
            self._set_selection_actions_frozen(True)
            self._mark_selected()
            self._apply_entry_frame("")
            self._sync_save_button()
            text = ""
            try:
                text = self.inp_content.toPlainText()
            except Exception:
                text = ""
            if self._capture_pending:
                self._set_entry_copied(True, plat=self._whitelist_plat_name(text))
            else:
                self._set_entry_status("已取消替换。", "warn")
            return
        self._clear_form()

    @staticmethod
    def _next_copy_theme(base_theme: str, existing_themes: set) -> str:
        """生成「名字 + 序号」：豆绘1 → 豆绘2；Grok → Grok2（遇重名递增）。"""
        name = (base_theme or "未命名").strip() or "未命名"
        m = re.match(r"^(.*?)(\d+)$", name)
        if m:
            stem, start = m.group(1), int(m.group(2))
        else:
            stem, start = name, 1
        n = start + 1
        # 防止 stem 为空时只剩纯数字
        while True:
            candidate = f"{stem}{n}" if stem else str(n)
            if candidate not in existing_themes:
                return candidate
            n += 1

    def _duplicate_selected(self):
        """「复制」：在仓库中新增一张 名字+序号 的同内容卡片（基于选中/编辑中的卡）。"""
        rid = self._active_card_id()
        if not rid:
            self._show_hint("请先选卡片")
            return

        # 编辑态以表单为准；仅选中时以原卡为准
        theme = self.inp_theme.text().strip() if self._editing_id else ""
        content = self.inp_content.toPlainText().strip() if self._editing_id else ""
        color = self.color_bar.color() if self._editing_id else ""

        src = next(
            (r for r in self._all_records if r.get("id") == rid),
            None,
        )
        if src is None:
            records_disk = _load_records()
            src = next((r for r in records_disk if r.get("id") == rid), None)
        if src is None and not content:
            self._show_hint("找不到卡片")
            return

        if not content:
            content = (src or {}).get("content") or ""
        if not content:
            self._show_hint("内容为空")
            return
        if not theme:
            theme = (src or {}).get("theme") or (src or {}).get("title") or "未命名"
        if not color:
            color = (src or {}).get("color") or DEFAULT_COLOR

        records = _sorted_by_order(_load_records())
        existing = {
            (r.get("theme") or r.get("title") or "").strip()
            for r in records
        }
        new_theme = self._next_copy_theme(theme, existing)

        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        # 插在当前卡后面
        src_order = int((src or {}).get("order") or 0)
        new_rec = {
            "id": datetime.now().strftime("%Y%m%d%H%M%S%f"),
            "theme": new_theme,
            "title": new_theme,
            "content": content,
            "color": color,
            "date": now,
            "use_count": 0,
            "order": src_order + 1,
        }
        # 其后卡片 order +1
        for r in records:
            if int(r.get("order") or 0) > src_order:
                r["order"] = int(r.get("order") or 0) + 1
        records.append(new_rec)
        records = _reindex(_sorted_by_order(records))
        _save_records(records)
        self._all_records = records
        self._refresh_cards()
        # 进入新卡编辑态，方便继续改
        self._enter_edit(new_rec, copied=False)
        self._show_hint(f"已复制为 {new_theme}")
        QTimer.singleShot(1600, self._restore_hint_after_op)

    def _delete_selected(self):
        """「删除」：删掉当前选中（或编辑中）的卡片。"""
        rid = self._active_card_id()
        if not rid:
            self._show_hint("请先选卡片")
            return
        record = next(
            (r for r in self._all_records if r.get("id") == rid),
            None,
        )
        if record is None:
            # 内存与磁盘不一致时兜底
            records = _load_records()
            record = next((r for r in records if r.get("id") == rid), None)
        if record is None:
            self._clear_form()
            self._show_hint("找不到卡片")
            return
        self._delete(record)

    def _delete(self, record):
        if getattr(self, "_assist_watch", False):
            return
        theme = record.get("theme") or record.get("title") or "此卡片"
        ret = QMessageBox.question(
            self, "删除",
            f"删除「{theme}」？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ret != QMessageBox.Yes:
            return
        records = [r for r in _load_records() if r.get("id") != record.get("id")]
        records = _reindex(_sorted_by_order(records))
        _save_records(records)
        rid = record.get("id")
        if self._editing_id == rid or self._selected_id == rid:
            self._clear_form()
        self._all_records = records
        self._refresh_cards()

    def _reorder_cards(self, src_id: str, tgt_id: str, insert_after: bool = False):
        if getattr(self, "_assist_watch", False):
            return
        records = _sorted_by_order(_load_records())
        src = next((r for r in records if str(r.get("id")) == str(src_id)), None)
        if src is None:
            return
        records = [r for r in records if str(r.get("id")) != str(src_id)]
        tgt_index = next((i for i, r in enumerate(records) if str(r.get("id")) == str(tgt_id)), None)
        if tgt_index is None:
            records.append(src)
        else:
            insert_at = tgt_index + 1 if insert_after else tgt_index
            records.insert(insert_at, src)
        records = _reindex(records)
        _save_records(records)
        self._all_records = records
        self._refresh_cards()

    def _reorder_to_end(self, src_id: str):
        if getattr(self, "_assist_watch", False):
            return
        records = _sorted_by_order(_load_records())
        src = next((r for r in records if str(r.get("id")) == str(src_id)), None)
        if src is None:
            return
        records = [r for r in records if str(r.get("id")) != str(src_id)]
        records.append(src)
        records = _reindex(records)
        _save_records(records)
        self._all_records = records
        self._refresh_cards()
