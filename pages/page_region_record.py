# pages/page_region_record.py
# ---------------------------------------------------------------------------
# 区域录屏：
#   · Alt+2 一律先进入选区/调整：无默认区域 → 定位+调整；有默认区域 → 直接调整
#   · 调整中再 Alt+2（或点「开始录制」）才正式开录
#   · 录制中外框（比录区大 1px，不进画面）
#   · 操作记录：左侧视频缩略图 + 单击播放（无独立预览区）
# ---------------------------------------------------------------------------

from __future__ import annotations

from utils import hotkey_map as hkmap
from pages.hotkey_settings import ShortcutLink
from styles.action_buttons import compact_folder_button, mark_action
import os
import sys
import subprocess
from datetime import datetime

from PyQt5.QtCore import (
    Qt, QRect, QRectF, QPoint, QTimer, QSize, pyqtSignal, QObject, QThread,
)
from PyQt5.QtGui import (
    QPainter, QColor, QPen, QFont, QPixmap, QBrush, QPolygon, QPainterPath,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QSizePolicy,
    QListWidget, QListWidgetItem, QApplication,
    QMessageBox, QAbstractItemView,
)

from styles.style_all import (
    PAGE_COLUMN_GAP, PAGE_ROW_GAP,
    TEXT_STYLE,
    theme,
    make_card,
    restyle_card_frame,
    apply_medium_button,
    apply_simple_record,
    tk,
    message_box_info, message_box_warn,
)
from styles.tool_widgets import OptionCell, OptionPair, ToolSwitch, tool_icon, paint_tool_empty
from utils.region_recorder import (
    RegionRecorder,
    REGION_RECORD_SUBDIR,
    MAX_SECONDS,
    find_ffmpeg,
    ffmpeg_missing_message,
    ensure_even,
    probe_video_info,
    format_duration,
)
from utils.logger import get_logger
from utils.file_utils import ensure_dir
from utils.qthread_util import ResultWorker, stop_qthread

log = get_logger(__name__)

TEXT_STYLE_T = TEXT_STYLE + " background: transparent;"


# 调整手柄命中半宽（逻辑像素）
_HANDLE = 7
_MIN_SIDE = 32
# 中心移动图标半径（逻辑像素）
_MOVE_GRIP = 18


def _open_in_file_manager(path, select=True):
    try:
        norm = os.path.normpath(path)
        if sys.platform.startswith("win"):
            if select and os.path.isfile(norm):
                subprocess.Popen(["explorer", "/select,", norm])
            else:
                os.startfile(norm if os.path.isdir(norm) else os.path.dirname(norm))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", norm] if select else ["open", norm])
        else:
            subprocess.Popen(["xdg-open", norm if os.path.isdir(norm) else os.path.dirname(norm)])
    except Exception:
        try:
            os.startfile(os.path.dirname(path))
        except Exception:
            log.exception("打开目录失败 path=%s", path)


def _open_file(path):
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        log.exception("打开文件失败 path=%s", path)


def _virtual_geometry() -> QRect:
    rect = QRect()
    for s in QApplication.screens() or []:
        rect = rect.united(s.geometry())
    if rect.isNull() or rect.width() < 1:
        scr = QApplication.primaryScreen()
        if scr:
            return QRect(scr.geometry())
        return QRect(0, 0, 1920, 1080)
    return rect


def logical_rect_to_gdigrab(rect: QRect):
    rect = rect.normalized()
    center = rect.center()
    screen = QApplication.screenAt(center) or QApplication.primaryScreen()
    dpr = float(screen.devicePixelRatio()) if screen else 1.0
    if dpr <= 0:
        dpr = 1.0
    virt = _virtual_geometry()
    x = int(round((rect.x() - virt.x()) * dpr))
    y = int(round((rect.y() - virt.y()) * dpr))
    w = ensure_even(int(round(rect.width() * dpr)))
    h = ensure_even(int(round(rect.height() * dpr)))
    return x, y, w, h


def rect_to_dict(r: QRect) -> dict:
    r = r.normalized()
    return {"x": int(r.x()), "y": int(r.y()), "w": int(r.width()), "h": int(r.height())}


def dict_to_rect(d) -> QRect | None:
    if not isinstance(d, dict):
        return None
    try:
        w, h = int(d.get("w") or 0), int(d.get("h") or 0)
        if w < _MIN_SIDE or h < _MIN_SIDE:
            return None
        return QRect(int(d.get("x") or 0), int(d.get("y") or 0), w, h)
    except (TypeError, ValueError):
        return None


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.2f} MB"


