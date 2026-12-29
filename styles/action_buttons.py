"""Primary actions use the same colors without changing the layout of the host page."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QAbstractScrollArea, QPushButton, QToolButton


def action_colors(selector):
    # Only paint changes between states. Keep padding, font and border thickness constant.
    return f"""
{selector}:enabled {{
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #ffb452,stop:1 #f5982c);
    color:#321b04; border-color:#dd821d;
}}
{selector}:enabled:hover {{background:#ffb95f;color:#321b04;border-color:#dc811b;}}
{selector}:enabled:pressed {{background:#ea8821;color:#321b04;border-color:#ca7112;}}
{selector}:disabled {{
    background:rgba(128,132,140,0.18);color:rgba(132,136,145,0.85);
    border-color:rgba(128,132,140,0.24);
}}
"""


def mark_action(button):
    """Preserve local sizing, object names, shortcuts and existing enabled conditions."""
    base = button.styleSheet()
    if base and "{" not in base:
        base = type_name(button) + "{" + base + "}"
    selector = type_name(button)
    if button.objectName():
        selector += "#" + button.objectName()
    colors = action_colors(selector)
    if not base.endswith(colors):
        button.setStyleSheet(base + colors)
    return button


def type_name(button):
    return "QToolButton" if isinstance(button, QToolButton) else "QPushButton"


def stable_scroll_button(button):
    """Keep Tab navigation, but avoid click focus bouncing to an old index on disable."""
    if not isinstance(button, (QPushButton, QToolButton)):
        return
    if button.focusPolicy() != Qt.StrongFocus or button.isCheckable() or button.menu():
        return
    parent = button.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            if parent.viewport().isAncestorOf(button):
                button.setFocusPolicy(Qt.TabFocus)
            return
        if parent.isWindow():
            return
        parent = parent.parentWidget()
