"""文件拖入区共享样式，根据可用高度切换图文排列。"""
from PyQt5.QtCore import Qt, QSize, QRectF
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QSizePolicy

from styles.style_all import theme, tk


def file_drop_style(page_key, *, active=False):
    if active:
        fill, edge = ("rgba(45,142,255,52)", "#70b9ff") if theme.is_dark else ("#dfedff", "#1673da")
    else:
        fill, edge = ("rgba(85,151,245,14)", "#657f9e") if theme.is_dark else ("rgba(60,141,255,12)", "#98b3d3")
    line = "solid" if active else "dashed"
    return f"background:{fill};border:1px {line} {edge};border-radius:11px;"


def paint_drop_hint(widget, title, detail="", *, active=False):
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    w, h = widget.width(), widget.height()
    accent = QColor("#76baff" if theme.is_dark else "#146cd4")
    font = widget.font()
    font.setPixelSize(13)
    font.setWeight(QFont.DemiBold)
    p.setFont(font)
    compact = h < 73
    show_detail = bool(detail) and h >= 96 and not active
    size = 24 if compact else 32
    text = title
    if compact:
        width = min(max(1, w - 52), p.fontMetrics().horizontalAdvance(text) + 2)
        x, y = (w - width - size - 8) / 2, (h - size) / 2
        label = QRectF(x + size + 8, 0, width, h)
    else:
        x, y = (w - size) / 2, (h - size - 28 - (20 if show_detail else 0)) / 2
        label = QRectF(6, y + size + 6, w - 12, 22)
    p.save()
    p.translate(x, y)
    p.scale(size / 32, size / 32)
    fill = QColor(accent)
    fill.setAlpha(48 if active else 27)
    p.setBrush(fill)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(0, 0, 32, 32), 9, 9)
    p.setPen(QPen(accent, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(16, 6, 16, 18)
    p.drawLine(11, 13, 16, 18)
    p.drawLine(21, 13, 16, 18)
    p.drawLine(7, 18, 7, 24)
    p.drawLine(7, 24, 25, 24)
    p.drawLine(25, 24, 25, 18)
    p.restore()
    p.setPen(accent if active else QColor(tk("text")))
    p.drawText(label, Qt.AlignCenter, p.fontMetrics().elidedText(text, Qt.ElideRight, int(label.width())))
    if show_detail:
        font.setPixelSize(12)
        font.setBold(False)
        p.setFont(font)
        p.setPen(QColor(tk("text_mut")))
        p.drawText(label.translated(0, 20), Qt.AlignCenter, p.fontMetrics().elidedText(detail, Qt.ElideRight, w - 12))
    p.end()


class FileDropPlaceholder(QFrame):
    def __init__(self, page_key, description, parent=None, *, detail="", framed=True):
        super().__init__(parent)
        self._page_key = page_key
        self._active = False
        self._framed = framed
        self._detail = detail
        self.setObjectName("FileDropPlaceholder")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setText(description)
        self.refresh_theme()
        theme.changed.connect(self.refresh_theme)

    def setText(self, text):
        self._title = text
        self.setAccessibleName(text)
        self.setToolTip("\n".join(filter(None, (text, self._detail))))
        self.update()

    def sizeHint(self):
        return QSize(0, 48)

    def minimumSizeHint(self):
        return QSize(0, 32)

    def set_active(self, on):
        if on != self._active:
            self._active = on
            self.refresh_theme()

    def refresh_theme(self, *_):
        css = file_drop_style(self._page_key, active=self._active) if self._framed else "background:transparent;border:none;"
        self.setStyleSheet(f"QFrame#FileDropPlaceholder{{{css}}}")
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        action = "松开即可上传" if self._page_key == "yun" else "松开即可添加"
        paint_drop_hint(self, action if self._active else self._title, self._detail, active=self._active)
