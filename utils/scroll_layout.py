"""Keep Qt scroll area widths stable when the content starts or stops overflowing."""
from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtWidgets import QAbstractScrollArea


class _EmptyBarFilter(QObject):
    def eventFilter(self, bar, event):
        # Leave the space in Qt's layout, but don't draw an inactive track.
        return event.type() == QEvent.Paint and bar.minimum() == bar.maximum()


def reserve_vertical_scrollbar(widget):
    """Apply on show, after each page has configured its scrolling policies."""
    if not isinstance(widget, QAbstractScrollArea):
        return
    if widget.verticalScrollBarPolicy() != Qt.ScrollBarAsNeeded:
        return
    bar = widget.verticalScrollBar()
    if not bar.findChild(_EmptyBarFilter):
        bar.setAttribute(Qt.WA_OpaquePaintEvent, False)
        bar.installEventFilter(_EmptyBarFilter(bar))
    # Qt handles theme widths, table headers, right-to-left and custom margins.
    widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
