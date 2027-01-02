# styles/style_all.py
# ---------------------------------------------------------------------------
# 全站样式合并文件（原 style_theme.py / style_common.py /
# style_douyin.py 等合并而来）。
#
# 【为什么合并】桌面小程序体量不大，文件之间没有命名冲突，拆分带来的
# "改一处只影响一个文件"收益小于"多开多个文件找东西"的成本，遂合一。
#
# 【迁移方式】所有变量名/函数名完全不变，只是**模块路径**变了：
#     原来：from styles.style_theme import theme, tk, fmt
#     现在统一：from styles.style_all import theme, tk, fmt, make_card, ...
#
# 【结构】本文件从上到下分 5 段：
#   1. 主题引擎（原 style_theme.py）—— 全局色板、theme/tk/fmt
#   2. 全局卡片工具箱（原 style_common.py）
#   4. 抖音下载页专属（原 style_douyin.py）
#   5. 共用 Tab 样式（视频等 VIDEO_TAB_QSS）
# AI 聊天/反推/无滚轮下拉等已拆到 styles_api/（APIv913 专用）。
# ---------------------------------------------------------------------------

from styles.action_buttons import action_colors, mark_action
import re

from PyQt5.QtCore import QObject, pyqtSignal, Qt, QRect
from PyQt5.QtGui import QIcon, QPixmap, QPainter, QColor, QFont
from PyQt5.QtWidgets import (
    QTabBar, QStyle, QStyleOptionTab, QStyleOptionButton,
    QLabel, QGroupBox, QFrame, QBoxLayout, QWidget, QHBoxLayout, QVBoxLayout,
    QSizePolicy, QLineEdit, QPushButton, QScrollArea, QComboBox,
)
from utils.logger import get_logger

_log = get_logger(__name__)


# 弹窗 / 说明文字：网址、英文、路径等可鼠标拖选复制
_SELECTABLE_LABEL_FLAGS = (
    Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
)
# 可选中 + 可点链接（用于 GitHub 等）
_SELECTABLE_LINK_FLAGS = Qt.TextBrowserInteraction


def set_label_selectable(label: QLabel, *, links: bool = False) -> QLabel:
    """让 QLabel 文字可鼠标选中；links=True 时还支持点开 <a href>。"""
    if label is None:
        return label
    try:
        label.setTextInteractionFlags(
            _SELECTABLE_LINK_FLAGS if links else _SELECTABLE_LABEL_FLAGS
        )
    except Exception:
        pass
    return label


def set_message_box_selectable(box) -> None:
    """QMessageBox 正文可选中（含 chrome://、路径、英文说明）。"""
    if box is None:
        return
    try:
        box.setTextInteractionFlags(_SELECTABLE_LABEL_FLAGS)
    except Exception:
        pass


MSG_AUTO_CLOSE_SEC = 5


def attach_ok_auto_close(dialog, ok_btn, sec=None) -> None:
    """关闭按钮显示倒计时，到 0 自动点它。定时器挂在弹窗上，提前点不会空回调。"""
    if dialog is None or ok_btn is None:
        return
    if sec is None:
        sec = MSG_AUTO_CLOSE_SEC
    try:
        left = int(sec)
    except (TypeError, ValueError):
        left = 0
    if left <= 0:
        return
    from PyQt5.QtCore import QTimer

    orig = (ok_btn.text() or "").strip() or "确定"
    state = {"left": left}

    def _paint():
        ok_btn.setText(f"{orig}（{state['left']}）")

    def _tick():
        state["left"] -= 1
        if state["left"] <= 0:
            timer.stop()
            try:
                ok_btn.click()
            except Exception:
                try:
                    dialog.accept()
                except Exception:
                    pass
            return
        _paint()

    timer = QTimer(dialog)
    timer.setInterval(1000)
    timer.timeout.connect(_tick)
    _paint()
    timer.start()


def message_box_info(parent, title: str, text: str, **kwargs):
    """可拖选正文的 QMessageBox.information。默认不自动关闭；
    需要自动关时传 auto_close_sec=N 秒。"""
    from PyQt5.QtWidgets import QMessageBox
    box = QMessageBox(parent)
    box.setIcon(kwargs.get("icon", QMessageBox.Information))
    box.setWindowTitle(title or "")
    box.setText(text or "")
    if kwargs.get("informative"):
        box.setInformativeText(kwargs.get("informative") or "")
    set_message_box_selectable(box)
    box.setStandardButtons(kwargs.get("buttons", QMessageBox.Ok))
    sec = kwargs.get("auto_close_sec", 0)
    attach_ok_auto_close(box, box.button(QMessageBox.Ok), sec)
    return box.exec_()


def message_box_warn(parent, title: str, text: str, **kwargs):
    """可拖选正文的 QMessageBox.warning。默认不自动关闭；
    需要自动关时传 auto_close_sec=N 秒。"""
    from PyQt5.QtWidgets import QMessageBox
    box = QMessageBox(parent)
    box.setIcon(kwargs.get("icon", QMessageBox.Warning))
    box.setWindowTitle(title or "")
    box.setText(text or "")
    if kwargs.get("informative"):
        box.setInformativeText(kwargs.get("informative") or "")
    set_message_box_selectable(box)
    box.setStandardButtons(kwargs.get("buttons", QMessageBox.Ok))
    sec = kwargs.get("auto_close_sec", 0)
    attach_ok_auto_close(box, box.button(QMessageBox.Ok), sec)
    return box.exec_()


def message_box_critical(parent, title: str, text: str, **kwargs):
    """可拖选正文的 QMessageBox.critical。默认不自动关闭；
    需要自动关时传 auto_close_sec=N 秒。"""
    from PyQt5.QtWidgets import QMessageBox
    box = QMessageBox(parent)
    box.setIcon(kwargs.get("icon", QMessageBox.Critical))
    box.setWindowTitle(title or "")
    box.setText(text or "")
    if kwargs.get("informative"):
        box.setInformativeText(kwargs.get("informative") or "")
    set_message_box_selectable(box)
    box.setStandardButtons(kwargs.get("buttons", QMessageBox.Ok))
    sec = kwargs.get("auto_close_sec", 0)
    attach_ok_auto_close(box, box.button(QMessageBox.Ok), sec)
    return box.exec_()


# ═══════════════════════════════════════════════════════════════════════════
# 1. 主题引擎（原 styles/style_theme.py）
# ═══════════════════════════════════════════════════════════════════════════
# 全局色板中枢。
#
# 用法：
#   from styles.style_all import theme, tk, fmt
#
#   # 1) 样式模块里定义模板（占位符用 {token}）
#   PANEL_QSS = "QWidget{{ background:{panel}; border:1px solid {border}; }}"
#
#   # 2) 应用时格式化
#   self.setStyleSheet(fmt(PANEL_QSS))
#
#   # 3) 订阅主题变更
#   theme.changed.connect(self.refresh_theme)
#
# 注意：模板里字面量的花括号要写成 {{ }}（Python format 规则）。

# ── 深色（原 app.qss 色系）─────────────────────────────────────
DARK = {
    # 底层
    "bg":           "#202329",   # 窗口底
    "panel":        "#30353e",   # 卡片/面板
    "panel_2":      "#252a32",   # 更深的次级面板（对话气泡、下拉）
    "panel_3":      "#282d35",   # tab 栏
    "panel_deep":   "#181b20",   # 比 panel_2 更深一层（思考/来源气泡正文）
    "topbar":       "#252933",
    "canvas":       "#111110",   # WebEngine / 画布纯黑底

    # 输入控件
    "input_bg":     "#343a44",
    "input_bg_ro":  "#303640",   # readOnly
    "input_deep":   "#181b21",   # SD/ComfyUI 的深输入框

    # 描边
    "border":       "#494f58",
    "border_soft":  "#393f49",
    "border_2":     "#515761",
    "border_3":     "#565d67",

    # 文字
    "text":         "#f2f3f7",
    "text_strong":  "#fafafd",
    "text_mut":     "#c1c6d2",
    "text_dim":     "#aab1be",
    "text_faint":   "#969eae",

    # 交互
    "accent":       "#3a8ee0",
    "accent_hover": "#2f7cc8",
    "accent_dis":   "#2a3454",
    "hover_veil":   "rgba(255,255,255,0.04)",
    "sel_bg":       "#1f3a8a",
    "sel_bg_hover": "#1e4a80",
    "sel_text":     "#93c5fd",
    "row_bg":       "#1a2138",

    # 对话气泡（用户浅蓝 / AI 浅绿，暗色下调暗）
    "bubble_user_bg":     "#1a2f4a",
    "bubble_user_border": "#3b6ea5",
    "bubble_ai_bg":       "#163528",
    "bubble_ai_border":   "#2f7a55",

}

