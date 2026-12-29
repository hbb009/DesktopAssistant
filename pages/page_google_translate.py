"""Google 免费网页翻译，编辑和选择范围均使用 Qt 文档坐标。"""
from styles.action_buttons import mark_action
from collections import deque
from pathlib import Path
from time import monotonic
from urllib.parse import urlencode

from PyQt5.QtCore import QIODevice, QSaveFile, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QKeySequence, QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from styles.style_all import (
    PAGE_COLUMN_GAP, apply_medium_button, apply_primary_button,
    install_card_title, make_card, make_glyph_icon, theme, tk,
)
from utils.app_paths import records_file
from utils.translate_opus import make_translate_worker
from utils.translation_services import SERVICES


class _TranslationEditor(QPlainTextEdit):
    """按钮、快捷键和菜单共用五步历史，连续键入合并为一步。"""

    def __init__(self):
        super().__init__()
        self.setUndoRedoEnabled(False)
        self._past = deque(maxlen=5)
        self._future = deque(maxlen=5)
        self._text = ""
        self._restoring = False
        self._typing = False
        self._merge_until = 0
        self._next_pos = -1
        self.document().contentsChange.connect(self._record)

    def _record(self, pos, removed, added):
        if self._restoring:
            return
        text = self.toPlainText()
        if self._text == text:
            return
        now = monotonic()
        if not (self._typing and not removed and pos == self._next_pos and now < self._merge_until):
            self._past.append((self._text, pos + removed))
        self._text = text
        self._next_pos = pos + added
        self._merge_until = now + 1 if self._typing else 0
        self._future.clear()
        self._notify()

    def _notify(self):
        self.undoAvailable.emit(bool(self._past))
        self.redoAvailable.emit(bool(self._future))

    def setPlainText(self, text):
        self._restoring = True
        try:
            super().setPlainText(text)
        finally:
            self._restoring = False
        self._text = self.toPlainText()
        self._past.clear()
        self._future.clear()
        self._merge_until = 0
        self._notify()

    def _restore(self, source, destination):
        if not source:
            return
        cursor = self.textCursor()
        destination.append((self._text, cursor.position()))
        self._text, pos = source.pop()
        self._merge_until = 0
        self._restoring = True
        try:
            cursor.select(QTextCursor.Document)
            cursor.insertText(self._text)
            cursor.setPosition(min(pos, self.document().characterCount() - 1))
            self.setTextCursor(cursor)
        finally:
            self._restoring = False
        self._notify()

    def undo(self):
        self._restore(self._past, self._future)

    def redo(self):
        self._restore(self._future, self._past)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Undo):
            self.undo()
            return
        if event.matches(QKeySequence.Redo) or (
                event.key() == Qt.Key_Z and event.modifiers() == (Qt.ControlModifier | Qt.ShiftModifier)):
            self.redo()
            return
        self._typing = bool(event.text() and event.text().isprintable()
                            and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
        try:
            super().keyPressEvent(event)
        finally:
            self._typing = False

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        for action in menu.actions():
            if action.objectName() in ("edit-undo", "edit-redo"):
                menu.removeAction(action)
        first = menu.actions()[0]
        for title, slot, stack in (("撤销", self.undo, self._past), ("重做", self.redo, self._future)):
            action = menu.addAction(title, slot)
            action.setEnabled(bool(stack))
            menu.insertAction(first, action)
        menu.exec_(event.globalPos())
        menu.deleteLater()


class PageGoogleTranslate(QWidget):
    append_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._ticket = 0
        self._fallback = None
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(PAGE_COLUMN_GAP)
        left = make_card("GoogleTranslateText")
        right = make_card("GoogleTranslateActions")
        root.addWidget(left, 1)
        root.addWidget(right)
        right.setFixedWidth(168)
        body = QVBoxLayout(left)
        tools = QVBoxLayout(right)
        for layout in (body, tools):
            layout.setContentsMargins(12, 10, 12, 12)
            layout.setSpacing(8)
        install_card_title(left, body, "翻译区")
        install_card_title(right, tools, "翻译操作")
        self.editor = _TranslationEditor()
        self.editor.setFrameShape(QFrame.NoFrame)
        self.editor.setStyleSheet("QPlainTextEdit, QPlainTextEdit:focus { border: none; background: transparent; padding: 0; }")
        self.editor.setAccessibleName("翻译区")
        self.editor.setPlaceholderText("在这里输入或粘贴文字。\n选中一部分可单独翻译，未选中时翻译全文。")
        self.editor.setMinimumSize(0, 0)
        self.editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.editor.setTabChangesFocus(True)
        body.addWidget(self.editor, 1)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setFixedHeight(46)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        footer = QHBoxLayout()
        body.addLayout(footer)
        footer.addWidget(self.status, 1)
        self.scope = QLabel()
        self.scope.setAlignment(Qt.AlignCenter)
        self.scope.setFixedHeight(26)
        tools.addWidget(self.scope)

        def button(title, slot, primary=False, where=None):
            btn = QPushButton(title)
            (apply_primary_button if primary else apply_medium_button)(btn)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setMinimumWidth(0)
            if primary:
                btn.setStyleSheet("QPushButton { min-height:34px; max-height:34px; padding:0 6px; font-size:14px; }")
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            (where if where is not None else tools).addWidget(btn)
            btn.clicked.connect(slot)
            return btn

        self.btn_tr_zh = button("译为中文", lambda: self._start("en-zh"), True)
        self.btn_tr_en = button("译为英文", lambda: self._start("zh-en"), True)
        mark_action(self.btn_tr_zh)
        mark_action(self.btn_tr_en)
        self.cancel = button("取消翻译", self._cancel)
        self.cancel.hide()
        self.open_web = button("打开网页版", self._open_web)
        self.open_web.setToolTip("在默认浏览器中打开 Google 翻译，短文本会随网址带入，可能保留在浏览记录中。")
        self.open_web.hide()
        tools.addSpacing(6)
        self.paste = button("粘贴", self._paste)
        QApplication.clipboard().dataChanged.connect(self._sync_paste)
        self._sync_paste()
        self.copy = button("复制全文", self._copy)
        self.wrap = QCheckBox("自动换行")
        self.wrap.setChecked(True)
        self.wrap.toggled.connect(self._set_wrap)
        footer.addWidget(self.wrap)
        self.undo = button("", self.editor.undo, where=footer)
        self.redo = button("", self.editor.redo, where=footer)
        for btn, name in ((self.undo, "撤销"), (self.redo, "重做")):
            btn.setAccessibleName(name)
            btn.setToolTip(name + "（最多 5 步）")
            btn.setFixedWidth(32)
            btn.setStyleSheet("QPushButton { min-width:30px; max-width:30px; padding:0; }")
        self.clear = button("清空", self._clear)
        tools.addStretch()
        self.send = button("追加到文本编辑", lambda: self.append_requested.emit(self._source()))
        self.send.setToolTip("追加选区或全文，保留文本编辑中已有的内容。")
        self.editor.undoAvailable.connect(self.undo.setEnabled)
        self.editor.redoAvailable.connect(self.redo.setEnabled)
        self.undo.setEnabled(False)
        self.redo.setEnabled(False)
        self.editor.textChanged.connect(self._edited)
        self.editor.selectionChanged.connect(self._edited)
        self._error = False
        theme.changed.connect(self._colors)
        self._draft = Path(records_file("google_translate_draft.txt"))
        self._service_path = self._draft.with_name("google_translate_service.txt")
        self.service = QComboBox()
        self.service.setAccessibleName("翻译接口")
        self.service.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.service.setMinimumWidth(0)
        self.service.setStyleSheet("QComboBox { min-height: 27px; padding: 0 18px 0 6px; }")
        for key, (label, hint) in SERVICES.items():
            self.service.addItem(label, key)
            self.service.setItemData(self.service.count()-1, hint, Qt.ToolTipRole)
        try:
            saved = self._service_path.read_text(encoding="utf8").strip()
            self.service.setCurrentIndex(max(0, self.service.findData(saved)))
        except (OSError, UnicodeError):
            pass
        tools.addWidget(QLabel("翻译接口"))
        tools.addWidget(self.service)
        self.service.currentIndexChanged.connect(self._change_service)
        self._dirty = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(450)
        self._save_timer.timeout.connect(self._save_draft)
        self._change_service(save=False)
        try:
            self.editor.setPlainText(self._draft.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            self._message("无法读取本地草稿，已暂停自动保存，避免覆盖旧内容。", True)
        else:
            self.editor.document().setModified(False)
        if not self._error:
            self.editor.textChanged.connect(self._schedule_save)
        QApplication.instance().aboutToQuit.connect(self._save_draft)
        self._update()
        self.setFocusProxy(self.editor)

    def _change_service(self, *_args, save=True):
        key = self.service.currentData()
        self._fallback = None
        self.open_web.hide()
        self.service.setToolTip(SERVICES[key][1])
        self._message("文字自动保存在本机。" + SERVICES[key][1])
        if save:
            target = QSaveFile(str(self._service_path))
            data = key.encode("utf8")
            if (not target.open(QIODevice.WriteOnly) or target.write(data) != len(data)
                    or not target.commit()):
                self._message("接口已切换，但无法保存偏好。", True)

    def _schedule_save(self):
        self._dirty = True
        self._save_timer.start()

    def _save_draft(self):
        self._save_timer.stop()
        if not self._dirty:
            return
        data = self.editor.toPlainText().encode("utf-8")
        target = QSaveFile(str(self._draft))
        if (not target.open(QIODevice.WriteOnly) or target.write(data) != len(data)
                or not target.commit()):
            self._message("草稿保存失败，请先复制文字。 " + target.errorString(), True)
            return
        self._dirty = False

    def hideEvent(self, event):
        self._save_draft()
        super().hideEvent(event)

    def _set_wrap(self, checked):
        self.editor.setLineWrapMode(QPlainTextEdit.WidgetWidth if checked else QPlainTextEdit.NoWrap)
        self.editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff if checked else Qt.ScrollBarAsNeeded)
        self.editor.ensureCursorVisible()

    def _colors(self, *_):
        self.undo.setIcon(make_glyph_icon("↶", 18, tk("text")))
        self.redo.setIcon(make_glyph_icon("↷", 18, tk("text")))
        self.scope.setStyleSheet(f"color:{tk('accent')};background:transparent;font-weight:600;")
        self.status.setStyleSheet(f"color:{tk('err' if self._error else 'text_mut')};background:transparent;")

    def _message(self, text, error=False):
        self.status.setText(text)
        self.status.setToolTip(text)
        self._error = error
        self._colors()

    def _edited(self):
        if self._fallback:
            self._fallback = None
            self.open_web.hide()
        self._update()

    def _source(self):
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            return cursor.selectedText().replace("\u2029", "\n")
        return self.editor.toPlainText()

    def _update(self):
        selected = self.editor.textCursor().hasSelection()
        text = self._source()
        busy = self._worker is not None
        self.scope.setText(("选区" if selected else "全文") + f" · {len(text)} 字")
        self.copy.setText("复制选区" if selected else "复制全文")
        self.copy.setEnabled(bool(text))
        self.clear.setEnabled(not self.editor.document().isEmpty())
        self.send.setEnabled(bool(text.strip()))
        for btn in (self.btn_tr_zh, self.btn_tr_en):
            btn.setEnabled(not busy and bool(text.strip()))
        self.service.setEnabled(not busy)
        self.cancel.setVisible(busy)

    def focus_editor(self):
        self.editor.setFocus()

    def on_enter(self):
        self.focus_editor()

    def _copy(self):
        QApplication.clipboard().setText(self._source())
        self._message("已复制选中文字。" if self.editor.textCursor().hasSelection() else "已复制全文。")

    def _sync_paste(self):
        mime = QApplication.clipboard().mimeData()
        self.paste.setEnabled(bool(mime and mime.hasText()))

    def _paste(self):
        self.editor.paste()
        self.focus_editor()

    def _clear(self):
        cursor = self.editor.textCursor()
        cursor.select(QTextCursor.Document)
        cursor.removeSelectedText()
        self.focus_editor()

    def _start(self, direction):
        source = self._source()
        if self._worker is not None or not source.strip():
            return
        cursor = self.editor.textCursor()
        selected = cursor.hasSelection()
        if not selected:
            cursor.select(QTextCursor.Document)
        revision = self.editor.document().revision()
        self._ticket += 1
        ticket = self._ticket
        self._fallback = None
        self.open_web.hide()
        service = self.service.currentData()
        self._message(f"正在通过 {self.service.currentText()} 翻译" + ("选区…" if selected else "全文…"))
        worker = make_translate_worker()([source], direction, parent=self, service=service, glossary=False)
        self._worker = worker
        self._update()

        def finish(outputs, error=""):
            if ticket != self._ticket:
                return
            self._worker = None
            if revision != self.editor.document().revision():
                self._message("文字已更改，未写入旧译文。")
            elif error or len(outputs) != 1 or not outputs[0].strip():
                self._message(error or "没有取得译文，原文已保留。", True)
                if service == "google-web":
                    self._fallback = (source, direction)
                    self.open_web.show()
            elif source == outputs[0]:
                self._message("译文与原文相同。")
            else:
                start = cursor.selectionStart()
                cursor.beginEditBlock()
                cursor.insertText(outputs[0])
                cursor.endEditBlock()
                if selected:
                    end = cursor.position()
                    cursor.setPosition(start)
                    cursor.setPosition(end, QTextCursor.KeepAnchor)
                self.editor.setTextCursor(cursor)
                self._message(("选区" if selected else "全文") + "已翻译。")
            self._update()

        worker.finished_ok.connect(lambda result, _: finish(result))
        worker.finished_err.connect(lambda error, _: finish([], error))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _cancel(self):
        if self._worker is not None:
            self._ticket += 1
            self._worker.requestInterruption()
            self._worker = None
            self._message("已取消，原文已保留。")
            self._update()

    def _open_web(self):
        if not self._fallback:
            return
        text, direction = self._fallback
        sl, tl = ("en", "zh-CN") if direction == "en-zh" else ("zh-CN", "en")
        args = dict(sl=sl, tl=tl, op="translate")
        if len(text.encode("utf-16-le")) <= 8800 and len(urlencode(dict(text=text))) < 1800:
            args["text"] = text
        url = QUrl.fromEncoded(("https://translate.google.com/?" + urlencode(args)).encode("ascii"))
        if not QDesktopServices.openUrl(url):
            self._message("无法打开默认浏览器。", True)
        elif "text" in args:
            self._message("已在浏览器中打开原文，网页版结果需要手动复制。")
        else:
            self._message("原文较长，请复制后粘贴到已打开的翻译网页。")

    def shutdown(self):
        self._cancel()
        self._save_draft()
        from PyQt5.QtCore import QThread
        for worker in self.findChildren(QThread):
            worker.requestInterruption()
            worker.wait()

