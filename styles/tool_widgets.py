"""Shared controls for screenshot and quick-save pages."""
from PyQt5.QtCore import Qt, QRectF, QEvent
from PyQt5.QtGui import QPainter, QColor, QPen, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QBoxLayout, QCheckBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from styles.style_all import theme, content_secondary_color


class OptionCell(QFrame):
    """标题和短值保持在同一个有底色的小区域内。"""
    def __init__(self, title, *controls):
        super().__init__()
        self.setObjectName("OptionCell")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMaximumWidth(330)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 4, 6, 4)
        row.setSpacing(4)
        label = QLabel(title) if isinstance(title, str) else title
        row.addWidget(label)
        row.addStretch(1)
        for control in controls:
            row.addWidget(control)
        if isinstance(controls[0], QCheckBox):
            label.setBuddy(controls[0])
        self._restyle()
        theme.changed.connect(self._restyle)

    def _restyle(self, *_):
        fill = "rgba(255,255,255,16)" if theme.is_dark else "rgba(53,84,145,18)"
        self.setStyleSheet(f"QFrame#OptionCell{{background:{fill}; border:none; border-radius:7px;}}")


class OptionPair(QWidget):
    """按两项实际宽度决定并排或换行，避免缩窗时挤掉组合键。"""
    def __init__(self, first, second):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMaximumWidth(668)
        self._cells = first, second
        self._box = QBoxLayout(QBoxLayout.TopToBottom, self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(8)
        for cell in self._cells:
            self._box.addWidget(cell, 1)

    def event(self, event):
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest, QEvent.Show) and hasattr(self, "_box"):
            required = max(c.layout().minimumSize().width() for c in self._cells) * 2 + 8
            direction = QBoxLayout.LeftToRight if self.width() >= required else QBoxLayout.TopToBottom
            if self._box.direction() != direction:
                self._box.setDirection(direction)
                self.updateGeometry()
        return super().event(event)


class ToolSwitch(QCheckBox):
    def __init__(self, label, *, on_color="#0a84ff"):
        super().__init__()
        self._on_color = on_color
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 26)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(.45)
        p.setPen(Qt.NoPen)
        off = "#60636e" if theme.is_dark else "#b9bec8"
        p.setBrush(QColor(self._on_color if self.isChecked() else off))
        p.drawRoundedRect(QRectF(2, 3, 36, 20), 10, 10)
        p.setBrush(Qt.white)
        p.drawEllipse(QRectF(20 if self.isChecked() else 4, 5, 16, 16))
        if self.hasFocus():
            p.setPen(QPen(QColor("#409cff"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(.5, 1, 39, 24), 12, 12)


def tool_icon(kind, size=28, outline=False, *, tint=None):
    color, shape = {
        "camera": ("#1686f3", '<path d="M6 12q0-2 2-2h4l2-3h5l2 3h3q2 0 2 2v10q0 2-2 2H8q-2 0-2-2Z"/><circle cx="16" cy="17" r="4"/>'),
        "keyboard": ("#8961df", '<rect x="5" y="8" width="22" height="16" rx="3"/><path d="M10 13h.1m4 0h.1m4 0h.1m4 0h.1M10 17h.1m4 0h.1m4 0h.1m4 0h.1M12 21h8"/>'),
        "options": ("#ea9717", '<path d="M7 10h3m4 0h11M7 16h11m4 0h3M7 22h5m4 0h9"/><circle cx="12" cy="10" r="2"/><circle cx="20" cy="16" r="2"/><circle cx="14" cy="22" r="2"/>'),
        "video": ("#7356da", '<rect x="5" y="9" width="15" height="14" rx="3"/><path d="M20 14l7-4v12l-7-4z"/>'),
        "audio": ("#ed4265", '<path d="M7 14v4m5-9v14m5-18v22m5-16v10m5-7v4"/>'),
        "gallery": ("#f39822", '<rect x="9" y="6" width="17" height="17" rx="3"/><path d="M5 11v12q0 4 4 4h12M10 20l6-6 4 4 3-3 3 3"/>'),
        "image": ("#1686f3", '<rect x="6" y="7" width="20" height="18" rx="3"/><circle cx="12" cy="13" r="2"/><path d="M7 23l6-6 4 4 4-5 5 5"/>'),
        "text": ("#8961df", '<path d="M9 10h14M9 15h14M9 20h9M9 25h5"/>'),
        "folder": ("#ea9717", '<path d="M6 12V9q0-1 2-1h6l3 3h7q2 0 2 2v9q0 2-2 2H8q-2 0-2-2zm0 2h20"/>'),
        "history": ("#268ba2", '<path d="M6 15a10 10 0 1 1 2 7M6 9v6h6M16 10v7l4 2"/>'),
        "preview": ("#5274d9", '<path d="M4 16Q16 0 28 16Q16 32 4 16Z"/><circle cx="16" cy="16" r="4"/>'),
    }[kind]
    stroke = ("#8591aa" if theme.is_dark else "#8594ad") if outline else "white"
    color = "none" if outline else (tint or color)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
           f'<rect width="32" height="32" rx="8" fill="{color}"/>'
           f'<g fill="none" stroke="{stroke}" stroke-width="2" stroke-linecap="round" '
           f'stroke-linejoin="round">{shape}</g></svg>')
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pm.setDevicePixelRatio(2)
    return pm


def paint_tool_empty(widget, kind, message):
    painter = QPainter(widget)
    rect = widget.rect()
    icon = tool_icon(kind, 42, outline=True)
    painter.drawPixmap(rect.center().x() - 21, rect.center().y() - 36, icon)
    painter.setPen(QColor(content_secondary_color()))
    painter.drawText(rect.adjusted(4, rect.height() // 2 + 12, -4, 0),
                     Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, message)
