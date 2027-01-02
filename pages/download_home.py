"""下载助手首页。预处理分页只投影现有队列，所有改动都写回同一个 store。"""
from PyQt5.QtCore import Qt, QAbstractTableModel, QTimer
from PyQt5.QtGui import QColor, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QHBoxLayout, QVBoxLayout,
    QTableView, QHeaderView, QAbstractItemView, QSizePolicy,
    QStackedWidget,
)
from pages.failed_downloads import FailedDownloads, copy_download_text
from pages.pre_download_panel import write_queue_card, open_pre_process_file_dialog
from styles.action_buttons import refresh_delete_icon, square_delete_button
from styles.style_all import CenteredTabBar, theme, tk, message_box_warn


class QueueRows(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.lines = []
        self.running = ""

    def update_lines(self, lines, running):
        if self.lines == lines and self.running == running:
            return
        self.beginResetModel()
        self.lines = lines
        self.running = running
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.lines)

    def columnCount(self, parent=None):
        return 6

    def data(self, index, role):
        if not index.isValid() or index.row() >= len(self.lines):
            return
        i, col = index.row(), index.column()
        line = self.lines[i]
        active = line == self.running
        if role == Qt.DisplayRole:
            return (f"{i + 1:02}", line, "复制", "处理中" if active else "转无法处理",
                    "", "" if active else "插队")[col]
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignVCenter | (Qt.AlignLeft if col == 1 else Qt.AlignHCenter))
        if role == Qt.ForegroundRole:
            if col == 5 and not active:
                return QColor("#75baff" if theme.is_dark else "#0066c4")
            if col == 4 and not active:
                return QColor("#ffa19a" if theme.is_dark else "#ad332b")
            if col == 2 or (col == 3 and not active):
                return QColor("#ffac46" if theme.is_dark else "#b65700")
            return QColor(tk("text") if col == 1 else tk("text_mut"))


class _QueueDeleteHost(QWidget):
    """铺满删除列。图标保持正方形，点列里的空白同样删除。"""

    def __init__(self, on_click):
        super().__init__()
        self._on_click = on_click
        self.setObjectName("QueueDeleteHost")
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#QueueDeleteHost{background:transparent;}")

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._on_click is not None:
            self._on_click()
        super().mouseReleaseEvent(event)


