"""Read-only logical-size inventory for the disk analysis page."""
import heapq
import os
import shutil
import stat
import time
from collections import defaultdict

from PyQt5.QtCore import QAbstractItemModel, QModelIndex, Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import QApplication, QStyle


def extension(name):
    return os.path.splitext(name)[1].casefold()


def size_text(size):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            return f"{size:,} B" if unit == "B" else f"{size:,.1f} {unit}"
        size /= 1024
    return f"{size:,.1f} TiB"


class Entry:
    __slots__ = ("name", "parent", "children", "size", "count", "row")

    def __init__(self, name, parent=None, directory=False, size=0):
        self.name = name
        self.parent = parent
        self.children = [] if directory else None
        self.size = size
        self.count = 0 if directory else 1
        self.row = 0

    def path(self):
        parts = [self.name]
        node = self.parent
        while node:
            parts.append(node.name)
            node = node.parent
        return os.path.join(*reversed(parts))


def scan(path, interrupted, progress):
    root = Entry(os.path.abspath(path), directory=True)
    pending = [root]
    directories = []
    biggest = []
    types = defaultdict(lambda: [0, 0])
    files = skipped = 0
    last_update = time.monotonic()
    while pending:
        if interrupted():
            return None
        directory = pending.pop()
        directories.append(directory)
        try:
            with os.scandir(directory.path()) as listing:
                for entry in listing:
                    if interrupted():
                        return None
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            skipped += 1
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            child = Entry(entry.name, directory, directory=True)
                            pending.append(child)
                        elif stat.S_ISREG(info.st_mode):
                            child = Entry(entry.name, directory, size=info.st_size)
                            files += 1
                            totals = types[extension(entry.name)]
                            totals[0] += child.size
                            totals[1] += 1
                            candidate = (child.size, files, child)
                            if len(biggest) < 100:
                                heapq.heappush(biggest, candidate)
                            elif child.size > biggest[0][0]:
                                heapq.heapreplace(biggest, candidate)
                        else:
                            continue
                        directory.children.append(child)
                    except OSError:
                        skipped += 1
                    now = time.monotonic()
                    if now - last_update > 0.2:
                        progress(files)
                        last_update = now
        except OSError:
            if directory is root:
                raise
            skipped += 1

    for directory in reversed(directories):
        if interrupted():
            return None
        directory.children.sort(key=lambda item: (-item.size, item.name.casefold()))
        for row, child in enumerate(directory.children):
            child.row = row
            directory.size += child.size
            directory.count += child.count
    return root, [item[2] for item in sorted(biggest, reverse=True)], skipped, types


class Scanner(QThread):
    progress = pyqtSignal(int)
    capacity = pyqtSignal(object)

    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path
        self.result = None
        self.map_index = None
        self.error = ""

    def run(self):
        try:
            try:
                self.capacity.emit(shutil.disk_usage(self.path))
            except OSError:
                pass
            result = scan(self.path, self.isInterruptionRequested, self.progress.emit)
            if result is not None:
                from pages.disk_analysis_map_index import MapIndex
                index = MapIndex()
                if index.prepare(result[0], self.isInterruptionRequested):
                    self.map_index = index
                    self.result = result
        except Exception as exc:
            self.error = str(exc)


class DirectoryModel(QAbstractItemModel):
    columns = ("文件夹 / 文件", "父级百分比", "大小", "文件数")

    def __init__(self, parent):
        super().__init__(parent)
        self.root = None
        style = QApplication.style()
        self.icons = [style.standardIcon(kind) for kind in
                      (QStyle.SP_FileIcon, QStyle.SP_DirIcon, QStyle.SP_DriveHDIcon)]

    def replace(self, root):
        self.beginResetModel()
        self.root = root
        self.endResetModel()

    def columnCount(self, parent=QModelIndex()):
        return len(self.columns)

    def rowCount(self, parent=QModelIndex()):
        if not parent.isValid():
            return int(self.root is not None)
        if parent.column() != 0:
            return 0
        return len(parent.internalPointer().children or ())

    def index(self, row, column, parent=QModelIndex()):
        if not (0 <= column < len(self.columns) and 0 <= row < self.rowCount(parent)):
            return QModelIndex()
        node = parent.internalPointer().children[row] if parent.isValid() else self.root
        return self.createIndex(row, column, node)

    def for_node(self, node):
        return self.createIndex(node.row, 0, node) if node else QModelIndex()

    def parent(self, index):
        return self.for_node(index.internalPointer().parent) if index.isValid() else QModelIndex()

    def headerData(self, section, orientation, role):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.columns[section]

    def data(self, index, role):
        if not index.isValid():
            return None
        node = index.internalPointer()
        column = index.column()
        if role == Qt.DecorationRole and column == 0:
            return self.icons[2 if node.parent is None else int(node.children is not None)]
        if role == Qt.UserRole and column == 1:
            total = node.parent.size if node.parent else node.size
            return node.size / total if total else 0
        if role == Qt.ToolTipRole:
            return node.path()
        if role == Qt.TextAlignmentRole and column:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.DisplayRole:
            if column == 0:
                return node.name
            if column == 2:
                return size_text(node.size)
            if column == 1:
                total = node.parent.size if node.parent else node.size
                return f"{100 * node.size / total:.1f}%" if total else "—"
            return f"{node.count:,}" if node.children is not None else "—"
