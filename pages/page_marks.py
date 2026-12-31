# pages/page_marks.py — 网站收藏夹。树在 userdata/marks.json，本页只负责整理和导入导出。
from __future__ import annotations

from styles.action_buttons import mark_action
import os

from PyQt5.QtCore import Qt, QEvent, QSize, QUrl, QTimer, QRect, QMimeData, QAbstractListModel, QModelIndex
from PyQt5.QtGui import (
    QIcon, QDesktopServices, QFont, QFontMetrics, QColor, QPen, QBrush, QDrag, QPixmap, QPainter,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit, QPlainTextEdit,
    QTreeWidget, QTreeWidgetItem, QListView, QStyledItemDelegate, QAbstractItemView,
    QSizePolicy, QFrame, QDialogButtonBox,
    QLayout, QAbstractScrollArea, QStyle, QRubberBand,
)

from pages.boot_inline import InlineForm, choose_path, edit_text, add_icon_button, boot_button
from styles.tool_widgets import tool_icon
from styles.style_all import (
    PAGE_COLUMN_GAP, PAGE_ROW_GAP,
    apply_transparent_surface, apply_medium_button, make_card, make_glyph_icon,
    MEDIUM_BUTTON_H, theme, tk,
)
from utils.logger import get_logger
from utils.marks_store import (
    MarksStore, import_status_line, normalize_http_url, read_import_file,
    read_chrome_profile, read_installed_chrome, MANY_HINT,
)

log = get_logger(__name__)

_ICON_W = 108
_ICON_H = 78
_GLYPH = 40
_PICK_BORDER = "#3799fa"
_MIME = "application/x-marks-ids"
_DRAG_PX = 8
_MONOGRAM = (
    "#3B82F6", "#8B5CF6", "#EC4899", "#F97316",
    "#14B8A6", "#22C55E", "#EAB308", "#6366F1",
)
_HINT = "单击选中，Ctrl 多选，双击打开"
_FOLDER_COLOR = "#B45309"
_ROLE_ID = Qt.UserRole
_ROLE_SUB = Qt.UserRole + 1
_ROLE_COLOR = Qt.UserRole + 2
_ROLE_KIND = Qt.UserRole + 3


def _hue(text: str) -> str:
    value = 0
    for ch in text or "":
        value = (value * 33 + ord(ch)) & 0xFFFFFFFF
    return _MONOGRAM[value % len(_MONOGRAM)]


def _square_icon_button(glyph: str, tip: str) -> QPushButton:
    """路径行上的小图标按钮，高度与中按钮一致。"""
    button = apply_medium_button(QPushButton())
    button.setFixedSize(MEDIUM_BUTTON_H, MEDIUM_BUTTON_H)
    button.setStyleSheet("padding:0;min-width:%dpx;" % (MEDIUM_BUTTON_H - 2))
    button.setIconSize(QSize(18, 18))
    button.setIcon(make_glyph_icon(glyph, 18, tk("text")))
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.setCursor(Qt.PointingHandCursor)
    return button


class _ElideLabel(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def sizeHint(self):
        return QSize(0, QFontMetrics(self.font()).height() + 2)

    def minimumSizeHint(self):
        return self.sizeHint()

    def set_full(self, text: str):
        self._full = text or ""
        self._apply()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()

    def _apply(self):
        width = max(0, self.width())
        self.setText(QFontMetrics(self.font()).elidedText(self._full, Qt.ElideRight, width))


class _MarksModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def set_rows(self, rows: list):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            return 0
        return len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        row = self.rows[index.row()]
        if role == Qt.DisplayRole:
            return row["title"]
        if role == _ROLE_ID:
            return row["id"]
        if role == _ROLE_SUB:
            return row["subtitle"]
        if role == _ROLE_COLOR:
            return row["color"]
        if role == _ROLE_KIND:
            return row.get("kind") or "bookmark"
        if role == Qt.SizeHintRole:
            return QSize(_ICON_W, _ICON_H)
        if role == Qt.ToolTipRole:
            title = row["title"] or ""
            subtitle = row.get("subtitle") or ""
            return "%s\n%s" % (title, subtitle) if subtitle else title
        return None

    def id_at(self, row: int) -> str:
        if 0 <= row < len(self.rows):
            return self.rows[row]["id"]
        return ""

    def row_of(self, ident: str) -> int:
        for index, row in enumerate(self.rows):
            if row["id"] == ident:
                return index
        return -1


def _remove_rect(rect):
    return QRect(rect.right() - 26, rect.top() + 6, 22, 22)


class _MarksDelegate(QStyledItemDelegate):
    def __init__(self, page):
        super().__init__(page)
        self.page = page

    def sizeHint(self, option, index):
        return QSize(_ICON_W, _ICON_H)

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect.adjusted(4, 4, -4, -4)
        side = _GLYPH
        icon = QRect(rect.center().x() - side // 2, rect.top() + 6, side, side)
        title_rect = QRect(rect.left() + 2, icon.bottom() + 4, max(0, rect.width() - 4), 18)
        # 选中框只包住图标和名称，不把格子底部的空白画进去。
        plate_bottom = min(rect.bottom(), title_rect.bottom() + 4)
        plate = QRect(rect.left(), rect.top(), rect.width(), max(1, plate_bottom - rect.top() + 1))
        ident = index.data(_ROLE_ID)
        selected = ident in self.page._selected
        hover = index.row() == self.page.view.hover_row
        into = index.row() == self.page.view.into_row
        if selected or hover or into:
            border = _PICK_BORDER if (selected or into) else tk("accent")
            painter.setPen(QPen(QColor(border), 2 if (selected or into) else 1))
            painter.setBrush(QBrush(QColor(tk("panel_2"))))
            painter.drawRoundedRect(plate, 8, 8)
        if index.data(_ROLE_KIND) == "folder":
            widget = option.widget or self.page
            pixmap = widget.style().standardIcon(QStyle.SP_DirIcon).pixmap(side, side)
            painter.drawPixmap(icon, pixmap)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(index.data(_ROLE_COLOR) or _MONOGRAM[0])))
            painter.drawRoundedRect(icon, 8, 8)
            letter = (index.data(Qt.DisplayRole) or "?")[:1]
            painter.setPen(QColor("#FFFFFF"))
            letter_font = QFont("Microsoft YaHei")
            letter_font.setPixelSize(18)
            letter_font.setBold(True)
            painter.setFont(letter_font)
            painter.drawText(icon, Qt.AlignCenter, letter)
        font = QFont("Microsoft YaHei")
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(tk("text")))
        title = QFontMetrics(font).elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideRight, title_rect.width())
        painter.drawText(title_rect, Qt.AlignHCenter | Qt.AlignVCenter, title)
        boot = self.page._boot_for_sites
        if boot and boot.marks is self.page:
            hit = _remove_rect(option.rect)
            if self.page.view.remove_hover == index.row():
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(240, 82, 75, 65))
                painter.drawRoundedRect(hit, 5, 5)
            boot.remove_icon.paint(painter, hit.adjusted(3, 3, -3, -3))
        painter.restore()