# ── 浅色（temp1.png 扁平平面：纸色底 + 白卡片 + 灰绿强调）──
LIGHT = {
    "bg":           "#f6f6ef",   # 窗外柔和底
    "panel":        "#ffffff",   # 卡片 / 侧栏
    "panel_2":      "#f8faf4",
    "panel_3":      "#eef1e8",
    "panel_deep":   "#eef1e8",
    "topbar":       "#ffffff",
    "canvas":       "#f6f6ef",

    "input_bg":     "#f8faf4",
    "input_bg_ro":  "#eef1e8",
    "input_deep":   "#f8faf4",

    "border":       "#d4dcd4",
    "border_soft":  "#f6f6ef",
    "border_2":     "#d4dcd4",
    "border_3":     "#bac7bc",

    "text":         "#192c2c",
    "text_strong":  "#162723",
    "text_mut":     "#526461",
    "text_dim":     "#647469",
    "text_faint":   "#647469",

    "accent":       "#42634d",   # 导航选中 / 强调（灰绿）
    "accent_hover": "#34514b",
    "accent_dis":   "#d4dcd4",
    "hover_veil":   "rgba(66,99,77,0.06)",
    "sel_bg":       "#e6f2d1",
    "sel_bg_hover": "#dcebc9",
    "sel_text":     "#34514b",
    "row_bg":       "#f8faf4",

    # 对话气泡（用户浅蓝 / AI 浅绿）
    "bubble_user_bg":     "#ebf2ed",
    "bubble_user_border": "#a8c4b1",
    "bubble_ai_bg":       "#e6f2d1",
    "bubble_ai_border":   "#b2cb99",

}

# ── 语义强调色：两套主题通用，不参与切换 ───────────────────────
# （成功/失败/警告/品牌色 —— 深浅底上都够对比度，无需分叉）
ACCENTS = {
    "ok":      "#22c55e",
    "err":     "#ef4444",
    "warn":    "#f59e0b",
    "brand":   "#f97316",   # 抖音页橙色主题
    "info":    "#3b82f6",
    "purple":  "#a78bfa",
    "cyan":    "#7dd3fc",
}

_PALETTES = {"dark": DARK, "light": LIGHT}


# 界面缩放可选倍数（侧栏按钮菜单）
UI_SCALE_OPTIONS = (0.75, 1.0, 1.25, 1.5)


class _ThemeManager(QObject):
    """全局单例。切换主题 / 缩放时发出信号，各页面自行重刷样式。"""

    changed = pyqtSignal(str)        # 参数：'dark' | 'light'
    scale_changed = pyqtSignal(float)  # 参数：缩放倍数

    def __init__(self):
        super().__init__()
        # 默认深色（与 default_prefs / MainWindow 出厂一致）
        self._name = "dark"
        self._scale = 1.0

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_dark(self) -> bool:
        return self._name == "dark"

    @property
    def scale(self) -> float:
        """全站界面缩放倍数（1.0 = 设计稿原尺寸）。"""
        return self._scale

    @property
    def tokens(self) -> dict:
        d = dict(_PALETTES[self._name])
        d.update(ACCENTS)
        return d

    def set_theme(self, name: str):
        if name not in _PALETTES:
            raise ValueError(f"未知主题: {name}")
        if name == self._name:
            return
        self._name = name
        self.changed.emit(name)

    def set_scale(self, scale: float, *, quiet: bool = False) -> float:
        """设置全站 UI 缩放。返回归一化后的倍数。

        quiet=True 时只改数值不发信号（用于启动早期尚未建完窗体时）。
        """
        try:
            s = float(scale)
        except (TypeError, ValueError):
            s = 1.0
        # 夹在合理范围，并尽量对齐预设档
        s = max(0.5, min(3.0, s))
        best = min(UI_SCALE_OPTIONS, key=lambda x: abs(x - s))
        if abs(best - s) < 0.05:
            s = float(best)
        if abs(s - self._scale) < 1e-6:
            return self._scale
        self._scale = s
        if not quiet:
            self.scale_changed.emit(s)
            # 通知各页 refresh_theme，顺带重刷内联字号/边距
            self.changed.emit(self._name)
        return self._scale

    def toggle(self) -> str:
        self.set_theme("light" if self._name == "dark" else "dark")
        return self._name


theme = _ThemeManager()


