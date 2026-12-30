# pages/page_custom_keys.py
# 自定义键：复制选中文字到系统剪贴板，或按条件移动文件。
# 同名不覆盖，自动加序号。规则存在 userdata/user.txt 的 custom_keys 段。

from __future__ import annotations

import os
import shutil
import sys
import threading
import uuid
import ctypes
from datetime import datetime
from ctypes import wintypes

from PyQt5.QtCore import QAbstractNativeEventFilter, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QIcon, QPixmap
from PyQt5.QtWidgets import (
    QButtonGroup, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QStyledItemDelegate, QStyle, QVBoxLayout, QWidget,
)

from styles.style_all import (
    CARD_BOTTOM_GAP, CARD_LEFT_GAP, CARD_RIGHT_GAP, CARD_TITLE_BODY_GAP,
    CARD_TOP_GAP, PAGE_COLUMN_GAP, PAGE_ROW_GAP, make_card, restyle_card_frame, theme,
)
from styles.tool_widgets import ToolSwitch, tool_icon
from utils.cursor_toast import show_cursor_toast
from utils.logger import get_logger

log = get_logger(__name__)

# 热键 id 避开速存 0x1002–0x1006、截图 0x1010、粘贴 0x1020、F7 0x1030。
_HK_BASE = 0x1050
_HK_SLOTS = 24
_DEST_MAX = 12
_WM_HOTKEY = 0x0312
_MOD_BITS = {"alt": 0x0001, "ctrl": 0x0002, "shift": 0x0004, "win": 0x0008}
_MOD_ORDER = ("ctrl", "alt", "shift", "win")
_MOD_NOREPEAT = 0x4000
_MOD_TITLE = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}

# 这些组合已经是系统或本程序的固定热键，点选时直接拒绝。
_RESERVED = {
    (frozenset(), 0x73): "F4 是速存图文的快捷键",
    (frozenset(), 0x75): "F6 是速存录制的快捷键",
    (frozenset(), 0x76): "F7 是静默复制的快捷键",
    (frozenset(), 0x77): "F8 是速存建夹的快捷键",
    (frozenset(), 0x78): "F9 是速存建夹的快捷键",
    (frozenset(["alt"]), 0x73): "Alt＋F4 是关闭窗口的快捷键",
    (frozenset(["alt"]), 0x31): "Alt＋1 是速存图片的快捷键",
    (frozenset(["alt"]), 0x32): "Alt＋2 是区域录屏的快捷键",
    (frozenset(["alt"]), 0x33): "Alt＋3 是区域录屏的快捷键",
    (frozenset(["alt"]), 0xC0): "Alt＋· 是急速输入法的快捷键",
    (frozenset(["ctrl", "alt"]), 0x31): "Ctrl＋Alt＋1 是粘贴助手的快捷键",
    (frozenset(["ctrl", "alt"]), 0x32): "Ctrl＋Alt＋2 是粘贴助手的快捷键",
    (frozenset(["ctrl", "alt"]), 0x33): "Ctrl＋Alt＋3 是粘贴助手的快捷键",
}

try:
    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
except Exception:  # pragma: no cover
    _USER32 = ctypes.windll.user32


def canonical_mods(mods) -> list:
    found = {str(name) for name in (mods or [])}
    return [name for name in _MOD_ORDER if name in found]


def mods_to_bits(mods) -> int:
    bits = _MOD_NOREPEAT
    for name in canonical_mods(mods):
        bits |= _MOD_BITS[name]
    return bits


def vk_text(vk: int) -> str:
    try:
        vk = int(vk)
    except (TypeError, ValueError):
        return ""
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x60 <= vk <= 0x69:
        return str(vk - 0x60)
    if 0x70 <= vk <= 0x7B:
        return f"F{vk - 0x6F}"
    return ""


def _fkey_number(text: str) -> int:
    if not text.startswith("F"):
        return 0
    try:
        number = int(text[1:])
    except ValueError:
        return 0
    return number if 1 <= number <= 12 else 0


def hotkey_label(mods, vk) -> str:
    text = vk_text(vk)
    if not text:
        return ""
    parts = [_MOD_TITLE[name] for name in canonical_mods(mods)]
    if not parts and not _fkey_number(text):
        return ""
    parts.append(text)
    return "＋".join(parts)


def shortcut_text(mods, vk) -> str:
    label = hotkey_label(mods, vk)
    return label.replace("＋", " + ") if label else "未设置"


def grid_choice(mods, vk):
    """能对上 F1–F12 时返回功能键文字和 F 键文字。没有功能键时左边是空。"""
    names = canonical_mods(mods)
    text = vk_text(vk)
    if not _fkey_number(text):
        return "", ""
    if len(names) > 1 or (names and names[0] not in ("ctrl", "alt", "shift")):
        return "", ""
    mod = _MOD_TITLE[names[0]] if names else ""
    return mod, text


def reserved_reason(mods, vk) -> str:
    try:
        vk = int(vk)
    except (TypeError, ValueError):
        return ""
    return _RESERVED.get((frozenset(canonical_mods(mods)), vk), "")


def combo_taken(rules, rule_id, mods, vk) -> bool:
    want = (tuple(canonical_mods(mods)), int(vk))
    for rule in rules or []:
        if rule.get("id") == rule_id or not int(rule.get("vk") or 0):
            continue
        got = (tuple(canonical_mods(rule.get("mods"))), int(rule.get("vk") or 0))
        if got == want:
            return True
    return False


def parse_extensions(text: str) -> set:
    raw = (text or "").replace("，", ",").replace("、", ",").replace(";", ",")
    found = set()
    for part in raw.split(","):
        for token in part.split():
            ext = token.strip().lstrip(".").lower()
            if ext:
                found.add(ext)
    return found


def is_inside(folder: str, path: str) -> bool:
    """path 是否在 folder 里面。folder 自己不算。"""
    try:
        parent = os.path.normcase(os.path.abspath(folder))
        child = os.path.normcase(os.path.abspath(path))
    except (OSError, ValueError):
        return False
    if parent == child:
        return False
    try:
        return os.path.commonpath([parent, child]) == parent
    except ValueError:
        return False


def path_matches(path: str, rule: dict) -> bool:
    if not path or not os.path.exists(path):
        return False
    if rule.get("condition") == "none":
        return True
    extensions = parse_extensions(rule.get("extensions") or "")
    if extensions:
        if os.path.isdir(path):
            return False
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        if ext not in extensions:
            return False
    needle = str(rule.get("name_contains") or "").strip().casefold()
    if needle and needle not in os.path.basename(path).casefold():
        return False
    under = str(rule.get("under_folder") or "").strip()
    if under and not is_inside(under, path):
        return False
    return True


def prune_nested(paths) -> list:
    """选中文件夹时，不再单独处理它里面同样被选中的项目。"""
    cleaned = []
    seen = set()
    for raw in paths or []:
        if not raw:
            continue
        path = os.path.abspath(str(raw))
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(path)
    kept = []
    for path in cleaned:
        if any(os.path.isdir(other) and is_inside(other, path) for other in cleaned):
            continue
        kept.append(path)
    return kept


def unique_destination(dest_dir: str, src: str) -> str:
    name = os.path.basename(os.path.normpath(src))
    if os.path.isdir(src):
        stem, ext = name, ""
    else:
        stem, ext = os.path.splitext(name)
    candidate = os.path.join(dest_dir, name)
    number = 1
    while os.path.exists(candidate):
        candidate = os.path.join(dest_dir, f"{stem} ({number}){ext}")
        number += 1
        if number > 999:
            raise OSError("同名文件太多")
    return candidate


def _placed_into_itself(src: str, dest_dir: str) -> bool:
    if not os.path.isdir(src):
        return False
    dest = os.path.abspath(dest_dir)
    src_abs = os.path.abspath(src)
    if os.path.normcase(dest) == os.path.normcase(src_abs):
        return True
    return is_inside(src_abs, dest)