class _MarksView(QListView):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.remove_hover = -1
        self.remove_press = None
        self.hover_row = -1
        self._press = None
        self._press_pos = None
        self._toggle = False
        self._dragged = False
        self.drop_line = None
        self.into_row = -1
        self._band = None
        self._band_origin = None
        self._band_base = []
        self.setMouseTracking(True)
        self.setViewMode(QListView.IconMode)
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setGridSize(QSize(_ICON_W, _ICON_H))
        self.setSpacing(0)
        self.setWordWrap(False)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        if hasattr(self, "setSelectionRectVisible"):
            self.setSelectionRectVisible(False)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setAcceptDrops(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        self.setMinimumHeight(0)

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(0, _ICON_H)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.drop_line:
            return
        left, top, width, height = self.drop_line
        painter = QPainter(self.viewport())
        painter.fillRect(left, top, width, height, QColor(tk("text")))
        painter.end()

    def mouseMoveEvent(self, event):
        index = self.indexAt(event.pos())
        row = index.row()
        remove = row if self._over_remove(index, event.pos()) else -1
        if remove != self.remove_hover:
            self.remove_hover = remove
            self.viewport().setCursor(Qt.PointingHandCursor if remove >= 0 else Qt.ArrowCursor)
            self.viewport().update()
        if row != self.hover_row:
            self.hover_row = row
            self.viewport().update()
        if self._band_origin is not None and (event.buttons() & Qt.LeftButton):
            if (event.pos() - self._band_origin).manhattanLength() >= _DRAG_PX:
                self._dragged = True
                self._update_band(event.pos())
            return
        if self._press_pos is not None and not self._dragged:
            if (event.pos() - self._press_pos).manhattanLength() >= _DRAG_PX:
                self._dragged = True
                self._toggle = False
                if self._press:
                    self.page._start_list_drag(self._press, event.pos() - self._press_pos)
                self._press_pos = None
        # 左键拖动由本视图画框选或拖图标，不交给列表自己的选框。
        if event.buttons() & Qt.LeftButton:
            return
        super().mouseMoveEvent(event)

    def _over_remove(self, index, pos):
        boot = self.page._boot_for_sites
        return (boot and boot.marks is self.page and index.isValid()
                and _remove_rect(self.visualRect(index)).contains(pos))

    def leaveEvent(self, event):
        self.remove_hover = -1
        self.viewport().unsetCursor()
        self.hover_row = -1
        self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        index = self.indexAt(event.pos())
        self.remove_press = None
        if self._over_remove(index, event.pos()):
            self.remove_press = index.data(_ROLE_ID)
            self._press_pos = None
            self._press = ""
            return
        self._press_pos = event.pos()
        self._dragged = False
        self._toggle = False
        boot = self.page._boot_for_sites
        if boot and boot._sel:
            self.page._commit_detail()
            boot._clear_selection()
        multi = bool(event.modifiers() & Qt.ControlModifier)
        if not index.isValid():
            self._press = ""
            self._band_origin = event.pos() if multi else None
            if multi:
                self._band_base = list(self.page._selected)
            else:
                self._band_base = []
                self.page._clear_list_selection()
            return
        self._band_origin = None
        ident = index.data(_ROLE_ID)
        self._press = ident
        if not multi:
            self.page._select_ids([ident])
            return
        if ident in self.page._selected:
            self._toggle = True
        else:
            self.page._add_selected(ident)

    def mouseReleaseEvent(self, event):
        if self.remove_press is not None:
            ident, self.remove_press = self.remove_press, None
            index = self.indexAt(event.pos())
            if (event.button() == Qt.LeftButton and self._over_remove(index, event.pos())
                    and index.data(_ROLE_ID) == ident):
                self.page._commit_detail()
                self.page._delete_ids([ident])
            return
        banding = self._band_origin is not None
        self._hide_band()
        if banding:
            self._toggle = False
            self._press = ""
            self._press_pos = None
            self._dragged = False
            return
        if self._toggle and not self._dragged and self._press:
            self.page._remove_selected(self._press)
        self._toggle = False
        self._press = ""
        self._press_pos = None

    def _hide_band(self):
        self._band_origin = None
        self._band_base = []
        if self._band is not None:
            self._band.hide()

    def _update_band(self, pos):
        rect = QRect(self._band_origin, pos).normalized()
        if self._band is None:
            self._band = QRubberBand(QRubberBand.Rectangle, self.viewport())
        self._band.setGeometry(rect)
        self._band.show()
        chosen = list(self._band_base)
        have = set(chosen)
        for ident in self._ids_in_rect(rect):
            if ident not in have:
                chosen.append(ident)
                have.add(ident)
        self.page._select_ids(chosen)

    def _ids_in_rect(self, rect):
        model = self.model()
        found = []
        if model is None:
            return found
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            if index.isValid() and self.visualRect(index).intersects(rect):
                ident = index.data(_ROLE_ID)
                if ident:
                    found.append(ident)
        return found

    def _drop_hit(self, event):
        index = self.indexAt(event.pos())
        if not index.isValid():
            return self.model().rowCount(), False, False
        rect = self.visualRect(index)
        local = event.pos().x() - rect.left()
        margin = max(10, rect.width() // 5)
        after = local >= rect.width() / 2
        into = (
            index.data(_ROLE_KIND) == "folder"
            and rect.width() > margin * 2
            and margin <= local <= rect.width() - margin
        )
        return index.row(), after, into

    def mouseDoubleClickEvent(self, event):
        self._toggle = False
        self._hide_band()
        index = self.indexAt(event.pos())
        if index.isValid() and not self._over_remove(index, event.pos()):
            self.page._activate(index.data(_ROLE_ID))

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(_MIME) and not self.page._query:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self.page._query or not event.mimeData().hasFormat(_MIME):
            self.drop_line = None
            self.into_row = -1
            event.ignore()
            self.viewport().update()
            return
        row, after, into = self._drop_hit(event)
        if into:
            self.drop_line = None
            self.into_row = row
        else:
            self.into_row = -1
            index = self.indexAt(event.pos())
            if index.isValid():
                rect = self.visualRect(index)
                left = rect.right() - 2 if after else rect.left()
                self.drop_line = (left, rect.top() + 10, 2, max(8, rect.height() - 20))
            else:
                self.drop_line = None
        event.acceptProposedAction()
        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.drop_line = None
        self.into_row = -1
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.drop_line = None
        self.into_row = -1
        self.viewport().update()
        if self.page._query:
            event.ignore()
            return
        row, after, into = self._drop_hit(event)
        self.page._drop_on_list(event.mimeData(), row, after, into)
        event.acceptProposedAction()


class _UrlEdit(QLineEdit):
    """网址和路径只显示一行，粘贴折行的网址时去掉换行符。"""

    def __init__(self):
        super().__init__()
        self.setMaxLength(2147483647)
        self.textEdited.connect(self._flatten)

    def _flatten(self, text):
        pos = self.cursorPosition()
        flat = text.replace("\r", "").replace("\n", "")
        if flat != text:
            self.setText(flat)
            self.setCursorPosition(pos - text[:pos].count("\r") - text[:pos].count("\n"))


class _DetailPane(QWidget):
    """开机常用左边。选中一条时直接改名称、网址和备注，不再单独占一行标题。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(0, 0)
        # 水平尺寸交给底栏的 7:3，不让标题和输入框的最小宽度把比例吃掉。
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.item_id = ""
        self.item_kind = ""
        self._filling = False
        self.commit_to = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.setSizeConstraint(QLayout.SetNoConstraint)
        card = make_card("MarksDetail")
        card.setMinimumSize(0, 0)
        inner = QVBoxLayout(card)
        inner.setContentsMargins(10, 8, 10, 8)
        inner.setSpacing(6)
        inner.setSizeConstraint(QLayout.SetNoConstraint)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setAccessibleName("选择摘要")
        self.body.setFrameShape(QFrame.NoFrame)
        self.body.setMinimumSize(0, 0)
        self.body.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.body.document().setDocumentMargin(2)
        # 全局输入框样式会再画一圈边框。没选中时的说明只留外层卡片。
        self.body.setStyleSheet(
            "QPlainTextEdit{background:transparent;border:none;padding:0;}"
            "QPlainTextEdit:focus{background:transparent;border:none;}"
        )
        self.form = QWidget()
        self.form.setMinimumSize(0, 0)
        self.form.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(4)
        form.setSizeConstraint(QLayout.SetNoConstraint)
        self.ed_name = QLineEdit()
        self.ed_url = _UrlEdit()
        self.ed_note = QLineEdit()
        self.ed_note.setPlaceholderText("添加备注")
        self.row_name, self.lbl_name = self._prefix_row("名称", self.ed_name)
        self.row_url, self.lbl_url = self._prefix_row("网址", self.ed_url)
        self.row_note, self.lbl_note = self._prefix_row("备注", self.ed_note)
        self.lbl_place = QLabel("")
        self.lbl_extra = QLabel("")
        for widget in (self.lbl_place, self.lbl_extra):
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.ed_name.editingFinished.connect(self._commit)
        self.ed_url.editingFinished.connect(self._commit)
        self.ed_note.editingFinished.connect(self._commit)
        form.addWidget(self.row_name)
        form.addWidget(self.row_url)
        form.addWidget(self.row_note)
        form.addWidget(self.lbl_place)
        form.addWidget(self.lbl_extra)
        form.addStretch(1)
        self.form.hide()
        inner.addWidget(self.body, 1)
        inner.addWidget(self.form, 1)
        lay.addWidget(card)
        self.set_text("选中一个网站后，这里显示名称、网址和备注。")

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(0, 160)

    def _prefix_row(self, caption: str, editor):
        """名称、网址、备注写在输入框前面，各占一行。宽度不能把底栏 7:3 撑开。"""
        host = QWidget()
        host.setMinimumWidth(0)
        host_policy = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        host_policy.setHeightForWidth(False)
        host.setSizePolicy(host_policy)
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.setSizeConstraint(QLayout.SetNoConstraint)
        label = QLabel(caption)
        label.setMinimumWidth(0)
        label.setFixedWidth(36)
        label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        editor.setAccessibleName(caption)
        editor.setMinimumWidth(0)
        editor_policy = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        editor_policy.setHeightForWidth(False)
        editor.setSizePolicy(editor_policy)
        row.addWidget(label, 0, Qt.AlignVCenter)
        row.addWidget(editor, 1)
        return host, label

    def editing(self) -> bool:
        # isVisible 还要求窗口已经显示。这里只看这块有没有被藏起来。
        return bool(self.item_id) and not self.form.isHidden()

    def _commit(self):
        if self._filling or not callable(self.commit_to):
            return
        self.commit_to()

    def set_text(self, text: str):
        self.show_summary(text)

    def show_summary(self, text: str):
        self._filling = True
        try:
            self.item_id = ""
            self.item_kind = ""
            self.form.hide()
            self.body.show()
            if self.body.toPlainText() != text:
                self.body.setPlainText(text)
        finally:
            self._filling = False

    def show_folder(self, ident: str, title: str, place: str, extra: str):
        self._filling = True
        try:
            self.item_id = ident
            self.item_kind = "folder"
            self.body.hide()
            self.form.show()
            self.row_name.show()
            self.ed_name.setText(title)
            self.row_url.hide()
            self.row_note.hide()
            self.lbl_place.setText(place)
            self.lbl_place.show()
            self.lbl_extra.setText(extra)
            self.lbl_extra.show()
        finally:
            self._filling = False

    def show_mark(self, ident: str, title: str, url: str, note: str, place: str):
        self._filling = True
        try:
            self.item_id = ident
            self.item_kind = "bookmark"
            self.lbl_url.setText("网址")
            self.ed_url.setAccessibleName("网址")
            self.ed_url.setReadOnly(False)
            self.ed_url.setPlaceholderText("输入网址")
            self.body.hide()
            self.form.show()
            self.row_name.show()
            self.ed_name.setText(title)
            self.row_url.show()
            self.ed_url.setText(url or "")
            self.ed_url.setCursorPosition(0)
            self.row_note.show()
            self.ed_note.setText(note)
            self.lbl_place.setText(place)
            self.lbl_place.show()
            self.lbl_extra.hide()
        finally:
            self._filling = False

    def show_boot(self, ident, title, url, note="", kind="boot"):
        self.show_mark(ident, title, url, note, "")
        self.item_kind = kind
        self.lbl_place.hide()
        if kind in ("dirs", "apps", "favorite"):
            self.lbl_url.setText("路径")
            self.ed_url.setAccessibleName("路径")
            self.ed_url.setPlaceholderText("输入完整路径")


class _SitesHost(QWidget):
    """开机网站区。高度不跟宽度变，避免把主窗口撑高。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(0, 180)


class _PathBar(QWidget):
    """当前目录、回退和向上、复制剪切粘贴。按钮固定，中间的路径按进入的文件夹重画。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(32)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(4)
        self.btn_back = QPushButton("回退")
        self.btn_up = QPushButton("向上")
        self.crumbs = QWidget()
        self.crumbs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.crumbs_lay = QHBoxLayout(self.crumbs)
        self.crumbs_lay.setContentsMargins(2, 0, 2, 0)
        self.crumbs_lay.setSpacing(0)
        self.btn_copy = QPushButton("复制")
        self.btn_cut = QPushButton("剪切")
        self.btn_paste = QPushButton("粘贴")
        for button in (self.btn_back, self.btn_up, self.btn_copy, self.btn_cut, self.btn_paste):
            apply_medium_button(button)
        self.btn_restore = _square_icon_button("↺", "恢复选中")
        self.btn_undo = _square_icon_button("↶", "撤销")
        self.lay.addWidget(self.btn_back)
        self.lay.addWidget(self.btn_up)
        self.lay.addWidget(self.crumbs, 1)
        self.lay.addWidget(self.btn_copy)
        self.lay.addWidget(self.btn_cut)
        self.lay.addWidget(self.btn_paste)
        self.lay.addWidget(self.btn_restore)
        self.lay.addWidget(self.btn_undo)

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 32)

    def sizeHint(self):
        return QSize(0, 32)


class _AddForm(InlineForm):
    def __init__(self, parent, url=""):
        super().__init__(parent)
        self.setWindowTitle("添加收藏")
        layout = QVBoxLayout(self)
        self.ed_name = QLineEdit()
        self.ed_url = QLineEdit(url)
        self.ed_note = QPlainTextEdit()
        self.ed_note.setFixedHeight(72)
        self.ed_note.document().setDocumentMargin(2)  # 对齐同表单 QLineEdit 的文字起点
        for label, widget in (("名称", self.ed_name), ("网址", self.ed_url), ("备注", self.ed_note)):
            layout.addWidget(QLabel(label))
            layout.addWidget(widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        return self.ed_name.text(), self.ed_url.text(), self.ed_note.toPlainText()


class _MoveForm(InlineForm):
    def __init__(self, parent, store: MarksStore, blocked: set):
        super().__init__(parent)
        self.setWindowTitle("移动到")
        self.store = store
        layout = QVBoxLayout(self)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setDragDropMode(QAbstractItemView.NoDragDrop)
        root = QTreeWidgetItem(["根目录"])
        root.setData(0, Qt.UserRole, "")
        self.tree.addTopLevelItem(root)
        self._fill(root, "", blocked)
        root.setExpanded(True)
        self.tree.setCurrentItem(root)
        layout.addWidget(self.tree)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("移动")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _fill(self, parent_item, parent_id, blocked):
        for folder in self.store.child_folders(parent_id):
            item = QTreeWidgetItem([folder["title"]])
            item.setData(0, Qt.UserRole, folder["id"])
            if folder["id"] in blocked:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            parent_item.addChild(item)
            self._fill(item, folder["id"], blocked)

    def target(self) -> str:
        item = self.tree.currentItem()
        if item is None or not (item.flags() & Qt.ItemIsEnabled):
            return None
        return item.data(0, Qt.UserRole) or ""


class _EmptyLabel(QLabel):
    """空状态说明。只占两行，高度不跟着宽度变，避免把主窗口越撑越高。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(self._height())

    def _height(self):
        return QFontMetrics(self.font()).lineSpacing() * 2 + 8

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, self._height())

    def sizeHint(self):
        return self.minimumSizeHint()

    def showEvent(self, event):
        super().showEvent(event)
        height = self._height()
        if self.height() != height:
            self.setFixedHeight(height)


class PageMarks(QWidget):
    # 空状态标签若按宽度换行，整页 hasHeightForWidth 会变成真。
    # 拖窄窗口时 Qt 用一个瞬时的窄宽度把高度算得很大，并且不再收回，窗口就缩不小。
    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(960, 640)

    def heightForWidth(self, width):
        return self.sizeHint().height()

    def showEvent(self, event):
        super().showEvent(event)
        # 顶层显示时，默认约束会把布局高度写进 minimumSize，之后只能变高。
        if self.minimumWidth() or self.minimumHeight():
            self.setMinimumSize(0, 0)
        self._fit_row_buttons()
        self._adopt_boot_sites_from_window()

    def __init__(self, parent=None, store_path=None):
        super().__init__(parent)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        apply_transparent_surface(self, "PageMarks")
        self.store = MarksStore(store_path) if store_path else MarksStore()
        self._dirty_cb = None
        self._last_folder = ""
        self._import_mode = "into_current"
        self._expanded = []
        self._selected = []
        self._sel_undo = []
        self._query = ""
        self._note_id = ""
        self._note_lock = False
        self._detail_lock = False
        self._detail_owner = "marks"
        self._boot_for_sites = None
        self._history = []
        self._clip = None
        self._adopting_sites = False
        self._build()
        self.detail.commit_to = self._commit_detail
        self.ed_search.installEventFilter(self)
        self.view.installEventFilter(self)
        theme.changed.connect(self._on_theme)
        self._set_status(_HINT)

    def set_prefs_dirty_callback(self, fn) -> None:
        self._dirty_cb = fn

    def export_settings(self) -> dict:
        self._commit_note()
        self.store.flush_if_dirty()
        mode = self._import_mode if self._import_mode in ("into_current", "new_folder") else "into_current"
        return {
            "last_folder": self._last_folder if self._last_folder in self.store.folder_ids() or self._last_folder == "" else "",
            "import_mode": mode,
            "expanded": [item for item in self._expanded if item in self.store.folder_ids()][:200],
        }

    def apply_settings(self, data: dict) -> None:
        if self.store.loaded:
            return
        self.store.load()
        self._apply_section(data if isinstance(data, dict) else {})
        self._refresh()

    def reload_from_disk(self, marks: dict) -> None:
        """marks 是 user.txt 的 marks 段，不是整份用户文件。"""
        if not isinstance(marks, dict):
            marks = {}
        self._commit_note()
        self.store.reload()
        if self._boot_for_sites and self._boot_for_sites.marks is self:
            self._boot_for_sites._steps.clear()
            self._boot_for_sites._sync_undo()
        self._selected = []
        self._sel_undo = []
        self._history = []
        self._clip = None
        self._apply_section(marks)
        self._refresh()

    def on_enter(self) -> None:
        if not self.store.loaded:
            self.store.load()
        self._fill_list()
        self._adopt_boot_sites_from_window()

    def adopt_boot_sites(self, boot) -> None:
        """把开机员的网站卡片挂到本页下方。数据仍留在开机员。"""
        self._boot_for_sites = boot
        if boot is not None:
            boot.on_site_detail = self._show_boot_site
        section = getattr(boot, "card_sites", None)
        if not isinstance(section, dict):
            return
        card = section.get("card")
        if card is None or card.parentWidget() is self.boot_sites_host:
            if card is not None:
                card.show()
            if boot is not None and hasattr(boot, "_emit_site_detail"):
                boot._emit_site_detail()
            return
        card.setParent(self.boot_sites_host)
        self.boot_sites_lay.addWidget(card, 1)
        card.setMinimumSize(0, 0)
        scroll = section.get("scroll")
        if scroll is not None:
            scroll.setMinimumHeight(0)
        card.show()
        if hasattr(boot, "_emit_site_detail"):
            boot._emit_site_detail()

    def _adopt_boot_sites_from_window(self) -> None:
        """开机员是晚建的。先点开本页时也要把它建出来，下面的网站区才有内容。"""
        if self._adopting_sites or (self._boot_for_sites and self._boot_for_sites.marks is self):
            return
        self._adopting_sites = True
        try:
            window = self.window()
            ensure = getattr(window, "_ensure_page", None)
            if callable(ensure):
                try:
                    ensure("boot")
                except Exception:
                    log.exception("打开网站收藏夹时准备开机员失败")
            boot = getattr(window, "page_boot", None)
            if boot is not None:
                self.adopt_boot_sites(boot)
        finally:
            self._adopting_sites = False

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and obj is not self.ed_search:
            if self._handle_key(event):
                return True
        return super().eventFilter(obj, event)

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(PAGE_ROW_GAP)
        self.btn_add = add_icon_button(QPushButton(), "添加网站", folder_style=True)
        self.btn_add.clicked.connect(self._add)
        self.btn_folder = self._button("新建文件夹", self._new_folder)
        self.btn_rename = self._button("改名", self._rename)
        self.btn_delete = self._button("删除", self._delete)
        self.btn_open = self._button("打开选中", self._open_selected)
        mark_action(self.btn_open)
        self.btn_import = self._button("导入", self._import)
        self.btn_export = self._button("导出", self._export)
        self.lbl_status = _ElideLabel(_HINT)
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("搜索名称、网址或备注")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setAccessibleName("搜索网站")
        self.ed_search.setFixedHeight(32)
        self.search_icon = self.ed_search.addAction(QIcon(), QLineEdit.LeadingPosition)
        self.search_icon.triggered.connect(lambda: self.ed_search.setFocus())
        self.btn_folder.setIcon(QIcon(tool_icon("folder", 16)))
        self.btn_folder.setIconSize(QSize(16, 16))
        self.btn_add.setAccessibleName("添加网站")
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(50)
        self._search_timer.timeout.connect(self._apply_search)
        self.ed_search.textChanged.connect(self._arm_search)
        self.toolbar = make_card("MarksToolbar")
        top = QVBoxLayout(self.toolbar)
        top.setContentsMargins(12, 10, 12, 10)
        top.setSpacing(9)
        self.search_row = search_row = QHBoxLayout()
        search_row.setSpacing(6)
        search_row.addWidget(self.ed_search, 1)
        search_row.addSpacing(6)
        for action in (self.btn_import, self.btn_export):
            search_row.addWidget(action)
        top.addLayout(search_row)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        for action in (self.btn_add, self.btn_folder, self.btn_open, self.btn_rename, self.btn_delete):
            actions.addWidget(action)
        self.lbl_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        actions.addWidget(self.lbl_status, 1)
        top.addLayout(actions)
        root.addWidget(self.toolbar)

        card = make_card("MarksList")
        card_layout = QVBoxLayout(card)
        self.path_bar = _PathBar()
        self.btn_back = self.path_bar.btn_back
        self.btn_up = self.path_bar.btn_up
        self.btn_copy = self.path_bar.btn_copy
        self.btn_cut = self.path_bar.btn_cut
        self.btn_paste = self.path_bar.btn_paste
        self.btn_restore = self.path_bar.btn_restore
        self.btn_undo = self.path_bar.btn_undo
        self.btn_undo.setToolTip("撤销上一步整理（Ctrl+Z）")
        self.btn_back.clicked.connect(self._go_back)
        self.btn_up.clicked.connect(self._go_up)
        self.btn_copy.clicked.connect(self._copy_items)
        self.btn_cut.clicked.connect(self._cut_items)
        self.btn_paste.clicked.connect(self._paste_items)
        self.btn_restore.clicked.connect(self._restore_selected)
        self.btn_undo.clicked.connect(self._undo)
        self.btn_back.setToolTip("回到刚才的文件夹")
        self.btn_up.setToolTip("到上一层文件夹")
        self._path_text = "根目录"
        card_layout.addWidget(self.path_bar)
        self.model = _MarksModel(self)
        self.view = _MarksView(self)
        self.view.setMinimumHeight(0)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.view.setModel(self.model)
        self.view.setItemDelegate(_MarksDelegate(self))
        self.lbl_empty = _EmptyLabel()
        card_layout.addWidget(self.view, 1)
        card_layout.addWidget(self.lbl_empty)
        card.setMinimumHeight(0)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.boot_sites_host = _SitesHost()
        self.boot_sites_lay = QVBoxLayout(self.boot_sites_host)
        self.boot_sites_lay.setContentsMargins(0, 0, 0, 0)
        self.boot_sites_lay.setSpacing(0)
        self.boot_sites_lay.setSizeConstraint(QLayout.SetNoConstraint)
        self.detail = _DetailPane()
        self.bottom = bottom = QWidget()
        bottom.setMinimumSize(0, 0)
        bottom.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        bottom_lay = QHBoxLayout(bottom)
        bottom_lay.setContentsMargins(0, 0, 0, 0)
        bottom_lay.setSpacing(PAGE_COLUMN_GAP)
        bottom_lay.setSizeConstraint(QLayout.SetNoConstraint)
        bottom_lay.addWidget(self.detail, 7)
        bottom_lay.addWidget(self.boot_sites_host, 3)
        root.addWidget(card, 2)
        root.addWidget(bottom, 1)
        # 默认约束在显示时会把布局最小高度盖到本页上，主窗口就缩不小。
        root.setSizeConstraint(QLayout.SetNoConstraint)
        card_layout.setSizeConstraint(QLayout.SetNoConstraint)
        self.setMinimumSize(0, 0)
        self._style_group_labels()
        self._style_icon_buttons()
        self._fit_row_buttons()
        self._sync_buttons()

    def use_shared_toolbar(self):
        """合并页的对象操作和状态在上方，网站页只保留一行专用工具。"""
        for widget in (self.btn_open, self.btn_rename, self.btn_delete, self.lbl_status):
            widget.hide()
        self.btn_undo.hide()
        self.search_row.insertWidget(0, self.btn_add)
        self.search_row.insertWidget(1, self.btn_folder)
        self.toolbar.layout().setSpacing(0)
        # 三行顶对齐，底部为网站所在位置保留一行，切换选中项时不改变高度。
        detail = self.detail
        for field in (detail.ed_name, detail.ed_url, detail.ed_note):
            field.setFixedHeight(29)
            field.setStyleSheet("""
                QLineEdit { padding:0 8px; min-height:27px; max-height:27px; background:rgba(135,145,165,22);
                    border:1px solid rgba(135,145,165,55); border-radius:6px; }
                QLineEdit:focus {border:1px solid #3799fa; background:rgba(55,153,250,20);}
            """)
        detail.lbl_place.setFixedHeight(18)
        self.bottom.setFixedHeight(3 * 29 + 3 * detail.form.layout().spacing() + 18 + 33)

    def _button(self, text, slot):
        button = apply_medium_button(QPushButton(text))
        button.clicked.connect(slot)
        return button

    def _style_group_labels(self):
        from styles.style_all import restyle_card_frame
        restyle_card_frame(self.toolbar)
        pix = QPixmap(36, 36)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(tk("text_mut")), 3, Qt.SolidLine, Qt.RoundCap))
        painter.drawEllipse(5, 5, 19, 19)
        painter.drawLine(22, 22, 31, 31)
        painter.end()
        pix.setDevicePixelRatio(2)
        self.search_icon.setIcon(QIcon(pix))
        self.btn_delete.setStyleSheet(
            "QPushButton{padding:0 8px;border-radius:7px;}"
            "QPushButton:enabled:hover{background:rgba(239,68,68,36);color:#f87171;}"
        )
        field = "color:%s;background:transparent;" % tk("text")
        for label in (self.detail.lbl_name, self.detail.lbl_url, self.detail.lbl_note):
            label.setStyleSheet(field)

    def _style_icon_buttons(self):
        color = tk("text")
        pix = QPixmap(36, 36)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(color), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawArc(6, 6, 24, 24, 180 * 16, 300 * 16)
        painter.drawLine(6, 18, 5, 9)
        painter.drawLine(6, 18, 14, 15)
        painter.end()
        pix.setDevicePixelRatio(2)
        boot_button(self.btn_restore, square=True)
        self.btn_restore.setIcon(QIcon(pix))
        self.btn_undo.setIcon(make_glyph_icon("↶", 18, color))

    def _fit_row_buttons(self):
        """第一排不跟着布局变窄，左右留出文字边距，避免汉字被切掉。"""
        for button in (
            self.btn_folder, self.btn_rename, self.btn_delete,
            self.btn_open, self.btn_import, self.btn_export,
            self.btn_back, self.btn_up, self.btn_copy, self.btn_cut, self.btn_paste,
        ):
            button.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            advance = QFontMetrics(button.font()).horizontalAdvance(button.text())
            # 给两组标题图标留出空间，窄窗口下仍保留每侧 10px 的文字边距。
            boot_button(button)
            button.setMinimumWidth(advance + 20 + (20 if not button.icon().isNull() else 0))

    def _mark(self):
        boot = self._boot_for_sites
        if boot and boot.marks is self and self.store.can_undo():
            boot._remember("marks", self.store._undo)
            self.store._undo = None
        if callable(self._dirty_cb):
            self._dirty_cb()

    def _apply_section(self, data: dict):
        mode = data.get("import_mode")
        self._import_mode = mode if mode in ("into_current", "new_folder") else "into_current"
        folders = self.store.folder_ids()
        expanded = data.get("expanded") if isinstance(data.get("expanded"), list) else []
        self._expanded = [str(item) for item in expanded if str(item) in folders][:200]
        last = str(data.get("last_folder") or "")
        self._last_folder = last if last in folders else ""

    def _set_status(self, text: str, ok=True, warn=False, tip=""):
        if warn:
            color = tk("warn")
        elif ok:
            color = tk("ok") if text != _HINT else tk("text")
        else:
            color = tk("err")
        boot = self._boot_for_sites
        label = boot.lbl_status if boot and boot.marks is self else self.lbl_status
        label.set_full(text)
        label.setToolTip(tip or text)
        label.setStyleSheet("background:transparent;border:none;font-size:12px;color:%s;" % (tk("text_mut") if text == _HINT else color))

    def _on_theme(self):
        self._style_group_labels()
        self._style_icon_buttons()
        self._fit_row_buttons()
        self._set_path()
        self.view.viewport().update()

    def _refresh(self):
        self._fill_list()
        self._sync_buttons()

    def path_text(self) -> str:
        return self._path_text

    def _enter(self, ident: str, remember: bool = True):
        if ident and ident not in self.store.folder_ids():
            ident = ""
        target = ident or ""
        previous = self._last_folder or ""
        if remember and target != previous:
            self._history.append(previous)
            if len(self._history) > 40:
                del self._history[:-40]
        if self._query:
            self.ed_search.blockSignals(True)
            self.ed_search.clear()
            self.ed_search.blockSignals(False)
            self._query = ""
        self._last_folder = ident or ""
        self._selected = []
        self._sel_undo = []
        self._mark()
        self._fill_list()
        self._sync_buttons()

    def _activate(self, ident: str):
        node = self.store.get(ident) or {}
        if node.get("kind") == "folder":
            self._enter(ident)
            return
        self._open_ids([ident])

    def _go_back(self):
        if not self._history:
            return
        self._enter(self._history.pop(), remember=False)

    def _go_up(self):
        if not self._last_folder:
            return
        node = self.store.get(self._last_folder) or {}
        self._enter(node.get("parent") or "")

    def _set_path(self):
        lay = self.path_bar.crumbs_lay
        while lay.count():
            item = lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        chain = []
        current = self._last_folder
        seen = set()
        while current and current not in seen:
            seen.add(current)
            node = self.store.get(current)
            if not node or node.get("kind") != "folder":
                break
            chain.append((current, node.get("title") or "未命名文件夹"))
            current = node.get("parent") or ""
        chain.reverse()
        parts = [("", "根目录")] + chain
        self._path_text = " / ".join(title for _ident, title in parts)
        for index, (ident, title) in enumerate(parts):
            if index:
                slash = QLabel("/")
                slash.setStyleSheet("color:%s;background:transparent;" % tk("text_mut"))
                lay.addWidget(slash)
            current = ident == (self._last_folder or "")
            shown = title if len(title) <= 12 else title[:11] + "…"
            button = QPushButton(shown)
            button.setFlat(True)
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumWidth(0)
            button.setFixedHeight(24)
            button.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            button.setToolTip(title)
            color = tk("text") if current else tk("accent")
            weight = "700" if current else "400"
            button.setStyleSheet(
                "QPushButton{border:none;background:transparent;color:%s;font-weight:%s;padding:0 2px;}"
                "QPushButton:disabled{color:%s;}" % (color, weight, tk("text"))
            )
            if current:
                button.setEnabled(False)
            else:
                button.clicked.connect(lambda _=False, folder=ident: self._enter(folder))
            lay.addWidget(button)
        lay.addStretch(1)

    def _list_selected(self) -> list:
        visible = {self.model.id_at(row) for row in range(self.model.rowCount())}
        return [ident for ident in self._selected if ident in visible]

    def _split_selected(self):
        marks = []
        folders = []
        for ident in self._list_selected():
            kind = (self.store.get(ident) or {}).get("kind")
            if kind == "folder":
                folders.append(ident)
            elif kind == "bookmark":
                marks.append(ident)
        return marks, folders

    def _fill_list(self):
        if self._last_folder and self._last_folder not in self.store.folder_ids():
            self._last_folder = ""
        if self._query:
            rows = []
            for node in self.store.search(self._query):
                path = node.get("path") or ""
                subtitle = "%s · %s" % (path, node["url"]) if path else node["url"]
                rows.append(self._row(node, subtitle))
            empty = "没有符合的收藏。" if not rows else ""
        else:
            rows = []
            for folder in self.store.child_folders(self._last_folder):
                bookmarks, children = self.store.subtree_counts(folder["id"])
                if bookmarks and children:
                    subtitle = "文件夹 · %d 个网址，%d 个子文件夹" % (bookmarks, children)
                elif bookmarks:
                    subtitle = "文件夹 · %d 个网址" % bookmarks
                else:
                    subtitle = "文件夹"
                rows.append(self._row(folder, subtitle, "folder"))
            for node in self.store.direct_bookmarks(self._last_folder):
                rows.append(self._row(node, node["url"]))
            if self.store.bookmark_count() == 0 and self.store.folder_count() == 0:
                empty = "还没有收藏。点「添加」填写网址，或点「导入」带入浏览器书签。"
            elif not rows:
                empty = "这里还没有内容。可以添加网址，或新建文件夹。"
            else:
                empty = ""
        self.model.set_rows(rows)
        self.lbl_empty.setText(empty)
        self.lbl_empty.setVisible(bool(empty))
        self.view.drop_line = None
        self.view.into_row = -1
        self.view.viewport().update()
        self._set_path()
        if self._selected and set(self._list_selected()) != set(self._selected):
            self._select_ids(self._list_selected())
        self._load_note()

    def _row(self, node: dict, subtitle: str, kind: str = "bookmark") -> dict:
        color = _FOLDER_COLOR if kind == "folder" else _hue(node.get("url") or node.get("title") or "")
        return {
            "id": node["id"],
            "title": node["title"],
            "subtitle": subtitle,
            "color": color,
            "kind": kind,
        }

    def _arm_search(self, _text=""):
        self._search_timer.start()

    def _apply_search(self):
        self._query = self.ed_search.text().strip().lower()
        self._fill_list()

    def _sync_buttons(self):
        marks, folders = self._split_selected()
        one_mark = len(marks) == 1 and not folders
        one_folder = len(folders) == 1 and not marks
        self.btn_rename.setEnabled(one_mark or one_folder)
        self.btn_delete.setEnabled(bool(marks or folders))
        picked = self._selected_roots()
        self.btn_copy.setEnabled(bool(picked))
        self.btn_cut.setEnabled(bool(picked))
        self.btn_back.setEnabled(bool(self._history))
        self.btn_up.setEnabled(bool(self._last_folder))
        self.btn_open.setText("打开选中")
        self.btn_open.setEnabled(bool(marks))
        self.btn_restore.setEnabled(not marks and len(self._sel_undo) > 1)
        self.btn_undo.setEnabled(self.store.can_undo())
        boot = self._boot_for_sites
        if boot and boot.marks is self:
            boot._sync_actions()
        self._show_detail()

    def _select_ids(self, ids: list) -> None:
        chosen = []
        seen = set()
        for ident in ids:
            if ident and ident not in seen:
                seen.add(ident)
                chosen.append(ident)
        if chosen == self._selected:
            return
        self._selected = chosen
        self.view.viewport().update()
        self._sync_buttons()
        self._load_note()

    def _add_selected(self, ident: str):
        if ident and ident not in self._selected:
            self._selected.append(ident)
        self.view.viewport().update()
        self._sync_buttons()
        self._load_note()

    def _remove_selected(self, ident: str):
        self._selected = [item for item in self._selected if item != ident]
        self.view.viewport().update()
        self._sync_buttons()
        self._load_note()

    def _clear_list_selection(self):
        marks = self._list_selected()
        if len(marks) > 1:
            self._sel_undo = list(marks)
        self._selected = [item for item in self._selected if item not in set(marks)]
        self.view.viewport().update()
        self._sync_buttons()
        self._load_note()

    def _handle_key(self, event) -> bool:
        ctrl = bool(event.modifiers() & Qt.ControlModifier)
        key = event.key()
        if ctrl and key == Qt.Key_Z:
            self._undo()
            return True
        if ctrl and key == Qt.Key_F:
            self.ed_search.setFocus()
            return True
        if ctrl and key == Qt.Key_C:
            self._copy_items()
            return True
        if ctrl and key == Qt.Key_X:
            self._cut_items()
            return True
        if ctrl and key == Qt.Key_V:
            self._paste_items()
            return True
        if key == Qt.Key_Delete:
            self._delete()
            return True
        if key == Qt.Key_F2:
            self._rename()
            return True
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._open_selected()
            return True
        return False

    def _load_note(self):
        return

    def _commit_note(self):
        self._commit_detail()

    def _commit_detail(self):
        if self._detail_lock or self.detail._filling or not self.detail.editing():
            return
        ident = self.detail.item_id
        kind = self.detail.item_kind
        name = self.detail.ed_name.text()
        if kind in ("dirs", "apps", "favorite"):
            boot = self._boot_for_sites
            items = boot._sites if kind == "favorite" else boot._pool_for(kind)
            item = next((x for x in items if x["id"] == ident), None)
            if item is None:
                return
            try:
                boot.update_local_fields("sites" if kind == "favorite" else kind, ident, name,
                                         self.detail.ed_url.text(), self.detail.ed_note.text().strip())
            except ValueError as exc:
                boot._set_status(str(exc), ok=False)
            for editor, value in ((self.detail.ed_name, item["name"]),
                                  (self.detail.ed_url, boot.item_address(item)),
                                  (self.detail.ed_note, item.get("note", ""))):
                if editor.text() != value:
                    editor.setText(value)
            return
        if kind == "boot":
            self._commit_boot_site(ident, name)
            return
        try:
            if kind == "folder":
                changed = self.store.update_item(ident, name)
            else:
                changed = self.store.update_item(
                    ident, name, self.detail.ed_url.text(), self.detail.ed_note.text(),
                )
        except ValueError as exc:
            self._set_status(str(exc), ok=False)
            return
        if not changed:
            return
        self._detail_lock = True
        try:
            node = self.store.get(ident) or {}
            if kind == "bookmark":
                self.detail._filling = True
                clean = node.get("url") or ""
                note = node.get("note") or ""
                if self.detail.ed_url.text() != clean:
                    self.detail.ed_url.setText(clean)
                if self.detail.ed_note.text() != note:
                    self.detail.ed_note.setText(note)
                titled = node.get("title") or ""
                if self.detail.ed_name.text() != titled:
                    self.detail.ed_name.setText(titled)
                self.detail._filling = False
            self._fill_list()
            self.btn_undo.setEnabled(True)
        finally:
            self._detail_lock = False
            self.detail._filling = False
        self._mark()
        self._set_status("已保存。")

    def _commit_boot_site(self, ident: str, name: str):
        """左边改的是开机常用时，写回开机员的网站列表，不写 marks.json。"""
        boot = self._boot_for_sites
        if boot is None or not hasattr(boot, "update_site_fields"):
            return
        status = boot._set_status if boot.marks is self and boot.tabs.currentWidget() is boot.local else self._set_status
        try:
            changed = boot.update_site_fields(ident, name, self.detail.ed_url.text(),
                                              self.detail.ed_note.text())
        except ValueError as exc:
            status(str(exc), ok=False)
            return
        if not changed:
            return
        self._detail_lock = True
        try:
            item = next((x for x in boot._sites if x.get("id") == ident), None) or {}
            self.detail._filling = True
            titled = item.get("name") or ""
            clean = item.get("url") or ""
            if self.detail.ed_name.text() != titled:
                self.detail.ed_name.setText(titled)
            if self.detail.ed_url.text() != clean:
                self.detail.ed_url.setText(clean)
        finally:
            self._detail_lock = False
            self.detail._filling = False
        status("已保存。")

    def _mutate(self, action):
        self._commit_note()
        try:
            action()
        except ValueError as exc:
            self._set_status(str(exc), ok=False)
            return False
        except OSError:
            log.exception("写入收藏库失败")
            self._set_status("没有写到磁盘，请查看日志。", ok=False)
            return False
        self._refresh()
        self._mark()
        return True

    def _add(self):
        self._open_add("")

    def _paste_url(self):
        from PyQt5.QtWidgets import QApplication
        text = QApplication.clipboard().text() or ""
        lines = [line.strip() for line in text.replace("\r\n", "\n").split("\n")]
        filled = [line for line in lines if line]
        if len(filled) != 1 or not normalize_http_url(filled[0]):
            self._set_status("剪贴板里不是一条网址。", ok=False)
            return
        self._open_add(filled[0])

    def _selected_roots(self) -> list:
        selected = set(self._list_selected())
        roots = []
        for ident in self._list_selected():
            parent = (self.store.get(ident) or {}).get("parent") or ""
            nested = False
            seen = set()
            while parent and parent not in seen:
                if parent in selected:
                    nested = True
                    break
                seen.add(parent)
                parent = (self.store.get(parent) or {}).get("parent") or ""
            if not nested:
                roots.append(ident)
        return roots

    def _snapshot(self, ident: str):
        node = self.store.nodes.get(ident)
        if not node:
            return None
        if node.get("kind") == "bookmark":
            return {
                "kind": "bookmark",
                "title": node.get("title") or "",
                "url": node.get("url") or "",
                "note": node.get("note") or "",
            }
        children = []
        for child in self.store.kids.get(ident, []):
            snap = self._snapshot(child)
            if snap:
                children.append(snap)
        return {"kind": "folder", "title": node.get("title") or "", "children": children}

    def _copy_items(self):
        self._commit_note()
        roots = self._selected_roots()
        if not roots:
            self._set_status("先选中要复制的内容。", ok=False)
            return
        nodes = [snap for snap in (self._snapshot(ident) for ident in roots) if snap]
        if not nodes:
            return
        self._clip = {"mode": "copy", "nodes": nodes, "ids": list(roots)}
        self._set_status("已复制。")

    def _cut_items(self):
        self._commit_note()
        roots = self._selected_roots()
        if not roots:
            self._set_status("先选中要剪切的内容。", ok=False)
            return
        nodes = [snap for snap in (self._snapshot(ident) for ident in roots) if snap]
        if not nodes:
            return
        self._clip = {"mode": "cut", "nodes": nodes, "ids": list(roots)}
        self._set_status("已剪切。")

    def _paste_items(self):
        clip = self._clip
        if clip and clip.get("mode") == "cut":
            ids = [ident for ident in clip.get("ids") or [] if ident in self.store.nodes]

            def go():
                if not ids:
                    self._clip = None
                    self._set_status("剪切的内容已经不在了。", ok=False)
                    return
                self.store.move(ids, self._last_folder, None)
                self._clip = None
                self._set_status("已粘贴。")

            self._mutate(go)
            return
        if clip and clip.get("mode") == "copy":
            try:
                added, _skipped, folders = self.store.paste_copies(
                    self._last_folder, clip.get("nodes") or [],
                )
            except OSError:
                log.exception("写入收藏库失败")
                self._set_status("没有写到磁盘，请查看日志。", ok=False)
                return
            if added or folders:
                self._refresh()
                self._mark()
                self._set_status("已粘贴。")
            else:
                self._set_status("没有新的内容。", warn=True)
            return
        self._paste_url()

    def _open_add(self, url: str):
        form = _AddForm(self, url)
        form.present(lambda: self._save_add(*form.values()), form.ed_name if url else form.ed_url)

    def _save_add(self, name, raw, note):
        if not normalize_http_url(raw):
            self._set_status("只接受 http 和 https 网址。", ok=False)
            return False

        def go():
            node = self.store.add_bookmark(self._last_folder, name, raw, note)
            self._selected = [node["id"]]
            self._say_added("已添加收藏。")

        return self._mutate(go)

    def _say_added(self, text: str):
        if self.store.bookmark_count() >= MANY_HINT:
            text += "收藏已经很多，搜索仍可用，但不建议再加。"
        self._set_status(text)

    def _new_folder(self):
        edit_text(self, "新建文件夹", "新建文件夹", self._save_folder)

    def _save_folder(self, name):
        if not name:
            self._set_status("显示名称不能为空。", ok=False)
            return False

        def go():
            node = self.store.add_folder(self._last_folder, name)
            self._last_folder = node["parent"]
            self._expanded = (self._expanded + [node["id"]])[:200]
            self._set_status("已新建文件夹。")

        return self._mutate(go)

    def _rename(self):
        if self.detail.editing():
            self.detail.ed_name.setFocus()
            self.detail.ed_name.selectAll()

    def _delete(self):
        marks, folders = self._split_selected()
        if not marks and not folders:
            return
        self._delete_ids(folders + marks)

    def _delete_ids(self, targets):
        def go():
            self.store.delete(targets)
            self._selected = []
            if self._last_folder not in self.store.folder_ids():
                self._last_folder = ""
            self._set_status("已删除。")

        self._mutate(go)

    def _move(self):
        marks, folders = self._split_selected()
        ids = folders + marks
        if not ids:
            return
        blocked = set()
        for ident in folders:
            blocked.add(ident)
            self._block_descendants(ident, blocked)
        form = _MoveForm(self, self.store, blocked)
        form.present(lambda: self._move_to(ids, form.target()), form.tree)

    def _move_to(self, ids, target):
        if target is None:
            return False

        def go():
            self.store.move(ids, target, None)
            self._set_status("已移动。")

        return self._mutate(go)

    def _block_descendants(self, ident: str, blocked: set):
        for folder in self.store.child_folders(ident):
            blocked.add(folder["id"])
            self._block_descendants(folder["id"], blocked)

    def _restore_selected(self):
        marks, _folders = self._split_selected()
        if marks or len(self._sel_undo) < 2:
            return
        self._selected = list(self._sel_undo)
        self._sel_undo = []
        self.view.viewport().update()
        self._sync_buttons()
        self._load_note()

    def _show_detail(self):
        boot = self._boot_for_sites
        if boot and boot.marks is self and (boot._sel or boot.tabs.currentWidget() is boot.local):
            self.show_boot_selection(boot._selected_items())
            return
        self._commit_detail()
        self._detail_owner = "marks"
        self._paint_marks_detail()

    def show_boot_selection(self, items):
        if self._detail_lock:
            return
        boot = self._boot_for_sites
        if not items:
            if self._detail_owner == "boot" or boot.tabs.currentWidget() is boot.local:
                self._detail_owner = "marks"
                if boot.tabs.currentWidget() is boot.local:
                    self.detail.show_summary("选中一个目录、程序或常用项，查看名称、路径或网址及备注。")
                else:
                    self._paint_marks_detail()
            return
        self._detail_owner = "boot"
        if len(items) > 1:
            self.detail.show_summary("已选 %d 个\n" % len(items) +
                                     "\n".join(item["name"] for _, item in items[:12]))
            return
        kind, item = items[0]
        if kind == "sites":
            kind = "favorite" if item.get("path") else "boot"
        if (self.detail.item_kind, self.detail.item_id) == (kind, item["id"]):
            return
        address = boot.item_address(item)
        self.detail.show_boot(item["id"], item["name"], address, item.get("note", ""), kind)

    def _show_boot_site(self, item, force: bool = False):
        """单击开机常用的一条后，把名称和网址放进左边同一组输入框。"""
        if not item:
            if self._detail_owner != "boot":
                return
            self._show_detail()
            return
        ident = item.get("id") or ""
        if item.get("path"):
            self.show_boot_selection([("sites", item)])
            return
        same = (
            self._detail_owner == "boot"
            and self.detail.item_kind == "boot"
            and self.detail.item_id == ident
        )
        if same and not force:
            return
        if not same:
            self._commit_detail()
        self._detail_owner = "boot"
        if same:
            self.detail._filling = True
            try:
                self.detail.ed_name.setText(item.get("name") or "")
                self.detail.ed_url.setText(item.get("url") or "")
            finally:
                self.detail._filling = False
            return
        self.detail.show_boot(ident, item.get("name") or "", item.get("url") or "", item.get("note", ""))

    def _paint_marks_detail(self):
        selected = self._list_selected()
        if len(selected) != 1:
            if not selected:
                self.detail.show_summary("选中一个网站后，这里显示名称、网址和备注。")
            else:
                lines = ["已选 %d 个" % len(selected)]
                for ident in selected[:12]:
                    node = self.store.get(ident) or {}
                    title = node.get("title") or ""
                    if title:
                        lines.append(title)
                if len(selected) > 12:
                    lines.append("还有 %d 个" % (len(selected) - 12))
                self.detail.show_summary("\n".join(lines))
            return
        node = self.store.get(selected[0]) or {}
        title = node.get("title") or ""
        place = self.store.folder_path(node.get("parent") or "")
        place = "位置：根目录 / " + place if place else "位置：根目录"
        if node.get("kind") == "folder":
            bookmarks, children = self.store.subtree_counts(selected[0])
            self.detail.show_folder(
                selected[0], title, place,
                "里面有 %d 个网址，%d 个子文件夹。" % (bookmarks, children),
            )
            return
        self.detail.show_mark(
            selected[0], title, node.get("url") or "", node.get("note") or "", place,
        )

    def _open_selected(self):
        marks, folders = self._split_selected()
        if len(folders) == 1 and not marks:
            self._enter(folders[0])
            return
        self._open_ids(marks)

    def _open_ids(self, ids: list):
        urls = []
        for ident in ids:
            node = self.store.get(ident)
            if not node or node.get("kind") != "bookmark":
                continue
            url = normalize_http_url(node.get("url") or "")
            if url:
                urls.append(url)
        if not urls:
            return
        for url in urls:
            try:
                if not QDesktopServices.openUrl(QUrl(url)):
                    raise OSError(url)
            except Exception:
                log.exception("打开收藏网址失败")
                self._set_status("打不开网站：%s" % url, ok=False)
                return
        self._set_status("已打开 %d 个网站。" % len(urls))

    def _undo(self):
        if self._boot_for_sites and self._boot_for_sites.marks is self:
            self._boot_for_sites._undo()
            return
        if not self.store.undo():
            return
        self._selected = []
        if self._last_folder not in self.store.folder_ids():
            self._last_folder = ""
        self._refresh()
        self._mark()
        self._set_status("已撤销。")

    def _import_chrome(self):
        self._finish_import(read_installed_chrome())

    def _import(self):
        choose_path(self, "导入收藏", "import", self._import_path, chrome_import=self._import_chrome)

    def _import_path(self, path):
        name = os.path.basename(path).lower()
        if name in ("bookmarks", "bookmarks.bak", "accountbookmarks"):
            parsed = read_chrome_profile(os.path.dirname(path))
            if not parsed.ok:
                parsed = read_import_file(path)
        else:
            parsed = read_import_file(path)
        self._finish_import(parsed)

    def _finish_import(self, parsed):
        if parsed.error == "chrome_missing":
            self._set_status("没有找到本机 Chrome 的书签。", ok=False)
            return
        if parsed.error == "too_big":
            self._set_status("这个文件超过 32MB，没有导入。", ok=False)
            return
        if not parsed.ok:
            self._set_status("这个文件不是收藏夹能认的格式。", ok=False)
            return
        if not parsed.has_nodes and parsed.failed == 0:
            self._set_status(import_status_line(
                mode="into_current", wrapper="", added=0, skipped=0, failed=0,
                folders_new=0, capped=False, empty=True,
            ))
            return
        # 直接写入用户目录里的收藏库，不再询问放进哪个文件夹。
        result = self.store.commit_import(parsed, "into_current", "", "")
        if not result.wrote and not result.empty:
            if result.failed and result.added == 0 and not result.wrapper:
                self._show_import(result)
                return
            self._set_status("导入失败，没有写到磁盘。", ok=False)
            return
        if result.wrote:
            self._last_folder = ""
        self._after_import(result)
        self._show_import(result)
        self._mark()

    def _after_import(self, result):
        if result.mode == "replace":
            self._last_folder = ""
        if (
            not self.store.direct_bookmarks(self._last_folder)
            and self.store.child_folders(self._last_folder or "")
        ):
            found = self._first_folder_with_marks(self._last_folder)
            if found:
                self._last_folder = found
                self._expand_chain(found)
        self._selected = []
        self._refresh()

    def _expand_chain(self, ident: str) -> None:
        chain = []
        seen = set()
        current = ident or ""
        while current and current not in seen:
            seen.add(current)
            chain.append(current)
            node = self.store.get(current)
            current = (node or {}).get("parent") or ""
        merged = list(self._expanded)
        for item in chain:
            if item not in merged:
                merged.append(item)
        self._expanded = merged[:200]

    def _first_folder_with_marks(self, parent: str) -> str:
        for folder in self.store.child_folders(parent):
            if self.store.direct_bookmarks(folder["id"]):
                return folder["id"]
            found = self._first_folder_with_marks(folder["id"])
            if found:
                return found
        return ""

    def _show_import(self, result):
        text = import_status_line(
            mode=result.mode,
            wrapper=result.wrapper,
            added=result.added,
            skipped=result.skipped,
            failed=result.failed,
            folders_new=result.folders_new,
            capped=result.capped,
            empty=result.empty,
        )
        tip = text
        if result.failed:
            shown = result.reasons[:5]
            tip = "\n".join(shown)
            if result.failed > 5:
                tip += "\n另有 %d 条未列出" % (result.failed - 5)
        warn = result.failed > 0
        self._set_status(text, ok=not warn, warn=warn, tip=tip)

    def _export(self):
        choose_path(self, "导出收藏 · 文件名以 .json 或 .html 结尾", "export", self._export_to)

    def _export_to(self, path):
        try:
            text = self.store.export_html() if path.lower().endswith((".html", ".htm")) else None
            if text is None:
                import json
                payload = json.dumps(self.store.export_document(), ensure_ascii=False, indent=2) + "\n"
                with open(path, "x", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
            else:
                with open(path, "x", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)
        except OSError:
            log.exception("导出收藏失败")
            self._set_status("导出失败，请检查文件名和目录。", ok=False)
            return False
        self._set_status("已导出。")

    def _from_boot(self):
        sites = self._boot_sites()
        if not sites:
            self._set_status("开机员里还没有网站。", warn=True)
            return
        result = self.store.import_boot_sites(sites, self._last_folder)
        if result.wrote or result.failed:
            self._refresh()
            self._show_import(result)
            if result.wrote:
                self._mark()
            return
        self._set_status("开机员里还没有网站。", warn=True)

    def _boot_sites(self):
        window = self.window()
        boot = getattr(window, "page_boot", None)
        if boot is not None and hasattr(boot, "export_settings"):
            data = boot.export_settings() or {}
            return [x for x in data.get("sites") or [] if x.get("url")]
        prefs = getattr(window, "_user_prefs", None) or {}
        boot_prefs = prefs.get("boot") if isinstance(prefs, dict) else {}
        if not isinstance(boot_prefs, dict):
            return []
        return [x for x in boot_prefs.get("sites") or [] if isinstance(x, dict) and x.get("url")]

    def _start_list_drag(self, press_id: str, hot):
        if press_id and press_id in self._selected:
            ids = [ident for ident in self._list_selected()]
        else:
            ids = [press_id] if press_id else []
        ids = [ident for ident in ids if ident]
        if not ids:
            return
        drag = QDrag(self.view)
        mime = QMimeData()
        mime.setData(_MIME, "\n".join(ids).encode("utf-8"))
        drag.setMimeData(mime)
        drag.setPixmap(self._drag_pixmap(ids))
        drag.setHotSpot(hot)
        drag.exec_(Qt.MoveAction)

    def _drag_pixmap(self, ids: list) -> QPixmap:
        shown = ids[:3]
        extra = max(0, len(ids) - 3)
        row_h = 36
        height = row_h * len(shown) + (18 if extra else 0)
        pixmap = QPixmap(220, max(height, row_h))
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        font = QFont("Microsoft YaHei")
        font.setPixelSize(13)
        painter.setFont(font)
        for index, ident in enumerate(shown):
            node = self.store.get(ident) or {}
            rect = QRect(0, index * row_h, 220, row_h - 4)
            painter.setPen(QPen(QColor(_PICK_BORDER), 2))
            painter.setBrush(QBrush(QColor(tk("panel_2"))))
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 8, 8)
            painter.setPen(QColor(tk("text")))
            painter.drawText(rect.adjusted(12, 0, -8, 0), Qt.AlignVCenter, node.get("title") or "")
        if extra:
            painter.setPen(QColor(tk("text_mut")))
            painter.drawText(QRect(12, row_h * 3, 190, 18), Qt.AlignVCenter, "等 %d 项" % len(ids))
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.fillRect(pixmap.rect(), QColor(0, 0, 0, 170))
        painter.end()
        return pixmap

    def _mime_ids(self, mime) -> list:
        try:
            text = bytes(mime.data(_MIME)).decode("utf-8")
        except Exception:
            return []
        return [line.strip() for line in text.splitlines() if line.strip()]

    def _drop_on_list(self, mime, row: int, after: bool, into: bool):
        ids = [ident for ident in self._mime_ids(mime) if ident in self.store.nodes]
        if not ids or self._query:
            return
        visible = [self.model.id_at(index) for index in range(self.model.rowCount())]
        if into and 0 <= row < len(visible) and visible[row] not in ids:
            target = visible[row]

            def go():
                self.store.move(ids, target, None)
                self._set_status("已放进文件夹。")

            self._mutate(go)
            return
        kinds = {(self.store.get(ident) or {}).get("kind") for ident in ids}
        if kinds == {"folder"} and len(ids) == 1:
            self._drop_reorder_folder(ids[0], visible, row, after)
            return
        if kinds == {"bookmark"}:
            self._drop_reorder_marks(ids, visible, row, after)

    def _drop_reorder_marks(self, ids: list, visible: list, row: int, after: bool):
        marks = [
            ident for ident in visible
            if (self.store.get(ident) or {}).get("kind") == "bookmark"
        ]
        moving = [ident for ident in ids if ident in marks]
        if not moving:
            return
        rest = [ident for ident in marks if ident not in moving]
        at = max(0, min(row + (1 if after else 0), len(visible)))
        insert_at = len(rest)
        for ident in visible[at:]:
            if ident in rest:
                insert_at = rest.index(ident)
                break
        ordered = rest[:insert_at] + moving + rest[insert_at:]
        if ordered == marks:
            return

        def go():
            self.store.reorder_bookmarks(self._last_folder, ordered)
            self._set_status("已调整顺序。")

        self._mutate(go)

    def _drop_reorder_folder(self, ident: str, visible: list, row: int, after: bool):
        folders = [
            item for item in visible
            if (self.store.get(item) or {}).get("kind") == "folder"
        ]
        if ident not in folders:
            return
        at = max(0, min(row + (1 if after else 0), len(visible)))
        sibling = ""
        for item in visible[at:]:
            if item in folders and item != ident:
                sibling = item
                break
        if sibling:
            self._reorder_folder(ident, sibling, before=True)
            return
        others = [item for item in folders if item != ident]
        if others:
            self._reorder_folder(ident, others[-1], before=False)

    def _reorder_folder(self, ident: str, sibling: str, before: bool):
        node = self.store.get(ident)
        other = self.store.get(sibling) if sibling else None
        parent = other["parent"] if other else ""
        if not node or node["kind"] != "folder":
            return
        folders = [folder["id"] for folder in self.store.child_folders(parent)]
        if ident not in folders or (sibling and sibling not in folders):
            def go():
                self.store.move([ident], parent, None)
            self._mutate(go)
            return
        folders.remove(ident)
        if sibling and sibling in folders:
            index = folders.index(sibling) + (0 if before else 1)
        else:
            index = 0 if before else len(folders)
        folders.insert(index, ident)
        # 文件夹和书签共用一条顺序。只重排文件夹时，把文件夹按新顺序填回原位置。
        kids = list(self.store.kids.get(parent, []))
        cursor = iter(folders)

        def swapped():
            self.store._push_undo()
            self.store.kids[parent] = [
                next(cursor) if self.store.nodes[item]["kind"] == "folder" else item
                for item in kids
            ]
            self.store._compact(parent)
            self.store._write()
            self._set_status("已调整顺序。")

        self._mutate(swapped)
