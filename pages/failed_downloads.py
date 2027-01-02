"""下载助手的失败记录列表。原始文本保存在 userdata/failed_downloads.txt。"""
from functools import partial
from html import escape

from PyQt5.QtCore import pyqtSignal, Qt, QMimeData, QUrl, QTimer
from PyQt5.QtGui import QDesktopServices, QFont
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QMenu, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)
from styles.action_buttons import refresh_delete_icon, square_delete_button
from styles.style_all import theme
from utils.pre_download import PLAT_LABEL
from utils.pre_download_format import read_failures


def copy_download_text(text):
    # 队列里的复制不能再次触发剪贴板入队。
    from ui_main import _HISTORY_COPY_MIME
    data = QMimeData()
    data.setText(text)
    data.setData(_HISTORY_COPY_MIME, b"1")
    QApplication.clipboard().setMimeData(data)


class _Line(QLabel):
    def __init__(self, text, role):
        super().__init__()
        self.original = text
        self.setObjectName(role)
        self.setTextFormat(Qt.PlainText)
        self.setToolTip("<qt>" + escape(text) + "</qt>")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.original, Qt.ElideRight, self.width()))


def _button(text, fn, role="plain"):
    b = QPushButton(text)
    b.setProperty("role", role)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(30)
    b.clicked.connect(lambda _checked=False: fn())
    return b


def _text_width(sample, *, bold=False):
    font = QFont()
    font.setPixelSize(12)
    if bold:
        font.setWeight(QFont.DemiBold)
    label = QLabel(sample)
    label.setFont(font)
    return label.fontMetrics().horizontalAdvance(sample)


def _platform_badge_width():
    cached = getattr(FailedDownloads, "_badge_width", None)
    if cached:
        return cached
    names = list(PLAT_LABEL.values()) + ["未识别"]
    width = max(_text_width(name, bold=True) for name in names) + 20
    FailedDownloads._badge_width = width
    return width


def _row_action_width():
    """重试会变成「下载中…」。复制用同一个宽度，避免两个字被挤成一条。"""
    return _text_width("下载中…") + 18