def execute_transfers(paths, dest_dir: str, action: str) -> dict:
    """复制或移动。同名自动加序号，不覆盖已有文件。"""
    ok = skip = err = 0
    errors = []
    verb = "move" if action == "move" else "copy"
    dest_dir = os.path.abspath(dest_dir)
    for src in paths or []:
        src = os.path.abspath(str(src))
        if not os.path.exists(src):
            skip += 1
            continue
        if _placed_into_itself(src, dest_dir):
            skip += 1
            errors.append("不能放到自己里面")
            continue
        src_dir = os.path.normcase(os.path.dirname(src))
        if verb == "move" and src_dir == os.path.normcase(dest_dir):
            skip += 1
            continue
        try:
            target = unique_destination(dest_dir, src)
            if os.path.isdir(src):
                if verb == "copy":
                    shutil.copytree(src, target)
                else:
                    shutil.move(src, target)
            elif verb == "copy":
                shutil.copy2(src, target)
            else:
                shutil.move(src, target)
            ok += 1
        except OSError as exc:
            err += 1
            errors.append(str(exc)[:80])
            log.warning("自定义键%s失败 src=%s err=%s", "移动" if verb == "move" else "复制", src, exc)
    return {"ok": ok, "skip": skip, "err": err, "errors": errors[:3]}


def run_rule(rule: dict, collect=None):
    if rule.get("action") == "copy_text":
        return "文本复制需在主线程执行", "err", 0, 0, 1
    """执行一条规则。返回 (状态, 颜色, 成功数, 跳过数, 失败数)。"""
    dest = str(rule.get("dest") or "").strip()
    if not dest or not os.path.isdir(dest):
        return "目标文件夹不存在", "err", 0, 0, 0
    unconditional = rule.get("condition") == "none"
    under = "" if unconditional else str(rule.get("under_folder") or "").strip()
    if under and not os.path.isdir(under):
        return "条件里的文件夹不存在", "err", 0, 0, 0
    source = rule.get("source") or "explorer"
    if collect is None:
        paths, reason = collect_source_paths(
            source, allow_background=bool(rule.get("_allow_background")),
            context=rule.get("_explorer_context"))
    else:
        paths, reason = collect(source)
    if not paths:
        return reason or "没有文件", "warn", 0, 0, 0
    matched = prune_nested([path for path in paths if path_matches(path, rule)])
    if not matched:
        return "没有符合条件的文件", "warn", 0, 0, 0
    result = execute_transfers(matched, dest, rule.get("action") or "copy")
    verb = "已移动" if rule.get("action") == "move" else "已复制"
    if result["ok"]:
        accent = "warn" if result["err"] or result["skip"] else "ok"
        return f"{verb} {result['ok']} 个", accent, result["ok"], result["skip"], result["err"]
    if result["err"]:
        return "没有完成", "err", 0, result["skip"], result["err"]
    detail = result["errors"][0] if result["errors"] else "没有文件被处理"
    return detail, "warn", 0, result["skip"], 0


def register_hotkey(hotkey_id: int, mods: int, vk: int) -> bool:
    if not sys.platform.startswith("win"):
        return False
    try:
        return bool(_USER32.RegisterHotKey(None, int(hotkey_id), int(mods), int(vk)))
    except Exception:
        log.exception("注册自定义键失败 id=%s", hotkey_id)
        return False


def unregister_hotkey(hotkey_id: int) -> None:
    try:
        _USER32.UnregisterHotKey(None, int(hotkey_id))
    except Exception:
        pass


def collect_source_paths(source: str, allow_background: bool = False, context=None):
    if source == "clipboard":
        return _clipboard_files()
    return _explorer_selection(allow_background=allow_background, context=context)


def _clipboard_files():
    try:
        import win32clipboard
    except Exception:
        return [], "缺少读取剪贴板所需的组件"
    last = ""
    for _ in range(3):
        try:
            win32clipboard.OpenClipboard()
            try:
                if not win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_HDROP):
                    return [], "剪贴板里没有文件"
                data = win32clipboard.GetClipboardData(win32clipboard.CF_HDROP)
            finally:
                win32clipboard.CloseClipboard()
            paths = [str(path) for path in (data or []) if str(path or "").strip()]
            if not paths:
                return [], "剪贴板里没有文件"
            return paths, ""
        except Exception as exc:
            last = str(exc)
    log.warning("读取剪贴板文件失败 %s", last)
    return [], "剪贴板正被占用"


def _explorer_context(gui, hwnd=None):
    """Win11 的多个标签共用顶层 HWND，最上层的标签子窗口才是活动视图。"""
    if hwnd is None:
        hwnd = int(gui.GetForegroundWindow() or 0)
    if not hwnd:
        return 0, 0, False
    tab = gui.FindWindowEx(hwnd, 0, "ShellTabWindowClass", None)
    multi = bool(tab and gui.FindWindowEx(hwnd, tab, "ShellTabWindowClass", None))
    return hwnd, int(tab or 0), multi


def _tab_handle(window):
    import pythoncom
    from win32com.shell import shell
    provider = window._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider)
    browser = provider.QueryService(shell.IID_IShellBrowser, shell.IID_IShellBrowser)
    return int(browser.GetWindow())


def _window_paths(window):
    items = window.Document.SelectedItems()
    paths = []
    for index in range(int(items.Count)):
        path = str(items.Item(index).Path or "")
        if not path:
            return [], "选中项没有可用的文件路径"
        paths.append(path)
    if not paths:
        return [], "当前标签页没有选中文件"
    return paths, ""


def _read_explorer_view(windows, gui, context, allow_background=False):
    hwnd, tab, multi = context
    by_handle = {}
    for window in windows:
        try:
            handle = int(window.HWND)
            if handle != hwnd and not allow_background:
                continue
            if os.path.basename(str(window.FullName or "")).lower() != "explorer.exe":
                continue
            by_handle.setdefault(handle, []).append(window)
        except Exception:
            continue
    if hwnd not in by_handle:
        if not allow_background:
            return [], "请先点到资源管理器窗口"
        order = []
        gui.EnumWindows(lambda h, _: order.append(int(h)) or True, None)
        hwnd = next((h for h in order if h in by_handle), None)
        if not hwnd:
            return [], "没有打开的资源管理器窗口"
        hwnd, tab, multi = _explorer_context(gui, hwnd)
    candidates = by_handle[hwnd]
    if multi or len(candidates) > 1:
        # 不按选中数量猜测标签，后台标签可能也保留了选区。
        matches = []
        for window in candidates:
            try:
                if tab and _tab_handle(window) == tab:
                    matches.append(window)
            except Exception:
                log.debug("读取资源管理器标签句柄失败", exc_info=True)
        if len(matches) != 1:
            return [], "无法确认当前标签页，未处理文件"
        candidates = matches
    result = _window_paths(candidates[0])
    if _explorer_context(gui, hwnd if allow_background else None)[:2] != (hwnd, tab):
        return [], "窗口或标签页已切换，请重新按快捷键"
    return result


def _explorer_selection(allow_background: bool = False, context=None):
    try:
        import pythoncom
        import win32com.client
        import win32gui
    except ImportError:
        return [], "缺少读取资源管理器所需的组件"
    pythoncom.CoInitialize()
    try:
        context = context or _explorer_context(win32gui)
        return _read_explorer_view(
            win32com.client.Dispatch("Shell.Application").Windows(),
            win32gui, context, allow_background)
    except Exception as exc:
        log.exception("读取资源管理器选中项失败")
        if getattr(exc, "hresult", None) == -2147024891 or "拒绝访问" in str(exc):
            return [], "资源管理器拒绝访问选中项"
        return [], "无法读取资源管理器选中项，请重试"
    finally:
        pythoncom.CoUninitialize()


def new_rule(name: str) -> dict:
    return {
        "id": uuid.uuid4().hex[:12],
        "name": name,
        "enabled": True,
        "mods": [],
        "vk": 0,
        "source": "explorer",
        "condition": "none",
        "extensions": "",
        "name_contains": "",
        "under_folder": "",
        "action": "copy_text",
        "dests": [],
        "dest": "",
    }