def title_icon(kind, dark):
    image = QPixmap(40, 40)
    image.fill(Qt.transparent)
    image.setDevicePixelRatio(2)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    color = ("#78d5c3" if dark else "#168272") if kind == "queue" else ("#96bcff" if dark else "#326cc7")
    p.setPen(QPen(QColor(color), 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if kind == "queue":
        for y, end in ((5, 12), (9, 9), (13, 7)):
            p.drawLine(2, y, end, y)
        p.drawLine(14, 9, 14, 16)
        p.drawLine(11, 13, 14, 16)
        p.drawLine(17, 13, 14, 16)
    elif kind == "record":
        p.drawEllipse(7, 7, 6, 6)
        p.translate(10, 10)
        for _ in range(4):
            p.drawLine(-7, -4, -7, -7)
            p.drawLine(-7, -7, -4, -7)
            p.rotate(90)
    elif kind == "home":
        p.drawLine(2, 9, 10, 2)
        p.drawLine(10, 2, 18, 9)
        p.drawLine(4, 8, 4, 17)
        p.drawLine(16, 8, 16, 17)
        p.drawLine(4, 17, 16, 17)
        p.drawRect(8, 11, 4, 6)
    else:
        p.drawRoundedRect(4, 2, 12, 16, 2, 2)
        p.drawLine(7, 8, 13, 8)
        p.drawLine(7, 12, 12, 12)
    p.end()
    return image


def heading(text):
    title = QLabel(text)
    title.setObjectName("HomeTitle")
    return title


class SwitchRow(QPushButton):
    """标题和说明与右边的滑块共享一个点击入口。"""
    def __init__(self, switch, name, hint):
        super().__init__()
        self.setObjectName("SwitchRow")
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(45)
        row = QHBoxLayout(self)
        row.setContentsMargins(7, 2, 7, 2)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.setAlignment(Qt.AlignVCenter)
        for value, role in ((name, "SwitchName"), (hint, "HomeHint")):
            label = QLabel(value)
            label.setObjectName(role)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            text.addWidget(label)
        row.addLayout(text, 1)
        switch.setAccessibleName(name)
        switch.setAccessibleDescription(hint)
        switch.setFocusPolicy(Qt.StrongFocus)
        row.addWidget(switch)
        self.clicked.connect(switch.click)


class DownloadHome(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("DownloadHome")
        self.main = None
        self._queue_items = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)
        self.top = QHBoxLayout()
        self.top.setSpacing(12)
        layout.addLayout(self.top)
        self.options = QFrame()
        self.options.setObjectName("HomeSwitches")
        self.options.setFixedHeight(178)
        self.top.addWidget(self.options, 31)
        self.switches = QVBoxLayout(self.options)
        self.switches.setContentsMargins(8, 12, 8, 8)
        self.switches.setSpacing(4)
        line = QHBoxLayout()
        line.setContentsMargins(7, 0, 7, 0)
        self.switch_icon = QLabel()
        line.addWidget(self.switch_icon)
        line.addWidget(heading("预下载"))
        line.addStretch()
        self.state = QLabel()
        self.state.setObjectName("SwitchState")
        self.state.setAlignment(Qt.AlignCenter)
        self.state.setFixedHeight(22)
        line.addWidget(self.state)
        self.switches.addLayout(line)
        self.switches.addSpacing(2)

        self.views = CenteredTabBar()
        self.views.setObjectName("RecordViews")
        self.views.setAccessibleName("下载记录分类")
        self.views.setDrawBase(False)
        self.views.setExpanding(False)
        self.views.addTab("预处理文件")
        self.views.addTab("无法处理")
        self.views.addTab("Chrome 缓存提取")
        layout.addWidget(self.views, 0, Qt.AlignLeft)
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        layout.addWidget(self.stack, 1)
        self.queue_panel = queue = QFrame()
        queue.setObjectName("HomeQueue")
        queue.setMinimumHeight(150)
        box = QVBoxLayout(queue)
        box.setContentsMargins(16, 10, 16, 7)
        box.setSpacing(3)
        line = QHBoxLayout()
        self.file_icon = QLabel()
        line.addWidget(self.file_icon)
        line.addWidget(heading("待处理队列"))
        self.count = QLabel("0")
        self.count.setObjectName("HomeCount")
        self.count.setFixedHeight(22)
        line.addWidget(self.count)
        line.addStretch()
        self.edit = QPushButton("编辑本页")
        self.export = QPushButton("转出为记录卡")
        self.export.setObjectName("ExportCard")
        for button, slot in ((self.edit, self.edit_section), (self.export, self.export_section)):
            button.setFixedHeight(29)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(slot)
            line.addWidget(button)
        box.addLayout(line)
        self.empty = QLabel("暂无待处理链接")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setObjectName("HomeHint")
        box.addWidget(self.empty, 1)
        self.table = QTableView()
        self.table.setObjectName("QueueList")
        self.rows = QueueRows(self.table)
        self.table.setModel(self.rows)
        self.table.setShowGrid(False)
        self.table.setAccessibleName("待处理队列")
        self.table.setWordWrap(False)
        self.table.setFrameShape(QFrame.NoFrame)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(35)
        header = self.table.horizontalHeader()
        header.hide()
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for col, width in ((0, 43), (2, 55), (3, 92), (4, 64), (5, 55)):
            self.table.setColumnWidth(col, width)
        header.moveSection(5, 2)
        self.table.clicked.connect(self.row_action)
        self.table.setMouseTracking(True)
        self.table.entered.connect(lambda idx: self.table.viewport().setCursor(self._row_cursor(idx)))
        box.addWidget(self.table, 1)
        self.stack.addWidget(queue)

        self.failures = FailedDownloads()
        self.failures.setAttribute(Qt.WA_StyledBackground, True)
        self.failures.setMinimumHeight(160)
        self.stack.addWidget(self.failures)
        from pages.chrome_cache_panel import ChromeCachePanel
        self.chrome_cache = ChromeCachePanel(self)
        self.stack.addWidget(self.chrome_cache)
        self.views.currentChanged.connect(self.stack.setCurrentIndex)
        self.failures.count_changed.connect(
            lambda n: self.views.setTabText(1, f"无法处理  {n}"))
        theme.changed.connect(self.restyle)
        self.restyle()

    def bind(self, fast, main):
        from ui_main import PRE_DOWNLOAD_COLOR, SideToggleSwitch
        self.main = main
        self.fast = fast
        self.whitelist = SideToggleSwitch(on_color="#30b68a")
        self.auto = SideToggleSwitch(on_color=PRE_DOWNLOAD_COLOR)
        self.whitelist_row = SwitchRow(self.whitelist, "白名单", "匹配的链接自动入队")
        self.auto_row = SwitchRow(self.auto, "自动预下载", "空闲时处理队列")
        self.switches.addWidget(self.whitelist_row, 1)
        rule = QFrame()
        rule.setObjectName("HomeRule")
        rule.setFixedHeight(1)
        self.switches.addWidget(rule)
        self.switches.addWidget(self.auto_row, 1)
        self.whitelist.setChecked(main._clipboard_whitelist_enabled)
        self.auto.setChecked(main.is_pre_dl_auto_process_enabled())
        self.whitelist.clicked.connect(main._set_clipboard_whitelist_enabled)
        self.auto.clicked.connect(main.set_pre_dl_auto_process_enabled)
        fast.record_icon.setPixmap(title_icon("record", theme.is_dark))
        self.top.addWidget(fast.record_panel, 69)
        fast.record_panel.setFixedHeight(178)
        fast.record_panel.show()
        self.refresh()

    def sync_state(self):
        if self.main is None:
            return
        frozen = self.auto.isFrozen()
        self.auto_row.setEnabled(not frozen)
        collect, download = self.whitelist.isChecked(), self.auto.isChecked()
        if frozen:
            status = "批处理中"
        elif collect:
            status = "收集并下载" if download else "仅收集"
        else:
            status = "仅下载" if download else "已关闭"
        self.state.setText(status)
        self.empty.setText("复制白名单内的链接后，会按排队顺序显示在这里" if collect
                           else "暂无待处理链接，开启白名单即可自动收集")

    def refresh(self):
        if self.main is None:
            return
        self.sync_state()
        store = getattr(self.main, "_pre_dl_store", None)
        if store is None:
            return
        if self.stack.currentWidget() is self.failures:
            self.failures.refresh()
        else:
            self.views.setTabText(1, f"无法处理  {len(store.failed)}")
        self._queue_items = list(store.items)
        lines = [line for _, line in self._queue_items]
        running = getattr(self.main, "_pre_dl_current_url", "")
        self.count.setText(str(len(lines)))
        self.views.setTabText(0, f"预处理文件  {len(lines)}")
        self.empty.setVisible(not lines)
        self.table.setVisible(bool(lines))
        self.edit.setEnabled(bool(lines))
        self.export.setEnabled(any(line != running for line in lines))
        scroll = self.table.verticalScrollBar()
        position = scroll.value()
        self.rows.update_lines(lines, running)
        scroll.setValue(position)
        self._sync_delete_buttons()
        scroll.setValue(position)

    def changed(self):
        self.main._refresh_pre_dl_panels()
        self.main._pre_dl_try_schedule()

    def edit_section(self):
        if self._queue_items:
            open_pre_process_file_dialog(
                lambda: self.main._pre_dl_store, self.main, on_changed=self.changed,
                detect_platform=self.main._detect_pre_download_platform,
                title="待处理队列", section="all")

    def export_section(self):
        from collections import Counter
        store = self.main._pre_dl_store
        running = self.main._pre_dl_current_url
        shown = Counter(self._queue_items)
        lines, keep = [], []
        for pair in store.items:
            if shown[pair] and pair[1] != running:
                lines.append(pair[1])
                shown[pair] -= 1
            else:
                keep.append(pair)
        if not lines:
            self.refresh()
            return
        path = None
        try:
            path = write_queue_card("待处理队列", lines)
            store.replace_items(keep)
        except (OSError, UnicodeError) as exc:
            hint = f"记录卡已写入 {path}，队列未清空。请核对后再操作。" if path else ""
            message_box_warn(self, "转出失败", f"{hint}{exc}")
        if path:
            self.fast._refresh_record_cards()
            self.fast._record_scroll.verticalScrollBar().setValue(0)
            self.changed()

    def _row_cursor(self, index):
        if not index.isValid() or index.row() >= len(self.rows.lines):
            return Qt.ArrowCursor
        column = index.column()
        active = self.rows.lines[index.row()] == self.rows.running
        if column == 2 or (column == 4 and active) or (column > 2 and not active):
            return Qt.PointingHandCursor
        return Qt.ArrowCursor

    def _sync_delete_buttons(self):
        for row, line in enumerate(self.rows.lines):
            index = self.rows.index(row, 4)
            host = self.table.indexWidget(index)
            if line == self.rows.running:
                button = host.findChild(QPushButton, "QueueCancel") if host is not None else None
                if button is None:
                    button = QPushButton("取消")
                    button.setObjectName("QueueCancel")
                    button.setCursor(Qt.PointingHandCursor)
                    button.setFocusPolicy(Qt.TabFocus)
                    button.setFixedSize(52, 28)
                    button.clicked.connect(self._cancel_running)
                    host = _QueueDeleteHost(self._cancel_running)
                    layout = QHBoxLayout(host)
                    layout.setContentsMargins(0, 0, 0, 0)
                    layout.setSpacing(0)
                    layout.addWidget(button, 0, Qt.AlignCenter)
                    self.table.setIndexWidget(index, host)
                continue
            button = host.findChild(QPushButton, "QueueDelete") if host is not None else None
            if button is None:
                button = square_delete_button("QueueDelete")
                button.clicked.connect(lambda checked=False, r=row: self._remove_queued(r))
                host = _QueueDeleteHost(lambda r=row: self._remove_queued(r))
                layout = QHBoxLayout(host)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(0)
                layout.addWidget(button, 0, Qt.AlignCenter)
                self.table.setIndexWidget(index, host)
            else:
                refresh_delete_icon(button)

    def _cancel_running(self):
        # 和点视频页「取消」一样：先让按钮自己的槽跑完，再拆掉这一格。
        QTimer.singleShot(0, self._cancel_running_now)

    def _cancel_running_now(self):
        main = self.main
        if main is None:
            return
        plat = str(getattr(main, "_pre_dl_current_plat", "") or "").strip()
        running = str(getattr(main, "_pre_dl_current_url", "") or "")
        if not plat:
            for source, line in self._queue_items:
                if line == running:
                    plat = source
                    break
        if not plat:
            return
        page = None
        finder = getattr(main, "_pre_dl_page_for", None)
        if callable(finder):
            try:
                page = finder(plat)
            except Exception:
                page = None
        button = getattr(page, "btn_cancel", None) if page is not None else None
        if button is not None:
            button.clicked.emit(False)
            return
        from ui_main import MainWindow
        MainWindow._arm_page_cancel(main, plat)
        MainWindow._on_pre_dl_page_cancel(main, plat)

    def _remove_queued(self, row):
        # 点在按钮上时，模型刷新会拆掉按钮。等这次点击结束再删。
        QTimer.singleShot(0, lambda r=row: self._remove_queued_now(r))

    def _remove_queued_now(self, row):
        if row >= self.rows.rowCount() or row >= len(self._queue_items):
            return
        self.row_action(self.rows.index(row, 4))

    def row_action(self, index):
        if not index.isValid() or index.column() < 2 or index.row() >= len(self._queue_items):
            return
        source, line = self._queue_items[index.row()]
        if index.column() == 2:
            copy_download_text(line)
            return
        if line == self.main._pre_dl_current_url:
            return
        store = self.main._pre_dl_store
        if (source, line) not in store.items:
            self.refresh()
            return
        try:
            if index.column() == 5:
                if not store.prioritize(index.row(), (source, line)):
                    self.refresh()
                    return
                self.changed()
                self.table.selectRow(0)
                self.table.scrollToTop()
                return
            if index.column() == 3:
                store.move_to_failed(source, line)
            elif index.column() == 4:
                store.remove_match(source, line)
        except OSError as exc:
            message_box_warn(self, "更新队列失败", str(exc))
            return
        self.changed()

    def restyle(self, *_):
        dark = theme.is_dark
        self.switch_icon.setPixmap(title_icon("queue", dark))
        self.file_icon.setPixmap(title_icon("file", dark))
        if self.main is not None:
            self.fast.record_icon.setPixmap(title_icon("record", dark))
        panel, edge, blue, record, fill = (
            ("#292c32", "#3c414b", "#a9c8ff", "#30394b", "#38455c") if dark else
            ("#ffffff", "#dce1eb", "#245db4", "#eef4ff", "#deebff"))
        self.views.selected_color = blue
        self.setStyleSheet(f"""
            QFrame#HomeQueue, QFrame#HomeSwitches, QWidget#Failures, QFrame#HomeRecords {{
                background:{panel}; border:1px solid {edge};border-radius:13px;
            }}
            QFrame#HomeRecords {{background:{record};border-color:rgba(117,154,218,80);}}
            QFrame#HomeRecords QCheckBox {{color:{tk('text')};font-size:12px;spacing:6px;}}
            QFrame#HomeRecords QCheckBox::indicator {{width:12px;height:12px;border:1px solid #8393ad;border-radius:3px;}}
            QFrame#HomeRecords QCheckBox::indicator:checked {{background:#5498ee;border-color:#5498ee;}}
            QFrame#HomeRule {{background:rgba(142,156,181,60);border:none;}}
            QLabel {{background:transparent;border:none;color:{tk('text')};font-size:13px;}}
            QLabel#HomeTitle {{font-size:16px;font-weight:700;color:{tk('text_strong')};}}
            QPushButton#SwitchRow {{background:transparent;border:none;padding:0;margin:0;border-radius:8px;}}
            QPushButton#SwitchRow:hover {{background:rgba(134,162,204,24);}}
            QLabel#SwitchName {{font-size:13px;font-weight:600;}}
            QLabel#SwitchState {{color:{blue};background:{fill};padding:0 7px;font-size:12px;border-radius:6px;}}
            QLabel#HomeHint {{font-size:12px;color:{tk('text_mut')};}}
            QLabel#HomeCount {{font-size:12px;color:{blue};background:{fill};padding:2px 7px;border-radius:5px;}}
            QFrame#HomeQueue QPushButton {{background:rgba(145,158,178,20);padding:0 10px;
                border:1px solid {edge};border-radius:7px;color:{tk('text')};font-size:12px;}}
            QFrame#HomeQueue QPushButton#ExportCard {{color:{blue};background:{fill};}}
            QFrame#HomeQueue QPushButton:hover {{border-color:{blue};}}
            QFrame#HomeQueue QPushButton:disabled {{color:{tk('text_mut')};background:transparent;}}
            QFrame#HomeQueue QPushButton#QueueDelete {{background:transparent;border:none;padding:0;
                border-radius:6px;min-width:28px;max-width:28px;min-height:28px;max-height:28px;}}
            QFrame#HomeQueue QPushButton#QueueDelete:hover {{background:rgba(222,93,93,30);border:none;}}
            QFrame#HomeQueue QPushButton#QueueDelete:disabled {{background:transparent;border:none;}}
            QFrame#HomeQueue QPushButton#QueueCancel {{background:transparent;border:none;
                padding:0;border-radius:6px;}}
            QFrame#HomeQueue QPushButton#QueueCancel:hover {{background:rgba(134,162,204,24);}}
            QTabBar#RecordViews {{background:{edge};border:none;border-radius:16px;}}
            QTabBar#RecordViews::tab {{font-size:13px;font-weight:600;margin:3px;
                padding:5px 16px;border:none;border-radius:13px;}}
            QTabBar#RecordViews::tab:hover {{background:rgba(145,158,178,36);}}
            QTabBar#RecordViews::tab:selected {{background:{panel};}}
            QTableView#QueueList {{background:transparent;border:none;font-size:13px;padding:0;}}
            QTableView#QueueList::item {{padding:0 4px;border-bottom:1px solid rgba(145,158,178,32);}}
            QTableView#QueueList::item:selected, QTableView#QueueList::item:hover {{background:{fill};color:{blue};}}
        """)
        self._sync_delete_buttons()
        self.table.viewport().update()
