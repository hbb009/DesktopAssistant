"""Primary actions use the same colors without changing the layout of the host page."""
import re

from PyQt5.QtCore import Qt, QSize, QPointF
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QAbstractScrollArea, QPushButton, QToolButton

# 与 Chrome 缓存记录里「播放」按钮同高。
RECORD_DELETE_SIDE = 28
RECORD_DELETE_ICON = 18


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


# 主题里已经把文字上移 1px 的种类，这里不再挪一次。
_PRE_NUDGED_KINDS = {"primary", "mini", "live"}
# 页自己的样式表写了左右内边距。垂直挪动写在那条规则里，避免这里覆盖掉。
_PAGE_OWNED_PADDING = {"ShotNow", "RecStart"}
_KIND_PADDING = {
    "medium": "-1px 12px 1px 12px",
    "std": "0px 4px 2px 4px",
}
# 全局 QPushButton 是 4px 14px。上移 1px 后左右仍是 14。
_DEFAULT_PADDING = "3px 14px 5px 14px"
_PADDING_RE = re.compile(r"padding\s*:\s*([^;}{]+)")
_ORANGE_MARK = "/*action*/"


def _padding_edges(raw):
    nums = []
    for part in raw.replace("px", " ").split():
        try:
            nums.append(int(part))
        except ValueError:
            return None
    if len(nums) == 1:
        top = right = bottom = left = nums[0]
    elif len(nums) == 2:
        top = bottom = nums[0]
        right = left = nums[1]
    elif len(nums) == 3:
        top, right, bottom = nums
        left = right
    elif len(nums) == 4:
        top, right, bottom, left = nums
    else:
        return None
    return top, right, bottom, left


def _rewrite_padding(css):
    """把按钮自己写的上下内边距上移 1px，左右和总高度保持不变。"""
    matches = list(_PADDING_RE.finditer(css))
    if not matches:
        return css, False
    for match in reversed(matches):
        edges = _padding_edges(match.group(1))
        if edges is None:
            continue
        top, right, bottom, left = edges
        if top == bottom - 2:
            continue
        shifted = f"{top - 1}px {right}px {bottom + 1}px {left}px"
        css = css[:match.start(1)] + shifted + css[match.end(1):]
    return css, True


def _fallback_padding(button):
    if button.objectName() in _PAGE_OWNED_PADDING:
        return ""
    if button.objectName() == "BtnDownload":
        return "2px 12px 4px 12px"
    kind = str(button.property("kind") or "")
    if kind in _PRE_NUDGED_KINDS:
        return ""
    return _KIND_PADDING.get(kind, _DEFAULT_PADDING)


def action_colors(selector, padding=""):
    # 边框厚度保持 1px。颜色跟填充走，顶边才是完整的 1px，不会透出半像素底色。
    # padding 只在调用方传入时写上，左右值与原来的规则一致。
    pad = f" padding:{padding};" if padding else ""
    return f"""
{selector} {{{_ORANGE_MARK}
    border:1px solid transparent; border-radius:6px; font-weight:500;{pad}
}}
{selector}:enabled {{background:#ffa43a; color:#321b04; border-color:#ffa43a;}}
{selector}:enabled:hover {{background:#ffb253; color:#321b04; border-color:#ffb253;}}
{selector}:enabled:pressed {{background:#ee9025; color:#321b04; border-color:#ee9025;}}
{selector}:enabled:focus {{border-color:#368be8;}}
{selector}:disabled {{
    background:rgba(128,132,140,0.18);color:rgba(132,136,145,0.85);
    border-color:rgba(128,132,140,0.18);
}}
"""


def mark_action(button):
    """Preserve local sizing, object names, shortcuts and existing enabled conditions."""
    base = button.styleSheet() or ""
    if _ORANGE_MARK in base:
        return button
    if base and "{" not in base:
        base = type_name(button) + "{" + base + "}"
    selector = type_name(button)
    if button.objectName():
        selector += "#" + button.objectName()
    base, had_padding = _rewrite_padding(base)
    padding = "" if had_padding else _fallback_padding(button)
    colors = action_colors(selector, padding)
    button.setStyleSheet(base + colors)
    return button


def type_name(button):
    return "QToolButton" if isinstance(button, QToolButton) else "QPushButton"


def delete_ink():
    """记录行删除图标。延迟引入主题，避免和 style_all 循环导入。"""
    from styles.style_all import theme
    return "#ff5c5c" if theme.is_dark else "#d92d2d"


def delete_mark(color, size=RECORD_DELETE_ICON):
    """红色叉。画在两倍像素上，缩回按钮后笔画仍然清楚。"""
    size = max(12, int(size))
    image = QPixmap(size * 2, size * 2)
    image.setDevicePixelRatio(2)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    span = float(size)
    pen = QPen(QColor(color), max(2.4, span * 0.16))
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    inset = span * 0.22
    painter.drawLine(QPointF(inset, inset), QPointF(span - inset, span - inset))
    painter.drawLine(QPointF(span - inset, inset), QPointF(inset, span - inset))
    painter.end()
    return QIcon(image)


def refresh_delete_icon(button):
    if button is None:
        return
    button.setIcon(delete_mark(delete_ink()))
    button.setIconSize(QSize(RECORD_DELETE_ICON, RECORD_DELETE_ICON))


def square_delete_button(object_name):
    """记录行上的删除：28×28 正方形，高度与「播放」一致。"""
    button = QPushButton()
    button.setObjectName(object_name)
    button.setFixedSize(RECORD_DELETE_SIDE, RECORD_DELETE_SIDE)
    button.setCursor(Qt.PointingHandCursor)
    button.setFocusPolicy(Qt.TabFocus)
    button.setAccessibleName("删除")
    button.setToolTip("删除")
    refresh_delete_icon(button)
    return button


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
