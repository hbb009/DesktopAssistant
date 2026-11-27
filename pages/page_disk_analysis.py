import os

from PyQt5.QtCore import QDir, QModelIndex, QSize, Qt
from PyQt5.QtGui import QColor, QIcon, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem,
    QProgressBar, QStyledItemDelegate, QTabWidget, QTreeView, QVBoxLayout, QWidget,
)

from pages.disk_analysis_map import SpaceMap, type_colors
from pages.disk_analysis_model import DirectoryModel, Scanner, size_text
from styles.style_all import theme


class ShareDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        ratio = index.data(Qt.UserRole) or 0
        bar = option.rect.adjusted(2, 2, -2, -2)
        painter.save()
        painter.fillRect(bar, QColor("#434343" if theme.is_dark else "#e1e1e1"))
        fill = bar.adjusted(0, 0, 0, 0)
        fill.setWidth(round(bar.width() * ratio))
        painter.fillRect(fill, QColor("#727272" if theme.is_dark else "#b7c5d3"))
        painter.setPen(Qt.white if theme.is_dark else Qt.black)
        painter.drawText(bar.adjusted(2, 0, -3, 0), Qt.AlignRight | Qt.AlignVCenter, index.data())
        painter.restore()


class PageDiskAnalysis(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.biggest = []
        self.folder = None
        self._closing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(3)

        top = QHBoxLayout()
        controls = QVBoxLayout()
        controls.setSpacing(3)
        tools = QHBoxLayout()
        tools.setSpacing(4)
        self.target = QComboBox()
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.setMinimumContentsLength(8)
        self.target.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for drive in QDir.drives():
            self.add_target(drive.absoluteFilePath(), select=False)
        tools.addWidget(QLabel("选择"))
        tools.addWidget(self.target, 1)
        self.browse = QPushButton("选择目录…")
        self.browse.clicked.connect(self.choose_folder)
        tools.addWidget(self.browse)
        self.scan_button = QPushButton("开始扫描")
        self.scan_button.setObjectName("diskScanAction")
        self.scan_button.clicked.connect(self.scan_or_cancel)
        tools.addWidget(self.scan_button)
        controls.addLayout(tools)
        self.status = QLabel("请选择磁盘或目录，然后开始扫描")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.status.setTextFormat(Qt.PlainText)
        controls.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(9)
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        controls.addWidget(self.progress)
        top.addLayout(controls, 3)
        self.capacity = QLabel("磁盘总计　 —\n已用空间　 —\n可用空间　 —")
        top.addWidget(self.capacity, 2)
        layout.addLayout(top)

        self.model = DirectoryModel(self)
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QSize(14, 14))
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setIndentation(17)
        self._header(self.tree.header(), (84, 76, 58))
        self.tree.setItemDelegateForColumn(1, ShareDelegate(self.tree))
        self.tree.selectionModel().currentChanged.connect(self.on_tree_current)

        self.files = QTableWidget(0, 3)
        self.files.setHorizontalHeaderLabels(("文件名", "大小", "所在目录"))
        self.files.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.files.setSelectionMode(QAbstractItemView.SingleSelection)
        self.files.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.files.verticalHeader().hide()
        self.files.verticalHeader().setMinimumSectionSize(19)
        self.files.verticalHeader().setDefaultSectionSize(20)
        self.files.setShowGrid(False)
        file_header = self.files.horizontalHeader()
        file_header.setSectionResizeMode(0, QHeaderView.Stretch)
        file_header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.files.setColumnWidth(1, 104)
        self.files.currentCellChanged.connect(self.on_file_current)

        self.tabs = QTabWidget()
        self.types = QTableWidget(0, 4)
        self.types.setHorizontalHeaderLabels(("扩展名", "百分比", "大小", "文件数"))
        self.types.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.types.setSelectionMode(QAbstractItemView.SingleSelection)
        self.types.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.types.setShowGrid(False)
        self.types.setIconSize(QSize(13, 13))
        self.types.verticalHeader().hide()
        self.types.verticalHeader().setMinimumSectionSize(18)
        self.types.verticalHeader().setDefaultSectionSize(20)
        self._header(self.types.horizontalHeader(), (53, 74, 55))
        self.types.itemClicked.connect(self.toggle_type)
        self.tables = QSplitter(Qt.Horizontal)
        self.tables.setChildrenCollapsible(False)
        self.tables.setHandleWidth(5)
        self.tables.addWidget(self.tree)
        self.tables.addWidget(self.types)
        self.tables.setSizes([600, 388])
        self.tabs.addTab(self.tables, "目录树")
        self.tabs.addTab(self.files, "大文件")
        self.tabs.currentChanged.connect(self.on_tab_changed)
        lower = QWidget()
        detail = QVBoxLayout(lower)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.setSpacing(2)
        navigator = QHBoxLayout()
        self.up = QPushButton("↑ 上一级")
        self.up.setEnabled(False)
        self.up.clicked.connect(self.go_up)
        navigator.addWidget(self.up)
        self.path = QLabel("空间分布")
        self.path.setAlignment(Qt.AlignCenter)
        self.path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.path.setTextFormat(Qt.PlainText)
        navigator.addWidget(self.path, 1)
        navigator.addSpacing(self.up.sizeHint().width())
        detail.addLayout(navigator)
        self.map = SpaceMap()
        self.map.activated.connect(self.from_map)
        detail.addWidget(self.map, 1)
        self.hint = QLabel()
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.hint.setTextFormat(Qt.PlainText)
        self.map.hovered.connect(self.set_hint)
        self.set_hint("")
        detail.addWidget(self.hint)

        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(self.tabs)
        self.splitter.addWidget(lower)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(7)
        self.splitter.setSizes([320, 265])
        layout.addWidget(self.splitter, 1)
        self.refresh_theme()
        theme.changed.connect(self.refresh_theme)

    def refresh_theme(self, *_):
        if theme.is_dark:
            frame, surface, head, edge = "#404040", "#303030", "#393939", "#555555"
            ink, muted, active = "#f4f4f4", "#dddddd", "#505050"
        else:
            frame, surface, head, edge = "#eeeeee", "#ffffff", "#e7e7e7", "#bebebe"
            ink, muted, active = "#222222", "#434343", "#d0d6db"
        self.setStyleSheet(f"""
            PageDiskAnalysis {{ background: {frame}; }}
            QLabel {{ background: transparent; color: {ink}; font-size: 12px; }}
            QComboBox, QPushButton {{ background-color: {head}; color: {ink}; border: 1px solid {edge};
                border-radius: 2px; padding: 2px 6px; font-size: 12px; min-height: 16px; }}
            QComboBox QAbstractItemView {{ background: {surface}; color: {ink}; }}
            QPushButton:hover {{ border-color: #85a7d0; }}
            QPushButton:disabled {{ color: {muted}; }}
            QPushButton#diskScanAction {{ border: 1px solid #759ac6; }}
            QProgressBar {{ background: {surface}; border: 1px solid {edge}; border-radius: 0; }}
            QProgressBar::chunk {{ background: #749bd1; }}
            QHeaderView::section {{ background: {head}; color: {ink}; font-size: 12px;
                border: 0; border-right: 1px solid {edge}; border-bottom: 1px solid {edge}; padding: 2px 4px; }}
            QTabWidget::pane {{ border: 1px solid {edge}; background: {surface}; }}
            QTabBar::tab {{ background: {surface}; color: {ink}; padding: 3px 8px; font-size: 12px;
                border: 1px solid {edge}; border-radius: 0; }}
            QTabBar::tab:selected {{ background: {active}; }}
            QTreeView, QTableView {{ background: {surface}; color: {ink}; font-size: 12px;
                border: 0; selection-background-color: #4e667d; selection-color: white; }}
            QTreeView::item, QTableView::item {{ min-height: 18px; padding: 0px 2px; }}
            QSplitter::handle {{ background: {edge}; }}
            QSplitter::handle:hover {{ background: #8696a6; }}
        """)
        self.capacity.setStyleSheet(f"border-left: 1px solid {edge}; padding-left: 10px; color: {ink};")
        self.hint.setStyleSheet(f"color: {muted}")
        self.tree.viewport().update()
        self.map.update()
    @staticmethod
    def _header(header, widths):
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column, width in enumerate(widths, 1):
            header.resizeSection(column, width)

    def add_target(self, path, select=True):
        path = os.path.normpath(path)
        index = self.target.findText(path, Qt.MatchFixedString)
        if index < 0:
            self.target.addItem(path)
            index = self.target.count() - 1
        if select:
            self.target.setCurrentIndex(index)

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择要分析的目录", self.target.currentText())
        if path:
            self.add_target(path)

    def scan_or_cancel(self):
        if self.worker:
            self.worker.requestInterruption()
            self.scan_button.setEnabled(False)
            self.status.setText("正在取消扫描…")
            return
        path = self.target.currentText()
        if not path:
            return
        self.worker = Scanner(path, self)
        self.worker.progress.connect(self.on_progress)
        self.worker.capacity.connect(self.show_capacity)
        self.worker.finished.connect(self.on_finished)
        self.progress.setRange(0, 0)
        self.capacity.setText("磁盘总计　 —\n已用空间　 —\n可用空间　 —")
        self.target.setEnabled(False)
        self.browse.setEnabled(False)
        self.scan_button.setText("取消扫描")
        self.status.setText(f"正在扫描 {path}")
        self.worker.start()

    def on_progress(self, count):
        if self.worker and not self.worker.isInterruptionRequested():
            self.status.setText(f"正在扫描 {self.worker.path}   ·   已读取 {count:,} 个文件")

    def show_capacity(self, usage):
        self.capacity.setText(
            f"磁盘总计　 {size_text(usage.total)}\n"
            f"已用空间　 {size_text(usage.used)}  ({usage.used / max(usage.total, 1):.1%})\n"
            f"可用空间　 {size_text(usage.free)}  ({usage.free / max(usage.total, 1):.1%})")

    def on_finished(self):
        worker = self.worker
        if not worker or self._closing:
            return
        self.worker = None
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.target.setEnabled(True)
        self.browse.setEnabled(True)
        self.scan_button.setEnabled(True)
        self.scan_button.setText("开始扫描")
        if worker.error:
            self.status.setText(f"扫描失败：{worker.error}")
        elif worker.result is None or worker.isInterruptionRequested():
            self.status.setText("扫描已取消")
        else:
            root, self.biggest, skipped, totals = worker.result
            self.fill_types(totals, root.size, worker.map_index)
            self.model.replace(root)
            self.fill_files()
            self.tabs.setCurrentIndex(0)
            root_index = self.model.for_node(root)
            self.tree.expand(root_index)
            self.tree.setCurrentIndex(root_index)
            self.display(root)
            self.progress.setValue(100)
            summary = f"扫描完成　{root.count:,} 个文件   ·   逻辑大小 {size_text(root.size)}"
            if skipped:
                summary += f"   ·   跳过 {skipped:,} 项（链接或不可读）"
            self.status.setText(summary)
        worker.deleteLater()

    def fill_types(self, totals, total_size, map_index):
        colors = type_colors(totals)
        self.map.set_types(colors, map_index)
        self.types.clearContents()
        self.types.clearSelection()
        self.types.setRowCount(len(colors))
        for row, (ext, color) in enumerate(colors.items()):
            size, count = totals[ext]
            swatch = QPixmap(13, 13)
            swatch.fill(color)
            cells = (ext or "(无扩展名)", f"{size / max(1, total_size):.1%}", size_text(size), f"{count:,}")
            for col, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if col == 0:
                    cell.setData(Qt.UserRole, ext)
                    cell.setIcon(QIcon(swatch))
                    cell.setToolTip(f"{text} · 点击突出显示此类型，再点恢复")
                else:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.types.setItem(row, col, cell)

    def toggle_type(self, item):
        ext = self.types.item(item.row(), 0).data(Qt.UserRole)
        self.map.highlight = None if self.map.highlight == ext else ext
        if self.map.highlight is None:
            self.types.clearSelection()
        self.map.invalidate()

    def fill_files(self):
        self.files.blockSignals(True)
        self.files.clearContents()
        self.files.setRowCount(len(self.biggest))
        for row, node in enumerate(self.biggest):
            for col, value in enumerate((node.name, size_text(node.size), node.parent.path())):
                cell = QTableWidgetItem(value)
                cell.setToolTip(node.path())
                if col == 1:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.files.setItem(row, col, cell)
        self.files.blockSignals(False)
        self.tabs.setTabToolTip(1, "按逻辑大小降序，最多显示 100 个文件")

    def set_hint(self, text):
        self.hint.setText(text or "双击色块定位项目，使用「上一级」返回")

    def display(self, node):
        self.folder = node if node.children is not None else node.parent
        self.map.display(self.folder, node if node is not self.folder else None)
        path = self.folder.path()
        self.path.setText(path)
        self.path.setToolTip(path)
        self.up.setEnabled(self.folder.parent is not None)
        self.set_hint("")

    def on_tree_current(self, index, previous=QModelIndex()):
        if index.isValid() and self.tabs.currentIndex() == 0:
            self.display(index.internalPointer())

    def on_file_current(self, row, *_):
        if self.tabs.currentIndex() == 1 and 0 <= row < len(self.biggest):
            self.display(self.biggest[row])

    def on_tab_changed(self, tab):
        if tab == 0:
            self.on_tree_current(self.tree.currentIndex())
        elif self.biggest:
            if self.files.currentRow() < 0:
                self.files.setCurrentCell(0, 0)
            self.on_file_current(self.files.currentRow())

    def from_map(self, node):
        self.tabs.setCurrentIndex(0)
        index = self.model.for_node(node)
        self.tree.setCurrentIndex(index)
        self.tree.scrollTo(index)
        self.display(node)

    def go_up(self):
        if self.folder and self.folder.parent:
            self.from_map(self.folder.parent)

    def shutdown(self):
        self._closing = True
        if self.worker:
            self.worker.requestInterruption()
            self.worker.wait()