def rule_from_json(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    rule = new_rule("规则")
    rule["id"] = str(raw.get("id") or rule["id"])[:24]
    name = str(raw.get("name") or "").strip()[:40]
    rule["name"] = name or "规则"
    rule["enabled"] = bool(raw.get("enabled", True))
    rule["mods"] = canonical_mods(raw.get("mods"))
    try:
        vk = int(raw.get("vk") or 0)
    except (TypeError, ValueError):
        vk = 0
    text = vk_text(vk)
    bare_fkey = bool(text) and not rule["mods"] and _fkey_number(text)
    rule["vk"] = vk if text and (rule["mods"] or bare_fkey) else 0
    if not rule["vk"]:
        rule["mods"] = []
    rule["source"] = "clipboard" if raw.get("source") == "clipboard" else "explorer"
    rule["extensions"] = str(raw.get("extensions") or "").strip()[:200]
    rule["name_contains"] = str(raw.get("name_contains") or "").strip()[:80]
    rule["under_folder"] = str(raw.get("under_folder") or "").strip()
    mode = raw.get("condition")
    if mode not in ("none", "filter"):
        mode = "filter" if (
            rule["extensions"] or rule["name_contains"] or rule["under_folder"]
        ) else "none"
    rule["condition"] = mode
    # 旧配置 copy 始终复制文件，不自动转成移动。
    action = raw.get("action")
    rule["action"] = action if action in ("move", "copy_text") else "copy"
    rule["dests"], rule["dest"] = dest_state(raw.get("dests"), raw.get("dest"))
    return rule


def dest_state(dests, dest) -> tuple:
    """整理目标文件夹。返回 (列表, 当前使用的一个)。"""
    found = []
    for raw in dests or []:
        path = str(raw or "").strip()
        if path and path not in found:
            found.append(path)
        if len(found) >= _DEST_MAX:
            break
    active = str(dest or "").strip()
    if active and active not in found and len(found) < _DEST_MAX:
        found.insert(0, active)
    if active not in found:
        active = found[0] if found else ""
    return found, active


def _rule_fields(rule: dict):
    label = hotkey_label(rule.get("mods"), rule.get("vk")) or "未设键"
    action = {"move": "移动文件", "copy_text": "复制文本"}.get(rule.get("action"), "复制文件")
    return rule.get("name") or "规则", label, action


_RULE_HEIGHT = 30


class _DestinationDelegate(QStyledItemDelegate):
    """大号目录名搭配文件夹图标，下一行显示可区分同名目录的路径。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.folder = tool_icon("folder", 36)

    def sizeHint(self, option, index):
        return QSize(0, 58)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        selected = bool(option.state & QStyle.State_Selected)
        rect = option.rect.adjusted(2, 2, -2, -2)
        painter.setPen(Qt.NoPen)
        if selected or option.state & QStyle.State_MouseOver:
            painter.setBrush(QColor("#0879e7") if selected else QColor(120, 153, 222, 40))
            painter.drawRoundedRect(rect, 8, 8)
        painter.drawPixmap(rect.x() + 8, rect.y() + 9, self.folder)
        path = str(index.data(Qt.UserRole) or "")
        name = os.path.basename(os.path.normpath(path)) or path
        line = rect.adjusted(53, 4, -8, -26)
        font = option.font
        font.setPixelSize(17)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff" if selected or theme.is_dark else "#202431"))
        painter.drawText(line, Qt.AlignVCenter | Qt.AlignLeft,
                         painter.fontMetrics().elidedText(name, Qt.ElideMiddle, line.width()))
        font.setBold(False)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor("#e8f3ff" if selected else "#b6bdce" if theme.is_dark else "#535e72"))
        painter.drawText(line.translated(0, 21), Qt.AlignVCenter | Qt.AlignLeft,
                         painter.fontMetrics().elidedText(path, Qt.ElideMiddle, line.width()))
        painter.restore()


class _DestinationList(QListWidget):
    folderDropped = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DropOnly)
        self.setDropIndicatorShown(False)

    @staticmethod
    def _folders(event):
        if not event.possibleActions() & Qt.CopyAction:
            return []
        return [os.path.normpath(url.toLocalFile()) for url in event.mimeData().urls()
                if url.isLocalFile() and os.path.isdir(url.toLocalFile())]

    def dragEnterEvent(self, event):
        if self.isEnabled() and self._folders(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        event.setDropAction(Qt.CopyAction)
        event.accept()

    def dropEvent(self, event):
        folders = self._folders(event)
        if not self.isEnabled() or not folders:
            event.ignore()
            return
        # 仅记录目标路径，不让资源管理器执行移动或删除。
        event.setDropAction(Qt.CopyAction)
        event.accept()
        for folder in folders:
            self.folderDropped.emit(folder)


class _RuleList(QListWidget):
    """只对规则列表允许再次单击取消，目标目录仍保持单选。"""

    _clear_on_release = False

    def mousePressEvent(self, event):
        item = self.itemAt(event.pos())
        self._clear_on_release = (
            event.button() == Qt.LeftButton and (item is None or item.isSelected())
        )
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        clear = self._clear_on_release and event.button() == Qt.LeftButton
        self._clear_on_release = False
        super().mouseReleaseEvent(event)
        if clear and self.itemAt(event.pos()) in (None, self.currentItem()):
            self.setCurrentRow(-1)

    def mouseDoubleClickEvent(self, event):
        self._clear_on_release = False
        item = self.itemAt(event.pos())
        if event.button() == Qt.LeftButton and item is not None:
            # 双击的第一次释放可能已取消选中，先恢复目标再改名。
            self.setCurrentItem(item)
            self.itemDoubleClicked.emit(item)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _RuleRowDelegate(QStyledItemDelegate):
    """启用用绿色底，停用用灰色底。文字不变。选中再加蓝框。"""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = option.rect.adjusted(1, 1, -1, -1)
        enabled = bool(index.data(Qt.UserRole + 1))
        selected = bool(option.state & QStyle.State_Selected)
        dark = theme.is_dark
        if enabled:
            fill = QColor(36, 130, 78, 150 if selected else 78) if dark else QColor(214, 242, 222)
        else:
            fill = QColor(255, 255, 255, 36 if selected else 18) if dark else QColor(226, 230, 236)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 6, 6)
        if selected:
            painter.setPen(QPen(QColor("#0a84ff"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 5, 5)
        name, shortcut, action = index.data(Qt.UserRole + 2)
        fg = QColor("#f5f6fb" if dark else "#202431")
        muted = QColor("#c5ccda" if dark else "#495366")
        row = rect.adjusted(9, 0, -9, 0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#30d158" if enabled else "#9399a5"))
        painter.drawEllipse(row.left(), row.center().y() - 3, 7, 7)
        row.adjust(14, 0, 0, 0)
        painter.setPen(muted)
        painter.drawText(row, Qt.AlignRight | Qt.AlignVCenter, action)
        row.adjust(0, 0, -option.fontMetrics.horizontalAdvance(action) - 9, 0)
        font = option.font
        font.setPixelSize(12)
        painter.setFont(font)
        fm = painter.fontMetrics()
        width = min(fm.horizontalAdvance(shortcut) + 14, row.width() // 2)
        badge = row.adjusted(row.width() - width, 4, 0, -4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 28) if dark else QColor(35, 56, 80, 22))
        painter.drawRoundedRect(badge, 5, 5)
        painter.setPen(fg)
        painter.drawText(badge, Qt.AlignCenter, fm.elidedText(shortcut, Qt.ElideMiddle, width - 6))
        row.setRight(badge.left() - 7)
        painter.setFont(option.font)
        painter.drawText(row, Qt.AlignVCenter | Qt.AlignLeft,
                         option.fontMetrics.elidedText(name, Qt.ElideRight, row.width()))
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(size.height(), _RULE_HEIGHT))


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, owner):
        super().__init__()
        self._owner = owner

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType not in ("windows_generic_MSG", "windows_dispatcher_MSG"):
                return False, 0
            msg = wintypes.MSG.from_address(int(message))
            if int(msg.message) != _WM_HOTKEY:
                return False, 0
            rule_id = self._owner._hk_ids.get(int(msg.wParam))
            if not rule_id:
                return False, 0
            self._owner._fire(rule_id)
            return True, 0
        except Exception:
            log.exception("自定义键热键消息失败")
            return False, 0


class PageCustomKeys(QWidget):
    _result = pyqtSignal(str, str, str, int, int, int)
    _idle = pyqtSignal(str)

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(720, 560)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("自定义键")
        self._rules = []
        self._selected = ""
        self._draft_name = ""
        self._enabled = True
        self._loading = False
        self._dirty = None
        self._running = set()
        self._hk_ids = {}
        self._hk_ok = set()
        self._hk_fail = set()
        self._filter = None
        self.setAttribute(Qt.WA_StyledBackground)
        self.setProperty("customKeys", True)
        root = QGridLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setVerticalSpacing(PAGE_ROW_GAP)
        root.setHorizontalSpacing(PAGE_COLUMN_GAP)
        top = QHBoxLayout()
        top.setSpacing(PAGE_COLUMN_GAP)
        self._list_card = self._build_list_card()
        self._condition_card = self._build_condition_card()
        top.addWidget(self._list_card, 9)
        top.addWidget(self._condition_card, 11)
        root.addLayout(top, 0, 0, 1, 2)

        self._hotkey_card = self._build_hotkey_card()
        root.addWidget(self._hotkey_card, 1, 0)
        root.addWidget(self._build_history_card(), 2, 0)
        root.addWidget(self._build_action_card(), 1, 1, 2, 1)
        root.setColumnStretch(0, 11)
        root.setColumnStretch(1, 9)
        root.setRowStretch(2, 1)

        self.master.toggled.connect(self._on_master)
        self.rules.itemSelectionChanged.connect(self._on_selection)
        self.btn_add.clicked.connect(self._add)
        self.btn_rename.setFocusPolicy(Qt.NoFocus)
        self.btn_rename.clicked.connect(self._toggle_rename)
        self.btn_delete.clicked.connect(self._delete)
        self.name.textChanged.connect(self._name_changed)
        self.name.editingFinished.connect(self._finish_rename)
        self.name.returnPressed.connect(self._create_from_name)
        self.rules.itemDoubleClicked.connect(lambda _: self._rename())
        self.rule_on.toggled.connect(self._commit_enabled)
        self.src_group.buttonToggled.connect(lambda *_: self._commit())
        self.cond_group.buttonToggled.connect(self._on_condition)
        self.ext.textChanged.connect(self._commit)
        self.contains.textChanged.connect(self._commit)
        self.under.textChanged.connect(self._commit)
        self.act_group.buttonToggled.connect(self._change_action)
        self.dests.folderDropped.connect(self._add_dest)
        self.mod_group.buttonClicked.connect(self._on_hotkey_choice)
        self.key_group.buttonClicked.connect(self._on_hotkey_choice)
        self.btn_under.clicked.connect(lambda: self._browse(self.under, "选择条件文件夹"))
        self.btn_dest_add.clicked.connect(self._browse_dest)
        self.btn_dest_remove.clicked.connect(self._remove_dest)
        self.dests.currentRowChanged.connect(self._on_dest_row)
        self._result.connect(self._show_result)
        self._idle.connect(self._finish_run)
        theme.changed.connect(self._restyle)
        self._restyle()
        self.ensurePolished()
        self._fill()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 首行沿用缩短五条规则的高度，最小窗口也要容纳全部条件。
        compact = min(381, (event.size().height() - PAGE_ROW_GAP) // 2) - 5 * _RULE_HEIGHT
        height = max(self._condition_card.layout().minimumSize().height()
                     + 2 * self._condition_card.frameWidth(), compact)
        for card in (self._list_card, self._condition_card):
            card.setFixedHeight(height)

    @staticmethod
    def _card(name, title, icon=None):
        card = QFrame()
        card.setObjectName("CustomKeys" + name)
        card.setProperty("panel", True)
        card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body = QVBoxLayout(card)
        body.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        body.setSpacing(CARD_TITLE_BODY_GAP)
        head = QHBoxLayout()
        head.setSpacing(6)
        if icon:
            symbol = QLabel()
            symbol.setPixmap(tool_icon(icon, 20))
            head.addWidget(symbol)
        caption = QLabel(title)
        caption.setObjectName("CustomKeyCaption")
        font = caption.font()
        font.setBold(True)
        caption.setFont(font)
        head.addWidget(caption)
        head.addStretch(1)
        body.addLayout(head)
        return card, body, head

    @staticmethod
    def _list(name, title):
        view = {"Rules": _RuleList, "Dests": _DestinationList}.get(name, QListWidget)()
        view.setObjectName("CustomKeys" + name)
        view.setAccessibleName(title)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        view.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        view.setTextElideMode(Qt.ElideMiddle)
        view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        return view

    def _build_list_card(self):
        card, body, head = self._card("List", "规则")
        body.setSpacing(7)
        head.addWidget(QLabel("启用快捷键"))
        self.master = ToolSwitch("启用自定义键")
        self.master.setChecked(True)
        head.addWidget(self.master)
        self.rules = self._list("Rules", "规则列表")
        self.rules.setItemDelegate(_RuleRowDelegate(self.rules))
        self.rules.setMinimumHeight(_RULE_HEIGHT)
        body.addWidget(self.rules, 1)
        row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.name.setPlaceholderText("规则名称")
        self.name.setToolTip("选中规则后直接改名，未选中时输入名称并按回车新建。")
        self.name.setAccessibleName("规则名称")
        row.addWidget(self.name, 1)
        row.addWidget(QLabel("本条启用"))
        self.rule_on = ToolSwitch("启用这条规则", on_color="#28b85a")
        self.rule_on.setChecked(True)
        row.addWidget(self.rule_on)
        body.addLayout(row)
        buttons = QHBoxLayout()
        self.btn_add = QPushButton("新建")
        self.btn_add.setProperty("primary", True)
        self.btn_rename = QPushButton("改名")
        self.btn_rename.setCheckable(True)
        self.btn_delete = QPushButton("删除")
        self.btn_delete.setProperty("danger", True)
        for button in (self.btn_add, self.btn_rename, self.btn_delete):
            buttons.addWidget(button, 1)
        body.addLayout(buttons)
        return card

    def _build_hotkey_card(self):
        card = make_card("CustomKeysHotkey")
        card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body = QVBoxLayout(card)
        body.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        body.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        symbol = QLabel()
        symbol.setPixmap(tool_icon("keyboard", 28))
        head.addWidget(symbol)
        caption = QLabel("快捷键")
        caption.setObjectName("CustomKeyCaption")
        head.addWidget(caption)
        self.hk_state = QLabel()
        self.hk_state.setObjectName("CustomKeyHint")
        self.hk_state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.hk_state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.hk_state, 1)
        self.hk_shortcut = QLabel("未设置")
        self.hk_shortcut.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.hk_shortcut.setObjectName("CustomKeyShortcut")
        self.hk_shortcut.setAccessibleName("当前快捷键")
        head.addWidget(self.hk_shortcut)
        body.addLayout(head)
        rule = QFrame()
        rule.setObjectName("CustomKeyRule")
        rule.setFixedHeight(1)
        body.addWidget(rule)

        grid = QGridLayout()
        grid.setSpacing(5)
        self.mod_group = QButtonGroup(self)
        self.key_group = QButtonGroup(self)
        for index, modifier in enumerate(("Ctrl", "Alt", "Shift")):
            grid.addWidget(self._choice(self.mod_group, modifier), index, 0)
        sep = QFrame()
        sep.setObjectName("CustomKeyRule")
        sep.setFixedWidth(1)
        grid.addWidget(sep, 0, 1, 3, 1)
        for index in range(12):
            row, col = divmod(index, 4)
            grid.addWidget(self._choice(self.key_group, f"F{index + 1}"), row, col + 2)
        grid.setColumnStretch(0, 15)
        grid.setColumnMinimumWidth(0, 46)
        for col in range(2, 6):
            grid.setColumnStretch(col, 10)
        self.mod_group.setExclusive(False)
        self.key_group.setExclusive(False)
        body.addLayout(grid)
        body.addStretch(1)
        card.setToolTip("点击 F1–F12 设置快捷键，再点一次取消。")
        return card

    def _segments(self, layout, first, second):
        group = QButtonGroup(self)
        track = QFrame()
        track.setObjectName("SegmentTrack")
        row = QHBoxLayout(track)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(2)
        track.setFixedHeight(28)
        for button in (first, second):
            button.setObjectName("Segment")
            button.setCheckable(True)
            group.addButton(button)
            row.addWidget(button, 1)
        first.setChecked(True)
        layout.addWidget(track)
        return group

    def _build_condition_card(self):
        card, body, head = self._card("Condition", "条件")
        self.cond_none = QPushButton("无")
        self.cond_filter = QPushButton("按条件")
        self.cond_group = self._segments(head, self.cond_none, self.cond_filter)
        source = QHBoxLayout()
        source.setSpacing(CARD_TITLE_BODY_GAP)
        label = QLabel("文件来源")
        label.setFixedWidth(68)
        source.addWidget(label)
        self.src_explorer = QPushButton("资源管理器")
        self.src_clip = QPushButton("剪贴板")
        self.src_group = self._segments(source, self.src_explorer, self.src_clip)
        body.addLayout(source)
        self.ext = QLineEdit()
        self.ext.setPlaceholderText("例如 jpg, png")
        self.ext.setAccessibleName("扩展名")
        body.addWidget(self._labeled("扩展名", self.ext))
        self.contains = QLineEdit()
        self.contains.setPlaceholderText("不限名称")
        self.contains.setAccessibleName("名称包含")
        body.addWidget(self._labeled("名称包含", self.contains))
        self.under = QLineEdit()
        self.under.setPlaceholderText("不限位置")
        self.under.setAccessibleName("所在目录")
        self.btn_under = QPushButton("浏览")
        self.btn_under.setFocusPolicy(Qt.NoFocus)
        body.addWidget(self._labeled("所在目录", self._path_row(self.under, self.btn_under)))
        body.addStretch(1)
        card.setToolTip("留空不限，已填条件须同时满足。包含子目录，指定扩展名时仅处理文件。")
        return card

    @staticmethod
    def _folder_button(label):
        button = QPushButton()
        button.setObjectName("FolderButton")
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setFixedSize(26, 25)
        return button

    @staticmethod
    def _folder_icon(color, plus):
        image = QPixmap(32, 32)
        image.fill(Qt.transparent)
        image.setDevicePixelRatio(2)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(color), 2, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(3, 8, 13, 8)
        if plus:
            painter.drawLine(8, 3, 8, 13)
        painter.end()
        return QIcon(image)

    def _build_action_card(self):
        card, body, head = self._card("Action", "操作")
        self.act_copy = QPushButton("复制文本")
        self.act_move = QPushButton("移动文件")
        self.act_group = self._segments(head, self.act_copy, self.act_move)
        self.text_tip = QLabel("选中文字后按快捷键，复制到系统剪贴板。")
        self.text_tip.setWordWrap(True)
        self.text_tip.setObjectName("CustomKeyHint")
        body.addWidget(self.text_tip, 1, Qt.AlignTop)
        self.legacy_tip = QLabel("旧规则 · 复制文件（保留原件）")
        self.legacy_tip.setObjectName("CustomKeyHint")
        body.addWidget(self.legacy_tip)
        row = QHBoxLayout()
        row.setSpacing(CARD_TITLE_BODY_GAP)
        self.dest_label = QLabel("目标目录")
        row.addWidget(self.dest_label)
        row.addStretch(1)
        self.btn_dest_add = self._folder_button("添加目标目录")
        self.btn_dest_remove = self._folder_button("移除目标目录")
        row.addWidget(self.btn_dest_add)
        row.addWidget(self.btn_dest_remove)
        body.addLayout(row)
        self.dests = self._list("Dests", "目标目录")
        self.dests.setItemDelegate(_DestinationDelegate(self.dests))
        self.dests.setMinimumHeight(60)
        body.addWidget(self.dests, 1)
        self.drop_tip = QLabel("可拖入文件夹，使用选中的目录")
        self.drop_tip.setObjectName("CustomKeyHint")
        body.addWidget(self.drop_tip)
        self.dests.setToolTip("拖入文件夹或点击＋添加。仅使用选中的目录，同名自动加序号。")
        return card

    def _build_history_card(self):
        card, body, head = self._card("History", "操作记录", "history")
        self.log = self._list("Log", "操作记录")
        self.log.setFocusPolicy(Qt.NoFocus)
        self.log.setSelectionMode(QListWidget.NoSelection)
        self.log.setMinimumHeight(54)
        self.log_count = QLabel()
        self.log_count.setObjectName("CustomKeyHint")
        head.addWidget(self.log_count)
        self.btn_clear_log = QPushButton("清空")
        self.btn_clear_log.clicked.connect(self.log.clear)
        head.addWidget(self.btn_clear_log)
        self.log.model().modelReset.connect(self._update_history)
        self._update_history()
        body.addWidget(self.log, 1)
        return card

    def _update_history(self):
        count = self.log.count()
        self.log_count.setText(f"最近 {count} 条" if count else "暂无记录")
        self.btn_clear_log.setEnabled(bool(count))

    @staticmethod
    def _choice(group, text):
        button = QPushButton(text)
        button.setObjectName("CustomKeyChoice")
        button.setCheckable(True)
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        button.setAccessibleName(text)
        group.addButton(button)
        return button

    @staticmethod
    def _labeled(title, widget):
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CARD_TITLE_BODY_GAP)
        label = QLabel(title)
        label.setFixedWidth(68)
        layout.addWidget(label)
        layout.addWidget(widget)
        return host

    @staticmethod
    def _path_row(edit, button):
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CARD_TITLE_BODY_GAP)
        layout.addWidget(edit, 1)
        layout.addWidget(button)
        return host

    def set_prefs_dirty_callback(self, callback):
        self._dirty = callback

    def export_settings(self) -> dict:
        rules = []
        for rule in self._rules:
            rules.append({
                "id": rule["id"],
                "name": rule["name"],
                "enabled": bool(rule["enabled"]),
                "mods": list(rule["mods"]),
                "vk": int(rule["vk"] or 0),
                "source": rule["source"],
                "condition": "none" if rule.get("condition") == "none" else "filter",
                "extensions": rule["extensions"],
                "name_contains": rule["name_contains"],
                "under_folder": rule["under_folder"],
                "action": rule["action"],
                "dests": list(rule.get("dests") or []),
                "dest": rule.get("dest") or "",
            })
        return {"enabled": bool(self._enabled), "rules": rules}

    def apply_settings(self, data: dict):
        data = data if isinstance(data, dict) else {}
        self._loading = True
        try:
            self._enabled = bool(data.get("enabled", True))
            self.master.setChecked(self._enabled)
            self._rules = []
            for raw in data.get("rules") or []:
                rule = rule_from_json(raw)
                if rule is not None:
                    self._rules.append(rule)
            self._rules = self._rules[:_HK_SLOTS]
            self._selected = self._rules[0]["id"] if self._rules else ""
            self._refresh_list()
        finally:
            self._loading = False
        self._rebind()

    def hotkey_inventory(self):
        rows = []
        for rule in self._rules:
            label = hotkey_label(rule.get("mods"), rule.get("vk"))
            if not label:
                continue
            if not self._enabled or not rule.get("enabled"):
                state = "off"
            elif rule["id"] in self._hk_ok:
                state = "ok"
            else:
                state = "busy"
            rows.append({
                "group": "自定义键",
                "name": rule.get("name") or "自定义键",
                "key": label,
                "state": state,
            })
        return rows

    def rebind_hotkeys(self):
        self._rebind()
        rows = []
        for rule in self._rules:
            label = hotkey_label(rule.get("mods"), rule.get("vk"))
            if not label:
                continue
            if not self._enabled or not rule.get("enabled"):
                ok = None
            else:
                ok = rule["id"] in self._hk_ok
            rows.append((rule.get("name") or "自定义键", label, ok))
        return rows

    def shutdown(self):
        self._remove_filter()
        self._unregister_all()

    def _current(self):
        for rule in self._rules:
            if rule["id"] == self._selected:
                return rule
        return None

    def _touch(self):
        if self._loading:
            return
        callback = self._dirty
        if callable(callback):
            try:
                callback()
            except Exception:
                log.exception("自定义键保存通知失败")

    def _create_from_name(self):
        if self._current() is None and self._draft_name.strip():
            self._add()

    def _add(self):
        if len(self._rules) >= _HK_SLOTS:
            self._log_line(f"最多 {_HK_SLOTS} 条")
            return
        names = {rule["name"] for rule in self._rules}
        number = len(self._rules) + 1
        name = f"规则 {number}"
        while name in names:
            number += 1
            name = f"规则 {number}"
        draft = self._draft_name.strip() if self._current() is None else ""
        rule = new_rule(draft or name)
        if draft:
            self._draft_name = ""
        self._rules.append(rule)
        self._selected = rule["id"]
        self._refresh_list()
        self._touch()
        if not draft:
            self._rename()

    def _toggle_rename(self):
        if self.btn_rename.isChecked():
            self._rename()
        else:
            self._finish_rename()
            self.rules.setFocus()

    def _name_changed(self, text):
        if self._loading:
            return
        rule = self._current()
        if rule is None:
            # 未选择规则时只暂存输入，点击新建或按回车才写入列表。
            self._draft_name = text
            return
        self._editing_name(True)
        name = text.strip()
        if name and rule["name"] != name:
            rule["name"] = name
            self._retitle(rule)
            self._touch()

    def _editing_name(self, editing):
        self.btn_rename.setChecked(editing)
        self.btn_rename.setText("完成" if editing else "改名")

    def _finish_rename(self):
        rule = self._current()
        if rule and self.name.text() != rule["name"]:
            self.name.setText(rule["name"])
        self._editing_name(False)

    def _rename(self):
        if self._current() is None:
            return
        self._editing_name(True)
        self.name.setFocus()
        self.name.selectAll()

    def _delete(self):
        rule = self._current()
        if rule is None:
            return
        self._rules = [item for item in self._rules if item["id"] != rule["id"]]
        self._selected = self._rules[0]["id"] if self._rules else ""
        self._refresh_list()
        self._touch()
        self._rebind()

    def _on_master(self, checked):
        if self._loading:
            return
        self._enabled = bool(checked)
        self._touch()
        self._rebind()

    def _on_selection(self):
        if self._loading:
            return
        selected = self.rules.selectedItems()
        item = selected[0] if selected else None
        self._selected = str(item.data(Qt.UserRole) or "") if item is not None else ""
        self._fill()

    def _commit(self, *_args):
        if self._loading:
            return
        rule = self._current()
        if rule is None:
            return
        rule["source"] = "clipboard" if self.src_clip.isChecked() else "explorer"
        rule["condition"] = "none" if self.cond_none.isChecked() else "filter"
        rule["extensions"] = self.ext.text().strip()[:200]
        rule["name_contains"] = self.contains.text().strip()[:80]
        rule["under_folder"] = self.under.text().strip()
        self._retitle(rule)
        self._touch()

    def _commit_enabled(self, checked):
        if self._loading:
            return
        rule = self._current()
        if rule is None:
            return
        rule["enabled"] = bool(checked)
        self._retitle(rule)
        self._touch()
        self._rebind()

    def _refresh_list(self):
        self.rules.blockSignals(True)
        self.rules.clear()
        selected_row = -1
        for index, rule in enumerate(self._rules):
            item = QListWidgetItem()
            self._populate_item(item, rule)
            self.rules.addItem(item)
            if rule["id"] == self._selected:
                selected_row = index
        self.rules.setCurrentRow(selected_row)
        self.rules.blockSignals(False)
        self._fill()

    @staticmethod
    def _populate_item(item, rule):
        fields = _rule_fields(rule)
        text = "   ".join(fields)
        item.setData(Qt.UserRole, rule["id"])
        item.setData(Qt.UserRole + 1, bool(rule.get("enabled", True)))
        item.setData(Qt.UserRole + 2, fields)
        item.setText(text)
        item.setToolTip(text)

    def _retitle(self, rule):
        for index in range(self.rules.count()):
            item = self.rules.item(index)
            if item.data(Qt.UserRole) == rule["id"]:
                self._populate_item(item, rule)
                return

    def _fill(self):
        rule = self._current()
        self._loading = True
        try:
            widgets = (
                self.rule_on, self.cond_none, self.cond_filter,
                self.src_explorer, self.src_clip,
                self.act_copy, self.act_move, self.dests, self.btn_dest_add,
            )
            for widget in list(widgets) + self.mod_group.buttons() + self.key_group.buttons():
                widget.setEnabled(rule is not None)
            self._sync_grid(rule)
            self._sync_shortcut(rule)
            self._sync_dest_list(rule)
            if rule is None:
                self.name.setText(self._draft_name)
                self.ext.clear()
                self.contains.clear()
                self.under.clear()
                self.rule_on.setChecked(True)
                self.cond_none.setChecked(True)
                self.src_explorer.setChecked(True)
                self.act_copy.setChecked(True)
            else:
                self.name.setText(rule["name"])
                self.rule_on.setChecked(bool(rule["enabled"]))
                if rule.get("condition") == "filter":
                    self.cond_filter.setChecked(True)
                else:
                    self.cond_none.setChecked(True)
                if rule["source"] == "clipboard":
                    self.src_clip.setChecked(True)
                else:
                    self.src_explorer.setChecked(True)
                self.ext.setText(rule["extensions"])
                self.contains.setText(rule["name_contains"])
                self.under.setText(rule["under_folder"])
                self.act_group.setExclusive(False)
                self.act_copy.setChecked(rule["action"] == "copy_text")
                self.act_move.setChecked(rule["action"] == "move")
                self.act_group.setExclusive(True)
        finally:
            self._loading = False
        self._editing_name(False)
        self.btn_rename.setEnabled(rule is not None)
        self.btn_delete.setEnabled(rule is not None)
        self.btn_dest_remove.setEnabled(rule is not None and self.dests.count() > 0)
        self._sync_action()
        self._refresh_hk_state()

    def _change_action(self, button, checked):
        rule = self._current()
        if self._loading or not checked or rule is None:
            return
        rule["action"] = "copy_text" if button is self.act_copy else "move"
        self._sync_action()
        self._retitle(rule)
        self._touch()

    def _sync_action(self):
        rule = self._current()
        action = rule["action"] if rule else "copy_text"
        files = action != "copy_text"
        self._condition_card.setEnabled(files)
        self.text_tip.setVisible(not files)
        self.legacy_tip.setVisible(action == "copy")
        for widget in (self.dest_label, self.btn_dest_add, self.btn_dest_remove,
                       self.dests, self.drop_tip):
            widget.setVisible(files)
        self._sync_condition_fields()

    def _sync_condition_fields(self):
        active = self._current() is not None and self.cond_filter.isChecked()
        for widget in (self.ext, self.contains, self.under, self.btn_under):
            widget.setEnabled(active)

    def _on_condition(self, *_args):
        self._sync_condition_fields()
        if self._loading:
            return
        self._commit()

    def _set_hotkey_status(self, text):
        self.hk_state.setToolTip(text)
        self.hk_state.setText(text if len(text) <= 5 else "设置冲突")

    def _refresh_hk_state(self):
        rule = self._current()
        if rule is None:
            self._set_hotkey_status("")
            return
        if not hotkey_label(rule.get("mods"), rule.get("vk")):
            self._set_hotkey_status("")
            return
        if not self._enabled:
            self._set_hotkey_status("总开关已关")
            return
        if not rule.get("enabled"):
            self._set_hotkey_status("已停用")
            return
        if rule["id"] in self._hk_ok:
            self._set_hotkey_status("已启用")
            return
        reason = reserved_reason(rule.get("mods"), rule.get("vk"))
        if rule["id"] in self._hk_fail:
            self._set_hotkey_status(reason or "注册失败")
            return
        if reason and canonical_mods(rule.get("mods")):
            self._set_hotkey_status(reason)
            return
        self._set_hotkey_status("未生效")

    def _sync_shortcut(self, rule):
        if rule is None:
            self.hk_shortcut.setText("未设置")
            return
        self.hk_shortcut.setText(shortcut_text(rule.get("mods"), rule.get("vk")))

    def _sync_grid(self, rule):
        mod_text, key_text = ("", "") if rule is None else grid_choice(rule.get("mods"), rule.get("vk"))
        self._set_group(self.mod_group, mod_text)
        self._set_group(self.key_group, key_text)

    @staticmethod
    def _set_group(group, text):
        group.setExclusive(False)
        for button in group.buttons():
            button.setChecked(bool(text) and button.text() == text)

    def _clicked_choice(self, value):
        if isinstance(value, int):
            return self.mod_group.button(value) or self.key_group.button(value)
        return value

    def _on_hotkey_choice(self, value):
        if self._loading:
            return
        rule = self._current()
        button = self._clicked_choice(value)
        if rule is None or button is None:
            return
        group = self.mod_group if button in self.mod_group.buttons() else self.key_group
        if button.isChecked():
            for other in group.buttons():
                if other is not button:
                    other.setChecked(False)
        mod_btn = self.mod_group.checkedButton()
        key_btn = self.key_group.checkedButton()
        mods = [mod_btn.text().lower()] if mod_btn is not None else []
        vk = 0
        if key_btn is not None:
            number = _fkey_number(key_btn.text())
            vk = 0x6F + number if number else 0
        if not vk:
            self._store_hotkey(rule, [], 0)
            return
        reason = reserved_reason(mods, vk) if mods else ""
        if not reason and combo_taken(self._rules, rule["id"], mods, vk):
            reason = "这条快捷键已经用在另一条规则上"
        if reason:
            self._loading = True
            try:
                self._sync_grid(rule)
            finally:
                self._loading = False
            self._set_hotkey_status(reason)
            return
        self._store_hotkey(rule, mods, vk)

    def _store_hotkey(self, rule, mods, vk):
        mods = canonical_mods(mods)
        vk = int(vk or 0)
        if list(rule.get("mods") or []) == mods and int(rule.get("vk") or 0) == vk:
            self._sync_shortcut(rule)
            self._refresh_hk_state()
            return
        rule["mods"] = mods
        rule["vk"] = vk
        self._sync_shortcut(rule)
        self._retitle(rule)
        self._touch()
        self._rebind()

    def _sync_dest_list(self, rule):
        self.dests.blockSignals(True)
        self.dests.clear()
        if rule is not None:
            dests = list(rule.get("dests") or [])
            active = rule.get("dest") or ""
            current = 0
            for index, path in enumerate(dests):
                item = QListWidgetItem(path)
                item.setData(Qt.UserRole, path)
                item.setToolTip(path)
                self.dests.addItem(item)
                if path == active:
                    current = index
            if dests:
                self.dests.setCurrentRow(current)
        self.dests.blockSignals(False)

    def _browse_dest(self):
        rule = self._current()
        if rule is None:
            return
        current = str(rule.get("dest") or "").strip()
        start = current if os.path.isdir(current) else ""
        path = QFileDialog.getExistingDirectory(self, "添加目标目录", start)
        if path:
            self._add_dest(path)

    def _add_dest(self, path):
        rule = self._current()
        path = str(path or "").strip()
        if rule is None or not path:
            return
        dests = list(rule.get("dests") or [])
        key = os.path.normcase(os.path.normpath(path))
        path = next((d for d in dests if os.path.normcase(os.path.normpath(d)) == key), path)
        if path not in dests:
            if len(dests) >= _DEST_MAX:
                self._log_line(f"最多 {_DEST_MAX} 个目标文件夹")
                return
            dests.append(path)
        rule["dests"] = dests
        rule["dest"] = path
        self._sync_dest_list(rule)
        self.btn_dest_remove.setEnabled(True)
        self._touch()

    def _remove_dest(self):
        rule = self._current()
        row = self.dests.currentRow()
        if rule is None or row < 0:
            return
        dests = list(rule.get("dests") or [])
        if row >= len(dests):
            return
        del dests[row]
        rule["dests"] = dests
        rule["dest"] = dests[min(row, len(dests) - 1)] if dests else ""
        self._sync_dest_list(rule)
        self.btn_dest_remove.setEnabled(bool(dests))
        self._touch()

    def _on_dest_row(self, row):
        if self._loading or row < 0:
            return
        rule = self._current()
        item = self.dests.item(row)
        if rule is None or item is None:
            return
        path = str(item.data(Qt.UserRole) or item.text())
        if rule.get("dest") == path:
            return
        rule["dest"] = path
        self._touch()

    def _browse(self, edit, title):
        current = edit.text().strip()
        start = current if os.path.isdir(current) else ""
        path = QFileDialog.getExistingDirectory(self, title, start)
        if path:
            edit.setText(path)

    def _fire(self, rule_id):
        if not self._enabled:
            return
        for rule in self._rules:
            if rule["id"] == rule_id and rule.get("enabled"):
                self._run(rule)
                return

    def _run(self, rule, allow_background=False):
        if rule["id"] in self._running:
            return
        self._running.add(rule["id"])
        name = rule.get("name") or "自定义键"
        if rule.get("action") == "copy_text":
            self._copy_selection(rule["id"], name)
            return
        snapshot = dict(rule)
        if rule.get("source") != "clipboard" and not allow_background:
            try:
                import win32gui
                snapshot["_explorer_context"] = _explorer_context(win32gui)
            except Exception:
                self._finish_run(rule["id"])
                self._show_result(name, "无法确认资源管理器窗口", "warn", 0, 0, 0)
                return
        show_cursor_toast(name, "正在处理", accent="info", stay=1200)
        snapshot["mods"] = list(rule.get("mods") or [])
        snapshot["_allow_background"] = bool(allow_background)
        thread = threading.Thread(target=self._worker, args=(snapshot,), daemon=True)
        thread.start()

    def _copy_selection(self, rule_id, name):
        def done(error):
            self._finish_run(rule_id)
            self._show_result(name, error or "已复制文本", "warn" if error else "ok", 0, 0, 0)

        capture = getattr(self.window(), "_sel_capture", None)
        if capture is None or capture.busy:
            done("选区读取中" if capture else "选区读取不可用")
            return
        try:
            capture.start(clipboard_done=done)
        except Exception:
            log.exception("自定义键读取选区失败")
            done("读取选区失败")

    def _worker(self, rule):
        try:
            status, accent, ok, skip, err = run_rule(rule)
        except Exception:
            log.exception("自定义键执行失败")
            status, accent, ok, skip, err = "执行失败", "err", 0, 0, 1
        self._result.emit(rule.get("name") or "自定义键", status, accent, ok, skip, err)
        self._idle.emit(rule.get("id") or "")

    def _show_result(self, name, status, accent, ok, skip, err):
        total = ok + skip + err
        show_cursor_toast(
            name, status, ok=ok, skip=skip, err=err,
            accent=accent, total=total if total else None,
        )
        stamp = datetime.now().strftime("%H:%M")
        self._log_line(f"{stamp}  {name}  {status}")

    def _log_line(self, text):
        item = QListWidgetItem(text)
        item.setToolTip(text)
        self.log.addItem(item)
        self.log.scrollToBottom()
        while self.log.count() > 40:
            self.log.takeItem(0)
        self._update_history()

    def _finish_run(self, rule_id):
        self._running.discard(rule_id)

    def _ensure_filter(self):
        if self._filter is not None or not sys.platform.startswith("win"):
            return
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            return
        self._filter = _HotkeyFilter(self)
        app.installNativeEventFilter(self._filter)

    def _remove_filter(self):
        filt = self._filter
        self._filter = None
        if filt is None:
            return
        try:
            from PyQt5.QtWidgets import QApplication
            app = QApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(filt)
        except Exception:
            log.exception("卸下自定义键热键过滤失败")

    def _unregister_all(self):
        for offset in range(_HK_SLOTS):
            unregister_hotkey(_HK_BASE + offset)
        self._hk_ids.clear()
        self._hk_ok.clear()
        self._hk_fail.clear()

    def _holds_bare_f7(self) -> bool:
        if not self._enabled:
            return False
        for rule in self._rules:
            if (
                rule.get("enabled")
                and int(rule.get("vk") or 0) == 0x76
                and not canonical_mods(rule.get("mods"))
            ):
                return True
        return False

    def _sync_silent_f7(self):
        """这条规则要用单独的 F7 时，先让开静默复制，取消后再交还。"""
        window = self.window()
        hotkey = getattr(window, "_f7_hotkey", None)
        if hotkey is None:
            return
        try:
            if self._holds_bare_f7():
                hotkey.set_wanted(False)
                hotkey.unbind(keep_filter=True)
                return
            enabled = getattr(window, "is_silent_copy_enabled", None)
            if not callable(enabled) or not enabled() or hotkey.wanted:
                return
            hotkey.set_wanted(True)
            hotkey.bind()
        except Exception:
            log.exception("调整静默复制 F7 失败")

    def _rebind(self):
        self._unregister_all()
        self._sync_silent_f7()
        if self._enabled and any(rule.get("vk") and rule.get("enabled") for rule in self._rules):
            self._ensure_filter()
        if not self._enabled:
            self._refresh_hk_state()
            return
        slot = 0
        for rule in self._rules:
            if not rule.get("enabled") or not hotkey_label(rule.get("mods"), rule.get("vk")):
                continue
            if canonical_mods(rule.get("mods")) and reserved_reason(rule.get("mods"), rule.get("vk")):
                continue
            if slot >= _HK_SLOTS:
                break
            hotkey_id = _HK_BASE + slot
            ok = register_hotkey(hotkey_id, mods_to_bits(rule["mods"]), int(rule["vk"]))
            if not ok:
                self._hk_fail.add(rule["id"])
                continue
            slot += 1
            self._hk_ids[hotkey_id] = rule["id"]
            self._hk_ok.add(rule["id"])
        self._refresh_hk_state()

    def _restyle(self, *_args):
        dark = theme.is_dark
        fg = "#f5f5fa" if dark else "#202431"
        muted = "#b6bdce" if dark else "#535e72"
        dim = "#9299aa" if dark else "#778192"
        edge = "rgba(255,255,255,26)" if dark else "rgba(39,50,84,30)"
        inset = "rgba(0,0,0,48)" if dark else "rgba(54,69,108,14)"
        hover = "rgba(135,165,255,55)" if dark else "#d6e6ff"
        base, end = ("#1d2438", "#16161a") if dark else ("#e4eafa", "#f3f3f7")
        glass = "rgba(255,255,255,16)" if dark else "rgba(255,255,255,196)"
        top, bottom = ("#494e60", "#383c4b") if dark else ("#ffffff", "#edf0f6")
        danger = "#ff7269" if dark else "#bf2c23"
        self.btn_dest_add.setIcon(self._folder_icon("#79beff" if dark else "#0061c5", True))
        self.btn_dest_remove.setIcon(self._folder_icon(danger, False))
        for button in self.findChildren(QPushButton):
            button.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"""
            QWidget[customKeys="true"] {{
                background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {base},stop:1 {end});
                border-radius:14px;
            }}
            QFrame[panel="true"] {{
                background:{glass}; border:1px solid {edge}; border-radius:13px;
            }}
            QLabel, QPushButton, QLineEdit, QListWidget {{
                color:{fg}; font-family:"Microsoft YaHei UI"; font-size:13px;
                background:transparent; border:none; padding:0; margin:0;
            }}
            QLabel#CustomKeyCaption {{ font-size:15px; font-weight:600; }}
            QLabel#CustomKeyHint {{ color:{muted}; font-size:12px; }}
            QLineEdit, QListWidget, QFrame#SegmentTrack {{
                background:{inset}; border:1px solid {edge}; border-radius:7px;
            }}
            QLineEdit {{ padding:0 7px; min-height:24px; max-height:24px; }}
            QListWidget {{ outline:none; }}
            QListWidget#CustomKeysRules {{ background:transparent; border:none; }}
            QListWidget#CustomKeysRules::item {{ padding:0; margin:0; }}
            QListWidget::item {{ padding:4px 8px; margin:1px; border-radius:5px; }}
            QPushButton {{
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {top},stop:1 {bottom});
                border:1px solid {edge}; border-radius:7px; padding:0 10px;
                min-height:23px; max-height:23px;
            }}
            QPushButton#Segment {{
                min-height:22px; max-height:22px; min-width:52px; border:none; background:transparent; border-radius:5px;
                padding:0 4px; color:{muted};
            }}

            QPushButton#FolderButton {{ padding:0; }}
            QPushButton[danger="true"] {{ color:{danger}; }}
            QPushButton:hover, QPushButton#Segment:hover {{ background:{hover}; }}
            QPushButton[primary="true"]:enabled,
            QPushButton#Segment:checked {{ background:#0879e7; color:white; }}
            QPushButton[primary="true"]:enabled:hover,
            QPushButton#Segment:checked:hover {{ background:#0a84ff; }}
            QPushButton:pressed,
            QPushButton[primary="true"]:pressed {{ background:#005fc4; color:white; }}
            QPushButton:disabled, QPushButton#Segment:disabled,
            QLineEdit:disabled {{ background:{inset}; color:{dim}; }}
            QLineEdit:focus, QPushButton:focus {{ border-color:#0a84ff; }}
        """)
        self.rules.viewport().update()
        self._restyle_hotkey()

    def _restyle_hotkey(self):
        card = getattr(self, "_hotkey_card", None)
        if card is None:
            return
        restyle_card_frame(card)
        dark = theme.is_dark
        fg = "#f5f6fb" if dark else "#202431"
        muted = "#b5bac9" if dark else "#535d70"
        line = "rgba(255,255,255,28)" if dark else "rgba(30,42,65,32)"
        fill = "rgba(255,255,255,17)" if dark else "rgba(38,69,115,12)"
        accent = "#73bbff" if dark else "#0067c8"
        card.setStyleSheet(card.styleSheet() + f"""
            QLabel#CustomKeyCaption {{ color:{fg}; font-size:16px; font-weight:600; background:transparent; }}
            QLabel#CustomKeyHint {{ color:{muted}; font-size:13px; background:transparent; }}
            QLabel#CustomKeyShortcut {{ color:{accent}; font-size:14px; font-weight:600; background:transparent; }}
            QFrame#CustomKeyRule {{ background:{line}; border:none; }}
            QPushButton#CustomKeyChoice {{
                background:{fill}; color:{fg}; border:1px solid {line}; border-radius:7px;
                padding:0; min-width:0; min-height:26px; max-height:30px; font-size:13px; font-weight:600;
            }}
            QPushButton#CustomKeyChoice:hover {{ background:{line}; }}
            QPushButton#CustomKeyChoice:checked {{
                background:#0879e7; color:white; border-color:#0a84ff;
            }}
            QPushButton#CustomKeyChoice:focus {{ border-color:{accent}; }}
            QPushButton#CustomKeyChoice:disabled {{ color:{muted}; }}
        """)
