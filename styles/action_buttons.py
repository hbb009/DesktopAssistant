"""Primary actions use the same colors without changing the layout of the host page."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QAbstractScrollArea, QPushButton, QToolButton


def compact_folder_button(button, text="打开", description=None):
    """目录操作留出完整提示，避免短按钮占满父布局。"""
    from PyQt5.QtGui import QIcon
    from PyQt5.QtCore import QSize
    from styles.tool_widgets import tool_icon

    hint = description or button.text()
    button.setAccessibleName(hint)
    button.setToolTip(hint)
    button.setText(text)
    button.setIcon(QIcon(tool_icon("folder", 16)))
    button.setIconSize(QSize(16, 16))
    button.setFixedWidth(78)
    button.setCursor(Qt.PointingHandCursor)
    return button


def action_colors(selector):
    # Only paint changes between states. Keep padding, font and border thickness constant.
    return f"""
{selector} {{
    border:1px solid transparent; border-radius:6px; font-weight:500;
}}
{selector}:enabled {{background:#ffa43a; color:#321b04;}}
{selector}:enabled:hover {{background:#ffb253; color:#321b04;}}
{selector}:enabled:pressed {{background:#ee9025; color:#321b04;}}
{selector}:enabled:focus {{border-color:#368be8;}}
{selector}:disabled {{
    background:rgba(128,132,140,0.18);color:rgba(132,136,145,0.85);
    border-color:transparent;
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