# ============================================================
# 初次框选
# ============================================================
class RegionSelectOverlay(QWidget):
    _DRAG_THRESH = 6

    def __init__(self, on_done, on_cancel):
        super().__init__()
        self.on_done = on_done
        self.on_cancel = on_cancel
        self.start = self.end = None
        self._dragging = False
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(_virtual_geometry())
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.start = e.pos()
            self.end = self.start
            self._dragging = False
            self.update()

    def mouseMoveEvent(self, e):
        if self.start is not None:
            self.end = e.pos()
            if (e.pos() - self.start).manhattanLength() >= self._DRAG_THRESH:
                self._dragging = True
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            self._finish_cancel()
            return
        if e.button() != Qt.LeftButton or self.start is None:
            return
        if self._dragging or (e.pos() - self.start).manhattanLength() >= self._DRAG_THRESH:
            local = QRect(self.start, e.pos()).normalized()
        else:
            local = None
        if local is None or local.width() < 10 or local.height() < 10:
            self._finish_cancel()
            return
        global_rect = QRect(
            self.mapToGlobal(local.topLeft()),
            self.mapToGlobal(local.bottomRight()),
        ).normalized()
        self.hide()
        self.close()
        try:
            self.on_done(global_rect)
        except Exception:
            log.exception("选区回调失败")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._finish_cancel()

    def _finish_cancel(self):
        self.hide()
        self.close()
        try:
            self.on_cancel()
        except Exception:
            log.exception("选区取消回调失败")

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        sel = QRect(self.start, self.end).normalized() if self._dragging else None
        if sel is not None:
            # Windows 会让完全透明的像素穿透鼠标，保留一档透明度以接收单击。
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.fillRect(sel, QColor(0, 0, 0, 1))
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.setPen(QPen(QColor("#EF4444"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(sel)
            txt = f"{sel.width()} × {sel.height()}"
            f = QFont()
            f.setPixelSize(13)
            p.setFont(f)
            tw = p.fontMetrics().horizontalAdvance(txt) + 12
            ty = sel.top() - 24 if sel.top() > 24 else sel.top() + 6
            tx = max(0, min(sel.left(), self.width() - tw))
            p.fillRect(tx, ty, tw, 20, QColor(0, 0, 0, 180))
            p.setPen(QColor("#ffffff"))
            p.drawText(tx + 6, ty + 15, txt)


# ============================================================
# 选区调整（移动 / 八向缩放）+ 底部操作条
# ============================================================
class RegionAdjustOverlay(QWidget):
    """定位完成后可拖动/缩放；Alt+2 确认开录，取消放弃。

    操作条是本窗体的子控件（不是独立顶层窗），保证「取消 / 开始录制」始终可点。
    遮罩每帧用 CompositionMode_Source 绝对绘制，避免 Windows 半透明窗重绘时越拖越暗。
    """

    confirmed = pyqtSignal(QRect)
    preview_requested = pyqtSignal(QRect)
    cancelled = pyqtSignal()

    # 选区外遮罩 alpha（绝对色，禁止叠加以免越拖越黑）
    _DIM_A = 88

    def __init__(self, global_rect: QRect):
        super().__init__()
        self._rect = global_rect.normalized()
        self._mode = None  # None | 'move' | 'n'|'s'|'e'|'w'|'ne'|...
        self._press = None
        self._orig = None
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setGeometry(_virtual_geometry())

        # 操作条：子控件（点得着），随选区贴边移动
        self._hint = QWidget(self)
        self._hint.setObjectName("RegionAdjustHint")
        self._hint.setAttribute(Qt.WA_StyledBackground, True)
        self._hint.setStyleSheet(
            "#RegionAdjustHint{"
            "  background: rgba(15, 23, 42, 236);"
            "  border: 1px solid rgba(255,255,255,0.18);"
            "  border-radius: 10px;"
            "}"
        )
        hl = QHBoxLayout(self._hint)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(8)
        default_tip = "拖动中心移动 · 拖边角缩放 · Esc 取消"
        tip = QLabel(default_tip)
        tip.setFixedWidth(tip.fontMetrics().horizontalAdvance(default_tip))
        tip.setStyleSheet("color:#F8FAFC; font-size:12px; background:transparent;")
        hl.addWidget(tip)
        self._tip = tip
        self._restore_tip = QTimer(self)
        self._restore_tip.setSingleShot(True)
        self._restore_tip.timeout.connect(lambda: tip.setText(default_tip))
        self._btn_ok = QPushButton(f"开始录制  {hkmap.label('start')}")
        self._btn_ok.setCursor(Qt.PointingHandCursor)
        self._btn_ok.setDefault(False)
        self._btn_ok.setAutoDefault(False)
        self._btn_ok.setFocusPolicy(Qt.NoFocus)
        self._btn_ok.setStyleSheet(
            "QPushButton{background:#EF4444;color:#fff;border:none;border-radius:6px;"
            "padding:6px 12px;font-weight:600;font-size:12px;}"
            "QPushButton:hover{background:#DC2626;}"
            "QPushButton:pressed{background:#B91C1C;}"
        )
        self._btn_ok.clicked.connect(self._confirm)
        self._btn_detect = QPushButton("识别窗口")
        self._btn_detect.setToolTip("将红框缩小到选区内的窗口，优先选取中心处的窗口")
        self._btn_detect.setCursor(Qt.PointingHandCursor)
        self._btn_detect.setFocusPolicy(Qt.NoFocus)
        self._btn_detect.clicked.connect(self._snap_window)
        hl.addWidget(self._btn_detect)
        hl.addWidget(self._btn_ok)
        self._btn_close = QPushButton("关闭")
        self._btn_close.setToolTip("保留当前选区并刷新预览，不开始录制")
        self._btn_close.setCursor(Qt.PointingHandCursor)
        self._btn_close.setDefault(False)
        self._btn_close.setAutoDefault(False)
        self._btn_close.setFocusPolicy(Qt.NoFocus)
        self._btn_close.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,0.14);color:#F8FAFC;"
            "border:1px solid rgba(255,255,255,0.28);border-radius:6px;"
            "padding:6px 14px;font-size:12px;font-weight:600;}"
            "QPushButton:hover{background:rgba(255,255,255,0.26);}"
            "QPushButton:pressed{background:rgba(255,255,255,0.34);}"
        )
        self._btn_detect.setStyleSheet(self._btn_close.styleSheet())
        self._btn_close.clicked.connect(self._close_with_preview)
        hl.addWidget(self._btn_close)
        self._hint.adjustSize()
        self._hint.setMinimumHeight(40)
        self._place_hint()
        self._hint.show()
        self._hint.raise_()

        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.OtherFocusReason)
        # 再抬一次操作条，避免被首次 show 盖住
        self._hint.raise_()

    def current_rect(self) -> QRect:
        return QRect(self._rect)

    def _local_rect(self) -> QRect:
        g = self._rect
        return QRect(
            self.mapFromGlobal(g.topLeft()),
            self.mapFromGlobal(g.bottomRight()),
        ).normalized()

    def _move_grip_rect(self) -> QRect:
        """选区中心的移动手柄矩形（本地坐标）。"""
        c = self._local_rect().center()
        g = _MOVE_GRIP
        return QRect(c.x() - g, c.y() - g, g * 2, g * 2)

    def _hit(self, pos: QPoint) -> str | None:
        # 点在操作条上：不启动拖拽（按钮自己处理点击）
        if self._hint.isVisible() and self._hint.geometry().contains(pos):
            return None
        r = self._local_rect()
        hs = _HANDLE
        x, y = pos.x(), pos.y()
        # 中心移动手柄优先
        if self._move_grip_rect().contains(pos):
            return "move"
        near_l = abs(x - r.left()) <= hs
        near_r = abs(x - r.right()) <= hs
        near_t = abs(y - r.top()) <= hs
        near_b = abs(y - r.bottom()) <= hs
        in_x = r.left() - hs <= x <= r.right() + hs
        in_y = r.top() - hs <= y <= r.bottom() + hs
        if near_t and near_l:
            return "nw"
        if near_t and near_r:
            return "ne"
        if near_b and near_l:
            return "sw"
        if near_b and near_r:
            return "se"
        if near_t and in_x:
            return "n"
        if near_b and in_x:
            return "s"
        if near_l and in_y:
            return "w"
        if near_r and in_y:
            return "e"
        # 选区内部（非边线）也可拖动移动
        if r.adjusted(hs, hs, -hs, -hs).contains(pos):
            return "move"
        return None

    def _cursor_for(self, mode: str | None):
        m = {
            "n": Qt.SizeVerCursor, "s": Qt.SizeVerCursor,
            "e": Qt.SizeHorCursor, "w": Qt.SizeHorCursor,
            "nw": Qt.SizeFDiagCursor, "se": Qt.SizeFDiagCursor,
            "ne": Qt.SizeBDiagCursor, "sw": Qt.SizeBDiagCursor,
            "move": Qt.SizeAllCursor,
        }
        return m.get(mode, Qt.ArrowCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self._cancel()
            return
        if e.button() != Qt.LeftButton:
            return
        mode = self._hit(e.pos())
        if not mode:
            return
        self._mode = mode
        self._press = e.globalPos()
        self._orig = QRect(self._rect)

    def mouseMoveEvent(self, e):
        if self._mode is None:
            self.setCursor(self._cursor_for(self._hit(e.pos())))
            return
        delta = e.globalPos() - self._press
        r = QRect(self._orig)
        m = self._mode
        if m == "move":
            r.translate(delta)
        else:
            if "n" in m:
                r.setTop(self._orig.top() + delta.y())
            if "s" in m:
                r.setBottom(self._orig.bottom() + delta.y())
            if "w" in m:
                r.setLeft(self._orig.left() + delta.x())
            if "e" in m:
                r.setRight(self._orig.right() + delta.x())
            r = r.normalized()
            if r.width() < _MIN_SIDE:
                if "w" in m:
                    r.setLeft(r.right() - _MIN_SIDE)
                else:
                    r.setRight(r.left() + _MIN_SIDE)
            if r.height() < _MIN_SIDE:
                if "n" in m:
                    r.setTop(r.bottom() - _MIN_SIDE)
                else:
                    r.setBottom(r.top() + _MIN_SIDE)
        # 限制在虚拟桌面内
        virt = _virtual_geometry()
        if r.width() > virt.width():
            r.setWidth(virt.width())
        if r.height() > virt.height():
            r.setHeight(virt.height())
        if r.left() < virt.left():
            r.moveLeft(virt.left())
        if r.top() < virt.top():
            r.moveTop(virt.top())
        if r.right() > virt.right():
            r.moveRight(virt.right())
        if r.bottom() > virt.bottom():
            r.moveBottom(virt.bottom())
        self._rect = r
        self._place_hint()
        # 整窗刷新，避免脏区叠加导致遮罩越来越深
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._mode = None
            self._press = None
            self._orig = None
            # 松手后保证操作条在最前、可点
            try:
                self._hint.raise_()
            except Exception:
                pass

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._cancel()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._confirm()

    def _place_hint(self):
        """把操作条贴在选区下方（空间不够则上方），坐标为本窗本地。"""
        self._hint.adjustSize()
        hw = max(self._hint.sizeHint().width(), 420)
        hh = max(self._hint.sizeHint().height(), 40)
        self._hint.setFixedSize(hw, hh)

        lr = self._local_rect()
        # 优先选区下方居中
        x = lr.center().x() - hw // 2
        y = lr.bottom() + 12
        if y + hh > self.height() - 8:
            y = lr.top() - hh - 12
        x = max(8, min(x, self.width() - hw - 8))
        y = max(8, min(y, self.height() - hh - 8))
        self._hint.move(x, y)
        self._hint.raise_()

    def _snap_window(self):
        from pages.page_screenshot import _enum_toplevel_window_rects

        candidates = []
        screens = QApplication.screens()
        for physical, _ in _enum_toplevel_window_rects(exclude_hwnd=int(self.winId())):
            logical = QRect()
            for screen in screens:
                geo = screen.geometry()
                dpr = screen.devicePixelRatio() or 1
                part = physical.intersected(QRect(geo.topLeft(), geo.size() * dpr))
                if not part.isEmpty():
                    logical = logical.united(QRect(
                        geo.topLeft() + (part.topLeft() - geo.topLeft()) / dpr,
                        part.size() / dpr))
            if min(logical.width(), logical.height()) < _MIN_SIDE:
                continue
            if self._rect.contains(logical):
                candidates.append(logical)
        if not candidates:
            self._tip.setText("未找到完整窗口，请扩大选区")
        else:
            center = self._rect.center()
            target = next((r for r in candidates if r.contains(center)), None)
            if target is None:
                target = max(candidates, key=lambda r: r.width() * r.height())
            self._rect = QRect(target)
            self._tip.setText(f"已识别窗口  {target.width()} × {target.height()}")
            self._place_hint()
            self.update()
        self._restore_tip.start(2400)

    def _close_with_preview(self):
        rect = QRect(self._rect)
        self._close_all()
        self.preview_requested.emit(rect)

    def _confirm(self):
        r = QRect(self._rect)
        self._close_all()
        self.confirmed.emit(r)

    def _cancel(self):
        self._close_all()
        self.cancelled.emit()

    def _close_all(self):
        self.hide()
        self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        lr = self._local_rect()

        # 关键：Windows 半透明分层窗若用 SourceOver 叠暗色，每拖一次会更黑。
        # 整帧用 Source 绝对写入固定 alpha，选区挖「几乎透明但仍可点」的洞。
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), QColor(0, 0, 0, self._DIM_A))
        # alpha=1：可接收鼠标（alpha=0 会点穿桌面，中心拖不动）
        if lr.isValid() and lr.width() > 0 and lr.height() > 0:
            p.fillRect(lr, QColor(0, 0, 0, 1))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)

        if not lr.isValid():
            return

        p.setPen(QPen(QColor("#EF4444"), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(lr)

        # 八向缩放手柄
        p.setBrush(QBrush(QColor("#EF4444")))
        p.setPen(Qt.NoPen)
        hs = 6
        pts = [
            lr.topLeft(), lr.topRight(), lr.bottomLeft(), lr.bottomRight(),
            QPoint(lr.center().x(), lr.top()), QPoint(lr.center().x(), lr.bottom()),
            QPoint(lr.left(), lr.center().y()), QPoint(lr.right(), lr.center().y()),
        ]
        for pt in pts:
            p.drawRect(pt.x() - hs // 2, pt.y() - hs // 2, hs, hs)

        # 中心移动图标（圆底 + 十字四向箭头）
        self._paint_move_grip(p, lr.center())

        txt = f"{self._rect.width()} × {self._rect.height()}"
        f = QFont()
        f.setPixelSize(13)
        p.setFont(f)
        tw = p.fontMetrics().horizontalAdvance(txt) + 12
        ty = lr.top() - 24 if lr.top() > 24 else lr.top() + 8
        tx = max(0, min(lr.left(), self.width() - tw))
        p.fillRect(tx, ty, tw, 20, QColor(0, 0, 0, 180))
        p.setPen(QColor("#ffffff"))
        p.drawText(tx + 6, ty + 15, txt)

    def _paint_move_grip(self, p: QPainter, center: QPoint):
        """选区正中：半透明圆 + 四向箭头，提示可拖拽移动。"""
        g = _MOVE_GRIP
        cx, cy = center.x(), center.y()
        # 圆底
        p.setPen(QPen(QColor("#FFFFFF"), 1.5))
        p.setBrush(QBrush(QColor(15, 23, 42, 210)))
        p.drawEllipse(QPoint(cx, cy), g, g)
        # 四向箭头（十字）
        p.setPen(QPen(QColor("#FFFFFF"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        arm = g - 6
        head = 5
        # 上下左右线
        p.drawLine(cx, cy - arm, cx, cy + arm)
        p.drawLine(cx - arm, cy, cx + arm, cy)
        # 箭头尖
        p.setBrush(QBrush(QColor("#FFFFFF")))
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygon([
            QPoint(cx, cy - arm - 1),
            QPoint(cx - head, cy - arm + head),
            QPoint(cx + head, cy - arm + head),
        ]))
        p.drawPolygon(QPolygon([
            QPoint(cx, cy + arm + 1),
            QPoint(cx - head, cy + arm - head),
            QPoint(cx + head, cy + arm - head),
        ]))
        p.drawPolygon(QPolygon([
            QPoint(cx - arm - 1, cy),
            QPoint(cx - arm + head, cy - head),
            QPoint(cx - arm + head, cy + head),
        ]))
        p.drawPolygon(QPolygon([
            QPoint(cx + arm + 1, cy),
            QPoint(cx + arm - head, cy - head),
            QPoint(cx + arm - head, cy + head),
        ]))

    def closeEvent(self, e):
        super().closeEvent(e)


# ============================================================
# 录制中：选区外框（整窗外扩，只在外侧 margin 画红边；中心透明不进画面）
# Windows 上「半透明 + stylesheet」细条几乎不可见，改用 paintEvent 实心绘制。
# ============================================================
class RecordingOutline(QWidget):
    """置顶镂空框：窗口比录区各大 M 像素，仅在外圈 M 宽画红色，录区内部完全透明。"""

    # 外扩厚度（逻辑像素）。≥2 才醒目；全部在录区外，gdigrab 录不到。
    MARGIN = 3

    def __init__(self, global_rect: QRect):
        super().__init__(None)
        self._m = int(self.MARGIN)
        r = global_rect.normalized()
        # 窗口覆盖录区 + 外侧 margin
        geo = r.adjusted(-self._m, -self._m, self._m, self._m)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        # 避免被当成子控件裁剪；强制顶层
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setGeometry(geo)
        self.show()
        self.raise_()
        # 再顶一次，防止被录制条盖住后仍需可见
        QTimer.singleShot(0, self.raise_)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        # 整窗先清空为全透明（WA_TranslucentBackground 下未画区域透明）
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), QColor(0, 0, 0, 0))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)

        m = self._m
        w, h = self.width(), self.height()
        if w <= 2 * m or h <= 2 * m:
            return
        red = QColor("#EF4444")
        # 仅外圈四条实心带（全部在录区之外）
        p.fillRect(0, 0, w, m, red)                 # top
        p.fillRect(0, h - m, w, m, red)             # bottom
        p.fillRect(0, m, m, h - 2 * m, red)         # left
        p.fillRect(w - m, m, m, h - 2 * m, red)     # right
        # 内侧一像素亮边，更容易看见
        p.setPen(QPen(QColor(255, 255, 255, 200), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(m - 1, m - 1, w - 2 * m + 1, h - 2 * m + 1)

    def close_all(self):
        try:
            self.hide()
            self.close()
        except Exception:
            pass


# ============================================================
# 录制中浮层条
# ============================================================
class RecordingBar(QWidget):
    """录制中置顶控制条。主窗隐藏时这是主要可见 UI，需足够醒目。"""

    stop_clicked = pyqtSignal()
    cancel_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        # 不用 Qt.Tool：Tool 窗在主窗 hide 后任务栏无入口，用户会以为程序没了
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Window
        )
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedHeight(48)
        self.setStyleSheet(
            "RecordingBar, QWidget#RecordingBarRoot{"
            "  background: rgba(15, 23, 42, 245);"
            "  border: 1px solid rgba(248,113,113,0.55);"
            "  border-radius: 10px;"
            "}"
        )
        self.setObjectName("RecordingBarRoot")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.setSpacing(10)
        self.lbl_dot = QLabel("● 录制中")
        self.lbl_dot.setStyleSheet(
            "color:#EF4444; font-size:13px; font-weight:700; background:transparent;"
        )
        lay.addWidget(self.lbl_dot)
        self.lbl_time = QLabel("00s / 60s")
        self.lbl_time.setStyleSheet(
            "color:#F8FAFC; font-size:13px; font-weight:600; background:transparent;"
        )
        lay.addWidget(self.lbl_time)
        self.btn_stop = QPushButton(f"停止并保存  {hkmap.label('stop')}")
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setFocusPolicy(Qt.NoFocus)
        self.btn_stop.setStyleSheet(
            "QPushButton{background:#EF4444;color:#fff;border:none;border-radius:6px;"
            "padding:6px 12px;font-weight:600;font-size:12px;}"
            "QPushButton:hover{background:#DC2626;}"
        )
        self.btn_stop.clicked.connect(self.stop_clicked.emit)
        lay.addWidget(self.btn_stop)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setFocusPolicy(Qt.NoFocus)
        self.btn_cancel.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,0.12);color:#E2E8F0;"
            "border:1px solid rgba(255,255,255,0.2);border-radius:6px;padding:6px 10px;font-size:12px;}"
            "QPushButton:hover{background:rgba(255,255,255,0.2);}"
        )
        self.btn_cancel.clicked.connect(self.cancel_clicked.emit)
        lay.addWidget(self.btn_cancel)
        self._blink = False
        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(500)
        self._blink_timer.timeout.connect(self._toggle_dot)

    def show_near_rect(self, global_rect: QRect):
        self.adjustSize()
        w = max(self.sizeHint().width(), 360)
        self.setFixedWidth(w)
        x = global_rect.center().x() - w // 2
        y = global_rect.bottom() + 16
        virt = _virtual_geometry()
        if y + self.height() > virt.bottom() - 8:
            y = global_rect.top() - self.height() - 16
        x = max(virt.left() + 8, min(x, virt.right() - w - 8))
        y = max(virt.top() + 8, y)
        self.move(x, y)
        self.show()
        self.raise_()
        self._blink_timer.start()

    def set_elapsed(self, sec: float):
        s = max(0, min(int(sec), MAX_SECONDS))
        self.lbl_time.setText(f"{s:02d}s / {MAX_SECONDS:02d}s")

    def _toggle_dot(self):
        self._blink = not self._blink
        self.lbl_dot.setStyleSheet(
            f"color:{'#EF4444' if self._blink else '#7F1D1D'};"
            " font-size:13px; font-weight:700; background:transparent;"
        )

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(15, 23, 42, 230))
        p.setPen(QPen(QColor(239, 68, 68, 180), 1))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 10, 10)

    def closeEvent(self, e):
        self._blink_timer.stop()
        super().closeEvent(e)