class FailedDownloads(QWidget):
    count_changed = pyqtSignal(int)
    BATCH = 40

    def __init__(self):
        super().__init__()
        self.setObjectName("Failures")
        self._cards = {}
        self._retry_state = None
        self._completed = set()
        self._display_order = []
        self._shown = 0
        self._filtered = []
        self.signature = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 8)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        warning = QLabel("⚠")
        warning.setStyleSheet("color:#e3ae60;font-size:18px;")
        top.addWidget(warning)
        title = QLabel("失败记录")
        title.setObjectName("Heading")
        top.addWidget(title)
        self.count = QLabel()
        self.count.setObjectName("Count")
        self.count.setFixedHeight(22)
        top.addWidget(self.count)
        top.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索链接或分享文字")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(110)
        self.search.setMaximumWidth(260)
        self.search.setFixedHeight(32)
        self.filter_timer = QTimer(self, singleShot=True, interval=150)
        self.filter_timer.timeout.connect(self._filter)
        self.search.textChanged.connect(lambda _: self.filter_timer.start())
        top.addWidget(self.search, 1)
        top.addWidget(_button("刷新", self.reload))
        top.addWidget(_button("打开文件", self._open_file))
        self.more = _button("•••", self._more_menu)
        self.more.setAccessibleName("更多操作")
        top.addWidget(self.more)
        layout.addLayout(top)
        self.scroller = QScrollArea()
        self.scroller.setFrameShape(QFrame.NoFrame)
        self.scroller.setWidgetResizable(True)
        self.scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroller.viewport().setAutoFillBackground(False)
        layout.addWidget(self.scroller, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self._can_clear = False
        self.feedback = QLabel()
        self.feedback.setFixedHeight(20)
        self.feedback.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        bottom.addWidget(self.feedback, 1)
        self.scroller.verticalScrollBar().valueChanged.connect(self._load_more)
        layout.addLayout(bottom)
        self.message_timer = QTimer(self, singleShot=True, interval=4200)
        self.message_timer.timeout.connect(self.feedback.clear)
        theme.changed.connect(self.refresh_theme)
        self.refresh_theme()

    def refresh_theme(self, *_):
        dark = theme.is_dark
        ink, muted = ("#eff3fb", "#aab6cc") if dark else ("#192438", "#53637b")
        panel = "rgba(255,255,255,14)" if dark else "rgba(255,255,255,205)"
        edge = "rgba(164,181,210,45)" if dark else "rgba(45,72,119,36)"
        blue = "#8bbdff" if dark else "#145aba"
        red = "#ffa19a" if dark else "#ad332b"
        self.setStyleSheet(f"""
          QScrollArea, QWidget#Rows {{background:transparent;border:none;}}
          QLabel {{border:none;background:transparent;color:{muted};font-size:12px;}}
          QLabel#Heading {{font-size:16px;font-weight:700;color:{ink};}}
          QLabel#Count, QLabel#Platform {{font-size:12px;color:{blue};font-weight:600;
             background:rgba(50,136,255,31);border-radius:8px;padding:2px 8px;}}
          QLabel#Detail {{font-size:13px;color:{ink};}}
          QFrame#Entry QPushButton {{font-size:12px;padding:0 9px;border-radius:7px;}}
          QLabel#Empty {{font-size:15px;color:{muted};}}
          QLineEdit {{background:{panel};color:{ink};border:1px solid {edge};padding:0 10px;
             border-radius:10px;font-size:13px;}}
          QLineEdit:focus {{border:1px solid #428fff;}}
          QPushButton {{font-size:13px;color:{ink};background:{panel};padding:0 10px;
             border-radius:9px;border:1px solid {edge};font-weight:500;}}
          QPushButton:hover {{background:rgba(87,144,239,47);}}
          QPushButton[role="primary"] {{font-weight:600;}}
          QPushButton[role="primary"]:hover {{background:rgba(84,145,245,55);}}
          QPushButton[role="danger"] {{color:{red};background:transparent;border:none;}}
          QPushButton[role="danger"]:hover {{background:rgba(241,91,81,30);}}
          QLabel#Count {{color:{"#efbd83" if dark else "#945815"};background:rgba(204,140,60,34);}}
          QPushButton[role="primary"] {{background:rgba(84,145,245,34);color:{blue};border:1px solid rgba(84,145,245,55);}}
          QFrame#Entry {{background:transparent;border:none;border-bottom:1px solid {edge};border-radius:0;}}
          QFrame#Entry QPushButton {{background:transparent;border:none;padding:0 5px;}}
          QFrame#Entry QPushButton:hover {{background:{panel};}}
          QFrame#Entry QPushButton#RowDelete {{padding:0;border:none;background:transparent;
             border-radius:6px;min-width:28px;max-width:28px;min-height:28px;max-height:28px;}}
          QFrame#Entry QPushButton#RowDelete:hover {{background:rgba(241,91,81,30);}}
          QFrame#Entry QPushButton#RowDelete:disabled {{border:none;background:transparent;}}
          QFrame#Entry:disabled {{background:transparent;}}
          QLabel#Detail:disabled, QLabel#Platform:disabled {{color:{muted};}}
          QPushButton[role="primary"]:disabled, QPushButton:disabled {{color:{muted};background:transparent;border:1px solid {edge};}}
        """)
        for button in self.findChildren(QPushButton, "RowDelete"):
            refresh_delete_icon(button)

    def notice(self, text):
        self.feedback.setText(text)
        self.feedback.show()
        self.message_timer.start()

    def _more_menu(self):
        menu = QMenu(self)
        clear = menu.addAction("清空失败记录")
        clear.setEnabled(self._can_clear)
        if menu.exec_(self.more.mapToGlobal(self.more.rect().bottomLeft())) == clear:
            self._clear()
        menu.deleteLater()

    def _filter(self):
        self.refresh()

    def _load_more(self, value):
        scroll = self.scroller.verticalScrollBar()
        if self._shown >= len(self._filtered) or value < scroll.maximum() - 120:
            return
        content = self.scroller.widget()
        if content is None or not self.isVisible():
            return
        # 保留已显示的行，接近底部再追加，避免一开始创建几千个按钮。
        layout = content.layout()
        win = self.window()
        retry = getattr(win, "_failed_retry_url", "")
        start = self._shown
        self._shown = min(start + self.BATCH, len(self._filtered))
        for line in self._filtered[start:self._shown]:
            layout.insertWidget(layout.count() - 1, self._row(win, line, retry))
        layout.activate()
        content.adjustSize()

    def reload(self):
        store = getattr(self.window(), "_pre_dl_store", None)
        if store is None:
            return
        try:
            store.failed = read_failures(store.failed_path)
        except (OSError, UnicodeError) as exc:
            QMessageBox.warning(self, "无法刷新", str(exc))
            return
        self.signature = None
        self.refresh()
        self.notice("已刷新")

    def _open_file(self):
        path = self.window()._pre_dl_store.failed_path
        if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.notice("无法打开记录文件")
        else:
            self.notice("修改文件后请点刷新")

    def _copy(self, text):
        copy_download_text(text)
        self.notice("已复制")

    def _retry(self, line):
        status = self.window().retry_failed_download(line)
        if status:
            self.notice(status)

    def _delete(self, line):
        store = self.window()._pre_dl_store
        if line == getattr(self.window(), "_failed_retry_url", ""):
            return
        try:
            store.remove_failure(line)
        except (OSError, UnicodeError) as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        self.refresh()
        self.notice("已删除这条记录")

    def _clear(self):
        store = self.window()._pre_dl_store
        snapshot = tuple(store.failed)
        answer = QMessageBox.question(self, "清空失败记录",
            f"确认删除全部 {len(snapshot)} 条失败记录？已下载的文件不受影响。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        if snapshot != tuple(store.failed) or getattr(self.window(), "_failed_retry_url", ""):
            self.notice("记录已变化，请核对后再操作")
            return
        try:
            store.clear_failures()
        except (OSError, UnicodeError) as exc:
            QMessageBox.warning(self, "清空失败", str(exc))
            return
        self._completed.clear()
        self.refresh()
        self.notice("已清空")

    def mark_completed(self, line):
        # 文件已更新，只在这一次浏览中保留原位。
        if self.isVisible() and line in self._display_order:
            self._completed.add(line)

    def hideEvent(self, event):
        if not event.spontaneous():
            self._completed.clear()
            self._display_order.clear()
            self.signature = None
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        win = self.window()
        store = getattr(win, "_pre_dl_store", None)
        if store is None:
            return
        if store._load_error:
            self.feedback.show()
            self.feedback.setText("数据读取失败，请核对文件后重启")
            self.feedback.setToolTip(store._load_error)
        query = self.search.text().strip().casefold()
        retry = getattr(win, "_failed_retry_url", "")
        self._completed.difference_update(store.failed)
        if self._completed:
            # 保留成功行的相对位置，新失败仍排在最前，手动删除立即生效。
            current = self._completed.union(store.failed)
            previous = set(self._display_order)
            self._display_order = (
                [s for s in reversed(store.failed) if s not in previous]
                + [s for s in self._display_order if s in current]
            )
        else:
            self._display_order = list(reversed(store.failed))
        rows = [s for s in self._display_order if query in s.casefold()]
        total = len(self._display_order)
        n = len(rows)
        self.count_changed.emit(len(store.failed))
        self._can_clear = bool(store.failed) and not retry and not query
        key = (tuple(rows), total, query)
        state = (retry, frozenset(self._completed))
        if self.signature == key:
            if state != self._retry_state:
                for line, (card, button) in self._cards.items():
                    self._sync_retry(line, card, button, retry)
                self._retry_state = state
            return
        self._cards.clear()
        self._retry_state = state
        self.signature = key
        self.count.setText(f"{n} / {total}" if query else str(n))
        same_view = getattr(self, "_previous_view", None) == query
        self._filtered = rows
        self._shown = min(n, max(self.BATCH, self._shown if same_view else 0))
        visible = rows[:self._shown]
        content = QWidget()
        content.setObjectName("Rows")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(4)
        if not rows:
            empty = QLabel("没有匹配的记录" if query else "暂无失败记录")
            empty.setObjectName("Empty")
            empty.setAlignment(Qt.AlignCenter)
            layout.addWidget(empty, 1)
        else:
            for line in visible:
                layout.addWidget(self._row(win, line, retry))
            layout.addStretch()
        scroll = self.scroller.verticalScrollBar()
        old_y = scroll.value() if same_view else 0
        prev = self.scroller.takeWidget()
        self._previous_view = query
        self.scroller.setWidget(content)
        content.setAutoFillBackground(False)
        if prev is not None:
            prev.deleteLater()
        scroll.setValue(old_y)

    def _row(self, win, line, retry):
        card = QFrame()
        card.setObjectName("Entry")
        row = QHBoxLayout(card)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(6)
        try:
            platform = win._detect_pre_download_platform(line) or win.page_douyin._batch_platform_for(line)
        except ValueError:
            platform = ""
        badge = QLabel(PLAT_LABEL.get(platform, "未识别"))
        badge.setObjectName("Platform")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedWidth(_platform_badge_width())
        row.addWidget(badge)
        row.addWidget(_Line(line, "Detail"), 1)
        run = _button("重试", partial(self._retry, line), "primary")
        run.setObjectName("RowRetry")
        run.setFocusPolicy(Qt.TabFocus)
        self._cards[line] = (card, run)
        self._sync_retry(line, card, run, retry)
        copy = _button("复制", partial(self._copy, line))
        copy.setObjectName("RowCopy")
        action_width = _row_action_width()
        remove = square_delete_button("RowDelete")
        remove.clicked.connect(lambda _checked=False, line=line: self._delete(line))
        for button in (run, copy):
            button.setFixedSize(action_width, 26)
            row.addWidget(button, 0, Qt.AlignVCenter)
        row.addWidget(remove, 0, Qt.AlignVCenter)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return card

    def _sync_retry(self, line, card, run, retry):
        active = line == retry
        done = line in self._completed
        caption = "已下载" if done else "下载中…" if active else "重试"
        if run.text() != caption:
            run.setText(caption)
        card.setEnabled(not (active or done))
        run.setEnabled(not retry and not done)
