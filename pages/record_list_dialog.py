# pages/record_list_dialog.py
# 记录弹窗只有这一份：预处理文件、已下记录、速存记录卡都从这里打开。
# 默认是记录列表（一行一条，右侧超出切掉，左侧序号只显示、不写入文件）。
# 速存 F6 记录卡传入 text_mode=True，上半改为纯文本编辑，写回保留原编码和换行。
# 下半是各处原来的功能按钮。用户拖过窗口后，尺寸和位置记在 user.txt 的 ui.record_dialogs。

from __future__ import annotations

from styles.action_buttons import action_colors, mark_action
import math
import os

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor, QFont, QKeySequence, QPainter, QPalette, QPen, QPolygonF, QTextCursor,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from styles.style_all import tk
from utils.logger import get_logger
from utils.records_dialog_ui import RecordsTotalBar

log = get_logger(__name__)

RECORD = "record"
HEADER = "header"
DIVIDER = "divider"

_ROLE_KIND = Qt.UserRole
_ROLE_NUM = Qt.UserRole + 1

# 转出键：和下载页「预下载」同色，紧凑一点。
_EXPORT_QSS = "QPushButton{font-size:12px;padding:0 10px;}" + action_colors("QPushButton")


def is_divider_line(line: str) -> bool:
    s = (line or "").strip()
    return bool(s) and set(s) <= {"-"} and len(s) >= 3


def classify_downloaded(line: str) -> str:
    """已下记录：# 段、[分组]、【分组】是标题，----- 是分隔，其余是记录。"""
    s = (line or "").strip()
    if is_divider_line(s):
        return DIVIDER
    if s.startswith("#"):
        return HEADER
    if s.startswith("【") and s.endswith("】"):
        return HEADER
    if s.startswith("[") and s.endswith("]"):
        return HEADER
    return RECORD


def classify_fast_card(line: str) -> str:
    """速存记录卡：# 开头是注释，不当成一条记录。"""
    s = (line or "").strip()
    if s.startswith("#"):
        return HEADER
    return RECORD


def classify_gallery(line: str) -> str:
    """图集记录：一行一个文件夹名或 zip 名。----- 才是分隔。

    作品名经常是「[社团] 标题 [标签]」，整行以方括号开头并结尾。
    那是标题本身，不是分组，照样编号。
    """
    if is_divider_line(line):
        return DIVIDER
    return RECORD


def parse_document(text: str, classify) -> list:
    """文本 → [(kind, line), ...]。空行丢掉。序号不在这里。"""
    rows = []
    fn = classify or (lambda _line: RECORD)
    for raw in (text or "").splitlines():
        s = (raw or "").strip()
        if not s:
            continue
        try:
            kind = fn(s) or RECORD
        except Exception:
            kind = RECORD
        if kind not in (RECORD, HEADER, DIVIDER):
            kind = RECORD
        rows.append((kind, s))
    return rows


def render_document(rows) -> str:
    """列表写回文件。只写原文，不写左侧序号。"""
    lines = []
    for kind, text in rows or []:
        s = (text or "").strip()
        if not s:
            continue
        lines.append(s)
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def count_record_lines(text: str, classify) -> int:
    """按分类统计记录条数。空行和标题、分隔不计入，不改原文。"""
    n = 0
    fn = classify or (lambda _line: RECORD)
    for raw in (text or "").splitlines():
        s = (raw or "").strip()
        if not s:
            continue
        try:
            kind = fn(s) or RECORD
        except Exception:
            kind = RECORD
        if kind == RECORD:
            n += 1
    return n


def _detect_newline(data: bytes) -> str:
    if b"\r\n" in data:
        return "\r\n"
    if b"\r" in data and b"\n" not in data:
        return "\r"
    return "\n"


