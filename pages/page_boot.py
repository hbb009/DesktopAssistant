# pages/page_boot.py — 开机员：目录、网站、程序，以及本机启动项
from __future__ import annotations

from styles.action_buttons import mark_action
import os
from collections import deque
from pathlib import Path
from pages.boot_inline import InlineForm, choose_path
import uuid

from PyQt5.QtCore import Qt, QEvent, QSize, QUrl, QFileInfo, QPoint, QRect, QRectF, QMimeData, QTimer, QThread, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QFont, QFontMetrics, QPixmap, QDrag, QPainter, QColor, QCursor, QPen, QIcon
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QFrame,
    QFileIconProvider, QAbstractButton, QScrollBar,
    QGraphicsOpacityEffect, QDialogButtonBox, QListWidget, QListWidgetItem,
    QApplication, QLayout, QTabWidget,
)

from styles.style_all import (
    PAGE_ROW_GAP, CenteredTabBar, button_tab_qss,
    apply_transparent_surface, apply_medium_button, apply_mini_button,
    apply_primary_button,
    make_card, install_card_title, theme, tk,
    CARD_TITLE_BODY_GAP, CARD_BOTTOM_GAP,
    make_glyph_icon,
)
from styles.file_drop import FileDropPlaceholder
from utils.flow_layout import FlowLayout
from utils.logger import get_logger
from utils import boot_desk
from utils import boot_capture

log = get_logger(__name__)

_CARD_H = 46
_ITEM_RADIUS = 8
_PICK_BORDER_COLOR = "#f0a542"
_DIR_CARD_H = _CARD_H // 2 + 6
_LIST_GAP = 4
_APP_W = 72
_APP_ICON = 34
_APP_NAME_PX = 12
_DIR_ICON = 22
_FOLDER_ICON = 16
_HINT = "单击选中，Ctrl 加选或取消，双击打开。"
MIME_BOOT_CARD = "application/x-boot-card"
DRAG_THRESHOLD = 8
_MONOGRAM = (
    "#3B82F6", "#8B5CF6", "#EC4899", "#F97316",
    "#14B8A6", "#22C55E", "#EAB308", "#6366F1",
)


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _boot_mime(mime):
    """拖拽排序的载荷：分组 + 卡片 id。外部文件拖入没有这个格式。"""
    if mime is None or not mime.hasFormat(MIME_BOOT_CARD):
        return "", ""
    try:
        raw = bytes(mime.data(MIME_BOOT_CARD)).decode("utf-8")
    except Exception:
        return "", ""
    kind, sep, iid = raw.partition("\t")
    if not sep or kind not in ("dirs", "sites", "apps") or not iid:
        return "", ""
    return kind, iid


def _reorder_list(items, src_id, target_id, insert_after: bool):
    """把 src 插到 target 前或后。target_id 为空表示放到末尾。顺序没变则 changed 为 False。"""
    src = next((x for x in items if x.get("id") == src_id), None)
    if src is None or src_id == target_id:
        return list(items), False
    rest = [x for x in items if x.get("id") != src_id]
    if not target_id:
        rest.append(src)
    else:
        idx = next((i for i, x in enumerate(rest) if x.get("id") == target_id), None)
        if idx is None:
            rest.append(src)
        else:
            rest.insert(idx + (1 if insert_after else 0), src)
    changed = [x.get("id") for x in rest] != [x.get("id") for x in items]
    return rest, changed


def _pass_clicks(widget):
    """文字和图标不吃点击，整张卡片都能打开。关闭按钮除外。"""
    widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    return widget


def _hue(text: str) -> str:
    h = 0
    for ch in text or "":
        h = (h * 33 + ord(ch)) & 0xFFFFFFFF
    return _MONOGRAM[h % len(_MONOGRAM)]


class _LineHost(QWidget):
    """卡片容器。拖拽改序时在落点画一条插入线。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drop_line = None
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

    def set_drop_line(self, rect):
        self._drop_line = rect
        self.update()

    def clear_drop_line(self):
        if self._drop_line is not None:
            self._drop_line = None
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        rect = self._drop_line
        if rect is None or rect.width() <= 0 or rect.height() <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.fillRect(rect, QColor(tk("text")))
        painter.end()


class _FlowHost(_LineHost):
    """流式图标区。宽度跟着父级走，不能把自己的宽度报成首选宽度，否则滚动条会来回出现。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        lay = self.layout()
        if lay is not None and lay.hasHeightForWidth():
            return lay.heightForWidth(max(1, w))
        return super().heightForWidth(w)

    def sizeHint(self):
        return QSize(0, max(1, self.heightForWidth(max(self.width(), 320))))

    def minimumSizeHint(self):
        return QSize(0, 0)


