"""开机员与网站集共用的页内编辑区。"""
import os

from PyQt5.QtCore import QDir, Qt, QSize
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QDialogButtonBox, QFileSystemModel,
    QLabel, QLineEdit, QShortcut, QTreeView, QVBoxLayout, QWidget,
)


def boot_button(button, size=30, *, square=False):
    """统一开机员工具栏与分组按钮的外框和内边距。"""
    inner = size - 2
    width = f"min-width:{inner}px; max-width:{inner}px;" if square else "min-width:0;"
    padding = 0 if square else (8 if size < 30 else 10)
    button.setCursor(Qt.PointingHandCursor)
    button.setStyleSheet(f"""
        QPushButton {{ background:rgba(132,145,162,26); border:1px solid rgba(132,145,162,78);
            border-radius:6px; padding:0 {padding}px; {width}
            min-height:{inner}px; max-height:{inner}px; font-size:{12 if size < 30 else 13}px; }}
        QPushButton:hover:enabled {{background:rgba(55,153,250,40); border-color:rgba(55,153,250,150);}}
        QPushButton:pressed {{background:rgba(55,153,250,70);}}
        QPushButton:disabled {{color:rgba(138,148,163,155); background:rgba(132,145,162,13);
            border-color:rgba(132,145,162,40);}}
    """)
    if square:
        button.setFixedSize(size, size)
    else:
        button.setFixedHeight(size)
    return button


def add_icon_button(button, name, size=30, *, folder_style=False):
    boot_button(button, size, square=True)
    button.setText("")
    button.setAccessibleName(name)
    button.setToolTip(name)
    pix = QPixmap(32, 32)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    if folder_style:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#f59e0b"))
        painter.drawRoundedRect(0, 0, 32, 32, 8, 8)
    color = "#ffffff" if folder_style else "#3397f5"
    painter.setPen(QPen(QColor(color), 3.2, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(5, 16, 27, 16)
    painter.drawLine(16, 5, 16, 27)
    painter.end()
    pix.setDevicePixelRatio(2)
    button.setIcon(QIcon(pix))
    button.setIconSize(QSize(16, 16))
    return button


class InlineForm(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.hide()
        QShortcut(Qt.Key_Escape, self, activated=self.reject, context=Qt.WidgetWithChildrenShortcut)

    def present(self, submit, focus=None):
        page = self.parentWidget()
        host = getattr(page, "_boot_for_sites", None) or page
        if getattr(host, "_inline", None):
            host._inline.reject()
        self.host = host
        self.submit = submit
        host._inline = self
        self.setParent(host)
        self.hidden = []
        layout = host.layout()
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is not None and widget is not getattr(host, "action_bar", None) and not widget.isHidden():
                self.hidden.append(widget)
                widget.hide()
        if hasattr(host, "action_bar"):
            host.action_bar.setEnabled(False)
        layout.addWidget(self, 1)
        self.layout().insertWidget(0, QLabel(self.windowTitle()))
        self.show()
        (focus or self).setFocus()

    def accept(self):
        if self.submit() is not False:
            self.reject()

    def reject(self):
        if not hasattr(self, "host") or self.host._inline is not self:
            return
        host = self.host
        host._inline = None
        self.hide()
        host.layout().removeWidget(self)
        for widget in self.hidden:
            widget.show()
        if hasattr(host, "action_bar"):
            host.action_bar.setEnabled(True)
        self.deleteLater()

    def buttons(self, title):
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok = box.button(QDialogButtonBox.Ok)
        if title == "添加":
            add_icon_button(ok, title)
        else:
            boot_button(ok).setText(title)
        boot_button(box.button(QDialogButtonBox.Cancel))
        box.button(QDialogButtonBox.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        self.layout().addWidget(box)


def edit_text(page, title, value, submit):
    form = InlineForm(page)
    form.setWindowTitle(title)
    layout = QVBoxLayout(form)
    field = QLineEdit(value)
    layout.addWidget(field)
    field.selectAll()
    field.returnPressed.connect(form.accept)
    form.buttons("保存")
    layout.addStretch()
    form.present(lambda: submit(field.text().strip()), field)


def choose_path(page, title, mode, submit, *, chrome_import=None):
    """在本页浏览文件，也可以直接输入路径或常用网址。"""
    form = InlineForm(page)
    form.setWindowTitle(title)
    layout = QVBoxLayout(form)
    source = None
    if chrome_import is not None:
        source = QComboBox()
        source.setAccessibleName("导入来源")
        source.addItems(["书签文件（JSON、HTML、Chrome 书签）", "本机 Chrome 书签"])
        layout.addWidget(source)
    field = QLineEdit()
    field.setPlaceholderText("输入网址或选择文件、文件夹" if mode == "favorite" else "输入或选择路径")
    layout.addWidget(field)
    tree = QTreeView()
    model = QFileSystemModel(tree)
    model.setReadOnly(True)
    model.setResolveSymlinks(False)
    if mode == "dir":
        model.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot | QDir.Drives)
    if mode == "app":
        model.setNameFilters(["*.exe", "*.lnk"])
        model.setNameFilterDisables(False)
    model.setRootPath("")
    tree.setModel(model)
    tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
    tree.setHeaderHidden(True)
    for column in (1, 2, 3):
        tree.hideColumn(column)
    tree.setSelectionMode(QAbstractItemView.ExtendedSelection if mode in ("app", "favorite", "dir")
                          else QAbstractItemView.SingleSelection)
    layout.addWidget(tree, 1)
    message = QLabel()
    layout.addWidget(message)
    if source is not None:
        hint = QLabel("点击「导入」读取本机 Chrome 书签，添加到当前网站集目录。")
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hint, 1)
        def switch_source(index):
            hint.setVisible(index == 1)
            for widget in (field, tree, message):
                widget.setVisible(index == 0)
        source.currentIndexChanged.connect(switch_source)
        switch_source(0)
    if mode == "export":
        field.setText(os.path.join(QDir.homePath(), "网站集.json"))

    def selected(*_):
        paths = [model.filePath(index) for index in tree.selectionModel().selectedRows()]
        if not paths:
            return
        path = os.path.normpath(paths[0])
        if mode == "export" and os.path.isdir(path):
            path = os.path.join(path, os.path.basename(field.text()) or "网站集.json")
        field.setText(path)
        message.setText("已选 %d 项" % len(paths) if len(paths) > 1 else "")

    def save():
        if source is not None and source.currentIndex() == 1:
            return chrome_import()
        path = field.text().strip().strip('"')
        paths = [os.path.normpath(model.filePath(i)) for i in tree.selectionModel().selectedRows()]
        if not paths or paths[0] != path:
            paths = [path]
        if mode == "export":
            if not path.lower().endswith((".html", ".htm", ".json")):
                path += ".json"
            if os.path.exists(path):
                message.setText("文件已存在，请换一个文件名。")
                return False
            return submit(path)
        if mode == "favorite" and len(paths) == 1 and path and not os.path.isabs(path):
            return submit([{"url": path}])
        valid = os.path.isdir if mode == "dir" else os.path.exists if mode == "favorite" else os.path.isfile
        if not all(valid(p) for p in paths):
            message.setText("请选择有效的文件或目录。")
            return False
        if mode == "favorite":
            return submit([{"path": os.path.abspath(p)} for p in paths])
        return submit(paths[0] if mode == "import" else paths)

    tree.selectionModel().selectionChanged.connect(selected)
    field.returnPressed.connect(form.accept)
    form.buttons({"export": "导出", "import": "导入"}.get(mode, "添加"))
    form.present(save, field)