class _HotkeyBridge(QObject):
    start_sig = pyqtSignal()
    stop_sig = pyqtSignal()


# 列表缩略图：高度跟行高走，宽度按视频真实比例（16:9 / 1:1 / 9:16…）自适应
# 不裁切画面，整帧等比装进「行高 × 最大宽度」盒子里
_THUMB_H = 52          # 贴合单条记录内容高度
_THUMB_MAX_W = 94     # 超宽画幅上限，避免挤掉文件名
_THUMB_MIN_W = 30      # 极竖屏仍保证可点
_ROW_H = 120


class _ThumbQueueWorker(QThread):
    """批量从视频抽首帧到 .thumbs/，逐个 ready。"""
    ready = pyqtSignal(str, str)  # video_path, thumb_path
    failed = pyqtSignal(str)

    def __init__(self, jobs: list, parent=None):
        super().__init__(parent)
        # jobs: [(video_path, thumb_path), ...]
        self._jobs = list(jobs or [])
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        ff = find_ffmpeg()
        flags = 0x08000000 if sys.platform.startswith("win") else 0
        for video_path, thumb_path in self._jobs:
            if self._stop:
                break
            if not video_path or not thumb_path:
                continue
            if os.path.isfile(thumb_path) and os.path.getsize(thumb_path) > 32:
                self.ready.emit(video_path, thumb_path)
                continue
            if not ff:
                self.failed.emit(video_path)
                continue
            try:
                os.makedirs(os.path.dirname(thumb_path) or ".", exist_ok=True)
                # 不强制缩放比例：保留源帧宽高，显示时再按行高等比适配
                cmd = [
                    ff, "-y", "-ss", "0.15", "-i", video_path,
                    "-vframes", "1", "-q:v", "3", thumb_path,
                ]
                subprocess.run(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=flags, timeout=25,
                )
                if os.path.isfile(thumb_path) and os.path.getsize(thumb_path) > 32:
                    self.ready.emit(video_path, thumb_path)
                else:
                    self.failed.emit(video_path)
            except Exception:
                self.failed.emit(video_path)