class _ElideLabel(QLabel):
    """中间省略。水平尺寸固定为 0，避免路径变长把右边撑出滚动条。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(self._full)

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

    def showEvent(self, event):
        super().showEvent(event)
        self._apply()

    def _apply(self):
        w = self.width()
        if w < 12:
            return
        shown = QFontMetrics(self.font()).elidedText(self._full, Qt.ElideMiddle, max(1, w - 2))
        if shown != self.text():
            self.setText(shown)


def _site_name_from_url(url: str) -> str:
    host = (url or "").split("://", 1)[-1].split("/")[0].split("?")[0]
    if host.lower().startswith("www."):
        host = host[4:]
    return host or url


def _is_program_file(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    return os.path.splitext(path)[1].lower() in (".exe", ".lnk")


class _PixBox(QWidget):
    """把整张图标画进固定方格。外壳图标经常比格子大，直接塞进 QLabel 会切掉右边。"""

    def __init__(self, pix: QPixmap, side: int, parent=None):
        super().__init__(parent)
        self._pix = pix if pix is not None else QPixmap()
        self.setFixedSize(side, side)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event):
        if self._pix.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(self.rect(), self._pix)
        painter.end()


class _BootItem(QFrame):
    """单击选中，Ctrl 切换选择，双击打开，拖动改本组顺序。"""

    def __init__(self, page, kind, item_id, on_pick, on_open, parent=None):
        super().__init__(parent)
        self._page = page
        self._kind = kind
        self._item_id = item_id or ""
        self._on_pick = on_pick
        self._on_open = on_open
        self._press_pos = None
        self._dragging = False
        self._toggle_off_on_release = False
        self._frozen = False
        self.setAcceptDrops(True)
        self.setCursor(Qt.OpenHandCursor)

    def set_frozen(self, frozen: bool):
        """目标缺失时禁用打开和拖动，单击仍可选中。"""
        self._frozen = bool(frozen)
        self.setProperty("bootFrozen", self._frozen)
        self.setCursor(Qt.PointingHandCursor if self._frozen else Qt.OpenHandCursor)
        if self._frozen:
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(0.4)
            self.setGraphicsEffect(effect)
        else:
            self.setGraphicsEffect(None)

    def _selected_now(self) -> bool:
        page = self._page
        if page is None:
            return False
        key = (self._kind, str(self._item_id or ""))
        return key in getattr(page, "_sel", [])

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.property("bootPicked"):
            # 在原有边框内侧描边，保持卡片尺寸和内容位置。
            width = 3
            inset = width / 2
            rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
            radius = _ITEM_RADIUS - inset
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(_PICK_BORDER_COLOR), width))
            painter.drawRoundedRect(rect, radius, radius)
            painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.pos()
            self._dragging = False
            if not self._frozen:
                self.setCursor(Qt.ClosedHandCursor)
            # 已选中的卡等松开再减选，避免按住拖动排序时把选中弄掉。
            multi = bool(event.modifiers() & Qt.ControlModifier)
            self._toggle_off_on_release = multi and self._selected_now()
            if not self._toggle_off_on_release and callable(self._on_pick):
                self._on_pick(multi)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._frozen:
            return
        if self._dragging or self._press_pos is None or not (event.buttons() & Qt.LeftButton):
            return
        if (event.pos() - self._press_pos).manhattanLength() < DRAG_THRESHOLD:
            return
        self._dragging = True
        self._start_drag()

    def mouseReleaseEvent(self, event):
        if not self._frozen:
            self.setCursor(Qt.OpenHandCursor)
        toggle = event.button() == Qt.LeftButton and self._toggle_off_on_release and not self._dragging
        self._press_pos = None
        self._toggle_off_on_release = False
        if toggle and callable(self._on_pick):
            self._on_pick(True)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self._frozen:
            page = self._page
            if page is not None and event.button() == Qt.LeftButton:
                page._set_status("这台电脑上没有这项。", ok=False)
            event.accept()
            return
        if event.button() == Qt.LeftButton and not self._dragging and callable(self._on_open):
            self._on_open()
        super().mouseDoubleClickEvent(event)

    def _start_drag(self):
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_BOOT_CARD, ("%s\t%s" % (self._kind, self._item_id)).encode("utf-8"))
        drag.setMimeData(mime)
        pix = QPixmap(self.size())
        pix.fill(Qt.transparent)
        self.render(pix)
        painter = QPainter(pix)
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.fillRect(pix.rect(), QColor(0, 0, 0, 170))
        painter.end()
        drag.setPixmap(pix)
        hot = self._press_pos if self._press_pos is not None else QPoint(self.width() // 2, self.height() // 2)
        drag.setHotSpot(hot)
        drag.exec_(Qt.MoveAction)
        self._dragging = True
        page = self._page
        if page is not None:
            page._clear_reorder_lines()


class _PickCard(_BootItem):
    def __init__(self, page, kind, item_id, on_pick, on_open, height=None, parent=None):
        super().__init__(page, kind, item_id, on_pick, on_open, parent)
        if height:
            self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)


class _AppTile(_BootItem):
    def __init__(self, page, kind, item_id, on_pick, on_open, parent=None):
        super().__init__(page, kind, item_id, on_pick, on_open, parent)
        self.setFixedWidth(_APP_W)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)



class _OpenFoldersThread(QThread):
    """后台枚举已打开的资源管理器目录，避免 COM 调用卡住界面。"""
    ready = pyqtSignal(list)
    failed = pyqtSignal(str)

    def run(self):
        try:
            items = boot_capture.list_open_explorer_folders()
        except Exception as exc:
            log.exception("枚举已打开目录失败")
            self.failed.emit(str(exc) or "无法读取资源管理器。")
            return
        self.ready.emit(items)


class _RecordDirsForm(InlineForm):
    """勾选要记入「目录」的已打开文件夹，默认全选。"""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setWindowTitle("记录当前目录")
        hint = QLabel("下面是已经打开、但还没记入「目录」的文件夹。取消勾选的不会添加。")
        hint.setWordWrap(True)
        self._list = QListWidget()
        self._list.setWordWrap(True)
        for item in items:
            name = str(item.get("name") or "")
            path = str(item.get("path") or "")
            row = QListWidgetItem("%s\n%s" % (name, path))
            row.setFlags(row.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            row.setCheckState(Qt.Checked)
            row.setData(Qt.UserRole, path)
            row.setToolTip(path)
            self._list.addItem(row)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("添加")
        box.button(QDialogButtonBox.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(hint)
        lay.addWidget(self._list, 1)
        lay.addWidget(box)

    def selected_paths(self) -> list:
        out = []
        seen = set()
        for i in range(self._list.count()):
            row = self._list.item(i)
            if row is None or row.checkState() != Qt.Checked:
                continue
            path = str(row.data(Qt.UserRole) or "").strip()
            if not path:
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            out.append(os.path.abspath(path))
        return out


def _trash_icon(color: str, px: int = 16) -> QIcon:
    """小垃圾桶。给网站集底栏的删除用，不靠 emoji 字体。"""
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.2, px / 12.0))
    pen.setCapStyle(Qt.FlatCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    scale = px / 16.0
    lid = QRectF(3.0 * scale, 4.6 * scale, 10.0 * scale, 0.1)
    painter.drawLine(lid.topLeft(), lid.topRight())
    handle = QRectF(6.2 * scale, 2.6 * scale, 3.6 * scale, 2.2 * scale)
    painter.drawLine(handle.topLeft(), handle.topRight())
    painter.drawLine(handle.topLeft(), handle.bottomLeft())
    painter.drawLine(handle.topRight(), handle.bottomRight())
    painter.drawRoundedRect(QRectF(4.0 * scale, 6.0 * scale, 8.0 * scale, 7.4 * scale), 1.3 * scale, 1.3 * scale)
    painter.drawLine(QRectF(6.5 * scale, 7.8 * scale, 0, 3.8 * scale).topLeft(), QRectF(6.5 * scale, 7.8 * scale, 0, 3.8 * scale).bottomLeft())
    painter.drawLine(QRectF(9.5 * scale, 7.8 * scale, 0, 3.8 * scale).topLeft(), QRectF(9.5 * scale, 7.8 * scale, 0, 3.8 * scale).bottomLeft())
    painter.end()
    return QIcon(pix)


def _site_delete_qss() -> str:
    """删除图标。内容盒 22，加上 1px 边框后外框 24，与旁边的小按钮同高。"""
    if theme.is_dark:
        return (
            "QPushButton#BootSiteDelete{background:rgba(255,255,255,0.06);"
            "border:1px solid rgba(255,255,255,0.42);padding:0;border-radius:6px;"
            "min-width:22px;max-width:22px;min-height:22px;max-height:22px;}"
            "QPushButton#BootSiteDelete:hover{background:rgba(255,255,255,0.10);"
            "border-color:rgba(255,255,255,0.30);}"
            "QPushButton#BootSiteDelete:pressed{background:rgba(255,255,255,0.14);}"
            "QPushButton#BootSiteDelete:disabled{background:rgba(255,255,255,0.04);"
            "border-color:rgba(255,255,255,0.10);}"
        )
    return (
        "QPushButton#BootSiteDelete{background:#f8faf4;border:1px solid #647469;"
        "padding:0;border-radius:6px;"
        "min-width:22px;max-width:22px;min-height:22px;max-height:22px;}"
        "QPushButton#BootSiteDelete:hover{background:rgba(0,0,0,0.06);"
        "border-color:rgba(0,0,0,0.25);}"
        "QPushButton#BootSiteDelete:pressed{background:rgba(0,0,0,0.10);}"
        "QPushButton#BootSiteDelete:disabled{background:rgba(0,0,0,0.02);"
        "border-color:rgba(0,0,0,0.08);}"
    )


class PageBoot(QWidget):
    def __init__(self):
        super().__init__()
        apply_transparent_surface(self, "PageBoot")
        self._dirty = None
        self._dirs = []
        self._sites = []
        self._apps = []
        self._icons = QFileIconProvider()
        self._sel = []  # [(kind, id), ...] 未选中再点是加选，已选中再点是减选，点空白清空
        self._sel_undo = []  # 空白误清掉的多选，点「恢复选中」前暂时留着
        self.on_site_detail = None  # 网站集左边详情。单击一条开机常用时回调。
        self._site_prefer = ""
        self._site_detail_id = ""
        self._site_detail_refresh = False
        self._emitting_site = False
        self._reorder_rebuild_kind = ""
        self._reorder_rebuild_queued = False
        self._record_dirs_thread = None

        self.marks = None
        self._steps = deque(maxlen=5)
        self._baseline = self._snapshot()
        self._inline = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(PAGE_ROW_GAP)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("VideoTabWidget")
        self.tabs.setTabBar(CenteredTabBar())
        self.local = QWidget()
        self.tabs.addTab(self.local, "开机项")
        root.addWidget(self.tabs, 2)
        lay = QVBoxLayout(self.local)
        # ContentRoot 已经有内边距。这里再加一层，会比其它页松一圈。
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(PAGE_ROW_GAP)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_all = apply_medium_button(QPushButton("打开全部"))
        self.btn_all.clicked.connect(self._open_all)
        self.btn_open_sel = QPushButton("打开选中")
        self.btn_open_sel.setObjectName("BootOpenSel")
        self.btn_open_sel.setCursor(Qt.PointingHandCursor)
        self.btn_open_sel.setStyleSheet(
            "QPushButton#BootOpenSel{background:#3a8ee0;border:1px solid #2f7cc8;color:#ffffff;"
            "padding:0 12px;min-height:27px;max-height:27px;min-width:0px;"
            "font-size:13px;font-weight:600;border-radius:7px;}"
            "QPushButton#BootOpenSel:hover{background:#4f9de8;border-color:#7cbcf2;}"
            "QPushButton#BootOpenSel:pressed{background:#2f7cc8;border-color:#2a6fb5;}"
            "QPushButton#BootOpenSel:disabled{background:rgba(58,142,224,0.30);"
            "border-color:rgba(90,166,238,0.28);color:rgba(255,255,255,0.55);}"
        )
        mark_action(self.btn_open_sel)
        mark_action(self.btn_all)
        self.btn_open_sel.clicked.connect(lambda: self._selection_action("open"))
        self.btn_rename = apply_medium_button(QPushButton("改名"))
        self.btn_rename.clicked.connect(lambda: self._selection_action("rename"))
        self.btn_address = apply_medium_button(QPushButton("复制地址"))
        self.btn_address.clicked.connect(lambda: self._selection_action("copy"))
        self.btn_delete = apply_medium_button(QPushButton("删除"))
        self.btn_delete.clicked.connect(lambda: self._selection_action("delete"))
        self.btn_startup = apply_medium_button(QPushButton("启动项"))
        self.btn_startup.clicked.connect(self._open_settings)
        bar.addWidget(self.btn_open_sel, 0)
        bar.addWidget(self.btn_rename, 0)
        bar.addWidget(self.btn_address, 0)
        bar.addWidget(self.btn_delete, 0)
        self.lbl_status = _ElideLabel(_HINT)
        self.lbl_status.setToolTip(_HINT)
        bar.addWidget(self.lbl_status, 1)
        bar.addWidget(self.btn_all, 0)
        bar.addWidget(self.btn_startup, 0)
        self.btn_undo = apply_medium_button(QPushButton())
        self.btn_undo.setAccessibleName("撤销")
        self.btn_undo.setFixedWidth(32)
        self.btn_undo.setStyleSheet("QPushButton { min-width:0; padding:0; }")
        self.btn_undo.clicked.connect(self._undo)
        self._sync_undo()
        bar.addWidget(self.btn_undo)
        self.action_bar = QWidget()
        bar.setContentsMargins(0, 0, 0, 0)
        self.action_bar.setLayout(bar)
        root.insertWidget(0, self.action_bar)

        self.card_dirs = self._make_section(
            "BootDirs", "目录", self._add_dir, lambda: self._open_group("dirs"), "dirs",
            on_record=self._record_current_dirs,
        )
        self.btn_site_delete = QPushButton()
        self.btn_site_delete.setObjectName("BootSiteDelete")
        self.btn_site_delete.setFixedSize(24, 24)
        self.btn_site_delete.setIconSize(QSize(14, 14))
        self.btn_site_delete.setText("")
        self.btn_site_delete.setToolTip("删除")
        self.btn_site_delete.setAccessibleName("删除")
        self.btn_site_delete.setCursor(Qt.PointingHandCursor)
        self.btn_site_delete.setFocusPolicy(Qt.NoFocus)
        self._restyle_site_delete()
        self.btn_site_delete.clicked.connect(self._delete_sites_from_card)
        self.card_sites = self._make_section(
            "BootSites", "开机常用", self._add_favorite, lambda: self._open_group("sites"), "sites",
            extra_buttons=(self.btn_site_delete,),
            stacked_tools=True,
        )
        # 网站区挂到网站收藏夹，数据仍由本页保存。
        sites_card = self.card_sites["card"]
        sites_card.setParent(self)
        sites_card.hide()
        sites_card.setMinimumSize(0, 0)

        self.card_apps = self._make_section(
            "BootApps", "程序", self._add_app, lambda: self._open_group("apps"),
            "apps", flow=True,
        )
        columns = QHBoxLayout()
        columns.setSpacing(lay.spacing())
        columns.addWidget(self.card_dirs["card"], 7)
        columns.addWidget(self.card_apps["card"], 3)
        lay.addLayout(columns, 1)

        theme.changed.connect(self.restyle_theme)
        self.restyle_theme()
        self._watch_clicks(self.local)
        self._apply_pick_style()

    def attach_marks(self, marks):
        if self.marks is marks:
            return
        self.marks = marks
        self.tabs.addTab(marks, "网站集")
        marks.adopt_boot_sites(self)
        marks.layout().removeWidget(marks.bottom)
        self.layout().insertWidget(1, marks.bottom)
        marks.use_shared_toolbar()
        self.btn_site_delete.hide()
        self.card_sites["title"].show()
        self.card_sites["open"].setText("打开本组")
        marks.bottom.show()
        self.tabs.currentChanged.connect(self._switch_section)
        self._switch_section()

    def _switch_section(self, *_):
        self.marks._commit_detail()
        self._sel.clear()
        self._sel_undo.clear()
        self._apply_pick_style()
        self.marks._select_ids([])
        if self.tabs.currentWidget() is self.marks:
            self.marks.on_enter()
        self.marks._show_detail()
        self.lbl_status.set_full(_HINT)
        self.lbl_status.setToolTip(_HINT)
        self.lbl_status.setStyleSheet(self._label_qss(tk("text")))

    def _using_bookmarks(self):
        return self.marks is not None and self.tabs.currentWidget() is self.marks and not self._sel

    def _sync_actions(self):
        if self._using_bookmarks():
            links, folders = self.marks._split_selected()
            count = len(links) + len(folders)
            can_open = not folders or (len(folders) == 1 and not links)
            can_copy = not folders
            restore = False
        else:
            count = len(self._sel)
            can_copy = True
            can_open = any(self._item_ready(k, item) for k, item in self._selected_items())
            restore = bool(self._sel_undo) and not count
        self.btn_open_sel.setText("恢复选中" if restore else "打开选中")
        for button, enabled in (
            (self.btn_open_sel, restore or (count > 0 and can_open)),
            (self.btn_rename, count == 1),
            (self.btn_address, count > 0 and can_copy),
            (self.btn_delete, count > 0),
        ):
            button.setEnabled(enabled)
            button.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)

    def _selection_action(self, action):
        if self.marks:
            self.marks._commit_detail()
        if self._using_bookmarks():
            if action != "copy":
                {"open": self.marks._open_selected, "rename": self.marks._rename,
                 "delete": self.marks._delete}[action]()
                return
            addresses = [self.marks.store.get(i)["url"] for i in self.marks._split_selected()[0]]
        else:
            if action != "copy":
                {"open": self._on_open_sel_clicked, "rename": self._rename_selected,
                 "delete": self._delete_selected}[action]()
                return
            addresses = [self.item_address(item) for _, item in self._selected_items()]
        if addresses:
            QApplication.clipboard().setText("\n".join(addresses))
            self._set_status("已复制 %d 条地址。" % len(addresses))

    @staticmethod
    def item_address(item):
        return (item.get("url") or item.get("path") or item.get("target")
                or boot_desk.shortcut_path(item.get("lnk") or "") or item.get("lnk", ""))

    def on_enter(self):
        if self.marks and self.tabs.currentWidget() is self.marks:
            self.marks.on_enter()

    def set_prefs_dirty_callback(self, fn):
        self._dirty = fn

    def _snapshot(self):
        return tuple([dict(x) for x in group] for group in (self._dirs, self._sites, self._apps))

    def _sync_undo(self):
        count = len(self._steps)
        self.btn_undo.setEnabled(bool(count))
        self.btn_undo.setToolTip(f"撤销上一步（可撤销 {count} 步，最多 5 步）")

    def _remember(self, kind, state, removed=None, created=None):
        self._steps.append((kind, state, removed or {}, created or {}))
        self._sync_undo()

    def _mark(self, removed=None, created=None):
        current = self._snapshot()
        if self._baseline != current:
            self._remember("boot", self._baseline, removed, created)
            self._baseline = current
        fn = self._dirty
        if callable(fn):
            fn()

    def _undo(self):
        if self.marks:
            self.marks._commit_detail()
        if not self._steps:
            return
        kind, state, removed, created = self._steps[-1]
        try:
            if kind == "marks":
                store = self.marks.store
                previous = store.nodes, store.kids
                store._undo = state
                try:
                    store.undo()
                except OSError:
                    store.nodes, store.kids = previous
                    raise
                self.marks._selected.clear()
                self.marks._sel_undo.clear()
                self.marks._clip = None
                if self.marks._last_folder not in store.folder_ids():
                    self.marks._last_folder = ""
            else:
                # 只还原 Boot 中的快捷方式副本，不覆盖外部改动。
                for path, data in removed.items():
                    if path.exists():
                        if path.read_bytes() != data:
                            self._set_status("同名快捷方式已改变，无法撤销。", ok=False)
                            return
                    else:
                        with path.open("xb") as stream:
                            stream.write(data)
                for path, data in created.items():
                    if path.is_file() and path.read_bytes() == data:
                        path.unlink()
                self._dirs, self._sites, self._apps = state
                self._baseline = self._snapshot()
        except OSError:
            log.exception("撤销失败")
            self._set_status("无法写入文件，撤销未完成。", ok=False)
            return
        self._steps.pop()
        self._sync_undo()
        self._sel.clear()
        self._sel_undo.clear()
        if self.marks:
            self.marks.detail.show_summary("")
            self.marks._refresh()
        if kind == "boot":
            self._rebuild_dirs()
            self._rebuild_sites()
            self._rebuild_apps()
        else:
            self._apply_pick_style()
        if callable(self._dirty):
            self._dirty()
        self._set_status("已撤销，剩余 %d 步。" % len(self._steps))

    def export_settings(self) -> dict:
        if self.marks and self.marks.detail.item_kind in ("dirs", "apps", "boot", "favorite"):
            self.marks._commit_detail()
        return {
            "dirs": [dict(x) for x in self._dirs],
            "sites": [dict(x) for x in self._sites],
            "apps": [dict(x) for x in self._apps],
        }

    def apply_settings(self, data: dict):
        data = data if isinstance(data, dict) else {}
        if self.marks and self._sel:
            self._sel.clear()
            self._sel_undo.clear()
            self.marks.show_boot_selection([])
        self._dirs = self._clean_dirs(data.get("dirs"))
        self._sites = self._clean_sites(data.get("sites"))
        self._apps = self._clean_apps(data.get("apps"))
        self._steps.clear()
        self._sync_undo()
        self._baseline = self._snapshot()
        self._rebuild_dirs()
        self._rebuild_sites()
        self._rebuild_apps()

    def restyle_theme(self, *_):
        self.btn_undo.setIcon(make_glyph_icon("↶", 18, tk("text")))
        self.tabs.setStyleSheet(button_tab_qss())
        self.lbl_status.setStyleSheet(self._label_qss(tk("text")))
        self._restyle_site_delete()
        self._rebuild_dirs()
        self._rebuild_sites()
        self._rebuild_apps()

    # ── 数据整理 ──────────────────────────────────────────────

    @staticmethod
    def _clean_dirs(raw) -> list:
        out = []
        seen = set()
        if not isinstance(raw, list):
            return out
        for item in raw:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            name = str(item.get("name") or "").strip() or os.path.basename(path) or path
            out.append({"id": str(item.get("id") or _new_id()), "name": name, "path": path,
                        "note": str(item.get("note") or "")})
        return out

    @staticmethod
    def _clean_sites(raw) -> list:
        out = []
        seen = set()
        if not isinstance(raw, list):
            return out
        for item in raw:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            url = boot_desk.normalize_url(str(item.get("url") or ""))
            if path and os.path.isabs(path):
                path = os.path.normpath(path)
                key = ("path", os.path.normcase(path))
                target = {"path": path}
                default = os.path.basename(path) or path
            elif url:
                key = ("url", url.rstrip("/").lower())
                target = {"url": url}
                default = _site_name_from_url(url)
            else:
                continue
            if key in seen:
                continue
            seen.add(key)
            out.append(dict(target, id=str(item.get("id") or _new_id()),
                            name=str(item.get("name") or "").strip() or default,
                            note=str(item.get("note") or "")))
        return out

    @staticmethod
    def _clean_apps(raw) -> list:
        out = []
        seen = set()
        if not isinstance(raw, list):
            return out
        for item in raw:
            if not isinstance(item, dict):
                continue
            lnk = boot_desk.safe_lnk_basename(str(item.get("lnk") or ""))
            if not lnk or lnk.lower() in seen:
                continue
            seen.add(lnk.lower())
            name = str(item.get("name") or "").strip() or os.path.splitext(lnk)[0]
            target = str(item.get("target") or "").strip()
            out.append({
                "id": str(item.get("id") or _new_id()),
                "name": name,
                "lnk": lnk,
                "target": target,
                "note": str(item.get("note") or ""),
            })
        return out

    # ── 外观 ──────────────────────────────────────────────────

    def _make_section(self, object_name: str, title: str, on_add, on_open, kind: str, flow: bool = False, on_record=None, extra_buttons=None, stacked_tools: bool = False) -> dict:
        card = make_card(object_name)
        card.setProperty("bootSection", kind)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay = QVBoxLayout(card)
        lay.setSpacing(CARD_TITLE_BODY_GAP)
        lay.setContentsMargins(12, 8, 12, CARD_BOTTOM_GAP)
        title_lbl = install_card_title(card, lay, title)
        head = title_lbl.parentWidget()
        # 标题条原来的样式没有选择器，会套到里面的按钮上，把边框和底色清掉。
        head.setStyleSheet("#CardTitleHead{background:transparent;border:none;}")
        head_lay = head.layout()
        head_lay.removeWidget(title_lbl)
        btn_add = apply_mini_button(QPushButton("添加"))
        btn_open = apply_mini_button(QPushButton("打开选中" if stacked_tools else "打开本组"))
        if kind in ("apps", "sites"):
            # 窄列按文字宽度排按钮，避免系统默认按钮宽度撑开右列。
            for button in (btn_add, btn_open):
                button.setStyleSheet("QPushButton {min-width:0; padding:0 6px; font-size:13px;}")
                button.setFixedWidth(button.fontMetrics().horizontalAdvance(button.text()) + 18)
        btn_add.clicked.connect(on_add)
        mark_action(btn_open)
        btn_open.clicked.connect(on_open)
        btn_record = None
        if on_record is not None:
            btn_record = apply_primary_button(QPushButton("记录当前"))
            btn_record.clicked.connect(on_record)
        tools = [btn_add, btn_open]
        if btn_record is not None:
            tools.append(btn_record)
        tools.extend(extra_buttons or ())
        if stacked_tools:
            # 独立挂载时隐藏标题，合并页显示标题并使用共享删除按钮。
            title_lbl.hide()
            lay.setContentsMargins(8, 6, 8, CARD_BOTTOM_GAP)
            lay.setSizeConstraint(QLayout.SetNoConstraint)
            card.setMinimumWidth(0)
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
            bar = QHBoxLayout()
            bar.setContentsMargins(0, 0, 0, 0)
            bar.setSpacing(4)
            bar.addWidget(title_lbl, 1, Qt.AlignVCenter)
            for button in tools:
                button.setMinimumWidth(0)
                button.setFixedHeight(24)
                bar.addWidget(button, 0, Qt.AlignVCenter)
            head_lay.addLayout(bar)
        else:
            bar = QHBoxLayout()
            bar.setContentsMargins(0, 0, 0, 0)
            bar.setSpacing(6)
            bar.addWidget(title_lbl, 0, Qt.AlignVCenter)
            bar.addStretch(1)
            for button in tools:
                bar.addWidget(button, 0, Qt.AlignVCenter)
            head_lay.addLayout(bar)
        scroll = QScrollArea()
        scroll_name = object_name + "Scroll"
        apply_transparent_surface(scroll, scroll_name)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        if flow:
            host = _FlowHost()
            apply_transparent_surface(host, object_name + "Flow")
            box = FlowLayout(host, margin=0, h_spacing=8, v_spacing=10)
        else:
            host = _LineHost()
            apply_transparent_surface(host, object_name + "List")
            host.setMinimumWidth(0)
            host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            box = QVBoxLayout(host)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(3 if kind == "sites" else _LIST_GAP)
        host.setProperty("bootFlow", bool(flow))
        scroll.setWidget(host)
        drop = None
        if kind in ("dirs", "apps"):
            description = "拖入文件夹" if kind == "dirs" else "拖入程序或快捷方式"
            drop = FileDropPlaceholder("boot", description)
            lay.addWidget(drop, 1)
        lay.addWidget(scroll, 1)
        return {"card": card, "box": box, "host": host, "scroll": scroll, "drop": drop,
                "btn_record": btn_record, "title": title_lbl, "open": btn_open}

    @staticmethod
    def _label_qss(color: str) -> str:
        return "background: transparent; border: none; color: %s;" % color

    def _item_qss(self, object_name: str, picked: bool = False, frozen: bool = False) -> str:
        border = _PICK_BORDER_COLOR if picked else tk("border")
        hover = border if picked or frozen else tk("accent")
        return (
            f"QFrame#{object_name}{{background:{tk('panel_2')};"
            f"border:1px solid {border};border-radius:{_ITEM_RADIUS}px;}}"
            f"QFrame#{object_name}:hover{{border:1px solid {hover};}}"
        )

    def _item_ready(self, kind: str, item: dict) -> bool:
        """网站不依赖这台电脑。目录和程序对不上时，卡片冻结。"""
        if kind == "dirs":
            path = item.get("path") or ""
            return bool(path) and os.path.isdir(path)
        if kind == "apps":
            target = (item.get("target") or "").strip()
            if target and os.path.isfile(target):
                return True
            # 没记下目标时，再看快捷方式指向的程序还在不在。副本本身不算程序。
            if target:
                return False
            lnk = boot_desk.shortcut_path(item.get("lnk") or "")
            if not lnk or not os.path.isfile(lnk):
                return False
            resolved = boot_desk.read_shortcut_target(lnk)
            return bool(resolved) and os.path.isfile(resolved)
        return True

    def _clear(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _pix(self, path: str, px: int) -> QPixmap:
        if not path or not os.path.exists(path):
            return QPixmap()
        try:
            icon = self._icons.icon(QFileInfo(path))
        except Exception:
            return QPixmap()
        if icon.isNull():
            return QPixmap()
        dpr = 1.0
        try:
            dpr = float(self.devicePixelRatioF() or 1.0)
        except Exception:
            dpr = 1.0
        if dpr < 1.0:
            dpr = 1.0
        side = max(1, int(round(px * dpr)))
        pix = icon.pixmap(QSize(max(side, 32), max(side, 32)))
        if pix.isNull():
            return QPixmap()
        if pix.width() != side or pix.height() != side or abs((pix.devicePixelRatioF() or 1.0) - dpr) > 0.01:
            pix = pix.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pix.setDevicePixelRatio(dpr)
        return pix

    def _empty_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setMinimumWidth(0)
        lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lbl.setStyleSheet(self._label_qss(tk("text_dim")))
        return lbl

    def _rebuild_dirs(self):
        section = self.card_dirs
        box = section["box"]
        self._clear(box)
        section["drop"].setVisible(not self._dirs)
        section["scroll"].setVisible(bool(self._dirs))
        for item in self._dirs:
            box.addWidget(self._dir_card(item))
        box.addStretch(1)
        self._arm_drop_tree(self.card_dirs["card"], "dirs")
        self._apply_pick_style()

    def _rebuild_sites(self):
        box = self.card_sites["box"]
        self._clear(box)
        if not self._sites:
            box.addWidget(self._empty_label("拖入网址、目录、程序或文件"))
        else:
            for item in self._sites:
                box.addWidget(self._site_card(item))
        box.addStretch(1)
        self._arm_drop_tree(self.card_sites["card"], "sites")
        self._apply_pick_style()

    def _rebuild_apps(self):
        section = self.card_apps
        box = section["box"]
        self._clear(box)
        section["drop"].setVisible(not self._apps)
        section["scroll"].setVisible(bool(self._apps))
        for item in self._apps:
            box.addWidget(self._app_tile(item))
        section["host"].updateGeometry()
        self._arm_drop_tree(self.card_apps["card"], "apps")
        self._apply_pick_style()

    def _dir_card(self, item: dict) -> QFrame:
        card = _PickCard(
            self, "dirs", item.get("id") or "",
            lambda multi, it=item: self._pick("dirs", it, multi),
            lambda it=item: self._open_dir(it),
            height=_DIR_CARD_H,
        )
        card.setObjectName("BootDirCard")
        card.setProperty("bootKind", "dirs")
        card.setProperty("bootId", item.get("id") or "")
        card.setAttribute(Qt.WA_StyledBackground, True)
        frozen = not self._item_ready("dirs", item)
        card.setStyleSheet(self._item_qss("BootDirCard", frozen=frozen))
        card.set_frozen(frozen)
        row = QHBoxLayout(card)
        row.setContentsMargins(6, 0, 8, 0)
        row.setSpacing(6)
        icon = _PixBox(self._pix(item.get("path") or "", _FOLDER_ICON), _FOLDER_ICON)
        row.addWidget(icon, 0, Qt.AlignVCenter)
        row.addLayout(self._one_line(item.get("name") or "", item.get("path") or ""), 1)
        return card

    def _site_card(self, item: dict) -> QFrame:
        card = _PickCard(
            self, "sites", item.get("id") or "",
            lambda multi, it=item: self._pick("sites", it, multi),
            lambda it=item: self._open_site(it),
        )
        card.setObjectName("BootSiteCard")
        card.setProperty("bootKind", "sites")
        card.setProperty("bootId", item.get("id") or "")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(self._item_qss("BootSiteCard"))
        card.setFixedHeight(28)
        address = self.item_address(item)
        name = item.get("name") or address
        card.setToolTip(name + "\n" + address)
        row = QHBoxLayout(card)
        row.setContentsMargins(6, 2, 6, 2)
        row.setSpacing(6)
        icon = _pass_clicks(QLabel())
        icon.setFixedSize(18, 18)
        if item.get("path"):
            icon.setPixmap(self._pix(address, 18))
        else:
            icon.setText(name[:1].upper())
            icon.setAlignment(Qt.AlignCenter)
            icon.setStyleSheet("background:%s;color:white;border-radius:4px;font-size:12px;" % _hue(address))
        row.addWidget(icon)
        label = _pass_clicks(_ElideLabel(name))
        label.set_full(name)
        label.setStyleSheet(self._label_qss(tk("text")))
        row.addWidget(label, 1)
        return card

    def _one_line(self, primary: str, secondary: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        name = _pass_clicks(_ElideLabel(primary))
        name.set_full(primary)
        font = QFont("Microsoft YaHei")
        font.setPixelSize(14)
        font.setBold(True)
        name.setFont(font)
        name.setStyleSheet(self._label_qss(tk("text")) + "font-size:14px;font-weight:700;")
        # Ignored 会让布局不认固定宽度，名字和路径会叠在一起。
        name.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        name.setFixedWidth(min(QFontMetrics(font).horizontalAdvance(primary) + 10, 168))
        extra = _pass_clicks(_ElideLabel(secondary))
        extra.set_full(secondary)
        extra.setStyleSheet(self._label_qss(tk("text_mut")))
        row.addWidget(name, 0, Qt.AlignVCenter)
        row.addWidget(extra, 1, Qt.AlignVCenter)
        return row

    def _app_tile(self, item: dict) -> QFrame:
        tile = _AppTile(
            self, "apps", item.get("id") or "",
            lambda multi, it=item: self._pick("apps", it, multi),
            lambda it=item: self._open_app(it),
        )
        tile.setObjectName("BootAppTile")
        tile.setProperty("bootKind", "apps")
        tile.setProperty("bootId", item.get("id") or "")
        tile.setAttribute(Qt.WA_StyledBackground, True)
        frozen = not self._item_ready("apps", item)
        tile.setStyleSheet(self._item_qss("BootAppTile", frozen=frozen))
        tile.set_frozen(frozen)
        col = QVBoxLayout(tile)
        col.setContentsMargins(4, 4, 4, 4)
        col.setSpacing(2)
        icon = _pass_clicks(QLabel())
        icon.setFixedSize(_APP_ICON, _APP_ICON)
        icon.setAlignment(Qt.AlignCenter)
        target = item.get("target") or ""
        lnk = boot_desk.shortcut_path(item.get("lnk") or "")
        pix = self._pix(target, _APP_ICON)
        if pix.isNull():
            pix = self._pix(lnk, _APP_ICON)
        icon.setPixmap(pix)
        icon.setStyleSheet(self._label_qss(tk("text")))
        col.addWidget(icon, 0, Qt.AlignHCenter)
        name = _pass_clicks(_ElideLabel(item.get("name") or ""))
        name.set_full(item.get("name") or "")
        name.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        name_font = name.font()
        name_font.setPixelSize(_APP_NAME_PX)
        name.setFont(name_font)
        name.setStyleSheet(self._label_qss(tk("text")) + "font-size:%dpx;" % _APP_NAME_PX)
        col.addWidget(name)
        return tile

    # ── 添加 / 删除 ───────────────────────────────────────────

    def _named_frames(self, name: str):
        frames = list(self.findChildren(QFrame, name))
        if name != "BootSiteCard":
            return frames
        root = (getattr(self, "card_sites", None) or {}).get("card")
        if root is None:
            return frames
        seen = {id(widget) for widget in frames}
        for widget in root.findChildren(QFrame, name):
            if id(widget) not in seen:
                frames.append(widget)
        return frames

    def _sites_on_marks(self):
        root = (getattr(self, "card_sites", None) or {}).get("card")
        if root is None:
            return None
        marks = getattr(self.window(), "page_marks", None)
        if marks is None or root.parentWidget() is not getattr(marks, "boot_sites_host", None):
            return None
        return marks

    def _add_dir(self):
        choose_path(self, "添加目录", "dir", self._add_directories)

    def _add_directories(self, paths):
        added, skipped = self._take_dirs(paths)
        self._report_added("目录", added, skipped)

    def _record_current_dirs(self):
        thread = self._record_dirs_thread
        if thread is not None and thread.isRunning():
            return
        btn = (self.card_dirs or {}).get("btn_record")
        if btn is not None:
            btn.setEnabled(False)
        thread = _OpenFoldersThread(self)
        self._record_dirs_thread = thread
        thread.ready.connect(self._on_open_folders_ready)
        thread.failed.connect(self._on_open_folders_failed)
        thread.finished.connect(self._on_record_dirs_thread_finished)
        thread.start()

    def shutdown(self):
        """关窗前等「记录当前」的后台枚举线程结束，避免 QThread 被销毁时仍在运行。"""
        thread = getattr(self, "_record_dirs_thread", None)
        if thread is None:
            return
        try:
            if thread.isRunning():
                try:
                    thread.ready.disconnect()
                    thread.failed.disconnect()
                except Exception:
                    pass
                thread.quit()
                thread.wait(3000)
        except RuntimeError:
            pass

    def _on_record_dirs_thread_finished(self):
        btn = (self.card_dirs or {}).get("btn_record")
        if btn is not None:
            btn.setEnabled(True)

    def _on_open_folders_failed(self, message: str):
        self._set_status("读已打开的目录失败：%s" % message, ok=False)

    def _on_open_folders_ready(self, items):
        seen = {os.path.normcase(os.path.abspath(x.get("path") or "")) for x in self._dirs}
        fresh = []
        for item in items or []:
            path = str(item.get("path") or "").strip()
            if not path or not os.path.isdir(path):
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            name = str(item.get("name") or "").strip() or os.path.basename(path) or path
            fresh.append({"name": name, "path": os.path.abspath(path)})
        if not fresh:
            self._set_status("没有新的。", warn=True)
            return
        form = _RecordDirsForm(fresh, self)
        form.present(lambda: self._add_recorded(form.selected_paths()))

    def _add_recorded(self, paths):
        if not paths:
            self._set_status("没有选择要添加的目录。", warn=True)
            return
        added, skipped = self._take_dirs(paths)
        if added:
            self._report_added("目录", added, skipped)
        else:
            self._set_status("没有新的。", warn=True)

    def _favorite_drop_entries(self, mime, kind, ident):
        if kind in ("dirs", "apps"):
            source = next((x for x in self._pool_for(kind) if x["id"] == ident), None)
            if not source:
                return []
            path = self.item_address(source)
            if kind == "apps":
                link = boot_desk.shortcut_path(source.get("lnk") or "")
                if link and os.path.isfile(link):
                    path = link
            return [dict(path=path, name=source["name"], note=source.get("note", ""))]
        if self.marks and mime.hasFormat("application/x-marks-ids"):
            nodes = (self.marks.store.get(key) for key in self.marks._mime_ids(mime))
            return [dict(url=node["url"], name=node.get("title"), note=node.get("note", ""))
                    for node in nodes if node and node.get("url")]
        entries = []
        for url in mime.urls():
            if url.isLocalFile():
                entries.append({"path": url.toLocalFile()})
            elif url.scheme() in ("http", "https"):
                entries.append({"url": url.toString()})
        return entries

    def _add_favorite(self):
        choose_path(self, "添加开机常用 · 网址、文件夹、程序或文件", "favorite", self._append_favorites)

    def _append_favorites(self, entries):
        if self.marks:
            self.marks._commit_detail()
        known = {os.path.normcase(x["path"]) if x.get("path") else x["url"].rstrip("/").lower()
                 for x in self._sites}
        added = []
        for entry in self._clean_sites(entries):
            if entry.get("path"):
                key = os.path.normcase(entry["path"])
            else:
                url = QUrl(entry["url"])
                if not url.isValid() or not url.host():
                    continue
                key = entry["url"].rstrip("/").lower()
            if key not in known:
                added.append(entry)
        if not added:
            self._set_status("没有新增快捷项，请检查地址是否有效或重复。", warn=True)
            return False
        if self.marks and self.marks._selected:
            self.marks._select_ids([])
        self._sites.extend(added)
        self._sel_undo = []
        self._sel = [("sites", added[-1]["id"])]
        self._site_prefer = added[-1]["id"]
        self._rebuild_sites()
        QTimer.singleShot(0, self._scroll_to_favorite)
        self._mark()
        self._set_status("已添加 %d 个常用项。" % len(added))

    def _scroll_to_favorite(self):
        host = self.card_sites["host"]
        host.layout().activate()
        host.adjustSize()
        for card in self._host_cards(host):
            if card._item_id == self._site_prefer:
                self.card_sites["scroll"].ensureWidgetVisible(card, 0, 2)
                break

    def update_site_fields(self, ident: str, name: str, url: str, note=None) -> bool:
        """网站集详情改开机常用的一条。没变化不写。不进收藏库。"""
        item = next((x for x in self._sites if x.get("id") == ident), None)
        if item is None:
            raise ValueError("这个网站已经不在了。")
        title = (name or "").strip()
        if not title:
            raise ValueError("显示名称不能为空。")
        raw = (url or "").strip()
        head = raw.split(":", 1)[0].lower() if ":" in raw else ""
        if head and head not in ("http", "https"):
            raise ValueError("只接受 http 和 https 网址。")
        clean = boot_desk.normalize_url(raw)
        if not clean or clean in ("https://", "http://"):
            raise ValueError("先写网址。")
        key = clean.rstrip("/").lower()
        old = boot_desk.normalize_url(item.get("url") or "").rstrip("/").lower()
        if key != old and any(
            boot_desk.normalize_url(x.get("url") or "").rstrip("/").lower() == key
            for x in self._sites
            if x.get("id") != ident
        ):
            raise ValueError("已经有了。")
        note = item.get("note", "") if note is None else note.strip()
        if item.get("name") == title and item.get("url") == clean and item.get("note", "") == note:
            return False
        item["note"] = note
        item["name"] = title
        item["url"] = clean
        self._rebuild_sites()
        self._mark()
        return True

    def _add_app(self):
        choose_path(self, "添加程序或快捷方式", "app", self._add_programs)

    def _add_programs(self, paths):
        added, skipped, failed = self._take_apps(paths)
        self._report_added("程序", added, skipped, failed)

    def _pick(self, kind: str, item: dict, multi=False):
        iid = str(item.get("id") or "")
        if not iid:
            return
        # 已经去点新卡，误清掉的那一组就不再恢复。
        if self._sel_undo:
            self._sel_undo = []
            self._clear_undo_status()
        key = (kind, iid)
        if self.marks:
            self.marks._commit_detail()
            if self.marks._selected:
                self.marks._select_ids([])
        if not multi:
            self._sel = [key]
        elif key in self._sel:
            self._sel = [k for k in self._sel if k != key]
        else:
            self._sel.append(key)
        if kind == "sites":
            self._site_prefer = iid if key in self._sel else ""
        self._apply_pick_style()

    def _selected_items(self):
        pools = {"dirs": self._dirs, "sites": self._sites, "apps": self._apps}
        out = []
        kept = []
        for kind, iid in self._sel:
            item = next((x for x in pools.get(kind) or [] if x.get("id") == iid), None)
            if item is None:
                continue
            kept.append((kind, iid))
            out.append((kind, item))
        self._sel = kept
        return out

    def _apply_pick_style(self):
        any_ready = False
        for kind, section, items in (("dirs", self.card_dirs, self._dirs),
                                     ("sites", self.card_sites, self._sites),
                                     ("apps", self.card_apps, self._apps)):
            ready = any(self._item_ready(kind, item) for item in items)
            any_ready |= ready
            if section:
                section["open"].setEnabled(ready)
        self.btn_all.setEnabled(any_ready)
        available = {
            (kind, item.get("id"))
            for kind, items in (("dirs", self._dirs), ("sites", self._sites), ("apps", self._apps))
            for item in items
        }
        self._sel = [key for key in self._sel if key in available]
        self._sel_undo = [key for key in self._sel_undo if key in available]
        chosen = set(self._sel)
        for name in ("BootDirCard", "BootSiteCard", "BootAppTile"):
            for card in self._named_frames(name):
                key = (str(card.property("bootKind") or ""), str(card.property("bootId") or ""))
                frozen = bool(card.property("bootFrozen"))
                picked = key in chosen
                if card.property("bootPicked") != picked:
                    card.setProperty("bootPicked", picked)
                    card.setStyleSheet(self._item_qss(name, picked, frozen))
                    if frozen:
                        card.graphicsEffect().setOpacity(0.7 if picked else 0.4)
        items = self._selected_items()
        self._sync_actions()
        site_count = sum(1 for kind, _item in items if kind == "sites")
        if hasattr(self, "btn_site_delete"):
            self.btn_site_delete.setEnabled(site_count > 0)
            self.btn_site_delete.setCursor(
                Qt.PointingHandCursor if site_count > 0 else Qt.ArrowCursor
            )
            self._restyle_site_delete(enabled=site_count > 0)
        self._emit_site_detail()
        if self.marks:
            self.marks.show_boot_selection(items)

    def _emit_site_detail(self):
        """独立使用的网站集也可挂载开机常用卡片。"""
        if self.marks:
            return
        if self._emitting_site:
            return
        sites = [item for kind, item in self._selected_items() if kind == "sites"]
        prefer = self._site_prefer or ""
        chosen = None
        if prefer:
            chosen = next((item for item in sites if item.get("id") == prefer), None)
        if chosen is None and self._site_detail_id:
            chosen = next((item for item in sites if item.get("id") == self._site_detail_id), None)
        if chosen is None and len(sites) == 1:
            chosen = sites[0]
        new_id = str(chosen.get("id") or "") if chosen else ""
        force = self._site_detail_refresh
        self._site_detail_refresh = False
        if not force and new_id == self._site_detail_id:
            return
        fn = self.on_site_detail
        self._emitting_site = True
        try:
            if callable(fn):
                fn(chosen if new_id else None, force)
        finally:
            self._emitting_site = False
            self._site_detail_id = new_id

    def _clear_undo_status(self):
        if getattr(self.lbl_status, "_full", "") != "选中已取消，可点「恢复选中」。":
            return
        self.lbl_status.set_full(_HINT)
        self.lbl_status.setToolTip(_HINT)
        self.lbl_status.setStyleSheet(self._label_qss(tk("text")))

    def _clear_selection(self):
        if not self._sel:
            return
        # 只记住误清掉的多选。只剩一张时，再点一次就能选回来。
        if len(self._sel) > 1:
            self._sel_undo = list(self._sel)
        else:
            self._sel_undo = []
            self._clear_undo_status()
        self._site_prefer = ""
        self._sel = []
        self._apply_pick_style()
        if self._sel_undo:
            self._set_status("选中已取消，可点「恢复选中」。", warn=True)

    def _restore_selection(self):
        self._sel = list(self._sel_undo)
        self._sel_undo = []
        self._apply_pick_style()
        n = len(self._selected_items())
        if n:
            self._set_status("已恢复选中 %s 项。" % n, ok=True)
        else:
            self._set_status("原先选中的内容已经不在了。", ok=False)

    def _on_open_sel_clicked(self):
        if self._sel_undo and not self._sel:
            self._restore_selection()
            return
        self._open_selected()

    def _press_hits_blank(self, obj) -> bool:
        widget = obj if isinstance(obj, QWidget) else None
        # 开机常用挂到网站集后，父级不再是本页，空白要认这张卡本身。
        sites_card = (getattr(self, "card_sites", None) or {}).get("card")
        while widget is not None:
            if isinstance(widget, (_BootItem, QAbstractButton, QScrollBar)):
                return False
            if widget is self or widget is sites_card:
                return True
            widget = widget.parentWidget()
        return False

    def _watch_clicks(self, root):
        if root is None:
            return
        widgets = [root]
        try:
            widgets.extend(root.findChildren(QWidget))
        except Exception:
            pass
        for widget in widgets:
            if widget.property("_bootDropFilter"):
                continue
            widget.installEventFilter(self)
            widget.setProperty("_bootDropFilter", True)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._press_hits_blank(self):
            self._clear_selection()
        super().mousePressEvent(event)

    def _rename_selected(self):
        if self.marks and len(self._sel) == 1:
            field = self.marks.detail.ed_name
            field.setFocus()
            field.selectAll()

    def _restyle_site_delete(self, enabled: bool = None):
        button = getattr(self, "btn_site_delete", None)
        if button is None:
            return
        button.setStyleSheet(_site_delete_qss())
        if enabled is None:
            enabled = button.isEnabled()
        color = tk("text") if enabled else tk("text_mut")
        button.setIcon(_trash_icon(color, 16))

    def _delete_sites_from_card(self):
        self._drop_items([(k, v) for k, v in self._selected_items() if k == "sites"])

    def _delete_selected(self):
        self._drop_items(self._selected_items())

    def _drop_items(self, items):
        if not items:
            return
        removed = {}
        drop = {}
        for kind, item in items:
            drop.setdefault(kind, set()).add(item.get("id"))
            if kind != "apps":
                continue
            try:
                path = Path(boot_desk.shortcut_path(item.get("lnk") or ""))
                if path.is_file() and not any(x.get("path") == str(path) for x in self._sites):
                    removed[path] = path.read_bytes()
                    boot_desk.remove_shortcut(item.get("lnk") or "")
            except Exception:
                log.exception("删除快捷方式副本失败")
        self._sel_undo = []
        self._sel = [key for key in self._sel if key[1] not in drop.get(key[0], ())]
        if "dirs" in drop:
            self._dirs = [x for x in self._dirs if x.get("id") not in drop["dirs"]]
            self._rebuild_dirs()
        if "sites" in drop:
            self._sites = [x for x in self._sites if x.get("id") not in drop["sites"]]
            self._rebuild_sites()
        if "apps" in drop:
            self._apps = [x for x in self._apps if x.get("id") not in drop["apps"]]
            self._rebuild_apps()
        self._apply_pick_style()
        self._mark(removed=removed)
        self._set_status("已移除 %d 项，可撤销。" % len(items))

    def _arm_drop_tree(self, root, kind: str):
        self._arm_tree(root, external_kind=kind)

    def _arm_tree(self, root, external_kind=None):
        if root is None:
            return
        widgets = [root]
        try:
            widgets.extend(root.findChildren(QWidget))
        except Exception:
            pass
        for widget in widgets:
            widget.setAcceptDrops(True)
            if external_kind:
                widget.setProperty("bootDrop", external_kind)
            if not widget.property("_bootDropFilter"):
                widget.installEventFilter(self)
                widget.setProperty("_bootDropFilter", True)

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if self._press_hits_blank(obj):
                self._clear_selection()
        if etype in (QEvent.DragLeave, QEvent.Drop):
            for part in (self.card_dirs, self.card_apps):
                part["drop"].set_active(False)
        if etype == QEvent.DragLeave:
            self._clear_reorder_lines_outside()
            return super().eventFilter(obj, event)
        if etype in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            src_kind, src_id = _boot_mime(event.mimeData())
            if obj.property("bootDrop") == "sites" and src_kind != "sites":
                entries = self._favorite_drop_entries(event.mimeData(), src_kind, src_id)
                if entries:
                    if event.type() == QEvent.Drop:
                        self._append_favorites(entries)
                    if event.possibleActions() & Qt.CopyAction:
                        event.setDropAction(Qt.CopyAction)
                        event.accept()
                    else:
                        event.acceptProposedAction()
                else:
                    event.ignore()
                return True
            if src_kind and src_id:
                return self._filter_reorder(obj, event, src_kind, src_id)
            kind = ""
            try:
                kind = str(obj.property("bootDrop") or "")
            except Exception:
                kind = ""
            if kind in ("dirs", "apps"):
                if etype in (QEvent.DragEnter, QEvent.DragMove):
                    accepted = self._drop_acceptable(kind, event.mimeData())
                    part = self.card_dirs if kind == "dirs" else self.card_apps
                    part["drop"].set_active(accepted)
                    if accepted:
                        event.acceptProposedAction()
                    else:
                        event.ignore()
                    return True
                if etype == QEvent.Drop:
                    self._handle_drop(kind, event.mimeData())
                    event.acceptProposedAction()
                    return True
        return super().eventFilter(obj, event)

    def _section_kind(self, obj) -> str:
        widget = obj
        while widget is not None:
            try:
                kind = str(widget.property("bootSection") or "")
            except Exception:
                kind = ""
            if kind in ("dirs", "sites", "apps"):
                return kind
            if widget is self:
                break
            widget = widget.parentWidget()
        return ""

    def _host_for(self, kind: str):
        section = {"dirs": self.card_dirs, "sites": self.card_sites, "apps": self.card_apps}.get(kind)
        if not section:
            return None
        return section.get("host")

    def _pool_for(self, kind: str):
        return {"dirs": self._dirs, "sites": self._sites, "apps": self._apps}.get(kind) or []

    @staticmethod
    def _widget_in(obj, host) -> bool:
        widget = obj
        while widget is not None:
            if widget is host:
                return True
            widget = widget.parentWidget()
        return False

    def _host_cards(self, host):
        cards = []
        try:
            found = host.findChildren(_BootItem)
        except Exception:
            return cards
        for card in found:
            if card.parentWidget() is not host:
                continue
            geom = card.geometry()
            if not geom.isValid() or geom.isEmpty():
                continue
            cards.append(card)
        return cards

    def _drop_plan(self, host, kind: str, src_id: str, pos):
        """返回 (target_id, insert_after)。target_id 为空表示末尾。顺序不会变则返回 None。"""
        cards = self._host_cards(host)
        if not cards:
            return None
        flow = bool(host.property("bootFlow"))
        if flow:
            # 落在卡片上：左半插到前面，右半插到后面。落在缝里：按阅读顺序找插入点。
            hit = next((card for card in cards if card.geometry().contains(pos)), None)
            if hit is not None:
                target_id = hit._item_id
                insert_after = pos.x() >= hit.geometry().center().x()
            else:
                ordered = sorted(cards, key=lambda card: (card.geometry().top(), card.geometry().left()))
                target_id, insert_after = "", True
                for card in ordered:
                    geom = card.geometry()
                    before_row = pos.y() < geom.top()
                    on_row = geom.top() <= pos.y() <= geom.bottom() and pos.x() < geom.center().x()
                    if before_row or on_row:
                        target_id, insert_after = card._item_id, False
                        break
        else:
            cards.sort(key=lambda card: (card.geometry().top(), card.geometry().left()))
            target_id, insert_after = "", True
            for card in cards:
                if pos.y() < card.geometry().center().y():
                    target_id, insert_after = card._item_id, False
                    break
        _items, changed = _reorder_list(self._pool_for(kind), src_id, target_id, insert_after)
        if not changed:
            return None
        return target_id, insert_after

    def _gap_line(self, host, card, after: bool, flow: bool) -> QRect:
        geom = card.geometry()
        lay = host.layout()
        if flow:
            try:
                gap = int(lay.horizontalSpacing())
            except Exception:
                gap = 10
            x = geom.right() + gap // 2 if after else geom.left() - gap // 2 - 1
            x = max(0, min(x, max(0, host.width() - 2)))
            return QRect(x, geom.top(), 2, geom.height())
        try:
            gap = int(lay.spacing())
        except Exception:
            gap = 8
        y = geom.bottom() + gap // 2 if after else geom.top() - gap // 2 - 1
        y = max(0, min(y, max(0, host.height() - 2)))
        return QRect(geom.left(), y, geom.width(), 2)

    def _show_plan_line(self, host, target_id: str, insert_after: bool):
        cards = self._host_cards(host)
        if not cards:
            host.clear_drop_line()
            return
        flow = bool(host.property("bootFlow"))
        if not target_id:
            last = max(cards, key=lambda card: (card.geometry().bottom(), card.geometry().right()))
            host.set_drop_line(self._gap_line(host, last, True, flow))
            return
        card = next((item for item in cards if item._item_id == target_id), None)
        if card is None:
            host.clear_drop_line()
            return
        host.set_drop_line(self._gap_line(host, card, insert_after, flow))

    def _filter_reorder(self, obj, event, src_kind: str, src_id: str) -> bool:
        section = self._section_kind(obj)
        host = self._host_for(src_kind)
        if section != src_kind or host is None or not self._widget_in(obj, host):
            event.ignore()
            return True
        pos = host.mapFromGlobal(QCursor.pos())
        plan = self._drop_plan(host, src_kind, src_id, pos)
        if event.type() == QEvent.Drop:
            if plan is not None:
                target_id, insert_after = plan
                self._apply_reorder(src_kind, src_id, target_id, insert_after)
            host.clear_drop_line()
            event.acceptProposedAction()
            return True
        event.acceptProposedAction()
        if plan is None:
            host.clear_drop_line()
        else:
            target_id, insert_after = plan
            self._show_plan_line(host, target_id, insert_after)
        return True

    def _apply_reorder(self, kind: str, src_id: str, target_id: str, insert_after: bool):
        pool = self._pool_for(kind)
        items, changed = _reorder_list(pool, src_id, target_id, insert_after)
        if not changed:
            return
        if kind == "dirs":
            self._dirs = items
        elif kind == "sites":
            self._sites = items
        elif kind == "apps":
            self._apps = items
        else:
            return
        self._mark()
        self._schedule_rebuild(kind)

    def _schedule_rebuild(self, kind: str):
        self._reorder_rebuild_kind = kind
        if self._reorder_rebuild_queued:
            return
        self._reorder_rebuild_queued = True
        QTimer.singleShot(0, self._flush_reorder_rebuild)

    def _flush_reorder_rebuild(self):
        self._reorder_rebuild_queued = False
        kind = self._reorder_rebuild_kind
        self._reorder_rebuild_kind = ""
        rebuild = {
            "dirs": self._rebuild_dirs,
            "sites": self._rebuild_sites,
            "apps": self._rebuild_apps,
        }.get(kind)
        if rebuild is not None:
            rebuild()

    def _clear_reorder_lines(self):
        for section in (getattr(self, "card_dirs", None), getattr(self, "card_sites", None), getattr(self, "card_apps", None)):
            host = section.get("host") if isinstance(section, dict) else None
            if host is not None and hasattr(host, "clear_drop_line"):
                host.clear_drop_line()

    def _clear_reorder_lines_outside(self):
        pos = QCursor.pos()
        for section in (getattr(self, "card_dirs", None), getattr(self, "card_sites", None), getattr(self, "card_apps", None)):
            host = section.get("host") if isinstance(section, dict) else None
            if host is None or not hasattr(host, "clear_drop_line"):
                continue
            if not host.rect().contains(host.mapFromGlobal(pos)):
                host.clear_drop_line()

    @staticmethod
    def _mime_paths(mime) -> list:
        paths = []
        if mime is None or not mime.hasUrls():
            return paths
        for url in mime.urls():
            local = url.toLocalFile()
            if local:
                paths.append(local)
        return paths

    def _drop_acceptable(self, kind: str, mime) -> bool:
        if mime is None:
            return False
        if not mime.hasUrls() and not mime.hasFormat("text/uri-list"):
            return False
        paths = self._mime_paths(mime)
        if not paths:
            return True
        if kind == "dirs":
            return any(os.path.isdir(p) for p in paths)
        return any(_is_program_file(p) for p in paths)

    def _handle_drop(self, kind: str, mime):
        paths = self._mime_paths(mime)
        if kind == "dirs":
            folders = [p for p in paths if os.path.isdir(p)]
            if not folders:
                self._set_status("目录这里只能拖文件夹。", ok=False)
                return
            added, skipped = self._take_dirs(folders)
            self._report_added("目录", added, skipped)
            return
        programs = [p for p in paths if _is_program_file(p)]
        if not programs:
            self._set_status("程序这里只能拖 exe 或快捷方式。", ok=False)
            return
        added, skipped, failed = self._take_apps(programs)
        self._report_added("程序", added, skipped, failed)

    def _take_dirs(self, paths) -> tuple:
        added = 0
        skipped = 0
        last_id = ""
        seen = {os.path.normcase(os.path.abspath(x.get("path") or "")) for x in self._dirs}
        for raw in paths:
            path = os.path.abspath(raw)
            if not os.path.isdir(path):
                skipped += 1
                continue
            key = os.path.normcase(path)
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            item = {
                "id": _new_id(),
                "name": os.path.basename(path) or path,
                "path": path,
            }
            self._dirs.append(item)
            last_id = item["id"]
            added += 1
        if added:
            self._sel_undo = []
            self._sel = [("dirs", last_id)]
            self._rebuild_dirs()
            self._mark()
        return added, skipped

    def _take_apps(self, paths) -> tuple:
        added = 0
        skipped = 0
        failed = []
        created = {}
        last_id = ""
        for raw in paths:
            if not _is_program_file(raw):
                skipped += 1
                continue
            name = os.path.splitext(os.path.basename(raw))[0]
            try:
                saved = boot_desk.install_program(raw, name)
            except boot_desk.BootDeskError as exc:
                failed.append(str(exc))
                continue
            except Exception as exc:
                log.exception("添加程序失败")
                failed.append(str(exc))
                continue
            lnk = saved.get("lnk") or ""
            target = (saved.get("target") or "").strip()
            duplicate = any((x.get("lnk") or "").lower() == lnk.lower() for x in self._apps)
            if not duplicate and target:
                duplicate = any(
                    os.path.normcase(x.get("target") or "") == os.path.normcase(target)
                    for x in self._apps
                )
            if duplicate:
                if saved.get("created"):
                    try:
                        boot_desk.remove_shortcut(lnk)
                    except Exception:
                        log.exception("收回重复快捷方式失败")
                skipped += 1
                continue
            if saved.pop("created", None):
                path = Path(boot_desk.shortcut_path(lnk))
                try:
                    created[path] = path.read_bytes()
                except OSError:
                    log.warning("无法读取新快捷方式，撤销时保留副本")
            saved["id"] = _new_id()
            saved["name"] = name
            self._apps.append(saved)
            last_id = saved["id"]
            added += 1
        if added:
            self._sel_undo = []
            self._sel = [("apps", last_id)]
            self._rebuild_apps()
            self._mark(created=created)
        return added, skipped, failed

    def _report_added(self, label: str, added: int, skipped: int, failed=None):
        failed = failed or []
        if added and not skipped and not failed:
            self._set_status("已添加 %s 个%s。" % (added, label), ok=True)
            return
        if not added and not failed:
            self._set_status("已经有了。", warn=True)
            return
        if failed and not added:
            self._set_status(failed[0], ok=False)
            return
        extra = (" " + failed[0]) if failed else ""
        dup = "，%s 个重复未添加" % skipped if skipped else ""
        self._set_status(
            "已添加 %s 个%s%s。%s" % (added, label, dup, extra),
            ok=not failed,
        )

    # ── 打开 ──────────────────────────────────────────────────

    def _set_status(self, text: str, ok: bool = True, warn: bool = False):
        if warn:
            color = tk("warn")
        else:
            color = tk("ok") if ok else tk("err")
        self.lbl_status.set_full(text)
        self.lbl_status.setToolTip(text)
        self.lbl_status.setStyleSheet(self._label_qss(color))
        marks = self._sites_on_marks()
        if marks is not None and marks is not self.marks and hasattr(marks, "_set_status"):
            marks._set_status(text, ok=ok, warn=warn)

    def _open_dir(self, item: dict) -> bool:
        path = item.get("path") or ""
        if not os.path.isdir(path):
            self._set_status("找不到目录：%s" % path, ok=False)
            return False
        try:
            os.startfile(path)
        except Exception as exc:
            log.exception("打开目录失败")
            self._set_status("打开目录失败：%s" % exc, ok=False)
            return False
        return True

    def _open_site(self, item: dict) -> bool:
        if item.get("path"):
            try:
                os.startfile(item["path"])
                return True
            except OSError:
                self._set_status("无法打开：" + item["path"], ok=False)
                return False
        url = boot_desk.normalize_url(item.get("url") or "")
        if not url:
            self._set_status("网址是空的。", ok=False)
            return False
        if not QDesktopServices.openUrl(QUrl(url)):
            self._set_status("打不开网站：%s" % url, ok=False)
            return False
        return True

    def _open_app(self, item: dict) -> bool:
        lnk = boot_desk.shortcut_path(item.get("lnk") or "")
        target = item.get("target") or ""
        path = lnk if lnk and os.path.isfile(lnk) else target
        if not path or not os.path.exists(path):
            self._set_status("找不到程序：%s" % (item.get("name") or ""), ok=False)
            return False
        try:
            os.startfile(path)
        except Exception as exc:
            log.exception("打开程序失败")
            self._set_status("打开程序失败：%s" % exc, ok=False)
            return False
        return True

    def _open_group(self, kind: str):
        if kind == "dirs":
            items = list(self._dirs)
            opener = self._open_dir
            empty = "还没有目录。"
        elif kind == "sites":
            items = list(self._sites)
            opener = self._open_site
            empty = "还没有常用项。"
        else:
            items = list(self._apps)
            opener = self._open_app
            empty = "还没有程序。"
        if not items:
            self._set_status(empty, ok=False)
            return
        ready = [item for item in items if self._item_ready(kind, item)]
        missing = len(items) - len(ready)
        if not ready:
            label = {"dirs": "目录", "sites": "常用项", "apps": "程序"}.get(kind, "内容")
            self._set_status("这台电脑上没有这些%s。" % label, ok=False)
            return
        failed = 0
        for item in ready:
            if not opener(item):
                failed += 1
        opened = len(ready) - failed
        if failed:
            self._set_status("打开了 %s 项，%s 项失败。" % (opened, failed), ok=False)
        elif missing:
            self._set_status("已打开 %s 项，%s 项这台电脑上没有。" % (opened, missing), warn=True)
        else:
            self._set_status("已打开 %s 项。" % opened, ok=True)

    def _open_selected(self):
        items = self._selected_items()
        if not items:
            self._set_status("先点选内容卡。", ok=False)
            return
        ready = [(kind, item) for kind, item in items if self._item_ready(kind, item)]
        missing = len(items) - len(ready)
        if not ready:
            self._set_status("这台电脑上没有选中的这些内容。", ok=False)
            return
        openers = {"dirs": self._open_dir, "sites": self._open_site, "apps": self._open_app}
        failed = []
        for kind, item in ready:
            if not openers[kind](item):
                failed.append(item.get("name") or kind)
        opened = len(ready) - len(failed)
        if failed:
            names = "、".join(failed[:6])
            self._set_status("打开了 %s 项，失败 %s 项：%s" % (opened, len(failed), names), ok=False)
        elif missing:
            self._set_status("已打开选中的 %s 项，%s 项这台电脑上没有。" % (opened, missing), warn=True)
        else:
            self._set_status("已打开选中的 %s 项。" % opened, ok=True)

    def _open_all(self):
        total = len(self._dirs) + len(self._sites) + len(self._apps)
        if total == 0:
            self._set_status("还没有记下目录、网站或程序。", ok=False)
            return
        failed = []
        missing = 0
        for item in self._dirs:
            if not self._item_ready("dirs", item):
                missing += 1
                continue
            path = item.get("path") or ""
            try:
                os.startfile(path)
            except Exception:
                log.exception("全部打开：目录失败")
                failed.append(item.get("name") or path)
        # 从下方列表拖入的常用项只打开一次。
        existing = {os.path.normcase(os.path.normpath(self.item_address(x)))
                    for x in self._dirs + self._apps if self.item_address(x)}
        existing.update(os.path.normcase(link) for x in self._apps
                        if (link := boot_desk.shortcut_path(x.get("lnk") or "")))
        for item in self._sites:
            if item.get("path") and os.path.normcase(item["path"]) in existing:
                total -= 1
                continue
            if not self._open_site(item):
                failed.append(item["name"])
        for item in self._apps:
            if not self._item_ready("apps", item):
                missing += 1
                continue
            lnk = boot_desk.shortcut_path(item.get("lnk") or "")
            target = item.get("target") or ""
            path = lnk if lnk and os.path.isfile(lnk) else target
            if not path or not os.path.exists(path):
                failed.append(item.get("name") or "程序")
                continue
            try:
                os.startfile(path)
            except Exception:
                log.exception("全部打开：程序失败")
                failed.append(item.get("name") or path)
        opened = total - missing - len(failed)
        if opened <= 0 and not failed:
            self._set_status("这台电脑上没有可打开的目录或程序。", ok=False)
            return
        if failed:
            names = "、".join(failed[:6])
            self._set_status("打开了 %s 项，失败 %s 项：%s" % (opened, len(failed), names), ok=False)
        elif missing:
            self._set_status("已打开 %s 项，%s 项这台电脑上没有。" % (opened, missing), warn=True)
        else:
            self._set_status("已打开全部 %s 项。" % opened, ok=True)

    def _open_settings(self):
        try:
            boot_desk.open_startup_settings()
        except Exception as exc:
            log.exception("打开系统启动设置失败")
            self._set_status("打不开系统启动设置：%s" % exc, ok=False)
