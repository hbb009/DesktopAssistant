"""System overview: key assignment editor. Only complete, valid key combinations are committed."""

from ctypes import wintypes

from PyQt5.QtCore import QAbstractNativeEventFilter, QEvent, QMimeData, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QDrag, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from styles.style_all import (
    content_primary_color,
    content_secondary_color,
    make_card,
    restyle_card_frame,
    theme,
)
from styles.tool_widgets import tool_icon
from utils import hotkey_map as keys


class ShortcutLink(QPushButton):
    """只负责导航，按键注册和保存统一交给热键设置。"""

    def __init__(self, action, label=None):
        super().__init__()
        self.action = action
        self.setObjectName("ShortcutLink")
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(26, 26)
        self.setIconSize(QSize(17, 17))
        self.setIcon(QIcon(tool_icon("keyboard", 17)))
        name = keys.ACTIONS[action][1] if action in keys.ACTIONS else "当前规则"
        self.setAccessibleName("修改快捷键 · " + name)
        self.setToolTip(self.accessibleName())
        self.setStyleSheet("""
            QPushButton#ShortcutLink {padding:0; margin:0; min-width:24px; max-width:24px;
                min-height:24px; max-height:24px; border-radius:6px;
                background:rgba(133,145,160,24); border:1px solid rgba(133,145,160,72);}
            QPushButton#ShortcutLink:hover:enabled {background:rgba(40,145,250,55);border-color:#3294ef;}
            QPushButton#ShortcutLink:pressed {background:rgba(40,145,250,95);}
        """)
        if label is not None:
            self.bind_label(label)
        self.clicked.connect(self.navigate)

    def bind_label(self, label, action=None):
        label.setCursor(Qt.PointingHandCursor)
        label.setProperty("shortcutAction", action)
        label.installEventFilter(self)
        if action:
            self.setToolTip("快捷键")
            self.setAccessibleName("快捷键")
            label.setToolTip("修改快捷键 · " + keys.ACTIONS[action][1])

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease) and event.button() == Qt.LeftButton:
            if event.type() == QEvent.MouseButtonRelease and obj.rect().contains(event.pos()):
                if self.isEnabled():
                    self.navigate(obj.property("shortcutAction"))
            return True
        return super().eventFilter(obj, event)

    def navigate(self, action=None):
        if not action:
            action = self.action() if callable(self.action) else self.action
        go = getattr(self.window(), "edit_shortcut", None)
        if action and go:
            target = next((k for k in keys.slots(action) if keys.chords.get(k) or keys.current.get(k)), action)
            go(action if action.startswith("rule:") else target)


def button(text, slot):
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda checked=False: slot())
    return b


def heading(row, text, icon):
    glyph = QLabel()
    glyph.setPixmap(tool_icon(icon, 18))
    row.addWidget(glyph)
    title = QLabel(text)
    title.setObjectName("HotTitle")
    row.addWidget(title)
    row.addStretch()


def scroll(box):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    area.setMinimumWidth(0)
    area.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
    host = QWidget()
    host.setObjectName("HotList")
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 3, 0)
    layout.setSpacing(4)
    layout.setAlignment(Qt.AlignTop)
    area.setWidget(host)
    area.viewport().setAutoFillBackground(False)
    host.setAutoFillBackground(False)
    box.addWidget(area, 1)
    return area, layout


class CaptureFilter(QAbstractNativeEventFilter):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog

    def nativeEventFilter(self, kind, message):
        if kind in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x312:
                self.dialog.read(msg.lParam & 15, (msg.lParam >> 16) & 65535)
                return True, 0
        return False, 0