class _MetaQueueWorker(QThread):
    """批量读取视频分辨率 / 时长。"""
    ready = pyqtSignal(str, int, int, float)  # path, w, h, duration

    def __init__(self, paths: list, parent=None):
        super().__init__(parent)
        self._paths = list(paths or [])
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        for path in self._paths:
            if self._stop:
                break
            if not path:
                continue
            try:
                w, h, dur = probe_video_info(path)
            except Exception:
                w, h, dur = 0, 0, 0.0
            self.ready.emit(path, int(w or 0), int(h or 0), float(dur or 0.0))


def _fit_thumb_to_row(
    src: QPixmap,
    max_h: int = _THUMB_H,
    max_w: int = _THUMB_MAX_W,
    min_w: int = _THUMB_MIN_W,
) -> QPixmap:
    """按行高等比缩放，完整保留源画面比例（不裁切）。

    - 竖屏 9:16 → 高度吃满行高，宽度变窄
    - 方屏 1:1  → 近似正方形
    - 横屏 16:9 → 高度吃满，宽度变宽（不超过 max_w）
    """
    if src is None or src.isNull() or max_h < 1 or max_w < 1:
        return QPixmap()
    # 先装进 max_w×max_h 盒子，KeepAspectRatio = 不变形、不裁切
    scaled = src.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if scaled.isNull():
        return QPixmap()
    # 极竖屏过窄时略放大到 min_w（仍保持比例，高度可能略小于 max_h）
    if scaled.width() < min_w and scaled.width() > 0:
        scaled = src.scaled(min_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    w, h = scaled.width(), scaled.height()
    if w < 1 or h < 1:
        return QPixmap()

    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    radius = 5.0
    body = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
    clip = QPainterPath()
    clip.addRoundedRect(body, radius, radius)
    p.setClipPath(clip)
    p.drawPixmap(0, 0, scaled)
    p.setClipping(False)
    p.setPen(QPen(QColor(0, 0, 0, 70), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(body, radius, radius)

    # 播放角标：窄图缩到中心，宽图放右下
    if w >= 36 and h >= 28:
        bw, bh = 14, 12
        if w >= 56:
            bx, by = w - bw - 4, h - bh - 3
        else:
            bx, by = (w - bw) // 2, (h - bh) // 2
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(0, 0, 0, 120)))
        p.drawRoundedRect(QRectF(bx - 2, by - 1, bw + 4, bh + 2), 3.0, 3.0)
        play = QPainterPath()
        cx, cy = bx + bw * 0.5 - 1, by + bh * 0.5
        play.moveTo(cx - 3, cy - 4)
        play.lineTo(cx - 3, cy + 4)
        play.lineTo(cx + 4, cy)
        play.closeSubpath()
        p.setBrush(QBrush(QColor("#FFFFFF")))
        p.drawPath(play)
    p.end()
    return out


def _placeholder_thumb_pixmap(h: int = _THUMB_H) -> QPixmap:
    """无缩略图时的方形占位（高度=行高，宽高比 1:1）。"""
    h = max(24, int(h))
    w = h
    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    bg = QColor("#334155")
    try:
        from styles.style_all import theme as _th
        if not getattr(_th, "is_dark", True):
            bg = QColor("#CBD5E1")
    except Exception:
        pass
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 5.0, 5.0)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(bg))
    p.drawPath(path)
    play = QPainterPath()
    cx, cy = w * 0.5 - 1, h * 0.5
    play.moveTo(cx - 5, cy - 7)
    play.lineTo(cx - 5, cy + 7)
    play.lineTo(cx + 8, cy)
    play.closeSubpath()
    p.setBrush(QBrush(QColor(255, 255, 255, 200)))
    p.drawPath(play)
    p.end()
    return out


