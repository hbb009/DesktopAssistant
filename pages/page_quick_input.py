from utils import hotkey_map as hkmap
from pages.hotkey_settings import ShortcutLink
from styles.action_buttons import mark_action
import ctypes
from pathlib import Path
from string import punctuation
from time import monotonic
from uuid import uuid4
from types import SimpleNamespace

from PyQt5.QtCore import QEvent, QObject, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QRegion, QInputMethodEvent, QKeyEvent, QKeySequence
from PyQt5.QtWidgets import (
    QApplication, QGroupBox, QDialog, QFileDialog, QFormLayout, QFrame, QLineEdit,
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QSizePolicy,
    QGridLayout, QScrollArea, QSplitter, QToolButton, QVBoxLayout, QWidget,
)

from styles.file_drop import file_drop_style
from styles.style_all import apply_medium_button, tk, theme
from styles.tool_widgets import ToolSwitch
from styles.glass_window import DragBar, TitleStrip, _apply_backdrop
from PyQt5.QtGui import QColor, QPainter, QPen
from utils.app_paths import resource_path, userdata_dir
from utils.english_completion import EnglishPrefix
from utils.quick_input import InputEngine, is_word_list_text, read_word_list, word_import_notice


# Full-width ASCII with the Chinese punctuation used on a Chinese keyboard.
FULL_WIDTH = {n: chr(n + 0xFEE0) for n in range(33, 127)}
FULL_WIDTH.update(str.maketrans({" ": "　", ".": "。", chr(92): "、", "[": "【",
                                "]": "】", "<": "《", ">": "》"}))


# Common alternate outputs of the same punctuation keys (including Rime punctuation.yaml).
SYMBOL_CHOICES = {
    "^": ("……", "…"), "_": ("——", "—"), "/": ("、", "÷"), "\\": ("、",),
    "'": ("‘", "’"), '"': ("“", "”"), "<": ("《", "〈", "«"), ">": ("》", "〉", "»"),
    "[": ("【", "「", "〔", "『", "❲"), "]": ("】", "」", "〕", "』", "❳"),
    "{": ("『", "〖"), "}": ("』", "〗"), "`": ("·",),
    "$": ("￥", "¥", "€", "£"), "*": ("×", "·", "※"), "|": ("·", "§"),
    "%": ("°", "℃"), ".": ("。",), "@": ("☯",), "#": ("⌘",),
}


def button(label, slot):
    widget = QPushButton(label)
    widget.setFocusPolicy(Qt.NoFocus)
    widget.clicked.connect(slot)
    return widget


def _switch_pair(title, tip, vertical=False):
    """名字在左、滑动开关在右。开关用截图、录屏、速存同一套 ToolSwitch。"""
    host = QWidget()
    row = QVBoxLayout(host) if vertical else QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0 if vertical else 6)
    name = QLabel(title)
    name.setObjectName("QuickSwitchName")
    switch = ToolSwitch(title)
    switch.setFocusPolicy(Qt.NoFocus)
    switch.setToolTip(tip)
    name.setToolTip(tip)
    name.setBuddy(switch)
    name.setCursor(Qt.PointingHandCursor)
    row.addWidget(name, 0, Qt.AlignCenter)
    row.addWidget(switch, 0, Qt.AlignCenter)
    return host, name, switch


def _right_shift(event):
    return event.nativeVirtualKey() == 0xA1 or (event.nativeScanCode() & 0xff) == 0x36


def _shift_upper(event):
    text = event.text()
    return len(text) == 1 and "A" <= text <= "Z" and bool(event.modifiers() & Qt.ShiftModifier)


def _english_letter(text):
    return len(text) == 1 and text.isascii() and text.isalpha()