class Capture(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("录入组合键")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        self.hint = QLabel("请按下组合键，例如 Ctrl + Alt + A")
        layout.addWidget(self.hint)
        self.ok = button("添加", self.accept)
        self.ok.setEnabled(False)
        layout.addWidget(self.ok)
        layout.addWidget(button("取消", self.reject))
        self.filter = CaptureFilter(self)
        self.key = ""

    def record(self):
        app = QApplication.instance()
        app.installNativeEventFilter(self.filter)
        try:
            return self.key if self.exec_() else ""
        finally:
            app.removeNativeEventFilter(self.filter)
            self.deleteLater()

    def read(self, mods, vk):
        try:
            if not mods:
                raise ValueError("请同时按住 Ctrl、Alt、Shift 或 Win")
            self.key = keys.compose(mods, vk)
            self.hint.setText(self.key.replace("+", "  +  "))
        except ValueError as error:
            self.key = ""
            self.hint.setText(str(error))
        self.ok.setEnabled(bool(self.key))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.reject()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.key:
            self.accept()
        elif not e.isAutoRepeat() and e.key() not in (
            Qt.Key_Alt,
            Qt.Key_Shift,
            Qt.Key_Control,
            Qt.Key_Meta,
        ):
            mods = sum(
                v
                for k, v in (
                    (Qt.ControlModifier, 2),
                    (Qt.AltModifier, 1),
                    (Qt.ShiftModifier, 4),
                    (Qt.MetaModifier, 8),
                )
                if e.modifiers() & k
            )
            self.read(mods, e.nativeVirtualKey())


class HotCheck(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        y = (self.height() - 14) // 2
        color = QColor("#1684ea" if self.isChecked() else "#9098a6")
        painter.setPen(color)
        painter.setBrush(color if self.isChecked() else QColor("#33363b" if theme.is_dark else "#fafafa"))
        painter.drawRoundedRect(1, y, 13, 13, 3, 3)
        if self.isChecked():
            from PyQt5.QtGui import QPen

            painter.setPen(QPen(Qt.white, 1.7))
            painter.drawLine(4, y + 7, 7, y + 10)
            painter.drawLine(7, y + 10, 12, y + 4)


class KeyButton(QPushButton):
    def __init__(self, editor, code, caption, slot=False):
        super().__init__(caption)
        self.editor, self.code, self.slot = editor, code, slot
        self.setObjectName("Slot" if slot else "Key")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(27 if slot else 29)
        self.setMinimumWidth(0)
        if slot:
            self.setFocusPolicy(Qt.NoFocus)
        self.setAcceptDrops(slot)
        self.setContextMenuPolicy(Qt.PreventContextMenu)
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        self.origin = None
        self.clicked.connect(lambda: editor.choose(self))

    def state(self, flag, value):
        if self.property(flag) != value:
            self.setProperty(flag, value)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.origin = e.pos()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self.origin = None
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        if (
            self.origin is None
            or not e.buttons() & Qt.LeftButton
            or (e.pos() - self.origin).manhattanLength() < QApplication.startDragDistance()
        ):
            return super().mouseMoveEvent(e)
        self.origin = None
        self.setDown(False)
        key = self.editor.value(self)
        if not key:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData("application/x-assistant-key", key.encode())
        drag.setMimeData(mime)
        pix = QPixmap(max(58, self.fontMetrics().horizontalAdvance(key) + 24), 30)
        pix.fill(QColor("#217bc9"))
        painter = QPainter(pix)
        painter.setPen(Qt.white)
        painter.drawText(pix.rect(), Qt.AlignCenter, key)
        painter.end()
        drag.setPixmap(pix)
        drag.setHotSpot(pix.rect().center())
        drag.exec_(Qt.CopyAction)
        drag.deleteLater()

    def valid_drop(self, e):
        return (
            isinstance(e.source(), KeyButton)
            and e.source().editor is self.editor
            and e.mimeData().hasFormat("application/x-assistant-key")
        )

    def dragEnterEvent(self, e):
        if self.valid_drop(e):
            self.state("over", True)
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.state("over", False)

    def dropEvent(self, e):
        self.state("over", False)
        if self.valid_drop(e):
            self.editor.assign(
                self.code, bytes(e.mimeData().data("application/x-assistant-key")).decode(), e.source()
            )
            e.acceptProposedAction()


class ActionRow(QFrame):
    def __init__(self, editor, action):
        super().__init__()
        self.editor, self.action = editor, action
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.editor.select_action(self.action)
        else:
            super().mousePressEvent(event)


class HotkeySettings(QWidget):
    def __init__(self):
        super().__init__()
        self.host = None
        self.invalidate()
        self.board = []
        self.side = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.upper = make_card("HotFunctions")
        self.lower = QWidget()
        self.settings = make_card("HotControls")
        upper_row = QHBoxLayout()
        upper_row.setSpacing(8)
        for card, stretch in ((self.upper, 7), (self.settings, 3)):
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
            upper_row.addWidget(card, stretch)
        layout.addLayout(upper_row, 1)
        layout.addWidget(self.lower)
        top = QVBoxLayout(self.upper)
        top.setContentsMargins(12, 8, 10, 8)
        top.setSpacing(6)
        header = QHBoxLayout()
        heading(header, "功能", "options")
        self.unbound = HotCheck("未绑定")
        self.unbound.toggled.connect(self.refresh)
        header.insertWidget(2, self.unbound)
        header.insertSpacing(2, 8)
        self.capture_btn = button("录入组合键", self.capture)
        self.capture_btn.setEnabled(False)
        self.capture_btn.setObjectName("CaptureKey")
        self.capture_btn.setFixedWidth(112)
        header.addWidget(self.capture_btn)
        top.addLayout(header)
        self.area, self.box = scroll(top)
        self.box.setSpacing(3)
        keyboard = QVBoxLayout(self.lower)
        keyboard.setContentsMargins(0, 0, 0, 0)
        keyboard.setSpacing(5)
        self.build_board(keyboard)
        tools = QVBoxLayout(self.settings)
        tools.setContentsMargins(12, 10, 12, 12)
        tools.setSpacing(8)
        heading_row = QHBoxLayout()
        heading(heading_row, "设置", "options")
        self.undo = button("", self.back)
        self.undo.setFixedSize(32, 28)
        self.undo.setStyleSheet("padding:0;")
        self.undo.setAccessibleName("撤销")
        self.undo.setToolTip("撤销上一次设置")
        self.undo.setIconSize(QSize(22, 22))
        heading_row.addWidget(self.undo)
        tools.addLayout(heading_row)

        self.origin = None
        self.return_btn = button("", self.return_to_source)
        self.return_btn.setObjectName("ReturnToSource")
        self.return_btn.hide()
        tools.addWidget(self.return_btn)
        self.retry_btn = button("重试注册", self.retry)
        self.retry_btn.setToolTip("其他程序释放占用的快捷键后，重新尝试注册")
        self.retry_btn.hide()
        tools.addWidget(self.retry_btn)
        tools.addStretch()
        self.help_text = QLabel("选中功能后，单击已有键位清除该键。点击行末 × 清空整组。")
        self.help_text.setWordWrap(True)
        self.help_text.setObjectName("Preview")
        tools.addWidget(self.help_text)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setObjectName("KeyStatus")
        self.info.setMinimumHeight(34)
        tools.addWidget(self.info)
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setObjectName("Preview")
        self.preview.setMinimumHeight(40)
        tools.addWidget(self.preview)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        theme.changed.connect(self.restyle)
        self.restyle()

    def build_board(self, layout):
        rows = [
            [(f"F{i}", 10) for i in range(1, 13)],
            [(c, 10) for c in "·1234567890-="] + [("Back", 20)],
            [("Tab", 15)] + [(c, 10) for c in "QWERTYUIOP[]"] + [("\\", 15)],
            [("Caps", 18)] + [(c, 10) for c in "ASDFGHJKL;'"] + [("Enter", 22)],
            [("Shift", 23)] + [(c, 10) for c in "ZXCVBNM,./"] + [("Shift", 27)],
            [
                ("Ctrl", 13),
                ("Win", 12),
                ("Alt", 12),
                ("Space", 63),
                ("Alt", 13),
                ("Fn", 12),
                ("Menu", 12),
                ("Ctrl", 13),
            ],
        ]
        for n, row in enumerate(rows):
            line = QHBoxLayout()
            line.setSpacing(4)
            for j, (code, width) in enumerate(row):
                if n == 0 and j in (4, 8):
                    line.addSpacing(6)
                caption = {"Space": "空格", "Menu": "菜单", "·": chr(96)}.get(code, code)
                b = KeyButton(self, code, caption)
                if code in ("Fn", "Menu"):
                    b.setEnabled(False)
                    b.setToolTip("系统或硬件专用键")
                self.board.append(b)
                line.addWidget(b, width)
            layout.addLayout(line)

    def restyle(self, *_):
        for card in (self.upper, self.settings):
            restyle_card_frame(card)
        fg = content_primary_color()
        pix = QPixmap(44, 44)
        pix.setDevicePixelRatio(2)
        pix.fill(Qt.transparent)
        pen = QPainter(pix)
        pen.setRenderHint(QPainter.Antialiasing)
        pen.setPen(QPen(QColor(fg), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath()
        path.moveTo(8, 4)
        path.lineTo(3.5, 8.5)
        path.lineTo(8, 13)
        path.moveTo(4, 8.5)
        path.lineTo(14, 8.5)
        path.cubicTo(21, 8.5, 21, 18, 14, 18)
        path.lineTo(9, 18)
        pen.drawPath(path)
        pen.end()
        self.undo.setIcon(QIcon(pix))
        pix = QPixmap(36, 36)
        pix.setDevicePixelRatio(2)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(fg), 1.7, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(5, 5, 13, 13)
        painter.drawLine(13, 5, 5, 13)
        painter.end()
        self.clear_icon = QIcon(pix)
        for btn in self.clear_buttons.values():
            btn.setIcon(self.clear_icon)
        active_bg = "#164c7c" if theme.is_dark else "#c5e4ff"
        active_edge = "#45aeff" if theme.is_dark else "#1376d2"
        muted = content_secondary_color()
        cap = "#47494e" if theme.is_dark else "#edeff3"
        edge = "#595b61" if theme.is_dark else "#ced1d7"
        dim = "#989da6" if theme.is_dark else "#777c85"
        self.setStyleSheet(f"""
            QLabel,QCheckBox {{background:transparent;color:{fg};border:none;font-size:13px;}}
            QCheckBox::indicator {{width:16px;height:16px;background:transparent;border:none;}}
            QLabel#HotTitle {{font-weight:600;font-size:14px;}}
            QLabel#Preview {{color:{muted};font-size:12px;}}
            QLabel#PageCaption {{font-weight:600;color:{fg};}}
            QFrame#PageLine {{background:rgba(140,145,156,85);border:none;}}
            QFrame#Row:hover {{background:rgba(145,150,160,36);}}
            QScrollArea,QWidget#HotList {{background:transparent;border:none;}}
            QFrame#Row {{background:rgba(145,150,160,14);border-radius:6px;border:1px solid transparent;}}
            QFrame#Row[active=true],QFrame#Row[active=true]:hover {{background:{active_bg};border:1px solid {active_edge};}}
            QFrame#Row[active=true] QLabel {{font-weight:700;}}
            QPushButton#ClearBinding {{padding:0;min-height:0;border-radius:5px;}}
            QPushButton#ClearBinding:hover:enabled {{background:rgba(245,85,65,100);border:1px solid #eb674e;}}
            QPushButton#CaptureKey:enabled {{background:#147adb;color:white;border:1px solid #2785eb;}}
            QPushButton {{font-size:13px;color:{fg};background:rgba(135,145,155,26);border:1px solid rgba(135,145,155,95);padding:0 8px;min-height:25px;border-radius:6px;}}
            QPushButton#Slot {{padding:0 2px;font-size:12px;}}
            QPushButton#Slot[empty=true] {{color:{dim};background:transparent;border:1px dashed rgba(145,150,160,100);}}
            QPushButton#Key {{padding:0;font-size:12px;border-radius:5px;background:{cap};border:1px solid {edge};}}
            QPushButton#Key[used=true] {{border:1px solid #2b9da9;}}
            QPushButton:hover,QPushButton#Key:hover,QPushButton#Slot:hover {{background:rgba(80,146,215,80);}}
            QPushButton#Key[active=true],QPushButton#Slot[active=true],QPushButton#Slot[over=true] {{background:#107adc;color:white;border:1px solid #429ffa;}}
            QPushButton#Slot[failed=true] {{color:#ef6868;border:1px solid #ed6868;}}
            QPushButton:pressed {{background:rgba(50,125,225,95);}}
            QPushButton:disabled,QPushButton#Key:disabled {{color:{dim};background:rgba(120,125,135,14);}}
        """)

    def invalidate(self):
        self.base = None
        self.history = []
        self.selected = ""
        self.groups = {}
        self.rows = {}
        self.buttons = {}
        self.clear_buttons = {}
        self.switches = {}
        self.target = self.pending = self.focus_key = ""

    def showEvent(self, e):
        super().showEvent(e)
        if self.host and hasattr(self.host, "hotkey_manager"):
            self.manager = self.host.hotkey_manager
            self.manager.prepare()
            self.manager.native.sync()
            if self.base is None or self.base != (
                self.manager.snapshot(),
                self.host.is_silent_copy_enabled(),
            ):
                self.reload()
            else:
                self.check()
            if self.layout_order != self.page_order():
                self.reload()
            for page, (_, label, icon, _) in self.groups.items():
                caption, pix = self.page_info(page)
                label.setText(caption)
                icon.setPixmap(pix)
            self.refresh()
            self.timer.start(1200)

    def hideEvent(self, e):
        self.timer.stop()
        if self.base is not None:
            self.cancel()
        super().hideEvent(e)

    def snapshot(self):
        return self.data.copy(), self.on

    def page_info(self, page):
        btn = self.host._btn_for_key(page)
        if btn is not None and isinstance(btn.text(), str):
            return btn.text().strip(), btn.icon().pixmap(16, 16)
        return page, tool_icon("keyboard", 16)

    def add_page(self, page):
        bar = QWidget()
        bar.setAttribute(Qt.WA_TransparentForMouseEvents)
        bar.setFocusPolicy(Qt.NoFocus)
        bar.setFixedHeight(26)
        line = QHBoxLayout(bar)
        line.setContentsMargins(4, 2, 4, 2)
        name, pix = self.page_info(page)
        icon = QLabel()
        icon.setPixmap(pix)
        line.addWidget(icon)
        label = QLabel(name)
        label.setObjectName("PageCaption")
        label.setTextInteractionFlags(Qt.NoTextInteraction)
        line.addWidget(label)
        divider = QFrame()
        divider.setObjectName("PageLine")
        divider.setFixedHeight(1)
        line.addWidget(divider, 1)
        self.groups[page] = (bar, label, icon, [])
        self.box.addWidget(bar)

    def clear_origin(self):
        self.origin = None
        self.return_btn.hide()

    def return_to_source(self):
        if self.origin:
            self.host.return_from_shortcuts(self.origin)

    def focus_action(self, action, origin, title):
        self.origin = origin
        self.return_btn.setText("←  返回" + title)
        self.return_btn.show()
        self.unbound.setChecked(False)
        self.cancel()
        if action not in self.rows:
            self.reload()
        if action not in self.rows:
            self.info.setText("找不到对应功能，请检查该规则是否仍然存在")
            return
        self.select_action(action)

        def reveal():
            if self.selected == action and action in self.rows and self.isVisible():
                self.box.activate()
                group = self.groups.get(origin)
                if group and action in group[3]:
                    self.area.ensureWidgetVisible(group[0], 0, 0)
                self.area.ensureWidgetVisible(self.rows[action][0], 0, 16)
        QTimer.singleShot(0, reveal)

    def page_order(self):
        order = getattr(self.host, "_side_order", [])
        return list(order) if isinstance(order, (list, tuple)) else []

    def reload(self):
        self.invalidate()
        self.data = self.manager.snapshot().copy()
        self.on = self.host.is_silent_copy_enabled()
        self.status = self.manager.status()
        self.base = self.snapshot()
        while self.box.count():
            item = self.box.takeAt(0).widget()
            item.hide()
            item.deleteLater()
        names = {
            a: name
            for a, (_, name, _, page) in keys.ACTIONS.items()
            if a != "silent" and (not page or self.host._page_enabled(page))
        }
        names.update({a: r["name"] for a, r in self.manager.rules().items()})
        self.layout_order = self.page_order()
        # Keep independently saved shortcuts from the previous layout accessible.
        for a, name in list(names.items()):
            for i, alias in enumerate(keys.slots(a)[1:], 2):
                if self.data.get(alias):
                    names[alias] = f"{name} · {i}"
        pages = {}
        for a, name in names.items():
            base = keys.owner(a)
            page = (
                "custom_keys"
                if base.startswith("rule:")
                else {"record": "download"}.get(base, keys.ACTIONS[base][3])
            )
            pages[a] = page

        def rank(a):
            page = pages[a]
            return (
                self.layout_order.index(page)
                if page in self.layout_order
                else len(self.layout_order) + list(dict.fromkeys(pages.values())).index(page)
            )

        for a in sorted(names, key=rank):
            name = names[a]
            page = pages[a]
            if page not in self.groups:
                self.add_page(page)
            self.groups[page][3].append(a)
            row = ActionRow(self, a)
            row.setObjectName("Row")
            row.setFixedHeight(36)
            row.setContextMenuPolicy(Qt.PreventContextMenu)
            line = QHBoxLayout(row)
            line.setContentsMargins(4, 3, 4, 3)
            line.setSpacing(6)
            label_line = QHBoxLayout()
            label_line.setContentsMargins(4, 0, 0, 0)
            line.addLayout(label_line, 22)
            title = QLabel(name)
            title.setTextFormat(Qt.PlainText)
            title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            title.setToolTip(name)
            title.setAttribute(Qt.WA_TransparentForMouseEvents)
            label_line.addWidget(title, 1)
            self.add_switch(label_line, a, name)
            self.rows[a] = (row, title)
            for i, slot in enumerate(self.cells(a)):
                b = KeyButton(self, slot, "", True)
                b.setAccessibleName(f"{name} 快捷键 {i + 1}")
                self.buttons[slot] = b
                line.addWidget(b, 9)
            clear = button("", lambda action=a: self.clear_binding(action))
            clear.setObjectName("ClearBinding")
            clear.setFixedSize(27, 27)
            clear.setIcon(self.clear_icon)
            clear.setIconSize(QSize(18, 18))
            clear.setAccessibleName("清空" + name + "的快捷键")
            clear.setToolTip("清空此功能的三个键位")
            clear.setContextMenuPolicy(Qt.PreventContextMenu)
            self.clear_buttons[a] = clear
            line.addWidget(clear)
            self.box.addWidget(row)
        self.refresh()

    def switch_source(self, action):
        if keys.owner(action) == "quick":
            return getattr(self.host, "led_quick", None)
        if keys.owner(action) == "shot":
            return getattr(self.host, "led_shot", None)
        return None

    def add_switch(self, line, action, name):
        from ui_main import SideToggleSwitch

        a = keys.owner(action)
        source = self.switch_source(a)
        if not isinstance(source, QAbstractButton) and not a.startswith("rule:"):
            return
        sw = SideToggleSwitch(on_color={"quick": "#478af5", "shot": "#06b6d4"}.get(a, "#22b86a"))
        sw.setAccessibleName(name + "开关")
        sw.setContextMenuPolicy(Qt.PreventContextMenu)
        tip = {
            "quick": "启用急速输入法，停留在当前页",
            "shot": "启用截图快捷键监听",
        }
        sw.setToolTip(tip.get(a, "启用这条自定义规则"))
        self.switches[action] = sw
        line.addWidget(sw)
        sw.clicked.connect(lambda checked, slot=action: self.switch_changed(slot, checked))
        if isinstance(source, QAbstractButton):
            source.toggled.connect(sw.setChecked)
            if hasattr(source, "indicatorChanged"):
                source.indicatorChanged.connect(sw.setChecked)

    def sync_switches(self):
        rules = self.manager.rules()
        for slot, sw in self.switches.items():
            a = keys.owner(slot)
            enabled = True
            if a.startswith("rule:"):
                checked = bool(rules.get(a, {}).get("enabled"))
                enabled = bool(getattr(self.host.page_custom_keys, "_enabled", False))
            else:
                source = self.switch_source(a)
                checked = source.isChecked()
                enabled = source.isEnabled() and not getattr(source, "isFrozen", lambda: False)()
            sw.setEnabled(enabled)
            if sw.isChecked() != checked:
                sw.setChecked(checked)

    def switch_changed(self, slot, checked):
        a = keys.owner(slot)
        if a.startswith("rule:"):
            page = self.host.page_custom_keys
            rule = self.manager.rules().get(a)
            if rule is not None and page._enabled:
                if page._current() is rule:
                    page.rule_on.setChecked(checked)
                else:
                    rule["enabled"] = checked
                    page._retitle(rule)
                    page._touch()
                    page._rebind()
        else:
            source = self.switch_source(a)
            if (
                source.isEnabled()
                and not getattr(source, "isFrozen", lambda: False)()
                and source.isChecked() != checked
            ):
                if a == "quick":
                    system = getattr(self.host, "_quick_system", None)
                    if system is not None:
                        system.toggle()
                else:
                    source.click()
        self.status = self.manager.status()
        self.refresh()

    def check(self):
        if self.base is None:
            self.reload()
            return
        self.sync_switches()
        status = self.manager.status()
        for a, r in self.manager.rules().items():
            if a in self.rows:
                self.rows[a][1].setToolTip(r["name"])
        if status != self.status or any(
            not self.rows[k][1].text().startswith(r["name"])
            for k, r in self.manager.rules().items()
            if k in self.rows
        ):
            self.status = status
            self.refresh()

    @staticmethod
    def cells(a):
        return (a, a + "@2", a + "@3")

    @staticmethod
    def position(slot):
        if slot.endswith(("@2", "@3")):
            return slot[:-2], int(slot[-1]) - 1
        return slot, 0

    def parts(self, action):
        key = self.data.get(action, "")
        return key.split("+") if key else []

    def owner(self, key):
        return next((a for a, v in self.data.items() if key and v == key), "")

    def value(self, b):
        if b.slot:
            a, i = self.position(b.code)
            parts = self.parts(a)
            return parts[i] if i < len(parts) else ""
        if b.code in keys.MOD:
            return b.code
        return keys.ordered([*filter(None, self.pending.split("+")), b.code])

    def refresh(self, *_):
        if self.base is None:
            return
        self.sync_switches()
        self.undo.setEnabled(bool(self.history) or self.base != self.snapshot())
        dirty = self.base != self.snapshot()
        failed = visible = 0
        invalid = ""
        selection = self.selected
        for a, (row, title) in self.rows.items():
            value = self.data[a]
            parts = self.parts(a)
            show = (
                not self.unbound.isChecked()
                or not parts
                or (a == selection and self.data[a] != self.base[0][a])
            )
            row.setVisible(show)
            visible += show
            selected = selection == a if selection else bool(self.pending and value == self.pending)
            self.clear_buttons[a].setEnabled(bool(value))
            if row.property("active") != selected:
                row.setProperty("active", selected)
                row.style().unpolish(row)
                row.style().polish(row)
            bad = bool(value and self.status.get(a) is False and value == self.base[0].get(a))
            try:
                keys.validate(value)
            except (KeyError, ValueError) as error:
                invalid = str(error) + "（未保存）"
                # Incomplete combinations are editable drafts, not registration failures.
            if value and list(self.data.values()).count(value) > 1:
                invalid = value + " 已重复分配"
                bad = True
            failed += bad
            title.setText(title.toolTip())
            for i, s in enumerate(self.cells(a)):
                b = self.buttons[s]
                token = parts[i] if i < len(parts) else ""
                b.setText(token or "＋")
                b.setToolTip(("单击清除此键" if selected else value) if token else "点击或拖入一个键")
                b.state("empty", not token)
                b.state("failed", bad and bool(token))
                b.state("active", s == self.target or bool(self.pending and self.pending == value and token))
        for bar, label, icon, items in self.groups.values():
            bar.setVisible(any(not self.rows[a][0].isHidden() for a in items))
        if selection and (selection not in self.rows or self.rows[selection][0].isHidden()):
            if dirty and invalid:
                self.cancel()
                return
            self.selected = self.target = self.focus_key = selection = ""
        self.capture_btn.setEnabled(bool(selection))
        self.retry_btn.setVisible(
            any(
                self.data.get(k) and v is False and self.base[0].get(k) == self.data[k]
                for k, v in self.status.items()
            )
        )
        active = self.pending or self.focus_key
        tokens = active.split("+") if active else []
        bits = sum(v for k, v in keys.MOD.items() if k in tokens)
        for b in self.board:
            code = b.code
            if code in keys.MOD:
                b.state(
                    "active",
                    code in tokens
                    and self.side.get(code, next(x for x in self.board if x.code == code)) is b,
                )
                continue
            if code not in keys.VK:
                continue
            b.state("active", code in tokens)
            try:
                key = keys.compose(bits, keys.VK[code])
            except ValueError:
                key = ""
            a = self.owner(key)
            b.state("used", bool(a))
            b.setToolTip(self.rows[a][1].text() if a in self.rows else key or code)
        hint = "单击或拖入按键，单键可用 F1–F12"
        if selection in self.rows:
            hint = (
                self.rows[selection][1].text()[:12]
                + "  ·  "
                + (self.data[selection].replace("+", " + ") or "请选择按键")
            )
        if self.pending:
            hint = self.pending.replace("+", " + ") + "  →  点击上方键位"
        self.preview.setText(hint)
        self.invalid = invalid
        self.info.setText(
            invalid
            or (
                "没有匹配的功能"
                if not visible
                else f"{failed} 个注册冲突"
                if failed
                else "正在保存"
                if dirty
                else "快捷键自动保存"
            )
        )

    def cancel(self):
        if self.base is not None:
            self.data, self.on = self.base[0].copy(), self.base[1]
        self.selected = self.pending = self.target = self.focus_key = ""
        self.refresh()

    def select_action(self, a):
        if self.selected != a and self.snapshot() != self.base:
            self.data, self.on = self.base[0].copy(), self.base[1]
        self.selected = a
        self.target = ""
        self.focus_key = self.data[a]
        if self.pending:
            self.assign(a, self.pending, whole=True)
        else:
            self.refresh()

    def choose(self, b):
        if b.slot:
            a = self.position(b.code)[0]
            if a != self.selected and self.snapshot() != self.base:
                self.data, self.on = self.base[0].copy(), self.base[1]
            clear_one = a == self.selected and self.value(b) and not self.pending
            self.selected = a
            if clear_one:
                parts = self.parts(a)
                parts.pop(self.position(b.code)[1])
                remaining = keys.ordered(parts)
                # Release the old binding even if the remaining keys need another key.
                try:
                    keys.validate(remaining)
                except (ValueError, KeyError):
                    if self.base[0][a]:
                        self.clear_binding(a)
                        if self.base[0][a]:
                            return
                self.target = self.cells(a)[len(parts)] if parts else ""
                self.data[a] = self.focus_key = remaining
                self.commit()
            elif self.pending:
                self.assign(b.code, self.pending)
            elif self.target == b.code:
                self.cancel()
            else:
                self.target = b.code
                self.focus_key = self.data[self.position(b.code)[0]]
                self.refresh()
            return
        if b.code in keys.MOD:
            self.side[b.code] = b
        if self.target:
            self.assign(self.target, b.code)
            return
        # A selected row owns the whole shortcut. An explicit cell takes priority above.
        if self.selected:
            self.assign(self.selected, b.code, whole=True)
            return
        parts = list(filter(None, self.pending.split("+")))
        if b.code in parts:
            parts.remove(b.code)
        elif len(parts) < 3:
            parts.append(b.code)
        else:
            parts = [b.code]
        self.pending = keys.ordered(parts)
        self.focus_key = ""
        self.refresh()
        action = self.owner(self.pending)
        if action in self.rows:
            self.area.ensureWidgetVisible(self.rows[action][0], 0, 6)

    def assign(self, slot, key, source=None, *, whole=False):
        if slot not in self.buttons or not key:
            return
        a, i = self.position(slot)
        if whole and key in keys.VK and not 112 <= keys.VK[key] <= 123:
            self.pending = ""
            self.refresh()
            self.info.setText("单键仅支持 F1–F12。请先点 Ctrl 或 Alt，再点 " + key)
            return
        if self.selected != a and self.snapshot() != self.base:
            self.data, self.on = self.base[0].copy(), self.base[1]
        self.selected = a
        parts = self.parts(a)
        added = key.split("+")
        if any(t not in keys.MOD and t not in keys.VK for t in added):
            return
        if source and source.slot and self.position(source.code)[0] == a:
            return
        if whole or len(added) > 1:
            parts = added
        elif key in parts:
            self.info.setText("该键已在本组中")
            return
        elif i < len(parts):
            parts[i] = key
        else:
            parts.append(key)
        if len(parts) > 3:
            self.info.setText("每组最多三个键")
            return
        new = keys.ordered(parts)
        used = self.owner(new)
        if used and used not in self.rows:
            self.info.setText(new + " 已被其他功能占用")
            return
        if used and used != a:
            name = self.rows[used][1].text()
            old = self.base[0][a]
            prompt = (f"{new} 已绑定「{name}」。要与当前功能的 {old} 互换吗？"
                      if old else f"将 {new} 从「{name}」移到当前功能？")
            if QMessageBox.question(self, "互换快捷键" if old else "移动快捷键",
                                    prompt, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.pending = ""
                self.refresh()
                return
            self.data[used] = self.base[0][a]
        self.data[a] = new
        self.pending = ""
        self.focus_key = new
        self.target = ""
        if len(parts) < 3 and (
            all(t in keys.MOD for t in parts)
            or not any(t in keys.MOD or t.startswith("F") and len(t) > 1 for t in parts)
        ):
            self.target = self.cells(a)[len(parts)]
        self.commit()

    def clear_binding(self, action):
        if not self.data.get(action):
            return
        self.cancel()
        self.selected = action
        self.data[action] = ""
        self.commit()

    def capture(self):
        if not self.selected:
            return
        key = Capture(self).record()
        if not key:
            return
        if len(key.split("+")) > 3:
            self.info.setText("每组最多三个键")
            return
        self.assign(self.selected, key, whole=True)

    def back(self):
        if self.base != self.snapshot():
            self.cancel()
        elif self.history:
            self.cancel()
            self.data, self.on = self.history[-1][0].copy(), self.history[-1][1]
            self.commit(undo=True)

    def retry(self):
        self.manager.rebind()
        self.status = self.manager.status()
        self.refresh()

    def commit(self, undo=False):
        self.refresh()
        if self.invalid or self.base == self.snapshot():
            return
        if self.manager.snapshot() != self.base[0] or self.host.is_silent_copy_enabled() != self.base[1]:
            self.reload()
            self.info.setText("其他页面已更改绑定，已重新载入")
            return
        try:
            self.manager.apply(self.data, self.on)
        except (ValueError, RuntimeError) as error:
            self.status = self.manager.status()
            self.cancel()
            self.info.setText(str(error))
            return
        if undo:
            self.history.pop()
        else:
            self.history = self.history[-19:] + [self.base]
        self.base = self.snapshot()
        self.status = self.manager.status()
        self.refresh()
        self.info.setText("已撤销并保存" if undo else "已自动保存")
