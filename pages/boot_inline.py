"""开机员与网站集共用的页内编辑区。"""
import os

from PyQt5.QtCore import QDir, Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QDialogButtonBox, QFileSystemModel,
    QLabel, QLineEdit, QShortcut, QTreeView, QVBoxLayout, QWidget,
)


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
        box.button(QDialogButtonBox.Ok).setText(title)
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


def choose_path(page, title, mode, submit):
    """在本页浏览文件，也可以直接输入路径或常用网址。"""
    form = InlineForm(page)
    form.setWindowTitle(title)
    layout = QVBoxLayout(form)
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