class WordEntry(QLineEdit):
    candidates_changed = pyqtSignal(object)
    list_pasted = pyqtSignal(str)

    def __init__(self, page):
        super().__init__()
        self.page = page
        page.english_mode.toggled.connect(self._reset_language)
        self.english = self.right_tap = False
        self.code = ""
        self.words = []
        self.offset = 0

    def _reset_language(self):
        self.english = self.right_tap = False
        if self.code:
            self.compose("")

    def compose(self, code):
        self.code = code
        self.offset = 0
        self.words = self.page.engine.candidates(code, "混输", True) if code else []
        QApplication.sendEvent(self, QInputMethodEvent(code, []))
        self.candidates_changed.emit(self)

    def choose(self, slot):
        index = self.offset + slot
        if index < len(self.words):
            word = self.words[index]
        elif slot == 0 and not self.words:
            word = self.code
        else:
            return
        self.compose("")
        self.insert(word)

    def keyPressEvent(self, event):
        key, char = event.key(), event.text()
        if key != Qt.Key_Shift and not _english_letter(char):
            self.english = False
        shortcut = event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
        if key == Qt.Key_Shift:
            if not event.isAutoRepeat():
                self.right_tap = not shortcut and _right_shift(event)
            return super().keyPressEvent(event)
        self.right_tap = False
        if self.page.system_switch.isChecked() and not shortcut and not self.page.english_mode.isChecked():
            if self.english or _shift_upper(event):
                if self.code:
                    pending = self.code
                    self.compose("")
                    self.insert(pending)
                self.english = True
                return super().keyPressEvent(event)
            if char.isascii() and char.isalpha():
                self.compose(self.code + char.lower())
                return
            if self.code:
                if key == Qt.Key_Space:
                    self.choose(0)
                    return
                if Qt.Key_1 <= key <= Qt.Key_9:
                    self.choose(key - Qt.Key_1)
                    return
                if key in (Qt.Key_Equal, Qt.Key_Plus, Qt.Key_PageDown, Qt.Key_Minus, Qt.Key_PageUp):
                    step = -9 if key in (Qt.Key_Minus, Qt.Key_PageUp) else 9
                    self.offset = max(0, min(self.offset + step, max(0, (len(self.words)-1)//9)*9))
                    self.candidates_changed.emit(self)
                    return
                if key in (Qt.Key_Backspace, Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter):
                    self.compose(self.code[:-1] if key == Qt.Key_Backspace else "")
                    return
        if self.code:
            self.compose("")
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Shift and not event.isAutoRepeat():
            if self.right_tap and _right_shift(event):
                self.page.english_mode.toggle()
            self.right_tap = False
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event):
        self.english = self.right_tap = False
        super().mousePressEvent(event)

    def paste(self):
        text = QApplication.clipboard().text() or ""
        if not txt_path_text(text) and is_word_list_text(text):
            self.list_pasted.emit(text)
            return
        super().paste()

    def focusOutEvent(self, event):
        self.english = self.right_tap = False
        if self.code:
            self.compose("")
        super().focusOutEvent(event)


def first_txt_path(paths):
    for path in paths:
        if str(path).lower().endswith(".txt"):
            return str(path)
    return ""


def local_file_paths(mime):
    if mime is None or not mime.hasUrls():
        return []
    found = []
    for url in mime.urls():
        if not url.isLocalFile():
            continue
        path = url.toLocalFile()
        if path and Path(path).is_file():
            found.append(path)
    return found


def txt_path_text(text):
    """新词框里如果落进了一个 txt 路径，按文件加入，不要当成一个超长词。"""
    raw = str(text or "").strip().strip('"').strip("'")
    if not raw.lower().endswith(".txt") or any(c in raw for c in "\r\n\t\x00"):
        return ""
    path = Path(raw)
    return str(path) if path.is_file() else ""


def add_box_action(raw, imported_note):
    """加入词库：文件和多词直接导入。刚导入过文件时，空框保留那次结果。"""
    picked = txt_path_text(raw)
    if picked:
        return "file", picked
    if is_word_list_text(raw):
        return "list", raw
    if not str(raw or "").strip():
        return ("keep", "") if imported_note else ("empty", "")
    return "one", str(raw).strip()


class TxtFileDrop(QObject):
    """对话框上的文件拖放。词表区自己处理落在框里的文件。"""

    files_dropped = pyqtSignal(list)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            return False
        paths = local_file_paths(event.mimeData())
        if not paths:
            return False
        event.acceptProposedAction()
        if kind == QEvent.Drop:
            self.files_dropped.emit(paths)
        return True


class WordListDrop(QFrame):
    """词表区：点击打开文件，或把 txt 拖进来。"""

    browse_requested = pyqtSignal()
    files_dropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WordListDrop")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(86)
        self.setProperty("dropping", "false")
        self._file = ""
        self._ignore_click = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(2)
        self.hint = QLabel("拖入 TXT 词表，或点击选择\n每行一个词。自定编码写成「词 编码」")
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setWordWrap(True)
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.path = QLabel("还没有选择文件")
        self.path.setObjectName("WordListPath")
        self.path.setAlignment(Qt.AlignCenter)
        self.path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status = QLabel("")
        self.status.setObjectName("WordListStatus")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        font = self.status.font()
        font.setBold(True)
        self.status.setFont(font)
        self.status.hide()
        for label in (self.hint, self.path, self.status):
            label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.hint)
        layout.addWidget(self.path)
        layout.addWidget(self.status)

    def _status_extra(self):
        status = getattr(self, "status", None)
        return 22 if status is not None and status.isVisible() else 0

    def sizeHint(self):
        return QSize(0, 96 + self._status_extra())

    def minimumSizeHint(self):
        return QSize(0, 86 + self._status_extra())

    def set_file(self, path):
        self._file = str(path or "")
        name = Path(self._file).name if self._file else ""
        self.path.setToolTip(self._file)
        self.path.setText(name or "还没有选择文件")

    def set_result(self, text, kind="", detail=""):
        """文件区里的结果。成功用绿色，不把单词语的报错写在这里。"""
        color = {"ok": tk("ok"), "warn": tk("warn"), "err": tk("err")}.get(kind, tk("text"))
        self.status.setText(text or "")
        self.status.setToolTip(detail or text or "")
        self.status.setStyleSheet(
            f"QLabel#WordListStatus {{ color:{color}; background:transparent; }}")
        self.status.setVisible(bool(text))
        self.updateGeometry()

    def mouseReleaseEvent(self, event):
        if self._ignore_click:
            self._ignore_click = False
        elif event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.browse_requested.emit()
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event):
        if self._files(event):
            event.acceptProposedAction()
            self._set_dropping(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._files(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_dropping(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_dropping(False)
        files = self._files(event)
        if not files:
            event.ignore()
            return
        event.acceptProposedAction()
        self._ignore_click = True
        self.files_dropped.emit(files)

    def _files(self, event):
        return local_file_paths(event.mimeData())

    def _set_dropping(self, active):
        self.hint.setText("松开以导入词表" if active else "拖入 TXT 词表，或点击选择\n每行一个词。自定编码写成「词 编码」")
        self.setProperty("dropping", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


class CodeCards(QWidget):
    """已有编码在前，新增输入框始终跟在最后。"""
    problem = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background:transparent; border:none;}")
        body = QWidget()
        self.grid = QGridLayout(body)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(4)
        self.grid.setAlignment(Qt.AlignTop)
        self.scroll.setFixedHeight(134)
        for column in range(3):
            self.grid.setColumnStretch(column, 1)
        self.scroll.setWidget(body)
        row.addWidget(self.scroll, 1)
        self.entry = QFrame(body)
        self.entry.setObjectName("CodeCard")
        self.entry.setFixedHeight(30)
        line = QHBoxLayout(self.entry)
        line.setContentsMargins(1, 1, 1, 1)
        line.setSpacing(0)
        self.draft = QLineEdit()
        self.draft.setObjectName("CodeValue")
        self.draft.setAccessibleName("新增编码")
        self.draft.setAcceptDrops(False)
        self.draft.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.draft.returnPressed.connect(self.add_draft)
        line.addWidget(self.draft, 1)
        self.plus = button("＋", self.add_draft)
        self.plus.setObjectName("CodePlus")
        self.plus.setToolTip("添加左侧编码（回车）")
        self.plus.setAutoDefault(False)
        line.addWidget(self.plus)
        self.has_word = False
        self.cards = []
        self._layout_cards()

    def _layout_cards(self):
        for i, card in enumerate(self.cards):
            self.grid.addWidget(card, i // 3, i % 3)
        count = len(self.cards)
        self.grid.addWidget(self.entry, count // 3, count % 3)
        self.entry.setVisible(bool(count or self.has_word))
        self.plus.setVisible(bool(count))
        self.draft.setPlaceholderText("新增编码" if count else "输入编码")
        rows = count // 3 + 1
        self.scroll.widget().setMinimumHeight(rows * 34 - 4)

    def add_draft(self):
        if not self.draft.text().strip():
            self.draft.setFocus()
            return
        try:
            code = self._read_code(self.draft)
        except ValueError as error:
            self.problem.emit(str(error))
            return
        if any(card.findChild(QLineEdit).text().strip().lower() == code for card in self.cards):
            self.problem.emit("该编码已存在。")
            self.draft.selectAll()
            self.draft.setFocus()
            return
        self.problem.emit("")
        self.append(code)
        self.draft.clear()
        self.draft.setFocus()
        self.grid.activate()
        self.scroll.ensureWidgetVisible(self.entry)

    def append(self, code):
        card = QFrame()
        card.setObjectName("CodeCard")
        card.setFixedHeight(30)
        line = QHBoxLayout(card)
        line.setContentsMargins(1, 1, 1, 1)
        line.setSpacing(0)
        field = QLineEdit(code)
        field.setObjectName("CodeValue")
        field.setAcceptDrops(False)
        field.setPlaceholderText("编码")
        field.setAccessibleName("输入编码")
        field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        field.setToolTip(code)
        field.textChanged.connect(field.setToolTip)
        field.setCursorPosition(0)
        line.addWidget(field, 1)
        remove = button("×", lambda: self.remove(card))
        remove.setObjectName("CodeRemove")
        remove.setToolTip("删除此编码")
        remove.setAutoDefault(False)
        line.addWidget(remove)
        self.cards.append(card)
        self._layout_cards()

    def remove(self, card):
        self.cards.remove(card)
        self.grid.removeWidget(card)
        card.hide()
        card.deleteLater()
        self._layout_cards()

    def clear(self):
        self.has_word = False
        self.draft.clear()
        for card in self.cards[:]:
            self.remove(card)

        self._layout_cards()

    def set_codes(self, codes, has_word=False):
        self.clear()
        self.has_word = has_word
        self._layout_cards()
        for code in codes:
            self.append(code)
        self.scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _read_code(field):
        code = field.text().strip().lower()
        if not (code.isascii() and code.isalpha() and len(code) <= 64):
            field.setFocus()
            raise ValueError("编码请填写 1 至 64 个英文字母。")
        return code

    def values(self):
        fields = [card.findChild(QLineEdit) for card in self.cards]
        if self.draft.text().strip():
            fields.append(self.draft)
        codes = list(dict.fromkeys(self._read_code(field) for field in fields))
        if not codes:
            self.draft.setFocus()
            raise ValueError("请填写至少一个编码。")
        return codes


class WordDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.is_light_theme = not theme.is_dark
        self.blur = False

    def showEvent(self, event):
        super().showEvent(event)
        self.blur = _apply_backdrop(int(self.winId()))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tint = QColor("#edf2f8" if self.is_light_theme else "#20252c")
        tint.setAlpha(205 if self.blur else 255)
        p.setBrush(tint)
        p.setPen(QPen(QColor(128, 137, 152, 100)))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 16, 16)


class _SoftKeyboard(QWidget):
    """按主键区 15 个标准键宽排布，位置以四分之一键宽计。"""

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setObjectName("QuickKeyboard")
        self.setAccessibleName("软键盘")
        self.setFixedHeight(176)
        self.keys = {}
        self.cells = []
        self.mods = {}
        self.shifted = dict(zip("`1234567890-=[]\\;',./", '~!@#$%^&*()_+{}|:"<>?'))

        def add(row, col, units, label, callback, tip="", toggle=False):
            key = button(label, callback)
            key.setParent(self)
            key.setCursor(Qt.PointingHandCursor)
            key.setCheckable(toggle)
            key.setAccessibleName(tip or label)
            if tip:
                key.setToolTip(tip)
            self.cells.append((key, row, col, units))
            return key

        def modifier(row, col, units, label, name, tip=""):
            self.mods[name] = add(row, col, units, label, self._labels, tip, True)

        for row, start, chars in ((0, 0, "`1234567890-="), (1, 6, "qwertyuiop[]"),
                                  (2, 7, "asdfghjkl;'\\"), (3, 9, "zxcvbnm,./")):
            for i, ch in enumerate(chars):
                self.keys[ch] = add(row, start + i*4, 4, ch.upper(),
                                    lambda _, c=ch: self._type(c))
        back = add(0, 52, 8, "Back ⌫", lambda: self._send(Qt.Key_Backspace, ""), "退格")
        tab = add(1, 0, 6, "Tab", lambda: self._send(Qt.Key_Tab, "\t"), "Tab")
        self.enter = add(1, 54, 6, "Enter", lambda: self._send(Qt.Key_Return, "\n"), "回车")
        modifier(2, 0, 7, "Caps", "caps", "英文大小写锁定")
        modifier(3, 0, 9, "Shift ⇧", "shift", "下一键输入上档符号或大写字母")
        self.right = add(3, 49, 11, "Shift ⇧", page.english_mode.setChecked, "右 Shift · 切换中英文", True)
        page.english_mode.toggled.connect(self.right.setChecked)
        modifier(4, 0, 5, "Ctrl", "ctrl_l")
        win = add(4, 5, 5, "⊞", page.add_word_dialog, "词库")
        modifier(4, 10, 5, "Alt", "alt_l")
        space = add(4, 15, 25, "空格", lambda: self._send(Qt.Key_Space, " "))
        modifier(4, 40, 5, "Alt", "alt_r")
        page.roots = add(4, 45, 5, "Fn", page.show_roots, "显示或隐藏字根", True)
        menu = add(4, 50, 5, "☰", lambda: self._send(Qt.Key_Escape, ""), "取消当前拼写")
        modifier(4, 55, 5, "Ctrl", "ctrl_r")
        self._buttons = {ord(c.upper()): btn for c, btn in self.keys.items()}
        self._buttons.update({ord(symbol): self.keys[c] for c, symbol in self.shifted.items()})
        self._buttons.update({
            Qt.Key_Backspace: back, Qt.Key_Tab: tab, Qt.Key_Backtab: tab,
            Qt.Key_Return: self.enter, Qt.Key_Enter: self.enter, Qt.Key_Space: space,
            Qt.Key_CapsLock: self.mods["caps"], Qt.Key_Meta: win,
            Qt.Key_Super_L: win, Qt.Key_Super_R: win, Qt.Key_Menu: menu, Qt.Key_Escape: menu,
            Qt.Key_AltGr: self.mods["alt_r"],
        })
        self._held = {}
        self._flashes = {}
        page.keys = {c: key for c, key in self.keys.items() if c.isalpha()}
        page.symbol_keys = {c: key for c, key in self.keys.items() if c in punctuation}
        page.digit_width.toggled.connect(self._labels)
        self.setStyleSheet("""
            #QuickKeyboard QPushButton { min-width:0; min-height:0; padding:0; margin:0;
                border-radius:6px; font-size:13px; }
            #QuickKeyboard QPushButton:checked, #QuickKeyboard QPushButton:pressed {
                background:#0879e7; color:white; }
        """)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        def x(n):
            return round(n * (self.width() + 4) / 60)
        for key, row, col, units in self.cells:
            width = x(col + units) - x(col) - 4
            key.setGeometry(x(col), row * 36, width, 68 if key is self.enter else 32)
        # 回车跨两行，左下角让出反斜杠键。
        self.enter.setMask(QRegion(self.enter.rect()) - QRegion(0, 32, x(55)-x(54), 36))

    def _physical_button(self, event):
        key = event.key()
        if key == Qt.Key_Shift:
            return self.right if _right_shift(event) else self.mods["shift"]
        if key in (Qt.Key_Control, Qt.Key_Alt):
            right = event.nativeVirtualKey() in (0xA3, 0xA5) or event.nativeScanCode() & 0x100
            name = "ctrl" if key == Qt.Key_Control else "alt"
            return self.mods[name + ("_r" if right else "_l")]
        return self._buttons.get(key)

    def _release_if_idle(self, btn):
        if btn not in self._held.values() and not self._flashes[btn].isActive():
            btn.setDown(False)

    def reflect_key(self, event):
        if event.isAutoRepeat():
            return
        btn = self._physical_button(event)
        # 同一物理键松开时，Shift 状态或输出字符可能已经改变。
        token = event.nativeScanCode() or btn
        if event.type() == QEvent.KeyPress:
            if btn is None:
                return
            self._held[token] = btn
            btn.setDown(True)
            # 短按也能看到反馈，长按则等松开后再复原。
            if btn not in self._flashes:
                timer = self._flashes[btn] = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(lambda: self._release_if_idle(btn))
            self._flashes[btn].start(90)
        else:
            btn = self._held.pop(token, None)
            if btn is None:
                return
            self._release_if_idle(btn)
        if btn in (self.mods["shift"], self.right):
            self._labels()

    def clear_feedback(self):
        self._held.clear()
        for btn, timer in self._flashes.items():
            timer.stop()
            btn.setDown(False)

    def _labels(self, *_):
        shifted = (self.mods["shift"].isChecked() or self.mods["shift"] in self._held.values()
                   or self.right in self._held.values())
        for ch, key in self.keys.items():
            if ch.isalpha():
                continue
            symbol = self.shifted[ch] if shifted else ch
            symbol = self.page.symbol_output(symbol) if symbol in punctuation else self.page.typed_text(symbol)
            key.setText(symbol.replace("&", "&&"))

    def _type(self, ch):
        shift = self.mods["shift"].isChecked()
        if ch.isalpha():
            upper = shift
            if self.page.english_mode.isChecked():
                upper ^= self.mods["caps"].isChecked()
            text = ch.upper() if upper else ch
        else:
            text = self.shifted[ch] if shift else ch
        self._send(ord(ch.upper()), text)

    def _send(self, key, text):
        flags = Qt.NoModifier
        for name, btn in self.mods.items():
            if btn.isChecked() and name != "caps":
                flags |= (Qt.ShiftModifier if name == "shift" else
                          Qt.ControlModifier if name.startswith("ctrl") else Qt.AltModifier)
                btn.setChecked(False)
        self.page.soft_key(key, text, flags)
        if flags & Qt.ShiftModifier:
            self._labels()




class PageQuickInput(QWidget):
    append_requested = pyqtSignal(str)
    external_choice = pyqtSignal(str)
    page_size = 9

    def __init__(self, engine=None):
        super().__init__()
        self.engine = engine or InputEngine(resource_path("assets", "quick_input"),
                                            Path(userdata_dir()) / "quick_input.sqlite3")
        self.code = ""
        self.words = []
        self.offset = 0
        self.prediction_selected = False
        self.is_prediction = False
        self.external_target = None
        self.direct_preview = None
        self.setting_preedit = False
        self.symbol_target = None
        self.phrase_tail = []
        self.last_learning = None
        self._word_list_dir = ""
        self.english_prefix = EnglishPrefix()
        self.english_popup = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        compose = QWidget()
        top = QVBoxLayout(compose)
        top.setContentsMargins(0, 0, 0, 0)
        self.switch_bar = QFrame()
        self.switch_bar.setObjectName("QuickSwitchBar")
        self.switch_bar.setAttribute(Qt.WA_StyledBackground, True)
        self.switch_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        header = QHBoxLayout(self.switch_bar)
        header.setContentsMargins(14, 5, 14, 5)
        header.setSpacing(8)
        self.switch_panel = QFrame()
        self.switch_panel.setObjectName("QuickSwitchPanel")
        self.switch_panel.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        options = QVBoxLayout(self.switch_panel)
        options.setContentsMargins(5, 4, 5, 4)
        options.setSpacing(10)
        self._switch_by_label = {}

        def add_switch(row, title, tip, shortcut="", off_title=None):
            host, name, switch = _switch_pair(title, tip, vertical=row is options)
            if off_title is not None:
                def show_state(enabled):
                    name.setText(title if enabled else off_title)

                switch.toggled.connect(show_state)
                show_state(switch.isChecked())
            name.installEventFilter(self)
            self._switch_by_label[name] = switch
            if shortcut:
                key = QLabel(shortcut)
                if row is header:
                    self.system_shortcut = key
                    key.hide()
                key.setObjectName("QuickKey")
                key.setToolTip(tip)
                key.setCursor(Qt.PointingHandCursor)
                if row is not header:
                    key.installEventFilter(self)
                    self._switch_by_label[key] = switch
                host.layout().addWidget(key, 0, Qt.AlignCenter)
            row.addWidget(host, 0, Qt.AlignCenter)
            return name, switch

        self.system_switch_name, self.system_switch = add_switch(
            header, "开启", hkmap.label("quick")+" 开启跨应用输入", hkmap.label("quick").replace("+"," + "))
        self.system_switch_name.setObjectName("QuickTitle")
        self.quick_link = ShortcutLink("quick", self.system_shortcut)
        header.addWidget(self.quick_link)
        header.addStretch(1)
        switches = []
        width_tips = {
            "symbol_width": "符号单独切换全角或半角",
            "digit_width": "字母和数字一起切换全角或半角",
        }
        for kind, option in (("符号", "symbol_width"), ("字母/数字", "digit_width")):
            _name, switch = add_switch(options, "全角" + kind, width_tips[option],
                                       off_title="半角" + kind)
            switch.setChecked(self.engine.option(option, False))
            switch.toggled.connect(lambda enabled, name=option: self.engine.set_option(name, enabled))
            switches.append(switch)
        self.width_toggle, self.digit_width = switches
        self.english_mode_name, self.english_mode = add_switch(
            options, "英文", "轻按右 Shift 切换中英文，中文状态下 Shift＋字母临时输入一个英文单词", "右 Shift",
            off_title="中文")
        self._system_active = False
        self._temporary_english = False
        self.right_shift_tap = False
        self.english_mode.toggled.connect(self._english_changed)
        self._style_switch_bar()
        theme.changed.connect(self._style_switch_bar)
        self.toolbar_group = QWidget()
        button_row = QHBoxLayout(self.toolbar_group)
        button_row.setContentsMargins(0, 0, 0, 0)
        self.speed = QLabel("0 字/分")
        self.speed.setToolTip("本段已上屏字数 ÷ 连续输入时长；停输 5 秒清零")
        self.stats_group = QWidget()
        stats = QHBoxLayout(self.stats_group)
        stats.setContentsMargins(0, 0, 0, 0)
        stats.setSpacing(8)
        self.external_count = 0
        self.count = QLabel("0 字")
        for label, sample in ((self.count, "999999 字"), (self.speed, "9999 字/分")):
            label.setObjectName("QuickStat")
            label.ensurePolished()
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance(sample) + 2)
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            stats.addWidget(label)
        self.edit_button = apply_medium_button(QPushButton("编辑"))
        self.edit_button.setEnabled(False)
        self.edit_button.setStyleSheet(
            "QPushButton { min-width:39px; max-width:39px; padding:-1px 12px 1px 12px; background-color: #f6c84e; color: #342600; border: 1px solid #f6c84e; }"
            "QPushButton:hover { background-color: #ffdb72; border-color: #ffdb72; }"
            "QPushButton:pressed { background-color: #e6b539; border-color: #e6b539; }"
            "QPushButton:disabled { background-color: #e4d8b5; color: #70664b; border-color: #e4d8b5; }"
        )
        self.edit_button.setFocusPolicy(Qt.NoFocus)
        self.edit_button.setToolTip("将输入内容移到文本编辑末尾")
        self.edit_button.clicked.connect(self.send_text)
        button_row.addWidget(self.edit_button, 0, Qt.AlignVCenter)
        self.add_word_button = add_word = QToolButton()
        add_word.setObjectName("QuickWords")
        add_word.setText("词库")
        add_word.setCursor(Qt.PointingHandCursor)
        add_word.setFocusPolicy(Qt.NoFocus)
        add_word.clicked.connect(self.add_word_dialog)
        add_word.setToolTip("词库 · 添加、导入或修改词条")
        add_word.setAccessibleName("词库")
        button_row.setSpacing(8)
        button_row.addWidget(add_word, 0, Qt.AlignVCenter)
        self.quick_word = WordEntry(self)
        self.quick_word.setObjectName("QuickWordEntry")
        self.quick_word.setAccessibleName("快速录入新词")
        self.quick_word.setPlaceholderText("中英文新词")
        self.quick_word.setFixedHeight(29)
        self.quick_word.setMinimumWidth(86)
        self.quick_word.setMaximumWidth(164)
        self.quick_word.candidates_changed.connect(self._preview_word_entry)
        self.quick_word.list_pasted.connect(self.quick_word.setText)
        self.quick_word.returnPressed.connect(self._quick_add_word)
        self.quick_add = QToolButton()
        self.quick_add.setObjectName("QuickWordAdd")
        self.quick_add.setText("+")
        self.quick_add.setAccessibleName("添加新词")
        self.quick_add.setFixedSize(29, 29)
        self.quick_add.setCursor(Qt.PointingHandCursor)
        self.quick_add.setFocusPolicy(Qt.NoFocus)
        self.quick_add.clicked.connect(self._quick_add_word)
        mark_action(self.quick_add)
        self.quick_word.textChanged.connect(self._sync_quick_add)
        self.quick_word.candidates_changed.connect(self._sync_quick_add)
        self._sync_quick_add()
        button_row.addWidget(self.quick_word, 1, Qt.AlignVCenter)
        button_row.addWidget(self.quick_add, 0, Qt.AlignVCenter)
        header.addWidget(self.stats_group)
        header.addWidget(self.toolbar_group)
        self.idle_timer = QTimer(self)
        self.idle_timer.setTimerType(Qt.PreciseTimer)
        self.idle_timer.setSingleShot(True)
        self.idle_timer.timeout.connect(self.reset_speed)
        self.reset_speed()
        top.addWidget(self.switch_bar)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("QuickEditor")
        self.editor.document().contentsChange.connect(self.on_document_edit)
        self.editor.textChanged.connect(self.update_count)
        self.editor_hint = "空格选首项，回车或 Esc 取消，减号和等号键翻页。"
        self.editor.installEventFilter(self)
        self.editor.viewport().installEventFilter(self)
        self.editor.cursorPositionChanged.connect(self.cursor_changed)
        self.editor.selectionChanged.connect(self.cursor_changed)
        editor_row = QHBoxLayout()
        editor_row.setSpacing(8)
        editor_row.addWidget(self.editor, 1)
        editor_row.addWidget(self.switch_panel)
        top.addLayout(editor_row, 1)
        layout.addWidget(compose, 19)

        middle = QSplitter(Qt.Horizontal)
        middle.setChildrenCollapsible(False)
        middle.setHandleWidth(8)
        middle.setStyleSheet("QSplitter::handle:horizontal { background: transparent; border: none; }")
        self.spelling_panel = spelling = QFrame()
        spelling.setObjectName("QuickSpelling")
        spelling.setAccessibleName("拼写与候选词")
        spelling.setMinimumWidth(230)
        left = QVBoxLayout(spelling)
        left.setContentsMargins(12, 8, 12, 8)
        left.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.status = QLabel("智能拼写")
        self.status.setObjectName("SpellingCode")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.status, 1)
        self.system_mode_label = QLabel(hkmap.label("quick")+" 开启跨应用输入")
        self.set_system_mode(False)
        row.addWidget(self.system_mode_label)
        self.system_mode_label.setObjectName("SpellingMode")
        self.system_mode_label.setCursor(Qt.PointingHandCursor)
        self.system_mode_label.installEventFilter(self.quick_link)
        left.addLayout(row)
        divider = QFrame()
        divider.setObjectName("SpellingRule")
        divider.setFixedHeight(1)
        left.addWidget(divider)
        self.strip = QWidget()
        self.strip.setObjectName("QuickCandidateBar")
        self.strip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.strip.setFixedHeight(34)
        self.choices = []
        for i in range(self.page_size * 3):
            item = button("", lambda _, n=i: self.choose(n))
            item.setParent(self.strip)
            if i == 0:
                item.setObjectName("SpellingFirst")
            item.setFixedHeight(26)
            item.setContextMenuPolicy(Qt.CustomContextMenu)
            item.customContextMenuRequested.connect(lambda pos, n=i: self.candidate_menu(n, pos))
            self.choices.append(item)
        self.prev = button("−", lambda: self.turn(-1))
        self.next = button("+", lambda: self.turn(1))
        for widget, hint in ((self.prev, "上一页 · − / PgUp"), (self.next, "下一页 · = / PgDn")):
            widget.setFixedSize(26, 24)
            widget.setToolTip(hint)
            widget.setAccessibleName(hint)
            widget.setObjectName("SpellingPage")
            row.addWidget(widget)
        self._style_spelling()
        theme.changed.connect(self._style_spelling)
        left.addWidget(self.strip)
        left.addStretch()
        self.digit_width.toggled.connect(self._clear_english)
        middle.addWidget(spelling)
        self.alternatives = QListWidget()
        self.alternatives.setObjectName("QuickSimilar")
        self.alternatives.setAccessibleName("相似字与同键符号")
        self.alternatives.setMouseTracking(True)
        self.alternatives.setSpacing(2)
        self.alternatives.setFocusPolicy(Qt.NoFocus)
        self.alternatives.setViewMode(QListWidget.IconMode)
        self.alternatives.setMovement(QListWidget.Static)
        self.alternatives.setResizeMode(QListWidget.Adjust)
        self.alternatives.itemClicked.connect(self.correct)
        middle.addWidget(self.alternatives)
        middle.setSizes([540, 210])
        self.candidate_panel = middle
        layout.addWidget(middle, 30)

        self.keyboard = _SoftKeyboard(self)
        layout.addWidget(self.keyboard)
        self.update_width(self.width_toggle.isChecked())
        self.width_toggle.toggled.connect(self.update_width)
        self.word_entry_preview = None
        self.strip.installEventFilter(self)
        self.setFocusProxy(self.editor)
        self.refresh("")

    def _style_spelling(self, *_):
        self.spelling_panel.setStyleSheet(
            f"QFrame#QuickSpelling {{background:{tk('panel')};border:1px solid {tk('border')};border-radius:12px;}}"
            f"QFrame#SpellingRule {{background:{tk('border')};border:none;}}"
            "QLabel {background:transparent;border:none;padding:0;}"
            f"QLabel#SpellingCode {{color:{tk('text_strong')};font-size:15px;font-weight:600;}}"
            f"QLabel#SpellingMode {{color:{tk('text_mut')};font-size:12px;}}"
            "QWidget#QuickCandidateBar {background:transparent;border:none;}"
            f"QPushButton {{background:transparent;color:{tk('text')};border:none;border-radius:5px;"
            "min-width:0;min-height:0;padding:0;font-size:14px;}"
            f"QPushButton#SpellingPage {{min-width:24px;min-height:22px;background:{tk('input_bg')};border:1px solid {tk('border')};}}"
            f"QPushButton#SpellingPage:disabled {{color:{tk('text_mut')};background:transparent;}}"
            f"QPushButton#SpellingPage:hover:enabled, QWidget#QuickCandidateBar QPushButton:hover "
            f"{{background:{tk('accent_hover')};color:white;}}"
            f"QPushButton#SpellingFirst {{background:{tk('accent')};color:white;font-weight:600;}}"
        )

    def _style_switch_bar(self, *_):
        style = (
            "QFrame#QuickSwitchBar, QFrame#QuickSwitchPanel {"
            f"background:{tk('panel')}; border:1px solid {tk('border')}; border-radius:12px;"
            "}"
            f"QLabel {{color:{tk('text')}; background:transparent; border:none;}}"
            f"QLabel#QuickTitle {{color:{tk('text_strong')}; font-weight:600;}}"
            f"QLabel#QuickStat {{color:{tk('text_mut')}; font-size:13px;}}"
            f"QLabel#QuickKey {{color:{tk('text_mut')}; background:{tk('input_bg')};"
            f"border:1px solid {tk('border')}; border-radius:5px; padding:1px 5px; font-size:12px;}}"
            "QToolButton#QuickWords {"
            "min-width:39px; max-width:39px; min-height:27px; max-height:27px; padding:0 12px; border-radius:7px; font-size:13px; font-weight:600;"
            f"color:{tk('text')}; background:{tk('input_bg')}; border:1px solid {tk('border')};}}"
            "QFrame#QuickSwitchPanel QLabel#QuickSwitchName {font-size:12px;}"
            "QFrame#QuickSwitchPanel QLabel#QuickKey {padding:0 4px; font-size:11px;}"
            f"QToolButton#QuickWords {{color:white; background:{tk('accent')}; border-color:{tk('accent')};}}"
            f"QToolButton#QuickWords:hover {{background:{tk('accent_hover')}; color:white;}}"
            f"QToolButton#QuickWords:pressed {{background:{tk('accent')};}}"
            f"QLineEdit#QuickWordEntry {{background:{tk('input_bg')};color:{tk('text')};"
            f"border:1px solid {tk('border')};border-radius:7px;padding:0 7px;min-width:70px;font-size:13px;}}"
            f"QLineEdit#QuickWordEntry:focus {{border-color:{tk('accent')};}}"
            f"QToolButton#QuickWordAdd {{color:white;background:{tk('accent')};"
            "border:none;border-radius:7px;padding:0;font-size:19px;}"
            f"QToolButton#QuickWordAdd:hover {{background:{tk('accent_hover')};}}"
        )
        self.switch_bar.setStyleSheet(style)
        self.switch_panel.setStyleSheet(style)
        for switch in (
            self.system_switch, self.width_toggle,
            self.digit_width, self.english_mode,
        ):
            switch.update()

    def set_system_mode(self, active):
        # 页内开关可能先于实际启用变亮，侧栏还会重复同步同一次启用。
        starting = active and not self._system_active
        self._system_active = active
        if starting:
            if self.english_mode.isChecked():
                self.english_mode.setChecked(False)
            else:
                self.right_shift_tap = False
                self._temporary_english = False
                self._clear_english()
        self.system_switch.setChecked(active)
        self.refresh_shortcut_hint()

    def refresh_shortcut_hint(self):
        key = hkmap.label("quick")
        self.system_shortcut.setText(key.replace("+"," + "))
        hint = f"跨应用输入已开启 · {key} 关闭" if self._system_active else f"{key} 开启跨应用输入"
        self.system_switch.setToolTip(hint)
        for label, switch in self._switch_by_label.items():
            if switch is self.system_switch:
                label.setToolTip(hint)
        self.system_mode_label.setText(hint)

    def typed_text(self, text):
        converted = []
        for char in text:
            switch = self.digit_width if char.isalnum() else self.width_toggle
            converted.append(char.translate(FULL_WIDTH) if switch.isChecked() else char)
        return "".join(converted)

    def update_count(self):
        self.edit_button.setEnabled(not self.editor.document().isEmpty())
        self.count.setText(f"{len(self.editor.toPlainText()) + self.external_count} 字")

    def external_commit(self, delta):
        self.external_count = max(0, self.external_count + delta)
        self.input_activity(max(0, delta))
        self.update_count()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 790
        if getattr(self, "_compact", None) == compact:
            return
        self._compact = compact
        self.system_shortcut.setVisible(not compact)
        self.toolbar_group.setStyleSheet(
            "QWidget {font-size:13px;}" if compact else "")
        self.stats_group.setStyleSheet("QLabel {font-size:13px;}" if compact else "")
        for label, sample in ((self.count, "999999 字"), (self.speed, "9999 字/分")):
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance(sample) + 2)

    def reset_speed(self):
        self.phrase_tail = []
        self.started_typing = self.last_input = None
        self.typed_count = 0
        self.speed.setText("0 字/分")

    def input_activity(self, count=0):
        now = monotonic()
        if self.last_input is None or now - self.last_input >= 5:
            self.started_typing = now
            self.typed_count = 0
        self.last_input = now
        self.typed_count += count
        rate = round(60 * self.typed_count / max(1, now - self.started_typing))
        self.speed.setText(f"{rate} 字/分")
        self.idle_timer.start(5000)

    def symbol_context(self, key):
        return f"symbol/{int(self.width_toggle.isChecked())}/{key}"

    def symbol_output(self, key):
        return self.engine.recent(self.symbol_context(key), self.typed_text(key))

    def showEvent(self, event):
        super().showEvent(event)
        if self.window().isActiveWindow():
            self.editor.setFocus()

    def refresh(self, code, predictions=()):
        self.symbol_target = None
        self.code = code
        self.offset = 0
        self.prediction_selected = False
        self.previous_offsets = []
        mode = "混输"
        self.words = list(predictions)
        if code and code.islower() and len(code) <= 64:
            self.words = self.engine.candidates(code, mode, True)
        self.is_prediction = bool(predictions) and not code
        self.editor.setPlaceholderText("" if code else self.editor_hint)
        self.setting_preedit = True
        try:
            QApplication.sendEvent(self.editor, QInputMethodEvent(code, []))
        finally:
            self.setting_preedit = False
        self.render()

    def preview_composition(self, code="", words=(), offset=0):
        # 只镜像候选浮窗，不把外部拼写送入页面的编辑器或词库。
        self.direct_preview = SimpleNamespace(code=code, words=words, offset=offset) if code else None
        self.render()

    def show_external(self, target, code, words, *, prediction=False, symbol=None):
        self.external_target = target
        self.code = code
        self.words = words
        self.is_prediction = prediction
        self.symbol_target = symbol
        self.offset = 0
        self.previous_offsets = []
        self.prediction_selected = False
        self.render()

    def leave_external(self):
        if self.external_target is not None:
            self.external_target = None
            self.refresh("")

    def render(self):
        source = self.word_entry_preview or self.direct_preview or self
        self.status.setText(source.code or ("联想" if self.is_prediction else "智能拼写"))
        self.visible_count = 0
        self.shortcut_count = 0
        row = 0
        x = 4
        self.status.setToolTip(self.status.text())
        self.system_mode_label.setVisible(self.strip.width() >= 365)
        for i, item in enumerate(self.choices):
            index = source.offset + i
            if index >= len(source.words) or row >= 3:
                item.hide()
                continue
            word = source.words[index]
            metrics = item.fontMetrics()
            label = f"{i+1} {word}" if row == 0 else word
            width = metrics.horizontalAdvance(label) + 14
            right = self.strip.width() - 4
            if x > 4 and (x + width > right or (row == 0 and i == self.page_size)):
                row += 1
                if row == 3:
                    item.hide()
                    continue
                x = 4
                right = self.strip.width() - 4
                label = word
                width = metrics.horizontalAdvance(label) + 14
            width = min(width, max(12, right-x))
            item.setGeometry(x, 3 + row*29, width, 26)
            item.setText(metrics.elidedText(label, Qt.ElideRight, max(1, width - 8)))
            item.setToolTip(word)
            item.show()
            x += width + 1
            self.visible_count += 1
            if row == 0:
                self.shortcut_count += 1
        self.strip.setFixedHeight(34 + min(row, 2)*29)
        self.prev.setEnabled(source.offset > 0 and self.direct_preview is None)
        self.next.setEnabled(self.direct_preview is None and source.offset + self.visible_count < len(source.words))
        self.update_similar()

    def turn(self, step):
        if step > 0 and self.next.isEnabled():
            self.previous_offsets.append(self.offset)
            self.offset += self.visible_count
        elif step < 0 and self.previous_offsets:
            self.offset = self.previous_offsets.pop()
        else:
            return
        self.prediction_selected = self.is_prediction
        self.render()

    def cursor_changed(self):
        if self.setting_preedit or self.external_target:
            return
        self.phrase_tail = []
        self.symbol_target = None
        if self.code or self.is_prediction:
            self.refresh("")
        else:
            self.update_similar()

    def update_similar(self):
        self.alternatives.clear()
        if self.word_entry_preview is None and self.direct_preview is None and self.symbol_target:
            key, original, _, _ = self.symbol_target
            variants = (key, chr(ord(key) + 0xFEE0), *SYMBOL_CHOICES.get(key, ()))
            for symbol in dict.fromkeys(variants):
                if symbol != original:
                    width = "半" if symbol.isascii() or all("\uff61" <= c <= "\uffdc" for c in symbol) else "全"
                    item = QListWidgetItem(f"{width} {symbol}", self.alternatives)
                    item.setData(Qt.UserRole, symbol)
            return
        source = self.word_entry_preview or self.direct_preview or self
        char = (source.words[source.offset] if source.code and source.words
                else (self.words[self.offset][:1] if self.external_target and self.words
                      else "" if self.external_target else self.editor.textCursor().selectedText()))
        if len(char) != 1:
            return
        shapes, sounds = self.engine.similar(char)
        seen = set()
        last = self.engine.recent("similar/" + char)
        for group, words in (("上次选用", [last] if last else ()), ("形近", shapes), ("同音", sounds)):
            for word in words:
                if word not in seen:
                    item = QListWidgetItem(word)
                    self.alternatives.addItem(item)
                    seen.add(word)

    def correct(self, item):
        word = item.data(Qt.UserRole) or item.text()
        if self.direct_preview is not None:
            return
        if self.external_target:
            self.external_choice.emit(word)
            return
        if self.symbol_target:
            key, original, end, revision = self.symbol_target
            cursor = self.editor.textCursor()
            if (cursor.position() == end and not cursor.hasSelection()
                    and self.editor.document().revision() == revision):
                cursor.setPosition(end - len(original), cursor.KeepAnchor)
                if cursor.selectedText() == original:
                    cursor.insertText(word)
                    self.engine.remember(self.symbol_memory_context, word)
            self.symbol_target = None
            self.update_similar()
        elif self.code:
            if self.words:
                self.engine.remember("similar/" + self.words[self.offset], word)
            self.commit(word)
        elif len(self.editor.textCursor().selectedText()) == 1:
            self.engine.remember("similar/" + self.editor.textCursor().selectedText(), word)
            self.editor.insertPlainText(word)
        self.editor.setFocus()

    def on_document_edit(self, pos, removed, added):
        # Qt 更新拼音预编辑串也会发出 contentsChange，不应清空连续学习或触发撤销。
        if self.setting_preedit:
            return
        self.phrase_tail = []
        if not self.last_learning:
            return
        start, end, choice, observations, run = self.last_learning
        self.last_learning = None
        if removed and start <= pos < end and pos + removed <= end:
            if choice:
                if hasattr(choice, "wait"):
                    choice = choice.wait(1.0)
                if choice:
                    self.engine.undo_choice(choice)
            self.engine.undo_observations(observations, run)

    def commit(self, word, learn=True):
        code = self.code
        cursor = self.editor.textCursor()
        start = cursor.selectionStart()
        tail = list(self.phrase_tail) if not cursor.hasSelection() and self.last_input is not None and monotonic()-self.last_input < 5 else []
        reading = self.engine.reading_for_input(code, word) if learn and len(word)<=8 and all("一"<=c<="鿿" for c in word) else None
        if learn and self.is_prediction and getattr(self, "prediction_context", None):
            self.engine.remember(self.prediction_context, word)
        self.input_activity(len(word))
        self.refresh("")
        cursor.beginEditBlock()
        cursor.insertText(word)
        cursor.endEditBlock()
        self.editor.setTextCursor(cursor)
        choice = self.engine.learn(code, word, "混输", True) if learn and code else None
        observations = []
        run = None
        if reading:
            if not tail:
                self.phrase_run = uuid4().hex
            tail.append((word, reading))
            while sum(len(part) for part, _ in tail) > 8:
                tail.pop(0)
            combinations = [("".join(w for w, _ in tail[i:]), " ".join(r for _, r in tail[i:]))
                            for i in range(len(tail)-1)]
            run = self.phrase_run
            observations = self.engine.observe(combinations, run)
            self.phrase_tail = tail
        if choice or observations:
            self.last_learning = (start, self.editor.textCursor().position(), choice, observations, run)
        self.prediction_context = "next/" + word[-1:]
        predictions = self.engine.predictions(word)
        self.refresh("", predictions)

    def shutdown(self):
        flush = getattr(self.engine, "flush_learning", None)
        if callable(flush):
            flush(timeout=2.0)

    def choose(self, slot):
        if self.direct_preview is not None:
            return
        index = self.offset + slot
        if 0 <= slot < self.visible_count and index < len(self.words):
            if self.external_target:
                self.external_choice.emit(self.words[index])
                return
            self.commit(self.words[index])
        self.editor.setFocus()

    def candidate_menu(self, slot, pos):
        if self.direct_preview is not None or not self.code or self.offset + slot >= len(self.words):
            return
        code, word = self.code, self.words[self.offset + slot]
        menu = QMenu(self)
        pin = menu.addAction("固定为首选")
        forget = menu.addAction("忘记这个编码的排序")
        delete = None
        if self.engine.db.execute("SELECT 1 FROM phrases WHERE word=? AND hits>=2", (word,)).fetchone():
            delete = menu.addAction("删除这个自动词")
        action = menu.exec_(self.choices[slot].mapToGlobal(pos))
        if action == pin:
            self.engine.pin(code, word)
        elif action == forget:
            self.engine.forget(code, word)
        elif delete is not None and action == delete:
            self.engine.delete_phrase(word)
            self.refresh(code)
        # Keep the visible candidate snapshot until the next composition.

    def _preview_word_entry(self, field):
        self.word_entry_preview = field if field.code else None
        self.render()

    def _word_codes(self, word):
        return (self.engine.custom_codes(word) or self.engine.entry_codes(word)
                or self.engine.suggested_codes(word))

    def _save_word(self, word, codes):
        existing = self.engine.custom_codes(word) or self.engine.entry_codes(word)
        if existing and not set(existing).issubset(codes):
            self.engine.update_word_codes(word, codes)
        else:
            self.engine.add_custom_word(word, codes)

    def _sync_quick_add(self):
        self.quick_add.setEnabled(bool(self.quick_word.text().strip() or self.quick_word.code))

    def _quick_add_word(self):
        field = self.quick_word
        if field.code:
            field.choose(0)
        action, word = add_box_action(field.text(), "")
        if action == "empty":
            field.setPlaceholderText("请输入新词")
            field.setFocus()
            return
        codes = self._word_codes(word) if action == "one" else []
        if not codes:
            if self.add_word_dialog(initial=word):
                field.clear()
            return
        try:
            self._save_word(word, codes)
        except ValueError:
            if self.add_word_dialog(initial=word):
                field.clear()
            return
        field.clear()
        field.setPlaceholderText("已添加")
        field.setFocus()
        if self.code and not self.external_target:
            self.refresh(self.code)

    def add_word_dialog(self, *, initial=""):
        dialog = WordDialog(self)
        dialog.setWindowTitle("词库")
        dialog.setObjectName("QuickWordDialog")
        dialog.setMinimumWidth(520)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 8, 18, 16)
        layout.setSpacing(9)
        header = DragBar(dialog)
        row = QHBoxLayout(header)
        row.setContentsMargins(3, 0, 0, 0)
        title = QLabel("词库")
        title.setObjectName("WordTitle")
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(title, 1)
        row.addWidget(TitleStrip(dialog))
        layout.addWidget(header)
        light = dialog.is_light_theme
        face = "rgba(255,255,255,155)" if light else "rgba(255,255,255,17)"
        edge = "rgba(45,55,75,40)" if light else "rgba(255,255,255,35)"
        field_bg = "rgba(255,255,255,205)" if light else "rgba(0,0,0,44)"
        dialog.setStyleSheet(f"""
            QDialog#QuickWordDialog, QLabel, DragBar, TitleStrip {{background:transparent;}}
            QLabel, QGroupBox, QPushButton, QLineEdit {{color:{tk('text_strong')};font-size:14px;}}
            QLabel#WordTitle {{font-size:20px;font-weight:600;}}
            QGroupBox {{background:{face};border:1px solid {edge};border-radius:13px;
                        margin:0;padding:28px 6px 3px;font-weight:600;}}
            QGroupBox::title {{subcontrol-origin:border;subcontrol-position:top left;
                              left:15px;top:8px;background:transparent;}}
            QLineEdit {{background:{field_bg};border:1px solid {edge};border-radius:8px;
                        padding:5px 9px;min-height:19px;selection-background-color:#377ade;}}
            QLineEdit:focus {{border-color:#549bff;}}
            QLineEdit:disabled, QPushButton:disabled, QLabel#WordListPath {{color:{tk('text_mut')};}}
            QPushButton {{background:{face};border:1px solid {edge};border-radius:7px;
                          padding:0 3px;min-height:27px;max-height:27px;font-size:13px;font-weight:600;}}
            QPushButton[wordAction="true"] {{min-width:88px;max-width:88px;}}
            QPushButton:hover {{background:rgba(100,150,230,65);}}
            QPushButton[primary="true"]:enabled {{background:#1675e7;color:white;}}
            QPushButton[primary="true"]:hover {{background:#318afa;}}
            QPushButton:pressed {{background:#155bbe;}}
            QFrame#CodeCard {{background:{field_bg};border:1px solid {edge};border-radius:8px;}}
            QLineEdit#CodeValue {{background:transparent;border:none;padding:0 3px;min-width:0;min-height:26px;}}
            QLineEdit#CodeValue:focus {{background:rgba(66,139,245,35);}}
            QPushButton#CodeRemove, QPushButton#CodePlus {{padding:0;min-width:26px;max-width:26px;
                min-height:26px;max-height:26px;border:none;border-radius:7px;font-size:15px;background:transparent;}}
            QPushButton#CodeRemove:hover {{background:#cb4949;color:white;}}
            QPushButton#CodePlus {{min-width:26px;max-width:26px;min-height:26px;max-height:26px;
                background:#1675e7;color:white;}}
            QPushButton#CodePlus:hover {{background:#318afa;}}
            QFrame#WordListDrop {{{file_drop_style("quick_input")}}}
            QFrame#WordListDrop[dropping="true"] {{{file_drop_style("quick_input", active=True)}}}
        """)
        add_box = QGroupBox("添加或修改词条")
        file_box = QGroupBox("从文件加词")
        layout.addWidget(add_box)
        layout.addWidget(file_box)
        file_layout = QVBoxLayout(file_box)
        drop = WordListDrop()
        file_layout.addWidget(drop)
        add_form = QFormLayout(add_box)
        add_form.setHorizontalSpacing(14)
        add_form.setVerticalSpacing(7)
        add_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        term = WordEntry(self)
        add_codes = CodeCards()
        for field in (term, add_codes):
            field.setAcceptDrops(False)
        term.setPlaceholderText("输入新词或查找已有词条")
        add_codes.setObjectName("NewWordCodes")
        word_row = QHBoxLayout()
        word_row.addWidget(term, 1)
        language = QPushButton("中文")
        language.setAutoDefault(False)
        language.setCheckable(True)
        language.setToolTip("切换中英文（右 Shift）")
        language.toggled.connect(lambda english: language.setText("英文" if english else "中文"))
        language.setChecked(self.english_mode.isChecked())
        self.english_mode.toggled.connect(language.setChecked)
        language.clicked.connect(self.english_mode.setChecked)
        language.clicked.connect(term.setFocus)
        word_row.addWidget(language)
        add_form.addRow("词语", word_row)
        add_form.addRow("输入编码", add_codes)
        feedback = QLabel()
        feedback.setObjectName("QuickWordFeedback")
        feedback.setWordWrap(False)
        feedback.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        feedback.setFixedHeight(29)
        feedback.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        feedback.setTextFormat(Qt.PlainText)
        changed = False
        file_note = {"text": "", "kind": ""}

        def paint_feedback(text, kind):
            color = {"ok": tk("ok"), "warn": tk("warn"), "err": tk("err")}.get(kind, tk("text"))
            feedback.setText(" ".join(text.splitlines()))
            feedback.setToolTip(text)
            feedback.setStyleSheet(
                f"QLabel#QuickWordFeedback {{ color:{color}; background:transparent; }}")

        def show_problem(text):
            file_note["text"] = text
            file_note["kind"] = "err"
            add.setEnabled(bool(term.text().strip()))
            drop.set_result(text, "err", text)
            paint_feedback(text, "err")

        def show_import(name, result, on_drop_zone=True):
            short, full, kind = word_import_notice(name, result)
            note = full
            if on_drop_zone:
                drop.set_result(short, kind, full)
                if result.get("capped"):
                    note = f"「{name}」仅处理了前 {result.get('limit', 10000)} 个词。"
                elif result.get("failed"):
                    note = f"「{name}」{result['failed'][0]}"
                else:
                    note = f"已处理「{name}」。"
            file_note["text"] = note
            file_note["kind"] = kind
            add.setEnabled(kind == "ok" or bool(term.text().strip()))
            paint_feedback(note, kind)

        def use_file(path):
            nonlocal changed
            drop.set_file(path)
            parent = str(Path(path).expanduser().parent)
            if parent:
                self._word_list_dir = parent
            try:
                result = self.import_word_list_file(path)
            except ValueError as error:
                show_problem(str(error))
                return
            except OSError as error:
                show_problem(f"读不了这个文件：{error.strerror or error}")
                return
            changed = True
            show_import(Path(path).name, result)
            landed = txt_path_text(term.text())
            if landed and Path(landed) == Path(path):
                term.clear()
                add_codes.clear()

        def browse():
            path, _chosen = QFileDialog.getOpenFileName(
                dialog, "选择词表", self._word_list_dir, "文本文件 (*.txt)")
            if path:
                use_file(path)

        def dropped(paths):
            chosen = first_txt_path(paths)
            if not chosen:
                show_problem("请拖入 .txt 文本文件。")
                return
            use_file(chosen)

        drop.browse_requested.connect(browse)
        drop.files_dropped.connect(dropped)
        watcher = TxtFileDrop(dialog)
        watcher.files_dropped.connect(dropped)
        dialog.setAcceptDrops(True)
        dialog.installEventFilter(watcher)

        def lookup(text):
            word = text.strip()
            add.setEnabled(bool(word) or file_note["kind"] == "ok")
            add_codes.set_codes(self._word_codes(word), has_word=bool(word))
            if word:
                paint_feedback("", "")

        def take_list(text, name):
            nonlocal changed
            result = self.engine.import_custom_text(text)
            changed = True
            show_import(name, result, on_drop_zone=False)
            term.clear()
            add_codes.clear()

        def save():
            nonlocal changed
            action, word = add_box_action(term.text(), file_note["text"])
            if action == "file":
                term.clear()
                use_file(word)
            elif action == "list":
                take_list(word, "输入的词")
            if action in ("file", "list", "keep"):
                if file_note["kind"] == "ok":
                    dialog.accept()
                else:
                    paint_feedback(file_note["text"], file_note["kind"])
                return
            if action == "empty":
                paint_feedback("请输入要添加或修改的词语。", "warn")
                return
            try:
                self._save_word(word, add_codes.values())
            except ValueError as error:
                paint_feedback(str(error), "err")
                return
            changed = True
            dialog.accept()

        add_codes.problem.connect(lambda text: paint_feedback(text, "err"))
        add = button("保存并关闭", save)
        add.setProperty("primary", True)
        mark_action(add)
        add.setEnabled(False)
        add.setProperty("wordAction", True)
        add.setAutoDefault(False)
        buttons = QHBoxLayout()
        buttons.addWidget(feedback, 1)
        buttons.addWidget(add)
        add_form.addRow(buttons)
        term.candidates_changed.connect(self._preview_word_entry)
        term.list_pasted.connect(lambda text: take_list(text, "粘贴的词"))
        term.textChanged.connect(lookup)
        if initial:
            term.setText(initial)
        else:
            lookup("")
        term.setFocus()
        accepted = dialog.exec_() == QDialog.Accepted
        dialog.deleteLater()
        self.word_entry_preview = None
        self.render()
        if (accepted or changed) and self.code and not self.external_target:
            self.refresh(self.code)
        return accepted

    def import_word_list_file(self, path):
        parent = str(Path(path).expanduser().parent)
        if parent:
            self._word_list_dir = parent
        return self.engine.import_custom_text(read_word_list(path))

    def send_text(self):
        if self.editor.toPlainText():
            self.append_requested.emit(self.editor.toPlainText())

    def _english_changed(self, enabled):
        self.right_shift_tap = False
        self._temporary_english = False
        self._clear_english()
        if not self.external_target:
            self.refresh("")

    def _clear_english(self, *_):
        self.english_prefix.reset()
        if self.english_popup is not None:
            self.english_popup.hide()

    def _english_update(self, prefix):
        self.english_prefix.update(self.engine.english, prefix)
        words = self.english_prefix.words
        if not words:
            if self.english_popup is not None:
                self.english_popup.hide()
            return
        if self.english_popup is None:
            from utils.quick_input_hook import CandidateWindow
            self.english_popup = CandidateWindow(self._complete_english)
            self.destroyed.connect(self.english_popup.deleteLater)
        rect = self.editor.cursorRect()
        point = self.editor.viewport().mapToGlobal(rect.topLeft())
        origin = self.editor.screen().geometry().topLeft()
        scale = self.editor.devicePixelRatioF()
        x = origin.x() + round((point.x() - origin.x()) * scale)
        y = origin.y() + round((point.y() - origin.y()) * scale)
        self.english_popup.present("", words, 0,
                                   (x, y, x + 2, y + round(rect.height() * scale)),
                                   numbered=True)

    def _complete_english(self, index):
        choice = self.english_prefix.choice(index)
        cursor = self.editor.textCursor()
        prefix = self.english_prefix.text
        if (not choice or cursor.hasSelection() or cursor.position() < len(prefix)
                or self.editor.isReadOnly()):
            self._clear_english()
            return False
        cursor.setPosition(cursor.position() - len(prefix), cursor.KeepAnchor)
        if cursor.selectedText() != self.typed_text(prefix):
            self._clear_english()
            return False
        word, suffix = choice
        self._clear_english()
        self.editor.insertPlainText(self.typed_text(suffix))
        self.input_activity(len(suffix))
        self.engine.english.learn(word)
        return True

    def _english_key(self, event):
        key, char = event.key(), event.text()
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        if _english_letter(char):
            prefix = self.english_prefix.text + char
            self.editor.insertPlainText(self.typed_text(char))
            self.input_activity()
            self._english_update(prefix)
            return True
        if key == Qt.Key_Backspace and self.english_prefix.text:
            prefix = self.english_prefix.text[:-1]
            self.editor.textCursor().deletePreviousChar()
            self._english_update(prefix)
            return True
        if self.english_prefix.words and not event.modifiers():
            if key == Qt.Key_Space:
                self._temporary_english = False
                return self._complete_english(0)
            if key == Qt.Key_Escape:
                self._clear_english()
                return True
            if Qt.Key_1 <= key <= Qt.Key_9:
                return self._complete_english(key - Qt.Key_1)
        return False

    def soft_key(self, key, char, modifiers=Qt.NoModifier):
        self.editor.setFocus()
        event = QKeyEvent(QEvent.KeyPress, key, modifiers, char)
        event.from_soft_keyboard = True
        QApplication.sendEvent(self.editor, event)

    def show_roots(self, enabled):
        roots = dict(zip("qwertyuiopasdfghjklzxcvbnm",
                         "金人月白禾言立水火之工木大土王目日口田查纟又女子已山"))
        for char, key in self.keys.items():
            key.setText(char.upper() + (" " + roots[char] if enabled else ""))

    def update_width(self, full):
        self.keyboard._labels()

    def eventFilter(self, watched, event):
        # 名字上的过滤器在编辑区创建前就会收到样式事件。
        if not hasattr(self, "editor"):
            return False
        label_switch = getattr(self, "_switch_by_label", {}).get(watched)
        if (label_switch is not None and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)
                and event.button() == Qt.LeftButton):
            label_switch.click()
            return True
        if watched is getattr(self, "strip", None):
            if (event.type() == QEvent.Resize and event.size().width() != event.oldSize().width()
                    and hasattr(self, "previous_offsets")):
                self.offset = 0
                self.previous_offsets.clear()
                self.render()
            return False
        if watched is self.editor and hasattr(self, "keyboard"):
            if event.type() in (QEvent.FocusOut, QEvent.Hide):
                self.keyboard.clear_feedback()
                self._clear_english()
            elif event.type() == QEvent.FocusIn:
                self.keyboard._labels()
            elif event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and not getattr(event, "from_soft_keyboard", False):
                self.keyboard.reflect_key(event)
        if watched is self.editor and event.type() in (QEvent.FocusIn, QEvent.KeyPress):
            self.leave_external()
        if watched is self.editor and event.type() == QEvent.FocusOut and not self.external_target:
            self.right_shift_tap = False
            self._temporary_english = False
            self._clear_english()
            self.refresh("")
        if event.type() in (QEvent.FocusOut, QEvent.MouseButtonPress):
            self.phrase_tail = []
            if event.type() == QEvent.MouseButtonPress:
                self._temporary_english = False
                self._clear_english()
                self.right_shift_tap = False
                if self.code:
                    self.refresh("")
        if watched is not self.editor:
            return False
        if event.type() == QEvent.KeyRelease and event.key() == Qt.Key_Shift:
            if self.right_shift_tap and _right_shift(event) and not event.isAutoRepeat():
                self.english_mode.toggle()
            self.right_shift_tap = False
        if event.type() != QEvent.KeyPress:
            return False
        key, char = event.key(), event.text()
        if key == Qt.Key_Shift:
            if not event.isAutoRepeat():
                self.right_shift_tap = _right_shift(event) and not (
                    ctypes.windll.user32.GetKeyState(0xA0) & 0x8000)
            return False
        self.right_shift_tap = False
        if self.english_mode.isChecked() or self._temporary_english:
            if self._english_key(event):
                return True
            if _english_letter(char) and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
                return self.insert_full_width(char)
            self._temporary_english = False
            self._clear_english()
            if key == Qt.Key_Space:
                return False
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            if self.code and not event.matches(QKeySequence.Copy):
                self.refresh("")
            return False
        if key == Qt.Key_6 and event.modifiers() & Qt.ShiftModifier and char == "6":
            char = "^"
        # 不依据光标前的内容猜测语言。Shift 必须实际输入大写字母。
        if _shift_upper(event):
            if self.code:
                self.commit(self.code, learn=False)
            self._temporary_english = True
            if self.is_prediction:
                self.refresh("")
            return self._english_key(event)
        if key in (Qt.Key_Minus, Qt.Key_Equal, Qt.Key_Plus) and char != "_":
            if self.words and self.strip.isVisible() and self.visible_count:
                self.turn(-1 if key == Qt.Key_Minus else 1)
                return True
            if self.code:
                self.commit(self.code, learn=False)
            return False
        if (self.code or self.is_prediction) and key in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter):
            self.refresh("")
            return True
        if self.words and key == Qt.Key_Space:
            self.choose(0)
            return True
        if char and char in punctuation:
            if self.code:
                self.commit(self.words[self.offset] if self.words else self.typed_text(self.code), learn=bool(self.words))
            return self._insert_symbol(char)
        if char and char.isascii() and char.isalpha():
            self.input_activity()
            self.refresh(self.code + char.lower())
            return True
        if key == Qt.Key_Space and self.code:
            self.commit(self.typed_text(self.code), learn=False)
            return True
        if self.words and not event.modifiers() & Qt.ShiftModifier:
            if key in (Qt.Key_PageDown, Qt.Key_PageUp):
                self.turn(1 if key == Qt.Key_PageDown else -1)
                return True
            if char in tuple("123456789"):
                if int(char) <= self.shortcut_count:
                    self.choose(int(char) - 1)
                return True
            if key == Qt.Key_Space and self.prediction_selected:
                self.choose(0)
                return True
        if not self.code:
            return self.insert_full_width(char)
        if key == Qt.Key_Backspace:
            self.input_activity()
            self.refresh(self.code[:-1])
        elif char and char.isprintable():
            self.commit(self.words[self.offset] if self.words else self.typed_text(self.code), learn=False)
            return self.insert_full_width(char)
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            self.refresh("")
            return False
        else:
            return False
        return True

    def _insert_symbol(self, char):
        original = self.symbol_output(char)
        self.symbol_memory_context = self.symbol_context(char)
        self.input_activity(len(original))
        self.editor.insertPlainText(original)
        self.symbol_target = (char, original, self.editor.textCursor().position(),
                              self.editor.document().revision())
        self.update_similar()
        return True

    def insert_full_width(self, text):
        if text and text.isprintable():
            self.input_activity(len(text))
        converted = self.typed_text(text)
        if converted == text:
            return False
        self.editor.insertPlainText(converted)
        return True