class _RecordRow(QWidget):
    """单条录像：缩略图 + 文件名 + 最右侧删除。

    - 点缩略图/文字区 → 播放（不必先「选中」）
    - 点右侧「删除」→ 仅发删除请求，不播放
    """

    play_requested = pyqtSignal()
    delete_requested = pyqtSignal()

    def __init__(self, title: str, subtitle: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(5, 5, 5, 5)
        lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(4)
        lay.addLayout(top)
        self.thumb = QLabel()
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet("background:transparent; border:none;")
        self.set_placeholder()
        top.addWidget(self.thumb, 0, Qt.AlignVCenter)
        top.addStretch()
        self.lbl_title = _PathLabel()
        self.lbl_sub = _PathLabel()
        for label in (self.lbl_title, self.lbl_sub):
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            label.setTextFormat(Qt.PlainText)
            lay.addWidget(label)
        self.lbl_title.setToolTip(title)
        try:
            stamp = datetime.strptime(title, "region_%Y%m%d_%H%M%S.mp4")
            self.lbl_title.setProperty("displayText", stamp.strftime("%Y-%m-%d  %H:%M:%S"))
        except ValueError:
            pass
        self.lbl_sub.setProperty("typo", "muted")
        self.refresh_theme()

        self.btn_del = QPushButton("删除")
        self.btn_del.setCursor(Qt.PointingHandCursor)
        self.btn_del.setFocusPolicy(Qt.NoFocus)
        self.btn_del.setFixedHeight(28)
        self.btn_del.setStyleSheet(
            "QPushButton{"
            "  background: transparent; color: #F87171;"
            "  border: 1px solid rgba(248,113,113,0.45);"
            "  border-radius: 6px; padding: 2px 5px; font-size: 12px;"
            "}"
            "QPushButton:hover{"
            "  background: rgba(239,68,68,0.18); color: #FCA5A5;"
            "  border-color: rgba(248,113,113,0.75);"
            "}"
            "QPushButton:pressed{"
            "  background: rgba(239,68,68,0.30);"
            "}"
        )
        self.btn_del.clicked.connect(self._on_delete_clicked)
        details = QVBoxLayout()
        details.setSpacing(3)
        self.duration = QLabel()
        self.duration.setAlignment(Qt.AlignCenter)
        self.duration.setStyleSheet("font-size:12px; background:transparent;")
        details.addWidget(self.duration)
        details.addWidget(self.btn_del)
        top.addLayout(details)
        self.set_subtitle(subtitle)

    def _on_delete_clicked(self):
        # 阻止再冒泡成「播放」
        self.delete_requested.emit()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            # 点在删除按钮或其子区域上 → 不播放
            w = self.childAt(e.pos())
            if w is not None and (w is self.btn_del or self.btn_del.isAncestorOf(w)):
                super().mouseReleaseEvent(e)
                return
            self.play_requested.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def set_placeholder(self):
        pm = _placeholder_thumb_pixmap(_THUMB_H)
        self.thumb.setFixedSize(pm.size())
        self.thumb.setPixmap(pm)

    def set_thumb_pixmap(self, src: QPixmap):
        fitted = _fit_thumb_to_row(src, max_h=_THUMB_H, max_w=_THUMB_MAX_W)
        if fitted.isNull():
            self.set_placeholder()
            return
        self.thumb.setFixedSize(fitted.size())
        self.thumb.setPixmap(fitted)

    def set_thumb_file(self, path: str):
        if not path or not os.path.isfile(path):
            self.set_placeholder()
            return
        pm = QPixmap(path)
        if pm.isNull():
            self.set_placeholder()
            return
        self.set_thumb_pixmap(pm)

    def set_subtitle(self, text: str):
        self.lbl_sub.setToolTip(text or "")
        self.lbl_sub.setText(self.lbl_sub.fontMetrics().elidedText(
            text or "", Qt.ElideMiddle, self.lbl_sub.width()))

    def refresh_theme(self):
        self.lbl_title.setStyleSheet(TEXT_STYLE_T + "font-size:13px;")
        self.lbl_sub.setStyleSheet(TEXT_STYLE_T + "font-size:12px;")


# ============================================================
# 页面
# ============================================================
class _RecordingList(QListWidget):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            paint_tool_empty(self.viewport(), "preview", "暂无本地录屏")


class _PathLabel(QLabel):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        text = self.property("displayText") or self.toolTip()
        self.setText(self.fontMetrics().elidedText(text, Qt.ElideMiddle, self.width()))


def _region_snapshot(rect):
    """按屏幕分别抓取，合成一张等比例缩略图，不经过剪贴板。"""
    size = rect.size().scaled(960, 540, Qt.KeepAspectRatio)
    if size.isEmpty():
        return QPixmap()
    result = QPixmap(size)
    result.fill(Qt.black)
    painter = QPainter(result)
    try:
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.scale(size.width() / rect.width(), size.height() / rect.height())
        found = False
        for screen in QApplication.screens():
            geo = screen.geometry()
            part = rect.intersected(geo)
            if part.isEmpty():
                continue
            local = part.translated(-geo.topLeft())
            pm = screen.grabWindow(0, local.x(), local.y(), local.width(), local.height())
            if pm.isNull():
                return QPixmap()
            painter.drawPixmap(part.translated(-rect.topLeft()), pm, pm.rect())
            found = True
        return result if found else QPixmap()
    finally:
        painter.end()


class _RegionPreview(QLabel):
    def __init__(self):
        super().__init__("选区预览")
        self.setObjectName("RecPreview")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumHeight(120)
        self.setMaximumHeight(400)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.frame_image = QPixmap()

    def display(self, pixmap, message="选区预览"):
        self.frame_image = pixmap
        self.setText(message if pixmap.isNull() else "")
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.frame_image.isNull():
            target = QRect(QPoint(), self.frame_image.size().scaled(
                self.width() - 6, self.height() - 6, Qt.KeepAspectRatio))
            target.moveCenter(self.rect().center())
            painter = QPainter(self)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawPixmap(target, self.frame_image)
            painter.end()


class PageRegionRecord(QWidget):
    # 侧栏录制状态圆标：True=录制中（圆心红点）/ False=空闲（红点消失）
    recording_changed = pyqtSignal(bool)

    def hasHeightForWidth(self):
        return False

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(s.width(), min(s.height(), 700))

    def __init__(self):
        super().__init__()
        self.setObjectName("PageRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)

        self._main_win = None
        self._win_hidden = False
        self._goto_page_cb = None
        self._save_path = ""
        self._default_region: QRect | None = None
        self._overlay = None          # select overlay
        self._adjust = None           # RegionAdjustOverlay
        self._bar = None
        self._outline = None          # RecordingOutline
        self._recorder = RegionRecorder()
        self._tick = QTimer(self)
        self._tick.setInterval(200)
        self._tick.timeout.connect(self._on_tick)
        self._selecting = False
        self._adjusting = False
        self._prefs_dirty_cb = None
        self._thumb_worker = None
        self._thumb_cache = {}  # video -> thumb path
        self._meta_worker = None
        self._meta_cache = {}  # video -> (mtime, w, h, duration)
        self._ffmpeg_worker = None
        self._last_list_signature = None

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(PAGE_COLUMN_GAP)
        left = QVBoxLayout()
        left.setSpacing(PAGE_ROW_GAP)
        root.addLayout(left, 7)

        self.lbl_ffmpeg = QLabel("检测 FFmpeg…")
        self.lbl_ffmpeg.setObjectName("RecEngine")
        shortcut_link = ShortcutLink("start")
        card_rec, vb = self._record_card("CardRegionRec", "区域录屏", "camera", self.lbl_ffmpeg, shortcut_link)
        left.addWidget(card_rec, 1)
        self.lbl_region = QLabel()
        self.lbl_region.setObjectName("RecRegion")
        self.lbl_status = QLabel(f"点「关闭」预览 · Esc 取消 · 最长 {MAX_SECONDS} 秒")
        self.lbl_status.setTextFormat(Qt.PlainText)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_status.setObjectName("RecStatus")
        vb.addWidget(self.lbl_region)
        preview_row = QHBoxLayout()
        self.region_preview = _RegionPreview()
        preview_row.addWidget(self.region_preview, 1)
        controls = QVBoxLayout()
        self.btn_preview = apply_medium_button(QPushButton("预览"))
        self.btn_preview.setToolTip("重新截取当前选区的画面")
        self.btn_preview.setCursor(Qt.PointingHandCursor)
        self.btn_preview.clicked.connect(self._refresh_preview)
        controls.addStretch()
        controls.addWidget(self.btn_preview)
        self.btn_start = QPushButton()
        self.btn_start.setObjectName("RecStart")
        mark_action(self.btn_start)
        self.btn_start.clicked.connect(self._on_primary_click)
        self.btn_clear_region = apply_medium_button(QPushButton("清除选区"))
        self.btn_clear_region.clicked.connect(self._clear_default_region)
        self.btn_start.setFixedHeight(27)
        controls.addWidget(self.btn_start)
        controls.addWidget(self.btn_clear_region)
        controls.addStretch()
        preview_row.addLayout(controls)
        vb.addLayout(preview_row, 1)
        self._shortcut_labels = {}
        keys = []
        for action, title in (("start", "选区 / 开始录屏"), ("stop", "停止并保存")):
            label = self._shortcut_labels[action] = QLabel(hkmap.label(action))
            label.setObjectName("RecShortcut")
            shortcut_link.bind_label(label, action)
            keys.append(OptionCell(title, label))
        vb.addWidget(OptionPair(*keys))
        vb.addWidget(self.lbl_status)

        card_opt, vo = self._record_card("CardRegionOpt", "录制设置", "options")
        left.addWidget(card_opt)
        self.chk_cursor = ToolSwitch("显示鼠标光标")
        self.chk_cursor.setChecked(True)
        self.chk_hide = ToolSwitch("录制时最小化主窗口")
        vo.addWidget(OptionPair(
            OptionCell(self.chk_cursor.accessibleName(), self.chk_cursor),
            OptionCell(self.chk_hide.accessibleName(), self.chk_hide),
        ))
        vo.addStretch()
        self.lbl_path = _PathLabel()
        self.lbl_path.setTextFormat(Qt.PlainText)
        self.lbl_path.setObjectName("RecHint")
        self.lbl_path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        path_row = QHBoxLayout()
        path_row.addWidget(self.lbl_path, 1)
        self.btn_open_dir = apply_medium_button(QPushButton("打开保存目录"))
        self.btn_open_dir.clicked.connect(self._open_save_dir)
        path_row.addWidget(compact_folder_button(self.btn_open_dir))
        vo.addLayout(path_row)

        self.btn_refresh = apply_medium_button(QPushButton("刷新"))
        self.btn_refresh.clicked.connect(self.refresh_list)
        card_list, vl = self._record_card("CardRegionList", "本地录屏", "history", self.btn_refresh)
        vl.setContentsMargins(9, 13, 9, 10)
        self.lbl_list_hint = QLabel()
        self.lbl_list_hint.setObjectName("RecHint")
        vl.addWidget(self.lbl_list_hint)
        self.list_files = _RecordingList()
        self.list_files.setObjectName("RecFiles")
        self.list_files.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_files.setUniformItemSizes(True)
        self.list_files.setSpacing(3)
        self.list_files.setMouseTracking(True)
        apply_simple_record(self.list_files)
        vl.addWidget(self.list_files, 1)
        root.addWidget(card_list, 3)
        for button in (self.btn_refresh, self.btn_open_dir, self.btn_start, self.btn_clear_region):
            button.setCursor(Qt.PointingHandCursor)
        self._cards = (card_rec, card_opt, card_list)
        self._style_recorder()
        theme.changed.connect(self._style_recorder)
        self._update_ffmpeg_label()
        self._refresh_region_label()

    # ── 主窗口 / 路径 ─────────────────────────────────────────
    @staticmethod
    def _record_card(name, title, kind, *accessories):
        card = make_card(name)
        card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        box = QVBoxLayout(card)
        box.setContentsMargins(15, 13, 15, 13)
        box.setSpacing(9)
        head = QHBoxLayout()
        head.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(tool_icon(kind, 26))
        head.addWidget(icon)
        label = QLabel(title)
        label.setObjectName("RecTitle")
        head.addWidget(label)
        head.addStretch()
        for accessory in accessories:
            head.addWidget(accessory)
        box.addLayout(head)
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setObjectName("RecRule")
        box.addWidget(rule)
        return card, box

    def _style_recorder(self, *_):
        for card in self._cards:
            restyle_card_frame(card)
        dark = theme.is_dark
        muted = "#b8c0d1" if dark else "#536277"
        line = "rgba(255,255,255,30)" if dark else "rgba(35,55,85,32)"
        accent = "#7cc1ff" if dark else "#0067c8"
        self.setStyleSheet(f"""
            QLabel#RecShortcut {{ color:{accent}; font-size:14px; font-weight:600; }}
            QLabel#RecPreview {{ background:{line}; color:{muted}; border-radius:7px; font-size:13px; }}
            QLabel#RecTitle {{ font-size:16px; font-weight:600; color:{tk('text')}; }}
            QLabel#RecRegion {{ font-size:15px; font-weight:600; color:{tk('text')}; }}
            QLabel#RecHint, QLabel#RecStatus {{ color:{muted}; font-size:13px; }}
            QFrame#RecRule {{ border:none; background:{line}; }}
            QPushButton#RecStart {{ min-height:25px; max-height:25px; font-size:13px; padding:-1px 14px 1px 14px; }}
            QListWidget#RecFiles {{ border:none; background:transparent; }}
            QListWidget#RecFiles::item {{ border-radius:9px; border:none; background:{line}; }}
            QListWidget#RecFiles::item:hover {{ background:rgba(10,132,255,28); }}
            QListWidget#RecFiles::item:selected {{ background:rgba(10,132,255,48); }}
        """)
        if hasattr(self, "_engine_ready"):
            self._show_ffmpeg_status(self._engine_ready)

    def set_main_window(self, win):
        self._main_win = win

    def set_goto_page_callback(self, cb):
        self._goto_page_cb = cb

    def set_prefs_dirty_callback(self, cb):
        """主窗口注入：默认区域变更时触发落盘。"""
        self._prefs_dirty_cb = cb

    def apply_save_path(self, path: str):
        self._save_path = (path or "").strip()
        self._refresh_path_label()
        self.refresh_list()

    def _resolve_save_dir(self) -> str:
        if self._save_path:
            return self._save_path
        try:
            from utils.app_paths import public_save_path
            from utils.user_prefs import load_user_prefs
            prefs, _ = load_user_prefs()
            return public_save_path(prefs, "region_record")
        except Exception:
            log.debug("读取区域录屏保存目录偏好失败，已回退默认路径", exc_info=True)
            return os.path.join(os.path.expanduser("~/Downloads"), REGION_RECORD_SUBDIR)

    def _refresh_path_label(self):
        d = self._resolve_save_dir()
        self.lbl_path.setToolTip(d)
        self.lbl_path.setText(self.lbl_path.fontMetrics().elidedText(d, Qt.ElideMiddle, self.lbl_path.width()))

    def _refresh_preview(self):
        r = self._default_region
        if r is None or self._selecting or self._adjusting:
            return
        try:
            frame = _region_snapshot(r)
        except Exception:
            log.exception("选区预览失败")
            frame = QPixmap()
        self.region_preview.display(frame, "无法预览，请清除后再选区")
        self.region_preview.setToolTip(
            "" if frame.isNull() else "选区快照 · " + datetime.now().strftime("%H:%M:%S"))

    def _refresh_region_label(self):
        r = self._default_region
        self.btn_preview.setEnabled(r is not None)
        if r is None:
            self.region_preview.display(QPixmap())
            self.region_preview.setToolTip("")
            self.lbl_region.setText("尚未设置录制区域")
            self.btn_start.setText("选择区域")
            self.btn_clear_region.setEnabled(False)
        else:
            self.lbl_region.setText(
                f"录制区域：{r.width()}×{r.height()} @ ({r.x()}, {r.y()})"
            )
            # 有默认区域时先进入调整，不是立刻开录
            self.btn_start.setText("调整区域")
            self.btn_clear_region.setEnabled(True)

    def _update_ffmpeg_label(self):
        if self._ffmpeg_worker is not None:
            return
        worker = ResultWorker(find_ffmpeg, self)
        self._ffmpeg_worker = worker
        worker.ready.connect(self._show_ffmpeg_status)
        worker.finished.connect(self._finish_ffmpeg_check)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _finish_ffmpeg_check(self):
        self._ffmpeg_worker = None

    def _show_ffmpeg_status(self, path):
        self._engine_ready = bool(path)
        self.lbl_ffmpeg.setText("●  FFmpeg 就绪" if path else "●  缺少 FFmpeg")
        self.lbl_ffmpeg.setToolTip("" if path else "安装 FFmpeg 后重启应用 · winget install Gyan.FFmpeg")
        color = ("#30d158" if theme.is_dark else "#157842") if path else tk("err")
        self.lbl_ffmpeg.setStyleSheet(f"background:transparent; color:{color}; font-size:12px;")

    def _notify_prefs(self):
        cb = self._prefs_dirty_cb
        if callable(cb):
            try:
                cb()
            except Exception:
                log.exception("区域录屏偏好变更回调失败")

    # ── 热键 ─────────────────────────────────────────────────
    def refresh_shortcuts(self):
        self._refresh_region_label()
        for action, label in self._shortcut_labels.items():
            label.setText(hkmap.label(action))

    def _on_hotkey_start(self):
        if self._recorder.is_recording:
            return
        # 调整阶段：Alt+2 = 确认并录制
        if self._adjusting and self._adjust is not None:
            try:
                self._adjust._confirm()
            except Exception:
                log.exception("调整态确认失败")
            return
        if self._selecting:
            return
        cb = self._goto_page_cb
        if callable(cb):
            try:
                cb()
            except Exception:
                log.exception("热键跳转区域录屏页失败")
        self._on_primary_click()

    def _on_hotkey_stop(self):
        if self._recorder.is_recording:
            self._stop_record(discard=False)

    def _on_primary_click(self):
        """主按钮 / Alt+2：始终先进入选区或调整，确认后才开录。

        - 无默认区域：拖拽框选 → 自动进入调整态 → 再 Alt+2 开录
        - 有默认区域：直接进入调整态（可拖边角/移动）→ 再 Alt+2 开录
        不再「有默认区域就立刻开录」，避免跳过编辑一步。
        """
        if self._recorder.is_recording:
            self._set_status(f"正在录制中，请先 {hkmap.label('stop')} 停止")
            return
        if self._adjusting or self._selecting:
            return
        if self._default_region is not None:
            self._enter_adjust_from_default()
        else:
            self.begin_select()

    # ── 默认区域 ─────────────────────────────────────────────
    def _set_default_region(self, rect: QRect, persist: bool = True):
        self._default_region = QRect(rect.normalized())
        self.region_preview.display(QPixmap(), "正在获取预览…")
        self._refresh_region_label()
        if persist:
            self._notify_prefs()

    def _clear_default_region(self):
        if self._recorder.is_recording or self._selecting or self._adjusting:
            self._set_status("请先结束当前操作")
            return
        self._default_region = None
        self._refresh_region_label()
        self._notify_prefs()
        self._set_status("已清除录制区域")

    # ── 选区 / 调整 ───────────────────────────────────────────
    def begin_select(self):
        if self._recorder.is_recording:
            self._set_status(f"正在录制中，请先 {hkmap.label('stop')} 停止")
            return
        if self._selecting or self._adjusting:
            return

        self._selecting = True
        self._set_status("拖动框选，Esc 取消")
        # 选区阶段不隐藏主窗：全屏遮罩已盖住桌面；hide 会导致任务栏图标消失，像闪退
        self._show_select_overlay()

    def _show_select_overlay(self):
        try:
            self._close_select_overlay()
            self._overlay = RegionSelectOverlay(
                self._on_select_done, self._on_select_cancel
            )
        except Exception:
            log.exception("打开选区遮罩失败")
            self._selecting = False
            self._set_status("打开选区失败")

    def _close_select_overlay(self):
        if self._overlay is not None:
            try:
                self._overlay.close()
            except Exception:
                pass
            self._overlay = None

    def _on_select_cancel(self):
        self._selecting = False
        self._close_select_overlay()
        self._set_status("已取消选区")

    def _on_select_done(self, global_rect: QRect):
        self._selecting = False
        self._close_select_overlay()
        # 进入调整态
        QTimer.singleShot(60, lambda: self._enter_adjust(global_rect))

    def _enter_adjust(self, global_rect: QRect):
        try:
            self._close_adjust()
            self._adjusting = True
            self._set_status(f"点「关闭」预览 · Esc 取消 · 最长 {MAX_SECONDS} 秒")
            self._adjust = RegionAdjustOverlay(global_rect)
            self._adjust.confirmed.connect(self._on_adjust_confirm)
            self._adjust.preview_requested.connect(self._on_adjust_closed)
            self._adjust.cancelled.connect(self._on_adjust_cancel)
        except Exception:
            log.exception("进入调整态失败")
            self._adjusting = False
            self._set_status("调整选区失败")

    def _close_adjust(self):
        if self._adjust is not None:
            try:
                self._adjust.close()
            except Exception:
                pass
            self._adjust = None
        self._adjusting = False

    def _on_adjust_cancel(self):
        self._close_adjust()
        self._set_status("已取消调整")

    def _on_adjust_closed(self, rect: QRect):
        self._close_adjust()
        self._set_default_region(rect)
        self._set_status(f"已保留选区 · 最长录制 {MAX_SECONDS} 秒")
        QTimer.singleShot(100, self._refresh_preview)

    def _on_adjust_confirm(self, rect: QRect):
        self._close_adjust()
        if not find_ffmpeg():
            message_box_info(self, "需要 ffmpeg", ffmpeg_missing_message())
            self._update_ffmpeg_label()
            return
        self._set_default_region(rect, persist=True)
        # 调整确认后才真正开录（第二次 Alt+2 / 点「开始录制」）
        QTimer.singleShot(80, lambda: self._start_record(rect))

    def _enter_adjust_from_default(self):
        """有默认区域时：进入调整态，不立刻开录；不隐藏主窗。"""
        r = self._default_region
        if r is None:
            self.begin_select()
            return
        if self._recorder.is_recording or self._selecting or self._adjusting:
            return
        self._enter_adjust(QRect(r))

    # ── 录制 ─────────────────────────────────────────────────
    def _start_record(self, global_rect: QRect):
        """开录入口：若需隐藏主窗，先藏再延迟启动，避免首帧录进助手界面。"""
        global_rect = global_rect.normalized()
        x, y, w, h = logical_rect_to_gdigrab(global_rect)
        if w < 32 or h < 32:
            self._set_status("选区太小，请重新设定默认区域")
            return

        folder = self._resolve_save_dir()
        try:
            ensure_dir(folder)
        except Exception as e:
            self._set_status(f"无法创建目录：{e}")
            return

        # 仅当用户勾选「开录时最小化」才收起主窗；默认保持界面可见
        if self.chk_hide.isChecked() and not self._win_hidden:
            self._hide_main()
            QTimer.singleShot(
                200,
                lambda r=QRect(global_rect): self._start_record_core(r),
            )
            return
        self._start_record_core(global_rect)

    def _start_record_core(self, global_rect: QRect):
        self._refresh_preview()
        global_rect = global_rect.normalized()
        x, y, w, h = logical_rect_to_gdigrab(global_rect)
        if w < 32 or h < 32:
            self._restore_main()
            self._set_status("选区太小，请重新设定默认区域")
            return

        folder = self._resolve_save_dir()
        try:
            ensure_dir(folder)
        except Exception as e:
            self._restore_main()
            self._set_status(f"无法创建目录：{e}")
            return

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = os.path.join(folder, f"region_{stamp}.mp4")
        i = 1
        while os.path.exists(out):
            out = os.path.join(folder, f"region_{stamp}_{i:03d}.mp4")
            i += 1

        ok, err = self._recorder.start(
            out, x, y, w, h,
            draw_mouse=self.chk_cursor.isChecked(),
            max_seconds=MAX_SECONDS,
        )
        if not ok:
            self._restore_main()
            self._set_status(err.split("\n")[0] if err else "启动录制失败")
            if err and "ffmpeg" in err.lower():
                message_box_warn(self, "录制失败", err)
            return

        self._set_status(f"录制中… {w}×{h} → {os.path.basename(out)}")
        self.btn_start.setEnabled(False)
        self.btn_clear_region.setEnabled(False)
        try:
            self.recording_changed.emit(True)
        except Exception:
            log.exception("录制状态信号(True)发送失败")

        # 外侧选区框（不进画面）+ 控制条（主窗隐藏时这是唯一可见操作面）
        try:
            self._close_outline()
            self._outline = RecordingOutline(global_rect)
        except Exception:
            log.exception("显示录制外框失败")
            self._outline = None

        try:
            if self._bar is not None:
                self._bar.close()
            self._bar = RecordingBar()
            self._bar.stop_clicked.connect(lambda: self._stop_record(discard=False))
            self._bar.cancel_clicked.connect(lambda: self._stop_record(discard=True))
            self._bar.set_elapsed(0)
            self._bar.show_near_rect(global_rect)
        except Exception:
            log.exception("显示录制浮层失败")
            # 浮层失败时强制把主窗找回来，避免用户感觉程序消失
            self._restore_main()
            self._set_status(f"录制已开始，但控制条显示失败；可用 {hkmap.label('stop')} 停止")

        if self._outline is not None:
            try:
                self._outline.show()
                self._outline.raise_()
            except Exception:
                pass
        if self._bar is not None:
            try:
                self._bar.raise_()
            except Exception:
                pass

        self._tick.start()

    def _close_outline(self):
        if self._outline is not None:
            try:
                self._outline.close_all()
            except Exception:
                pass
            self._outline = None

    def _on_tick(self):
        if not self._recorder.is_recording:
            self._tick.stop()
            self._finalize_after_auto_stop()
            return
        el = self._recorder.elapsed_seconds()
        if self._bar:
            self._bar.set_elapsed(el)
        self._set_status(f"录制中… {int(el)}s / {MAX_SECONDS}s")
        if el >= MAX_SECONDS - 0.05:
            self._stop_record(discard=False)

    def _finalize_after_auto_stop(self):
        result = self._recorder.stop(discard=False)
        self._after_stop(result, discarded=False)

    def _stop_record(self, discard: bool = False):
        self._tick.stop()
        result = self._recorder.stop(discard=discard)
        self._after_stop(result, discarded=discard)

    def _after_stop(self, result, discarded: bool):
        self._close_outline()
        if self._bar is not None:
            try:
                self._bar.close()
            except Exception:
                pass
            self._bar = None

        self._restore_main()
        self.btn_start.setEnabled(True)
        self._update_ffmpeg_label()
        self._refresh_region_label()
        try:
            self.recording_changed.emit(False)
        except Exception:
            log.exception("录制状态信号(False)发送失败")

        if discarded:
            self._set_status("已取消，未保存")
            return

        if result.ok and result.path:
            self._set_status(
                f"已保存（{result.elapsed:.1f}s）：{os.path.basename(result.path)}"
            )
            self.refresh_list()
            for i in range(self.list_files.count()):
                it = self.list_files.item(i)
                if it and it.data(Qt.UserRole) == result.path:
                    self.list_files.setCurrentItem(it)
                    break
        else:
            self._set_status(result.error or "保存失败")

    # ── 主窗显隐（开录可选：最小化，禁止 hide 以免像闪退）────
    def _hide_main(self):
        """开录时收起主窗：用最小化，保留任务栏图标，停止后可还原。"""
        win = self._main_win
        if win is None:
            p = self.window()
            if p and p is not self:
                win = p
        if win is None:
            return
        # 已最小化也记一笔，停录时仍会 restore
        if win.isVisible() or win.isMinimized():
            self._win_hidden = True
            try:
                win.showMinimized()
            except Exception:
                # 兜底才 hide（极少走到）
                try:
                    win.hide()
                except Exception:
                    pass

    def _restore_main(self):
        if not self._win_hidden:
            return
        self._win_hidden = False
        win = self._main_win
        if win is None:
            p = self.window()
            if p and p is not self:
                win = p
        if win is not None:
            try:
                win.showNormal()
            except Exception:
                win.show()
            win.raise_()
            win.activateWindow()

    def _set_status(self, text: str):
        active = self._recorder.is_recording
        if self.lbl_status.property("recording") != active:
            self.lbl_status.setProperty("recording", active)
            self.lbl_status.setStyleSheet("color:#ff6259;font-weight:600;" if active else "")
        self.lbl_status.setToolTip(text)
        self.lbl_status.setText(self.lbl_status.fontMetrics().elidedText(
            text, Qt.ElideMiddle, max(240, self.lbl_status.width())))

    # ── 列表（缩略图 + 单击播放）──────────────────────────────
    def _thumb_path_for(self, video_path: str) -> str:
        folder = self._resolve_save_dir()
        thumb_dir = os.path.join(folder, ".thumbs")
        base = os.path.splitext(os.path.basename(video_path))[0] + ".jpg"
        return os.path.join(thumb_dir, base)

    def _find_item_by_path(self, video_path: str):
        if not video_path:
            return None
        want = os.path.normpath(video_path)
        for i in range(self.list_files.count()):
            it = self.list_files.item(i)
            if not it:
                continue
            p = it.data(Qt.UserRole) or ""
            if p and os.path.normpath(p) == want:
                return it
        return None

    def _row_widget(self, item) -> _RecordRow | None:
        if item is None:
            return None
        w = self.list_files.itemWidget(item)
        return w if isinstance(w, _RecordRow) else None

    def _apply_thumb_to_item(self, item, thumb_path: str):
        row = self._row_widget(item)
        if row is not None:
            row.set_thumb_file(thumb_path)

    def _stop_thumb_worker(self):
        w = self._thumb_worker
        if w is None:
            return
        try:
            if hasattr(w, "cancel"):
                w.cancel()
        except Exception:
            pass
        try:
            w.ready.disconnect()
        except Exception:
            pass
        try:
            w.failed.disconnect()
        except Exception:
            pass
        if w.isRunning():
            try:
                w.wait(400)
            except Exception:
                pass
        self._thumb_worker = None

    def _stop_meta_worker(self):
        w = self._meta_worker
        if w is None:
            return
        try:
            if hasattr(w, "cancel"):
                w.cancel()
        except Exception:
            pass
        try:
            w.ready.disconnect()
        except Exception:
            pass
        if w.isRunning():
            try:
                w.wait(400)
            except Exception:
                pass
        self._meta_worker = None

    @staticmethod
    def _format_row_meta(w: int, h: int, duration: float, size: int) -> str:
        """副标题：分辨率和体积，时长单列在删除按钮上方。"""
        parts = []
        if w > 0 and h > 0:
            parts.append(f"{w}×{h}")
        else:
            parts.append("分辨率 —")
        if size > 0:
            parts.append(_fmt_size(size))
        return " · ".join(parts)

    def _apply_meta_to_item(self, item, w: int, h: int, duration: float):
        row = self._row_widget(item)
        if row is None:
            return
        size = int(item.data(Qt.UserRole + 1) or 0)
        row.set_subtitle(self._format_row_meta(w, h, duration, size))
        row.duration.setText(format_duration(duration))
        # 缓存宽高供 tooltip
        item.setData(Qt.UserRole + 3, int(w or 0))
        item.setData(Qt.UserRole + 4, int(h or 0))
        item.setData(Qt.UserRole + 5, float(duration or 0.0))
        path = item.data(Qt.UserRole) or ""
        if path and w > 0 and h > 0:
            tip = f"{path}\n{w}×{h}  ·  {format_duration(duration)}\n点内容播放 · 右侧删除"

    def _start_thumb_queue(self, jobs: list):
        """jobs: [(video_path, thumb_path), ...] 异步抽帧并回填列表缩略图。"""
        self._stop_thumb_worker()
        if not jobs:
            return
        worker = _ThumbQueueWorker(jobs, self)
        self._thumb_worker = worker

        def _ok(vp, tp):
            self._thumb_cache[vp] = tp
            it = self._find_item_by_path(vp)
            if it is not None:
                self._apply_thumb_to_item(it, tp)

        def _fail(vp):
            # 保留占位图即可
            pass

        worker.ready.connect(_ok)
        worker.failed.connect(_fail)
        worker.start()

    def _start_meta_queue(self, paths: list):
        """异步读取分辨率/时长并回填副标题。"""
        self._stop_meta_worker()
        if not paths:
            return
        worker = _MetaQueueWorker(paths, self)
        self._meta_worker = worker

        def _ok(vp, w, h, dur):
            it = self._find_item_by_path(vp)
            if it is None:
                return
            mtime = float(it.data(Qt.UserRole + 2) or 0)
            self._meta_cache[vp] = (mtime, int(w or 0), int(h or 0), float(dur or 0.0))
            self._apply_meta_to_item(it, w, h, dur)

        worker.ready.connect(_ok)
        worker.start()

    def refresh_list(self, *, force=False):
        folder = self._resolve_save_dir()
        files = []
        try:
            with os.scandir(folder or "") as entries:
                for entry in entries:
                    if not entry.name.lower().endswith((".mp4", ".mkv", ".webm", ".avi")):
                        continue
                    try:
                        if entry.is_file():
                            info = entry.stat()
                            files.append((info.st_mtime, info.st_size, entry.path, entry.name))
                    except OSError:
                        continue
        except FileNotFoundError:
            pass
        except OSError:
            log.exception("扫描录像目录失败")
        files.sort(key=lambda record: (record[0], record[3].casefold()), reverse=True)
        summary = f"最近 80 个，共 {len(files)} 个" if len(files) > 80 else f"共 {len(files)} 个视频"
        self.lbl_list_hint.setText(summary)
        self.lbl_list_hint.setToolTip("单击缩略图或文件名播放")
        files = files[:80]
        signature = (folder, tuple(files))
        if not force and signature == self._last_list_signature:
            return
        self._last_list_signature = signature
        cur_path = self._selected_path()
        self._stop_thumb_worker()
        self._stop_meta_worker()
        self.list_files.clear()
        restore = None
        pending_thumbs = []
        pending_meta = []
        for mtime, size, fp, name in files:
            sz = _fmt_size(size)
            item = QListWidgetItem()
            item.setData(Qt.UserRole, fp)
            item.setData(Qt.UserRole + 1, size)
            item.setData(Qt.UserRole + 2, mtime)
            item.setSizeHint(QSize(0, _ROW_H))
            self.list_files.addItem(item)

            # 副标题：分辨率 · 时长 · 体积（不显示录制时间）
            cached_meta = self._meta_cache.get(fp)
            if cached_meta and abs(float(cached_meta[0]) - float(mtime)) < 0.5:
                _, w, h, dur = cached_meta
                sub = self._format_row_meta(w, h, dur, size)
                item.setData(Qt.UserRole + 3, w)
                item.setData(Qt.UserRole + 4, h)
                item.setData(Qt.UserRole + 5, dur)
            else:
                sub = f"{sz} · 读取中…"
                pending_meta.append(fp)

            row = _RecordRow(name, sub)
            row.duration.setText(format_duration(item.data(Qt.UserRole + 5)))
            row.play_requested.connect(lambda p=fp: self._play_path(p))
            row.delete_requested.connect(lambda p=fp: self._delete_path(p))
            self.list_files.setItemWidget(item, row)

            # 已有磁盘缩略图立刻按真实比例显示，否则异步抽帧
            thumb = self._thumb_path_for(fp)
            cached = self._thumb_cache.get(fp) or thumb
            if cached and os.path.isfile(cached) and os.path.getsize(cached) > 32:
                self._thumb_cache[fp] = cached
                row.set_thumb_file(cached)
            else:
                pending_thumbs.append((fp, thumb))
            if cur_path and os.path.normpath(fp) == os.path.normpath(cur_path):
                restore = item
        if restore:
            self.list_files.setCurrentItem(restore)
        if pending_thumbs:
            self._start_thumb_queue(pending_thumbs)
        if pending_meta:
            self._start_meta_queue(pending_meta)

    def _selected_path(self) -> str:
        it = self.list_files.currentItem()
        if not it:
            return ""
        return it.data(Qt.UserRole) or ""

    def _select_path(self, path: str):
        it = self._find_item_by_path(path)
        if it is not None:
            self.list_files.setCurrentItem(it)

    def _play_path(self, path: str):
        """播放本机录像文件（系统默认播放器）。"""
        path = (path or "").strip()
        if not path or not os.path.isfile(path):
            self._set_status("文件不存在或已删除")
            self.refresh_list()
            return
        self._select_path(path)
        _open_file(path)
        self._set_status(f"播放：{os.path.basename(path)}")

    def _delete_path(self, path: str):
        """行内删除：弹窗确认后删除本机文件 + 缩略图缓存。"""
        path = (path or "").strip()
        if not path:
            return
        if not os.path.isfile(path):
            self._set_status("文件已不存在，已刷新列表")
            self.refresh_list()
            return
        name = os.path.basename(path)
        r = QMessageBox.question(
            self,
            "删除录像",
            f"确定删除本机录像吗？\n\n{name}\n\n此操作不可恢复。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        try:
            os.remove(path)
            thumb = self._thumb_cache.pop(path, None)
            if not thumb:
                thumb = self._thumb_path_for(path)
            if thumb and os.path.isfile(thumb):
                try:
                    os.remove(thumb)
                except Exception:
                    pass
            self.refresh_list()
            self._set_status(f"已删除 {name}")
        except Exception as e:
            self._set_status(f"删除失败：{e}")
            message_box_warn(self, "删除失败", str(e))

    def _open_save_dir(self):
        d = self._resolve_save_dir()
        try:
            ensure_dir(d)
        except Exception:
            pass
        if os.path.isdir(d):
            _open_in_file_manager(d, select=False)

    # ── 偏好 ─────────────────────────────────────────────────
    def export_settings(self) -> dict:
        d = {
            "save_path": self._resolve_save_dir().replace("\\", "/"),
            "hide_window": bool(self.chk_hide.isChecked()),
            "show_cursor": bool(self.chk_cursor.isChecked()),
            "default_region": rect_to_dict(self._default_region) if self._default_region else None,
        }
        return d

    def apply_settings(self, d: dict):
        d = d or {}
        path = (d.get("save_path") or "").strip()
        if path:
            self.apply_save_path(path)
        if "hide_window" in d:
            self.chk_hide.setChecked(bool(d.get("hide_window")))
        if "show_cursor" in d:
            self.chk_cursor.setChecked(bool(d.get("show_cursor")))
        region = dict_to_rect(d.get("default_region"))
        if self._default_region != region:
            self._set_status(f"已保留选区 · 最长录制 {MAX_SECONDS} 秒" if region else f"请选择区域 · 最长录制 {MAX_SECONDS} 秒")
            self.region_preview.display(QPixmap(), "点击「预览」获取画面")
            self.region_preview.setToolTip("")
        self._default_region = region
        self._refresh_region_label()

    def refresh_theme(self, *_):
        self._style_recorder()
        self._update_ffmpeg_label()
        # 主题切换：行内文案 + 占位图底色（真实缩略图比例不变，整表刷新最稳）
        try:
            self.refresh_list(force=True)
        except Exception:
            pass

    def on_enter(self):
        self._refresh_path_label()
        self._update_ffmpeg_label()
        self._refresh_region_label()
        self.refresh_list()

    def shutdown(self):
        stop_qthread(self._ffmpeg_worker, name="ffmpeg_check")
        self._tick.stop()
        if self._recorder.is_recording:
            try:
                self._recorder.stop(discard=False)
            except Exception:
                self._recorder.force_kill()
            try:
                self.recording_changed.emit(False)
            except Exception:
                pass
        self._close_outline()
        if self._bar is not None:
            try:
                self._bar.close()
            except Exception:
                pass
            self._bar = None
        self._close_select_overlay()
        self._close_adjust()
        self._stop_thumb_worker()
        self._stop_meta_worker()
        self._restore_main()
