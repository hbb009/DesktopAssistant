import ctypes
from ctypes import wintypes
from threading import Thread

from PyQt5.QtCore import QObject, QPoint, QPropertyAnimation, QRect, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication, QLabel

from styles.style_all import tk
from utils.app_paths import resource_path


class Monitor(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("bounds", wintypes.RECT),
                ("work", wintypes.RECT), ("flags", wintypes.DWORD),
                ("device", wintypes.WCHAR * 32)]


def locate_caret(target):
    """在后台读取当前插入点，返回屏幕物理坐标和所在显示器。"""
    arch = "x64" if ctypes.sizeof(ctypes.c_void_p) == 8 else "x86"
    path = resource_path("assets", "quick_input", "windows", arch, "quick_caret_v2.dll")
    try:
        fn = ctypes.CDLL(str(path)).LocateCaret
        fn.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), ctypes.POINTER(Monitor)]
        fn.restype = wintypes.BOOL
        rect, monitor = wintypes.RECT(), Monitor()
        if fn(target, ctypes.byref(rect), ctypes.byref(monitor)):
            return rect, monitor
    except (OSError, AttributeError):
        return None


def foreground():
    fn = ctypes.windll.user32.GetForegroundWindow
    fn.restype = wintypes.HWND
    return fn()


class ActivationHint(QObject):
    located = pyqtSignal(object, object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.generation = 0
        self.pending = False
        self.worker_busy = False
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self._probe)
        self.label = QLabel("急速输入法", None, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint |
                            Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.label.setAttribute(Qt.WA_TranslucentBackground)
        self.label.setAttribute(Qt.WA_ShowWithoutActivating)
        self.fade = QPropertyAnimation(self.label, b"windowOpacity", self)
        self.fade.setDuration(320)
        self.fade.setStartValue(1.0)
        self.fade.setEndValue(0.0)
        self.fade.finished.connect(self.label.hide)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.fade.start)
        self.located.connect(self._show_external, Qt.QueuedConnection)

    def cancel(self):
        self.generation += 1
        self.pending = False
        self.retry.stop()
        self.delay.stop()
        self.fade.stop()
        self.label.hide()

    def show_at_caret(self, target):
        self.cancel()
        self.pending = True
        self.interval = 100
        self._probe()

    def _probe(self):
        if not self.pending or self.worker_busy:
            return
        target = foreground()
        if not target:
            self._retry()
            return
        widget = QApplication.focusWidget()
        if widget and QApplication.activeWindow() and int(widget.window().winId()) == target:
            if widget.testAttribute(Qt.WA_InputMethodEnabled):
                rect = widget.inputMethodQuery(Qt.ImCursorRectangle)
                if rect and rect.height() > 0:
                    rect = QRect(rect.toRect() if hasattr(rect, "toRect") else rect)
                    rect.moveTopLeft(widget.mapToGlobal(rect.topLeft()))
                    self._show(rect, widget.screen())
                    return
            self._retry()
            return
        generation = self.generation
        self.worker_busy = True
        def locate():
            result = None
            try:
                found = locate_caret(target)
                if found:
                    rect, monitor = found
                    result = (monitor.device, rect.left-monitor.bounds.left,
                              rect.top-monitor.bounds.top, rect.bottom-rect.top)
            finally:
                self.located.emit(generation, target, result)
        Thread(target=locate, daemon=True).start()

    def _show_external(self, generation, target, result):
        self.worker_busy = False
        if not self.pending:
            return
        if not result or generation != self.generation or target != foreground():
            self._retry()
            return
        device, x, y, height = result
        for screen in QApplication.screens():
            if screen.name().split("\\")[-1].lower() == device.split("\\")[-1].lower():
                scale = screen.devicePixelRatio()
                point = screen.geometry().topLeft() + QPoint(round(x/scale), round(y/scale))
                self._show(QRect(point.x(), point.y(), 1, max(1, round(height/scale))), screen)
                return
        self._retry()

    def _retry(self):
        if self.pending:
            self.retry.start(self.interval)
            self.interval = min(1000, self.interval * 2)

    def _show(self, caret, screen):
        self.pending = False
        self.retry.stop()
        label = self.label
        label.setStyleSheet(f"QLabel {{background:{tk('panel')}; color:{tk('text')}; "
                            f"border:1px solid {tk('border')}; border-radius:8px; padding:4px 10px;}}")
        label.adjustSize()
        area = screen.availableGeometry()
        x = caret.right() + 5
        y = caret.bottom() + 5
        if x + label.width() > area.right() + 1:
            x = caret.left() - label.width() - 4
        if y + label.height() > area.bottom() + 1:
            y = caret.top() - label.height() - 4
        x = max(area.left(), x)
        y = max(area.top(), y)
        label.move(x, y)
        label.setWindowOpacity(1.0)
        label.show()
        label.raise_()
        self.delay.start(2000)
