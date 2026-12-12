"""Qt window chrome. Keep system move, resize and snap through QWindow."""
import ctypes
import sys

from PyQt5.QtCore import Qt, QPointF
from PyQt5.QtGui import QRegion, QColor, QPainter, QLinearGradient, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QWidget, QHBoxLayout, QPushButton


def brand_mark():
    pm = QPixmap(128, 128)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    grad = QLinearGradient(12, 8, 104, 120)
    grad.setColorAt(0, QColor("#b282ff"))
    grad.setColorAt(1, QColor("#6745ea"))
    p.setPen(QPen(grad, 10, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    path = QPainterPath(QPointF(14, 16))
    for x, y in [(114,16),(114,78),(88,102),(57,102),(38,118),(38,102),(14,102)]:
        path.lineTo(x, y)
    path.closeSubpath()
    p.drawPath(path)
    for x in (62, 88):
        p.drawLine(x, 45, x, 69)
    p.end()
    return pm


class DragBar(QWidget):
    """The page header doubles as the window drag area."""
    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            toggle_maximized(self.window())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.window().windowHandle().startSystemMove()


def toggle_maximized(window):
    window.showNormal() if window.isMaximized() else window.showMaximized()


class CaptionButton(QPushButton):
    """Draw standard caption shapes without depending on installed symbol fonts."""
    def __init__(self, label, action, parent):
        super().__init__(parent)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setFixedSize(38, 32)
        self.setFocusPolicy(Qt.NoFocus)
        self.clicked.connect(action)

    def paintEvent(self, event):
        w = self.window()
        close = self.accessibleName() == "关闭"
        light = w.is_light_theme
        p = QPainter(self)
        fg = QColor("#202128" if light else "#f6f7fa")
        if self.underMouse() or self.isDown():
            if close:
                bg = QColor("#c42b1c" if self.isDown() else "#e81123")
                fg = QColor("white")
            else:
                bg = QColor(0,0,0,38 if self.isDown() else 21) if light else QColor(255,255,255,48 if self.isDown() else 26)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(self.rect(), 5, 5)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(fg, 1))
        p.translate(self.width()//2, self.height()//2)
        if close:
            p.setRenderHint(QPainter.Antialiasing)
            p.drawLine(-5,-5,5,5)
            p.drawLine(-5,5,5,-5)
        elif self.accessibleName() == "最小化":
            p.drawLine(-5,0,5,0)
        elif w.isMaximized():
            p.drawRect(-5,-3,8,8)
            p.drawLine(-3,-5,5,-5)
            p.drawLine(-3,-5,-3,-3)
            p.drawLine(5,-5,5,3)
            p.drawLine(3,3,5,3)
        else:
            p.drawRect(-5,-5,10,10)


class TitleStrip(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.setFixedSize(118, 34)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(0)
        for label, action in (
            ("最小化", window.showMinimized),
            ("最大化或还原", lambda: toggle_maximized(window)),
            ("关闭", window.close),
        ):
            row.addWidget(CaptionButton(label, action, self), 0, Qt.AlignVCenter)


class ResizeBorder(QWidget):
    """A transparent hit area keeps resize handles without a visible frame."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setMouseTracking(True)

    def sync(self):
        self.setGeometry(self.parentWidget().rect())
        self.setMask(QRegion(self.rect()) - QRegion(self.rect().adjusted(6, 6, -6, -6)))
        self.setVisible(not (self.window().isMaximized() or self.window().isFullScreen()))
        self.raise_()

    def _edge(self, pos):
        edge = Qt.Edges()
        if not self.window().isMaximized() and not self.window().isFullScreen():
            if pos.x() < 6:
                edge |= Qt.LeftEdge
            elif pos.x() >= self.width()-6:
                edge |= Qt.RightEdge
            if pos.y() < 6:
                edge |= Qt.TopEdge
            elif pos.y() >= self.height()-6:
                edge |= Qt.BottomEdge
        return edge

    def mouseMoveEvent(self, e):
        edge = self._edge(e.pos())
        if edge in (Qt.TopEdge | Qt.LeftEdge, Qt.BottomEdge | Qt.RightEdge):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edge in (Qt.TopEdge | Qt.RightEdge, Qt.BottomEdge | Qt.LeftEdge):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edge:
            self.setCursor(Qt.SizeHorCursor if edge & (Qt.LeftEdge | Qt.RightEdge) else Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, e):
        edge = self._edge(e.pos())
        if e.button() == Qt.LeftButton and edge:
            self.window().windowHandle().startSystemResize(edge)
        else:
            super().mousePressEvent(e)


class _AccentPolicy(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_uint),
                ("color", ctypes.c_uint), ("animation", ctypes.c_uint)]


class _CompositionData(ctypes.Structure):
    _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p),
                ("size", ctypes.c_size_t)]


def _apply_backdrop(hwnd):
    """Use the live compositor, never capture the desktop or blur child controls."""
    if sys.platform != "win32" or sys.getwindowsversion().major < 10:
        return False
    try:
        import winreg
        enabled = True
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                enabled = bool(winreg.QueryValueEx(key, "EnableTransparency")[0])
        except OSError:
            pass
        # WCA_ACCENT_POLICY / ACCENT_ENABLE_BLURBEHIND. Windows owns the kernel.
        policy = _AccentPolicy(3 if enabled else 0, 0, 0, 0)
        data = _CompositionData(19, ctypes.addressof(policy), ctypes.sizeof(policy))
        apply = ctypes.WinDLL("user32").SetWindowCompositionAttribute
        apply.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CompositionData)]
        apply.restype = ctypes.c_int
        return bool(apply(hwnd, ctypes.byref(data))) and enabled
    except (AttributeError, OSError):
        return False


class GlassWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._blur_active = False
        self._resize_border = ResizeBorder(self)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_backdrop()

    def refresh_backdrop(self):
        self._blur_active = _apply_backdrop(int(self.winId()))
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_border.sync()

    def paintEvent(self, event):
        # A low-saturation veil preserves text contrast over moving backgrounds.
        # The compositor controls actual backdrop saturation and blur radius.
        if self.is_light_theme:
            tint = QColor(231, 237, 246, 183)
        else:
            tint = QColor.fromHsv(218, 46, 39, 184)
        if not self._blur_active:
            tint.setAlpha(255)
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(event.rect(), tint)