def _decode_bytes(data: bytes):
    """返回 (text, encoding)。优先保留 BOM 的 utf-8-sig。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for enc in ("utf-8", "gb18030"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError("utf-8", data, 0, 1, "unable to decode record file")


def normalize_newlines(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def read_text_preserved(path: str):
    """读文本文件，返回 (text, encoding, newline)。text 统一为 \\n。"""
    with open(path, "rb") as f:
        data = f.read()
    newline = _detect_newline(data)
    text, encoding = _decode_bytes(data)
    return normalize_newlines(text), encoding, newline


def write_text_preserved(path: str, text: str, encoding: str = "utf-8", newline: str = "\n"):
    """按原编码和换行原子写回。编辑器里的换行会换成原来的换行符。"""
    body = normalize_newlines(text if text is not None else "")
    if newline and newline != "\n":
        body = body.replace("\n", newline)
    enc = encoding or "utf-8"
    data = body.encode(enc)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def title_from_sender(owner, fallback: str) -> str:
    """窗口标题用打开它的那个按钮上的字。"""
    try:
        btn = owner.sender() if owner is not None else None
        text = (btn.text() or "").strip() if btn is not None else ""
        if text:
            return text
    except Exception:
        pass
    return fallback or "记录"


def make_record_button(text: str, role: str = "plain", *, compact: bool = False) -> QPushButton:
    """下栏按钮。primary 保存，action 添加，warn 整理，danger 删除，export 转出。"""
    btn = QPushButton(text)
    btn.setFixedHeight(30 if compact or role == "export" else 34)
    btn.setCursor(Qt.PointingHandCursor)
    disabled = (
        "QPushButton:disabled{background:rgba(100,116,139,0.25);color:#94a3b8;"
        "border:1px solid rgba(100,116,139,0.45);}"
    )
    if role == "export":
        btn.setStyleSheet(_EXPORT_QSS)
        pal = btn.palette()
        ink = QColor("#241300")
        mut = QColor("#94a3b8")
        pal.setColor(QPalette.ButtonText, ink)
        pal.setColor(QPalette.WindowText, ink)
        pal.setColor(QPalette.Text, ink)
        pal.setColor(QPalette.Disabled, QPalette.ButtonText, mut)
        pal.setColor(QPalette.Disabled, QPalette.WindowText, mut)
        pal.setColor(QPalette.Disabled, QPalette.Text, mut)
        btn.setPalette(pal)
        return btn
    colors = {
        "primary": ("#14532d", "#bbf7d0", "#166534", "#166534"),
        "action": ("#1d4ed8", "#dbeafe", "#2563eb", "#2563eb"),
        "warn": ("#a16207", "#fef9c3", "#ca8a04", "#ca8a04"),
        "danger": ("#7f1d1d", "#fca5a5", "#991b1b", "#991b1b"),
    }
    if role in colors:
        bg, fg, bd, hover = colors[role]
        btn.setStyleSheet(
            f"QPushButton{{background:{bg};color:{fg};"
            f"border:1px solid {bd};border-radius:6px;font-size:13px;}}"
            f"QPushButton:hover{{background:{hover};}}"
            + disabled
        )
        if role == "primary":
            mark_action(btn)
        return btn
    btn.setStyleSheet(
        f"QPushButton{{background:{tk('input_bg')};color:{tk('text')};"
        f"border:1px solid {tk('border')};border-radius:6px;font-size:13px;}}"
        f"QPushButton:hover{{background:{tk('sel_bg')};}}"
        + disabled
    )
    return btn


def _valid_pair(pair) -> tuple:
    if isinstance(pair, (list, tuple)) and len(pair) >= 2:
        w, h = pair[0], pair[1]
    elif isinstance(pair, dict):
        w, h = pair.get("w"), pair.get("h")
    else:
        return tuple()
    try:
        w, h = int(w), int(h)
    except (TypeError, ValueError):
        return tuple()
    if w > 200 and h > 200:
        return (w, h)
    return tuple()


def _dialog_box(prefs: dict, size_key: str):
    if not isinstance(prefs, dict) or not size_key:
        return None
    ui = prefs.get("ui")
    box = ui.get("record_dialogs") if isinstance(ui, dict) else None
    if isinstance(box, dict):
        return box.get(size_key)
    return None


def _read_saved_size(prefs: dict, size_key: str) -> tuple:
    found = _valid_pair(_dialog_box(prefs, size_key))
    return found or tuple()


def _valid_pos(raw) -> tuple:
    """[宽, 高, x, y] 的后两项。旧的两元尺寸没有位置。"""
    if not isinstance(raw, (list, tuple)) or len(raw) < 4:
        return tuple()
    try:
        x, y = int(raw[2]), int(raw[3])
    except (TypeError, ValueError):
        return tuple()
    if abs(x) > 20000 or abs(y) > 20000:
        return tuple()
    return (x, y)


def _read_saved_pos(prefs: dict, size_key: str) -> tuple:
    return _valid_pos(_dialog_box(prefs, size_key))


def _find_live_prefs(widget):
    """沿父级找到主窗口内存里的 user.txt 字典，避免另读一份盖掉还没落盘的设置。"""
    w = widget
    seen = set()
    while w is not None and id(w) not in seen:
        seen.add(id(w))
        prefs = getattr(w, "_user_prefs", None)
        if isinstance(prefs, dict):
            return w, prefs
        try:
            w = w.parent()
        except Exception:
            break
    return None, None


def _paint_retry_button(painter, rect: QRect, color: QColor, hot: bool) -> None:
    """行尾的重新处理：圆角底 + 缺口圆环箭头。"""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    bg = QColor(color)
    bg.setAlpha(72 if hot else 32)
    painter.setPen(Qt.NoPen)
    painter.setBrush(bg)
    painter.drawRoundedRect(rect, 5, 5)
    pen = QPen(color)
    pen.setWidthF(1.6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    arc = rect.adjusted(5, 5, -5, -5)
    painter.drawArc(arc, 40 * 16, 270 * 16)
    rad = math.radians(40)
    center = arc.center()
    radius = arc.width() / 2.0
    ex = center.x() + math.cos(rad) * radius
    ey = center.y() - math.sin(rad) * radius
    tx = -math.sin(rad)
    ty = -math.cos(rad)
    px = -ty
    py = tx
    tip = QPointF(ex + tx * 0.4, ey + ty * 0.4)
    left = QPointF(ex - tx * 4.4 + px * 2.5, ey - ty * 4.4 + py * 2.5)
    right = QPointF(ex - tx * 4.4 - px * 2.5, ey - ty * 4.4 - py * 2.5)
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)
    painter.drawPolygon(QPolygonF([tip, left, right]))
    painter.restore()


class _RecordDelegate(QStyledItemDelegate):
    """左侧画序号，右侧原文超出就切掉。序号不进编辑框。"""

    def __init__(self, view):
        super().__init__(view)
        self._view = view

    def paint(self, painter, option, index):
        painter.save()
        painter.setClipRect(option.rect)
        kind = index.data(_ROLE_KIND) or RECORD
        selected = bool(option.state & QStyle.State_Selected)
        rect = option.rect
        if selected:
            painter.fillRect(rect, option.palette.highlight())
            text_color = option.palette.highlightedText().color()
            num_color = text_color
        else:
            text_color = QColor(tk("text"))
            num_color = QColor(tk("text_mut"))
            if kind == HEADER:
                text_color = QColor(tk("accent"))
            elif kind == DIVIDER:
                text_color = QColor(tk("text_mut"))
        painter.setFont(option.font)
        if kind == HEADER and not selected:
            font = QFont(painter.font())
            font.setBold(True)
            painter.setFont(font)
        fm = painter.fontMetrics()
        gutter = self._view.gutter()
        action = QRect()
        if kind == RECORD and self._view.has_record_action():
            action = self._view.action_rect(rect)
        if kind == RECORD:
            num = index.data(_ROLE_NUM) or ""
            num_rect = rect.adjusted(0, 0, 0, 0)
            num_rect.setWidth(max(0, gutter - 8))
            painter.setPen(num_color)
            painter.drawText(num_rect, int(Qt.AlignRight | Qt.AlignVCenter), str(num))
            trim = 8
            if action.isValid():
                trim = max(8, rect.right() - action.left() + 8)
            text_rect = rect.adjusted(gutter, 0, -trim, 0)
        else:
            left = 10 if kind == HEADER else gutter
            text_rect = rect.adjusted(left, 0, -8, 0)
        painter.setPen(text_color)
        text = str(index.data(Qt.DisplayRole) or "")
        elided = fm.elidedText(text, Qt.ElideRight, max(0, text_rect.width()))
        painter.drawText(text_rect, int(Qt.AlignLeft | Qt.AlignVCenter), elided)
        if action.isValid():
            hot = self._view.action_hot(index.row())
            icon_color = QColor(tk("accent")) if hot else (
                text_color if selected else QColor(tk("text_mut"))
            )
            _paint_retry_button(painter, action, icon_color, hot)
        painter.restore()

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        hint.setHeight(28)
        return hint

    def createEditor(self, parent, option, index):
        if index.data(_ROLE_KIND) != RECORD:
            return None
        editor = QLineEdit(parent)
        editor.setFont(option.font)
        editor.setStyleSheet(
            f"QLineEdit{{background:{tk('input_bg')};color:{tk('text')};"
            f"border:1px solid {tk('accent')};border-radius:4px;padding:0 4px;}}"
        )
        return editor

    def updateEditorGeometry(self, editor, option, index):
        gutter = self._view.gutter()
        trim = 2
        if self._view.has_record_action():
            action = self._view.action_rect(option.rect)
            if action.isValid():
                trim = max(2, option.rect.right() - action.left() + 4)
        editor.setGeometry(option.rect.adjusted(gutter, 1, -trim, -1))

    def setEditorData(self, editor, index):
        editor.setText(str(index.data(Qt.DisplayRole) or ""))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        text = (editor.text() or "").strip()
        if not text:
            self._view.remove_record_row(index.row())
            return
        item = self._view.item(index.row())
        if item is None:
            return
        item.setText(text)
        item.setToolTip(text)
        self._view.notify_changed()


class _RecordList(QListWidget):
    def __init__(self, host):
        super().__init__(host)
        self._host = host
        self._classify = None
        self._record_count = 0
        self._in_notify = False
        self._record_action = None
        self._record_action_tip = "重新处理"
        self._action_hover = -1
        self._action_press = None
        self._action_filter_on = False
        self.setItemDelegate(_RecordDelegate(self))
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(
            QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
        )
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.ElideRight)
        self.setWordWrap(False)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        font = QFont(self.font())
        font.setPixelSize(13)
        self.setFont(font)
        self.setStyleSheet(
            f"QListWidget{{background:{tk('input_bg')};color:{tk('text')};"
            f"border:1px solid {tk('border')};border-radius:6px;outline:none;}}"
            "QListWidget::item{border:none;background:transparent;}"
            "QListWidget::item:selected{background:transparent;}"
        )

    def gutter(self) -> int:
        digits = max(2, len(str(max(1, self._record_count))))
        return self.fontMetrics().horizontalAdvance("0" * digits) + 18

    def set_record_action(self, callback, tooltip: str = "重新处理"):
        """记录行右侧的图标按钮。callback(原文)。只给需要它的弹窗开。"""
        self._record_action = callback
        self._record_action_tip = (tooltip or "").strip() or "重新处理"
        self.viewport().setMouseTracking(True)
        if not self._action_filter_on:
            self.viewport().installEventFilter(self)
            self._action_filter_on = True
            bar = self.verticalScrollBar()
            if bar is not None:
                bar.valueChanged.connect(self._clear_action_hover)
        self.viewport().update()

    def has_record_action(self) -> bool:
        return self._record_action is not None

    def action_hot(self, row: int) -> bool:
        if self._action_hover == row:
            return True
        return self._action_press is not None and self._action_press[0] == row

    def action_rect(self, item_rect: QRect) -> QRect:
        if not self._record_action or item_rect.isNull():
            return QRect()
        side = 20
        margin = 6
        x = item_rect.right() - margin - side + 1
        y = item_rect.top() + max(0, (item_rect.height() - side) // 2)
        return QRect(x, y, side, side)

    def action_rect_for_row(self, row: int) -> QRect:
        item = self.item(row)
        if item is None or item.data(_ROLE_KIND) != RECORD:
            return QRect()
        return self.action_rect(self.visualItemRect(item))

    def _action_row_at(self, pos) -> int:
        if not self._record_action:
            return -1
        index = self.indexAt(pos)
        if not index.isValid():
            return -1
        row = index.row()
        rect = self.action_rect_for_row(row)
        if rect.isValid() and rect.contains(pos):
            return row
        return -1

    def _clear_action_hover(self, *_args):
        self._action_press = None
        if self._action_hover < 0:
            return
        self._action_hover = -1
        self.viewport().unsetCursor()
        self.viewport().update()

    def eventFilter(self, obj, event):
        if obj is self.viewport() and self._record_action is not None:
            et = event.type()
            if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                row = self._action_row_at(event.pos())
                if row >= 0:
                    item = self.item(row)
                    self._action_press = (row, item.text() if item is not None else "")
                    self.viewport().update()
                    return True
            elif et == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                if self._action_press is not None:
                    row, text = self._action_press
                    self._action_press = None
                    self.viewport().update()
                    if self._action_row_at(event.pos()) == row and text:
                        callback = self._record_action
                        if callback is not None:
                            callback(text)
                    return True
            elif et == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
                if self._action_row_at(event.pos()) >= 0:
                    return True
            elif et == QEvent.MouseMove:
                row = self._action_row_at(event.pos())
                if row != self._action_hover:
                    self._action_hover = row
                    if row >= 0:
                        self.viewport().setCursor(Qt.PointingHandCursor)
                    else:
                        self.viewport().unsetCursor()
                    self.viewport().update()
            elif et == QEvent.Leave:
                self._clear_action_hover()
            elif et == QEvent.ToolTip:
                if self._action_row_at(event.pos()) >= 0:
                    QToolTip.showText(
                        event.globalPos(), self._record_action_tip, self.viewport(),
                    )
                    return True
        return super().eventFilter(obj, event)

    def rebuild(self, text: str, classify):
        self._classify = classify
        self._action_hover = -1
        self._action_press = None
        self.setUpdatesEnabled(False)
        try:
            self.clear()
            for kind, line in parse_document(text, classify):
                self._add(kind, line)
            self._renumber()
        finally:
            self.setUpdatesEnabled(True)

    def document_text(self) -> str:
        rows = []
        for i in range(self.count()):
            item = self.item(i)
            if item is None:
                continue
            rows.append((item.data(_ROLE_KIND), item.text()))
        return render_document(rows)

    def count_records(self) -> int:
        return self._record_count

    def notify_changed(self):
        if self._in_notify:
            return
        self._in_notify = True
        try:
            self._renumber()
            host = self._host
            if host is not None:
                host.on_list_changed()
        finally:
            self._in_notify = False

    def remove_record_row(self, row: int):
        item = self.item(row)
        if item is None or item.data(_ROLE_KIND) != RECORD:
            return
        self.takeItem(row)
        self.notify_changed()

    def reveal(self, marker: str):
        marker = marker or ""
        if not marker:
            return
        for i in range(self.count()):
            item = self.item(i)
            if item is not None and marker in (item.text() or ""):
                self.setCurrentItem(item)
                self.scrollToItem(item, QAbstractItemView.PositionAtTop)
                return

    def keyPressEvent(self, event):
        if self.state() == QAbstractItemView.EditingState:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key_Delete and event.modifiers() == Qt.NoModifier:
            self._delete_selected_records()
            event.accept()
            return
        if event.matches(QKeySequence.Copy):
            self._copy_selected()
            event.accept()
            return
        if event.matches(QKeySequence.Paste):
            self._paste()
            event.accept()
            return
        super().keyPressEvent(event)

    def _add(self, kind: str, line: str, row=None):
        item = QListWidgetItem(line)
        item.setData(_ROLE_KIND, kind)
        item.setToolTip(line)
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if kind == RECORD:
            flags |= Qt.ItemIsEditable
        item.setFlags(flags)
        if row is None:
            self.addItem(item)
        else:
            self.insertItem(row, item)
        return item

    def _renumber(self):
        n = 0
        for i in range(self.count()):
            item = self.item(i)
            if item is None:
                continue
            if item.data(_ROLE_KIND) == RECORD:
                n += 1
                item.setData(_ROLE_NUM, n)
            else:
                item.setData(_ROLE_NUM, "")
        self._record_count = n
        self.viewport().update()

    def _delete_selected_records(self):
        rows = sorted({ix.row() for ix in self.selectedIndexes()}, reverse=True)
        removed = False
        for row in rows:
            item = self.item(row)
            if item is not None and item.data(_ROLE_KIND) == RECORD:
                self.takeItem(row)
                removed = True
        if removed:
            self.notify_changed()

    def _copy_selected(self):
        rows = sorted({ix.row() for ix in self.selectedIndexes()})
        lines = []
        for row in rows:
            item = self.item(row)
            text = (item.text() or "").strip() if item is not None else ""
            if text:
                lines.append(text)
        if not lines:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText("\n".join(lines))

    def _paste(self):
        cb = QApplication.clipboard()
        text = cb.text() if cb is not None else ""
        rows = parse_document(text, self._classify)
        if not rows:
            return
        insert_at = self.count()
        current = self.currentRow()
        if current >= 0:
            insert_at = current + 1
        for offset, (kind, line) in enumerate(rows):
            self._add(kind, line, insert_at + offset)
        self.notify_changed()
        self.setCurrentRow(min(self.count() - 1, insert_at + len(rows) - 1))


class _RecordTextGutter(QWidget):
    """贴在文本框左侧留白里，把点击和拖选交给编辑器。"""

    def __init__(self, editor):
        super().__init__(editor)
        self.setObjectName("RecordTextGutter")
        self._editor = editor
        self._pressing = False
        self._anchor_pos = None
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            bg = QColor(tk("input_bg"))
        except Exception:
            bg = QColor("#ffffff")
        painter.fillRect(event.rect(), bg)
        try:
            pen = QColor(tk("border"))
        except Exception:
            pen = QColor("#d0d5dd")
        pen.setAlpha(120)
        painter.setPen(pen)
        x = self.width() - 1
        painter.drawLine(x, 0, x, self.height())

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        self._pressing = True
        self._anchor_pos = self._editor.doc_pos_at_gutter_y(event.pos().y())
        self._editor.select_from_gutter(self._anchor_pos, self._anchor_pos)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._pressing and event.buttons() & Qt.LeftButton and self._anchor_pos is not None:
            end_pos = self._editor.doc_pos_at_gutter_y(event.pos().y())
            self._editor.select_from_gutter(self._anchor_pos, end_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressing = False
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _RecordTextEdit(QPlainTextEdit):
    """F6 记录卡文本框：字号加大、不换行、左侧留白可点选整行。"""

    _FONT_PX = 15  # 原来 13，加大 2 号
    _GUTTER = 26

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("RecordTextView")
        font = QFont(self.font())
        font.setPixelSize(self._FONT_PX)
        self.setFont(font)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTabChangesFocus(False)
        self.setViewportMargins(self._GUTTER, 0, 0, 0)
        self.setStyleSheet(
            f"QPlainTextEdit#RecordTextView{{background:{tk('input_bg')};color:{tk('text')};"
            f"border:1px solid {tk('border')};border-radius:6px;padding:6px 8px;"
            f"font-size:{self._FONT_PX}px;}}"
        )
        self._press_active = False
        self._drag_started = False
        self._line_selected = False
        self._click_pos = None
        self._press_global = None
        self._locking_hscroll = False
        self._gutter = _RecordTextGutter(self)
        self.updateRequest.connect(self._update_gutter)
        bar = self.horizontalScrollBar()
        bar.valueChanged.connect(self._lock_hscroll)
        bar.rangeChanged.connect(self._lock_hscroll)
        self._lock_hscroll()

    def gutter_widget(self):
        return self._gutter

    def _lock_hscroll(self, *args):
        if self._locking_hscroll:
            return
        self._locking_hscroll = True
        try:
            bar = self.horizontalScrollBar()
            if bar is None:
                return
            if bar.maximum() != 0:
                bar.setMaximum(0)
            if bar.value() != 0:
                bar.setValue(0)
        finally:
            self._locking_hscroll = False

    def _update_gutter(self, rect, dy):
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._layout_gutter()

    def _layout_gutter(self):
        self.setViewportMargins(self._GUTTER, 0, 0, 0)
        cr = self.contentsRect()
        self._gutter.setGeometry(QRect(cr.left(), cr.top(), self._GUTTER, cr.height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_gutter()
        self._lock_hscroll()

    def showEvent(self, event):
        super().showEvent(event)
        self._layout_gutter()
        self._lock_hscroll()

    def doc_pos_at_gutter_y(self, y: int) -> int:
        """把左侧栏的纵向位置映射到文档光标。"""
        global_pt = self._gutter.mapToGlobal(QPoint(0, int(y)))
        vpos = self.viewport().mapFromGlobal(global_pt)
        return self.cursorForPosition(QPoint(0, vpos.y())).position()

    def select_from_gutter(self, anchor_pos: int, end_pos: int):
        """按左侧栏点击或拖选，选中一个或多个完整逻辑行。"""
        self._click_pos = int(anchor_pos)
        cur = self.textCursor()
        cur.setPosition(max(0, int(anchor_pos)))
        cur.movePosition(QTextCursor.StartOfBlock)
        a0 = cur.position()
        cur.movePosition(QTextCursor.EndOfBlock)
        a1 = cur.position()
        cur.setPosition(max(0, int(end_pos)))
        cur.movePosition(QTextCursor.StartOfBlock)
        b0 = cur.position()
        cur.movePosition(QTextCursor.EndOfBlock)
        b1 = cur.position()
        lo, hi = min(a0, b0), max(a1, b1)
        cur.setPosition(lo)
        cur.setPosition(hi, QTextCursor.KeepAnchor)
        self.setTextCursor(cur)
        self._line_selected = True
        self._lock_hscroll()

    def _global_pos(self, event):
        if hasattr(event, "globalPos"):
            return event.globalPos()
        return event.globalPosition().toPoint()

    def _viewport_pos(self, event):
        return self.viewport().mapFromGlobal(self._global_pos(event))

    def _select_logical_line(self, doc_pos: int):
        cursor = self.textCursor()
        cursor.setPosition(max(0, int(doc_pos)))
        cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)
        self._line_selected = True
        self._lock_hscroll()

    def _collapse_to_click(self):
        cursor = self.textCursor()
        pos = self._click_pos
        if pos is None:
            pos = cursor.position()
        cursor.setPosition(pos)
        self.setTextCursor(cursor)
        self._line_selected = False
        self._lock_hscroll()

    def _is_plain_left(self, event):
        return event.button() == Qt.LeftButton and event.modifiers() == Qt.NoModifier

    def mousePressEvent(self, event):
        if not self._is_plain_left(event):
            self._press_active = False
            self._line_selected = False
            super().mousePressEvent(event)
            self._lock_hscroll()
            return
        vpos = self._viewport_pos(event)
        cursor = self.cursorForPosition(vpos)
        self._click_pos = cursor.position()
        self._press_global = self._global_pos(event)
        self._press_active = True
        self._drag_started = False
        self._select_logical_line(self._click_pos)
        self.viewport().grabMouse()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._press_active and event.buttons() & Qt.LeftButton:
            app = QApplication.instance()
            dist = app.startDragDistance() if app is not None else 6
            if (
                not self._drag_started
                and self._press_global is not None
                and (self._global_pos(event) - self._press_global).manhattanLength() > dist
            ):
                self._drag_started = True
                self._line_selected = False
            if self._drag_started:
                cur = self.textCursor()
                cur.setPosition(self._click_pos if self._click_pos is not None else 0)
                cur.setPosition(self.cursorForPosition(self._viewport_pos(event)).position(), QTextCursor.KeepAnchor)
                self.setTextCursor(cur)
            self._lock_hscroll()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._press_active and event.button() == Qt.LeftButton:
            self._press_active = False
            if self.viewport().mouseGrabber() is self.viewport():
                self.viewport().releaseMouse()
            elif self.mouseGrabber() is self:
                self.releaseMouse()
            if not self._drag_started and self._click_pos is not None:
                self._select_logical_line(self._click_pos)
            event.accept()
            return
        self._press_active = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """双击仍按词选中，不占用整行选择。"""
        if self.viewport().mouseGrabber() is self.viewport():
            self.viewport().releaseMouse()
        if self.mouseGrabber() is self:
            self.releaseMouse()
        self._press_active = False
        self._drag_started = False
        self._line_selected = False
        super().mouseDoubleClickEvent(event)
        self._lock_hscroll()

    def _would_replace_line(self, event) -> bool:
        if event.matches(QKeySequence.Copy) or event.matches(QKeySequence.Cut):
            return False
        if event.matches(QKeySequence.Paste) or event.matches(QKeySequence.SelectAll):
            return False
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        key = event.key()
        if key in (Qt.Key_Backspace, Qt.Key_Delete):
            return False
        if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Tab):
            return True
        text = event.text() or ""
        return bool(text) and text.isprintable()

    def keyPressEvent(self, event):
        if self._line_selected and self._would_replace_line(event):
            self._collapse_to_click()
        elif self._line_selected:
            if not event.matches(QKeySequence.Copy):
                self._line_selected = False
        super().keyPressEvent(event)
        self._lock_hscroll()

    def hideEvent(self, event):
        if self.viewport().mouseGrabber() is self.viewport():
            self.viewport().releaseMouse()
        if self.mouseGrabber() is self:
            self.releaseMouse()
        self._press_active = False
        super().hideEvent(event)


class RecordListDialog(QDialog):
    """记录弹窗。title 用按钮名。default_size 已是原来的宽高再加 40×300。"""

    textChanged = pyqtSignal()

    def __init__(
        self,
        parent,
        title: str,
        file_path: str,
        *,
        default_size: tuple,
        minimum_size: tuple,
        size_key: str,
        classify,
        hint: str = "",
        text_mode: bool = False,
    ):
        super().__init__(parent)
        self._size_key = size_key or ""
        self._default_size = (
            int(default_size[0]),
            int(default_size[1]),
        )
        self._classify = classify
        self._applied = None
        self._applied_pos = None
        self._did_show = False
        self._extra_widget = None
        self._text_mode = bool(text_mode)
        self._encoding = "utf-8"
        self._newline = "\n"
        self._editor = None
        self._list = None

        self.setWindowTitle((title or "").strip() or "记录")
        self.setAttribute(Qt.WA_QuitOnClose, False)
        try:
            self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        except Exception:
            pass
        self.setMinimumSize(int(minimum_size[0]), int(minimum_size[1]))
        try:
            if parent is not None and parent.styleSheet():
                self.setStyleSheet(parent.styleSheet())
        except Exception:
            pass

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        if self._text_mode:
            self._editor = _RecordTextEdit(self)
            self._editor.textChanged.connect(self._on_editor_changed)
            root.addWidget(self._editor, 1)
        else:
            self._list = _RecordList(self)
            self._list.setObjectName("RecordListView")
            root.addWidget(self._list, 1)

        bottom = QWidget(self)
        bottom.setObjectName("RecordDialogBar")
        bottom.setStyleSheet(
            f"#RecordDialogBar{{border-top:1px solid {tk('border')};background:transparent;}}"
        )
        bar = QVBoxLayout(bottom)
        bar.setContentsMargins(0, 10, 0, 0)
        bar.setSpacing(8)

        self._total = RecordsTotalBar(file_path or "", bottom)
        if hint:
            self._total.setToolTip(hint)
        bar.addWidget(self._total)

        self._extra_host = QWidget(bottom)
        self._extra_layout = QVBoxLayout(self._extra_host)
        self._extra_layout.setContentsMargins(0, 0, 0, 0)
        self._extra_layout.setSpacing(0)
        self._extra_host.hide()
        bar.addWidget(self._extra_host)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._left = QHBoxLayout()
        self._left.setSpacing(8)
        self._right = QHBoxLayout()
        self._right.setSpacing(8)
        row.addLayout(self._left)
        row.addStretch(1)
        row.addLayout(self._right)
        bar.addLayout(row)
        root.addWidget(bottom, 0)

    def on_list_changed(self):
        if not self.signalsBlocked():
            self.textChanged.emit()

    def _on_editor_changed(self):
        if not self.signalsBlocked():
            self.textChanged.emit()

    def text(self) -> str:
        if self._text_mode:
            return self._editor.toPlainText()
        return self._list.document_text()

    def toPlainText(self) -> str:
        return self.text()

    def setPlainText(self, text: str):
        if self._text_mode:
            raw = text or ""
            if "\r\n" in raw:
                self._newline = "\r\n"
            elif "\r" in raw and "\n" not in raw:
                self._newline = "\r"
            self._editor.setPlainText(normalize_newlines(raw))
            return
        self._list.rebuild(text or "", self._classify)
        if not self.signalsBlocked():
            self.textChanged.emit()

    def load_from_path(self, path: str) -> bool:
        """按原编码读入。失败返回 False，不改当前内容和格式。"""
        if not path or not os.path.isfile(path):
            return False
        try:
            text, encoding, newline = read_text_preserved(path)
        except Exception:
            log.exception("记录文件读取失败 path=%s", path)
            return False
        self._encoding = encoding
        self._newline = newline
        if self._text_mode:
            self._editor.setPlainText(text)
        else:
            self.setPlainText(text)
        return True

    def save_to_path(self, path: str, text: str = None):
        """按打开时记下的编码和换行写回。"""
        if not path:
            raise ValueError("path is empty")
        body = self.toPlainText() if text is None else text
        write_text_preserved(path, body, self._encoding, self._newline)

    def set_count_text(self, text: str):
        self._total.set_count_text(text or "")

    def count_records(self) -> int:
        if self._text_mode:
            return count_record_lines(self.toPlainText(), self._classify)
        return self._list.count_records()

    def reveal(self, marker: str):
        if not self._text_mode:
            self._list.reveal(marker)
            return
        marker = marker or ""
        if not marker:
            return
        text = self._editor.toPlainText()
        pos = 0
        for line in text.splitlines(keepends=True):
            if marker in line:
                cursor = self._editor.textCursor()
                cursor.setPosition(pos)
                cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
                self._editor.setTextCursor(cursor)
                self._editor.ensureCursorVisible()
                return
            pos += len(line)

    def scroll_to_end(self):
        if self._text_mode:
            cursor = self._editor.textCursor()
            cursor.movePosition(QTextCursor.End)
            self._editor.setTextCursor(cursor)
            self._editor.ensureCursorVisible()
            bar = self._editor.verticalScrollBar()
            if bar is not None:
                bar.setValue(bar.maximum())
            return
        count = self._list.count()
        if count <= 0:
            return
        self._list.setCurrentRow(count - 1)
        self._list.scrollToItem(
            self._list.item(count - 1),
            QAbstractItemView.PositionAtBottom,
        )

    def set_record_action(self, callback, tooltip: str = "重新处理"):
        """给每一条记录的行尾加图标按钮。文本模式没有记录行，调用无效果。"""
        if self._list is None:
            return
        self._list.set_record_action(callback, tooltip)

    def make_button(self, text: str, role: str = "plain", *, compact: bool = False):
        return make_record_button(text, role, compact=compact)

    def add_left(self, button):
        self._left.addWidget(button)

    def add_right(self, button):
        self._right.addWidget(button)

    def set_extra(self, widget):
        if self._extra_widget is not None:
            self._extra_layout.removeWidget(self._extra_widget)
            self._extra_widget.setParent(None)
        self._extra_widget = widget
        if widget is None:
            self._extra_host.hide()
            return
        widget.setParent(self._extra_host)
        self._extra_layout.addWidget(widget)
        self._extra_host.show()

    def showEvent(self, event):
        super().showEvent(event)
        if self._did_show:
            return
        self._did_show = True
        self._apply_size()
        QTimer.singleShot(0, self._apply_size_later)

    def hideEvent(self, event):
        try:
            self._persist_geometry()
        except Exception:
            log.exception("记录弹窗尺寸保存失败 key=%s", self._size_key)
        super().hideEvent(event)

    def _saved_or_default(self) -> tuple:
        host, prefs = _find_live_prefs(self)
        if prefs is None:
            try:
                from utils.user_prefs import load_user_prefs
                prefs, _loaded = load_user_prefs()
            except Exception:
                prefs = None
            host = None
        found = _read_saved_size(prefs, self._size_key) if prefs is not None else tuple()
        if found:
            return found
        return self._default_size

    def _clamp(self, w: int, h: int) -> tuple:
        w = max(self.minimumWidth(), int(w))
        h = max(self.minimumHeight(), int(h))
        app = QApplication.instance()
        screen = app.primaryScreen() if app is not None else None
        if screen is not None:
            ag = screen.availableGeometry()
            w = min(w, max(self.minimumWidth(), ag.width() - 24))
            h = min(h, max(self.minimumHeight(), ag.height() - 48))
        return w, h

    def _saved_pos(self) -> tuple:
        host, prefs = _find_live_prefs(self)
        del host
        if prefs is None:
            try:
                from utils.user_prefs import load_user_prefs
                prefs, _loaded = load_user_prefs()
            except Exception:
                prefs = None
        if prefs is None:
            return tuple()
        return _read_saved_pos(prefs, self._size_key)

    def _place_on_screen(self, x: int, y: int, w: int, h: int) -> tuple:
        """标题栏还在某一块屏幕里就用这个坐标。完全移出屏幕则不恢复。"""
        app = QApplication.instance()
        screens = app.screens() if app is not None else []
        if not screens:
            return (int(x), int(y))
        title = QRect(int(x), int(y), max(int(w), 80), 32)
        for screen in screens:
            if screen.availableGeometry().intersects(title):
                return (int(x), int(y))
        return tuple()

    def _apply_size(self):
        w, h = self._clamp(*self._saved_or_default())
        self.resize(w, h)
        self._applied = (self.width(), self.height())
        pos = self._saved_pos()
        if pos:
            placed = self._place_on_screen(pos[0], pos[1], self.width(), self.height())
            if placed:
                self.move(placed[0], placed[1])
        self._applied_pos = (int(self.x()), int(self.y()))

    def _apply_size_later(self):
        if not self.isVisible():
            return
        self._apply_size()

    def _persist_geometry(self):
        if self._applied is None or not self._size_key:
            return
        w, h = int(self.width()), int(self.height())
        x, y = int(self.x()), int(self.y())
        aw, ah = self._applied
        size_changed = abs(w - aw) > 4 or abs(h - ah) > 4
        ax, ay = self._applied_pos if self._applied_pos is not None else (x, y)
        pos_changed = abs(x - ax) > 4 or abs(y - ay) > 4
        if not size_changed and not pos_changed:
            return
        host, prefs = _find_live_prefs(self)
        if not isinstance(prefs, dict):
            return
        ui = prefs.get("ui")
        if not isinstance(ui, dict):
            ui = {}
            prefs["ui"] = ui
        box = ui.get("record_dialogs")
        if not isinstance(box, dict):
            box = {}
            ui["record_dialogs"] = box
        old_pos = _valid_pos(box.get(self._size_key))
        if pos_changed:
            box[self._size_key] = [w, h, x, y]
        elif old_pos:
            box[self._size_key] = [w, h, old_pos[0], old_pos[1]]
        else:
            box[self._size_key] = [w, h]
        self._applied = (w, h)
        self._applied_pos = (x, y)
        if host is not None and hasattr(host, "_schedule_save_user_prefs"):
            host._schedule_save_user_prefs()
        elif host is not None and hasattr(host, "_save_user_prefs"):
            host._save_user_prefs()