class ThemedTabPage(QWidget):
    """Refresh expensive nested tab styles on demand, before the next paint."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._styled_dark = theme.is_dark
        theme.changed.connect(self._sync_tab_theme)

    def _sync_tab_theme(self, *_):
        if self.isVisible() and self._styled_dark != theme.is_dark:
            self._styled_dark = theme.is_dark
            self.refresh_theme()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_tab_theme()



def tk(key: str) -> str:
    """取单个色值：tk('panel') -> '#141b33'"""
    return theme.tokens[key]


def fmt(template: str) -> str:
    """把 {token} 占位符替换成当前主题色值。"""
    return template.format(**theme.tokens)


def sp(px) -> int:
    """设计像素 → int。

    整站缩放改由启动时 QT_SCALE_FACTOR 完成（见 mainv921），此处固定按 1×
    返回，避免与全局缩放叠乘。保留 sp() 仅为兼容旧调用。
    """
    try:
        v = float(px)
    except (TypeError, ValueError):
        return 1
    return max(1, int(round(v)))


def format_ui_scale(scale: float = None) -> str:
    """0.75 → '0.75×'，1.0 → '1×'。"""
    s = theme.scale if scale is None else float(scale)
    if abs(s - round(s)) < 1e-6:
        return f"{int(round(s))}×"
    # 去掉多余 0：1.50 → 1.5
    t = f"{s:.2f}".rstrip("0").rstrip(".")
    return f"{t}×"


_PX_RE = re.compile(r"(?<![\w.-])(-?\d+(?:\.\d+)?)px\b")


def scale_stylesheet(qss: str, scale: float = None) -> str:
    """把 QSS 里所有 Npx 按缩放倍数重写（圆角、字号、padding、边距等）。"""
    if not qss:
        return qss or ""
    s = theme.scale if scale is None else float(scale)
    if abs(s - 1.0) < 1e-6:
        return qss

    def _repl(m):
        try:
            n = float(m.group(1))
        except (TypeError, ValueError):
            return m.group(0)
        if n == 0:
            return "0px"
        out = int(round(n * s))
        # 原本 ≥1 的描边/空隙缩小时至少留 1px，避免线消失
        if abs(n) >= 1 and out == 0:
            out = 1 if n > 0 else -1
        return f"{out}px"

    return _PX_RE.sub(_repl, qss)


def apply_theme_palette(app=None, is_dark: bool = None) -> None:
    """按当前主题重写 QApplication 调色板。

    Windows 若开了系统深色模式，Qt 控件（尤其 QComboBox / QLineEdit）会优先用
    系统暗色 Base/Text，QSS 又写不全时就会出现「亮色主题 + 暗色下拉/黑底浅字」。
    这里把 Window/Base/Text/Button/Highlight 一次性对齐主题色。
    """
    from PyQt5.QtGui import QPalette, QColor
    from PyQt5.QtWidgets import QApplication

    if app is None:
        app = QApplication.instance()
    if app is None:
        return
    if is_dark is None:
        is_dark = theme.is_dark
    c = DARK if is_dark else LIGHT

    window = QColor(c["bg"])
    base = QColor(c["panel"])           # 输入框 / 下拉底
    alt = QColor(c["panel_2"])
    text = QColor(c["text"])
    text_strong = QColor(c["text_strong"])
    text_mut = QColor(c["text_mut"])
    button = QColor(c["panel_3"])
    highlight = QColor(c["sel_bg"])
    highlighted = QColor(c["sel_text"])
    border = QColor(c["border"])

    pal = app.palette()
    roles = (
        (QPalette.Window, window),
        (QPalette.WindowText, text),
        (QPalette.Base, base),
        (QPalette.AlternateBase, alt),
        (QPalette.Text, text),
        (QPalette.BrightText, text_strong),
        (QPalette.Button, button),
        (QPalette.ButtonText, text),
        (QPalette.Highlight, highlight),
        (QPalette.HighlightedText, highlighted),
        (QPalette.Link, QColor(c["accent"])),
        (QPalette.LinkVisited, QColor(c.get("accent_hover", c["accent"]))),
        (QPalette.Light, QColor(c["panel"])),
        (QPalette.Midlight, QColor(c["panel_3"])),
        (QPalette.Mid, border),
        (QPalette.Dark, QColor(c["border_3"])),
        (QPalette.Shadow, QColor(c["border_3"])),
    )
    for role, color in roles:
        for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
            if group == QPalette.Disabled and role in (
                QPalette.Text, QPalette.WindowText, QPalette.ButtonText,
            ):
                pal.setColor(group, role, text_mut)
            else:
                pal.setColor(group, role, color)
    try:
        pal.setColor(QPalette.PlaceholderText, text_mut)
    except Exception:
        pass
    app.setPalette(pal)


# ── 全站 QComboBox 统一样式 ─────────────────────────────────
# 高 28、圆角 8、现代 chevron、弹出列表圆角 + 主题选中色。
# 挂到 QApplication 样式表末尾，覆盖 app*.qss 里旧的简单 QComboBox
# 规则，以及 QGroupBox 内更高优先级选择器。
COMBO_H = 28
COMBO_RADIUS = 8
COMBO_CHEVRON_W = 12
COMBO_CHEVRON_H = 8
COMBO_DROP_W = 26


def _combo_chevron_url(is_dark: bool = None) -> str:
    """主题对应下拉箭头 SVG 的 file url（正斜线，供 QSS url()）。"""
    import os
    import sys
    if is_dark is None:
        is_dark = theme.is_dark
    name = "combo_chevron_dark.svg" if is_dark else "combo_chevron_light.svg"
    try:
        from utils.app_paths import resource_root
        base = resource_root()
    except Exception:
        base = getattr(sys, "_MEIPASS", None)
        if not base:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, "assets", name).replace("\\", "/")
    return path


# 选择器带祖先，压过 QGroupBox[titleVariant=accent] QComboBox 等旧规则
# 注意：
#  · 必须用 background-color（Windows 下 background 对 Combo 经常不生效）
#  · 不要写死 max-height，允许页面 setMinimumHeight(34) 等
#  · 可编辑下拉内嵌 QLineEdit、弹出 QListView 一并着色
_COMBO_QSS = """
/* ════ 全站下拉 · style_all.build_combo_qss ════ */
QComboBox,
QGroupBox QComboBox,
QFrame QComboBox,
QGroupBox[titleVariant="accent"] QComboBox,
QGroupBox[variant="card"] QComboBox,
QFrame[funcCard="1"] QComboBox,
QFormLayout QComboBox,
QAbstractItemView QComboBox {{
    background-color: {panel};
    background: {panel};
    border: 1px solid {border};
    border-radius: {radius}px;
    padding: 0px {pad_right}px 0px 10px;
    min-height: {h}px;
    color: {text};
    font-size: 13px;
    outline: none;
    combobox-popup: 0;
}}
QComboBox:hover,
QGroupBox QComboBox:hover,
QFrame QComboBox:hover,
QGroupBox[titleVariant="accent"] QComboBox:hover,
QFrame[funcCard="1"] QComboBox:hover {{
    border-color: {accent};
}}
QComboBox:focus,
QGroupBox QComboBox:focus,
QFrame QComboBox:focus,
QGroupBox[titleVariant="accent"] QComboBox:focus,
QFrame[funcCard="1"] QComboBox:focus,
QComboBox:on {{
    border-color: {accent};
}}
QComboBox:disabled,
QGroupBox QComboBox:disabled,
QFrame QComboBox:disabled,
QGroupBox[titleVariant="accent"] QComboBox:disabled,
QFrame[funcCard="1"] QComboBox:disabled {{
    color: {text_faint};
    background-color: {panel_3};
    background: {panel_3};
    border-color: {border_soft};
}}
QComboBox::drop-down,
QGroupBox QComboBox::drop-down,
QFrame QComboBox::drop-down,
QGroupBox[titleVariant="accent"] QComboBox::drop-down,
QFrame[funcCard="1"] QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: {drop_w}px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow,
QGroupBox QComboBox::down-arrow,
QFrame QComboBox::down-arrow,
QGroupBox[titleVariant="accent"] QComboBox::down-arrow,
QFrame[funcCard="1"] QComboBox::down-arrow {{
    image: url({chevron});
    width: {chev_w}px;
    height: {chev_h}px;
}}
/* 可编辑下拉：内嵌行编辑器（模型选择「默认模型」等） */
QComboBox QLineEdit,
QComboBox QLineEdit:focus,
QGroupBox QComboBox QLineEdit,
QFrame QComboBox QLineEdit {{
    background-color: transparent;
    background: transparent;
    border: none;
    color: {text};
    selection-background-color: {sel_bg};
    selection-color: {sel_text};
    padding: 0px;
    margin: 0px;
}}
/* 弹出列表（含可编辑/不可编辑） */
QComboBox QAbstractItemView,
QComboBox QListView,
QGroupBox QComboBox QAbstractItemView,
QFrame QComboBox QAbstractItemView,
QGroupBox[titleVariant="accent"] QComboBox QAbstractItemView,
QFrame[funcCard="1"] QComboBox QAbstractItemView {{
    background-color: {panel};
    background: {panel};
    border: 1px solid {border};
    border-radius: {radius}px;
    outline: none;
    padding: 4px;
    selection-background-color: {sel_bg};
    selection-color: {sel_text};
    color: {text};
}}
QComboBox QAbstractItemView::item,
QComboBox QListView::item {{
    min-height: 26px;
    padding: 4px 8px;
    color: {text};
    background: transparent;
}}
QComboBox QAbstractItemView::item:selected,
QComboBox QListView::item:selected {{
    background: {sel_bg};
    color: {sel_text};
}}
QComboBox QAbstractItemView::item:hover,
QComboBox QListView::item:hover {{
    background: {sel_bg};
    color: {sel_text};
}}
"""


# 全程序垂直滚动条的唯一样式，深浅主题及弹窗共用。
VERTICAL_SCROLLBAR_QSS = """
QScrollBar:vertical {
    background: transparent; border: none; width: 6px; margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #f0a542; border-radius: 3px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: #f7bb64; }
QScrollBar::handle:vertical:pressed { background: #dd932f; }
QScrollBar::handle:vertical:disabled { background: transparent; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0; width: 0; border: none; background: transparent;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""


def build_combo_qss(is_dark: bool = None) -> str:
    """生成全站 QComboBox 样式（供应用级 stylesheet 追加）。"""
    if is_dark is None:
        is_dark = theme.is_dark
    pal = DARK if is_dark else LIGHT
    chevron = _combo_chevron_url(is_dark=is_dark)
    return _COMBO_QSS.format(
        panel=pal["panel"],
        panel_3=pal["panel_3"],
        border=pal["border"],
        border_soft=pal["border_soft"],
        text=pal["text"],
        text_faint=pal["text_faint"],
        accent=pal["accent"],
        sel_bg=pal["sel_bg"],
        sel_text=pal["sel_text"],
        radius=COMBO_RADIUS,
        h=COMBO_H,
        pad_right=COMBO_DROP_W + 2,
        drop_w=COMBO_DROP_W,
        chev_w=COMBO_CHEVRON_W,
        chev_h=COMBO_CHEVRON_H,
        chevron=chevron,
    )


def polish_combo_widgets(root) -> None:
    """主题切换后强制所有 QComboBox 重新 polish，避免残留系统暗色绘制。"""
    if root is None:
        return
    widgets = []
    if isinstance(root, QComboBox):
        widgets = [root]
    elif isinstance(root, QWidget):
        widgets = root.findChildren(QComboBox)
    for cb in widgets:
        try:
            st = cb.style()
            if st is not None:
                st.unpolish(cb)
                st.polish(cb)
            cb.update()
            # 弹出视图也刷一遍
            try:
                view = cb.view()
                if view is not None:
                    vst = view.style()
                    if vst is not None:
                        vst.unpolish(view)
                        vst.polish(view)
                    view.update()
            except Exception:
                pass
        except Exception:
            pass


# 下载按钮与其他主操作共用纯色、圆角和交互状态。
BTN_DOWNLOAD_QSS = (
    "QPushButton#BtnDownload {padding:2px 12px 4px 12px;}"
    + action_colors("QPushButton#BtnDownload")
)


def apply_btn_download(btn) -> None:
    """把按钮做成抖音「粘贴并解析」同款：objectName + 控件级样式 + 字色 palette。"""
    from PyQt5.QtGui import QColor, QPalette
    btn.setObjectName("BtnDownload")
    btn.setStyleSheet(BTN_DOWNLOAD_QSS)
    pal = btn.palette()
    fg = QColor("#321b04")
    pal.setColor(QPalette.ButtonText, fg)
    pal.setColor(QPalette.WindowText, fg)
    pal.setColor(QPalette.Text, fg)
    btn.setPalette(pal)


# ═══════════════════════════════════════════════════════════════════════════
# 主按钮（蓝底白字）：「音频处理」共享播放行里的「处理」
# ───────────────────────────────────────────────────────────────────────────
# 用法：
#   from styles.style_all import apply_primary_button
#   btn = apply_primary_button(QPushButton("处理"))
#
# 样式：QPushButton[kind="primary"]（app.qss / app_light.qss）
# 高度与字号跟 kind="mini"（「打开文件夹」）完全一致（22px / 12px），
# 因为两个并排同在共享播放行里；靠蓝色 + 粗体区分主次。
# ═══════════════════════════════════════════════════════════════════════════

# 主按钮目标高度：与 mini 一致（QSS 22 + 上下边框 1 = 实测 23，控件按 22 收）
PRIMARY_BUTTON_H = 22


def apply_primary_button(btn: QPushButton) -> QPushButton:
    """把 QPushButton 打成全局蓝底白字「主按钮」样式（高 29px）。

    只改外观标记与指针；文案/信号由调用方自己设。
    返回同一按钮，便于链式写法：apply_primary_button(QPushButton("处理"))
    """
    btn.setProperty("kind", "primary")
    try:
        btn.setStyleSheet("")
        mark_action(btn)
    except Exception:
        pass
    try:
        btn.setCursor(Qt.PointingHandCursor)
    except Exception:
        pass
    try:
        btn.setFlat(False)
    except Exception:
        pass
    try:
        btn.setFixedHeight(PRIMARY_BUTTON_H)
    except Exception:
        pass
    st = btn.style()
    if st is not None:
        st.unpolish(btn)
        st.polish(btn)
    btn.update()
    return btn


def fit_primary_button(btn: QPushButton, extra: int = 28, sample: str = "处理中…") -> None:
    """按**固定的参照文案**算宽度，让按钮在「处理 / 处理中… / 取消」之间不跳宽。

    以前量的是 btn.text()，文案一变宽度就变，按钮会左右抖。
    现在默认量 sample（最长的那个），宽度全程固定。
    """
    if btn is None:
        return
    try:
        fm = btn.fontMetrics()
        w = max(
            fm.horizontalAdvance(sample or ""),
            fm.horizontalAdvance(btn.text() or ""),
        )
        btn.setFixedWidth(max(w + extra, 60))
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════
# 路径输入框（速存图文「文件夹」同款：圆角外框 + 左侧文件夹图标 + 路径文字）
# ───────────────────────────────────────────────────────────────────────────
# 用法：
#   from styles.style_all import apply_folder_path_edit, restyle_folder_path_edit
#   edit = QLineEdit()
#   act = apply_folder_path_edit(edit)           # 打标 + 加 📁 图标
#   # 主题切换时：
#   restyle_folder_path_edit(edit, act)
#
# 样式：QLineEdit[pathStyle="folder"]（app.qss / app_light.qss）
# 高度：padding 上下 3px（比普通输入框矮 6px）
# ═══════════════════════════════════════════════════════════════════════════

FOLDER_PATH_GLYPH = "📁"
# 路径框左侧图标边长。16 时 emoji 下沿容易被 QLineEdit action 槽裁切，缩一号到 14。
FOLDER_PATH_ICON_PX = 14


def make_glyph_icon(glyph: str = FOLDER_PATH_GLYPH, px: int = 16, color: str = None) -> QIcon:
    """用文字符号画小图标（📁 / ⌨ 等），颜色默认跟当前主题次要文字色。"""
    if not color:
        try:
            color = content_secondary_color()
        except Exception:
            color = tk("text_mut")
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    font = QFont()
    # 字号略小于画布，给 emoji 上下留余量，避免底部被切
    font.setPixelSize(max(10, int(px * 0.78)))
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(pm.rect(), Qt.AlignCenter, glyph)
    painter.end()
    return QIcon(pm)


def apply_folder_path_edit(
    edit: QLineEdit, glyph: str = FOLDER_PATH_GLYPH, px: int = FOLDER_PATH_ICON_PX
):
    """把 QLineEdit 做成「文件夹路径」全局样式：圆角框 + 左侧图标。

    基准：速存图文 → 速存图片 → 文件夹路径框。
    返回 leading QAction（主题切换时 restyle_folder_path_edit 更新图标色）。
    """
    edit.setProperty("pathStyle", "folder")
    try:
        edit.setStyleSheet("")  # 让 QSS pathStyle 生效
    except Exception:
        pass
    for act in list(edit.actions()):
        try:
            if act.property("folderPathIcon"):
                edit.removeAction(act)
        except Exception:
            pass
    icon = make_glyph_icon(glyph, px=px)
    action = edit.addAction(icon, QLineEdit.LeadingPosition)
    action.setProperty("folderPathIcon", True)
    action.setProperty("folderPathGlyph", glyph)
    action.setProperty("folderPathIconPx", int(px))
    st = edit.style()
    if st is not None:
        st.unpolish(edit)
        st.polish(edit)
    edit.update()
    return action


def restyle_folder_path_edit(
    edit: QLineEdit, action=None, glyph: str = None, px: int = None
):
    """主题切换时刷新路径框左侧图标颜色。"""
    if action is None:
        for act in edit.actions():
            if act.property("folderPathIcon"):
                action = act
                break
    if action is None:
        return
    g = glyph or action.property("folderPathGlyph") or FOLDER_PATH_GLYPH
    if px is None:
        stored = action.property("folderPathIconPx")
        try:
            px = int(stored) if stored is not None else FOLDER_PATH_ICON_PX
        except (TypeError, ValueError):
            px = FOLDER_PATH_ICON_PX
    action.setIcon(make_glyph_icon(str(g), px=px))


# ═══════════════════════════════════════════════════════════════════════════
# 小按钮（速存图文「安装」同款：矮、字略小、圆角略紧）
# ───────────────────────────────────────────────────────────────────────────
# 用法：
#   from styles.style_all import apply_mini_button
#   btn = QPushButton("安装")
#   apply_mini_button(btn)
#
# 样式：QPushButton[kind="mini"]（app.qss / app_light.qss）
# 尺寸：高 22px · 左右 padding 8px · 字 12px · 圆角 6px
# ═══════════════════════════════════════════════════════════════════════════

def apply_mini_button(btn: QPushButton) -> QPushButton:
    """把 QPushButton 打成全局「小按钮」样式（速存图文 →「安装」同款）。

    只改外观标记与指针；文案/信号由调用方自己设。
    返回同一按钮，便于链式写法：apply_mini_button(QPushButton("安装"))
    """
    btn.setProperty("kind", "mini")
    try:
        btn.setStyleSheet("")  # 清掉内联样式，让 QSS kind=mini 生效
    except Exception:
        pass
    try:
        btn.setCursor(Qt.PointingHandCursor)
    except Exception:
        pass
    try:
        btn.setFlat(False)
    except Exception:
        pass
    st = btn.style()
    if st is not None:
        st.unpolish(btn)
        st.polish(btn)
    btn.update()
    return btn


# ═══════════════════════════════════════════════════════════════════════════
# 中按钮（与「文件夹路径」框同高 29px：另选目录等同排操作）
# ───────────────────────────────────────────────────────────────────────────
# 用法：
#   from styles.style_all import apply_medium_button
#   btn = QPushButton("另选目录")
#   apply_medium_button(btn)
#
# 样式：QPushButton[kind="medium"]（app.qss / app_light.qss）
# 尺寸：实测高 29px（QSS 写 27 + 上下边框 1）· 左右 pad 12 · 字 13 · 圆角 7
# 小按钮 mini≈22 · 中按钮 medium=29 · 对齐路径框 pathStyle=folder
# ═══════════════════════════════════════════════════════════════════════════

# 中按钮目标高度（控件实际像素，含边框）：与 pathStyle=folder 路径框一致
MEDIUM_BUTTON_H = 29


def apply_medium_button(btn: QPushButton) -> QPushButton:
    """把 QPushButton 打成全局「中按钮」样式（高 29px，对齐文件夹路径框）。

    只改外观标记与指针；文案/信号由调用方自己设。
    返回同一按钮，便于链式写法：apply_medium_button(QPushButton("另选目录"))
    """
    btn.setProperty("kind", "medium")
    try:
        btn.setStyleSheet("")  # 清掉内联样式，让 QSS kind=medium 生效
    except Exception:
        pass
    try:
        btn.setCursor(Qt.PointingHandCursor)
    except Exception:
        pass
    try:
        btn.setFlat(False)
    except Exception:
        pass
    st = btn.style()
    if st is not None:
        st.unpolish(btn)
        st.polish(btn)
    btn.update()
    return btn


# ═══════════════════════════════════════════════════════════════════════════
# 【标准按钮 · kind="std"】全站「新建按钮一律用它」（以像素画板 · 画板页「批量导入」为准）
# ───────────────────────────────────────────────────────────────────────────
# 用法：
#   from styles.style_all import apply_std_button
#   btn = apply_std_button(QPushButton("批量导入"))   # 或 btn.setProperty("kind", "std")
# 规则：QPushButton[kind="std"]，由 build_std_button_qss() 生成（亮/暗两套），
#       已随 build_func_card_qss() 挂到全站 QSS；只匹配 kind="std"，不影响其它按钮。
# 外观：高 22（含 1px 边框）· pad 1px 4px · 字 12px/600 · 圆角 7 · 半透明底 + 细描边；
#       悬停/按下加亮，禁用变淡（配色同 kind=medium）。需要强调色时可在本按钮上
#       再叠一段本地 setStyleSheet（只改底色/字色），高度仍由本规则统一。
# 例外：纯图标按钮、可勾选的选项按钮、对话框默认键保持各自样式。
# ═══════════════════════════════════════════════════════════════════════════

STD_BUTTON_H = 22

_STD_BUTTON_COLORS = {
    "dark": dict(bg="rgba(255,255,255,0.06)", border="rgba(255,255,255,0.22)", color="#cfe0ff",
                 hbg="rgba(255,255,255,0.10)", hborder="rgba(255,255,255,0.30)", hcolor="#e6edff",
                 pbg="rgba(255,255,255,0.14)", pborder="rgba(255,255,255,0.40)",
                 dcolor="rgba(207,224,255,0.45)", dbg="rgba(255,255,255,0.04)", dborder="rgba(255,255,255,0.10)"),
    "light": dict(bg="#f8fafc", border="#e2e8f0", color="#334155",
                  hbg="rgba(0,0,0,0.06)", hborder="rgba(0,0,0,0.25)", hcolor="#1e293b",
                  pbg="rgba(0,0,0,0.10)", pborder="rgba(0,0,0,0.35)",
                  dcolor="rgba(0,0,0,0.35)", dbg="rgba(0,0,0,0.02)", dborder="rgba(0,0,0,0.08)"),
}


def build_std_button_qss(is_dark: bool = None) -> str:
    """标准按钮 QSS（只作用于 QPushButton[kind="std"]，增量、不改别的按钮）。"""
    if is_dark is None:
        is_dark = theme.is_dark
    c = _STD_BUTTON_COLORS["dark" if is_dark else "light"]
    sel = 'QPushButton[kind="std"]'
    inner = STD_BUTTON_H - 2 - 2   # 去掉上下 1px 边框与 1px 内边距
    return f"""
/* ════ 标准按钮 · style_all.build_std_button_qss · kind=std · 高 {STD_BUTTON_H} ════ */
{sel} {{
    background: {c["bg"]};
    border: 1px solid {c["border"]};
    color: {c["color"]};
    padding: 1px 4px;
    min-height: {inner}px;
    max-height: {inner}px;
    min-width: 0px;
    font-size: 12px;
    font-weight: 600;
    border-radius: 7px;
}}
{sel}:hover {{
    background: {c["hbg"]};
    border-color: {c["hborder"]};
    color: {c["hcolor"]};
}}
{sel}:pressed {{
    background: {c["pbg"]};
    border-color: {c["pborder"]};
}}
{sel}:disabled {{
    color: {c["dcolor"]};
    background: {c["dbg"]};
    border-color: {c["dborder"]};
}}
{sel}::menu-indicator {{ image: none; width: 0px; }}
"""


def apply_std_button(btn: QPushButton) -> QPushButton:
    """把 QPushButton 打成全站「标准按钮」（kind=std，高 22）。返回同一按钮。"""
    btn.setProperty("kind", "std")
    try:
        btn.setStyleSheet("")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFlat(False)
    except Exception:
        pass
    st = btn.style()
    if st is not None:
        st.unpolish(btn)
        st.polish(btn)
    btn.update()
    return btn


# ═══════════════════════════════════════════════════════════════════════════
# 活按钮（宽度随布局「活」：吃掉本行剩余宽度，高度固定）
# ───────────────────────────────────────────────────────────────────────────
# 用法：
#   from styles.style_all import apply_live_button
#   btn = apply_live_button(QPushButton("立即计算"))
#   row.addWidget(btn, 1)   # stretch≥1，才能吃到剩余宽度
#
# 样式：QPushButton[kind="live"]（app.qss / app_light.qss）
# 尺寸：高约 28px · 左右 pad 12 · 字 13 · 无固定宽（min 约 72）
# 小 mini≈22 · 中 medium=29 · 活 live=宽自适应
# ═══════════════════════════════════════════════════════════════════════════

LIVE_BUTTON_H = 28


def apply_simple_record(widget):
    """全局「简易记录」样式：列表区仅顶部虚线 + 标准记录区滚动条。

    基准：速存图文 →「运行记录」列表区。
    圆角外框由外层 make_card（功能区标准卡）提供，本样式不画左右/底边。
    适用：QListWidget / QTextEdit 等日志列表；**不**改字号。

    用法::

        from styles.style_all import apply_simple_record
        apply_simple_record(self.list_widget)
        apply_simple_record(self.log_box)   # 抖音「运行日志」
    """
    try:
        widget.setProperty("recordStyle", "simple")
    except Exception:
        pass
    try:
        widget.setAttribute(Qt.WA_StyledBackground, True)
    except Exception:
        pass
    try:
        # 内容溢出时才出现竖向滚动条，避免空白区也常驻一条空滚轨
        widget.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    except Exception:
        pass
    try:
        # QTextEdit 默认 StyledPanel 会画原生框，与「仅顶虚线」叠出左右底线
        from PyQt5.QtWidgets import QTextEdit, QFrame as _QF
        if isinstance(widget, QTextEdit):
            widget.setFrameShape(_QF.NoFrame)
            widget.setFrameShadow(_QF.Plain)
            widget.setLineWidth(0)
            widget.setMidLineWidth(0)
    except Exception:
        pass
    try:
        # 清内联样式，让 app.qss 的 recordStyle=simple 生效；不写 font-size
        widget.setStyleSheet("")
    except Exception:
        pass
    try:
        st = widget.style()
        if st is not None:
            st.unpolish(widget)
            st.polish(widget)
        widget.update()
    except Exception:
        pass
    return widget


def apply_transparent_surface(widget, object_name: str = None):
    """中间层表面透明，避免全局 ``QWidget { background: #eef2f7/#0b1124 }``
    在主内容白卡/深面板里露出「脏底」。

    必须用 ``#objectName`` 选择器；禁止无选择器 ``background``（会级联到
    子控件，冲掉路径框/进度条等）。

    用法::

        apply_transparent_surface(self, "DirLinkPanel")
        apply_transparent_surface(left_wrap, "TzLeftWrap")
        apply_transparent_surface(scroll, "MyScroll")  # QScrollArea 也可
    """
    if object_name:
        try:
            widget.setObjectName(object_name)
        except Exception:
            pass
    name = ""
    try:
        name = widget.objectName() or ""
    except Exception:
        name = ""
    if not name:
        name = f"TransSurf_{id(widget) & 0xFFFFFF:x}"
        try:
            widget.setObjectName(name)
        except Exception:
            pass
    try:
        widget.setAttribute(Qt.WA_StyledBackground, True)
    except Exception:
        pass
    try:
        if isinstance(widget, QScrollArea):
            widget.setStyleSheet(
                f"QScrollArea#{name}{{background:transparent;border:none;}}"
                f"QScrollArea#{name} > QWidget > QWidget{{background:transparent;}}"
            )
            try:
                vp = widget.viewport()
                vp.setAutoFillBackground(False)
                vp.setStyleSheet("background:transparent;")
            except Exception:
                pass
        else:
            widget.setStyleSheet(
                f"#{name}{{background:transparent;border:none;}}"
            )
    except Exception:
        pass
    return widget


def apply_live_button(btn: QPushButton) -> QPushButton:
    """把 QPushButton 打成全局「活按钮」：高度固定，宽度由布局 stretch 决定。

    调用方请用 row.addWidget(btn, stretch≥1) 放入行尾/需要撑满的位置。
    返回同一按钮，便于链式写法：apply_live_button(QPushButton("立即计算"))
    """
    btn.setProperty("kind", "live")
    try:
        btn.setStyleSheet("")  # 清内联，走 QSS kind=live
    except Exception:
        pass
    try:
        # 横向可伸可缩，纵向固定 —— 宽度跟「当前位置」走
        btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    except Exception:
        pass
    try:
        btn.setMinimumWidth(72)
        # 不要 setMaximumWidth(16777215)：部分 Qt 会告警
        # “The largest allowed size is (16777215,16777215)”
        btn.setFixedHeight(LIVE_BUTTON_H)
    except Exception:
        pass
    try:
        btn.setCursor(Qt.PointingHandCursor)
    except Exception:
        pass
    try:
        btn.setFlat(False)
    except Exception:
        pass
    st = btn.style()
    if st is not None:
        st.unpolish(btn)
        st.polish(btn)
    btn.update()
    return btn


# ═══════════════════════════════════════════════════════════════════════════
# 2. 全局卡片工具箱（原 styles/style_common.py）
# ═══════════════════════════════════════════════════════════════════════════
# 【不要删除本段】虽然 TEXT_STYLE 等常量是空字符串，但它们被多个页面 import：
#   pages/page_fast_save.py / dir_link_panel.py / page_screenshot.py 等
#
# 空字符串是有意义的：setStyleSheet("") 会清掉控件级样式，
# 让 assets/app.qss（或 app_light.qss）的全局规则接管 —— 这正是主题化想要的。
# 想彻底移除，得先把那 60 多处 setStyleSheet(TEXT_STYLE) 一起删掉。

TEXT_STYLE = ""
BUTTON_STYLE = ""
BUTTON_PRIMARY_STYLE = ""
LINEEDIT_STYLE = ""


# ── 卡片内嵌标题 + 网格对齐（v9.9 界面美容） ──
# 背景：QGroupBox 的原生标题默认画在“外边框线 / 外边距”上，
# 视觉上会把卡片的外层圆角矩形“咬开一个缺口”。
# v9.9   把标题挪到卡片内部顶端（QLabel），圆角矩形保持完整。
# v9.9.1 修复标题颜色被 QSS 级联覆盖导致的颜色/字号不统一。
# v9.9.2 修复更深层的问题：
#   1) 即便标题文字关掉了（setTitle("")），QGroupBox 原生仍会按“是否曾经
#      设置过标题”等隐藏状态，在不同卡片上保留【不完全相同】的预留高度——
#      这是标题上方留白始终对不齐（相差几像素）的根本原因，且这个差值
#      来自 QGroupBox 自身样式引擎的 subControlRect 计算，不可控、无法
#      单纯靠改 QSS 的 margin/padding 消除。
#      解决办法：不再用 QGroupBox 装标题，改用无原生装饰的 QFrame 作卡片
#      容器，边框/圆角/背景全部由我们自己显式画，标题、间距、行高全部由
#      布局代码精确摆放，不存在任何“框架自己偷偷留白”的隐藏变量。这也是
#      macOS/iOS 原生应用常用的做法：系统控件默认装饰不可控时，直接用无
#      装饰容器 + 手工布局取代，保证像素级可预测。
#   2) QLabel 在 Qt 里其实是 QFrame 的子类——给卡片写 `QFrame{...}` 这种
#      裸类型选择器会"连坐"到卡片内部所有 QLabel 身上，这才是"每一行都
#      莫名其妙出现一个边框方块"的真正根因。卡片外观样式必须用 ID 选择器
#      精确限定在卡片自身，不能向下传染给子控件。
#   3) 环境信息/资源监控两栏要逐行对齐，靠 CSS line-height 和"控件默认
#      高度"去凑是凑不齐的（字体行高与控件高度是两套不同的度量）。这里
#      统一改成"固定高度网格行"（make_grid_row）：不管行内放的是文字还是
#      进度条，都装进同样高度的容器里，逐行累加的位置就是完全确定的。

# ═══════════════════════════════════════════════════════════════════════════
# 功能区圆角矩形「标准卡」
# ───────────────────────────────────────────────────────────────────────────
# 基准：系统总览页「环境信息 / 资源监控 / 操作与安装教程」三块区域。
# 统一管理入口（改这里即可全站生效）：
#   · CARD_RADIUS / CARD_BORDER_PX / _CARD_THEME
#   · make_card() / restyle_card_frame() / apply_func_card()
#   · build_func_card_qss()  → 由 ui_main._apply_qss 追加注入应用级样式
# 圆角：14 → 12 → 10（两次各减 2px）。
# ═══════════════════════════════════════════════════════════════════════════

# 配色（亮/暗）；标题色用于 install_card_title
_CARD_THEME = {
    "dark": dict(
        bg="rgba(255,255,255,0.055)", border="rgba(255,255,255,0.13)",
        title="#f7f8fb", primary="#eff1f6", secondary="#bcc3d0",
    ),
    "light": dict(
        bg=LIGHT["panel"], border=LIGHT["border"],
        title=LIGHT["text_mut"], primary=LIGHT["text"], secondary=LIGHT["text_mut"],
    ),
}

CARD_RADIUS = 13             # 功能区标准圆角（px）
CARD_BORDER_PX = 1           # 描边宽度
CARD_ACTIVE_BG_TINT = 0.40   # 激活态背景向 sel_bg 提亮比例（暗色主题）
CARD_ACTIVE_BG_TINT_LIGHT = 0.55  # 激活态背景向 sel_bg 提亮比例（亮色主题）
CARD_TITLE_FONT_SIZE = 14    # 标题字号（px）
CARD_TITLE_FONT_WEIGHT = 600 # 标题字重

# 内边距几何（与总览卡一致）
CARD_SECTION_HEADER_H = 30  # 独立分区标题行高，普通卡片标题仍按内容排版
CARD_TOP_GAP = 12
CARD_LEFT_GAP = 12
CARD_RIGHT_GAP = 12
CARD_BOTTOM_GAP = 12
# 以区域录屏为基准，页面主分区间距包含分隔线，不影响卡片内部控件。
PAGE_COLUMN_GAP = 10
PAGE_ROW_GAP = 10


def add_page_divider(layout, divider, gap):
    """在零间距的横排或竖排布局中居中放置固定尺寸的分隔线。"""
    from PyQt5.QtWidgets import QHBoxLayout
    width = divider.width() if isinstance(layout, QHBoxLayout) else divider.height()
    space = max(0, gap - width)
    layout.addSpacing(space // 2)
    layout.addWidget(divider)
    layout.addSpacing(space - space // 2)


CARD_TITLE_BODY_GAP = 6   # 标题与正文间距


def _card_colors() -> dict:
    """取当前主题下功能区标准卡配色。"""
    return _CARD_THEME["dark" if theme.is_dark else "light"]


def content_primary_color() -> str:
    """主要文字颜色（如"资源监控"数值/标签），随主题变化。"""
    return _card_colors()["primary"]


def content_secondary_color() -> str:
    """次要文字颜色（如"环境信息"正文，与标题同色），随主题变化。"""
    return _card_colors()["secondary"]


_CARD_FRAME_QSS_TEMPLATE = """
QFrame#{name} {{
    background: {bg};
    border: {bw}px solid {border};
    border-radius: {radius}px;
}}
"""

# 无外框卡：融入已有容器（如视频下载 Tab pane），避免双重描边
_CARD_FRAME_BORDERLESS_QSS_TEMPLATE = """
QFrame#{name} {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
"""


def _is_borderless_card(widget) -> bool:
    """读取 make_card(borderless=True) 打在控件上的标记。"""
    try:
        return str(widget.property("borderless") or "") in ("1", "true", "True")
    except Exception:
        return False


def make_card(object_name: str, borderless: bool = False) -> QFrame:
    """创建功能区标准卡（QFrame）。

    外观由 restyle_card_frame 按 _CARD_THEME + CARD_RADIUS 内联绘制；
    与系统总览三块卡同规格。object_name 必填且全页唯一（作 QSS id）。

    borderless=True：无描边/无圆角/透明底，用于嵌在已有外框内的分区
    （如抖音/YouTube 页「解析与下载」卡融入 Tab 内容区）。
    标记会写到 property，主题切换 / install_card_title 重刷时仍保持无外框。
    """
    frame = QFrame()
    frame.setObjectName(object_name)
    frame.setAttribute(Qt.WA_StyledBackground, True)
    frame.setProperty("borderless", "1" if borderless else "0")
    apply_func_card(frame)
    restyle_card_frame(frame)
    return frame


def _blend_hex(src: str, toward: str, frac: float) -> str:
    """把色值 src 向 toward 混入 frac 比例，用于卡片激活态提亮。"""
    try:
        a = QColor(src)
        b = QColor(toward)
    except Exception:
        return src
    t = max(0.0, min(1.0, frac))
    r = int(round(a.red() + (b.red() - a.red()) * t))
    g = int(round(a.green() + (b.green() - a.green()) * t))
    bl = int(round(a.blue() + (b.blue() - a.blue()) * t))
    try:
        return QColor(r, g, bl).name()
    except Exception:
        return src


def restyle_card_frame(frame: QFrame) -> None:
    """按当前主题重刷 make_card 帧外观；主题切换时调用。

    frame 上若打了 property cardActive="1"（如图片处理页的当前激活操作卡），
    则背景向选中色轻微提亮。注意：这里**绝不改描边宽度**——QSS 边框会
    计入 frameWidth、改变 sizeHint，激活卡一粗一细会带动整列卡片重排抖动；
    加粗描边的"激活环"应由页面用不占布局的叠加子控件绘制。
    """
    name = frame.objectName() or "FuncCardAnon"
    if not frame.objectName():
        frame.setObjectName(name)
    if _is_borderless_card(frame):
        css = _CARD_FRAME_BORDERLESS_QSS_TEMPLATE.format(name=name)
        if frame.styleSheet() != css:
            frame.setStyleSheet(css)
        return
    c = _card_colors()
    is_dark = theme.is_dark
    is_active = str(frame.property("cardActive") or "").strip() == "1"
    if is_active:
        sel_bg = (DARK if is_dark else LIGHT)["sel_bg"]
        frac = CARD_ACTIVE_BG_TINT_LIGHT if not is_dark else CARD_ACTIVE_BG_TINT
        bg = _blend_hex("#343942" if is_dark else c["bg"], sel_bg, frac)
    else:
        bg = c["bg"]
    css = _CARD_FRAME_QSS_TEMPLATE.format(
        name=name, bg=bg, border=c["border"], bw=sp(CARD_BORDER_PX), radius=sp(CARD_RADIUS)
    )
    if frame.styleSheet() != css:
        frame.setStyleSheet(css)


def apply_func_card(widget) -> None:
    """把任意 QGroupBox / QFrame 标记为功能区标准卡（供 QSS 统一命中）。"""
    try:
        if widget.property("funcCard") == "1":
            return
        widget.setProperty("funcCard", "1")
        widget.setAttribute(Qt.WA_StyledBackground, True)
        # 触发 property 选择器重新匹配
        st = widget.style()
        if st is not None:
            st.unpolish(widget)
            st.polish(widget)
        widget.update()
    except Exception:
        _log.exception("标记功能区标准卡失败")


def restyle_func_area(widget) -> None:
    """按功能区标准卡规格，内联刷写 QFrame / QGroupBox 外观。

    与 make_card / 系统总览三块卡同底色、同描边、同圆角（CARD_RADIUS）。
    优先走内联样式，避免被其它 QSS 规则冲掉；主题切换时由主窗口批量调用。
    borderless 卡（make_card(..., borderless=True)）：保持无描边/透明底。
    """
    if _is_borderless_card(widget):
        apply_func_card(widget)
        if isinstance(widget, QFrame):
            restyle_card_frame(widget)
        else:
            name = widget.objectName() or f"FuncArea_{id(widget) & 0xFFFFFF:x}"
            if not widget.objectName():
                widget.setObjectName(name)
            widget.setStyleSheet(
                f"#{name}{{background:transparent;border:none;border-radius:0px;}}"
            )
        return
    apply_func_card(widget)
    name = widget.objectName()
    if not name:
        name = f"FuncArea_{id(widget) & 0xFFFFFF:x}"
        widget.setObjectName(name)
    c = _card_colors()
    r, bw = sp(CARD_RADIUS), sp(CARD_BORDER_PX)
    bg, border = c["bg"], c["border"]
    pad_top = sp(4)

    if isinstance(widget, QGroupBox):
        # 原生标题已由 install_card_title 清空；::title 收成 0，避免边框缺口
        widget.setStyleSheet(
            f"QGroupBox#{name}{{"
            f"background:{bg};border:{bw}px solid {border};"
            f"border-radius:{r}px;margin-top:0px;padding-top:{pad_top}px;}}"
            f"QGroupBox#{name}::title{{"
            f"subcontrol-origin:margin;left:0;top:0;padding:0;"
            f"height:0px;width:0px;color:transparent;border:none;}}"
        )
    elif isinstance(widget, QFrame):
        restyle_card_frame(widget)
    else:
        widget.setStyleSheet(
            f"#{name}{{background:{bg};border:{bw}px solid {border};"
            f"border-radius:{r}px;}}"
        )


def restyle_all_func_cards(root: QWidget) -> None:
    """遍历 root 子树，重刷所有 funcCard=1 的功能区（主题切换时调用）。"""
    if root is None:
        return
    try:
        if str(root.property("funcCard")) == "1":
            restyle_func_area(root)
    except Exception:
        _log.exception("重刷根功能区卡片失败")
    for w in root.findChildren(QWidget):
        try:
            if str(w.property("funcCard")) == "1":
                restyle_func_area(w)
        except Exception:
            _log.exception(
                "重刷功能区卡片失败 name=%s",
                getattr(w, "objectName", lambda: "")() or type(w).__name__,
            )


def build_func_card_qss(is_dark: bool = None) -> str:
    """生成功能区标准卡的应用级 QSS 片段（亮/暗各一套）。

    挂到 ui_main._apply_qss 末尾，覆盖 app*.qss 里旧的分散圆角规则，
    保证全站功能区与系统总览三块卡同圆角、同描边、同底色。
    """
    if is_dark is None:
        is_dark = theme.is_dark
    c = _CARD_THEME["dark" if is_dark else "light"]
    # 设计稿像素；整段 QSS 还会经 scale_stylesheet 再乘一次倍数，这里保持未缩放
    r = CARD_RADIUS
    bw = CARD_BORDER_PX
    return f"""
/* ════ 功能区标准卡 · style_all.build_func_card_qss · radius={r}px border={bw}px ════ */
QFrame[funcCard="1"] {{
    background: {c["bg"]};
    border: {bw}px solid {c["border"]};
    border-radius: {r}px;
}}
/* 无圆角外框（Tab 内用分隔线分区） */
QFrame#PanelCard {{
    background: transparent;
    border: none;
    border-radius: 0;
}}
QGroupBox[titleVariant="accent"] {{
    background: {c["bg"]};
    border: {bw}px solid {c["border"]};
    border-radius: {r}px;
}}
QGroupBox[titleVariant="accent"]::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 14px;
    padding: 4px 6px;
    background: {c["bg"]};
    color: {c["title"]};
    font-size: {CARD_TITLE_FONT_SIZE}px;
    font-weight: {CARD_TITLE_FONT_WEIGHT};
}}
""" + build_std_button_qss(is_dark)   # 标准按钮 kind=std 随全站 QSS 一起挂载


def _title_qss(color: str) -> str:
    return (
        "QLabel{{background:transparent; color:{color}; "
        "font-size:{size}px; font-weight:{weight};}}"
    ).format(
        color=color,
        size=sp(CARD_TITLE_FONT_SIZE),
        weight=CARD_TITLE_FONT_WEIGHT,
    )


def install_card_title(box, layout: QBoxLayout, title: str, gap: int = None) -> QLabel:
    """把卡片标题放到 layout 内部顶端，并标记为功能区标准卡。

    标题与正文间距统一由全局 CARD_TITLE_BODY_GAP 控制（默认 6px），
    实现方式：标题包在 head 容器里，底部 margin = gap。
    这样即使 layout.setSpacing(n) > 0，也不会和 insertSpacing 再叠一层空隙。

    同时兼容两种容器：
      - QGroupBox（旧写法，会调用 setTitle("") 关闭原生标题）
      - QFrame / 其它普通容器（新写法，没有原生标题可关，直接跳过）

    参数：
        box   —— 目标容器（QGroupBox 或 QFrame）
        layout—— 该容器自己的顶层布局（QVBoxLayout / QHBoxLayout 均可）
        title —— 标题文字
        gap   —— 标题与正文间距；None 则用 CARD_TITLE_BODY_GAP（推荐不传，走全局）
    返回：
        新建的标题 QLabel（role="card-title"，主题切换时 restyle_card_title）
    """
    if gap is None:
        gap = CARD_TITLE_BODY_GAP
    gap = max(0, int(gap))

    # 凡走 install_card_title 的区域一律视为功能区标准卡（内联刷外观）
    if hasattr(box, "setTitle"):
        box.setTitle("")                     # QGroupBox：关闭原生标题，避免其画在边框线上打断圆角矩形
    restyle_func_area(box)

    lbl = QLabel(title)
    lbl.setProperty("role", "card-title")
    restyle_card_title(lbl)
    lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    # 标题头：底部空隙由全局 CARD_TITLE_BODY_GAP 控制。
    # layout.setSpacing(S) 会在 head 与下一控件之间再加 S，故底部 margin 取
    # max(0, gap - S)，使「标题文字 → 正文」总距约等于 gap，全站统一可调。
    lay_sp = max(0, int(layout.spacing()))
    bottom = max(0, gap - lay_sp)

    head = QWidget()
    head.setObjectName("CardTitleHead")
    head.setAttribute(Qt.WA_StyledBackground, True)
    head.setStyleSheet("background: transparent; border: none;")
    head.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    head_l = QVBoxLayout(head)
    head_l.setContentsMargins(0, 0, 0, bottom)
    head_l.setSpacing(0)
    head_l.addWidget(lbl)

    layout.insertWidget(0, head)
    return lbl


def restyle_card_title(label: QLabel) -> None:
    """按当前主题重新刷标题颜色；主题切换时调用一次即可。"""
    label.setStyleSheet(_title_qss(_card_colors()["title"]))


def make_grid_row(row_height: int, spacing: int = 8) -> tuple:
    """创建一个【固定高度】的横向行容器，用于让不同卡片的多行内容
    严格按同一网格对齐（类似排版里的“基线网格”）。
    不管行内放的是文字 QLabel 还是 QProgressBar，只要都装进这个固定
    高度的容器里，逐行累加下来的纵向位置就是完全确定、可预测的，
    不会因为字体行高、控件默认高度等“隐藏变量”产生累积误差。

    返回 (row_widget, row_layout)，调用方把内容加到 row_layout 里，
    再把 row_widget 加到卡片的外层 QVBoxLayout 上。
    """
    row_widget = QWidget()
    row_widget.setFixedHeight(row_height)
    # 显式透明背景：全局有一条 QWidget { background: ... } 规则，
    # 会给所有"裸" QWidget 刷上不透明底色；这里必须显式覆盖，否则每一行
    # 会变成一个视觉上的"色块"，而不是融入卡片背景。
    # 必须带 #id：无选择器的 background 会级联到子控件（如进度条），冲掉轨道底色。
    row_widget.setObjectName("GridRow")
    row_widget.setStyleSheet("#GridRow{background:transparent;}")
    row_widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    row_layout = QHBoxLayout(row_widget)
    row_layout.setContentsMargins(0, 0, 0, 0)
    row_layout.setSpacing(spacing)
    return row_widget, row_layout


# ═══════════════════════════════════════════════════════════════════════════
# 4. 抖音下载页专属（原 styles/style_douyin.py）
# ═══════════════════════════════════════════════════════════════════════════
# 抖音下载页（pages/page_douyin.py）专属样式。
# 该页主色调为橙色（brand），与全局蓝色体系有意区分 —— 橙色是语义/品牌色，
# 两套主题通用，不参与切换；底色、边框、文字则跟随主题。
#
# 【使用方式】必须包 fmt()：
#     from styles.style_all import fmt, PAGE_QSS
#     self.setStyleSheet(fmt(PAGE_QSS))

# 页面根组件样式（setStyleSheet 到 PageDouyin 自身）
PAGE_QSS = """
    QWidget {{ color: {text}; }}
    QLineEdit {{
        background: {input_bg}; color: {text};
        border: 1px solid {border_2}; border-radius: 4px;
        padding: 4px 8px; font-family: Consolas;
    }}
    QLineEdit:focus {{ border-color: {brand}; }}
    QLineEdit[readOnly="true"] {{
        background: {input_bg_ro}; color: {text_mut};
        border-color: {border_soft};
    }}
    QPushButton#BtnParse, QPushButton#BtnDownload {{
        background: {brand}; color: #ffffff;
        border: none; border-radius: 4px;
        padding: 6px 18px; font-weight: bold; font-size: 13px;
    }}
    QPushButton#BtnParse:hover, QPushButton#BtnDownload:hover {{
        background: #ea580c;
    }}
    QPushButton#BtnParse:disabled, QPushButton#BtnDownload:disabled {{
        background: {accent_dis}; color: {text_dim};
    }}
    QPushButton#BtnSmall {{
        background: {panel}; color: {text_mut};
        border: 1px solid {border_2}; border-radius: 4px;
        padding: 4px 10px; font-size: 12px;
    }}
    QPushButton#BtnSmall:hover {{ background: {panel_3}; color: {text_strong}; }}
    QPushButton#BtnCancel {{
        background: transparent; color: {err};
        border: 1px solid {err}; border-radius: 4px;
        padding: 4px 10px; font-size: 12px;
    }}
    QTextEdit {{
        background: {input_bg}; color: {text};
        border: none; font-family: Consolas; font-size: 11px;
    }}
    QProgressBar {{
        background: {panel}; border: 1px solid {border_3};
        border-radius: 4px; height: 22px;
        color: {text}; font-size: 12px; font-weight: bold;
        text-align: center;
    }}
    QProgressBar::chunk {{ background: {brand}; border-radius: 3px; }}
    QScrollArea {{ border: none; background: transparent; }}
    QLabel#SecTitle {{ color: {text_mut}; font-size: 12px; }}
    QLabel#StatusLbl {{ font-size: 12px; }}
"""

# GroupBox 卡片样式（下载设置与链接区共用）
GB_STYLE = """
    QGroupBox {{
        color: {text_dim};
        font-size: 11px;
        border: 1px solid {border_3};
        border-radius: 6px;
        margin-top: 8px;
        padding: 6px 8px 6px 8px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        subcontrol-position: top left;
        left: 10px;
        top: 0px;
        padding: 0 4px;
        background: {panel_2};
    }}
"""

# 媒体选择区分隔线
DIVIDER_QSS = "QFrame{{background:{border_3}; max-height:1px; min-height:1px;}}"


# ═══════════════════════════════════════════════════════════════════════════
# 5. 共用 Tab 子页底色（视频下载 Tab 完整样式见 VIDEO_TAB_QSS）
# ═══════════════════════════════════════════════════════════════════════════
#
# 【使用方式】模板常量须包 fmt()：
#       from styles.style_all import fmt, TAB_QSS
#       self.tabs.setStyleSheet(fmt(TAB_QSS))
#
# 【模板语法】字面花括号必须写成 {{ }}，否则 str.format 会报错。

def centered_baseline(metrics, rect, text):
    """按可见字形对齐中心，避免字体上下留白不对称。"""
    ink = metrics.tightBoundingRect(text)
    return rect.y() + (rect.height() - ink.height()) // 2 - ink.top()


def _paint_segment(painter, rect, text, icon, size, color, gap=8):
    painter.save()
    painter.setClipRect(rect, Qt.IntersectClip)
    painter.setPen(QColor(color))
    fm = painter.fontMetrics()
    span = 0 if icon.isNull() else size.width() + gap
    x = rect.x() + (rect.width() - fm.horizontalAdvance(text) - span) // 2
    if span:
        y = rect.y() + (rect.height() - size.height()) // 2
        icon.paint(painter, QRect(x, y, size.width(), size.height()), Qt.AlignCenter)
    painter.drawText(x + span, centered_baseline(fm, rect, text), text)
    painter.restore()


class SegmentButton(QPushButton):
    """分段按钮由 Qt 绘制各状态背景，文字与图标始终共用同一组坐标。"""
    def paintEvent(self, event):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        painter = QPainter(self)
        self.style().drawControl(QStyle.CE_PushButtonBevel, opt, painter, self)
        if self.isCheckable():
            color = tk("text_strong" if self.isChecked() or self.underMouse() else "text_mut")
        else:
            color = opt.palette.buttonText().color()
        _paint_segment(painter, self.rect(), opt.text, opt.icon, opt.iconSize, color,
                       gap=8 if self.isCheckable() else 4)
        painter.end()


class CenteredTabBar(QTabBar):
    """分段导航。切换时仅更新颜色，图标与字形共用按钮中心。"""
    selected_color = None
    selected_token = "text_strong"


    def paintEvent(self, event):
        painter = QPainter(self)
        for index in range(self.count()):
            rect = self.tabRect(index)
            if not rect.intersects(event.rect()):
                continue
            option = QStyleOptionTab()
            self.initStyleOption(option, index)
            self.style().drawControl(QStyle.CE_TabBarTabShape, option, painter, self)
            active = index == self.currentIndex()
            color = (self.selected_color or tk(self.selected_token)) if active else tk("text_mut")
            _paint_segment(painter, rect, self.tabText(index), self.tabIcon(index),
                           self.iconSize(), color)
        painter.end()


class TabCorner(QWidget):
    """右侧操作区与分段按钮等高，内容由布局垂直居中。"""

    def sizeHint(self):
        size = super().sizeHint()
        host = self.parentWidget()
        if hasattr(host, "tabBar"):
            size.setHeight(max(size.height(), host.tabBar().sizeHint().height()))
        return size


def button_tab_qss() -> str:
    """下载助手式单行分段按钮。正文与页签分离，保留 QTabWidget 原有交互。"""
    return f"""
    QTabWidget#VideoTabWidget::pane {{
        border:none; background:transparent; padding:{PAGE_ROW_GAP}px 0 0 0;
    }}
    QTabWidget#VideoTabWidget > QTabBar {{
        background:rgba(145,150,165,40); border:none; border-radius:16px;
        qproperty-drawBase:0;
    }}
    QTabWidget#VideoTabWidget > QTabBar::tab {{
        background:transparent; color:{tk('text_mut')}; border:none;
        border-radius:15px; margin:2px; padding:5px 18px; min-width:44px; font-weight:500;
    }}
    QTabWidget#VideoTabWidget > QTabBar::tab:hover:!selected {{
        background:rgba(151,163,184,70); color:{tk('text')};
    }}
    QTabWidget#VideoTabWidget > QTabBar::tab:selected {{
        background:rgba(151,163,184,95); color:{tk('text_strong')};
    }}
    """


TAB_QSS = """
/* ── 子页本体：必须与 pane 同色，禁止透明（透明会透出窗外灰底） ── */
QWidget#TabDouyin,
QWidget#TabYoutube,
QWidget#TabBilibili {{
    background: {panel_2};
    border: none;
}}
"""

# 视频下载页 Tab：经典「文件夹页卡」衔接（来自家中 style_all 调整版）
# 与 TAB_QSS 拼接使用：fmt(TAB_QSS + VIDEO_TAB_QSS)
#
# 视觉约定：
#   · pane 顶边 = Tab 下方分隔线；左右顶端带圆角（右端恒圆）
#   · 选中第一张时左上角不圆（由页卡左边承接），属性 firstSelected 由 page_video 切换
#   · 未选中页卡略上抬，露出其下方的分隔线
#   · 选中页卡下压 1px，底边色=面板色，压住分隔线 → 与正文连通
VIDEO_TAB_QSS = """
/* ── 视频下载 · 内容容器 ─────────────────────────────────────── */
QTabWidget#VideoTabWidget::pane {{
    border: 1px solid {border_3};
    border-top: 1px solid {border_3};
    /* 默认：顶边左右都圆（第一张未选中时，线从左圆角起） */
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    border-bottom-left-radius: 10px;
    border-bottom-right-radius: 10px;
    background: {panel_2};
    /* 与 TabBar 重叠 1px，便于选中卡压住顶边线 */
    top: -1px;
    margin-top: 0px;
    padding: 10px;
}}
/* 选中「抖音」等第一张：左上角直角，页卡左边与 pane 左边连成一体 */
QTabWidget#VideoTabWidget[firstSelected="true"]::pane {{
    border-top-left-radius: 0px;
}}
QTabWidget#VideoTabWidget[firstSelected="false"]::pane {{
    border-top-left-radius: 10px;
}}
QTabWidget#VideoTabWidget > QTabBar {{
    background: transparent;
    qproperty-drawBase: 0;
}}
/* 未选中：淡化 + 上抬，下方露出 pane 顶边分隔线 */
QTabWidget#VideoTabWidget > QTabBar::tab {{
    background: transparent;
    color: {text_faint};
    /* 左右只留页签边距；图标/标题/数字由 TightPreDlTabBar 按各标题字宽自绘 */
    padding: 7px 12px 7px 12px;
    margin-right: 6px;
    margin-top: 3px;
    margin-bottom: 0px;
    min-width: 0px;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    border: 1px solid transparent;
    border-bottom: none;
    font-size: 14px;
    /* 各态同一字重：选中加粗会把未选中页签量窄，末字被裁 */
    font-weight: 600;
}}
/* 选中：实底 + 强调顶线，下压盖住分隔线，与正文同色连通 */
QTabWidget#VideoTabWidget > QTabBar::tab:selected {{
    background: {panel_2};
    color: {text_strong};
    border: 1px solid {border_3};
    border-top: 2px solid {accent};
    border-bottom-color: {panel_2};
    margin-top: 0px;
    margin-bottom: -1px;
    font-weight: 600;
    padding-top: 6px;
    padding-bottom: 8px;
}}
/* 第一张且选中：左边与 pane 外框对齐（左上圆角在页卡上） */
QTabWidget#VideoTabWidget[firstSelected="true"] > QTabBar::tab:selected {{
    border-top-left-radius: 10px;
    margin-left: 0px;
}}
QTabWidget#VideoTabWidget > QTabBar::tab:hover:!selected {{
    background: {hover_veil};
    color: {text_dim};
    border: 1px solid {border_soft};
    border-bottom: none;
}}
/* 抖音 / YouTube 子页本体：与 pane 同色 */
QWidget#TabDouyin,
QWidget#TabYoutube {{
    background: {panel_2};
    border: none;
}}
"""

