# ui_main.py — 主窗口：侧栏导航、主题、用户偏好、页面堆栈
from utils import hotkey_map as hkmap
import ctypes
import os
import re
import sys
import time
from collections import deque
from html import escape

from PyQt5.QtCore import (
    Qt, QUrl, QSize, QTimer, QRect, QRectF, QPoint, QPointF, QPropertyAnimation, QEasingCurve,
    pyqtProperty, QEvent, QObject, QMimeData, pyqtSignal,
)
from PyQt5.QtGui import (
    QIcon, QCursor, QDesktopServices, QFont, QFontMetrics, QColor, QPainter,
    QPen, QBrush, QLinearGradient, QRadialGradient, QPolygonF, QRegion,
    QStandardItem, QStandardItemModel,
)
from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QStackedWidget, QSizePolicy, QLabel, QFrame, QAbstractButton,
    QScrollArea, QTabBar, QStyle, QStyleOptionTab, QStyleOptionButton, QGraphicsOpacityEffect,
    QAbstractItemView,
)

from styles.style_all import (
    theme, tk, sp, centered_baseline, _paint_segment, CenteredTabBar, button_tab_qss, build_func_card_qss, restyle_all_func_cards,
    apply_theme_palette, build_combo_qss, VERTICAL_SCROLLBAR_QSS,
    polish_combo_widgets,
    format_ui_scale, UI_SCALE_OPTIONS,
    message_box_info, message_box_warn, message_box_critical,
)
from styles.side_nav_icons import (
    paint_side_nav_icon, side_nav_icon_size, qt_ui_scale,
    paint_header_clock_icon, paint_header_bubble_icon, paint_header_rename_icon,
)
from utils.user_prefs import (
    load_user_prefs, save_user_prefs, prefs_writer, default_prefs, DEFAULT_SIDE_SECTIONS as _SIDE_SECTIONS,
    fill_missing_side_keys,
)
from utils.logger import get_logger
from utils.clock_idle import ClockIdleController
from utils.selection_capture import F7SelectionHotkey, SelectionCapture, clip_seq

log = get_logger(__name__)
_HISTORY_COPY_MIME = "application/x-desktop-assistant-history-copy"
# 粘贴助手第一行复制记录：只留这么条，多出来从最旧的删
_PASTE_CLIP_HISTORY_MAX = 100

# ── 页面集合：当前主程序包含的全部页面 ───────────────────────────────────
# 像素画板、游戏助手、游戏大脑已拆到 D:\Back\v9.19\other，接线见各目录「从主程序拆出的接线.py」。
# 小会议已拆到 D:\Back\v9.20\小会议，接线见该目录「从主程序拆出的接线.txt」。
_PAGES_MAIN = {
    "overview", "fast", "download",
    "boot", "marks", "paste", "img_proc", "media", "video_proc", "voice", "auk", "text_edit", "google_translate", "custom_keys", "quick_input", "prompt", "points", "sub_usage", "shot", "region_rec",
    "ratio", "tz_fx", "yun",
    "about",
}

# 主窗口最小尺寸，不限制最大尺寸
_WIN_MIN_W = 920
_WIN_MIN_H = 776
# 侧栏宽：原 200 → 196 → 190 → 166（左右边界各减 12）
_SIDE_W = 202
# 侧栏滚轮：每次物理拨动移动的像素（菜单按钮高 30 + 上下 margin 4，一格 ≈ 一项）
# Windows 常把一格拆成 3 条 Wheel 事件（「滚动三行」），要靠短时合并
_NAV_WHEEL_STEP = 38
_NAV_WHEEL_COALESCE_S = 0.09

# ── 侧栏导航分区与默认顺序（支持拖拽排序，顺序保存到 userdata/user.txt）────
# 电子钟空闲跳转沿用原有策略，独立于侧栏显示分组。
_IDLE_SECTION_MAP = {
    "fast": "pinned", "download": "pinned",
    "shot": "pinned", "region_rec": "pinned",
    "boot": "assistant", "marks": "assistant", "paste": "assistant", "img_proc": "assistant", "media": "assistant", "points": "assistant", "sub_usage": "assistant",
    "prompt": "assistant", "yun": "assistant",
    "ratio": "assistant",
    "text_edit": "tool", "google_translate": "tool", "custom_keys": "assistant", "quick_input": "tool", "tz_fx": "tool",
}

# 导航 key → 按钮属性名（key 与按钮属性名并非一一对应）
_NAV_BTN_ATTR = {
    "fast": "btn_fast", "download": "btn_download",
    "boot": "btn_boot", "paste": "btn_paste", "img_proc": "btn_img_proc",
    "media": "btn_media",
    "text_edit": "btn_text_edit", "google_translate": "btn_google_translate", "custom_keys": "btn_custom_keys", "quick_input": "btn_quick_input",
    "prompt": "btn_prompt",
    "points": "btn_points", "sub_usage": "btn_sub_usage", "shot": "btn_shot", "region_rec": "btn_region_rec",
    "ratio": "btn_ratio", "tz_fx": "btn_tz_fx",
    "yun": "btn_yun",
}

# 页面在第一次用到时再导入。视频下载这条导入就要一秒多，不能放在窗口出现之前。
_PAGE_LOADERS = {
    "overview": ("pages.page_overview", "PageOverview", "page_overview"),
    "fast": ("pages.page_fast_save", "PageFastSave", "page_fast"),
    "boot": ("pages.page_boot", "PageBoot", "page_boot"),
    "marks": ("pages.page_marks", "PageMarks", "page_marks"),
    "paste": ("pages.page_paste", "PagePaste", "page_paste"),
    "img_proc": ("pages.page_image_proc", "PageImageProc", "page_img_proc"),
    "media": ("PyQt5.QtWidgets", "QTabWidget", "page_media"),
    "video_proc": ("pages.page_video_proc", "PageVideoProc", "page_video_proc"),
    "voice": ("pages.page_voice_input", "PageVoiceInput", "page_voice"),
    "auk": ("pages.page_auk", "PageAudioProcess", "page_auk"),
    "quick_input": ("pages.page_quick_input", "PageQuickInput", "page_quick_input"),
    "text_edit": ("pages.page_text_editor", "PageTextEditor", "page_text_editor"),
    "google_translate": ("pages.page_google_translate", "PageGoogleTranslate", "page_google_translate"),
    "custom_keys": ("pages.page_custom_keys", "PageCustomKeys", "page_custom_keys"),
    "prompt": ("pages.page_prompt_editor", "PagePromptEditor", "page_prompt"),
    "points": ("pages.page_points_calc", "PagePointsCalc", "page_points"),
    "sub_usage": ("pages.page_sub_usage", "PageSubUsage", "page_sub_usage"),
    "shot": ("pages.page_screenshot", "PageScreenshot", "page_shot"),
    "download": ("pages.page_download", "PageDownload", "page_download"),
    "ratio": ("pages.page_ratio_calc", "PageRatioCalc", "page_ratio"),
    "tz_fx": ("pages.page_timezone_fx", "PageTimezoneFx", "page_tz_fx"),
    "yun": ("pages.page_yun", "PageYun", "page_yun"),
    "region_rec": ("pages.page_region_record", "PageRegionRecord", "page_region_rec"),
    "clock": ("pages.page_clock", "PageClock", "page_clock"),
}

# 旧侧栏三项并进「下载助手」。ensure 时仍返回原来的子页，不单独进页面栈。
_DOWNLOAD_CHILD_ATTR = {
    "video": "page_video",
    "audio": "page_audio",
    "gallery": "page_gallery",
}


# 子分页记在 user.txt 的 ui.sub_pages。值是稳定键，不记会变的页签标题。
_MEDIA_TABS = {"video_proc": "视频处理", "auk": "音频处理", "voice": "语音录入"}

_SUB_PAGE_ALLOW = {
    "boot": ("local", "marks"),
    "media": tuple(_MEDIA_TABS),
    "download": ("video", "audio", "gallery"),
    "auk": ("auk", "cosvoice3"),
    "text_tool": ("edit", "check"),
    "points": ("image", "video"),
}


def merge_sub_pages(previous, live) -> dict:
    """已记住的子分页保留；当前打开的页面用现场页签盖掉。非法键丢掉。"""
    out = {}

    def _take(src):
        if not isinstance(src, dict):
            return
        for key, value in src.items():
            name = str(key or "").strip()
            chosen = str(value or "").strip()
            allowed = _SUB_PAGE_ALLOW.get(name)
            if allowed and chosen in allowed:
                out[name] = chosen

    _take(previous)
    _take(live)
    return out


def current_sub_page_key(tabs, key_fn) -> str:
    """当前子分页的稳定键。对不上就返回空。"""
    if tabs is None or not callable(key_fn):
        return ""
    widget = tabs.currentWidget()
    if widget is None:
        return ""
    try:
        return str(key_fn(widget) or "").strip()
    except Exception:
        return ""


def restore_sub_page(tabs, key_fn, saved: str) -> bool:
    """把页签切到 saved。已经在这一页、或键对不上，则不动。"""
    want = str(saved or "").strip()
    if not want or tabs is None or not callable(key_fn):
        return False
    for index in range(tabs.count()):
        widget = tabs.widget(index)
        try:
            got = str(key_fn(widget) or "").strip()
        except Exception:
            continue
        if got != want:
            continue
        if tabs.currentIndex() != index:
            tabs.setCurrentIndex(index)
        return True
    return False


def _fold_download_nav_keys(keys):
    """把已保存的 video / audio / gallery 收成一个 download，位置跟第一项。"""
    out = []
    seen = False
    for key in keys or []:
        if key in _DOWNLOAD_CHILD_ATTR or key == "download":
            if seen:
                continue
            out.append("download")
            seen = True
            continue
        out.append(key)
    return out
# 窗口显示后立刻补建，F4 / 粘贴热键 / 截图 / 区域录屏不用等用户点进去
_HOTKEY_PAGE_KEYS = ("fast", "paste", "shot", "region_rec", "custom_keys")
_IDLE_PREBUILD_PAGE_KEYS = ("quick_input", "prompt", "download")

# 分区默认标题可由 ui.section_names 覆盖。
_DEFAULT_SECTION_TITLES = {sec: title for sec, title, _ in _SIDE_SECTIONS if title}
_SIDE_SECTION_MAP = {key: sec for sec, _, keys in _SIDE_SECTIONS for key in keys}

# 分区名集合（用于校验 @hdr:xxx 槽位）
_SECTION_NAMES = {s for s, _t, _ks in _SIDE_SECTIONS}

# 侧栏锁定项：不可拖拽排序
# · overview / about 都在底栏，不进可排序列表
_SIDE_LOCKED_KEYS = frozenset({"overview", "about"})


def _hdr_key(sec: str) -> str:
    """分项名槽位的 key（与按钮 key 区分，以 @hdr: 开头）。"""
    return f"@hdr:{sec}"


def _is_hdr(item) -> bool:
    return isinstance(item, str) and item.startswith("@hdr:")


def resource_path(*paths):
    try:
        from utils.app_paths import resource_path as _rp
        return _rp(*paths)
    except Exception:
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(base, *paths)

ASSETS_DIR = resource_path("assets")


def _public_save_base(prefs=None) -> str:
    """本机可用的公共保存根；旧电脑路径不存在或属于其他用户时回落到本机下载目录。"""
    try:
        from utils.app_paths import public_save_base
        return public_save_base(prefs)
    except Exception:
        return os.path.expanduser("~/Downloads")


def _usable_or_derived_save_path(prefs: dict, current: str, subdir: str) -> str:
    """业务 save_path 若是外机/不存在，改挂到本机公共根下的子目录。"""
    cur = (current or "").strip()
    try:
        from utils.app_paths import is_usable_public_save_dir
        if cur and is_usable_public_save_dir(cur):
            return cur.replace("\\", "/")
    except Exception:
        if cur and os.path.isdir(cur):
            return cur.replace("\\", "/")
    from utils.app_paths import public_save_path
    section = {"ImageProc": "image_proc", "VoiceClone": "voice_clone", "RegionRecord": "region_record"}[subdir]
    return public_save_path(prefs, section)


class SideProgressLine(QWidget):
    """贴在导航按钮底边上的进度线（无文字）。

    - 解析中：整条灰色 1px（裁切逻辑对 SideProgressLine 放宽，不会误藏）
    - 下载中：灰底轨道 + 彩色进度覆盖（与页内进度条 chunk 同色）
    - 无任务：隐藏
    位置由主窗口叠在按钮底边，不占布局空隙。
    """

    H_BUSY = 1       # 解析中灰线（1px；靠下方裁切特例，不会被 height<2 误藏）
    H_PROGRESS = 1   # 下载进度（比原先细 1px）

    TRACK_COLOR = QColor("#64748b")  # 灰底轨道色

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.H_PROGRESS)
        self._pct = 0          # 0–100；<0 表示整条灰线（解析中）
        self._color = QColor("#94a3b8")
        self._was_busy = False
        self.setVisible(False)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def line_height(self) -> int:
        """当前应占高度：解析 1px / 下载 2px。"""
        return self.H_BUSY if self._pct < 0 else self.H_PROGRESS

    def set_progress(self, active: bool, pct: int = 0, color: str = ""):
        """active=False 时一律隐藏（任务结束 / 失败 / 跳过 / 取消）。

        旧逻辑在「解析 busy → idle」时故意保留灰底轨道，等下载接上；
        但解析失败、已下载过、取消等路径也会走 idle，导致侧栏线一直显示。
        下载开始会再次 active=True 重新画出进度，无需预留空轨道。
        """
        if not active:
            self._pct = 0
            self._was_busy = False
            self._color = QColor("#94a3b8")
            self.setFixedHeight(self.H_PROGRESS)
            self.setVisible(False)
            self.update()
            return
        try:
            self._pct = int(pct)
        except (TypeError, ValueError):
            self._pct = 0
        if color:
            try:
                self._color = QColor(color)
            except Exception:
                pass
        elif self._pct < 0:
            self._color = QColor("#94a3b8")
        if self._pct < 0:
            self._was_busy = True
            self.setFixedHeight(self.H_BUSY)
        else:
            self._was_busy = False
            self.setFixedHeight(self.H_PROGRESS)
        self.setVisible(True)
        self.raise_()
        self.update()

    def paintEvent(self, event):
        if not self.isVisible() or self.width() <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w = self.width()
        h = self.height()
        if self._pct < 0:
            p.fillRect(0, 0, w, h, self._color)
        else:
            p.fillRect(0, 0, w, h, self.TRACK_COLOR)
            if self._pct > 0:
                pct = max(0, min(100, self._pct))
                pw = max(2, int(w * pct / 100.0))
                pw = min(pw, w)
                p.fillRect(0, 0, pw, h, self._color)
        p.end()


class SideDropGuide(QWidget):
    """侧栏拖拽插入线：叠在两项缝上的虚线，不占布局。"""

    H = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SideDropGuide")
        self.setFixedHeight(self.H)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        try:
            theme.changed.connect(self.update)
        except Exception:
            pass

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            is_dark = True
        color = QColor("#ffffff") if is_dark else QColor("#334155")
        pen = QPen(color, 2, Qt.CustomDashLine)
        pen.setDashPattern([3, 3])
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        y = self.height() // 2
        p.drawLine(8, y, max(9, self.width() - 8), y)
        p.end()


class _SideNavDragHandler(QObject):
    """侧栏导航按钮拖拽排序。

    超过阈值后：原位按钮变半透明仍占位，跟手的是半透明副本；
    插入虚线叠在落点缝上（不挤布局）。松手后再换序落盘。
    """

    _DRAG_THRESHOLD = 6  # 像素

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self._drag = None  # {key, btn, press, active, last}

    def install(self, btn):
        btn.installEventFilter(self)

    @staticmethod
    def _set_flag(btn, dragging):
        try:
            btn.setProperty("dragging", dragging)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        except Exception:
            pass

    def eventFilter(self, obj, event):
        try:
            t = event.type()
            if t == QEvent.MouseButtonPress:
                if event.button() == Qt.LeftButton:
                    key = str(obj.property("navKey") or "")
                    # 锁定项（系统总览等）只响应点击，不进入拖拽
                    if key in _SIDE_LOCKED_KEYS:
                        self._drag = None
                        return False
                    self._drag = {
                        "key": key,
                        "btn": obj,
                        "press": event.globalPos(),
                        "active": False,
                        "last_idx": None,
                    }
                return False
            if t == QEvent.MouseMove:
                d = self._drag
                if d is None or d["btn"] is not obj:
                    return False
                if d.get("key") in _SIDE_LOCKED_KEYS:
                    return False
                if not d["active"]:
                    if (event.globalPos() - d["press"]).manhattanLength() < self._DRAG_THRESHOLD:
                        return False
                    d["active"] = True
                    self._set_flag(obj, True)
                    try:
                        obj.setCursor(Qt.ClosedHandCursor)
                    except Exception:
                        pass
                    self.mw._begin_side_nav_drag(d["key"], obj, event.globalPos())
                gpos = event.globalPos()
                self.mw._follow_side_nav_drag(gpos)
                idx = self.mw._drop_index(d["key"], gpos)
                d["last_idx"] = idx
                self.mw._place_side_drop_guide(d["key"], idx)
                return True
            if t == QEvent.MouseButtonRelease:
                d = self._drag
                if d is None or d["btn"] is not obj:
                    return False
                active = d["active"]
                key = d.get("key")
                idx = d.get("last_idx")
                self._drag = None
                if active:
                    # 拖拽结束：吞掉 release，避免误触按钮点击切页
                    self._set_flag(obj, False)
                    try:
                        obj.setDown(False)
                        obj.setCursor(Qt.PointingHandCursor)
                    except Exception:
                        pass
                    self.mw._end_side_nav_drag()
                    if key and idx is not None:
                        self.mw._reorder_side(key, idx)
                    self.mw._persist_side_order()
                    return True
                return False
            if t == QEvent.MouseButtonDblClick:
                return False
            if t == QEvent.Wheel:
                # 菜单按钮会吞掉滚轮；转到侧栏慢速滚动
                try:
                    return bool(self.mw._apply_nav_wheel(event))
                except Exception:
                    return False
        except Exception:
            pass
        return False


class SideToggleSwitch(QAbstractButton):
    """侧栏高品质滑动开关：圆角轨道 + 白滑块 + 短动画。

    开态颜色与对应菜单图标一致（速存绿 / 截图青蓝）。
    API 兼容原 SideLed：setChecked / isChecked / clicked / toggled。
    支持 setFrozen：批处理等进行中灰化锁定，保留开关真实状态、禁止点击。
    """

    # Visual state changes also occur while command signals are blocked.
    indicatorChanged = pyqtSignal(bool)
    W, H = 36, 20
    _FROZEN_TIP = "批处理进行中 · 剪贴板自动下载已暂停"

    def __init__(self, on_color="#22C55E", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._on_c0 = QColor(on_color)
        # 略深的渐变尾色
        self._on_c1 = QColor(on_color).darker(112)
        self._knob = 0.0  # 0=关 1=开
        self._frozen = False
        self._anim = QPropertyAnimation(self, b"knobPos", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def getKnobPos(self):
        return self._knob

    def setKnobPos(self, v):
        self._knob = max(0.0, min(1.0, float(v)))
        self.update()

    knobPos = pyqtProperty(float, fget=getKnobPos, fset=setKnobPos)

    def isFrozen(self) -> bool:
        return bool(getattr(self, "_frozen", False))

    def setFrozen(self, frozen: bool):
        """冻结：保留 isChecked 真实状态，灰化显示并拦截点击。"""
        frozen = bool(frozen)
        if bool(getattr(self, "_frozen", False)) == frozen:
            return
        self._frozen = frozen
        if frozen:
            self.setCursor(Qt.ForbiddenCursor)
            self.setToolTip(self._FROZEN_TIP)
        else:
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip("")
        self.update()

    def setChecked(self, checked: bool, *, animated=False):
        """默认直接同步，用户操作或录制状态变化时可播放动画。"""
        checked = bool(checked)
        self.blockSignals(True)
        super().setChecked(checked)
        self.blockSignals(False)
        self._anim.stop()
        target = 1.0 if checked else 0.0
        if animated:
            self._anim.setStartValue(self._knob)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._knob = target
        self.indicatorChanged.emit(checked)
        self.update()

    def mousePressEvent(self, e):
        if getattr(self, "_frozen", False):
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        # 冻结中：吞掉点击，不切换
        if getattr(self, "_frozen", False):
            e.accept()
            return
        # 用户点击：切换 + 滑动动画 + 发 clicked（主窗口连的是 clicked）
        if (
            e.button() == Qt.LeftButton
            and self.isEnabled()
            and self.isDown()
            and self.rect().contains(e.pos())
        ):
            self.setDown(False)
            new = not self.isChecked()
            self.setChecked(new, animated=True)
            # clicked(bool) 省略参数时总会发送 False，回写设置会立即关掉刚打开的开关。
            self.clicked.emit(new)
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        t = self._knob
        frozen = bool(getattr(self, "_frozen", False))
        # 冻结：整体压暗，开态改用灰蓝而非品牌蓝，一眼能看出「暂停中」
        if frozen:
            p.setOpacity(0.58)

        # 轨道
        track = QRectF(1.0, 2.0, w - 2.0, h - 4.0)
        radius = track.height() / 2.0
        if t < 0.02:
            # 关：中性灰轨
            if theme.is_dark:
                base = QColor(255, 255, 255, 28)
                rim = QColor(255, 255, 255, 48)
            else:
                base = QColor(148, 163, 184, 90)
                rim = QColor(148, 163, 184, 140)
            if frozen:
                base = QColor(100, 116, 139, 55)
                rim = QColor(100, 116, 139, 90)
            p.setPen(QPen(rim, 1.0))
            p.setBrush(QBrush(base))
            p.drawRoundedRect(track, radius, radius)
        else:
            # 开：品牌色渐变轨（可与关态插值）；冻结时改为 slate 灰蓝
            g = QLinearGradient(track.topLeft(), track.topRight())
            if frozen:
                c0 = QColor("#64748B")
                c1 = QColor("#475569")
            else:
                c0 = QColor(self._on_c0)
                c1 = QColor(self._on_c1)
            if t < 1.0:
                # 未完全打开时略降饱和
                c0.setAlpha(int(80 + 175 * t))
                c1.setAlpha(int(80 + 175 * t))
            g.setColorAt(0, c0)
            g.setColorAt(1, c1)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawRoundedRect(track, radius, radius)
            # 内高光
            hi = QLinearGradient(track.topLeft(), QPointF(track.left(), track.center().y()))
            hi.setColorAt(0, QColor(255, 255, 255, int((30 if frozen else 50) * t)))
            hi.setColorAt(1, QColor(255, 255, 255, 0))
            p.setBrush(QBrush(hi))
            p.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -track.height() * 0.35), radius, radius)

        # 滑块
        pad = 3.0
        kn = h - 2.0 * pad
        x0 = pad
        x1 = w - pad - kn
        kx = x0 + (x1 - x0) * t
        knob = QRectF(kx, pad, kn, kn)

        # 滑块阴影
        sh = QRadialGradient(knob.center() + QPointF(0, 1), kn * 0.7)
        sh.setColorAt(0, QColor(0, 0, 0, 50))
        sh.setColorAt(1, QColor(0, 0, 0, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(sh))
        p.drawEllipse(knob.adjusted(-1, 0, 1, 2))

        # 滑块本体（冻结时略发灰）
        kg = QLinearGradient(knob.topLeft(), knob.bottomLeft())
        if frozen:
            kg.setColorAt(0, QColor("#E2E8F0"))
            kg.setColorAt(1, QColor("#CBD5E1"))
        else:
            kg.setColorAt(0, QColor("#FFFFFF"))
            kg.setColorAt(1, QColor("#F1F5F9"))
        p.setBrush(QBrush(kg))
        p.setPen(QPen(QColor(0, 0, 0, 28), 1.0))
        p.drawEllipse(knob)
        # 滑块顶光
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 100 if frozen else 160)))
        p.drawEllipse(QRectF(kx + kn * 0.22, pad + kn * 0.15, kn * 0.45, kn * 0.28))

        p.end()

    def sizeHint(self):
        return QSize(self.W, self.H)


class SidePasteSwitch(SideToggleSwitch):
    """辅助粘贴查看系统剪贴板时，暂停归属切换。"""

    def setWatchLocked(self, locked):
        self._frozen = bool(locked)
        self.setCursor(Qt.ForbiddenCursor if locked else Qt.PointingHandCursor)
        self.setToolTip("辅助粘贴正在查看系统剪贴板" if locked else self._tip_normal)
        self.update()


def side_count_badge_font() -> QFont:
    """预N / 批N 共用字号，避免量宽和实绘各走一套字体。"""
    f = QFont()
    f.setPixelSize(11)
    f.setWeight(QFont.Bold)
    return f


def side_count_label(prefix: str, n: int) -> str:
    """预NN / 批NN：汉字和数字紧贴，中间没有空格。"""
    prefix = "" if prefix is None else str(prefix)
    try:
        n = max(0, int(n or 0))
    except (TypeError, ValueError):
        n = 0
    if n < 100:
        return f"{prefix}{n:02d}"
    return f"{prefix}{n}"


def side_count_info_width(digit_slots: int = 2) -> int:
    """按「预88 / 批88」整词量宽，汉字与数字之间不加空档。"""
    fm = QFontMetrics(side_count_badge_font())
    slots = max(2, int(digit_slots or 2))
    sample = "8" * slots
    return max(
        int(fm.horizontalAdvance("预" + sample)),
        int(fm.horizontalAdvance("批" + sample)),
    )


def side_count_badge_width(n: int, prefix: str = "预") -> int:
    """页签数字槽：无前缀时按数字本身；有前缀时走汉字+数字列。"""
    try:
        n = max(0, int(n))
    except (TypeError, ValueError):
        n = 0
    prefix = "" if prefix is None else str(prefix)
    if n <= 0:
        return 0
    if prefix:
        return side_count_info_width(max(2, len(str(n))))
    fm = QFontMetrics(side_count_badge_font())
    return max(12, int(fm.horizontalAdvance(str(n))))


class SidePreDlBadge(QLabel):
    """侧栏条数信息：无外框。左汉字、右数字；0 条隐藏。

    prefix=「预」预下载 / 「批」批处理。与同伴共用数字列宽，上下叠放对齐。
    """

    H = 15
    GAP = 0

    def __init__(
        self,
        parent=None,
        prefix="预",
        slot_w: int = 0,
        accent_dark=None,
        accent_light=None,
        object_name="SidePreDlBadge",
    ):
        super().__init__(parent)
        self.setObjectName(object_name or "SidePreDlBadge")
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFont(side_count_badge_font())
        self._prefix = "" if prefix is None else str(prefix)
        self._accent_dark = (accent_dark or "").strip() or "#60a5fa"
        self._accent_light = (accent_light or "").strip() or "#3b82f6"
        try:
            self._slot_w = max(0, int(slot_w or 0))
        except (TypeError, ValueError):
            self._slot_w = 0
        self._count = 0
        self._digit_slots = 2
        self.hide()
        self.refresh_theme()

    def set_count(self, n: int, digit_slots: int = 0):
        try:
            n = max(0, int(n))
        except (TypeError, ValueError):
            n = 0
        self._count = n
        if n <= 0:
            self._digit_slots = 2
            self.setText("")
            self.setFixedSize(0, 0)
            self.hide()
            return
        try:
            slots = max(2, int(digit_slots or 0), len(str(n)))
        except (TypeError, ValueError):
            slots = max(2, len(str(n)))
        self._digit_slots = slots
        self.setText("")
        w = self._slot_w if self._slot_w > 0 else side_count_info_width(slots)
        self.setFixedSize(w, self.H)
        self.refresh_theme()
        self.show()
        self.raise_()

    def set_digit_slots(self, slots: int):
        if self._count <= 0:
            return
        try:
            slots = max(2, int(slots or 2), len(str(self._count)))
        except (TypeError, ValueError):
            slots = max(2, len(str(self._count)))
        if slots == self._digit_slots and self.width() > 0:
            return
        self._digit_slots = slots
        w = self._slot_w if self._slot_w > 0 else side_count_info_width(slots)
        self.setFixedSize(w, self.H)
        self.update()

    def count(self) -> int:
        return int(self._count or 0)

    def _accent(self) -> str:
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            is_dark = True
        if is_dark:
            return self._accent_dark or "#60a5fa"
        return self._accent_light or "#3b82f6"

    def refresh_theme(self, *_):
        name = self.objectName() or "SidePreDlBadge"
        accent = self._accent()
        self.setStyleSheet(
            f"QLabel#{name}{{"
            f"color:{accent};font-size:11px;font-weight:700;"
            f"background:transparent;border:none;padding:0;}}"
        )
        self.update()

    def paintEvent(self, event):
        del event
        if self._count <= 0 or not self._prefix:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        f = side_count_badge_font()
        p.setFont(f)
        p.setPen(QColor(self._accent()))
        p.drawText(
            self.rect(),
            Qt.AlignVCenter | Qt.AlignLeft,
            side_count_label(self._prefix, self._count),
        )
        p.end()


class TightPreDlTabBar(QTabBar):
    """六个下载子页统一：左「防」或原图标 + 固定标题 + 预/批NN。

    预下载与批处理互斥，只画一个；N=0 不画「预00」，槽位仍占两位。
    条数到三位数起，该页签按多出来的位数各加一格数字宽。
    """

    PAD_L = 12
    PAD_R = 14
    ICON_GAP = 8
    TEXT_BADGE_GAP = 6
    SLOT_W = 24
    BADGE_H = 18
    BADGE_MIN_W = 18
    BATCH_GAP = 4
    BATCH_MIN_W = 28
    LEFT_BTN_W = 24  # 「防」开关

    def __init__(self, parent=None):
        super().__init__(parent)
        self._counts = []
        self._batch_counts = []
        # 「预NN/批NN」预留槽：默认永远留位；set_info_slot(False) 关掉，
        # set_info_slot("auto") 则只在有计数时留
        self._info_slot_mode = True
        try:
            self.setElideMode(Qt.ElideNone)
            self.setExpanding(False)
            self.setDrawBase(False)
        except Exception:
            pass

    def set_pre_dl_counts(self, counts):
        seq = []
        for n in list(counts or ()):
            try:
                seq.append(max(0, int(n or 0)))
            except (TypeError, ValueError):
                seq.append(0)
        self._store_counts("_counts", seq)

    def set_batch_counts(self, counts):
        seq = []
        for n in list(counts or ()):
            try:
                seq.append(max(0, int(n or 0)))
            except (TypeError, ValueError):
                seq.append(0)
        self._store_counts("_batch_counts", seq)

    def _store_counts(self, attr: str, seq):
        if seq == getattr(self, attr):
            return
        before = self._digit_slot_sig()
        setattr(self, attr, seq)
        if self._digit_slot_sig() != before:
            self._refresh_tab_layout()
        else:
            self.update()

    @staticmethod
    def _count_digit_slots(n: int) -> int:
        """两位为底。100 起每多一位加一格，避免「预100」被裁成「预10」。"""
        try:
            n = max(0, int(n or 0))
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            return 2
        return max(2, len(str(n)))

    def _digit_slot_sig(self):
        n = max(self.count(), len(self._counts), len(self._batch_counts))
        return tuple(
            self._count_digit_slots(self._active_count(i)[1]) for i in range(n)
        )

    def _refresh_tab_layout(self):
        """QTabBar 不会因自定义 sizeHint 依赖项变化自动重排，必须捅一下。"""
        for i in range(self.count()):
            try:
                self.setTabText(i, self.tabText(i))
            except Exception:
                pass
        try:
            self.updateGeometry()
        except Exception:
            pass
        par = self.parentWidget()
        if par is not None:
            try:
                par.updateGeometry()
            except Exception:
                pass
        self.update()
        self._place_left_buttons()

    def _count_at(self, index: int) -> int:
        if 0 <= index < len(self._counts):
            return int(self._counts[index] or 0)
        return 0

    def _batch_at(self, index: int) -> int:
        if 0 <= index < len(self._batch_counts):
            return int(self._batch_counts[index] or 0)
        return 0

    def _title_font(self, selected: bool = True) -> QFont:
        # 选中/未选中同一字重（600）。按态加粗会让未选中末字被裁。
        del selected
        f = QFont(self.font())
        f.setWeight(QFont.DemiBold)
        return f

    def _text_w(self, index: int) -> int:
        text = self.tabText(index) or ""
        fm = QFontMetrics(self._title_font())
        adv = int(fm.horizontalAdvance(text))
        box = int(fm.boundingRect(text).width())
        return max(adv, box)

    def _left_btn(self, index: int):
        try:
            return self.tabButton(index, self.LeftSide)
        except Exception:
            return None

    def _place_left_buttons(self):
        """页签左侧控件对齐到原图标位（PAD_L + 垂直居中）。"""
        for i in range(self.count()):
            btn = self._left_btn(i)
            if btn is None:
                continue
            r = self.tabRect(i)
            if not r.isValid() or r.isEmpty():
                continue
            try:
                x = r.x() + self.PAD_L
                y = r.y() + max(0, (r.height() - btn.height()) // 2)
                btn.move(x, y)
                btn.raise_()
            except Exception:
                pass

    def tabLayoutChange(self):
        super().tabLayoutChange()
        self._place_left_buttons()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_left_buttons()

    def _badge_font(self) -> QFont:
        return side_count_badge_font()

    def _info_slot_w(self, index: int = -1) -> int:
        # 预留槽三态：
        #   True  —— 永远留位（下载类页签：预NN/批NN 数字跳动时不改宽度）
        #   False —— 完全不留
        #   "auto" —— 数量为 0 时不留，有数了才留；平时标题后面干净，
        #             真的排上队了角标也有地方画
        mode = getattr(self, "_info_slot_mode", True)
        if mode is False:
            return 0
        if index >= 0:
            n = self._active_count(index)[1]
            if mode == "auto" and int(n or 0) <= 0:
                return 0
        slots = 2
        if index >= 0:
            slots = self._count_digit_slots(self._active_count(index)[1])
        return side_count_info_width(slots)

    def set_info_slot(self, mode) -> None:
        """开关「预NN / 批NN」预留槽。传 True/False，或 "auto"（有计数才留位）。"""
        self._info_slot_mode = mode
        self.updateGeometry()

    def _title_slot_w(self, index: int) -> int:
        return self._text_w(index)

    def _left_span(self, index: int) -> int:
        """有「防」开关用 16px；否则用原图标宽。"""
        if self._left_btn(index) is not None:
            return self.LEFT_BTN_W + self.ICON_GAP
        try:
            if not self.tabIcon(index).isNull():
                return int(self.iconSize().width() or 20) + self.ICON_GAP
        except Exception:
            pass
        return 0

    def _count_num_text(self, n: int) -> str:
        try:
            n = max(0, int(n or 0))
        except (TypeError, ValueError):
            n = 0
        if n < 100:
            return f"{n:02d}"
        return str(n)

    def _active_count(self, index: int):
        """批优先，否则预。返回 (prefix, n)。"""
        n_batch = self._batch_at(index)
        if n_batch > 0:
            return "批", n_batch
        return "预", self._count_at(index)

    def tabSizeHint(self, index):
        base = super().tabSizeHint(index)
        h = base.height() if base.isValid() else 28
        info_w = self._info_slot_w(index)
        gap = self.TEXT_BADGE_GAP if info_w else 0
        w = (
            self.PAD_L + self._left_span(index) + self._title_slot_w(index)
            + gap + info_w + self.PAD_R
        )
        return QSize(max(8, w), h)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        opt = QStyleOptionTab()
        for i in range(self.count()):
            self.initStyleOption(opt, i)
            r = self.tabRect(i)
            if event is not None and not r.intersects(event.rect()):
                continue
            opt.text = ""
            opt.icon = QIcon()
            self.style().drawControl(QStyle.CE_TabBarTabShape, opt, p, self)

            p.save()
            p.setClipRect(r)

            x = float(r.x() + self.PAD_L)
            cy = r.y() + r.height() / 2.0
            left_btn = self._left_btn(i)
            if left_btn is not None:
                x = float(r.x() + self.PAD_L + self.LEFT_BTN_W + self.ICON_GAP)
            else:
                icon = self.tabIcon(i)
                if not icon.isNull():
                    iw = int(self.iconSize().width() or 20)
                    ih = int(self.iconSize().height() or 20)
                    ir = QRect(int(x), int(round(cy - ih / 2.0)), iw, ih)
                    icon.paint(p, ir, Qt.AlignCenter)
                    x += iw + self.ICON_GAP

            selected = i == self.currentIndex()
            f = self._title_font(selected)
            p.setFont(f)
            color = self.tabTextColor(i)
            if not color.isValid():
                color = QColor(self.palette().color(self.foregroundRole()))
            p.setPen(color)
            text = self.tabText(i) or ""
            fm = QFontMetrics(f)
            title_w = self._title_slot_w(i)
            info_w = self._info_slot_w(i)
            tr = QRect(int(x), r.y(), title_w, r.height())
            p.save()
            p.setClipRect(tr)
            p.drawText(tr.x(), centered_baseline(fm, tr, text), text)
            p.restore()
            self._paint_tab_info(
                p, i,
                QRect(
                    int(x) + title_w + self.TEXT_BADGE_GAP,
                    int(round(cy - self.BADGE_H / 2.0)),
                    info_w,
                    int(self.BADGE_H),
                ),
            )
            p.restore()
        p.end()

    def _paint_tab_info(self, p, index, rect):
        self._paint_count_text(p, rect, *self._active_count(index))

    def _paint_count_text(self, p, rect, prefix, n):
        """页签条数：无外框。N=0 不画（槽位仍占宽）；有数才画 预NN / 批NN。"""
        try:
            n = max(0, int(n or 0))
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            return
        try:
            dark = bool(theme.is_dark)
        except Exception:
            dark = True
        accent = QColor("#60a5fa" if dark else "#3b82f6")
        p.save()
        p.setRenderHint(QPainter.TextAntialiasing, True)
        f = self._badge_font()
        p.setFont(f)
        p.setPen(QPen(accent))
        prefix = "" if prefix is None else str(prefix)
        text = side_count_label(prefix, n) if prefix else self._count_num_text(n)
        p.drawText(rect.x(), centered_baseline(p.fontMetrics(), rect, text), text)
        p.restore()


class DownloadMainTabBar(TightPreDlTabBar):
    """主标签共用计数和进度位置，进度变化只重绘，不参与宽度计算。"""

    def __init__(self, parent=None):
        self._progress = {}
        super().__init__(parent)

    def set_download_progress(self, index, active, pct):
        if not 0 < index < self.count():
            return
        # -1 表示正在解析，还没有可显示的下载进度。
        value = min(100, pct) if active and pct >= 0 else None
        if self._progress.get(index) == value:
            return
        if value is None:
            self._progress.pop(index, None)
        else:
            self._progress[index] = value
        self.update(self.tabRect(index))

    def _paint_tab_info(self, p, index, rect):
        pct = self._progress.get(index)
        if pct is None:
            return super()._paint_tab_info(p, index, rect)
        if rect.isEmpty():
            return
        number = str(pct)
        digits = self._badge_font()
        digits.setWeight(QFont.DemiBold)
        symbol = QFont(digits)
        symbol.setPixelSize(9)
        symbol.setWeight(QFont.Normal)
        fm = QFontMetrics(digits)
        width = fm.horizontalAdvance(number)
        total = width + 1 + QFontMetrics(symbol).horizontalAdvance("%")
        baseline = centered_baseline(fm, rect, number)
        p.save()
        p.setClipRect(rect, Qt.IntersectClip)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setPen(QColor("#60a5fa" if theme.is_dark else "#3b82f6"))
        p.translate(rect.x(), baseline)
        # 字体回退时只压缩文字，不改变页签或计数区域的尺寸。
        p.scale(min(1.0, rect.width() / total), 1.0)
        p.setFont(digits)
        p.drawText(0, 0, number)
        p.setFont(symbol)
        p.drawText(width + 1, 0, "%")
        p.restore()

    def _badge_font(self):
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Normal)
        return font

    def _active_count(self, index):
        if index == 0:
            return "", 0
        batch = self._batch_at(index)
        return ("批", batch) if batch else ("", self._count_at(index))

    def _info_slot_w(self, index=-1):
        if index <= 0:
            return 0
        _, n = self._active_count(index)
        fm = QFontMetrics(self._badge_font())
        digit = max(fm.horizontalAdvance(ch) for ch in "0123456789")
        # 固定预留「预NN」；原有的超长队列仍按实际位数扩展。
        return fm.horizontalAdvance("预") + digit * self._count_digit_slots(n) + 1

    def _digit_slot_sig(self):
        return tuple(self._info_slot_w(i) for i in range(self.count()))


def install_tight_pre_dl_tab_bar(tabs):
    """在 addTab 之前换上收紧页签条。"""
    bar = TightPreDlTabBar()
    if tabs is not None:
        tabs.setTabBar(bar)
    return bar


class SideNavScrollArea(QScrollArea):
    """侧栏菜单滚动区：滚轮不走 Qt 默认「一次三行」。"""

    def wheelEvent(self, e):
        w = self.window()
        fn = getattr(w, "_apply_nav_wheel", None)
        if callable(fn) and fn(e):
            e.accept()
            return
        e.accept()


class SideNavScrollBtn(QAbstractButton):
    """侧栏导航 20px 高的上/下翻页条，替代该区域垂直滚动条。"""

    H = 20

    def __init__(self, direction: str, parent=None):
        super().__init__(parent)
        self._dir = "up" if direction == "up" else "down"
        self.setObjectName("SideNavScrollBtn")
        self.setFixedHeight(self.H)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAutoRepeat(True)
        self.setAutoRepeatDelay(280)
        self.setAutoRepeatInterval(70)
        self.setToolTip("向上滚动菜单" if self._dir == "up" else "向下滚动菜单")
        try:
            theme.changed.connect(self.update)
        except Exception:
            pass

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, event):
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            p.end()
            return
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            is_dark = True
        enabled = self.isEnabled()
        hover = enabled and self.underMouse()
        pressed = enabled and self.isDown()
        if pressed:
            bg = QColor(99, 102, 241, 70 if is_dark else 50)
        elif hover:
            bg = QColor(255, 255, 255, 28) if is_dark else QColor(100, 116, 139, 36)
        else:
            bg = QColor(0, 0, 0, 0)
        if bg.alpha() > 0:
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 4.0, 4.0)
        if not enabled:
            color = QColor("#3d4a66") if is_dark else QColor("#cbd5e1")
        elif hover:
            color = QColor("#e6edff") if is_dark else QColor("#0f172a")
        else:
            color = QColor("#9fb0d7") if is_dark else QColor("#64748b")
        cx = w / 2.0
        cy = h / 2.0
        if self._dir == "up":
            pts = QPolygonF([
                QPointF(cx - 6.5, cy + 2.8),
                QPointF(cx, cy - 3.2),
                QPointF(cx + 6.5, cy + 2.8),
            ])
        else:
            pts = QPolygonF([
                QPointF(cx - 6.5, cy - 2.8),
                QPointF(cx, cy + 3.2),
                QPointF(cx + 6.5, cy - 2.8),
            ])
        pen = QPen(color, 2.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(pts)
        p.end()


PRE_DOWNLOAD_COLOR = "#9564ec"


class HeaderTitle(QLabel):
    """用可见字形的中心对齐顶栏，忽略字体自带的上下留白。"""
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        text = self.text()
        rect = self.contentsRect()
        painter.drawText(rect.left(), centered_baseline(painter.fontMetrics(), rect, text), text)
        painter.end()


class HeaderButton(QPushButton):
    """按钮状态由主题绘制，图标与文字共享同一条水平中心线。"""
    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        painter = QPainter(self)
        self.style().drawControl(QStyle.CE_PushButtonBevel, option, painter, self)
        color = option.palette.buttonText().color()
        if self.isCheckable() and self.isChecked() and self.isEnabled():
            color = QColor(PRE_DOWNLOAD_COLOR)
        _paint_segment(painter, self.rect(), option.text, option.icon, option.iconSize,
                       color, gap=4)
        painter.end()


class HeaderPreDownload(HeaderButton):
    """顶栏预下载开关。批处理期间保留选中状态并锁定。"""
    def __init__(self):
        super().__init__("预")
        self.setObjectName("LinkIcon")
        self.setAccessibleName("自动预下载")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"""
            QPushButton#LinkIcon, QPushButton#LinkIcon:hover {{
                border-radius:17px; border:2px solid #9095a0;
                background:rgba(134,139,150,24); color:#9095a0;
            }}
            QPushButton#LinkIcon:hover {{background:rgba(134,139,150,48);}}
            QPushButton#LinkIcon:checked, QPushButton#LinkIcon:checked:hover {{
                border:3px solid {PRE_DOWNLOAD_COLOR}; background:rgba(149,100,236,24);
                color:{PRE_DOWNLOAD_COLOR}; font-weight:700;
            }}
            QPushButton#LinkIcon:checked:hover {{background:rgba(149,100,236,48);}}
            QPushButton#LinkIcon:disabled, QPushButton#LinkIcon:checked:disabled {{
                color:#9095a0; border:2px solid rgba(134,139,150,125); background:transparent;
            }}
        """)

    def setFrozen(self, frozen):
        self.setDisabled(frozen)
        self.setCursor(Qt.ForbiddenCursor if frozen else Qt.PointingHandCursor)

    def isFrozen(self):
        return not self.isEnabled()


class SidePreDlSlot(QAbstractButton):
    """正方形单字开关。

    开：描边方框 + 单字；关：灰色空框。点击切换，API 对齐 SideToggleSwitch。
    图集页签防重用「防」。
    挂到页签上之后，只有该子页是当前页时点击才切换；未打开时点击只进入该页。
    """

    # 尺寸即主题切换按钮（ui_main._apply_chrome_metrics 取 SidePreDlSlot.W 同宽）
    # 与 assets/app*.qss 中 #SideThemeBtn 的 22×22 保持一致，勿单独改动
    W = 22
    H = 22
    RADIUS = 3.0
    _FROZEN_TIP = "批处理进行中 · 预下载已暂停"

    def __init__(self, parent=None, glyph="预", on_color=""):
        super().__init__(parent)
        self._glyph = (glyph or "预").strip()[:1] or "预"
        self._on_color = (on_color or "").strip()
        self.setCheckable(True)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._frozen = False
        self._gate_bar = None
        self._gate_index = -1
        self._tip_normal = None
        self._swallow_release = False
        try:
            theme.changed.connect(self.update)
        except Exception:
            pass

    def bind_owner_tab(self, bar, index: int) -> None:
        """挂到页签上。只有这一页正处于当前页时，点击才切换开关。"""
        self._gate_bar = bar
        try:
            self._gate_index = int(index)
        except (TypeError, ValueError):
            self._gate_index = -1
        if self._tip_normal is None:
            self._tip_normal = self.toolTip() or ""
        try:
            bar.currentChanged.connect(self._sync_owner_tab_state)
        except Exception:
            pass
        self._sync_owner_tab_state()

    def _owner_tab_index(self):
        bar = getattr(self, "_gate_bar", None)
        if bar is None:
            return None
        try:
            side = bar.LeftSide
            for i in range(int(bar.count())):
                if bar.tabButton(i, side) is self:
                    return i
        except Exception:
            pass
        try:
            idx = int(getattr(self, "_gate_index", -1))
        except (TypeError, ValueError):
            return None
        return idx if idx >= 0 else None

    def _owner_tab_active(self) -> bool:
        """未挂页签时始终可点。挂上后只认当前子页。"""
        bar = getattr(self, "_gate_bar", None)
        if bar is None:
            return True
        idx = self._owner_tab_index()
        if idx is None:
            return True
        try:
            return int(bar.currentIndex()) == int(idx)
        except Exception:
            return True

    def _select_owner_tab(self) -> None:
        bar = getattr(self, "_gate_bar", None)
        idx = self._owner_tab_index()
        if bar is None or idx is None:
            return
        try:
            if int(bar.currentIndex()) != int(idx):
                bar.setCurrentIndex(int(idx))
        except Exception:
            pass

    def _sync_owner_tab_state(self, *_args) -> None:
        if getattr(self, "_frozen", False):
            self.update()
            return
        active = self._owner_tab_active()
        self.setCursor(Qt.PointingHandCursor if active else Qt.ArrowCursor)
        base = getattr(self, "_tip_normal", None)
        if base is not None:
            if active:
                self.setToolTip(base)
            else:
                note = "先打开这一页，再点这里才会开关"
                self.setToolTip(f"{base}\n{note}" if base else note)
        self.update()

    def isFrozen(self) -> bool:
        return bool(getattr(self, "_frozen", False))

    def setFrozen(self, frozen: bool):
        frozen = bool(frozen)
        if bool(getattr(self, "_frozen", False)) == frozen:
            return
        self._frozen = frozen
        if frozen:
            self.setCursor(Qt.ForbiddenCursor)
            self.setToolTip(self._FROZEN_TIP)
        elif getattr(self, "_gate_bar", None) is not None:
            self._sync_owner_tab_state()
            return
        else:
            self.setCursor(Qt.PointingHandCursor)
        self.update()

    def setChecked(self, checked: bool):
        self.blockSignals(True)
        super().setChecked(bool(checked))
        self.blockSignals(False)
        self.update()

    def mousePressEvent(self, e):
        if getattr(self, "_frozen", False):
            e.accept()
            return
        if e.button() == Qt.LeftButton and not self._owner_tab_active():
            # 切子页时容易点到旁边的「防」。这一下只进入该页，不改开关。
            self._swallow_release = True
            self._select_owner_tab()
            e.accept()
            return
        self._swallow_release = False
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if getattr(self, "_frozen", False):
            e.accept()
            return
        if getattr(self, "_swallow_release", False) or not self._owner_tab_active():
            self._swallow_release = False
            e.accept()
            return
        if (
            e.button() == Qt.LeftButton
            and self.isEnabled()
            and self.rect().contains(e.pos())
        ):
            new = not self.isChecked()
            self.blockSignals(True)
            super().setChecked(new)
            self.blockSignals(False)
            self.update()
            self.clicked.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if not self._owner_tab_active():
            p.setOpacity(0.62)
        elif getattr(self, "_frozen", False):
            p.setOpacity(0.58)
        w, h = float(self.width()), float(self.height())
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = float(self.RADIUS)
        try:
            dark = bool(theme.is_dark)
        except Exception:
            dark = True
        on = bool(self.isChecked())
        if on:
            custom = QColor(self._on_color) if self._on_color else QColor()
            if custom.isValid():
                accent = QColor(custom).lighter(118) if dark else QColor(custom)
                bg = QColor(15, 23, 42, 184) if dark else QColor(255, 255, 255, 235)
            elif dark:
                bg = QColor(15, 23, 42, 184)
                accent = QColor("#60a5fa")
            else:
                bg = QColor(255, 255, 255, 235)
                accent = QColor("#3b82f6")
            p.setPen(QPen(accent, 1.0))
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(rect, radius, radius)
            p.setPen(QPen(accent))
            f = QFont(self.font())
            f.setPixelSize(13)
            f.setWeight(QFont.Bold)
            p.setFont(f)
            p.drawText(rect, Qt.AlignCenter, self._glyph)
        else:
            if dark:
                rim = QColor(148, 163, 184, 150)
                fill = QColor(15, 23, 42, 90)
            else:
                rim = QColor(148, 163, 184, 180)
                fill = QColor(148, 163, 184, 55)
            p.setPen(QPen(rim, 1.0))
            p.setBrush(QBrush(fill))
            p.drawRoundedRect(rect, radius, radius)
        p.end()

    def sizeHint(self):
        return QSize(self.W, self.H)



# 侧栏剪贴板归属图标（粘贴 / 游戏大脑）点亮时统一用速存绿（= tk("ok")）
_CLIP_OWNER_ON_COLOR = "#22C55E"


class SideClipboardOwnerSlot(QAbstractButton):
    """侧栏剪贴板归属小开关（22×22）：开=高亮剪贴板图标，关=灰色空框。"""

    W = 22
    H = 22
    RADIUS = 3.0

    _FROZEN_TIP = "加入别人的会议时无法用复制同步公共区"

    def __init__(self, parent=None, owner_key="", on_color=""):
        super().__init__(parent)
        self._owner_key = str(owner_key or "").strip()
        self._on_color = (on_color or "").strip()
        self._frozen = False
        self._tip_normal = ""
        self.setCheckable(True)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setObjectName("SideClipboardOwner")
        try:
            theme.changed.connect(self.update)
        except Exception:
            pass

    def owner_key(self) -> str:
        return self._owner_key

    def isFrozen(self) -> bool:
        return bool(getattr(self, "_frozen", False))

    def setFrozen(self, frozen: bool):
        """灰化锁定；保留勾选态由 MainWindow 另行熄灭。不影响其它归属图标。"""
        frozen = bool(frozen)
        if bool(getattr(self, "_frozen", False)) == frozen:
            return
        self._frozen = frozen
        if frozen:
            if not getattr(self, "_tip_normal", ""):
                self._tip_normal = self.toolTip() or ""
            self.setCursor(Qt.ForbiddenCursor)
            self.setToolTip(self._FROZEN_TIP)
        else:
            if getattr(self, "_watch_locked", False):
                self.setCursor(Qt.ForbiddenCursor)
            else:
                self.setCursor(Qt.PointingHandCursor)
            tip = getattr(self, "_tip_normal", "") or ""
            self.setToolTip(tip)
        self.update()

    def setChecked(self, checked: bool):
        self.blockSignals(True)
        super().setChecked(bool(checked))
        self.blockSignals(False)
        self.update()

    def setWatchLocked(self, locked: bool):
        """辅助粘贴正在查看系统剪贴板：三枚归属图标一起灰掉，不能点。"""
        locked = bool(locked)
        self._watch_locked = locked
        if locked:
            self.setCursor(Qt.ForbiddenCursor)
        elif not self.isFrozen():
            self.setCursor(Qt.PointingHandCursor)
        self.update()

    def mousePressEvent(self, e):
        if getattr(self, "_frozen", False) or getattr(self, "_watch_locked", False):
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if getattr(self, "_frozen", False) or getattr(self, "_watch_locked", False):
            e.accept()
            return
        if (
            e.button() == Qt.LeftButton
            and self.isEnabled()
            and self.rect().contains(e.pos())
        ):
            # 不在此切换 checked；由 MainWindow 做互斥（含点亮→熄灭）
            self.clicked.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if getattr(self, "_frozen", False) or getattr(self, "_watch_locked", False):
            p.setOpacity(0.58)
        w, h = float(self.width()), float(self.height())
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = float(self.RADIUS)
        try:
            dark = bool(theme.is_dark)
        except Exception:
            dark = True
        on = bool(self.isChecked()) and not getattr(self, "_watch_locked", False)
        if on:
            custom = QColor(self._on_color) if self._on_color else QColor()
            if custom.isValid():
                # 暗/亮主题都用原色，不再 lighter：三枚图标点亮后完全同一绿色
                accent = QColor(custom)
                bg = QColor(15, 23, 42, 184) if dark else QColor(255, 255, 255, 235)
            elif dark:
                bg = QColor(15, 23, 42, 184)
                accent = QColor("#60a5fa")
            else:
                bg = QColor(255, 255, 255, 235)
                accent = QColor("#3b82f6")
            p.setPen(QPen(accent, 1.0))
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(rect, radius, radius)
            self._paint_clipboard_glyph(p, accent, w, h)
        else:
            if dark:
                rim = QColor(148, 163, 184, 150)
                fill = QColor(15, 23, 42, 90)
                glyph = QColor(148, 163, 184, 170)
            else:
                rim = QColor(148, 163, 184, 180)
                fill = QColor(148, 163, 184, 55)
                glyph = QColor(100, 116, 139, 170)
            p.setPen(QPen(rim, 1.0))
            p.setBrush(QBrush(fill))
            p.drawRoundedRect(rect, radius, radius)
            self._paint_clipboard_glyph(p, glyph, w, h)
        p.end()

    @staticmethod
    def _paint_clipboard_glyph(p: QPainter, color: QColor, w: float, h: float):
        """线框剪贴板（对齐 page_paste._clipboard_icon）。"""
        s = min(w, h)
        pen = QPen(color, max(1.2, s * 0.09))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        # 略内缩，避免贴边框
        ox, oy = (w - s) * 0.5, (h - s) * 0.5
        p.drawRoundedRect(QRectF(ox + s * 0.22, oy + s * 0.30, s * 0.56, s * 0.52), s * 0.07, s * 0.07)
        p.drawRoundedRect(QRectF(ox + s * 0.34, oy + s * 0.16, s * 0.32, s * 0.20), s * 0.05, s * 0.05)
        p.drawLine(QPointF(ox + s * 0.34, oy + s * 0.50), QPointF(ox + s * 0.66, oy + s * 0.50))
        p.drawLine(QPointF(ox + s * 0.34, oy + s * 0.62), QPointF(ox + s * 0.56, oy + s * 0.62))

    def sizeHint(self):
        return QSize(self.W, self.H)


class TabPreDlBadgeHost(QObject):
    """把各子页预下载 / 批处理条数交给 TightPreDlTabBar 自己画。"""

    def __init__(self, tabs, specs, parent=None):
        super().__init__(parent or tabs)
        self._tabs = tabs
        self._specs = list(specs or ())
        self._counts = {k: 0 for k, _ in self._specs}
        self._batch_counts = {k: 0 for k, _ in self._specs}
        self._bar = tabs.tabBar() if tabs is not None else None

    def set_counts(self, counts):
        counts = counts or {}
        for key, _base in self._specs:
            if key not in counts:
                continue
            try:
                n = max(0, int(counts.get(key, 0) or 0))
            except (TypeError, ValueError):
                n = 0
            self._counts[key] = n
        tabs = self._tabs
        for i, (key, base) in enumerate(self._specs):
            if tabs is not None and i < tabs.count() and tabs.tabText(i) != base:
                tabs.setTabText(i, base)
        bar = self._bar
        if bar is not None and hasattr(bar, "set_pre_dl_counts"):
            bar.set_pre_dl_counts([self._counts.get(k, 0) for k, _ in self._specs])

    def set_batch_counts(self, counts):
        counts = counts or {}
        for key, _base in self._specs:
            if key not in counts:
                continue
            try:
                n = max(0, int(counts.get(key, 0) or 0))
            except (TypeError, ValueError):
                n = 0
            self._batch_counts[key] = n
        bar = self._bar
        if bar is not None and hasattr(bar, "set_batch_counts"):
            bar.set_batch_counts([self._batch_counts.get(k, 0) for k, _ in self._specs])

    def refresh_theme(self):
        if self._bar is not None:
            self._bar.update()

    def reposition(self):
        if self._bar is not None:
            self._bar.update()


class _CurrentOnlyStack(QStackedWidget):
    """v9.9.6 关键修复：普通 QStackedWidget 的 sizeHint()/minimumSizeHint()
    默认是"所有已加入的子页面里最大的那个"，不是只看当前正显示的这一页——这是
    Qt 的一个经典陷阱。也就是说，只要某一个页面（不管现在是不是正显示它）曾经
    被计算出过一个偏大的最小尺寸，整个主窗口就会被这个"历史最大值"钉住，之后
    切回任何别的页面都缩不回去，表现就是"窗口莫名其妙缩不小、好像有什么参数
    把最小高度锁住了"——而且这个锁定和你当前在哪个页面完全无关，很难对上号。
    这里重写这两个方法，只以 currentWidget() 的尺寸为准，其它没在显示的页面
    再怎么样都不会连累主窗口。这是从架构上兜底：就算以后某个页面又冒出类似
    "内容驱动的最小尺寸不稳定"的问题，影响范围也只会局限在那个页面自己被
    显示的时候，不会污染整个程序的窗口尺寸。"""

    def sizeHint(self):
        w = self.currentWidget()
        return w.sizeHint() if w is not None else super().sizeHint()

    def minimumSizeHint(self):
        w = self.currentWidget()
        return w.minimumSizeHint() if w is not None else super().minimumSizeHint()



def _foreground_window_info():
    """前台窗口标题和所属进程，失败时返回简短原因。"""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int,
        ]
        user32.GetWindowThreadProcessId.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
        ]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        kernel32.OpenProcess.argtypes = [
            ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong,
        ]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "hwnd=0"
        n = int(user32.GetWindowTextLengthW(hwnd) or 0)
        buf = ctypes.create_unicode_buffer(max(n, 0) + 2)
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = (buf.value or "").replace("\r", " ").replace("\n", " ").strip()
        if len(title) > 80:
            title = title[:80] + "..."
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_v = int(pid.value)
        exe = "?"
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid_v)
        if h:
            try:
                size = ctypes.c_ulong(32768)
                pathbuf = ctypes.create_unicode_buffer(32768)
                if kernel32.QueryFullProcessImageNameW(
                    h, 0, pathbuf, ctypes.byref(size)
                ):
                    raw = pathbuf.value or ""
                    exe = os.path.basename(raw) if raw else "?"
            finally:
                try:
                    kernel32.CloseHandle(h)
                except Exception:
                    pass
        return "title=%r pid=%s exe=%s" % (title, pid_v, exe)
    except Exception as e:
        try:
            return "err=%s" % type(e).__name__
        except Exception:
            return "err=?"


from styles.glass_window import GlassWindow, DragBar, TitleStrip, brand_mark


class SideMenuButton(QPushButton):
    """当前页不响应重复按下，仍允许侧栏事件过滤器处理拖动排序。"""
    _row_hovered = False

    def hitButton(self, pos):
        return not self.property("active") and super().hitButton(pos)

    def paintEvent(self, event):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        # 滚动后 Qt 的 underMouse 可能仍指向上一行。
        opt.state &= ~QStyle.State_MouseOver
        if self._row_hovered and self.isEnabled():
            opt.state |= QStyle.State_MouseOver
        painter = QPainter(self)
        self.style().drawControl(QStyle.CE_PushButtonBevel, opt, painter, self)
        cy = self.height() // 2
        size = self.iconSize()
        x = 11
        self.icon().paint(painter, x, cy - size.height()//2, size.width(), size.height())
        x += size.width() + 6
        text = self.text().strip()
        fm = painter.fontMetrics()
        painter.setPen(opt.palette.buttonText().color())
        painter.drawText(x, centered_baseline(fm, self.rect(), text), text)


class MainWindow(GlassWindow):
    _prefs_saved = pyqtSignal(object, object)
    _yun_station_ready = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("AppRoot")
        self.setAttribute(Qt.WA_StyledBackground, False)

        # 默认深色；浅色仍可通过侧栏 ☀/🌙 切换
        self.is_light_theme = False
        # 界面缩放由启动时 QT_SCALE_FACTOR 整窗放大（见 mainv921）；此处只记偏好值
        self._ui_scale = self._read_active_qt_scale()
        # 内部 sp()/写死像素保持设计稿 1×，避免与 QT_SCALE_FACTOR 叠乘
        try:
            theme.set_scale(1.0, quiet=True)
        except Exception:
            pass
        self._apply_qss('app.qss')
        theme.set_theme("dark")

        self.setWindowIcon(QIcon(os.path.join(ASSETS_DIR, 'star.ico')))
        self.setWindowTitle("桌面助手 v9.21")
        # 主窗口最小尺寸，不限制最大尺寸
        self.setMinimumSize(_WIN_MIN_W, _WIN_MIN_H)
        self.resize(_WIN_MIN_W, _WIN_MIN_H)
        self._restoring_geometry = False
        QTimer.singleShot(0, lambda: self._set_titlebar_theme(not self.is_light_theme))
        self._apply_app_font()

        # 页面堆栈
        self._record_home_lock = None
        self.stack = _CurrentOnlyStack()
        self.stack.currentChanged.connect(self._keep_record_home)
        self.stack.setAttribute(Qt.WA_StyledBackground, True)
        self.stack.setObjectName("StackArea")

        # ======= 根布局：侧栏 + 主内容（扁平浮动卡片，无顶部通栏） =======
        self.setAttribute(Qt.WA_StyledBackground, False)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── 左侧侧栏（随窗口宽度切换）────────────────────────────────
        self.side_wrap = QWidget()
        self.side_wrap.setObjectName("SideBar")
        self.side_wrap.setCursor(Qt.ArrowCursor)
        self.side_wrap.setFixedWidth(sp(_SIDE_W))
        self.side_wrap.setAttribute(Qt.WA_StyledBackground, True)

        side = QVBoxLayout(self.side_wrap)
        # 侧栏内边距与底部按钮对齐
        side.setContentsMargins(6, 14, 6, 6)
        side.setSpacing(3)

        # 品牌区：左侧 star.ico（高度约等于标题+副标题两行）
        brand = QWidget()
        brand.setObjectName("SideBrand")
        brand.setAttribute(Qt.WA_StyledBackground, True)
        brand_l = QHBoxLayout(brand)
        brand_l.setContentsMargins(9, 0, 0, 12)
        brand_l.setSpacing(7)
        self.logo = QLabel()
        self.logo.setObjectName("SideLogo")
        self.logo.setAlignment(Qt.AlignCenter)
        self._star_pix_src = brand_mark()
        self._apply_logo_size()
        brand_l.addWidget(self.logo, 0, Qt.AlignVCenter)
        brand_txt = QVBoxLayout()
        brand_txt.setContentsMargins(0, 0, 0, 0)
        brand_txt.setSpacing(0)
        self.lbl_brand_title = QLabel("桌面助手 v9.21")
        self.lbl_brand_title.setObjectName("SideBrandTitle")
        self.lbl_brand_sub = QLabel("AI口袋瑞士军刀")
        self.lbl_brand_sub.setObjectName("SideBrandSub")
        self._apply_brand_fonts()
        brand_txt.addWidget(self.lbl_brand_title)
        brand_txt.addWidget(self.lbl_brand_sub)
        brand_l.addLayout(brand_txt, 1)
        side.addWidget(brand)

        # 导航按钮：彩色矢量图标（圆角色底 + 白符号）+ 文案；固定 icon 尺寸，不挤字
        def _nav(key: str, label: str) -> QPushButton:
            b = SideMenuButton(label)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setProperty("kind", "side")
            b.setProperty("navKey", key)
            b.setProperty("active", False)
            b.setCursor(Qt.PointingHandCursor)
            b.setFlat(True)
            # 不要焦点：点击后 Qt 会把按钮 raise 到浮动 LED 之上，导致勾选框被盖住
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet("")  # 走 QSS，不吃全局按钮描边
            self._apply_side_nav_metrics(b, key)
            return b

        self.btn_fast         = _nav("fast", "速存图文") if self._page_enabled("fast") else None
        self.btn_boot         = _nav("boot", "开机员") if self._page_enabled("boot") else None
        self.btn_paste        = _nav("paste", "粘贴助手") if self._page_enabled("paste") else None
        self.btn_img_proc     = _nav("img_proc", "图片处理") if self._page_enabled("img_proc") else None
        self.btn_media        = _nav("media", "视频音频") if self._page_enabled("media") else None
        self.btn_quick_input = _nav("quick_input", "急速输入法") if self._page_enabled("quick_input") else None
        self.btn_text_edit    = _nav("text_edit", "文本编辑") if self._page_enabled("text_edit") else None
        self.btn_google_translate = _nav("google_translate", "Google 翻译") if self._page_enabled("google_translate") else None
        self.btn_custom_keys = _nav("custom_keys", "自定义键") if self._page_enabled("custom_keys") else None
        self.btn_prompt       = _nav("prompt", "提示词") if self._page_enabled("prompt") else None
        self.btn_points       = _nav("points", "积分计算") if self._page_enabled("points") else None
        self.btn_sub_usage    = _nav("sub_usage", "订阅用量") if self._page_enabled("sub_usage") else None
        self.btn_shot         = _nav("shot", "截图工具") if self._page_enabled("shot") else None
        self.btn_download     = _nav("download", "下载助手") if self._page_enabled("download") else None
        self.btn_region_rec   = _nav("region_rec", "区域录屏") if self._page_enabled("region_rec") else None
        # 工具 · 小偏门（原「实用工具」合页拆成三个单页）
        self.btn_ratio        = _nav("ratio", "比例计算") if self._page_enabled("ratio") else None
        self.btn_tz_fx        = _nav("tz_fx", "时区汇率") if self._page_enabled("tz_fx") else None
        self.btn_yun          = _nav("yun", "中转站") if self._page_enabled("yun") else None

        # 侧栏顺序：置顶常用 → 助手 → 工具·小偏门
        self.side_btns = [
            b for b in (
                getattr(self, "btn_fast", None),
                getattr(self, "btn_download", None),
                getattr(self, "btn_boot", None),
                getattr(self, "btn_paste", None), getattr(self, "btn_img_proc", None),
                getattr(self, "btn_media", None),
                getattr(self, "btn_text_edit", None), getattr(self, "btn_google_translate", None),
                getattr(self, "btn_custom_keys", None),
                getattr(self, "btn_quick_input", None),
                getattr(self, "btn_prompt", None),
                getattr(self, "btn_yun", None),
                getattr(self, "btn_points", None), getattr(self, "btn_sub_usage", None),
                getattr(self, "btn_shot", None),
                getattr(self, "btn_region_rec", None),
                getattr(self, "btn_ratio", None),
                getattr(self, "btn_tz_fx", None),
            )
            if b is not None
        ]

        # 侧栏开关（浮动叠在菜单右侧）：品质滑动开关，色系对齐菜单图标
        # 速存绿 #22C55E · 截图/预下载青蓝 #06B6D4（与 side_nav_icons 一致）
        # 视频/图集「自动下载」开关已移除 → 改为页签条数 + 空闲自动开跑
        self.led_fast = SideToggleSwitch(on_color="#22C55E", parent=self.side_wrap) if self._page_enabled("fast") else None
        self.led_quick = SideToggleSwitch(on_color="#3B82F6", parent=self.side_wrap) if self._page_enabled("quick_input") else None
        if self.led_quick:
            self.led_quick.setToolTip("跨应用急速输入 · Alt＋·")
            self.led_quick.setAccessibleName("跨应用急速输入")
        self.led_shot = SideToggleSwitch(on_color="#06B6D4", parent=self.side_wrap) if self._page_enabled("shot") else None
        for btn, led in ((self.btn_quick_input, self.led_quick),
                         (self.btn_fast, self.led_fast), (self.btn_shot, self.led_shot)):
            if btn is not None and led is not None:
                update_icon = lambda on, b=btn: self._sync_nav_icon(b, on)
                led.indicatorChanged.connect(update_icon)
                led.toggled.connect(update_icon)
                update_icon(led.isChecked())
        self.led_video_auto = None
        self.led_gallery_auto = None
        # 下载助手右侧「预N」角标（视频+音频+图集合计，0 条隐藏）
        self.badge_pre_download = (
            SidePreDlBadge(parent=self.side_wrap, prefix="预")
            if self._page_enabled("download") else None
        )
        self.badge_batch_download = (
            SidePreDlBadge(
                parent=self.side_wrap, prefix="批",
                object_name="SideBatchBadge",
            )
            if self._page_enabled("download") else None
        )
        if self.badge_batch_download is not None:
            self.badge_batch_download.setToolTip("批处理剩余条数")
        self.led_region_rec = (
            SideToggleSwitch(on_color="#EF4444", parent=self.side_wrap)
            if self._page_enabled("region_rec") else None
        )
        if self.led_region_rec is not None:
            self.led_region_rec.setAccessibleName("区域录屏")
            self.led_region_rec.setToolTip("选择录屏区域，确认后开始录制")
            self.led_region_rec.clicked.connect(self._toggle_region_recording)

        # 侧栏剪贴板归属：粘贴助手 / 游戏大脑（互斥，默认无）
        self._clipboard_owner = ""
        self.clip_owner_paste = (
            SidePasteSwitch(parent=self.side_wrap, on_color="#FACC15")
            if self._page_enabled("paste") else None
        )
        self.clip_owner_gamebrain = (
            SideClipboardOwnerSlot(parent=self.side_wrap, owner_key="gamebrain", on_color=_CLIP_OWNER_ON_COLOR)
            if self._page_enabled("gamebrain") else None
        )
        for _slot, _owner, _tip in (
            (self.clip_owner_paste, "paste", "将复制的文本和静默复制选区记入粘贴助手的剪贴板"),
            (self.clip_owner_gamebrain, "gamebrain", "剪贴板归属：游戏大脑"),
        ):
            if _slot is not None:
                _slot.setToolTip(_tip)
                _slot.setAccessibleName(_tip)
                _slot._tip_normal = _tip
                _slot.clicked.connect(
                    lambda _=False, k=_owner: self._on_clipboard_owner_clicked(k)
                )

        # 右侧给滑动开关留空
        for _b, _k in (
            (getattr(self, "btn_fast", None), "fast"),
            (getattr(self, "btn_quick_input", None), "quick_input"),
            (getattr(self, "btn_shot", None), "shot"),
            (self.btn_region_rec, "region_rec"),
            (self.btn_paste, "paste"),
        ):
            if _b is not None and self._page_enabled(_k):
                _b.setProperty("hasLed", True)
                _b.style().unpolish(_b)
                _b.style().polish(_b)
        # 「预」开关叠在底栏「系统总览」右侧
        # 视频/图集：右侧给「预N」角标留空
        if getattr(self, "btn_download", None) is not None:
            self.btn_download.setProperty("hasPreBadge", True)
            self.btn_download.style().unpolish(self.btn_download)
            self.btn_download.style().polish(self.btn_download)
        if getattr(self, "btn_gamebrain", None) is not None:
            self.btn_gamebrain.setProperty("hasClipOwner", True)
            self.btn_gamebrain.style().unpolish(self.btn_gamebrain)
            self.btn_gamebrain.style().polish(self.btn_gamebrain)

        # ── 导航列表：统一滚动容器（支持拖拽排序）────────────────────────
        # 「下载助手」底边进度线：视频 / 音频 / 图集共用一条
        self.download_side_prog = SideProgressLine(self.side_wrap) if self._page_enabled("download") else None
        self._download_prog = {
            "video": (False, 0, ""),
            "audio": (False, 0, ""),
            "gallery": (False, 0, ""),
        }

        self.nav_scroll = SideNavScrollArea()
        self.nav_scroll.setObjectName("SideNavScroll")
        self.nav_scroll.setFrameShape(QFrame.NoFrame)
        self.nav_scroll.setWidgetResizable(True)
        # 上下 20px 按钮替代本区垂直滚动条
        self.nav_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav_scroll.setStyleSheet(
            "QScrollArea#SideNavScroll{background:transparent;border:none;}"
            "QScrollArea#SideNavScroll > QWidget > QWidget{background:transparent;}"
        )
        self.nav_container = QWidget()
        self.nav_container.setObjectName("SideNavContainer")
        self.nav_layout = QVBoxLayout(self.nav_container)
        self.nav_layout.setContentsMargins(0, 0, 0, 0)
        self.nav_layout.setSpacing(4)
        self.nav_scroll.setWidget(self.nav_container)
        self.nav_scroll.verticalScrollBar().valueChanged.connect(self._reposition_leds)
        self.nav_scroll.verticalScrollBar().valueChanged.connect(self._sync_nav_scroll_btns)
        self.nav_scroll.verticalScrollBar().rangeChanged.connect(
            lambda *_: self._sync_nav_scroll_btns()
        )
        self.nav_scroll.installEventFilter(self)
        try:
            self.nav_scroll.viewport().installEventFilter(self)
        except Exception:
            pass
        try:
            self.nav_scroll.verticalScrollBar().setSingleStep(_NAV_WHEEL_STEP)
            self.nav_scroll.verticalScrollBar().installEventFilter(self)
        except Exception:
            pass
        self._nav_align_timer = QTimer(self)
        self._nav_align_timer.setSingleShot(True)
        self._nav_align_timer.timeout.connect(self._reposition_leds)
        self.nav_container.installEventFilter(self)
        self._nav_wheel_last_t = 0.0
        # 菜单上的开关/角标/进度线挂到视口里，跟着按钮一起被裁切
        self._reparent_nav_overlays()

        self.btn_nav_up = SideNavScrollBtn("up", self.side_wrap)
        self.btn_nav_down = SideNavScrollBtn("down", self.side_wrap)
        self.btn_nav_up.clicked.connect(lambda: self._nudge_nav_scroll(-1))
        self.btn_nav_down.clicked.connect(lambda: self._nudge_nav_scroll(1))
        self.btn_nav_up.installEventFilter(self)
        self.btn_nav_down.installEventFilter(self)
        # 菜单项少，上下翻页条先藏起来，不占高度。滚轮仍然可以翻菜单。
        self.btn_nav_up.hide()
        self.btn_nav_down.hide()

        side.addWidget(self.btn_nav_up)
        side.addWidget(self.nav_scroll, 1)
        side.addWidget(self.btn_nav_down)

        self._build_side_headers()
        try:
            theme.changed.connect(self._restyle_side_headers)
        except Exception:
            pass
        self._side_order = self._default_side_order()
        self._normalize_locked_side_order()
        self.side_btns = [b for b in (self._btn_for_key(k) for k in self._side_order) if b is not None]
        self._side_drag = _SideNavDragHandler(self)
        for b in self.side_btns:
            if b is None:
                continue
            # 锁定项仍安装 filter（用于拦截拖拽），但不会进入拖拽态
            self._side_drag.install(b)
        self._rebuild_nav()
        self._style_sidebar_extras()
        self._sync_nav_scroll_btns()

        # 底栏：系统总览 + 主题切换 —— 固定在侧栏底部，不参与拖拽排序
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        foot.setSpacing(2)
        self.btn_overview = SideMenuButton("系统总览")
        self.btn_overview.setObjectName("SideFootBtn")
        self.btn_overview.setCursor(Qt.PointingHandCursor)
        self.btn_overview.setFlat(True)
        self.btn_overview.setStyleSheet("")
        self.btn_overview.setFocusPolicy(Qt.NoFocus)
        try:
            self.btn_overview.setIcon(paint_side_nav_icon("overview", 18))
            self.btn_overview.setIconSize(QSize(18, 18))
        except Exception:
            self.btn_overview.setText("系统总览")
        self.btn_overview.style().unpolish(self.btn_overview)
        self.btn_overview.style().polish(self.btn_overview)
        self.btn_overview.clicked.connect(lambda: self._on_side_page_clicked("overview"))
        foot.addWidget(self.btn_overview, 1, Qt.AlignVCenter)
        # 旧「配置」按钮位已改成系统总览；保留别名以免其它代码还引用 btn_settings
        self.btn_settings = self.btn_overview

        # 与默认主题一致：深色显示 ☀（点一下切浅色），浅色显示 🌙
        self.btn_theme = QPushButton("☀" if not self.is_light_theme else "🌙")
        self.btn_theme.setObjectName("SideThemeBtn")
        self.btn_theme.setCursor(Qt.PointingHandCursor)
        self.btn_theme.setFlat(False)   # flat 在 Windows 上易吃掉样式/裁切图标
        self.btn_theme.clicked.connect(self._toggle_theme)
        foot.addWidget(self.btn_theme, 0, Qt.AlignRight | Qt.AlignVCenter)
        side.addLayout(foot)
        self._hovered_side_button = None
        self.side_wrap.setAttribute(Qt.WA_Hover, True)
        self.side_wrap.installEventFilter(self)
        self._apply_chrome_metrics()
        self._reposition_leds()

        # 开关 / 进度线 / 录屏圆标父级已是 side_wrap
        for _led in (
            getattr(self, "led_quick", None),
            getattr(self, "led_fast", None),
            getattr(self, "led_shot", None),
            getattr(self, "led_region_rec", None),
        ):
            if _led is not None:
                _led.raise_()
        for _prog in (
            getattr(self, "download_side_prog", None),
        ):
            if _prog is not None:
                _prog.raise_()

        # ── 右侧主内容卡片 ─────────────────────────────────────
        content_wrap = QWidget()
        content_wrap.setObjectName("ContentRoot")
        content_wrap.setCursor(Qt.ArrowCursor)
        content_wrap.setAttribute(Qt.WA_StyledBackground, True)

        content_layout = QVBoxLayout(content_wrap)
        content_layout.setContentsMargins(18, 14, 16, 12)
        content_layout.setSpacing(8)

        # 顶栏：页面标题 + 搜索提示 + 外链
        self.theme_bar = DragBar()
        self.theme_bar.setObjectName("ThemeBar")
        self.theme_bar.setAttribute(Qt.WA_StyledBackground, True)
        theme_h = QHBoxLayout(self.theme_bar)
        theme_h.setContentsMargins(0, 0, 0, 4)
        theme_h.setSpacing(6)

        self.top_title = HeaderTitle("系统总览")
        self.top_title.setObjectName("PageTitle")
        theme_h.addWidget(self.top_title, 0, Qt.AlignVCenter)
        theme_h.addStretch(1)

        self.btn_github = HeaderButton("GitHub")
        self.btn_github.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/hbb009")))
        self.btn_clock = HeaderButton("时钟")
        self.btn_clock.clicked.connect(self._goto_clock_page)
        self.btn_bubble = HeaderButton("泡泡")
        self.btn_bubble.clicked.connect(self._toggle_cursor_toast)
        self.led_pre_dl = HeaderPreDownload()
        self.led_pre_dl.setToolTip("自动预下载，与下载助手同步")
        self._header_link_btns = (self.btn_github, self.btn_clock, self.btn_bubble, self.led_pre_dl)
        for button in self._header_link_btns:
            button.setObjectName("LinkIcon")
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(button.styleSheet() +
                                 "QPushButton#LinkIcon {font-size:13px; font-weight:600; padding:0;}")
            theme_h.addWidget(button, 0, Qt.AlignVCenter)
        self.window_controls = TitleStrip(self)
        theme_h.addWidget(self.window_controls, 0, Qt.AlignVCenter)
        self._cursor_toast_on = True
        self._refresh_bubble_header_icon()
        # 顶栏建完后统一按钮尺寸与图标
        self._apply_chrome_metrics()

        content_layout.addWidget(self.theme_bar, 0)
        content_layout.addWidget(self.stack, 1)
        self.stack.currentChanged.connect(self._update_content_bottom_margin)
        self.stack.currentChanged.connect(self._clear_shortcut_origin)

        # 兼容旧代码引用（隐藏顶栏）
        self.topbar = QWidget()
        self.topbar.setVisible(False)
        self.topbar.setMaximumHeight(0)

        outer.addWidget(self.side_wrap, 0)
        outer.addWidget(content_wrap, 1)

        # ======= 页面：先只建系统总览，其余用到再创建 =======
        self._prefs_wired = set()
        for key, attr in _NAV_BTN_ATTR.items():
            btn = getattr(self, attr, None)
            if btn is None or not self._page_enabled(key):
                continue
            btn.clicked.connect(lambda _=False, k=key: self._on_side_page_clicked(k))

        try:
            self._ensure_page("overview")
        except Exception:
            log.exception("系统总览构造失败")
            raise
        self.stack.setCurrentWidget(self.page_overview)
        self._highlight(self.btn_overview)
        self.top_title.setText("系统总览")

        if self._page_enabled("fast") and self.led_fast is not None:
            self.led_fast.clicked.connect(self._toggle_fast_led)
        if self._page_enabled("shot") and self.led_shot is not None:
            self.led_shot.clicked.connect(self._toggle_shot_led)
        if getattr(self, "led_pre_dl", None) is not None:
            self.led_pre_dl.clicked.connect(self._on_side_pre_dl_clicked)

        self._setup_pre_download()

        self._clipboard_history = QStandardItemModel(self)
        self._clipboard_last_sequence = 0
        self._clipboard_whitelist_enabled = False
        self._clipboard_auto_pending = deque()
        self._clipboard_auto_timer = QTimer(self)
        self._clipboard_auto_timer.setInterval(0)
        self._clipboard_auto_timer.timeout.connect(self._process_global_clipboard_auto)
        try:
            QApplication.clipboard().dataChanged.connect(self._on_global_clipboard_changed)
        except Exception:
            log.exception("接入全局剪贴板监听失败")

        # F7「静默复制」：按侧栏复制归属推送前台选区（原游戏大脑「开工」热键改挂于此）
        # 开关存 clipboard_auto.silent_copy（默认开）；读档后 _apply_silent_copy_from_prefs 再对齐
        from utils.hotkey_manager import HotkeyManager
        self.hotkey_manager = HotkeyManager(self)
        self._silent_copy_on = True
        self._f7_sel_suppress = 0
        self._f7_sel_owner_snap = ""
        self._f7_hotkey = F7SelectionHotkey(self)
        self._f7_hotkey.fired.connect(self._on_f7_selection_push)
        self._quick_system = None
        if sys.platform == "win32" and self._page_enabled("quick_input"):
            from utils.quick_input_system import QuickInputSystem
            self._quick_system = QuickInputSystem(self)
            self.led_quick.clicked.connect(self._quick_system.toggle)
            self._quick_system.active_changed.connect(self.led_quick.setChecked)
        self._sel_capture = SelectionCapture(self)
        self._sel_capture.set_suppress_hooks(
            self._begin_f7_sel_suppress, self._end_f7_sel_suppress
        )
        self._sel_capture.captured.connect(self._on_f7_selection_captured)
        self._sel_capture.failed.connect(self._on_f7_selection_failed)

        self._prefs_timer = QTimer(self)
        self._prefs_timer.setSingleShot(True)
        self._prefs_saved.connect(self._on_prefs_saved, Qt.QueuedConnection)
        self._prefs_timer.timeout.connect(self._queue_user_prefs)
        self._wire_user_prefs_autosave()
        self._load_user_prefs()
        from utils.app_paths import needs_public_save_setup
        if needs_public_save_setup(self._user_prefs):
            self.page_overview.show_save_downloads()
        try:
            self.page_overview.on_enter()
        except Exception:
            log.exception("系统总览 on_enter 失败")

        log.info("主窗口外壳就绪 pages=%s", self.stack.count())
        self._pending_nav_seq = 0
        self._idle_prebuild_started = False
        self._idle_prebuild_keys = []
        self._closing = False
        self._deferred_page_keys = [
            k for k in _HOTKEY_PAGE_KEYS if self._page_enabled(k)
        ]
        self._yun_station_ready.connect(self._on_yun_station_ready)
        QTimer.singleShot(0, self._deferred_page_step)
        QTimer.singleShot(0, self._boot_yun_station)

        self._clock_idle = ClockIdleController.install(
            self, section_of_key=_IDLE_SECTION_MAP,
        )


    def _ensure_page(self, key: str):
        """导入并创建页面。已经创建过则直接返回。"""
        if key in _DOWNLOAD_CHILD_ATTR:
            host = self._ensure_page("download")
            if host is None:
                return None
            return getattr(host, _DOWNLOAD_CHILD_ATTR[key], None)
        spec = _PAGE_LOADERS.get(key)
        if spec is None:
            return None
        if key != "clock" and not self._page_enabled(key):
            return None
        mod_name, cls_name, attr = spec
        page = getattr(self, attr, None)
        if page is not None:
            return page
        t0 = time.perf_counter()
        import importlib
        mod = importlib.import_module(mod_name)
        page = getattr(mod, cls_name)()
        setattr(self, attr, page)
        if key == "download":
            self.page_douyin = getattr(page, "page_video", None)
            self.page_audio = getattr(page, "page_audio", None)
            self.page_gallery = getattr(page, "page_gallery", None)
        page.setAttribute(Qt.WA_StyledBackground, True)
        if key == "media":
            page.setObjectName("VideoTabWidget")
            page.setTabBar(CenteredTabBar())
            # 页面挂入已显示的主窗口前先应用分段按钮样式，避免首帧沿用系统页签。
            self._refresh_media_theme()
            theme.changed.connect(self._refresh_media_theme)
        elif key != "download" and (key not in _MEDIA_TABS or not page.objectName()):
            page.setObjectName("PageRoot")
        if key in _MEDIA_TABS:
            host = self._ensure_page("media")
            slot = host.widget(list(_MEDIA_TABS).index(key))
            slot.layout().addWidget(page)
        elif key != "marks":  # 网站集由开机员的内页承载。
            self.stack.addWidget(page)
        if key == "media":
            for child_key, label in _MEDIA_TABS.items():
                slot = QWidget()
                slot.setObjectName(child_key)
                slot.setProperty("mediaTabSurface", True)
                slot.setAttribute(Qt.WA_StyledBackground, True)
                QVBoxLayout(slot).setContentsMargins(0, 0, 0, 0)
                page.addTab(slot, label)
        if key == "boot":
            page.attach_marks(self._ensure_page("marks"))
        self._wire_page(key, page)
        self._apply_page_settings(key, page)
        if key == "media":
            page.currentChanged.connect(lambda _: self._enter_media_tab())
        if key in ("boot", "marks", "paste", "img_proc", "media", "points", "ratio",
                   "prompt", "text_edit", "custom_keys", "yun", "tz_fx", "sub_usage") or key in _MEDIA_TABS:
            from styles.tool_pages import install_tool_design
            install_tool_design(page, key)
        # 页面就绪后，按恢复后的实际状态同步侧栏开关。
        if key == "fast":
            self._sync_fast_led()
        elif key == "shot":
            try:
                self.led_shot.setChecked(page.checkbox_enable.isChecked())
            except Exception:
                log.exception("同步截图侧栏开关失败")
        elif key in ("paste", "gamebrain"):
            # 页面晚建：按当前归属立刻下发（粘贴页可能已在热键预建）
            try:
                self._apply_clipboard_owner_to_pages(sync_now=False)
            except Exception:
                log.exception("页面创建后下发剪贴板归属失败 key=%s", key)
        log.info("创建页面 %s %.0fms", key, (time.perf_counter() - t0) * 1000)
        return page

    def _wire_page(self, key: str, page):
        """页面创建后接回调。只做一次。"""
        try:
            if key == "overview":
                page.set_main_window(self)
                self.page_about = getattr(page, "about_section", None)
            elif key == "paste":
                page.capture_switch.clicked.connect(lambda _: self._on_clipboard_owner_clicked("paste"))
                page.clipboard_history.setModel(self._clipboard_history)
                page.clipboard_history.clicked.connect(self._copy_history_record)
                try:
                    page._history_delegate.deleteRequested.connect(self._delete_paste_clipboard_record)
                except Exception:
                    log.exception("接线复制记录删除失败")
                QTimer.singleShot(0, self._scroll_paste_clipboard_history)
            elif key == "fast":
                page.background_enabled_changed.connect(self._sync_fast_led)
                page.request_show.connect(
                    lambda: self._auto_switch(
                        self.stack.indexOf(self.page_fast), self.btn_fast))
                page.record_mode_toggled_sig.connect(self._on_record_mode_toggled)
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key == "img_proc":
                page.open_station_requested.connect(lambda: self._open_page("yun"))
                picker = getattr(self.page_overview, "color_pick_card", None)
                if picker is not None:
                    page.attach_color_picker(picker)
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key == "video_proc":
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key == "voice":
                page.set_goto_paste_callback(self._voice_goto_paste)
                if getattr(self, "page_text_editor", None) is not None:
                    page.set_goto_editor_callback(self._goto_text_editor)
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key == "auk":
                # 音频处理容器：AUK / CosVoice3 两页签，偏好统一存 voice_clone 段
                cos = getattr(page, "page_cosvoice3", None)
                cb = getattr(cos, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key == "quick_input":
                page.append_requested.connect(self._move_quick_input_text)
                page.system_switch.clicked.connect(self.led_quick.click)
                self.led_quick.toggled.connect(page.set_system_mode)
                page.set_system_mode(self.led_quick.isChecked())
            elif key == "google_translate":
                page.append_requested.connect(lambda text: self._goto_text_editor(text, append=True))
            elif key == "custom_keys":
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key == "text_edit":
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
                voice = getattr(self, "page_voice", None)
                if voice is not None:
                    voice.set_goto_editor_callback(self._goto_text_editor)
            elif key == "prompt":
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key == "shot":
                page.set_goto_shot_callback(self._goto_shot_page)
                page.checkbox_enable.toggled.connect(
                    lambda checked: self.led_shot.setChecked(checked))
            elif key == "download":
                page.install_download_controls(self._ensure_page("fast"), self)
                video = getattr(page, "page_video", None)
                audio = getattr(page, "page_audio", None)
                gallery = getattr(page, "page_gallery", None)
                if video is not None:
                    video.nav_progress.connect(self._on_video_nav_progress)
                    try:
                        video.nav_progress.connect(self._on_pre_dl_nav_progress)
                    except Exception:
                        log.exception("接入视频预下载进度失败")
                if audio is not None:
                    audio.nav_progress.connect(self._on_audio_nav_progress)
                    sub = getattr(audio, "page_qishui", None)
                    sig = getattr(sub, "nav_progress", None) if sub is not None else None
                    if sig is not None:
                        try:
                            sig.connect(
                                lambda a, p, c: self._on_pre_dl_nav_progress_plat(
                                    "qishui", a, p, c
                                )
                            )
                        except Exception:
                            log.exception("接入汽水预下载进度失败")
                if gallery is not None:
                    gallery.nav_progress.connect(self._on_gallery_nav_progress)
                    for attr, plat in (
                        ("page_eh", "ehentai"),
                        ("page_pixiv", "pixiv"),
                        ("page_hitomi", "hitomi"),
                        ("page_nhentai", "nhentai"),
                    ):
                        sub = getattr(gallery, attr, None)
                        sig = getattr(sub, "nav_progress", None) if sub is not None else None
                        if sig is not None:
                            try:
                                sig.connect(
                                    lambda a, p, c, _plat=plat: self._on_pre_dl_nav_progress_plat(
                                        _plat, a, p, c))
                            except Exception:
                                log.exception("接入图集预下载进度失败 plat=%s", plat)
                self._wire_pre_dl_cancel_buttons()
                try:
                    page.section_changed.connect(lambda *_: self._paint_download_side_prog())
                except Exception:
                    log.exception("接入下载助手分页进度失败")
                try:
                    self._refresh_pre_dl_panels()
                    self.refresh_batch_badges()
                except Exception:
                    log.exception("下载助手创建后刷新预下载条数失败")
            elif key == "region_rec":
                page.set_main_window(self)
                page.set_goto_page_callback(self._goto_region_rec_page)
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
                page.recording_changed.connect(self._on_region_rec_recording)
            elif key == "clock":
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
            elif key in ("tz_fx", "sub_usage", "boot", "marks"):
                cb = getattr(page, "set_prefs_dirty_callback", None)
                if callable(cb):
                    cb(self._schedule_save_user_prefs)
        except Exception:
            log.exception("接线页面失败 key=%s", key)
        try:
            self._bind_sub_page_memory(key, page)
        except Exception:
            log.exception("记录子分页接线失败 key=%s", key)
        self._wire_user_prefs_autosave()

    def _apply_page_settings(self, key: str, page=None):
        """把已加载的 user.txt 写进这一页。页面还没建时跳过。"""
        prefs = getattr(self, "_user_prefs", None)
        if not isinstance(prefs, dict):
            return
        if page is None:
            spec = _PAGE_LOADERS.get(key)
            page = getattr(self, spec[2], None) if spec else None
        if page is None:
            return
        try:
            if key == "fast":
                page.apply_settings(prefs.get("fast_save") or {})
            elif key == "shot":
                page.apply_settings(prefs.get("screenshot") or {})
            elif key == "region_rec":
                rr = dict(prefs.get("region_record") or {})
                derived = _usable_or_derived_save_path(
                    prefs, rr.get("save_path"), "RegionRecord")
                if derived != (rr.get("save_path") or "").strip().replace("\\", "/"):
                    rr["save_path"] = derived
                    prefs["region_record"] = rr
                page.apply_settings(rr)
            elif key == "video_proc" and hasattr(page, "apply_settings"):
                page.apply_settings(prefs.get("video_proc") or {})
                if hasattr(page, "apply_dir_link"):
                    page.apply_dir_link(prefs.get("dir_link") or {})
            elif key == "img_proc":
                ip = dict(prefs.get("image_proc") or {})
                derived = _usable_or_derived_save_path(
                    prefs, ip.get("save_path"), "ImageProc")
                if derived != (ip.get("save_path") or "").strip().replace("\\", "/"):
                    ip["save_path"] = derived
                    prefs["image_proc"] = ip
                page.apply_settings(ip)
            elif key == "download":
                video = getattr(page, "page_video", None)
                if video is not None and hasattr(video, "apply_settings"):
                    video.apply_settings(prefs.get("video") or {})
                audio = getattr(page, "page_audio", None)
                if audio is not None and hasattr(audio, "apply_settings"):
                    audio.apply_settings(prefs.get("audio") or {})
                gal = getattr(page, "page_gallery", None)
                if gal is not None and hasattr(gal, "apply_settings"):
                    gal.apply_settings(prefs.get("gallery") or {})
                    pixiv = getattr(gal, "page_pixiv", None)
                    if pixiv is not None and hasattr(pixiv, "apply_settings"):
                        pixiv.apply_settings(prefs.get("gallery_pixiv") or {})
            elif key == "points":
                page.apply_settings(prefs.get("points_calc") or {})
            elif key == "sub_usage":
                page.apply_settings(prefs.get("sub_usage") or {})
            elif key == "voice":
                page.apply_settings(prefs.get("voice_input") or {})
            elif key == "auk":
                # 音频处理：CosVoice3 页签用同一份 voice_clone 段
                page.apply_settings(prefs.get("voice_clone") or {})
            elif key == "text_edit":
                page.apply_settings(prefs.get("text_editor") or {})
                if hasattr(page, "apply_check_dup_settings"):
                    page.apply_check_dup_settings(prefs.get("fast_save") or {})
            elif key == "custom_keys" and hasattr(page, "apply_settings"):
                page.apply_settings(prefs.get("custom_keys") or {})

            elif key == "prompt" and hasattr(page, "apply_settings"):
                page.apply_settings(
                    prefs.get("prompt_editor") or {},
                    prefs.get("female_char") or {},
                )
            elif key == "clock" and hasattr(page, "apply_settings"):
                page.apply_settings(prefs.get("clock") or {})
            elif key == "tz_fx" and hasattr(page, "apply_settings"):
                page.apply_settings(prefs.get("timezone_fx") or {})
            elif key == "boot" and hasattr(page, "apply_settings"):
                page.apply_settings(prefs.get("boot") or {})
            elif key == "marks" and hasattr(page, "apply_settings"):
                page.apply_settings(prefs.get("marks") or {})
            elif key == "overview" and hasattr(page, "reload_from_prefs"):
                page.reload_from_prefs()
                about = getattr(self, "page_about", None)
                if about is not None and hasattr(about, "reload_from_prefs"):
                    about.reload_from_prefs()
        except Exception:
            log.exception("恢复页面设置失败 key=%s", key)
        try:
            self._restore_sub_page_memory(key, page)
        except Exception:
            log.exception("恢复子分页失败 key=%s", key)

    def _refresh_media_theme(self, *_):
        self.page_media.setStyleSheet(button_tab_qss() + (
            'QWidget[mediaTabSurface="true"]{background:transparent;border:none;}'
        ))

    def _enter_media_tab(self):
        host = self.page_media
        key = host.currentWidget().objectName()
        child = self._ensure_page(key)
        if key == "auk":
            child.on_enter()

    def _on_side_page_clicked(self, key: str):
        """只过滤主菜单重复激活，快捷键和程序内部跳转仍可调用页面入口。"""
        if self._record_home_lock is not None:
            return
        spec = _PAGE_LOADERS.get(key)
        target = getattr(self, spec[2], None) if spec is not None else None
        current = self.stack.currentWidget()
        if current is not None and target is not None and current is target:
            return
        # 页面尚未创建时，先立刻点亮侧栏按钮，再在下一帧建页，避免点击后毫无反馈地卡顿。
        if target is None and key != "overview":
            self._pending_nav_seq = getattr(self, "_pending_nav_seq", 0) + 1
            seq = self._pending_nav_seq
            btn = getattr(self, _NAV_BTN_ATTR.get(key, ""), None)
            if btn is not None:
                self._highlight(btn)
                btn.repaint()
            QTimer.singleShot(0, lambda s=seq, k=key: self._finish_side_page_click(s, k))
            return
        self._pending_nav_seq = getattr(self, "_pending_nav_seq", 0) + 1
        if key == "download":
            self.open_download("home")
        elif key == "overview":
            self._goto_overview_page()
        else:
            self._open_page(key)

    def _finish_side_page_click(self, seq: int, key: str):
        if seq != getattr(self, "_pending_nav_seq", 0):
            return
        if self._record_home_lock is not None or getattr(self, "_closing", False):
            return
        if key == "download":
            self.open_download("home")
        elif key == "overview":
            self._goto_overview_page()
        else:
            self._open_page(key)

    def _open_page(self, key: str):
        """侧栏点进某页：没有就现建，图片处理这时才做缩略图。"""
        if self._record_home_lock is not None:
            return
        if key == "marks":
            self._ensure_page("boot").tabs.setCurrentIndex(1)
            key = "boot"
        if key in _MEDIA_TABS:
            host = self._ensure_page("media")
            host.setCurrentIndex(list(_MEDIA_TABS).index(key))
            key = "media"
        page = self._ensure_page(key)
        if page is None:
            return
        btn = getattr(self, _NAV_BTN_ATTR.get(key, ""), None)
        try:
            self._switch(self.stack.indexOf(page), btn)
        except Exception:
            log.exception("打开页面失败 key=%s", key)
            return
        try:
            if key == "img_proc" and hasattr(page, "ensure_output_preview"):
                page.ensure_output_preview()
            elif key == "media":
                self._enter_media_tab()
            elif key in ("prompt", "google_translate", "tz_fx", "yun", "region_rec", "overview", "boot", "marks"):
                if hasattr(page, "on_enter"):
                    page.on_enter()
            elif key == "paste":
                QTimer.singleShot(0, self._scroll_paste_clipboard_history)
        except Exception:
            log.exception("页面进入回调失败 key=%s", key)

    def _boot_yun_station(self):
        """程序打开后就拉起本机中转站，手机可以扫码。电脑之间仍要手动创建或加入。"""
        import threading

        def run():
            ok = False
            try:
                from utils import yun_host
                t0 = time.perf_counter()
                info = yun_host.ensure()
                t1 = time.perf_counter()
                ok = bool(isinstance(info, dict) and info.get("ok"))
                if ok:
                    yun_host.warm_station()
                log.info(
                    "中转站后台启动 ensure=%.0fms warm=%.0fms ok=%s",
                    (t1 - t0) * 1000, (time.perf_counter() - t1) * 1000, ok,
                )
            except Exception:
                log.exception("打开程序时启动中转站失败")
            if ok:
                self._yun_station_ready.emit()

        threading.Thread(target=run, name="yun-boot", daemon=True).start()
        # 页面骨架不等中转站：热键页建完、界面空闲后就先建好（不切换过去）
        self._prebuild_yun_page()

    def _on_yun_station_ready(self):
        """中转站后台启动完成：页面已建好就立刻用缓存填上名字和二维码。"""
        page = getattr(self, "page_yun", None)
        if page is None:
            return
        try:
            fn = getattr(page, "_apply_station_cache", None)
            if callable(fn):
                fn()
        except Exception:
            log.exception("中转站就绪后填充页面失败")

    def _prebuild_yun_page(self):
        """等启动期的热键页都建完、界面空闲后，再在主线程预创建页面。不切换过去。"""
        self._yun_prebuild_tries = 0
        QTimer.singleShot(300, self._prebuild_yun_step)

    def _prebuild_yun_step(self):
        try:
            if not self._page_enabled("yun"):
                return
            if getattr(self, "_deferred_page_keys", None) and self._yun_prebuild_tries < 40:
                self._yun_prebuild_tries += 1
                QTimer.singleShot(150, self._prebuild_yun_step)
                return
            t0 = time.perf_counter()
            page = self._ensure_page("yun")
            if page is None:
                return
            QTimer.singleShot(0, lambda p=page, t=t0: self._finish_yun_prebuild(p, t))
        except Exception:
            log.exception("预创建中转站页面失败")

    def _finish_yun_prebuild(self, page, t0):
        """页面已建好：下一个事件循环里把样式一次铺好，并用缓存直接填上名字和二维码。"""
        try:
            from PyQt5.QtWidgets import QWidget as _QW
            for child in page.findChildren(_QW):
                child.ensurePolished()
            page.ensurePolished()
            fn = getattr(page, "_apply_station_cache", None)
            if callable(fn):
                fn()
            log.info("中转站预创建完成 %.0fms", (time.perf_counter() - t0) * 1000)
        except Exception:
            log.exception("中转站预创建收尾失败")
        self._start_idle_prebuild_pages()

    def _start_idle_prebuild_pages(self):
        """热键页与中转站完成后，空闲时逐个预创建首开较慢的常用页面。"""
        if getattr(self, "_idle_prebuild_started", False) or getattr(self, "_closing", False):
            return
        self._idle_prebuild_started = True
        self._idle_prebuild_keys = [
            k for k in _IDLE_PREBUILD_PAGE_KEYS if self._page_enabled(k)
        ]
        if self._idle_prebuild_keys:
            QTimer.singleShot(1200, self._idle_prebuild_step)

    def _idle_prebuild_step(self):
        if getattr(self, "_closing", False):
            return
        keys = getattr(self, "_idle_prebuild_keys", None) or []
        while keys:
            key = keys.pop(0)
            spec = _PAGE_LOADERS.get(key)
            if spec is not None and getattr(self, spec[2], None) is not None:
                continue
            try:
                self._ensure_page(key)
            except Exception:
                log.exception("空闲预创建页面失败 key=%s", key)
            if keys:
                QTimer.singleShot(1200, self._idle_prebuild_step)
            return

    def _deferred_page_step(self):
        """窗口已经显示：一次补一个热键页，避免再卡住第一帧。"""
        keys = getattr(self, "_deferred_page_keys", None) or []
        if not keys:
            self.hotkey_manager.native.sync()
            log.info("热键页已在窗口显示后就绪")
            # 只排一次轻量异步重挂（不杀进程），不堵当前事件循环
            try:
                ov = getattr(self, "page_overview", None)
                about = getattr(ov, "about_section", None) if ov is not None else None
                if about is not None:
                    sched = getattr(about, "_schedule_soft_rehang_once", None)
                    if callable(sched):
                        sched(reason="hotkey_pages_ready")
                    elif hasattr(about, "_refresh_hotkey_card"):
                        about._refresh_hotkey_card()
            except Exception:
                log.exception("热键页就绪后安排轻量重挂失败")
            if not self._page_enabled("yun"):
                self._start_idle_prebuild_pages()
            return
        key = keys.pop(0)
        try:
            self._ensure_page(key)
        except Exception:
            log.exception("延后创建页面失败 key=%s", key)
        QTimer.singleShot(0, self._deferred_page_step)

    def _end_points_record_edit(self):
        """离开积分计算页前：若正在编辑某条记录，先结束编辑。"""
        page = getattr(self, "page_points", None)
        if page is None or not getattr(page, "_editing_id", None):
            return
        try:
            page._cancel_edit()
        except Exception:
            log.exception("切页结束积分记录编辑失败")

    def open_download(self, section: str = "video", *, auto: bool = False) -> bool:
        """打开下载助手，并选中视频 / 音频 / 图集。auto 时助手页按住不切。"""
        if self._record_home_lock is not None:
            return False
        page = self._ensure_page("download")
        btn = getattr(self, "btn_download", None)
        if page is None or btn is None:
            return False
        try:
            page.show_section(section)
        except Exception:
            log.exception("切换下载助手分页失败 section=%s", section)
        idx = self.stack.indexOf(page)
        if idx < 0:
            return False
        if auto:
            return bool(self._auto_switch(idx, btn))
        self._switch(idx, btn)
        return True

    def _switch(self, index, btn):
        if self._record_home_lock is not None:
            return
        self._pending_nav_seq = getattr(self, "_pending_nav_seq", 0) + 1
        if self.stack.currentIndex() != index:
            self._end_points_record_edit()
        self.stack.setCurrentIndex(index)
        monitor = getattr(QApplication.instance(), "_ui_watchdog", None)
        if monitor:
            monitor.page = type(self.stack.currentWidget()).__name__
        self._highlight(btn)
        self.top_title.setText(self._title_for(self.stack.currentWidget()))
        # 切页后 currentWidget() 变了，_CurrentOnlyStack 的 sizeHint 也该跟着变——
        # 主动 invalidate 一下，逼 Qt 立刻重新问一遍尺寸，不等下次窗口事件才生效。
        self.stack.updateGeometry()
        # 焦点更新后再抬一次，避免菜单按钮盖住 LED。
        QTimer.singleShot(0, self._raise_side_leds)
        try:
            idle = getattr(self, "_clock_idle", None)
            if idle is not None:
                idle.arm()
        except Exception:
            pass

    def _should_hold_page(self) -> bool:
        """当前是否应按住不切：助手分区在前台时，后台任务/热键不得跳页。"""
        if self._record_home_lock is not None:
            return True
        idle = getattr(self, "_clock_idle", None)
        try:
            return bool(idle is not None and idle.should_hold_page())
        except Exception:
            return False

    def _auto_switch(self, index, btn) -> bool:
        """预下载 / 批处理等自动切页；助手页按住，返回是否真的切了。"""
        if self._should_hold_page():
            return False
        self._switch(index, btn)
        return True

    def _page_enabled(self, key: str) -> bool:
        """该页面 key 是否属于当前程序页面集合。"""
        return key in _PAGES_MAIN

    def _voice_goto_paste(self, text: str = ""):
        """语音录入页「送到粘贴助手」：切页并把文字填入内容框。"""
        try:
            self._ensure_page("paste")
            self._switch(self.stack.indexOf(self.page_paste), self.btn_paste)
            text = (text or "").strip()
            if text and hasattr(self.page_paste, "inp_content"):
                cur = self.page_paste.inp_content.toPlainText().strip()
                if cur:
                    self.page_paste.inp_content.setPlainText(cur + "\n" + text)
                else:
                    self.page_paste.inp_content.setPlainText(text)
                if hasattr(self.page_paste, "_show_hint"):
                    self.page_paste._show_hint("已填入语音内容")
        except Exception:
            log.exception("语音录入送到粘贴助手失败")

    def _goto_shot_page(self):
        """截图热键触发时切到「截图工具」（便于看记录/预览）。助手页按住不切。"""
        try:
            self._ensure_page("shot")
            self._auto_switch(self.stack.indexOf(self.page_shot), self.btn_shot)
        except Exception:
            log.exception("热键切换到截图工具页失败")

    def _move_quick_input_text(self, text):
        destination = self._ensure_page("text_edit")
        if destination is None or not hasattr(self, "btn_text_edit"):
            return
        destination.append_quick_input(text)
        self.page_quick_input.editor.clear()
        self._switch(self.stack.indexOf(destination), self.btn_text_edit)
        destination.focus_editor()

    def _goto_text_editor(self, text: str = "", append: bool = False):
        """语音录入记录卡「编辑」：切到「文本编辑」页并把内容放进编辑区。"""
        try:
            page = self._ensure_page("text_edit")
            if page is None or not hasattr(self, "btn_text_edit"):
                return
            page.load_text(str(text or ""), append=append)
            self._switch(self.stack.indexOf(page), self.btn_text_edit)
            self.page_text_editor.focus_editor()
        except Exception:
            log.exception("切到文本编辑页失败")

    def _goto_region_rec_page(self):
        """区域录屏热键触发时切到本页。助手页按住不切。"""
        try:
            self._ensure_page("region_rec")
            if self._auto_switch(self.stack.indexOf(self.page_region_rec), self.btn_region_rec):
                page = self.page_region_rec
                if hasattr(page, "on_enter"):
                    page.on_enter()
        except Exception:
            log.exception("热键切换到区域录屏页失败")

    def _clock_icon_color(self) -> str:
        on = False
        try:
            on = str(self.btn_clock.property("clockOn") or "") in ("true", "1")
        except Exception:
            pass
        if on:
            return "#FBBF24" if not self.is_light_theme else "#4F46E5"
        return "#64748b" if self.is_light_theme else "#9fb0d7"

    def _refresh_clock_header_icon(self):
        btn = getattr(self, "btn_clock", None)
        if btn is None:
            return
        try:
            btn.setIcon(paint_header_clock_icon(18, self._clock_icon_color()))
            btn.setIconSize(QSize(18, 18))
        except Exception:
            log.exception("刷新顶栏时钟图标失败")

    def is_cursor_toast_enabled(self) -> bool:
        return bool(getattr(self, "_cursor_toast_on", True))

    def _refresh_bubble_header_icon(self):
        btn = getattr(self, "btn_bubble", None)
        if btn is None:
            return
        on = self.is_cursor_toast_enabled()
        try:
            btn.setProperty("bubbleOn", "true" if on else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.setIcon(paint_header_bubble_icon(18, enabled=on))
            btn.setIconSize(QSize(18, 18))
        except Exception:
            log.exception("刷新顶栏气泡图标失败")

    def _apply_cursor_toast_enabled(self, on: bool, persist: bool = True):
        """同步顶栏按钮、全局鼠标气泡开关；persist 时写入 user.txt。"""
        on = bool(on)
        self._cursor_toast_on = on
        try:
            from utils.cursor_toast import set_cursor_toast_enabled
            set_cursor_toast_enabled(on)
        except Exception:
            log.exception("应用鼠标气泡开关失败 on=%s", on)
        self._refresh_bubble_header_icon()
        if persist:
            try:
                prefs = getattr(self, "_user_prefs", None)
                if isinstance(prefs, dict):
                    ui = prefs.setdefault("ui", {})
                    if isinstance(ui, dict):
                        ui["cursor_toast"] = on
                self._schedule_save_user_prefs()
            except Exception:
                log.exception("记录鼠标气泡开关失败")

    def _toggle_cursor_toast(self):
        self._apply_cursor_toast_enabled(not self.is_cursor_toast_enabled(), persist=True)

    def _set_clock_btn_active(self, active: bool):
        btn = getattr(self, "btn_clock", None)
        if btn is None:
            return
        try:
            state = "true" if active else "false"
            if btn.property("clockOn") == state:
                return
            btn.setProperty("clockOn", state)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            self._refresh_clock_header_icon()
        except Exception:
            pass

    def _goto_prompt_page(self):
        """侧栏「提示词」：切页并让双栏重新对齐。"""
        if self._record_home_lock is not None:
            return
        page = self._ensure_page("prompt")
        btn = getattr(self, "btn_prompt", None)
        if page is None or btn is None:
            log.warning("提示词未初始化")
            return
        try:
            self._switch(self.stack.indexOf(page), btn)
            if hasattr(page, "on_enter"):
                page.on_enter()
        except Exception:
            log.exception("切换到提示词失败")

    def _goto_clock_page(self):
        """顶栏时间图标 / 空闲超时：进入电子钟页。"""
        if self._record_home_lock is not None:
            return
        page = self._ensure_page("clock")
        if page is None:
            log.warning("电子钟页未初始化")
            return
        try:
            self._end_points_record_edit()
            self._highlight(None)
            self.stack.setCurrentWidget(page)
            self.top_title.setText("电子钟")
            self.stack.updateGeometry()
            self._set_clock_btn_active(True)
            idle = getattr(self, "_clock_idle", None)
            if idle is not None:
                idle.stop()
            if hasattr(page, "on_enter"):
                page.on_enter()
            self._raise_side_leds()
        except Exception:
            log.exception("切换到电子钟页失败")

    def _title_for(self, w: QWidget) -> str:
        if w is getattr(self, "page_overview",     None): return "系统总览"
        if w is getattr(self, "page_fast",         None): return "速存图文"
        if w is getattr(self, "page_boot",         None): return "开机员"
        if w is getattr(self, "page_marks",        None): return "网站集"
        if w is getattr(self, "page_paste",        None): return "粘贴助手"
        if w is getattr(self, "page_img_proc",     None): return "图片处理"
        if w is getattr(self, "page_media", None): return "视频音频"
        if w is getattr(self, "page_video_proc",   None): return "视频处理"
        if w is getattr(self, "page_voice",        None): return "语音录入"
        if w is getattr(self, "page_auk",          None): return "音频处理"
        if w is getattr(self, "page_quick_input", None): return "急速输入法"
        if w is getattr(self, "page_text_editor",  None): return "文本编辑"
        if w is getattr(self, "page_google_translate", None): return "Google 翻译"
        if w is getattr(self, "page_custom_keys", None): return "自定义键"
        if w is getattr(self, "page_points",       None): return "积分计算"
        if w is getattr(self, "page_sub_usage",    None): return "订阅用量"
        if w is getattr(self, "page_shot",         None): return "截图工具"
        if w is getattr(self, "page_download",     None): return "下载助手"
        if w is getattr(self, "page_ratio",       None): return "比例计算"
        if w is getattr(self, "page_tz_fx",       None): return "时区汇率"
        if w is getattr(self, "page_yun",         None): return "中转站"
        if w is getattr(self, "page_region_rec",   None): return "区域录屏"
        if w is getattr(self, "page_about",        None): return "系统总览"
        if w is getattr(self, "page_clock",        None): return "电子钟"
        if w is getattr(self, "page_prompt",       None): return "提示词"
        return "桌面助手"

    def _sync_fast_led(self, _=None):
        """侧栏开关显示后台下载的实际启用状态。"""
        if not hasattr(self, "page_fast") or not hasattr(self, "led_fast"):
            return
        enabled = self.page_fast.is_img_active()
        if self.led_fast.isChecked() != enabled:
            self.led_fast.setChecked(enabled)

    def _keep_record_home(self, *_):
        page = self._record_home_lock
        if page is not None and self.stack.currentWidget() is not page:
            self.stack.setCurrentWidget(page)

    def _on_record_mode_toggled(self, action: str):
        """记录期间只允许使用下载首页，停止后原地解锁。"""
        if action == "stopped":
            page = self._record_home_lock
            if page is None:
                return
            self._record_home_lock = None
            for widget, enabled in self._record_nav_states:
                widget.setEnabled(enabled)
            self._record_nav_states = ()
            page.set_record_home_locked(False)
            self.top_title.setText(self._title_for(page))
            return
        if action != "started" or self._record_home_lock is not None:
            return
        try:
            # 主动记录优先于助手页驻留和空闲时钟。
            if not self.open_download("home"):
                raise RuntimeError("下载助手首页不可用")
            page = self.page_download
            self._record_nav_states = tuple(
                (w, w.isEnabled()) for w in (self.side_wrap, self.btn_clock)
            )
            self._record_home_lock = page
            page.set_record_home_locked(True)
            for widget, _ in self._record_nav_states:
                widget.setEnabled(False)
            self.top_title.setText("下载助手 · 记录中" + (f"（{hkmap.shortcut('record')} 停止）" if hkmap.shortcut("record") else ""))
        except Exception:
            log.exception("无法锁定下载首页，停止本次记录")
            self.page_fast._stop_recording()

    def _toggle_fast_led(self):
        requested = self.led_fast.isChecked()
        page = self._ensure_page("fast")
        if page is not None:
            page.chk_background_image.setChecked(requested)
            self._sync_fast_led()

    def _toggle_shot_led(self):
        if self._ensure_page("shot") is not None:
            self.page_shot.checkbox_enable.setChecked(not self.page_shot.checkbox_enable.isChecked())

    # ── 预下载：全局剪贴板 → 白名单入队 ─────────────────────
    def _set_clipboard_whitelist_enabled(self, enabled: bool, *, persist: bool = True):
        self._clipboard_whitelist_enabled = bool(enabled)
        if not enabled:
            self._clipboard_auto_timer.stop()
            self._clipboard_auto_pending.clear()
        page = getattr(self, "page_download", None)
        if page is not None:
            page.whitelist_switch.setChecked(enabled)
            page.home.sync_state()
        if persist:
            prefs = getattr(self, "_user_prefs", None)
            if isinstance(prefs, dict):
                if not isinstance(prefs.get("clipboard_auto"), dict):
                    prefs["clipboard_auto"] = {}
                prefs["clipboard_auto"]["whitelist_enabled"] = bool(enabled)
            self._schedule_save_user_prefs()

    def _copy_history_record(self, index):
        page = getattr(self, "page_paste", None)
        delegate = getattr(page, "_history_delegate", None) if page is not None else None
        if delegate is not None and delegate.consume_click():
            return
        text = index.data(Qt.UserRole)
        if isinstance(text, str):
            data = QMimeData()
            data.setText(text)
            data.setData(_HISTORY_COPY_MIME, b"1")
            QApplication.clipboard().setMimeData(data)

    def _delete_paste_clipboard_record(self, row: int):
        """从第一行复制记录里去掉一条，并写入用户设置。"""
        model = getattr(self, "_clipboard_history", None)
        if model is None:
            return
        try:
            row = int(row)
        except (TypeError, ValueError):
            return
        if row < 0 or row >= model.rowCount():
            return
        model.removeRow(row)
        self._schedule_save_user_prefs()

    def _on_global_clipboard_changed(self):
        """记录每次复制的文本，白名单开启时按复制顺序送到预下载入口。"""
        save_history = self.get_clipboard_owner() == "paste"
        if not save_history and not self._clipboard_whitelist_enabled:
            return
        if int(getattr(self, "_f7_sel_suppress", 0) or 0) > 0:
            return
        if getattr(getattr(self, "_sel_capture", None), "busy", False):
            return
        sequence = clip_seq()
        if sequence and sequence == self._clipboard_last_sequence:
            return
        text = ""
        try:
            cb = QApplication.clipboard()
            data = cb.mimeData() if cb is not None else None
            if data is None or data.hasFormat(_HISTORY_COPY_MIME):
                return
            text = data.text() or ""
        except Exception:
            return
        if not text.strip():
            return
        self._clipboard_last_sequence = sequence
        if save_history:
            self._append_paste_clipboard_record(text)
        self._queue_whitelist_text(text)

    def _make_paste_clipboard_item(self, text: str) -> QStandardItem:
        record = QStandardItem(" ".join(text.splitlines()))
        record.setData(text, Qt.UserRole)
        record.setEditable(False)
        record.setToolTip("<pre>" + escape(text) + "</pre>")
        return record

    def _append_paste_clipboard_record(self, text: str):
        self._clipboard_history.appendRow(self._make_paste_clipboard_item(text))
        overflow = self._clipboard_history.rowCount() - _PASTE_CLIP_HISTORY_MAX
        if overflow > 0:
            self._clipboard_history.removeRows(0, overflow)
        self._scroll_paste_clipboard_history()
        QTimer.singleShot(0, self._scroll_paste_clipboard_history)
        self._schedule_save_user_prefs()

    def _queue_whitelist_text(self, text: str):
        if self._clipboard_whitelist_enabled and "https://" in text.lower():
            self._clipboard_auto_pending.append(text.strip())
            if not self._clipboard_auto_timer.isActive():
                self._clipboard_auto_timer.start()

    def _paste_clipboard_history_texts(self) -> list:
        """复制记录原文，旧的在前、新的在后，最多 100 条。"""
        model = getattr(self, "_clipboard_history", None)
        if model is None:
            return []
        out = []
        for row in range(model.rowCount()):
            item = model.item(row, 0)
            if item is None:
                continue
            text = item.data(Qt.UserRole)
            if not isinstance(text, str):
                text = item.text()
            if isinstance(text, str) and text.strip():
                out.append(text)
        if len(out) > _PASTE_CLIP_HISTORY_MAX:
            out = out[-_PASTE_CLIP_HISTORY_MAX:]
        return out

    def _restore_paste_clipboard_history(self, items):
        """按用户文件填回复制记录。不入预下载队列，也不因此再写一次盘。"""
        model = getattr(self, "_clipboard_history", None)
        if model is None:
            return
        texts = []
        if isinstance(items, list):
            for raw in items:
                if isinstance(raw, str) and raw.strip():
                    texts.append(raw)
        if len(texts) > _PASTE_CLIP_HISTORY_MAX:
            texts = texts[-_PASTE_CLIP_HISTORY_MAX:]
        model.removeRows(0, model.rowCount())
        for text in texts:
            model.appendRow(self._make_paste_clipboard_item(text))
        self._scroll_paste_clipboard_history()

    def _scroll_paste_clipboard_history(self):
        page = getattr(self, "page_paste", None)
        view = getattr(page, "clipboard_history", None) if page is not None else None
        model = getattr(self, "_clipboard_history", None)
        if view is None or model is None or model.rowCount() <= 0:
            return
        index = model.index(model.rowCount() - 1, 0)
        view.scrollTo(index, QAbstractItemView.PositionAtBottom)

    def _clipboard_whitelist(self) -> dict:
        """读取当前预下载域名白名单（关于页可编辑；缺省用默认表）。"""
        try:
            from utils.user_prefs import (
                default_clipboard_whitelist, other_whitelist_patterns,
            )
            ca = (getattr(self, "_user_prefs", None) or {}).get("clipboard_auto") or {}
            wl = ca.get("whitelist") if isinstance(ca, dict) else None
            base = default_clipboard_whitelist()
            if not isinstance(wl, dict):
                return base
            out = dict(base)
            for k, v in wl.items():
                if isinstance(v, list):
                    out[k] = [str(x).strip().lower() for x in v if str(x).strip()]
            # 旧档没有 other 时，用汽水/即梦/LibTV 三条拼出来，避免默认表把删掉的域名加回去
            if not isinstance(wl.get("other"), list):
                out["other"] = other_whitelist_patterns(wl)
            return out
        except Exception:
            from utils.user_prefs import default_clipboard_whitelist
            return default_clipboard_whitelist()

    _HTTPS_URL_RE = re.compile(r"https://[^\s<>\"'`]+", re.I)

    @staticmethod
    def _extract_https_urls(text: str):
        """只抽出真正的 https 链接，避免正文里提到域名被当成命中。"""
        out = []
        for raw in MainWindow._HTTPS_URL_RE.findall(text or ""):
            u = (raw or "").rstrip(").,];，。、\"'")
            if u:
                out.append(u)
        return out

    @staticmethod
    def _host_hits_domains(host: str, domains) -> bool:
        host = (host or "").lower().strip(".")
        if not host:
            return False
        for d in domains or []:
            dd = (d or "").strip().lower().lstrip(".")
            if not dd:
                continue
            if host == dd or host.endswith("." + dd):
                return True
        return False

    @staticmethod
    def _text_hits_domains(text_low: str, domains) -> bool:
        """兼容旧调用：整段子串匹配。预下载请用链接主机名。"""
        for d in domains or []:
            dd = (d or "").strip().lower()
            if dd and dd in text_low:
                return True
        return False

    def _detect_pre_download_platform(self, text: str) -> str:
        """按白名单识别平台 key；只认 https 链接的主机名，未命中返回空串。

        正文里写到 youtube.com / AV1 等不算。B 站 BV/av 兜底已去掉：
        本流程本身要求剪贴板含 https://，有链接时应用主机名判断即可。
        """
        text = (text or "").strip()
        if not text or "https://" not in text.lower():
            return ""
        urls = self._extract_https_urls(text)
        if not urls:
            return ""
        from utils.user_prefs import url_hits_whitelist_patterns

        wl = self._clipboard_whitelist()
        # 汽水必须在抖音和其它视频之前：music.douyin.com/qishui 也含 douyin.com
        qishui_pats = wl.get("qishui") or []
        other_pats = wl.get("other") or []
        order = (
            ("douyin", "douyin"),
            ("bilibili", "bilibili"),
            ("youtube", "youtube"),
            ("gallery_eh", "ehentai"),
            ("gallery_pixiv", "pixiv"),
            ("gallery_hitomi", "hitomi"),
            ("gallery_nhentai", "nhentai"),
        )
        for url in urls:
            if url_hits_whitelist_patterns(url, qishui_pats):
                return "qishui"
            if url_hits_whitelist_patterns(url, other_pats):
                plat = self._classify_other_whitelist_url(url)
                if plat:
                    return plat
                continue
            for wl_key, plat in order:
                if url_hits_whitelist_patterns(url, wl.get(wl_key)):
                    return plat
        return ""

    @staticmethod
    def _classify_other_whitelist_url(url: str) -> str:
        """其它视频白名单命中后，仍入队到即梦 / LibTV / XVideos / Pornhub / MissAV / x.com。汽水旧条目也认。"""
        plat = ""
        try:
            from pages.page_other_video import detect_other_platform
            plat = detect_other_platform(url) or ""
        except Exception:
            log.exception("其它视频平台识别失败")
            plat = ""
        if plat:
            return plat
        low = (url or "").lower()
        if "jianying.com" in low or "jimeng.com" in low:
            return "jimeng"
        if "liblib.tv" in low:
            return "liblib"
        if "qishui" in low:
            return "qishui"
        if re.search(r"xvideos\d*\.com/video", low):
            return "xvideos"
        if "pornhub.com" in low:
            return "pornhub"
        try:
            from utils.missav import looks_like_missav
            if looks_like_missav(low):
                return "missav"
        except Exception:
            log.exception("MissAV 链接识别失败")
        try:
            from utils.xcom import looks_like_xcom
            if looks_like_xcom(low):
                return "xcom"
        except Exception:
            log.exception("x.com 链接识别失败")
        return ""

    def _process_global_clipboard_auto(self):
        """复制命中白名单 → 写入对应页「预下载记录」，不立即开下。

        无论当前是否正在跑预下载/其它下载，都应能入队并气泡提示。
        """
        if (not self._clipboard_whitelist_enabled or
                getattr(self, "_data_backup_worker", None) is not None or
                getattr(self, "_data_restore_pending", False)):
            self._clipboard_auto_pending.clear()
        if not self._clipboard_auto_pending:
            self._clipboard_auto_timer.stop()
            return
        text = self._clipboard_auto_pending.popleft()
        if not self._clipboard_auto_pending:
            self._clipboard_auto_timer.stop()
        plat = self._detect_pre_download_platform(text)
        if not plat:
            log.info("预下载：剪贴板未命中白名单 text=%s", text[:80])
            return
        store = getattr(self, "_pre_dl_store", None)
        if store is None:
            return
        try:
            enqueue_fn = getattr(store, "enqueue_async", None) or store.enqueue
            ok = enqueue_fn(plat, text)
        except OSError:
            log.exception("剪贴板预下载入队保存失败 platform=%s", plat)
            self._show_pre_dl_switch_toast(
                "队列保存失败", hint="检查保存权限或磁盘空间后重新复制", err=1, accent="err", stay=3200,
            )
            return
        n = len(store.list_platform(plat))
        if ok:
            log.info(
                "预下载入队 platform=%s n=%s running=%s text=%s",
                plat, n, bool(getattr(self, "_pre_dl_running", False)), text[:80],
            )
            self._refresh_pre_dl_panels(plat)
            self._show_pre_dl_enqueue_toast(plat, n=n, duplicated=False)
            # 忙时只入队，调度函数内部会自行 return
            self._pre_dl_try_schedule()
        else:
            log.info("预下载跳过(队列已有相同内容) platform=%s n=%s", plat, n)
            self._refresh_pre_dl_panels(plat)
            self._show_pre_dl_enqueue_toast(plat, n=n, duplicated=True)

    def _show_pre_dl_enqueue_toast(self, plat: str, n: int = None, duplicated: bool = False):
        """鼠标旁小气泡：平台key·预N（N=当前预下载总数=视频总数+图集总数）。

        例如 douyin 入队后共 5 条 → 「douyin·预5」。
        """
        del n
        try:
            from utils.cursor_toast import show_cursor_toast
            key = (plat or "").strip() or "?"
            total = 0
            store = getattr(self, "_pre_dl_store", None)
            if store is not None:
                try:
                    total = int(store.total_count() or 0)
                except Exception:
                    total = 0
            show_cursor_toast(
                f"{key}·预{total}",
                accent="info" if duplicated else "ok",
                stay=1800,
            )
        except Exception:
            log.exception("预下载入队气泡失败 platform=%s", plat)

    def _setup_pre_download(self):
        """初始化预下载存储、子页页签条数、空闲调度定时器。"""
        from utils.pre_download import PreDownloadStore

        self._pre_dl_store = PreDownloadStore()
        self._failed_retry_url = ""
        self._pre_dl_auto_process = False  # 默认关；启动后从 user.txt 恢复
        self._pre_dl_running = False
        self._pre_dl_current_plat = ""
        self._pre_dl_current_url = ""
        self._pre_dl_was_busy = False
        self._pre_dl_stop_after_current = False  # 关掉开关：本条/本集下完再停
        self._pre_dl_user_cancelled = False  # 当前条由页面「取消」按钮中止
        self._pre_dl_cancel_blocked = False  # 仅剩一条：无法排到队尾
        self._pre_dl_paused_for_batch = False  # 批处理优先：不再开下一条
        self._batch_waiting_pre_dl = False  # 等预下载当前条下完再开批处理
        self._pre_dl_saw_download = False  # 本条是否已进入下载阶段（防解析→下载间隙误收口）
        self._pre_dl_idle_gap_rounds = 0  # 未真下过时的空闲续等轮数
        # 空闲防抖（仅用于开跑/解析→下载间隙）：避免短暂 idle 误判「本条结束」。
        # 真正下完（成功/失败收口）不再走此等待，立刻消「预N」。
        self._pre_dl_idle_timer = QTimer(self)
        self._pre_dl_idle_timer.setSingleShot(True)
        self._pre_dl_idle_timer.setInterval(4500)
        self._pre_dl_idle_timer.timeout.connect(self._pre_dl_on_idle_settled)
        # 打开开关后先等冷却，再开第一条
        self._pre_dl_arm_timer = QTimer(self)
        self._pre_dl_arm_timer.setSingleShot(True)
        self._pre_dl_arm_timer.setTimerType(Qt.PreciseTimer)
        self._pre_dl_arm_timer.timeout.connect(self._pre_dl_try_schedule)

        pv = getattr(self, "page_douyin", None)
        if pv is not None:
            try:
                pv.nav_progress.connect(self._on_pre_dl_nav_progress)
            except Exception:
                log.exception("接入视频预下载进度失败")
        gal = getattr(self, "page_gallery", None)
        if gal is not None:
            for attr, plat in (
                ("page_eh", "ehentai"),
                ("page_pixiv", "pixiv"),
                ("page_hitomi", "hitomi"),
                ("page_nhentai", "nhentai"),
            ):
                sub = getattr(gal, attr, None)
                if sub is None:
                    continue
                try:
                    if hasattr(sub, "nav_progress"):
                        sub.nav_progress.connect(
                            lambda a, p, c, _plat=plat: self._on_pre_dl_nav_progress_plat(
                                _plat, a, p, c
                            )
                        )
                except Exception:
                    log.exception("接入图集预下载进度失败 plat=%s", plat)

        self._wire_pre_dl_cancel_buttons()
        self._refresh_pre_dl_panels()
        self._pre_dl_timer = QTimer(self)
        self._pre_dl_timer.setInterval(2000)
        self._pre_dl_timer.timeout.connect(self._pre_dl_try_schedule)
        self._pre_dl_timer.start()
        QTimer.singleShot(800, self._pre_dl_try_schedule)

    def _open_pre_dl_dialog(self, plat: str):
        from pages.pre_download_panel import open_pre_download_dialog
        open_pre_download_dialog(
            plat,
            lambda: getattr(self, "_pre_dl_store", None),
            self,
            on_changed=lambda: (
                self._refresh_pre_dl_panels(plat),
                self._pre_dl_try_schedule(),
            ),
        )
        self._refresh_pre_dl_panels(plat)

    def _pre_dl_count(self, plat: str) -> int:
        store = getattr(self, "_pre_dl_store", None)
        if store is None:
            return 0
        try:
            return len(store.list_platform(plat))
        except Exception:
            return 0

    def _update_pre_dl_tab_labels(self):
        """把各平台队列条数写到子页页签名后；0 条不显示数字。"""
        pv = getattr(self, "page_douyin", None)
        if pv is not None and hasattr(pv, "set_pre_dl_counts"):
            try:
                pv.set_pre_dl_counts({
                        "douyin": self._pre_dl_count("douyin"),
                        "bilibili": self._pre_dl_count("bilibili"),
                        "youtube": self._pre_dl_count("youtube"),
                        "other": (
                            self._pre_dl_count("jimeng")
                            + self._pre_dl_count("liblib")
                            + self._pre_dl_count("xvideos")
                            + self._pre_dl_count("pornhub")
                            + self._pre_dl_count("missav")
                            + self._pre_dl_count("xcom")
                        ),
                })
            except Exception:
                log.exception("更新视频子页预下载条数失败")
        pa = getattr(self, "page_audio", None)
        if pa is not None and hasattr(pa, "set_pre_dl_counts"):
            try:
                pa.set_pre_dl_counts({"qishui": self._pre_dl_count("qishui")})
            except Exception:
                log.exception("更新音频子页预下载条数失败")
        gal = getattr(self, "page_gallery", None)
        if gal is not None and hasattr(gal, "set_pre_dl_counts"):
            try:
                gal.set_pre_dl_counts({
                    "ehentai": self._pre_dl_count("ehentai"),
                    "pixiv": self._pre_dl_count("pixiv"),
                    "hitomi": self._pre_dl_count("hitomi"),
                    "nhentai": self._pre_dl_count("nhentai"),
                })
            except Exception:
                log.exception("更新图集子页预下载条数失败")
        host = getattr(self, "page_download", None)
        if host is not None and hasattr(host, "set_pre_dl_counts"):
            try:
                host.set_pre_dl_counts({
                    "video": self._pre_dl_group_count("video"),
                    "audio": self._pre_dl_group_count("audio"),
                    "gallery": self._pre_dl_group_count("gallery"),
                })
            except Exception:
                log.exception("更新下载助手分页预下载条数失败")

    def _refresh_pre_dl_panels(self, plat: str = None):
        """刷新子页页签条数 + 侧栏「预N」角标。"""
        del plat
        download = getattr(self, "page_download", None)
        if download is not None:
            download.refresh_failures()
        self._update_pre_dl_tab_labels()
        self._update_side_pre_dl_badges()

    def _pre_dl_group_count(self, group: str) -> int:
        """侧栏分组条数：video=抖音+B站+YT；gallery=EH+Pixiv+hitomi+nhentai。"""
        store = getattr(self, "_pre_dl_store", None)
        if store is None:
            return 0
        if group == "video":
            keys = ("douyin", "bilibili", "youtube", "jimeng", "liblib",
                    "xvideos", "pornhub", "missav", "xcom")
        elif group == "audio":
            keys = ("qishui",)
        elif group == "gallery":
            keys = ("ehentai", "pixiv", "hitomi", "nhentai")
        else:
            return 0
        n = 0
        for k in keys:
            try:
                n += len(store.list_platform(k))
            except Exception:
                pass
        return n

    def _update_side_pre_dl_badges(self):
        """更新侧栏「预N」角标；三个下载分页合计，0 隐藏。"""
        video_n = self._pre_dl_group_count("video")
        audio_n = self._pre_dl_group_count("audio")
        gallery_n = self._pre_dl_group_count("gallery")
        badge = getattr(self, "badge_pre_download", None)
        if badge is not None:
            try:
                total = video_n + audio_n + gallery_n
                badge.set_count(total)
                if total > 0:
                    badge.setToolTip(
                        f"预下载剩余 {total} 条\n"
                        f"视频 {video_n} · 音频 {audio_n} · 图集 {gallery_n}"
                    )
            except Exception:
                log.exception("更新侧栏预下载角标失败")
        try:
            self._sync_side_count_pairs()
            self._sync_side_badge_padding()
            self._reposition_leds()
        except Exception:
            pass

    def refresh_batch_badges(self):
        """按自动下载引擎剩余条数刷新侧栏「批N」+ 各子页页签。"""
        pv = getattr(self, "page_douyin", None)
        counts = {}
        if pv is not None and hasattr(pv, "batch_remaining_by_platform"):
            try:
                counts = pv.batch_remaining_by_platform() or {}
            except Exception:
                log.exception("读取批处理剩余条数失败")
                counts = {}
        video_keys = ("douyin", "bilibili", "youtube", "jimeng", "liblib", "xvideos", "pornhub", "missav", "xcom")
        audio_keys = ("qishui",)
        gallery_keys = ("ehentai", "pixiv", "hitomi", "nhentai")
        video_n = 0
        audio_n = 0
        gallery_n = 0
        for k in video_keys:
            try:
                video_n += max(0, int(counts.get(k, 0) or 0))
            except (TypeError, ValueError):
                pass
        for k in audio_keys:
            try:
                audio_n += max(0, int(counts.get(k, 0) or 0))
            except (TypeError, ValueError):
                pass
        for k in gallery_keys:
            try:
                gallery_n += max(0, int(counts.get(k, 0) or 0))
            except (TypeError, ValueError):
                pass
        badge = getattr(self, "badge_batch_download", None)
        if badge is not None:
            try:
                total = video_n + audio_n + gallery_n
                badge.set_count(total)
                if total > 0:
                    badge.setToolTip(
                        f"批处理剩余 {total} 条\n"
                        f"视频 {video_n} · 音频 {audio_n} · 图集 {gallery_n}"
                    )
            except Exception:
                log.exception("更新侧栏批处理角标失败")
        host = getattr(self, "page_download", None)
        if host is not None and hasattr(host, "set_batch_counts"):
            try:
                host.set_batch_counts({
                    "video": video_n,
                    "audio": audio_n,
                    "gallery": gallery_n,
                })
            except Exception:
                log.exception("更新下载助手分页批处理条数失败")
        if pv is not None and hasattr(pv, "set_batch_counts"):
            try:
                tab_counts = {k: counts.get(k, 0) for k in video_keys}
                tab_counts["other"] = (
                    int(counts.get("jimeng") or 0)
                    + int(counts.get("liblib") or 0)
                    + int(counts.get("xvideos") or 0)
                    + int(counts.get("pornhub") or 0)
                    + int(counts.get("missav") or 0)
                    + int(counts.get("xcom") or 0)
                )
                pv.set_batch_counts(tab_counts)
            except Exception:
                log.exception("更新视频页签批处理条数失败")
        pa = getattr(self, "page_audio", None)
        if pa is not None and hasattr(pa, "set_batch_counts"):
            try:
                pa.set_batch_counts({"qishui": counts.get("qishui", 0)})
            except Exception:
                log.exception("更新音频页签批处理条数失败")
        gal = getattr(self, "page_gallery", None)
        if gal is not None and hasattr(gal, "set_batch_counts"):
                try:
                    gal.set_batch_counts({k: counts.get(k, 0) for k in gallery_keys})
                except Exception:
                    log.exception("更新图集页签批处理条数失败")
        try:
            self._sync_side_count_pairs()
            self._sync_side_badge_padding()
            self._reposition_leds()
        except Exception:
            pass

    def _page_workers_busy(self, page) -> bool:
        if page is None:
            return False
        for attr in ("_parse_worker", "_dl_worker", "_worker"):
            w = getattr(page, attr, None)
            try:
                if w is not None and hasattr(w, "isRunning") and w.isRunning():
                    return True
            except Exception:
                pass
        if getattr(page, "_nav_busy", False):
            return True
        return False

    def _is_any_download_busy(self, *, ignore_pre_dl_flag: bool = False) -> bool:
        """是否有下载任务在跑。ignore_pre_dl_flag：调度自检时不把本标志当忙。"""
        if not ignore_pre_dl_flag and getattr(self, "_pre_dl_running", False):
            return True
        pv = getattr(self, "page_douyin", None)
        if pv is not None and getattr(pv, "_batch_mode", False):
            return True
        if pv is not None:
            for attr in ("page_douyin", "page_bilibili", "page_youtube", "page_other"):
                if self._page_workers_busy(getattr(pv, attr, None)):
                    return True
            try:
                for _k, (oa, _op, _oc) in (getattr(pv, "_nav_sources", None) or {}).items():
                    if oa:
                        return True
            except Exception:
                pass
        pa = getattr(self, "page_audio", None)
        sub = getattr(pa, "page_qishui", None) if pa is not None else None
        if self._page_workers_busy(sub):
            return True
        gal = getattr(self, "page_gallery", None)
        if gal is not None:
                for attr in ("page_eh", "page_pixiv", "page_hitomi", "page_nhentai"):
                    sub = getattr(gal, attr, None)
                    if self._page_workers_busy(sub):
                        return True
                    if sub is not None and (
                        getattr(sub, "_batch_mode", False)
                        or getattr(sub, "_fill_active_once", False)
                    ):
                        return True
        return False

    def _on_pre_dl_nav_progress(self, active: bool, pct: int, color: str):
        """视频页聚合进度：预下载单条结束时收口。"""
        del pct, color
        self._pre_dl_on_activity(bool(active))

    def _on_pre_dl_nav_progress_plat(self, plat: str, active: bool, pct: int, color: str):
        del pct, color
        if plat and getattr(self, "_pre_dl_current_plat", "") == plat:
            self._pre_dl_on_activity(bool(active))

    def _pre_dl_note_download_phase(self):
        """若当前子页下载线程在跑，记本条已进入下载阶段。"""
        plat = getattr(self, "_pre_dl_current_plat", "") or ""
        page = self._pre_dl_page_for(plat)
        if page is None:
            return
        for attr in ("_dl_worker", "_worker"):
            w = getattr(page, attr, None)
            try:
                if w is not None and hasattr(w, "isRunning") and w.isRunning():
                    self._pre_dl_saw_download = True
                    return
            except Exception:
                pass

    def _pre_dl_on_activity(self, active: bool):
        if not getattr(self, "_pre_dl_running", False):
            self._pre_dl_was_busy = False
            try:
                self._pre_dl_idle_timer.stop()
            except Exception:
                pass
            return
        if active:
            self._pre_dl_was_busy = True
            self._pre_dl_idle_gap_rounds = 0
            self._pre_dl_note_download_phase()
            try:
                self._pre_dl_idle_timer.stop()
            except Exception:
                pass
            return
        # 变空闲：能判定「本条已结束」则立刻收口；否则才防抖（解析→下载间隙）。
        if getattr(self, "_pre_dl_was_busy", False):
            self._pre_dl_note_download_phase()
            if not self._is_any_download_busy(ignore_pre_dl_flag=True):
                ok = self._pre_dl_query_last_ok()
                if ok:
                    self._pre_dl_finish_current(ok=True)
                    return
                if self._pre_dl_fail_without_waiting():
                    return
            try:
                self._pre_dl_idle_timer.start(80 if self._pre_dl_query_last_ok() else 4500)
            except Exception:
                self._pre_dl_on_idle_settled()

    def _pre_dl_on_idle_settled(self):
        """开跑阶段空闲防抖到期后，再确认本条是否结束。

        仅覆盖「解析→下载」间隙：此间不得按成功删队，也不得立刻当失败移走。
        真正下载结束后的收口已在 _pre_dl_on_activity 里立刻完成，不走这里。
        成功以子页 _last_download_ok 为准。解析已失败或已进入过下载则立刻失败；
        其余空档续等，耗尽后再按失败收口。
        """
        if not getattr(self, "_pre_dl_running", False):
            return
        if self._pre_dl_query_last_ok():
            page = self._pre_dl_page_for(self._pre_dl_current_plat)
            if page is not None and not self._page_workers_busy(page):
                self._pre_dl_finish_current(ok=True)
                return
        if self._is_any_download_busy(ignore_pre_dl_flag=True):
            # 仍在忙（可能刚进入下载阶段），继续等
            self._pre_dl_was_busy = True
            self._pre_dl_idle_gap_rounds = 0
            self._pre_dl_note_download_phase()
            try:
                self._pre_dl_idle_timer.start(80 if self._pre_dl_query_last_ok() else 4500)
            except Exception:
                pass
            return
        self._pre_dl_note_download_phase()
        ok = self._pre_dl_query_last_ok()
        if ok:
            self._pre_dl_finish_current(ok=True)
            return
        if self._pre_dl_fail_without_waiting():
            return
        from utils.pre_download import pre_download_idle_action
        action, rounds = pre_download_idle_action(
            saw_download=False,
            hard_fail=False,
            gap_rounds=int(getattr(self, "_pre_dl_idle_gap_rounds", 0) or 0),
        )
        self._pre_dl_idle_gap_rounds = rounds
        plat = getattr(self, "_pre_dl_current_plat", "")
        if action == "wait_gap":
            log.info("预下载空闲续等（未进入下载）round=%s platform=%s", rounds, plat)
            try:
                self._pre_dl_idle_timer.start(4500)
            except Exception:
                pass
            return
        log.info("预下载空闲续等耗尽（未进入下载，按失败）platform=%s", plat)
        self._pre_dl_finish_current(ok=False)

    def _pre_dl_hard_fail(self) -> bool:
        page = self._pre_dl_page_for(getattr(self, "_pre_dl_current_plat", "") or "")
        return bool(page is not None and getattr(page, "_pre_dl_hard_fail", False))

    def _pre_dl_fail_without_waiting(self) -> bool:
        """真下过，或解析已经失败：立刻按失败收口。返回是否已经收口。"""
        saw = bool(getattr(self, "_pre_dl_saw_download", False))
        hard = self._pre_dl_hard_fail()
        if not saw and not hard:
            return False
        if hard and not saw:
            log.info(
                "预下载解析已失败，不再空等 platform=%s",
                getattr(self, "_pre_dl_current_plat", ""),
            )
        self._pre_dl_finish_current(ok=False)
        return True

    def _pre_dl_page_for(self, plat: str, create: bool = False):
        """预下载平台 → 对应子页实例。create 时才现建视频/图集页。"""
        plat = (plat or "").strip()
        if plat == "qishui":
            if create:
                self._ensure_page("audio")
            pa = getattr(self, "page_audio", None)
            if pa is None:
                return None
            return getattr(pa, "page_qishui", None)
        if plat in ("douyin", "bilibili", "youtube", "jimeng", "liblib", "xvideos",
                       "pornhub", "missav", "xcom"):
            if create:
                self._ensure_page("video")
            pv = getattr(self, "page_douyin", None)
            if pv is None:
                return None
            return pv.platform_page(plat, create=create)
        if plat in ("ehentai", "pixiv", "hitomi", "nhentai"):
            if create:
                self._ensure_page("gallery")
            gal = getattr(self, "page_gallery", None)
            if gal is None:
                return None
            return {
                "ehentai": getattr(gal, "page_eh", None),
                "pixiv": getattr(gal, "page_pixiv", None),
                "hitomi": getattr(gal, "page_hitomi", None),
                "nhentai": getattr(gal, "page_nhentai", None),
            }.get(plat)
        return None

    def _pre_dl_query_last_ok(self) -> bool:
        """下载收口后读子页成功标志（与批处理同源 _last_download_ok）。"""
        plat = getattr(self, "_pre_dl_current_plat", "") or ""
        page = self._pre_dl_page_for(plat)
        if page is None:
            return False
        return bool(getattr(page, "_last_download_ok", False))

    def _wire_pre_dl_cancel_buttons(self):
        """下载页的「取消」。视频：中止当前条并关闭预下载。图集和音频：当前条排到总队尾。"""
        from utils.pre_download import PLATFORMS

        wired = getattr(self, "_pre_dl_cancel_wired", None)
        if wired is None:
            self._pre_dl_cancel_wired = set()
            wired = self._pre_dl_cancel_wired
        for plat in PLATFORMS:
            if plat in wired:
                continue
            page = self._pre_dl_page_for(plat)
            btn = getattr(page, "btn_cancel", None) if page is not None else None
            if btn is None:
                continue
            try:
                btn.clicked.connect(lambda *_, p=plat: self._on_pre_dl_page_cancel(p))
                wired.add(plat)
            except Exception:
                log.exception("接入预下载取消按钮失败 plat=%s", plat)

    @staticmethod
    def _is_video_download_plat(plat: str) -> bool:
        return (plat or "").strip() in (
            "douyin", "bilibili", "youtube", "jimeng", "liblib",
            "xvideos", "pornhub", "missav", "xcom",
        )

    def _video_cancel_matches_engine(self, plat: str) -> bool:
        """可见页只有一个取消按钮。只有正在下的那个平台才关预下载。"""
        pv = getattr(self, "page_douyin", None)
        if pv is None:
            return False
        key = str(getattr(pv, "_engine_key", "") or "")
        plat = (plat or "").strip()
        if key in ("douyin", "bilibili", "youtube"):
            return plat == key
        if key != "other":
            return False
        page = getattr(pv, "page_other", None)
        current = str(getattr(page, "_current_platform", "") or "").strip()
        if current:
            return plat == current
        return plat == "jimeng"

    def _arm_page_cancel(self, plat: str) -> None:
        finder = getattr(self, "_pre_dl_page_for", None)
        page = None
        if callable(finder):
            try:
                page = finder(plat)
            except Exception:
                page = None
        flag = getattr(page, "_cancel_flag", None) if page is not None else None
        if isinstance(flag, list) and flag:
            flag[0] = True

    def _stop_pre_dl_for_video_cancel(self, plat: str, *, running_item: bool) -> None:
        """关掉预下载开关。当前这条留在队列原位，不排到队尾，也不记成失败。"""
        if running_item:
            self._pre_dl_user_cancelled = True
            self._pre_dl_cancel_blocked = False
            url = getattr(self, "_pre_dl_current_url", "") or ""
            log.info("视频下载取消，关闭预下载 platform=%s url=%s", plat, url[:80])
        was_on = bool(self.is_pre_dl_auto_process_enabled())
        self.set_pre_dl_auto_process_enabled(False, persist=True, notify=False)
        if was_on:
            self._show_pre_dl_switch_toast(
                "已取消", hint="预下载已关", skip=1, accent="info", stay=1800,
            )

    def _on_pre_dl_page_cancel(self, plat: str):
        """视频下载点「取消」：中止当前下载，并关闭预下载。

        图集和音频仍把当前条排到总队尾。主动取消的批处理不归入失败列表。
        """
        plat = (plat or "").strip()
        batch = getattr(self, "page_douyin", None)
        if getattr(batch, "_batch_active", False) and batch._batch_current_platform == plat:
            batch._cancelled_batch_gen = batch._batch_item_gen
        # 用类上的方法，避免测试里的假窗口把同名调用吃掉。
        if MainWindow._is_video_download_plat(plat):
            running = bool(getattr(self, "_pre_dl_running", False))
            current = (getattr(self, "_pre_dl_current_plat", "") or "") == plat
            if running and current:
                MainWindow._arm_page_cancel(self, plat)
                MainWindow._stop_pre_dl_for_video_cancel(self, plat, running_item=True)
                return
            if running:
                return
            if (
                MainWindow._video_cancel_matches_engine(self, plat)
                and self.is_pre_dl_auto_process_enabled()
            ):
                MainWindow._arm_page_cancel(self, plat)
                MainWindow._stop_pre_dl_for_video_cancel(self, plat, running_item=False)
            return
        if not getattr(self, "_pre_dl_running", False):
            return
        if (getattr(self, "_pre_dl_current_plat", "") or "") != plat:
            return
        store = getattr(self, "_pre_dl_store", None)
        url = getattr(self, "_pre_dl_current_url", "") or ""
        if store is None or not url:
            return
        if getattr(self, "_failed_retry_url", "") == url:
            self._pre_dl_user_cancelled = True
            return
        if not store.can_move_to_end():
            self._pre_dl_user_cancelled = False
            self._pre_dl_cancel_blocked = True
            log.info("预下载取消无法操作（仅剩一条）platform=%s url=%s", plat, url[:80])
            self._show_pre_dl_switch_toast(
                "无法取消", hint="仅剩一条", err=1, accent="err", stay=1800,
            )
            self.set_pre_dl_auto_process_enabled(False, persist=True, notify=False)
            return
        try:
            moved = bool(store.move_to_end(plat, url))
        except OSError:
            self._pre_dl_cancel_blocked = True
            self._pause_pre_dl_on_write_error()
            return
        self._pre_dl_user_cancelled = True
        self._pre_dl_cancel_blocked = False
        self._refresh_pre_dl_panels(plat)
        log.info(
            "预下载取消立刻落盘队尾 platform=%s moved=%s url=%s",
            plat, moved, url[:80],
        )
        if moved:
            self._show_pre_dl_switch_toast(
                "已取消", hint="已排到队尾", skip=1, accent="info", stay=1800,
            )

    def _pause_pre_dl_on_write_error(self):
        log.exception("预下载队列写入失败，暂停自动处理")
        self.set_pre_dl_auto_process_enabled(False, persist=True, notify=False)
        self._show_pre_dl_switch_toast(
            "队列保存失败", hint="已暂停，检查队列和磁盘后可重新开启", err=1, accent="err", stay=3200,
        )

    def _pre_dl_finish_current(self, ok: bool = True):
        """本条结束：成功删记录；用户取消排到总队尾；解析/下载失败移入无法处理。"""
        if not getattr(self, "_pre_dl_running", False):
            return
        try:
            self._pre_dl_idle_timer.stop()
        except Exception:
            pass
        plat = getattr(self, "_pre_dl_current_plat", "") or ""
        url = getattr(self, "_pre_dl_current_url", "") or ""
        store = getattr(self, "_pre_dl_store", None)
        removed = False
        moved_failed = False
        user_cancelled = bool(getattr(self, "_pre_dl_user_cancelled", False))
        cancel_blocked = bool(getattr(self, "_pre_dl_cancel_blocked", False))
        self._pre_dl_user_cancelled = False
        self._pre_dl_cancel_blocked = False
        retry = bool(url and getattr(self, "_failed_retry_url", "") == url)
        self._failed_retry_url = ""
        if retry:
            try:
                if user_cancelled or cancel_blocked:
                    status = "已取消，记录已保留"
                elif not ok:
                    status = "下载失败，记录已保留"
                elif store.remove_failure(url):
                    self.page_download.page_failed.mark_completed(url)
                    status = "下载成功，重新进入本页后隐藏"
                else:
                    status = "下载成功"
            except (OSError, UnicodeError):
                log.exception("保存重试结果失败")
                status = "已下载，请核对记录"
            self.page_download.page_failed.notice(status)
        elif store is not None:
            try:
                if not (user_cancelled or cancel_blocked) and url:
                    if ok:
                        removed = store.remove_match(plat, url, finished_at=time.time())
                    else:
                        moved_failed = store.move_to_failed(plat, url, finished_at=time.time())
                if not (removed or moved_failed):
                    store.mark_finished()
            except OSError:
                self._pause_pre_dl_on_write_error()
                cancel_blocked = True
        log.info(
            "预下载本条结束 platform=%s ok=%s cancelled=%s blocked=%s "
            "removed=%s failed=%s",
            plat, ok, user_cancelled, cancel_blocked, removed, moved_failed,
        )
        self._pre_dl_running = False
        self._pre_dl_current_plat = ""
        self._pre_dl_current_url = ""
        self._pre_dl_was_busy = False
        self._pre_dl_saw_download = False
        self._pre_dl_idle_gap_rounds = 0
        self._refresh_pre_dl_panels(plat or None)
        stop_after = bool(getattr(self, "_pre_dl_stop_after_current", False))
        self._pre_dl_stop_after_current = False
        if moved_failed and not user_cancelled and not cancel_blocked:
            self._show_pre_dl_switch_toast(
                "无法处理", hint="解析或无法下载", err=1, accent="err", stay=1800,
            )
        if getattr(self, "_batch_waiting_pre_dl", False):
            self._batch_waiting_pre_dl = False
            log.info("预下载当前条已结束，开始批处理")
            QTimer.singleShot(400, self._kick_pending_batch)
            return
        if stop_after or not self.is_pre_dl_auto_process_enabled():
            # 视频「取消」已经提示过「预下载已关」，这里不再补一条「已停」。
            if stop_after and not cancel_blocked and not user_cancelled:
                self._show_pre_dl_switch_toast(
                    "已停", hint="当前条已结束", accent="ok", stay=1800,
                )
            return
        # 冷却结束后再由定时器拉下一条
        self._pre_dl_try_schedule()


    # ── 侧栏剪贴板归属（粘贴 / 游戏大脑互斥）────────────
    def get_clipboard_owner(self) -> str:
        return str(getattr(self, "_clipboard_owner", "") or "")

    def clipboard_owner(self) -> str:
        return self.get_clipboard_owner()

    def _on_clipboard_owner_clicked(self, key: str):
        if getattr(self, "_assist_watch_lock", False):
            return
        key = str(key or "").strip()
        if key not in ("paste", "gamebrain"):
            return
        cur = self.get_clipboard_owner()
        # 点已亮的 → 熄灭（无归属）；点其它 → 切过去
        nxt = "" if cur == key else key
        self.set_clipboard_owner(nxt, persist=True)

    def set_clipboard_owner(self, key: str, *, persist: bool = True, sync_now: bool = True):
        """设置剪贴板归属页。key 为空表示无人占用。"""
        key = str(key or "").strip()
        if key not in ("", "paste", "gamebrain"):
            key = ""
        if key and getattr(self, "_assist_watch_lock", False):
            key = ""
        # 对应页面未启用则回落为空
        if key and not self._page_enabled(key):
            key = ""
        prev = self.get_clipboard_owner()
        self._clipboard_owner = key
        # 刷新图标勾选态
        for slot, k in (
            (getattr(self, "clip_owner_paste", None), "paste"),
            (getattr(self, "clip_owner_gamebrain", None), "gamebrain"),
        ):
            if slot is not None:
                try:
                    if slot.isChecked() != (key == k):
                        slot.setChecked(key == k)
                except Exception:
                    pass
        self._apply_clipboard_owner_to_pages(sync_now=sync_now)
        if persist and prev != key:
            try:
                prefs = getattr(self, "_user_prefs", None)
                if isinstance(prefs, dict):
                    ca = prefs.get("clipboard_auto")
                    if not isinstance(ca, dict):
                        ca = {}
                        prefs["clipboard_auto"] = ca
                    ca["clipboard_owner"] = key
                self._schedule_save_user_prefs()
            except Exception:
                log.exception("保存剪贴板归属失败")
        if prev != key:
            log.info("剪贴板归属 %r → %r", prev or "(无)", key or "(无)")

    def set_assist_watch_lock(self, locked: bool):
        """辅助粘贴查看系统剪贴板：强制关掉各个归属，关掉后再按打开前恢复。"""
        locked = bool(locked)
        if locked:
            if not getattr(self, "_assist_watch_lock", False):
                self._assist_watch_owner_saved = self.get_clipboard_owner()
            self._assist_watch_lock = True
            self._apply_assist_watch_slot_lock(True)
            if self.get_clipboard_owner():
                self.set_clipboard_owner("", persist=False, sync_now=False)
            return
        if not getattr(self, "_assist_watch_lock", False):
            self._apply_assist_watch_slot_lock(False)
            return
        saved = str(getattr(self, "_assist_watch_owner_saved", "") or "")
        self._assist_watch_owner_saved = ""
        self._assist_watch_lock = False
        self._apply_assist_watch_slot_lock(False)
        self.set_clipboard_owner(saved, persist=False, sync_now=False)

    def _apply_assist_watch_slot_lock(self, locked: bool):
        self._sync_paste_capture_switch()
        for slot in (
            getattr(self, "clip_owner_paste", None),
            getattr(self, "clip_owner_gamebrain", None),
        ):
            if slot is None or not hasattr(slot, "setWatchLocked"):
                continue
            try:
                slot.setWatchLocked(locked)
            except Exception:
                log.exception("辅助粘贴锁定剪贴板归属失败")

    def _sync_paste_capture_switch(self):
        page = getattr(self, "page_paste", None)
        if page is not None:
            page.capture_switch.setChecked(self.get_clipboard_owner() == "paste")
            page.capture_switch.setEnabled(not getattr(self, "_assist_watch_lock", False))

    def _apply_clipboard_owner_to_pages(self, *, sync_now: bool = True):
        """游戏页自行监听剪贴板，粘贴助手的记录由主窗口接收。"""
        self._sync_paste_capture_switch()
        owner = self.get_clipboard_owner()
        brain = getattr(self, "page_gamebrain", None)
        if brain is not None and hasattr(brain, "set_clipboard_capture_enabled"):
            try:
                brain.set_clipboard_capture_enabled(owner == "gamebrain", sync_now=sync_now)
            except Exception:
                log.exception("下发游戏大脑剪贴板归属失败")

    # ── F7「静默复制」：按侧栏复制归属推送前台选区 ─────────────────
    def is_silent_copy_enabled(self) -> bool:
        return bool(getattr(self, "_silent_copy_on", True))

    def set_silent_copy_enabled(self, on: bool, *, persist: bool = True):
        """静默复制总开关：关=注销全局 F7（让给游戏/其它程序），开=重新注册。"""
        on = bool(on)
        prev = self.is_silent_copy_enabled()
        self._silent_copy_on = on
        hk = getattr(self, "_f7_hotkey", None)
        if hk is not None:
            try:
                if hasattr(hk, "set_wanted"):
                    # 关时让挂起的注册重试定时器失效，避免关了又被重试注册回来
                    hk.set_wanted(on)
                if on:
                    # 原本就开：保持现有注册 / 重试链，不重复 bind
                    if not prev:
                        hk.bind()
                else:
                    # keep_filter=True：原生事件过滤器留在 app 上，避免悬空或重复安装
                    hk.unbind(keep_filter=True)
            except Exception:
                log.exception("切换静默复制 F7 热键失败 on=%s", on)
        if hasattr(self,"hotkey_manager"):
            self.hotkey_manager.native.sync()
        if persist:
            try:
                prefs = getattr(self, "_user_prefs", None)
                if isinstance(prefs, dict):
                    ca = prefs.get("clipboard_auto")
                    if not isinstance(ca, dict):
                        ca = {}
                        prefs["clipboard_auto"] = ca
                    ca["silent_copy"] = on
                self._schedule_save_user_prefs()
            except Exception:
                log.exception("保存静默复制开关失败")
        if prev != on:
            log.info("静默复制 %s", "开" if on else "关")

    def _apply_silent_copy_from_prefs(self, prefs=None):
        prefs = prefs if isinstance(prefs, dict) else (getattr(self, "_user_prefs", None) or {})
        ca = prefs.get("clipboard_auto") if isinstance(prefs.get("clipboard_auto"), dict) else {}
        on = (ca or {}).get("silent_copy", True) is not False
        self.set_silent_copy_enabled(on, persist=False)

    def _begin_f7_sel_suppress(self):
        self._f7_sel_suppress = int(getattr(self, "_f7_sel_suppress", 0) or 0) + 1
        paste = getattr(self, "page_paste", None)
        if paste is not None and hasattr(paste, "begin_clip_ignore"):
            try:
                paste.begin_clip_ignore()
            except Exception:
                pass
        brain = getattr(self, "page_gamebrain", None)
        if brain is not None and hasattr(brain, "begin_clip_ignore"):
            try:
                brain.begin_clip_ignore()
            except Exception:
                pass

    def _end_f7_sel_suppress(self):
        self._f7_sel_suppress = max(0, int(getattr(self, "_f7_sel_suppress", 0) or 0) - 1)
        paste = getattr(self, "page_paste", None)
        if paste is not None and hasattr(paste, "end_clip_ignore"):
            try:
                paste.end_clip_ignore()
            except Exception:
                pass
        brain = getattr(self, "page_gamebrain", None)
        if brain is not None and hasattr(brain, "end_clip_ignore"):
            try:
                brain.end_clip_ignore()
            except Exception:
                pass

    def _tip_clipboard_owner_page(self, owner: str, msg: str):
        """页内状态提示；不 activate / raise / QMessageBox。"""
        text = (msg or "").strip()
        if not text:
            return
        owner = str(owner or "").strip()
        try:
            if owner == "paste":
                page = getattr(self, "page_paste", None)
                if page is not None and hasattr(page, "_show_hint"):
                    page._show_hint(text)
                    return
            if owner == "gamebrain":
                page = getattr(self, "page_gamebrain", None)
                if page is not None and hasattr(page, "_notify"):
                    page._notify("info", text)
                    return
        except Exception:
            log.exception("F7 页内提示失败 owner=%s", owner)

    def _on_f7_selection_push(self):
        """全局 F7「静默复制」：按侧栏复制归属把前台选区推入对应页。"""
        if not self.is_silent_copy_enabled():
            return
        if getattr(getattr(self, "_sel_capture", None), "busy", False):
            return
        owner = self.get_clipboard_owner()
        if not owner:
            # 无归属：静默（无处做页内提示）
            return
        if owner not in ("paste", "gamebrain"):
            return
        self._f7_sel_owner_snap = owner
        try:
            self._sel_capture.start()
        except Exception:
            log.exception("F7 选区捕获启动失败")
            self._tip_clipboard_owner_page(owner, "未能读取选区")

    def _on_f7_selection_captured(self, text: str):
        owner = self.get_clipboard_owner()
        self._f7_sel_owner_snap = ""
        text = text or ""
        if not owner:
            return
        if not str(text).strip():
            self._tip_clipboard_owner_page(owner, "没有选中文本")
            return
        try:
            if owner == "paste":
                self._append_paste_clipboard_record(text)
                self._queue_whitelist_text(text)
                return
            page = self._ensure_page(owner)
            if page is not None and hasattr(page, "ingest_external_text"):
                page.ingest_external_text(text)
            else:
                self._tip_clipboard_owner_page(owner, "目标页不可用")
        except Exception:
            log.exception("F7 静默复制失败 owner=%s", owner)
            self._tip_clipboard_owner_page(owner, "静默复制失败")
    def _on_f7_selection_failed(self, reason: str):
        owner = str(getattr(self, "_f7_sel_owner_snap", "") or self.get_clipboard_owner() or "")
        self._f7_sel_owner_snap = ""
        if not owner:
            return
        self._tip_clipboard_owner_page(owner, reason or "未能读取选区")

    def _apply_clipboard_owner_from_prefs(self, prefs=None, *, persist: bool = False):
        prefs = prefs if isinstance(prefs, dict) else (getattr(self, "_user_prefs", None) or {})
        ca = prefs.get("clipboard_auto") if isinstance(prefs.get("clipboard_auto"), dict) else {}
        raw = str((ca or {}).get("clipboard_owner") or "").strip()
        if raw == "gamemeet":
            # 小会议已下架：旧设置里的归属回落到粘贴助手
            raw = "paste"
        if raw not in ("", "paste", "gamebrain"):
            raw = ""
        self.set_clipboard_owner(raw, persist=persist, sync_now=False)


    def is_pre_dl_auto_process_enabled(self) -> bool:
        """是否允许空闲时自动处理预下载队列。状态写入 user.txt。"""
        return bool(getattr(self, "_pre_dl_auto_process", False))

    def _on_side_pre_dl_clicked(self):
        """顶栏「预」开关 → 与下载助手预下载开关同一套状态。"""
        led = getattr(self, "led_pre_dl", None)
        on = bool(led.isChecked()) if led is not None else False
        self.set_pre_dl_auto_process_enabled(on)

    def _pre_dl_current_is_gallery(self) -> bool:
        plat = (getattr(self, "_pre_dl_current_plat", "") or "").strip()
        return plat in ("ehentai", "pixiv", "hitomi", "nhentai")

    def _show_pre_dl_switch_toast(
        self, status: str, *, hint: str = "", ok: int = 0, skip: int = 0,
        err: int = 0, accent: str = "info", stay: int = 1800,
    ):
        try:
            from utils.cursor_toast import show_cursor_toast
            show_cursor_toast(
                "预下载", status, ok=ok, skip=skip, err=err,
                hint=hint, accent=accent, stay=stay,
            )
        except Exception:
            log.exception("预下载开关气泡失败 status=%s", status)

    def set_pre_dl_auto_process_enabled(self, on: bool, *, persist: bool = True, notify: bool = None):
        """打开/关闭预下载自动处理；开后先等 COOLDOWN_SEC 再调度第一条。

        关闭时不中断当前条：图集/视频下完本条后再停。
        persist=True（默认）时写入 user.txt；启动恢复用 persist=False。
        notify=None 时跟 persist：用户点开关才出气泡，启动恢复不打扰。
        """
        on = bool(on)
        if notify is None:
            notify = bool(persist)
        prev = bool(getattr(self, "_pre_dl_auto_process", False))
        self._pre_dl_auto_process = on
        if prev != on:
            log.info("预下载自动处理 %s → %s", "开" if prev else "关", "开" if on else "关")
        page = getattr(self, "page_download", None)
        if page is not None:
            page.sw_pre_dl_auto.setChecked(bool(on))
            page.home.sync_state()
        try:
            led = getattr(self, "led_pre_dl", None)
            if led is not None and bool(led.isChecked()) != bool(on):
                led.setChecked(bool(on))
        except Exception:
            log.exception("同步顶栏预下载开关失败")
        if persist:
            try:
                prefs = getattr(self, "_user_prefs", None)
                if isinstance(prefs, dict):
                    ca = prefs.get("clipboard_auto")
                    if not isinstance(ca, dict):
                        ca = {}
                        prefs["clipboard_auto"] = ca
                    ca["auto_process"] = on
                self._schedule_save_user_prefs()
            except Exception:
                log.exception("保存预下载开关到 user.txt 失败")
        arm = getattr(self, "_pre_dl_arm_timer", None)
        if not on:
            if arm is not None:
                arm.stop()
            running = bool(getattr(self, "_pre_dl_running", False))
            if running:
                self._pre_dl_stop_after_current = True
            else:
                self._pre_dl_stop_after_current = False
            if notify and prev:
                if running and self._pre_dl_current_is_gallery():
                    self._show_pre_dl_switch_toast(
                        "下完本集即停", accent="info", stay=2200,
                    )
                elif running:
                    self._show_pre_dl_switch_toast(
                        "下完本条即停", accent="info", stay=2200,
                    )
                else:
                    self._show_pre_dl_switch_toast(
                        "已关", accent="info", stay=1600,
                    )
            return
        # 开：取消「下完再停」，先记冷却，3 秒后再拉第一条（关→开也重新等）
        self._pre_dl_stop_after_current = False
        store = getattr(self, "_pre_dl_store", None)
        if store is not None:
            try:
                store.mark_finished()
            except OSError:
                self._pause_pre_dl_on_write_error()
                return
        if notify and not prev:
            self._show_pre_dl_switch_toast("已开", accent="ok", stay=1600)
        try:
            from utils.pre_download import COOLDOWN_SEC
            ms = max(0, int(float(COOLDOWN_SEC) * 1000))
        except Exception:
            ms = 3000
        if arm is not None:
            arm.start(ms)
        else:
            QTimer.singleShot(ms, self._pre_dl_try_schedule)

    def _pre_dl_try_schedule(self):
        """空闲 + 开关开 + 冷却结束 → 看队头并自动处理（不提前出队）。"""
        if getattr(self, "_data_backup_worker", None) is not None or getattr(self, "_data_restore_pending", False):
            return
        if getattr(self, "_pre_dl_running", False):
            return
        # 批处理是用户手动开的，优先级最高：暂停期间不抢下载页
        if getattr(self, "_pre_dl_paused_for_batch", False):
            return
        # 保险开关：关着 / 已点「下完再停」只保留队列，不自动开跑
        if not self.is_pre_dl_auto_process_enabled():
            return
        if getattr(self, "_pre_dl_stop_after_current", False):
            return
        store = getattr(self, "_pre_dl_store", None)
        if store is None or not store.total_count():
            return
        remaining = store.cooldown_remaining()
        if remaining > 0:
            self._pre_dl_arm_timer.start(max(1, int(remaining * 1000) + 1))
            return
        if self._is_any_download_busy():
            return
        # 只 peek：开跑期间记录仍在队列里，记数不减
        item = store.peek_next()
        if not item:
            return
        plat, url = item
        self._pre_dl_start(plat, url)

    def retry_failed_download(self, url):
        """重试失败记录，不切换自动下载设置。"""
        from utils.pre_download import PLATFORMS
        if getattr(self, "_data_restore_pending", False) or getattr(self, "_data_backup_worker", None) is not None:
            return "正在备份或恢复数据，请稍后重试"
        if self._is_any_download_busy() or self._pre_dl_paused_for_batch:
            return "有下载正在进行，请稍后重试"
        if url not in self._pre_dl_store.failed:
            return "这条记录已变更，请刷新"
        try:
            plat = self._detect_pre_download_platform(url)
            if not plat:
                plat = self.page_douyin._batch_platform_for(url)
        except ValueError:
            return "链接格式无效，请核对原文"
        if plat not in PLATFORMS:
            return "未识别平台，请核对链接或白名单"
        self._failed_retry_url = url
        self._pre_dl_start(plat, url)
        return "正在重新下载"

    def _pre_dl_start(self, plat: str, url: str):
        """按平台启动一条下载（不依赖侧栏开关；静默后台，不跳转页面）。"""
        url = (url or "").strip()
        plat = (plat or "").strip()
        if not url or not plat:
            return
        log.info("预下载开跑 platform=%s url=%s", plat, url[:100])
        self._pre_dl_running = True
        self._pre_dl_current_plat = plat
        self._pre_dl_current_url = url
        download = getattr(self, "page_download", None)
        if download is not None and download.current_section() == "home":
            download.home.refresh()
        self._pre_dl_was_busy = False
        self._pre_dl_saw_download = False
        self._pre_dl_idle_gap_rounds = 0
        self._pre_dl_user_cancelled = False
        self._pre_dl_cancel_blocked = False
        self._pre_dl_start_retry = False
        job = self._pre_dl_job = object()

        def launch(page):
            if not self._pre_dl_running or self._pre_dl_job is not job:
                return
            try:
                page._start_flow(False)
            except Exception:
                log.exception("下载子页启动失败 platform=%s", plat)
                if self._pre_dl_running and self._pre_dl_job is job:
                    self._pre_dl_finish_current(ok=False)

        try:
            self._pre_dl_idle_timer.stop()
        except Exception:
            pass

        def prepare():
            if not self._pre_dl_running or self._pre_dl_job is not job:
                return
            try:
                # 每条开跑清掉上一次成功标志，避免解析→下载空档误删队
                page = self._pre_dl_page_for(plat, create=True)
                if page is None:
                    raise RuntimeError(f"下载页未加载：{plat}")
                page._last_download_ok = False
                page._pre_dl_hard_fail = False
                editor = getattr(page, "url_edit", None)
                if editor is None and plat == "ehentai":
                    editor = getattr(self.page_gallery, "url_edit", None)
                if editor is not None:
                    editor.setText(url)
                QTimer.singleShot(0, lambda: launch(page))
                # 若子页未立刻报 busy，稍后仍由定时器/超时收口
                QTimer.singleShot(1500, lambda: self._pre_dl_check_started() if self._pre_dl_job is job else None)
            except Exception:
                log.exception("预下载启动失败 platform=%s", plat)
                if getattr(self, "_failed_retry_url", "") == url:
                    self._pre_dl_finish_current(ok=False)
                    return
                # 启动失败：移入无法处理，避免反复开跑同一条
                write_failed = False
                try:
                    store = getattr(self, "_pre_dl_store", None)
                    if store is not None and not store.move_to_failed(plat, url, finished_at=time.time()):
                        store.mark_finished()
                except OSError:
                    write_failed = True
                    self._pause_pre_dl_on_write_error()
                self._pre_dl_running = False
                self._pre_dl_current_plat = ""
                self._pre_dl_current_url = ""
                self._refresh_pre_dl_panels(plat)
                if write_failed:
                    return
                self._show_pre_dl_switch_toast(
                    "无法处理", hint="无法启动", err=1, accent="err", stay=1800,
                )

        if getattr(self, "_failed_retry_url", "") == url:
            # 先占用下载任务并绘制重试状态，再按需创建平台页。
            QTimer.singleShot(0, prepare)
        else:
            prepare()

    def _pre_dl_check_started(self):
        """启动后仍完全空闲 → 再给一段时间；仍无活动才按失败收口。"""
        if not getattr(self, "_pre_dl_running", False):
            return
        if getattr(self, "_pre_dl_was_busy", False):
            return
        if self._is_any_download_busy(ignore_pre_dl_flag=True):
            self._pre_dl_was_busy = True
            return
        # 图集/视频可能启动较慢：再等一轮
        if not getattr(self, "_pre_dl_start_retry", False):
            self._pre_dl_start_retry = True
            job = self._pre_dl_job
            QTimer.singleShot(2500, lambda: self._pre_dl_check_started() if self._pre_dl_job is job else None)
            return
        self._pre_dl_start_retry = False
        log.warning("预下载启动后无活动 platform=%s", getattr(self, "_pre_dl_current_plat", ""))
        # 无活动视为失败：不删记录，只收口 + 冷却
        self._pre_dl_finish_current(ok=False)

    def _highlight(self, active_btn):
        self._set_clock_btn_active(False)
        btn_about = getattr(self, "btn_overview", None) or getattr(self, "btn_settings", None)
        for b in self.side_btns:
            self._set_nav_active(b, b is active_btn)
        # 底栏「系统总览」选中态
        if btn_about is not None:
            self._set_nav_active(btn_about, active_btn is btn_about)
        # polish 会打乱叠放顺序，立刻把 LED 抬回最上
        self._raise_side_leds()

    @staticmethod
    def _set_nav_active(button, active):
        if button.property("active") == active:
            return
        button.setProperty("active", active)
        button.setCursor(Qt.ArrowCursor if active else Qt.PointingHandCursor)
        style = button.style()
        style.unpolish(button)
        style.polish(button)

    def _raise_side_leds(self):
        """保证侧栏 LED / 预下载角标画在对应菜单按钮之上。"""
        for led in (
            getattr(self, "led_quick", None),
            getattr(self, "led_fast", None), getattr(self, "led_shot", None),
            getattr(self, "led_region_rec", None),
            getattr(self, "clip_owner_paste", None),
            getattr(self, "clip_owner_gamebrain", None),
        ):
            if led is None:
                continue
            try:
                if isinstance(led, SidePreDlBadge):
                    if led.count() > 0:
                        led.show()
                        led.raise_()
                else:
                    led.show()
                    led.raise_()
            except Exception:
                pass
        # 预/批互斥，只抬正在显示的那一个
        for batch, pre in (
            (getattr(self, "badge_batch_download", None), getattr(self, "badge_pre_download", None)),
        ):
            winner = None
            if batch is not None and batch.count() > 0:
                winner = batch
            elif pre is not None and pre.count() > 0:
                winner = pre
            if winner is not None and winner.isVisible():
                try:
                    winner.raise_()
                except Exception:
                    pass
        # 视频/图集进度线贴按钮底边，也需抬到按钮之上
        for prog in (
            getattr(self, "download_side_prog", None),
        ):
            if prog is not None and prog.isVisible():
                try:
                    prog.raise_()
                except Exception:
                    pass
        self._clip_nav_overlays()

    def _nav_overlay_host(self):
        """菜单浮动层的父级：导航视口（才能被滚动裁切）。"""
        nav = getattr(self, "nav_scroll", None)
        if nav is not None:
            try:
                return nav.viewport()
            except Exception:
                pass
        return getattr(self, "side_wrap", None)

    def _iter_nav_overlays(self):
        for w in (
            getattr(self, "led_quick", None),
            getattr(self, "led_fast", None),
            getattr(self, "led_shot", None),
            getattr(self, "led_region_rec", None),
            getattr(self, "badge_pre_download", None),
            getattr(self, "badge_batch_download", None),
            getattr(self, "download_side_prog", None),
            getattr(self, "clip_owner_paste", None),
            getattr(self, "clip_owner_gamebrain", None),
        ):
            if w is not None:
                yield w

    def _reparent_nav_overlays(self):
        host = self._nav_overlay_host()
        if host is None:
            return
        for w in self._iter_nav_overlays():
            try:
                if w.parentWidget() is not host:
                    w.setParent(host)
                w.installEventFilter(self)
            except Exception:
                pass

    def _clip_overlay_to_nav_btn(self, overlay, btn):
        """菜单浮动开关：滚出视口则隐藏；半露出则裁切。

        空 QRegion 在 Qt 里常被当成「不裁」，按钮消失后开关还会露在外面。
        """
        if overlay is None or btn is None:
            return
        nav = getattr(self, "nav_scroll", None)
        host = overlay.parentWidget()
        if nav is None or host is None:
            try:
                overlay.clearMask()
            except Exception:
                pass
            return
        try:
            vp = nav.viewport()
            btn_in_host = QRect(btn.mapTo(host, QPoint(0, 0)), btn.size())
            if host is vp:
                vp_in_host = vp.rect()
            else:
                vp_in_host = QRect(vp.mapTo(host, QPoint(0, 0)), vp.size())
            vis_btn = btn_in_host.intersected(vp_in_host)
            geo = overlay.geometry()
            vis = geo.intersected(vis_btn)
            # 侧栏进度线解析态可能只有 1–2px 高；旧阈值 height<2 会把「解析中」线直接藏掉，
            # 造成页内有灰线、菜单按钮底边却没有的不同步。
            min_h = 1 if isinstance(overlay, SideProgressLine) else 2
            if vis.width() < 2 or vis.height() < min_h:
                overlay.hide()
                overlay.clearMask()
                return
            if vis == geo:
                overlay.clearMask()
            else:
                overlay.setMask(QRegion(vis.translated(-geo.x(), -geo.y())))
        except Exception:
            try:
                overlay.clearMask()
            except Exception:
                pass

    def _clip_nav_overlays(self):
        """导航区内所有浮动层跟对应按钮一起裁切。"""
        for overlay, btn in (
            (getattr(self, "led_quick", None), getattr(self, "btn_quick_input", None)),
            (getattr(self, "led_fast", None), getattr(self, "btn_fast", None)),
            (getattr(self, "led_shot", None), getattr(self, "btn_shot", None)),
            (getattr(self, "led_region_rec", None), getattr(self, "btn_region_rec", None)),
            (getattr(self, "badge_pre_download", None), getattr(self, "btn_download", None)),
            (getattr(self, "badge_batch_download", None), getattr(self, "btn_download", None)),
            (getattr(self, "download_side_prog", None), getattr(self, "btn_download", None)),
            (getattr(self, "clip_owner_paste", None), getattr(self, "btn_paste", None)),
            (getattr(self, "clip_owner_gamebrain", None), getattr(self, "btn_gamebrain", None)),
        ):
            if overlay is None or btn is None:
                continue
            self._clip_overlay_to_nav_btn(overlay, btn)

    def _reposition_leds(self):
        margin_right = 6
        for button_name, overlay_name in (
            ("btn_quick_input", "led_quick"), ("btn_fast", "led_fast"),
            ("btn_shot", "led_shot"), ("btn_region_rec", "led_region_rec"),
            ("btn_paste", "clip_owner_paste"), ("btn_gamebrain", "clip_owner_gamebrain"),
        ):
            btn = getattr(self, button_name, None)
            overlay = getattr(self, overlay_name, None)
            if btn is not None and overlay is not None:
                self._align_nav_overlay(btn, overlay, margin_right)
        self._reposition_count_badge_pair(
            getattr(self, "badge_batch_download", None),
            getattr(self, "badge_pre_download", None),
            getattr(self, "btn_download", None), margin_right,
        )
        self._reposition_download_prog()
        self._raise_side_leds()
        self._clip_nav_overlays()
        if self.side_wrap.underMouse():
            self._sync_side_hover(self.side_wrap.mapFromGlobal(QCursor.pos()))

    def _sync_side_hover(self, pos):
        # 浮动开关与菜单是兄弟控件。直接在列表内命中行，保留开关的点击行为。
        button = None
        if pos is not None:
            viewport = self.nav_scroll.viewport()
            if viewport.rect().contains(viewport.mapFrom(self.side_wrap, pos)):
                hit = self.nav_container.childAt(self.nav_container.mapFrom(self.side_wrap, pos))
                if isinstance(hit, SideMenuButton):
                    button = hit
            elif self.btn_overview.isVisible() and self.btn_overview.geometry().contains(pos):
                button = self.btn_overview
        old = self._hovered_side_button
        if old is button:
            return
        self._hovered_side_button = button
        if old is not None:
            old._row_hovered = False
            old.update()
        if button is not None:
            button._row_hovered = True
            button.update()

    @staticmethod
    def _align_nav_overlay(btn, overlay, gap):
        origin = btn.mapTo(overlay.parentWidget(), btn.rect().topRight())
        overlay.move(origin.x() - overlay.width() - gap,
                     origin.y() + btn.height() // 2 - overlay.height() // 2)

    def _sync_side_count_pairs(self):
        """预/批共用数字列宽：两位起，随较大那个 N 加位，汉字列不动。"""
        for pre, batch in (
            (
                getattr(self, "badge_pre_download", None),
                getattr(self, "badge_batch_download", None),
            ),
        ):
            ns = []
            for b in (pre, batch):
                if b is not None and b.count() > 0:
                    ns.append(b.count())
            slots = max([2] + [len(str(n)) for n in ns])
            for b in (pre, batch):
                if b is not None and b.count() > 0:
                    try:
                        b.set_digit_slots(slots)
                    except Exception:
                        pass

    def _reposition_count_badge_pair(self, batch, pre, btn, margin_right: int = 6):
        """预/批互斥：有批只显示批，否则显示预。"""
        if btn is None:
            return
        use_batch = batch is not None and batch.count() > 0
        shown = None
        hidden = []
        if use_batch:
            shown = batch
            if pre is not None:
                hidden.append(pre)
        else:
            if batch is not None:
                hidden.append(batch)
            if pre is not None and pre.count() > 0:
                shown = pre
            elif pre is not None:
                hidden.append(pre)
        for b in hidden:
            try:
                b.hide()
            except Exception:
                pass
        if shown is None:
            return
        self._align_nav_overlay(btn, shown, margin_right)
        shown.show()
        shown.raise_()
        self._clip_overlay_to_nav_btn(shown, btn)

    def _sync_side_badge_padding(self):
        """叠放后宽度与单条相同，清掉旧的并排加宽标记。"""
        for btn in (
            getattr(self, "btn_download", None),
        ):
            if btn is None:
                continue
            if not btn.property("hasDualBadge"):
                continue
            btn.setProperty("hasDualBadge", False)
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)

    def _toggle_region_recording(self, on):
        # 开关只反映实际录制状态，框选或取消时不能误亮。
        self.led_region_rec.setChecked(not on)
        page = self._ensure_page("region_rec")
        if page is not None:
            if on:
                page._on_hotkey_start()
            else:
                page._on_hotkey_stop()

    def _on_region_rec_recording(self, recording: bool):
        led = getattr(self, "led_region_rec", None)
        if led is not None:
            led.setToolTip("停止录制并保存" if recording else "选择录屏区域，确认后开始录制")
            led.setChecked(recording, animated=True)

    def _reposition_side_prog(self, line, btn):
        """把进度线贴在指定侧栏按钮底边上（与按钮同宽，左右各缩 8px 对齐内边距）。

        按钮嵌在可滚动导航容器里，浮动层挂在视口上，用 mapTo 换到视口坐标。
        """
        wrap = (line.parentWidget() if line is not None else None) or self._nav_overlay_host()
        if line is None or btn is None or wrap is None:
            return
        tl = btn.mapTo(wrap, btn.rect().topLeft())
        r = QRect(tl, btn.size())
        inset = 8  # 与 #SideBar QPushButton[kind=side] padding 一致
        x = r.x() + inset
        w = max(8, r.width() - inset * 2)
        lh = line.line_height() if hasattr(line, "line_height") else 2
        y = r.y() + r.height() - lh  # 贴底边（解析 1px / 下载 2px）
        line.setGeometry(x, y, w, lh)
        if line.isVisible():
            line.raise_()
        self._clip_overlay_to_nav_btn(line, btn)

    def _reposition_download_prog(self):
        """把进度线贴在「下载助手」按钮底边上。"""
        self._reposition_side_prog(
            getattr(self, "download_side_prog", None),
            getattr(self, "btn_download", None),
        )

    def eventFilter(self, obj, event):
        nav = getattr(self, "nav_scroll", None)
        if obj is getattr(self, "side_wrap", None):
            if event.type() in (QEvent.HoverEnter, QEvent.HoverMove):
                self._sync_side_hover(event.pos())
            elif event.type() in (QEvent.Leave, QEvent.Hide):
                self._sync_side_hover(None)
        if obj is getattr(self, "nav_container", None) and event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            self._nav_align_timer.start(0)
        if obj is nav and event.type() == QEvent.Resize:
            self._sync_nav_scroll_btns()
        if event.type() == QEvent.Wheel and self._is_nav_wheel_source(obj):
            return self._apply_nav_wheel(event)
        rename_btns = getattr(self, "_side_header_rename_btns", None) or {}
        if obj in rename_btns.values():
            t = event.type()
            if t == QEvent.Enter:
                self._paint_section_rename_icon(obj, hover=True)
            elif t == QEvent.Leave:
                self._paint_section_rename_icon(obj, hover=False)
        return super().eventFilter(obj, event)

    def _is_nav_wheel_source(self, obj) -> bool:
        """滚轮落在侧栏菜单区域（含箭头、视口、分区头、浮动开关）时由我们接管。"""
        if obj is None:
            return False
        nav = getattr(self, "nav_scroll", None)
        if obj in (
            nav,
            getattr(self, "nav_container", None),
            getattr(self, "btn_nav_up", None),
            getattr(self, "btn_nav_down", None),
        ):
            return True
        if nav is not None:
            try:
                if obj is nav.viewport() or obj is nav.verticalScrollBar():
                    return True
            except Exception:
                pass
        for widgets in (getattr(self, "_side_headers", None) or {}).values():
            for hw in widgets or []:
                if obj is hw:
                    return True
                try:
                    if hw.isAncestorOf(obj):
                        return True
                except Exception:
                    pass
        try:
            for w in self._iter_nav_overlays():
                if obj is w:
                    return True
        except Exception:
            pass
        return False

    def _apply_nav_wheel(self, event) -> bool:
        """侧栏滚轮：一次物理拨动只挪 18px。

        Windows 默认「滚动三行」会连发 3 条 Wheel（或 angleDelta=360），
        按幅度换算会刚好等于一条菜单高。这里忽略幅度，短时合并成一步。
        """
        nav = getattr(self, "nav_scroll", None)
        if nav is None:
            return False
        try:
            bar = nav.verticalScrollBar()
        except Exception:
            return False
        pd_y = 0
        ad_y = 0
        inverted = False
        try:
            pd = event.pixelDelta()
            if pd is not None:
                pd_y = int(pd.y())
        except Exception:
            pd_y = 0
        try:
            ad_y = int(event.angleDelta().y())
        except Exception:
            ad_y = 0
        try:
            inverted = bool(event.inverted())
        except Exception:
            inverted = False
        if inverted:
            pd_y = -pd_y
            ad_y = -ad_y
        if not pd_y and not ad_y:
            return True

        now = time.perf_counter()
        last = float(getattr(self, "_nav_wheel_last_t", 0.0) or 0.0)

        # 触控板/高精度滚轮像素滚动：没有「一格三发」，按像素缩并封顶
        if pd_y and abs(ad_y) < 120:
            dy = int(round(pd_y / 2.0)) or (1 if pd_y > 0 else -1)
            dy = max(-16, min(16, dy))
            bar.setValue(bar.value() - dy)
            self._nav_wheel_last_t = now
            return True

        # 鼠标滚轮：90ms 内的重复事件视为同一格（三行设定）
        if (now - last) < _NAV_WHEEL_COALESCE_S:
            return True
        self._nav_wheel_last_t = now
        sign = 1 if (ad_y or pd_y) > 0 else -1
        bar.setValue(bar.value() - sign * _NAV_WHEEL_STEP)
        return True

    def _nudge_nav_scroll(self, direction: int):
        """direction: -1 上 / +1 下。点击箭头仍按约一条菜单高。"""
        nav = getattr(self, "nav_scroll", None)
        if nav is None:
            return
        bar = nav.verticalScrollBar()
        step = max(24, int(bar.singleStep() or 0), 36)
        bar.setValue(bar.value() + int(direction) * step)

    def _sync_nav_scroll_btns(self, *_args):
        """无溢出或到顶/到底时禁用对应箭头。"""
        nav = getattr(self, "nav_scroll", None)
        up = getattr(self, "btn_nav_up", None)
        down = getattr(self, "btn_nav_down", None)
        if nav is None or up is None or down is None:
            return
        bar = nav.verticalScrollBar()
        vmin, vmax = bar.minimum(), bar.maximum()
        val = bar.value()
        overflow = vmax > vmin
        up.setEnabled(overflow and val > vmin)
        down.setEnabled(overflow and val < vmax)
        up.setCursor(Qt.PointingHandCursor if up.isEnabled() else Qt.ArrowCursor)
        down.setCursor(Qt.PointingHandCursor if down.isEnabled() else Qt.ArrowCursor)
        up.hide()
        down.hide()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._reposition_leds)
        QTimer.singleShot(0, self._sync_nav_scroll_btns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "side_wrap"):
            self.side_wrap.setFixedWidth(_SIDE_W if self.width() >= 1080 else 178)
            compact = self.height() < 845
            if compact != getattr(self, "_compact_nav", None):
                self._compact_nav = compact
                self.nav_layout.setSpacing(3 if compact else 4)
                for btn in self.side_btns:
                    btn.setFixedHeight(26 if compact else 29)
            self._nav_align_timer.start(0)
        self._reposition_leds()
        self._sync_nav_scroll_btns()
        # 窗口大小变化写入 user.txt（防抖）；恢复几何时跳过
        if not getattr(self, "_restoring_geometry", False):
            try:
                self._schedule_save_user_prefs()
            except Exception:
                log.exception("窗口尺寸变化后保存偏好失败")

    def changeEvent(self, event):
        super().changeEvent(event)
        try:
            if event.type() == QEvent.WindowStateChange:
                self._resize_border.sync()
                if hasattr(self, "window_controls"):
                    self.window_controls.update()
                if not getattr(self, "_restoring_geometry", False):
                    self._schedule_save_user_prefs()
        except Exception:
            log.exception("窗口状态变化后保存偏好失败")

    def _on_video_nav_progress(self, active: bool, pct: int, color: str):
        """视频分页解析/下载 → 侧栏「下载助手」底边细线。"""
        self._note_download_progress("video", active, pct, color)

    def _on_audio_nav_progress(self, active: bool, pct: int, color: str):
        """音频分页解析/下载 → 侧栏「下载助手」底边细线。"""
        self._note_download_progress("audio", active, pct, color)

    def _on_gallery_nav_progress(self, active: bool, pct: int, color: str):
        """图集分页解析/下载 → 侧栏「下载助手」底边细线。"""
        self._note_download_progress("gallery", active, pct, color)

    def _note_download_progress(self, group: str, active: bool, pct: int, color: str):
        state = getattr(self, "_download_prog", None)
        if not isinstance(state, dict):
            self._download_prog = {}
            state = self._download_prog
        try:
            shown = int(pct if pct is not None else 0)
        except (TypeError, ValueError):
            shown = 0
        state[group] = (bool(active), shown, color or "")
        self._paint_download_side_prog()

    def _paint_download_side_prog(self):
        """一条侧栏线：当前分页在忙就画它，否则画另一个正在跑的分页。"""
        bar = getattr(self, "download_side_prog", None)
        if bar is None:
            return
        state = getattr(self, "_download_prog", None) or {}
        page = getattr(self, "page_download", None)
        current = "video"
        if page is not None and hasattr(page, "current_section"):
            try:
                current = page.current_section() or "video"
            except Exception:
                current = "video"
        order = [current] + [key for key in ("video", "audio", "gallery") if key != current]
        chosen = None
        for key in order:
            item = state.get(key) or (False, 0, "")
            if item[0]:
                chosen = item
                break
        if chosen is None:
            bar.set_progress(False, 0, "")
        else:
            bar.set_progress(True, chosen[1], chosen[2])
        self._reposition_download_prog()

    def _active_download_tasks(self) -> list:
        """收集当前仍在跑的下载任务名称（不含解析-only）。

        覆盖：视频下载（抖音 / B站 / YouTube）、图集下载（e-hentai / pixiv）。
        """
        labels = []

        def _dl_running(page) -> bool:
            if page is None:
                return False
            w = getattr(page, "_dl_worker", None)
            try:
                return bool(w is not None and w.isRunning())
            except Exception:
                return False

        video = getattr(self, "page_douyin", None)  # PageVideo 容器
        if video is not None:
            if _dl_running(getattr(video, "page_douyin", None)):
                labels.append("视频下载 · 抖音")
            if _dl_running(getattr(video, "page_bilibili", None)):
                labels.append("视频下载 · B站")
            if _dl_running(getattr(video, "page_youtube", None)):
                labels.append("视频下载 · YouTube")
        audio = getattr(self, "page_audio", None)
        if audio is not None and _dl_running(getattr(audio, "page_qishui", None)):
            labels.append("音频下载 · 汽水音乐")

        gal = getattr(self, "page_gallery", None)
        if gal is not None:
            if _dl_running(getattr(gal, "page_eh", None)):
                labels.append("图集下载 · e-hentai")
            if _dl_running(getattr(gal, "page_pixiv", None)):
                labels.append("图集下载 · pixiv")

        return labels

    def _confirm_close_while_downloading(self, tasks: list) -> bool:
        """下载进行中关窗：一次确认。确定关闭=关，取消关闭=不关。"""
        from PyQt5.QtWidgets import QMessageBox

        names = "\n".join(f"  · {t}" for t in (tasks or []))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("下载进行中")
        box.setText(
            f"当前仍有下载任务未完成：\n{names}\n\n"
            "关闭程序将中断下载。"
        )
        btn_close = box.addButton("确定关闭", QMessageBox.AcceptRole)
        btn_back = box.addButton("取消关闭", QMessageBox.RejectRole)
        box.setDefaultButton(btn_back)
        box.exec_()
        return box.clickedButton() is btn_close

    def _set_pre_dl_ui_frozen(self, frozen: bool):
        """批处理期间锁住预下载开关（顶栏「预」+ 下载助手），不改开关本身的开/关。"""
        frozen = bool(frozen)
        led = getattr(self, "led_pre_dl", None)
        if led is not None and hasattr(led, "setFrozen"):
            try:
                led.setFrozen(frozen)
            except Exception:
                log.exception("冻结顶栏预下载开关失败 frozen=%s", frozen)
        try:
            sw = getattr(getattr(self, "page_download", None), "sw_pre_dl_auto", None)
            if sw is not None and hasattr(sw, "setFrozen"):
                sw.setFrozen(frozen)
                self.page_download.home.sync_state()
        except Exception:
            log.exception("冻结下载助手预下载开关失败 frozen=%s", frozen)

    def _kick_pending_batch(self):
        """预下载当前条结束后，启动已排队的批处理。"""
        pv = getattr(self, "page_douyin", None)
        if pv is None:
            return
        if not getattr(pv, "_batch_mode", False):
            return
        if getattr(pv, "_batch_active", False):
            return
        if getattr(pv, "_batch_stop_requested", False):
            return
        try:
            pv._batch_next()
        except Exception:
            log.exception("预下载让路后启动批处理失败")

    def _pre_dl_yield_to_batch(self) -> bool:
        """批处理优先：不再开下一条预下载；若正在下，等当前条完成再让路。

        返回 True = 当前条还在下，批处理需要等。
        """
        self._pre_dl_paused_for_batch = True
        try:
            self._pre_dl_arm_timer.stop()
        except Exception:
            pass
        self._set_pre_dl_ui_frozen(True)
        if not getattr(self, "_pre_dl_running", False):
            self._batch_waiting_pre_dl = False
            return False
        plat = getattr(self, "_pre_dl_current_plat", "") or ""
        url = getattr(self, "_pre_dl_current_url", "") or ""
        self._batch_waiting_pre_dl = True
        log.info("批处理排队：等预下载当前条下完 platform=%s url=%s", plat, url[:80])
        return True

    def _pre_dl_resume_after_batch(self):
        """批处理结束：解开预下载开关；开关仍开则稍后继续队列。"""
        self._batch_waiting_pre_dl = False
        was = bool(getattr(self, "_pre_dl_paused_for_batch", False))
        self._pre_dl_paused_for_batch = False
        self._set_pre_dl_ui_frozen(False)
        if not was:
            return
        if getattr(self, "_pre_dl_running", False):
            return
        if not self.is_pre_dl_auto_process_enabled():
            return
        log.info("批处理结束，预下载准备恢复")
        QTimer.singleShot(800, self._pre_dl_try_schedule)

    def set_clipboard_auto_frozen(self, frozen: bool) -> bool:
        """批处理进行中：冻结速存「开始记录F6」、记录卡，并让预下载让路。

        F6 热键仍可中止批处理。预下载开关保持原状态，只是暂时不能点。
        返回 True = 预下载当前条还在下，批处理应等它完成。
        """
        frozen = bool(frozen)
        pf = getattr(self, "page_fast", None)
        if pf is not None and hasattr(pf, "set_record_btn_frozen"):
            try:
                pf.set_record_btn_frozen(frozen)
            except Exception:
                log.exception("设置速存记录 UI 冻结失败 frozen=%s", frozen)
        waiting = False
        if frozen:
            try:
                waiting = bool(self._pre_dl_yield_to_batch())
            except Exception:
                log.exception("批处理开始时暂停预下载失败")
        else:
            try:
                self._pre_dl_resume_after_batch()
            except Exception:
                log.exception("批处理结束时恢复预下载失败")
        return waiting

    def set_close_button_frozen(self, frozen: bool):
        """冻结/解冻标题栏关闭按钮（截图编辑等会话期间禁止关主程序）。

        Windows：灰化系统菜单 SC_CLOSE，标题栏 × 同步不可点。
        同时记标志，closeEvent / Alt+F4 一律 ignore，双保险。
        """
        frozen = bool(frozen)
        self._close_button_frozen = frozen
        if not sys.platform.startswith("win"):
            return
        try:
            hwnd = int(self.winId())
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            # False=取当前菜单副本；改 Enable 后需 DrawMenuBar 刷新标题栏
            hmenu = user32.GetSystemMenu(hwnd, False)
            if not hmenu:
                return
            SC_CLOSE = 0xF060
            MF_BYCOMMAND = 0x00000000
            MF_ENABLED = 0x00000000
            MF_GRAYED = 0x00000001
            MF_DISABLED = 0x00000002
            if frozen:
                user32.EnableMenuItem(
                    hmenu, SC_CLOSE, MF_BYCOMMAND | MF_GRAYED | MF_DISABLED
                )
            else:
                user32.EnableMenuItem(hmenu, SC_CLOSE, MF_BYCOMMAND | MF_ENABLED)
            user32.DrawMenuBar(hwnd)
        except Exception:
            log.exception("设置主窗关闭按钮冻结失败 frozen=%s", frozen)


    def _log_close_event_diag(self, event):
        """只记关窗诊断信息，不改变是否接受关闭。"""
        try:
            try:
                spontaneous = bool(event.spontaneous())
            except Exception:
                spontaneous = "?"
            try:
                frozen = bool(getattr(self, "_close_button_frozen", False))
            except Exception:
                frozen = "?"
            worker = "None"
            try:
                w = getattr(self, "_data_backup_worker", None)
                if w is not None:
                    worker = type(w).__name__
                    running = getattr(w, "isRunning", None)
                    if callable(running):
                        try:
                            worker = "%s running=%s" % (worker, bool(running()))
                        except Exception:
                            pass
            except Exception:
                worker = "?"
            log.info(
                "关窗请求 spontaneous=%s frozen=%s backup_worker=%s fg=%s",
                spontaneous,
                frozen,
                worker,
                _foreground_window_info(),
            )
        except Exception:
            pass

    def closeEvent(self, event):
        """关闭主窗口前，先停掉所有后台线程，避免 QThread destroyed 崩溃。

        子页挂在 QStackedWidget 里，Qt 不会单独触发它们的 closeEvent，
        必须在这里统一调用各页的 shutdown() / stop_background_checks()。

        若有下载任务进行中：弹窗确认一次，取消则忽略关窗。
        """
        try:
            self._log_close_event_diag(event)
        except Exception:
            pass
        if getattr(self, "_data_backup_worker", None) is not None:
            event.ignore()
            return
        # 截图编辑等：关闭按钮已冻结，Alt+F4 / 任务栏关闭也一律拦住
        if getattr(self, "_close_button_frozen", False):
            event.ignore()
            return

        # 下载中 → 确认一次；取消则不关
        try:
            tasks = self._active_download_tasks()
        except Exception:
            log.exception("检测下载任务失败")
            tasks = []
        if tasks:
            try:
                if not self._confirm_close_while_downloading(tasks):
                    event.ignore()
                    return
            except Exception:
                log.exception("关窗下载确认弹窗失败，按取消处理")
                event.ignore()
                return

        self._closing = True
        # 关窗前落盘用户习惯（速存/截图路径与开关等）与后台写入队列
        try:
            store = getattr(self, "_pre_dl_store", None)
            if store is not None and hasattr(store, "flush"):
                store.flush(timeout=2.0)
        except Exception:
            log.exception("关窗刷盘预下载队列失败")
        try:
            self._save_user_prefs()
        except Exception:
            log.exception("关窗保存用户偏好失败")

        try:
            idle = getattr(self, "_clock_idle", None)
            if idle is not None:
                idle.shutdown()
        except Exception:
            log.exception("关窗停止电子钟空闲监听失败")

        # 低级键盘钩子必须在拆界面之前卸掉。aboutToQuit 里再卸就晚了，
        # 回调会打到正在销毁的 Qt 对象上。
        try:
            self.hotkey_manager.native.release()
            system = getattr(self, "_quick_system", None)
            if system is not None:
                system.release()
        except Exception:
            log.exception("关窗卸下急速输入法失败")

        # 顺序：下载类 → 其它；关窗前统一停各页后台任务
        pages = (
            getattr(self, "page_fast", None),
            getattr(self, "page_voice", None),    # 语音录入（录音 + 转写结果）
            getattr(self, "page_auk", None),     # 音频处理（AUK / CosVoice3）
            getattr(self, "page_text_editor", None),  # 文本编辑
            getattr(self, "page_google_translate", None),
            getattr(self, "page_custom_keys", None),
            getattr(self, "page_douyin", None),   # PageVideo：内含抖音/B站/YouTube
            getattr(self, "page_audio", None),
            getattr(self, "page_gallery", None),
            getattr(self, "page_ratio", None),      # 工具·小偏门
            getattr(self, "page_tz_fx", None),
            getattr(self, "page_yun", None),      # 中转站（本进程拉起的 Yun）
        getattr(self, "page_boot", None),     # 开机员（记录当前目录的后台线程）
            getattr(self, "page_sub_usage", None),  # 订阅用量（重置计时）
            getattr(self, "page_overview", None),
            getattr(self, "page_shot", None),
            getattr(self, "page_region_rec", None),
            getattr(self, "page_paste", None),
            getattr(self, "page_quick_input", None),
            getattr(self, "page_img_proc", None),
            getattr(self, "page_video_proc", None),
        )
        for p in pages:
            if p is None:
                continue
            for meth_name in ("shutdown", "stop_background_checks"):
                fn = getattr(p, meth_name, None)
                if not callable(fn):
                    continue
                try:
                    fn()
                except Exception:
                    log.exception("关窗停止页面任务失败 page=%s meth=%s",
                                  type(p).__name__, meth_name)
                break  # 同一页有 shutdown 就不再调 stop_background_checks
        if getattr(self, "page_yun", None) is None:
            try:
                from utils import yun_host
                yun_host.shutdown(timeout=0.6)
            except Exception:
                log.exception("关窗停止中转站失败")

        # 停掉 keyboard 全局监听线程：Qt 卸载期间热键回调访问已释放内存会
        # 直接 access violation（page_screenshot 曾因此弃用 keyboard 库）。
        try:
            import keyboard
            try:
                keyboard.unhook_all()
            except Exception:
                pass
        except Exception:
            pass

        super().closeEvent(event)

    # ── 用户习惯 records/user.txt ─────────────────────────────
    def _track_sub_tabs(self, owner: str, pid: str, tabs, key_fn):
        """页签一变就记下来。同一条页签只接一次。"""
        if tabs is None or getattr(tabs, "_sub_page_bound", False):
            return
        tabs._sub_page_bound = True
        tabs._sub_page_owner = owner
        tabs._sub_page_id = pid
        tabs._sub_page_key_fn = key_fn
        tabs.currentChanged.connect(self._on_sub_page_changed)
        tracked = getattr(self, "_sub_page_tabs", None)
        if tracked is None:
            tracked = []
            self._sub_page_tabs = tracked
        tracked.append(tabs)

    def _on_sub_page_changed(self, _index=0):
        if getattr(self, "_restoring_sub_pages", False):
            return
        self._schedule_save_user_prefs()

    def _bind_sub_page_memory(self, key: str, page):
        """把这一页里的固定子分页接到用户文件。提示词分页自己记当前页。"""
        if page is None:
            return
        if key == "boot":
            self._track_sub_tabs(key, "boot", page.tabs, lambda w: "local" if w is page.local else "marks")
        elif key == "media":
            self._track_sub_tabs(key, "media", page, lambda slot: slot.objectName())
        elif key == "download":
            self._track_sub_tabs(key, "download", getattr(page, "tabs", None), lambda w, p=page: (
                "video" if w is getattr(p, "page_video", None) else
                "audio" if w is getattr(p, "page_audio", None) else
                "gallery" if w is getattr(p, "page_gallery", None) else ""
            ))
        elif key == "auk":
            self._track_sub_tabs(key, "auk", getattr(page, "tabs", None), lambda w, p=page: (
                "auk" if w is getattr(p, "page_auk", None) else
                "cosvoice3" if w is getattr(p, "page_cosvoice3", None) else ""
            ))
        elif key == "text_edit":
            self._track_sub_tabs(key, "text_tool", getattr(page, "tool_tabs", None), lambda w, p=page: (
                "edit" if w is not None and w.objectName() == "TextEditorEditZone" else
                "check" if w is getattr(p, "seq_dup", None) else ""
            ))
        elif key == "points":
            self._track_sub_tabs(key, "points", getattr(page, "tabs", None), lambda w, p=page: (
                "image" if w is getattr(p, "page_image", None) else
                "video" if w is getattr(p, "page_video", None) else ""
            ))

    def _saved_sub_pages(self) -> dict:
        ui = (getattr(self, "_user_prefs", None) or {}).get("ui") or {}
        raw = ui.get("sub_pages")
        return raw if isinstance(raw, dict) else {}

    def _restore_sub_page_memory(self, key: str, page):
        """页面建好后切回上次的子分页。只动这一页，不改别的页。"""
        if page is None:
            return
        saved = self._saved_sub_pages()
        self._restoring_sub_pages = True
        try:
            for tabs in list(getattr(self, "_sub_page_tabs", []) or []):
                if getattr(tabs, "_sub_page_owner", None) != key:
                    continue
                pid = getattr(tabs, "_sub_page_id", "")
                allow = _SUB_PAGE_ALLOW.get(pid) or ()
                want = str(saved.get(pid) or "").strip()
                if want not in allow:
                    continue
                restore_sub_page(tabs, getattr(tabs, "_sub_page_key_fn", None), want)
        finally:
            self._restoring_sub_pages = False

    def _merged_sub_pages(self, previous) -> dict:
        live = {}
        for tabs in list(getattr(self, "_sub_page_tabs", []) or []):
            pid = getattr(tabs, "_sub_page_id", "")
            key = current_sub_page_key(tabs, getattr(tabs, "_sub_page_key_fn", None))
            if pid and key:
                live[pid] = key
        return merge_sub_pages(previous, live)

    def _collect_user_prefs(self) -> dict:
        import copy
        prefs = copy.deepcopy(getattr(self, "_user_prefs", None) or default_prefs())
        # 确保所有默认结构字段都存在（版本升级时可能新增 key）
        def_prefs = default_prefs()
        for _k, _v in def_prefs.items():
            if _k not in prefs:
                prefs[_k] = _v
            elif isinstance(_v, dict) and isinstance(prefs.get(_k), dict):
                for _sk, _sv in _v.items():
                    if _sk not in prefs[_k]:
                        prefs[_k][_sk] = _sv
        try:
            page = getattr(self, "page_fast", None)
            if page is not None:
                prefs["fast_save"].update(page.export_settings())
        except Exception:
            log.exception("导出速存设置失败")
        try:
            te = getattr(self, "page_text_editor", None)
            if te is not None and hasattr(te, "export_check_dup_settings"):
                if not isinstance(prefs.get("fast_save"), dict):
                    prefs["fast_save"] = {}
                prefs["fast_save"].update(te.export_check_dup_settings() or {})
        except Exception:
            log.exception("export check/dup settings failed")
        try:
            page = getattr(self, "page_shot", None)
            if page is not None:
                prefs["screenshot"].update(page.export_settings())
        except Exception:
            log.exception("导出截图设置失败")
        try:
            page = getattr(self, "page_region_rec", None)
            if page is not None:
                prefs["region_record"].update(page.export_settings())
        except Exception:
            log.exception("导出区域录屏设置失败")
        try:
            page = getattr(self, "page_gallery", None)
            if page is not None:
                prefs["gallery"].update(page.export_settings())
        except Exception:
            log.exception("导出图集设置失败")
        try:
            gal = getattr(self, "page_gallery", None)
            if gal is not None:
                pixiv = getattr(gal, "page_pixiv", None)
                if pixiv and hasattr(pixiv, "export_settings"):
                    exported = pixiv.export_settings()
                    prefs["gallery_pixiv"].update(exported)
        except Exception:
            log.exception("导出 Pixiv 图集设置失败")
        try:
            page = getattr(self, "page_points", None)
            if page is not None:
                prefs["points_calc"].update(page.export_settings())
        except Exception:
            log.exception("导出积分计算设置失败")
        try:
            page = getattr(self, "page_sub_usage", None)
            if page is not None and hasattr(page, "export_settings"):
                prefs["sub_usage"] = page.export_settings()
        except Exception:
            log.exception("导出订阅用量设置失败")
        try:
            page = getattr(self, "page_img_proc", None)
            if page is not None:
                if not isinstance(prefs.get("image_proc"), dict):
                    prefs["image_proc"] = {}
                prefs["image_proc"].update(page.export_settings())
        except Exception:
            log.exception("导出图片处理设置失败")
        try:
            page = getattr(self, "page_prompt", None)
            if page is not None and hasattr(page, "export_settings"):
                prefs["prompt_editor"] = page.export_settings()
        except Exception:
            log.exception("导出提示词失败")
        try:
            page = getattr(self, "page_clock", None)
            if page is not None and hasattr(page, "export_settings"):
                prefs["clock"] = page.export_settings()
        except Exception:
            log.exception("导出电子钟设置失败")
        try:
            tz = getattr(self, "page_tz_fx", None)
            if tz is not None and hasattr(tz, "export_settings"):
                if not isinstance(prefs.get("timezone_fx"), dict):
                    prefs["timezone_fx"] = {}
                prefs["timezone_fx"].update(tz.export_settings())
        except Exception:
            log.exception("导出时区汇率设置失败")
        try:
            page = getattr(self, "page_boot", None)
            if page is not None and hasattr(page, "export_settings"):
                prefs["boot"] = page.export_settings()
        except Exception:
            log.exception("导出开机员设置失败")
        try:
            page = getattr(self, "page_marks", None)
            if page is not None and hasattr(page, "export_settings"):
                prefs["marks"] = page.export_settings()
        except Exception:
            log.exception("导出网站收藏夹设置失败")
        try:
            page = getattr(self, "page_voice", None)
            if page is not None:
                prefs["voice_input"].update(page.export_settings())
        except Exception:
            log.exception("导出语音录入设置失败")
        try:
            page = getattr(self, "page_video_proc", None)
            if page is not None and hasattr(page, "export_settings"):
                if not isinstance(prefs.get("video_proc"), dict):
                    prefs["video_proc"] = {}
                prefs["video_proc"].update(page.export_settings())
            if page is not None and hasattr(page, "export_dir_link"):
                if not isinstance(prefs.get("dir_link"), dict):
                    prefs["dir_link"] = {}
                prefs["dir_link"].update(page.export_dir_link())
        except Exception:
            log.exception("导出视频处理设置失败")
        try:
            if not isinstance(prefs.get("text_editor"), dict):
                prefs["text_editor"] = {}
            te = getattr(self, "page_text_editor", None)
            if te is not None and hasattr(te, "export_settings"):
                prefs["text_editor"].update(te.export_settings())
        except Exception:
            log.exception("导出文本编辑设置失败")
        try:
            page = getattr(self, "page_custom_keys", None)
            if page is not None and hasattr(page, "export_settings"):
                prefs["custom_keys"] = page.export_settings()
        except Exception:
            log.exception("导出自定义键设置失败")
        try:
            # 语音克隆 = 「音频处理」页的 CosVoice3 页签
            pv = getattr(self, "page_auk", None)
            cos = getattr(pv, "page_cosvoice3", None) if pv is not None else None
            if cos is not None and hasattr(cos, "export_settings"):
                if not isinstance(prefs.get("voice_clone"), dict):
                    prefs["voice_clone"] = {}
                prefs["voice_clone"].update(cos.export_settings())
        except Exception:
            log.exception("导出语音克隆设置失败")
        # 小会议已下架：存盘时顺手丢掉旧设置里的 gamemeet 段（归档里留有副本）
        prefs.pop("gamemeet", None)
        try:
            if not isinstance(prefs.get("clipboard_auto"), dict):
                prefs["clipboard_auto"] = {}
            # 侧栏视频/图集自动下载开关已移除；保留键以免旧版读档报错
            prefs["clipboard_auto"]["video"] = False
            prefs["clipboard_auto"]["gallery"] = False
            prefs["clipboard_auto"]["auto_process"] = self.is_pre_dl_auto_process_enabled()
            prefs["clipboard_auto"]["whitelist_enabled"] = self._clipboard_whitelist_enabled
            prefs["clipboard_auto"]["clipboard_owner"] = self.get_clipboard_owner()
            prefs["clipboard_auto"]["silent_copy"] = self.is_silent_copy_enabled()
            prefs["clipboard_auto"]["history"] = self._paste_clipboard_history_texts()
            # 白名单：关于页已 reload 过才以页面为准；否则保留内存/默认
            try:
                from utils.user_prefs import default_clipboard_whitelist
                existing = (prefs.get("clipboard_auto") or {}).get("whitelist")
                page = getattr(self, "page_about", None)
                if page is not None and getattr(page, "has_prefs_loaded", lambda: False)():
                    prefs["clipboard_auto"]["whitelist"] = page.export_whitelist()
                elif not existing:
                    prefs["clipboard_auto"]["whitelist"] = default_clipboard_whitelist()
            except Exception:
                log.exception("导出自动下载白名单失败")
        except Exception:
            log.exception("导出自动下载开关设置失败")
        try:
            page = getattr(self, "page_douyin", None)
            if page is not None:
                prefs["video"] = page.export_settings()
        except Exception:
            log.exception("导出视频下载设置失败")
        try:
            page = getattr(self, "page_audio", None)
            if page is not None and hasattr(page, "export_settings"):
                if not isinstance(prefs.get("audio"), dict):
                    prefs["audio"] = {}
                prefs["audio"].update(page.export_settings())
        except Exception:
            log.exception("导出音频下载设置失败")
        prefs["ui"]["theme"] = "light" if self.is_light_theme else "dark"
        prefs["ui"]["cursor_toast"] = self.is_cursor_toast_enabled()
        prefs["ui"]["scale"] = float(
            getattr(self, "_ui_scale", None) or self._read_active_qt_scale()
        )
        # 侧栏顺序：始终与当前导航一致
        try:
            prefs["ui"]["side_order"] = list(getattr(self, "_side_order", None) or [])
        except Exception:
            pass
        # 窗口尺寸：只记当前宽高，不记录最大化状态
        try:
            prefs["ui"]["window_w"] = max(_WIN_MIN_W, int(self.width()))
            prefs["ui"]["window_h"] = max(_WIN_MIN_H, int(self.height()))
        except Exception:
            prefs["ui"]["window_w"] = _WIN_MIN_W
            prefs["ui"]["window_h"] = _WIN_MIN_H
        try:
            ui = prefs.setdefault("ui", {})
            ui["sub_pages"] = self._merged_sub_pages(ui.get("sub_pages"))
        except Exception:
            log.exception("记录子分页失败")
        return prefs

    def _queue_user_prefs(self):
        if getattr(self, "_data_backup_worker", None) or getattr(self, "_data_restore_pending", False):
            return
        try:
            started = time.perf_counter()
            prefs_writer.submit(self._collect_user_prefs(), self._prefs_saved.emit)
            elapsed = time.perf_counter() - started
            if elapsed >= .05:
                log.warning("UI preferences snapshot %.0fms", elapsed * 1000)
        except Exception:
            log.exception("提交配置保存失败")

    def _on_prefs_saved(self, version, snapshot):
        if version == prefs_writer.version and not self._prefs_timer.isActive():
            self._sync_auto_fit_after_save(snapshot)

    def _save_user_prefs(self):
        try:
            prefs = self._collect_user_prefs()
            if save_user_prefs(prefs):
                self._sync_auto_fit_after_save(prefs)
                return True
        except Exception:
            log.exception("保存 user.txt 失败")
        return False

    def _sync_auto_fit_after_save(self, prefs):
        """保存时若采用了看图窗口写下的自适应，勾选和内存一起改。"""
        if not isinstance(prefs, dict):
            return
        pv = prefs.get("photo_viewer")
        if not isinstance(pv, dict) or "auto_fit" not in pv:
            return
        on = bool(pv.get("auto_fit", True))
        from utils.photo_viewer_cfg import note_saved_auto_fit
        note_saved_auto_fit(on)
        live = getattr(self, "_user_prefs", None)
        if isinstance(live, dict):
            live_pv = live.get("photo_viewer")
            if not isinstance(live_pv, dict):
                live_pv = {}
                live["photo_viewer"] = live_pv
            live_pv["auto_fit"] = on
        sec = getattr(getattr(self, "page_overview", None), "settings_section", None)
        fn = getattr(sec, "apply_auto_fit_from_disk_value", None)
        if callable(fn):
            fn(on)

    def _schedule_save_user_prefs(self, *_args):
        """设置变更后 500ms 防抖写盘，避免拖动路径时狂写文件。"""
        if getattr(self, "_data_backup_worker", None) is not None:
            return
        try:
            self._prefs_timer.start(500)
        except Exception:
            self._save_user_prefs()

    def _wire_video_platform(self, page):
        for name in ("save_edit",):
            control = getattr(page, name, None)
            if control is not None:
                control.textChanged.connect(self._schedule_save_user_prefs)
        self._wire_pre_dl_cancel_buttons()

    def _wire_user_prefs_autosave(self):
        """把会影响习惯的控件变更接到防抖保存。"""
        wired = getattr(self, "_prefs_wired", None)
        if wired is None:
            self._prefs_wired = set()
            wired = self._prefs_wired
        if self._page_enabled("fast") and "fast" not in wired and getattr(self, "page_fast", None) is not None:
            pf = self.page_fast
            wired.add("fast")
            for sig in (
                pf.chk_background_image.toggled,
                pf.save_path.textChanged,
                pf.mkdir_name.textChanged,
            ):
                try:
                    sig.connect(self._schedule_save_user_prefs)
                except Exception:
                    pass
            for attr in ("chk_new_record",):
                w = getattr(pf, attr, None)
                if w is not None:
                    try:
                        w.toggled.connect(self._schedule_save_user_prefs)
                    except Exception:
                        pass


        if (
            self._page_enabled("text_edit")
            and "text_edit" not in wired
            and getattr(self, "page_text_editor", None) is not None
        ):
            te = self.page_text_editor
            wired.add("text_edit")
            panel = getattr(te, "seq_dup", None)
            if panel is not None:
                try:
                    panel.prefs_changed.connect(self._schedule_save_user_prefs)
                except Exception:
                    pass
                for attr in ("chk_ignore_ext", "chk_check_fill"):
                    w = getattr(panel, attr, None)
                    if w is not None:
                        try:
                            w.toggled.connect(self._schedule_save_user_prefs)
                        except Exception:
                            pass
                bar = getattr(panel, "dup_ext_bar", None)
                if bar is not None:
                    try:
                        bar.changed.connect(self._schedule_save_user_prefs)
                    except Exception:
                        pass

        if self._page_enabled("shot") and "shot" not in wired and getattr(self, "page_shot", None) is not None:
            sh = self.page_shot
            wired.add("shot")
            for sig in (
                sh.checkbox_enable.toggled,
                sh.path.textChanged,
                sh.chk_edit.toggled,
                sh.chk_copy.toggled,
                sh.chk_hide.toggled,
                sh.chk_detect_win.toggled,
                sh.fmt_group.buttonClicked,
            ):
                try:
                    sig.connect(self._schedule_save_user_prefs)
                except Exception:
                    pass

        if self._page_enabled("region_rec") and "region_rec" not in wired and getattr(self, "page_region_rec", None) is not None:
            wired.add("region_rec")
            try:
                rr = self.page_region_rec
                for sig in (rr.chk_hide.toggled, rr.chk_cursor.toggled):
                    sig.connect(self._schedule_save_user_prefs)
            except Exception:
                pass

        # 图集下载：间隔 / 路径（控件名随版本变动，逐个判空接线，避免一处失效拖垮整组）
        if "gallery" not in wired and getattr(self, "page_gallery", None) is not None:
            gal = self.page_gallery
            wired.add("gallery")
            try:
                for attr, sig_names in (
                    ("spin_delay", ("valueChanged",)),
                    ("save_edit", ("textChanged",)),
                ):
                    w = getattr(gal, attr, None)
                    if w is None:
                        continue
                    for sig_name in sig_names:
                        sig = getattr(w, sig_name, None)
                        if sig is not None:
                            try:
                                sig.connect(self._schedule_save_user_prefs)
                            except Exception:
                                pass
                for sub_name in ("page_eh", "page_hitomi", "page_nhentai"):
                    sub = getattr(gal, sub_name, None)
                    if sub is None:
                        continue
                    for attr in ("sw_record_skip", "sw_record_skip_bar"):
                        sw = getattr(sub, attr, None)
                        if sw is None:
                            continue
                        try:
                            sw.clicked.connect(self._schedule_save_user_prefs)
                        except Exception:
                            pass
            except Exception:
                log.exception("接线图集偏好自动保存失败")

            # 图集下载 · Pixiv 分页：保存路径（共享间隔框在容器页已接，不重复）
            try:
                pixiv = getattr(self.page_gallery, "page_pixiv", None)
                if pixiv is not None:
                    for attr in ("save_edit",):
                        w = getattr(pixiv, attr, None)
                        if w is not None:
                            try:
                                w.textChanged.connect(self._schedule_save_user_prefs)
                            except Exception:
                                pass
            except Exception:
                log.exception("接线 Pixiv 图集偏好自动保存失败")

        # 视频平台可能在首次切换页签或后台任务开始时才创建。
        video = getattr(self, "page_douyin", None)
        if video is not None and "video" not in wired:
            wired.add("video")
            video.platform_ready.connect(self._wire_video_platform)
            for platform in ("douyin", "bilibili", "youtube"):
                child = video.platform_page(platform)
                if child is not None:
                    self._wire_video_platform(child)

        if "audio" not in wired and getattr(self, "page_audio", None) is not None:
            wired.add("audio")
            try:
                sub = getattr(self.page_audio, "page_qishui", None)
                if sub is not None:
                    for attr in ("save_edit",):
                        w = getattr(sub, attr, None)
                        if w is not None:
                            try:
                                w.textChanged.connect(self._schedule_save_user_prefs)
                            except Exception:
                                pass
            except Exception:
                log.exception("接线音频下载偏好自动保存失败")

        # 语音录入：模型偏好
        if self._page_enabled("voice") and "voice" not in wired and getattr(self, "page_voice", None) is not None:
            wired.add("voice")
            try:
                self.page_voice.combo_model.currentIndexChanged.connect(self._schedule_save_user_prefs)
            except Exception:
                log.exception("接线语音录入偏好自动保存失败")

        if "theme" not in wired:
            wired.add("theme")
            try:
                self.btn_theme.clicked.connect(self._schedule_save_user_prefs)
            except Exception:
                pass

    def _load_user_prefs(self):
        """启动加载 records/user.txt。

        判断不能只看「文件在不在」：
          · 无文件 / 空文件 / 坏 JSON / 非本程序结构 → 按当前界面状态新建
          · 合法本程序配置 → 恢复到界面，并补写可能新增的字段
        """
        prefs, created_new = load_user_prefs()
        if created_new:
            # 等用户选择 A/B 前，先以下载目录兜底，不预建任何分类目录。
            from utils.app_paths import apply_public_save_base, this_machine_downloads_dir
            prefs["save_folder_mode"] = "flat"
            apply_public_save_base(prefs, this_machine_downloads_dir(), mkdir=False)
        self._user_prefs = prefs
        self.hotkey_manager.load(prefs)
        try:
            from utils.photo_viewer_cfg import note_saved_auto_fit
            pv = prefs.get("photo_viewer") if isinstance(prefs, dict) else None
            note_saved_auto_fit((pv or {}).get("auto_fit", True) if isinstance(pv, dict) else True)
        except Exception:
            log.exception("记下看图自适应初值失败")
        log.info("加载用户偏好 created_new=%s", created_new)
        # 速存页还没建，先按 user.txt 点亮侧栏开关，避免一打开就是关
        try:
            led = getattr(self, "led_fast", None)
            if led is not None:
                fs = prefs.get("fast_save") if isinstance(prefs.get("fast_save"), dict) else {}
                led.setChecked(bool(fs.get("images_enabled")))
            led_shot = getattr(self, "led_shot", None)
            if led_shot is not None:
                sh = prefs.get("screenshot") if isinstance(prefs.get("screenshot"), dict) else {}
                led_shot.setChecked(bool((sh or {}).get("enabled", False)))
        except Exception:
            log.exception("恢复速存侧栏开关失败")

        # 迁移：老版「语音录入」里的前缀符号历史挪到独立的「文本编辑」段
        try:
            old_hist = (prefs.get("voice_input") or {}).get("symbol_history")
            if isinstance(old_hist, list) and old_hist:
                te = prefs.setdefault("text_editor", {})
                if isinstance(te, dict) and not te.get("symbol_history"):
                    te["symbol_history"] = list(old_hist)
                if isinstance(prefs.get("voice_input"), dict):
                    prefs["voice_input"].pop("symbol_history", None)
        except Exception:
            log.exception("迁移前缀符号历史失败")

        # 主题 / 缩放（先于业务页，避免控件刚刷完又切主题）
        # 新建档时用界面当前主题；合法文件才按 prefs 切主题
        ui_prefs = prefs.get("ui") or {}
        try:
            raw = ui_prefs.get("cursor_toast", True)
            if isinstance(raw, str):
                on = raw.strip().lower() not in ("0", "false", "off", "no")
            else:
                on = True if raw is None else bool(raw)
            self._apply_cursor_toast_enabled(on, persist=False)
        except Exception:
            log.exception("恢复鼠标气泡开关失败")
        # 侧栏拖拽排序：应用保存的顺序（若从未拖过则保持默认）
        try:
            saved_order = ui_prefs.get("side_order")
            if isinstance(saved_order, list) and saved_order:
                self._apply_side_order(saved_order)
        except Exception:
            log.exception("恢复侧栏顺序失败")
        # 分类重命名：把保存过的名称刷到分区标签上
        try:
            self._apply_section_names(prefs)
        except Exception:
            log.exception("恢复分类名称失败")
        if not created_new:
            want_light = ui_prefs.get("theme", "dark") != "dark"
            if want_light != bool(self.is_light_theme):
                try:
                    self._toggle_theme()
                except Exception:
                    log.exception("应用主题偏好失败")
            try:
                page = getattr(self, "page_fast", None)
                if page is not None:
                    page.apply_settings(prefs.get("fast_save") or {})
            except Exception:
                log.exception("恢复速存设置失败")
            try:
                page = getattr(self, "page_shot", None)
                if page is not None:
                    page.apply_settings(prefs.get("screenshot") or {})
            except Exception:
                log.exception("恢复截图设置失败")
            try:
                page = getattr(self, "page_gallery", None)
                if page is not None:
                    page.apply_settings(prefs.get("gallery") or {})
            except Exception:
                log.exception("恢复图集设置失败")
            try:
                gal = getattr(self, "page_gallery", None)
                if gal is not None:
                    pixiv = getattr(gal, "page_pixiv", None)
                    if pixiv and hasattr(pixiv, "apply_settings"):
                        pixiv.apply_settings(prefs.get("gallery_pixiv") or {})
            except Exception:
                log.exception("恢复 Pixiv 图集设置失败")
            try:
                pv = getattr(self, "page_voice", None)
                if pv is not None:
                    pv.apply_settings(prefs.get("voice_input") or {})
            except Exception:
                log.exception("恢复语音录入设置失败")
            # 「音频处理」页的 CosVoice3 页签用同一份克隆设置
            try:
                pa = getattr(self, "page_auk", None)
                if pa is not None and hasattr(pa, "apply_settings"):
                    pa.apply_settings(prefs.get("voice_clone") or {})
            except Exception:
                log.exception("恢复 CosVoice3 设置失败")
            try:
                te = getattr(self, "page_text_editor", None)
                if te is not None and hasattr(te, "apply_settings"):
                    te.apply_settings(prefs.get("text_editor") or {})
                if te is not None and hasattr(te, "apply_check_dup_settings"):
                    te.apply_check_dup_settings(prefs.get("fast_save") or {})
            except Exception:
                log.exception("restore text editor settings failed")
            # 侧栏自动下载开关已移除，忽略 clipboard_auto.video/gallery
            try:
                page = getattr(self, "page_douyin", None)
                if page is not None:
                    page.apply_settings(prefs.get("video") or {})
            except Exception:
                log.exception("恢复视频下载设置失败")

        # 关于页控件（路径/白名单）：新建档也要刷一次，避免空白名单被 _save 写回
        try:
            if hasattr(self, "page_about") and hasattr(self.page_about, "reload_from_prefs"):
                self.page_about.reload_from_prefs()
        except Exception:
            log.exception("恢复关于页设置失败")
        # 系统总览设置卡（界面缩放 / 公共保存）
        try:
            if hasattr(self, "page_overview") and hasattr(self.page_overview, "reload_from_prefs"):
                self.page_overview.reload_from_prefs()
        except Exception:
            log.exception("恢复系统总览设置失败")

        # 区域录屏路径：始终恢复（含新建档时由公共根目录派生）
        if self._page_enabled("region_rec"):
            try:
                rr = dict(prefs.get("region_record") or {})
                derived = _usable_or_derived_save_path(
                    prefs, rr.get("save_path"), "RegionRecord"
                )
                if derived != (rr.get("save_path") or "").strip().replace("\\", "/"):
                    rr["save_path"] = derived
                    prefs["region_record"] = rr
                page = getattr(self, "page_region_rec", None)
                if page is not None:
                    page.apply_settings(rr)
            except Exception:
                log.exception("恢复区域录屏设置失败")

        # 界面缩放：只同步偏好显示值（真正缩放已在 mainv921 启动前设 QT_SCALE_FACTOR）
        try:
            want_scale = float(ui_prefs.get("scale", 1.0) or 1.0)
        except (TypeError, ValueError):
            want_scale = 1.0
        self._ui_scale = float(
            min(UI_SCALE_OPTIONS, key=lambda x: abs(x - want_scale))
        )

        # 窗口大小 / 最大化
        try:
            self._apply_window_geometry(ui_prefs)
        except Exception:
            log.exception("恢复窗口尺寸失败")

        # 积分汇率：无论是否新建档都要 apply（load 已 deep_merge 默认值）
        # 否则页面构造时的默认 7.25 会在首次 _save_user_prefs 时盖掉用户值
        try:
            page = getattr(self, "page_points", None)
            if page is not None:
                page.apply_settings(prefs.get("points_calc") or {})
        except Exception:
            log.exception("恢复积分计算设置失败")

        # 图片处理：空路径时由公共根派生 …/ImageProc
        if self._page_enabled("img_proc"):
            try:
                ip = dict(prefs.get("image_proc") or {})
                derived = _usable_or_derived_save_path(
                    prefs, ip.get("save_path"), "ImageProc"
                )
                if derived != (ip.get("save_path") or "").strip().replace("\\", "/"):
                    ip["save_path"] = derived
                    prefs["image_proc"] = ip
                page = getattr(self, "page_img_proc", None)
                if page is not None:
                    page.apply_settings(ip)
            except Exception:
                log.exception("恢复图片处理设置失败")

        # 提示词：始终恢复（空则尝试迁旧 editor.json）
        try:
            page = getattr(self, "page_prompt", None)
            if page is not None and hasattr(page, "apply_settings"):
                page.apply_settings(
                    prefs.get("prompt_editor") or {},
                    prefs.get("female_char") or {},
                )
        except Exception:
            log.exception("恢复提示词失败")
        try:
            page = getattr(self, "page_clock", None)
            if page is not None and hasattr(page, "apply_settings"):
                page.apply_settings(prefs.get("clock") or {})
        except Exception:
            log.exception("恢复电子钟设置失败")
        # 文本编辑：始终恢复（含新建档；前缀卡顺序等）
        try:
            te = getattr(self, "page_text_editor", None)
            if te is not None and hasattr(te, "apply_settings"):
                te.apply_settings(prefs.get("text_editor") or {})
        except Exception:
            log.exception("恢复文本编辑设置失败")

        # 预下载开关：从 user.txt 恢复
        try:
            self._apply_pre_dl_auto_from_prefs(prefs, persist=False)
        except Exception:
            log.exception("恢复预下载开关失败")

        # 侧栏剪贴板归属
        try:
            self._apply_clipboard_owner_from_prefs(prefs, persist=False)
        except Exception:
            log.exception("恢复剪贴板归属失败")
        # 静默复制（F7）开关
        try:
            self._apply_silent_copy_from_prefs(prefs)
        except Exception:
            log.exception("恢复静默复制开关失败")
        try:
            ca = prefs.get("clipboard_auto") if isinstance(prefs.get("clipboard_auto"), dict) else {}
            self._restore_paste_clipboard_history((ca or {}).get("history"))
        except Exception:
            log.exception("恢复粘贴复制记录失败")

        # 首次建档 / 无效重建 / 已有文件补全新字段：都写一份当前快照
        self._queue_user_prefs()

    def _apply_pre_dl_auto_from_prefs(self, prefs=None, *, persist: bool = False):
        """按 user.txt 恢复预下载开关。"""
        prefs = prefs if isinstance(prefs, dict) else (getattr(self, "_user_prefs", None) or {})
        settings = prefs.get("clipboard_auto") or {}
        self._set_clipboard_whitelist_enabled(bool(settings.get("whitelist_enabled")), persist=False)
        want = bool(settings.get("auto_process"))
        self.set_pre_dl_auto_process_enabled(want, persist=persist)

    def _apply_window_geometry(self, ui_prefs: dict):
        """从 user.txt 恢复主窗口宽高（不得小于最小尺寸）。"""
        ui_prefs = ui_prefs or {}
        try:
            w = int(ui_prefs.get("window_w") or 0)
            h = int(ui_prefs.get("window_h") or 0)
        except (TypeError, ValueError):
            w, h = 0, 0

        self._restoring_geometry = True
        try:
            # 取消可能残留的最大尺寸锁定，保证可拖拽放大
            self.setMaximumSize(16777215, 16777215)
            self.setMinimumSize(_WIN_MIN_W, _WIN_MIN_H)
            if w >= _WIN_MIN_W and h >= _WIN_MIN_H:
                self.resize(w, h)
            else:
                self.resize(_WIN_MIN_W, _WIN_MIN_H)
            QTimer.singleShot(0, self._end_restoring_geometry)
        except Exception:
            self._restoring_geometry = False
            raise

    def _end_restoring_geometry(self):
        self._restoring_geometry = False

    def _apply_dark_titlebar(self):
        try:
            hwnd = int(self.winId())
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass

    def _apply_qss(self, filename: str):
        """加载应用级样式表，并追加功能区标准卡 + 全站下拉 QSS。"""
        qss_path = os.path.join(ASSETS_DIR, filename)
        if os.path.exists(qss_path):
            with open(qss_path, 'r', encoding='utf-8') as f:
                base = f.read()
            # 功能区标准卡：以系统总览三块卡为基准，圆角/配色由 style_all 统一管理
            is_dark = not self.is_light_theme
            base = (
                base
                + "\n" + build_func_card_qss(is_dark=is_dark)
                # 全站下拉（圆角 + chevron + 弹出列表）
                + "\n" + build_combo_qss(is_dark=is_dark)
                + "\n" + VERTICAL_SCROLLBAR_QSS
            )
            # 不再在 QSS 里逐像素放大：整站缩放交给 QT_SCALE_FACTOR（启动前设置）
            app = QApplication.instance()
            apply_theme_palette(app, is_dark=is_dark)
            # Scope the sheet to this tree. QApplication.setStyleSheet recursively
            # repolishes overlapping subtrees, particularly expensive with many tabs.
            self.setStyleSheet(base)
            app._assistant_sheet = base
            for popup in app.topLevelWidgets():
                if getattr(popup, "_assistant_popup", False):
                    popup.setStyleSheet(base + popup._assistant_local_css)
            # Windows 系统深色模式时，控件会吃系统暗色 Base/Text → 亮色主题下
            # 出现「下拉暗底 + 深字看不清」。统一 palette + 强制 polish 全站下拉。
            if hasattr(self, "stack") and self.stack.currentWidget() is not None:
                polish_combo_widgets(self.stack.currentWidget())
            self._apply_brand_fonts()

    def _apply_app_font(self):
        """全局默认字体（设计稿字号；物理大小由 QT_SCALE_FACTOR 放大）。"""
        f = QFont()
        try:
            f.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑", "Segoe UI"])
        except Exception:
            f = QFont("Microsoft YaHei")
        f.setStyleHint(QFont.SansSerif)
        try:
            f.setStyleStrategy(QFont.PreferOutline | QFont.PreferQuality)
        except Exception:
            pass
        f.setPointSize(13)
        self.setFont(f)
        app = QApplication.instance()
        if app is not None:
            app.setFont(f)
        self._apply_brand_fonts()

    def _apply_brand_fonts(self):
        """侧栏品牌标题/副标题：等线的中文与拉丁同一套骨架，避免「AI」像另一种字体。"""
        title = getattr(self, "lbl_brand_title", None)
        sub = getattr(self, "lbl_brand_sub", None)
        if title is None and sub is None:
            return

        def _face(px: int, bold: bool) -> QFont:
            f = QFont("等线")
            try:
                f.setFamilies(["等线", "Microsoft YaHei UI", "微软雅黑"])
            except Exception:
                pass
            f.setPixelSize(int(px))
            f.setBold(bool(bold))
            # 禁止按脚本拼字：否则拉丁容易被换成 Segoe，中英分离感更强
            f.setStyleStrategy(QFont.PreferQuality | QFont.NoFontMerging)
            f.setHintingPreference(QFont.PreferNoHinting)
            return f

        if title is not None:
            title.setFont(_face(14, True))
        if sub is not None:
            sub.setFont(_face(12, False))

    def _apply_logo_size(self):
        n = 34
        self.logo.setFixedSize(n, n)
        src = getattr(self, "_star_pix_src", None)
        if src is None or src.isNull():
            self.logo.setText("★")
            return
        # 按界面缩放拉到屏幕像素，再交给 40×40 逻辑框（scaledContents），
        # 避免 32px ico → 40 逻辑 → 1.5× 再拉伸成马赛克。
        px = max(1, int(round(n * qt_ui_scale())))
        pm = src.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.logo.setScaledContents(True)
        self.logo.setPixmap(pm)

    @staticmethod
    def _sync_nav_icon(btn, on):
        if btn.property("indicatorOn") == on:
            return
        btn.setProperty("indicatorOn", on)
        btn.setIcon(paint_side_nav_icon(btn.property("navKey"), btn.iconSize().width(), on=on))

    def _apply_side_nav_metrics(self, btn: QPushButton, key: str = None):
        """侧栏导航按钮高度与图标（设计稿像素，由 Qt 全局缩放）。"""
        if key is None:
            key = str(btn.property("navKey") or "")
        icon_sz = side_nav_icon_size()
        if key:
            btn.setIcon(paint_side_nav_icon(key, icon_sz.width(), on=btn.property("indicatorOn") is not False))
        btn.setIconSize(icon_sz)
        # 图标、文字和状态标记共用按钮高度的中线。
        btn.setFixedHeight(26 if self.height() < 845 else 29)
        st = btn.style()
        if st is not None:
            st.unpolish(btn)
            st.polish(btn)

    def _apply_chrome_metrics(self):
        """主窗壳层固定尺寸：侧栏宽、底栏按钮、顶栏高度等（设计稿 1×）。"""
        if hasattr(self, "side_wrap") and self.side_wrap is not None:
            self.side_wrap.setFixedWidth(_SIDE_W if self.width() >= 1080 else 178)
        if hasattr(self, "logo"):
            self._apply_logo_size()
        for b in getattr(self, "side_btns", []) or []:
            key = str(b.property("navKey") or "")
            self._apply_side_nav_metrics(b, key)
        if hasattr(self, "btn_settings") and self.btn_settings is not None:
            # 与 assets/app.qss / app_light.qss 中 #SideFootBtn 的 min/max-height 同步（样式表优先）
            self.btn_settings.setFixedHeight(26)
        for b in (
            getattr(self, "btn_nav_up", None),
            getattr(self, "btn_nav_down", None),
        ):
            if b is not None:
                b.setFixedHeight(SideNavScrollBtn.H)
        n = SidePreDlSlot.W
        theme_btn = getattr(self, "btn_theme", None)
        if theme_btn is not None:
            theme_btn.setFixedSize(n, n)
            theme_btn.setMinimumSize(n, n)
            theme_btn.setMaximumSize(n, n)
        if hasattr(self, "top_title"):
            self.top_title.setFixedHeight(34)
        for btn in getattr(self, "_header_link_btns", ()):
            btn.setFixedSize(34 if btn is self.led_pre_dl else 76, 34)
        try:
            self._refresh_clock_header_icon()
        except Exception:
            pass
        try:
            self._refresh_bubble_header_icon()
        except Exception:
            pass
        self.setMinimumSize(_WIN_MIN_W, _WIN_MIN_H)
        self._style_sidebar_extras()

    def _update_content_bottom_margin(self):
        layout = self.stack.parentWidget().layout()
        left, top, right, _ = layout.getContentsMargins()
        text_page = getattr(self, "page_text_editor", None)
        bottom = 4 if text_page is not None and self.stack.currentWidget() is text_page else 10
        layout.setContentsMargins(left, top, right, bottom)

    @staticmethod
    def _read_active_qt_scale() -> float:
        """当前进程实际生效的 QT_SCALE_FACTOR（启动时写入）。"""
        try:
            s = float(os.environ.get("QT_SCALE_FACTOR", "1") or "1")
        except (TypeError, ValueError):
            s = 1.0
        return float(min(UI_SCALE_OPTIONS, key=lambda x: abs(x - s)))

    def _normalize_ui_scale(self, scale: float) -> float:
        try:
            s = float(scale)
        except (TypeError, ValueError):
            s = 1.0
        return float(min(UI_SCALE_OPTIONS, key=lambda x: abs(x - s)))

    def _release_global_hotkeys(self):
        """重启前先放掉本进程的 RegisterHotKey，避免新进程启动时撞上自己。"""
        self.hotkey_manager.native.release()
        if self._quick_system:
            self._quick_system.release()
        pf = getattr(self, "page_fast", None)
        if pf is not None:
            for name in (
                "_unregister_txt_hotkey",
                "_unregister_mkdir_hotkey",
                "_unregister_recording_hotkey",
            ):
                fn = getattr(pf, name, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        log.exception("重启前注销速存热键失败 meth=%s", name)
        shot = getattr(self, "page_shot", None)
        if shot is not None:
            fn = getattr(shot, "_unbind_hotkey", None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    log.exception("重启前注销截图热键失败")
        rr = getattr(self, "page_region_rec", None)
        if rr is not None:
            fn = getattr(rr, "_unbind_hotkeys", None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    log.exception("重启前解绑录屏热键失败")
        paste = getattr(self, "page_paste", None)
        if paste is not None:
            fn = getattr(paste, "_unbind_hotkeys", None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    log.exception("重启前解绑粘贴助手热键失败")
        hk = getattr(self, "_f7_hotkey", None)
        if hk is not None and hasattr(hk, "unbind"):
            try:
                hk.unbind()
            except Exception:
                log.exception("重启前解绑 F7 静默复制热键失败")
        custom = getattr(self, "page_custom_keys", None)
        if custom is not None and hasattr(custom, "shutdown"):
            try:
                custom.shutdown()
            except Exception:
                log.exception("重启前解绑自定义键失败")

    def find_sibling_assistants(self):
        """其它正在跑的本程序进程（残留实例会占住 F4/F8 等热键）。"""
        hits = []
        try:
            import psutil
        except Exception:
            return hits
        me = os.getpid()
        my_exe = ""
        try:
            if getattr(sys, "frozen", False):
                my_exe = os.path.normcase(os.path.abspath(sys.executable))
        except Exception:
            my_exe = ""
        try:
            procs = psutil.process_iter(["pid", "name", "cmdline", "exe"])
        except Exception:
            return hits
        for p in procs:
            info = {}
            try:
                info = p.info or {}
            except Exception:
                continue
            if int(info.get("pid") or 0) == me:
                continue
            try:
                name = info.get("name") or ""
                cmd = info.get("cmdline") or []
                exe = info.get("exe") or ""
            except (psutil.Error, Exception):
                continue
            blob = " ".join(
                str(x) for x in (name, exe, *list(cmd))
            ).lower()
            if (
                ("mainv921" in blob)
                or ("mainv919" in blob)
                or ("mainv918" in blob)
                or ("mainv917" in blob)
                or ("mainv916" in blob)
                or ("desktop assistant" in blob)
                or ("desktop_assistant" in blob)
            ):
                hits.append(p)
                continue
            if my_exe and exe:
                try:
                    if os.path.normcase(os.path.abspath(exe)) == my_exe:
                        hits.append(p)
                except Exception:
                    pass
        return hits

    def collect_hotkey_inventory(self):
        """各页当前全局热键 + 就绪/占用/未启用。"""
        rows = []
        if self._quick_system:
            rows.append({"group": "输入法", "name": "急速输入法", "key": hkmap.current["quick"],
                         "state": "ok" if self._quick_system.bound else "busy"})
        for attr in ("page_fast", "page_shot", "page_region_rec", "page_paste", "page_custom_keys"):
            page = getattr(self, attr, None)
            fn = getattr(page, "hotkey_inventory", None) if page is not None else None
            if not callable(fn):
                continue
            try:
                rows.extend(list(fn() or ()))
            except Exception:
                log.exception("收集热键清单失败 page=%s", attr)
        hk = getattr(self, "_f7_hotkey", None)
        sc_on = self.is_silent_copy_enabled()
        if not sc_on:
            st = "off"
        else:
            st = "ok" if (hk is not None and getattr(hk, "ok", False)) else "busy"
        rows.append({
            "group": "剪贴板归属",
            "name": "静默复制",
            "key": hkmap.current["silent"],
            "state": st,
            # 关于页热键卡：本行最右侧画开关
            "toggle": "silent_copy",
            "checked": sc_on,
        })
        return rows

    def rehang_hotkeys_soft(self):
        """仅按当前开关重注册热键：不杀进程、不 sleep，供启动/自动路径使用。"""
        rebound = []
        self.hotkey_manager.native.bind()
        if self._quick_system:
            rebound.append(("急速输入法", hkmap.current["quick"], self._quick_system.bind()))
        for attr in ("page_fast", "page_shot", "page_region_rec", "page_paste", "page_custom_keys"):
            page = getattr(self, attr, None)
            fn = getattr(page, "rebind_hotkeys", None) if page is not None else None
            if not callable(fn):
                continue
            try:
                rebound.extend(list(fn() or ()))
            except Exception:
                log.exception("轻量重注册热键失败 page=%s", attr)
        hk = getattr(self, "_f7_hotkey", None)
        if hk is not None and hasattr(hk, "bind") and self.is_silent_copy_enabled():
            try:
                ok = bool(hk.bind())
                rebound.append(("静默复制", hkmap.current["silent"], ok))
            except Exception:
                log.exception("轻量重注册 F7 失败")
                rebound.append(("静默复制", hkmap.current["silent"], False))
        return {"killed": [], "rebound": rebound}

    def force_release_hotkeys(self, kill_siblings: bool = True):
        """手动「重新挂上」：可选结束残留实例，再重注册。

        自动/启动路径请用 rehang_hotkeys_soft，避免 terminate+wait 卡死 UI。
        """
        killed = []
        if kill_siblings:
            try:
                self._release_global_hotkeys()
            except Exception:
                log.exception("重挂前释放本进程热键失败")
            for p in list(self.find_sibling_assistants() or ()):
                pid = 0
                try:
                    pid = int(p.pid)
                except Exception:
                    pid = 0
                try:
                    # 不阻塞 wait：发 terminate/kill 即走，避免启动/点击卡数秒
                    p.terminate()
                    if hasattr(p, "is_running") and p.is_running():
                        try:
                            p.kill()
                        except Exception:
                            pass
                    killed.append(pid)
                    log.info("已请求结束残留桌面助手进程 pid=%s", pid)
                except Exception:
                    log.exception("结束残留进程失败 pid=%s", pid)
            try:
                QApplication.processEvents()
            except Exception:
                pass

        soft = self.rehang_hotkeys_soft()
        return {"killed": killed, "rebound": soft.get("rebound") or []}

    def _relaunch_app(self):
        """保存后重启自身，使新的 QT_SCALE_FACTOR 在创建 QApplication 前生效。"""
        import subprocess

        try:
            self._save_user_prefs()
        except Exception:
            log.exception("重启前保存偏好失败")

        try:
            self._release_global_hotkeys()
        except Exception:
            log.exception("重启前释放全局热键失败")

        if getattr(sys, "frozen", False):
            cmd = [sys.executable] + list(sys.argv[1:])
        else:
            script = os.path.abspath(sys.argv[0])
            cmd = [sys.executable, script] + list(sys.argv[1:])

        log.info("为界面缩放重启: %s", cmd)
        try:
            # 关键修复：PyInstaller onefile 运行时会用 _MEIPASS2 指向自己解压出的
            # 临时目录，并把它写进当前进程的环境变量。若子进程原样继承这个变量，
            # 子进程会误以为临时目录已就绪而跳过解压，直接复用它——但父进程退出时
            # 会清理/删除这个目录，两者之间存在竞态，导致子进程读到"文件不存在"
            # 且每次报错的文件都可能不同（这正是你看到的 pyi_rth_pkgres / Lorem
            # ipsum.txt 报错的根因）。这里必须去掉 _MEIPASS2，让子进程重新完整解
            # 压到自己独立的新临时目录，避免与旧进程的清理动作抢同一份文件。
            env = os.environ.copy()
            env.pop("_MEIPASS2", None)

            kwargs = {
                "cwd": os.getcwd(),
                "close_fds": True,
                "env": env,
            }
            if sys.platform == "win32":
                # 脱离当前控制台，避免父进程退出带走子进程
                CREATE_NEW_PROCESS_GROUP = 0x00000200
                DETACHED_PROCESS = 0x00000008
                kwargs["creationflags"] = CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
            subprocess.Popen(cmd, **kwargs)
        except Exception:
            log.exception("重启进程失败")
            try:
                message_box_warn(
                    self,
                    "界面缩放",
                    "无法自动重启。请手动关闭并重新打开本程序，新缩放才会完整生效。",
                )
            except Exception:
                pass
            return

        app = QApplication.instance()
        if app is not None:
            app.quit()
        else:
            sys.exit(0)

    def _apply_ui_scale(
        self,
        scale: float,
        *,
        resize_window: bool = True,
        from_prefs: bool = False,
        save: bool = True,
        restart: bool = True,
    ):
        """写入界面缩放偏好；与当前进程不一致时重启以套用 QT_SCALE_FACTOR。

        Qt 的全局缩放必须在 QApplication 创建前设置，运行中改 QSS 盖不全写死尺寸，
        故采用「存盘 + 重启」的粗暴方式，让整站（含写死像素）一起变大/变小。
        """
        del resize_window  # 兼容旧调用；物理尺寸由 Qt 全局缩放处理
        new = self._normalize_ui_scale(scale)
        active = self._read_active_qt_scale()

        self._ui_scale = new
        # 内部 layout 辅助保持 1×，勿与 QT_SCALE_FACTOR 叠乘
        try:
            theme.set_scale(1.0, quiet=True)
        except Exception:
            pass

        if save or not from_prefs:
            try:
                # 立即落盘，保证重启后 mainv921 能读到新倍数
                self._save_user_prefs()
            except Exception:
                log.exception("保存界面缩放失败")

        if from_prefs:
            # 启动恢复：缩放已由环境变量生效，只需对齐偏好值
            log.info(
                "界面缩放偏好 %s（进程 QT_SCALE_FACTOR=%s）",
                format_ui_scale(new),
                format_ui_scale(active),
            )
            return

        if abs(new - active) < 1e-6:
            log.info("界面缩放未变 %s", format_ui_scale(new))
            return

        log.info(
            "界面缩放 %s → %s，准备重启",
            format_ui_scale(active),
            format_ui_scale(new),
        )
        if restart:
            self._relaunch_app()

    # ── 侧栏导航排序：拖拽重排 / 分区头部 / 顺序持久化 ──────────────

    def _btn_for_key(self, key: str):
        """导航 key → 按钮控件（分项名槽位返回 None；key 与属性名并非一一对应）。"""
        if _is_hdr(key):
            return None
        attr = _NAV_BTN_ATTR.get(key, "")
        return getattr(self, attr, None) if attr else None

    def _section_enabled(self, sec: str) -> bool:
        """该分区在当前变体下是否有可用的按钮。"""
        for _s, _t, keys in _SIDE_SECTIONS:
            if _s == sec:
                return any(self._page_enabled(k) for k in keys)
        return False

    def _default_side_order(self) -> list:
        """按当前运行变体过滤出厂菜单，跳过空分区。"""
        out = []
        for sec, title, keys in _SIDE_SECTIONS:
            enabled = [k for k in keys if k in _NAV_BTN_ATTR and self._page_enabled(k)]
            if enabled and title:
                out.append(_hdr_key(sec))
            out.extend(enabled)
        return out

    def _build_side_headers(self):
        """一次性创建各分区头部（标签和改名按钮）。"""
        self._side_header_labels = {}
        self._side_header_rename_btns = {}
        self._side_headers = {}

        def _label(text, sec):
            w = QLabel(text)
            w.setObjectName("SideSectionLabel")
            w.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self._side_header_labels[sec] = w
            return w

        def _rename_hdr(text, sec):
            """助手 / 工具：标签 + 右侧改名铅笔按钮。"""
            hdr = QWidget()
            h = QHBoxLayout(hdr)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(2)
            lbl = _label(text, sec)
            lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            h.addWidget(lbl, 1, Qt.AlignVCenter)
            btn = QPushButton()
            btn.setObjectName("SideSectionRename")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFlat(True)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setAutoDefault(False)
            btn.setDefault(False)
            btn.setFixedSize(18, 18)
            btn.setToolTip("重命名分类")
            btn.clicked.connect(lambda: self._rename_section(sec))
            h.addWidget(btn, 0, Qt.AlignVCenter)
            self._side_header_rename_btns[sec] = btn
            return hdr

        self._side_headers = {
            "assistant": [_rename_hdr(_DEFAULT_SECTION_TITLES["assistant"], "assistant")],
            "tool":      [_rename_hdr(_DEFAULT_SECTION_TITLES["tool"], "tool")],
        }
        for widgets in self._side_headers.values():
            for hw in widgets:
                hw.installEventFilter(self)
                for c in hw.findChildren(QWidget):
                    c.installEventFilter(self)
        self._restyle_side_headers()

    def _restyle_side_headers(self, *_args):
        """随主题重刷分区标签 / 改名按钮配色（inline 样式的主题钩子）。"""
        try:
            label_qss = (
                f"color: {tk('text_faint')}; font-size: 11px; font-weight: 600; "
                f"padding: 6px 4px 6px 8px; margin: 0; background: transparent;"
            )
            rename_qss = (
                f"QPushButton#SideSectionRename{{background:transparent;border:none;"
                f"padding:0;margin:0;min-width:18px;min-height:18px;border-radius:0;}}"
                f"QPushButton#SideSectionRename:hover,"
                f"QPushButton#SideSectionRename:pressed{{background:transparent;border:none;}}"
            )
            icon_color = tk("text_faint")
            hover_color = tk("text")
            for sec, lbl in (self._side_header_labels or {}).items():
                lbl.setStyleSheet(label_qss)
            for w in (self._side_header_rename_btns or {}).values():
                w.setStyleSheet(rename_qss)
                w.setProperty("renameColor", icon_color)
                w.setProperty("renameHoverColor", hover_color)
                self._paint_section_rename_icon(w, hover=False)
        except Exception:
            log.exception("重刷侧栏分区样式失败")

    def _paint_section_rename_icon(self, btn, hover: bool = False):
        """分区改名按钮：线框铅笔，颜色随主题 / 悬停变化。"""
        if btn is None:
            return
        try:
            color = btn.property("renameHoverColor" if hover else "renameColor")
            if not color:
                color = tk("text" if hover else "text_faint")
            btn.setIcon(paint_header_rename_icon(14, str(color)))
            btn.setIconSize(QSize(14, 14))
            btn.setText("")
        except Exception:
            log.exception("刷新分区改名图标失败")

    def _rename_section(self, sec: str):
        """改名：QInputDialog 输入新标题 → 更新标签 → 写入 ui.section_names。"""
        try:
            from PyQt5.QtWidgets import QInputDialog
        except Exception:
            return
        prefs = getattr(self, "_user_prefs", None)
        names = {}
        if isinstance(prefs, dict):
            names = dict((prefs.get("ui") or {}).get("section_names") or {})
        current = names.get(sec) or _DEFAULT_SECTION_TITLES.get(sec, sec)
        text, ok = QInputDialog.getText(self, "重命名分类", "新名称：", text=current)
        if not ok:
            return
        new = (text or "").strip() or _DEFAULT_SECTION_TITLES.get(sec, sec)
        try:
            if not isinstance(prefs, dict):
                prefs = {}
                self._user_prefs = prefs
            ui = prefs.setdefault("ui", {})
            sn = dict(ui.get("section_names") or {})
            sn[sec] = new
            ui["section_names"] = sn
        except Exception:
            log.exception("保存分类名称失败")
        # 更新对应标签文字
        lbl = (self._side_header_labels or {}).get(sec)
        if lbl is not None:
            lbl.setText(new)
        try:
            self._queue_user_prefs()
        except Exception:
            log.exception("保存分类名称失败")

    def _apply_section_names(self, prefs: dict):
        """把分类名称刷到侧栏标签；缺省则恢复出厂标题。"""
        try:
            names = (prefs or {}).get("ui", {}).get("section_names") or {}
            if not isinstance(names, dict):
                names = {}
            factory = {s: t for s, t, _ks in _SIDE_SECTIONS if t}
            for sec, lbl in (self._side_header_labels or {}).items():
                name = names.get(sec)
                if name:
                    lbl.setText(str(name))
                elif sec in factory:
                    lbl.setText(factory[sec])
        except Exception:
            log.exception("恢复分类名称失败")

    def _rebuild_nav(self):
        """按 _side_order 重建导航列表。

        _side_order 里分项名是固定槽位（@hdr:xxx），与按钮平级渲染；
        助手/工具槽位前各插一个 stretch，实现「助手区垂直居中、工具区贴底」。
        """
        layout = getattr(self, "nav_layout", None)
        if layout is None:
            return
        while layout.count():
            it = layout.takeAt(0)
            w = it.widget()
            if w is not None:
                layout.removeWidget(w)
        for item in self._side_order:
            if _is_hdr(item):
                sec = item[len("@hdr:"):]
                if sec in ("assistant", "tool"):
                    layout.addStretch(1)
                for hw in self._side_headers.get(sec, []):
                    layout.addWidget(hw)
            else:
                btn = self._btn_for_key(item)
                if btn is not None:
                    layout.addWidget(btn)
        QTimer.singleShot(0, self._reposition_leds)
        QTimer.singleShot(0, self._sync_nav_scroll_btns)
        self._raise_side_leds()

    def _apply_side_order(self, keys):
        """应用持久化的顺序：校验/去重按钮与分项名槽位，缺失的补齐。

        兼容旧格式（纯按钮列表，无槽位）：自动按按钮分区插回分项名槽位。
        保留已保存的相对顺序（含跨分区的摆放），槽位去重后按各自分区归位。
        旧的视频/音频/图集三项收成「下载助手」。
        """
        try:
            keys = _fold_download_nav_keys(keys or [])
            if not any(_is_hdr(k) for k in keys):
                keys = self._inject_hdrs(keys)
            # 1) 校验 + 去重，保留原始相对顺序
            valid = []
            seen_btn = set()
            seen_hdr = set()
            for k in keys:
                if _is_hdr(k):
                    sec = k[len("@hdr:"):]
                    if sec in _SECTION_NAMES and self._section_enabled(sec) and sec not in seen_hdr:
                        valid.append(k)
                        seen_hdr.add(sec)
                elif k in _NAV_BTN_ATTR and self._page_enabled(k) and k not in seen_btn:
                    valid.append(k)
                    seen_btn.add(k)
            # 2) 每个启用分区都必须有唯一槽位，缺失的插到该分区第一个按钮之前
            for sec, _t, bkeys in _SIDE_SECTIONS:
                if sec == "pinned" or sec in seen_hdr or not self._section_enabled(sec):
                    continue
                pos = None
                for i, v in enumerate(valid):
                    if v in bkeys:
                        pos = i
                        break
                if pos is None:
                    pos = len(valid)
                valid.insert(pos, _hdr_key(sec))
                seen_hdr.add(sec)
            # 3) 补齐缺失的按钮。已有的不搬动。
            valid = fill_missing_side_keys(
                valid, self._default_side_order(),
            )
            # 4) 剔除误入的底栏项（系统总览 / 关于）
            valid = [k for k in valid if k not in ("about", "overview")]
            self._side_order = valid
            self._normalize_locked_side_order()
            self.side_btns = [
                b for b in (self._btn_for_key(k) for k in self._side_order) if b is not None
            ]
            self._rebuild_nav()
        except Exception:
            log.exception("应用侧栏顺序失败")

    @staticmethod
    def _inject_hdrs(button_order):
        """旧格式（纯按钮列表）→ 按按钮分区在首个按钮前插回分项名槽位。"""
        out = []
        placed = set()
        for k in button_order or []:
            sec = _SIDE_SECTION_MAP.get(k)
            if sec and sec != "pinned" and sec not in placed:
                out.append(_hdr_key(sec))
                placed.add(sec)
            out.append(k)
        return out

    def _normalize_locked_side_order(self):
        """锁定项归位：系统总览 / 关于都在底栏，不进可排序列表。"""
        order = list(getattr(self, "_side_order", None) or [])
        order = [k for k in order if k not in ("about", "overview")]
        self._side_order = order

    def _begin_side_nav_drag(self, key: str, btn, gpos):
        """原位按钮半透明仍占位；跟手半透明副本 + 插入线（不挤布局）。"""
        self._end_side_nav_drag()
        wrap = getattr(self, "side_wrap", None)
        if wrap is None or btn is None:
            return
        self._side_drag_key = key
        self._side_drag_btn = btn
        self._side_drag_grab = btn.mapFromGlobal(gpos)
        pix = None
        try:
            pix = btn.grab()
        except Exception:
            pix = None
        fx = QGraphicsOpacityEffect(btn)
        fx.setOpacity(0.5)
        btn.setGraphicsEffect(fx)
        try:
            btn.grabMouse()
        except Exception:
            pass
        ghost = QLabel(wrap)
        ghost.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        ghost.setAttribute(Qt.WA_StyledBackground, False)
        try:
            if pix is not None and not pix.isNull():
                ghost.setPixmap(pix)
            ghost.setFixedSize(btn.size())
        except Exception:
            ghost.setFixedSize(btn.size())
        gfx = QGraphicsOpacityEffect(ghost)
        gfx.setOpacity(0.55)
        ghost.setGraphicsEffect(gfx)
        ghost.show()
        self._side_drag_ghost = ghost
        guide = SideDropGuide(wrap)
        guide.hide()
        self._side_drop_guide = guide
        self._follow_side_nav_drag(gpos)
        self._place_side_drop_guide(key, self._drop_index(key, gpos))

    def _follow_side_nav_drag(self, gpos):
        wrap = getattr(self, "side_wrap", None)
        ghost = getattr(self, "_side_drag_ghost", None)
        btn = getattr(self, "_side_drag_btn", None)
        if wrap is None or ghost is None or btn is None:
            return
        grab = getattr(self, "_side_drag_grab", None)
        if grab is None:
            grab = QPoint(btn.width() // 2, btn.height() // 2)
        ghost.move(wrap.mapFromGlobal(gpos) - grab)
        ghost.show()
        ghost.raise_()
        guide = getattr(self, "_side_drop_guide", None)
        if guide is not None:
            guide.raise_()
        self._maybe_autoscroll_nav(gpos)

    def _slot_rect_in_wrap(self, key: str):
        """侧栏一项（按钮或分区头）在 side_wrap 坐标下的矩形。"""
        wrap = getattr(self, "side_wrap", None)
        if wrap is None or not key:
            return None
        w = None
        if _is_hdr(key):
            sec = key[len("@hdr:"):]
            hdrs = (getattr(self, "_side_headers", None) or {}).get(sec) or []
            w = hdrs[0] if hdrs else None
        else:
            w = self._btn_for_key(key)
        if w is None:
            return None
        try:
            return QRect(w.mapTo(wrap, QPoint(0, 0)), w.size())
        except Exception:
            return None

    def _side_visible_buttons(self, order) -> list:
        """order 中当前可见的导航按钮 key（分类名槽位不参与停车计数）。"""
        out = []
        for item in order or []:
            if _is_hdr(item):
                continue
            b = self._btn_for_key(item)
            if b is None or not b.isVisible():
                continue
            out.append(item)
        return out

    def _place_side_drop_guide(self, key: str, idx: int):
        """把插入线叠在落点缝上，不改布局。

        idx 与 _drop_index / _reorder_side 共用同一坐标系：
        others（去掉 key 的 _side_order）里第 idx 个元素之前，
        0=最前、len=最后。插入线永远贴按钮的顶边 / 底边，
        绝不压到分类名上：
        · 下方是按钮 → 画在下行按钮上沿（含分区顶部）
        · 下方是分类名 → 画在上方按钮下沿（上一分组底部）
        """
        guide = getattr(self, "_side_drop_guide", None)
        wrap = getattr(self, "side_wrap", None)
        if guide is None or wrap is None:
            return
        order = getattr(self, "_side_order", None) or []
        others = [k for k in order if k != key]
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            idx = 0
        n = len(others)
        if n <= 0:
            guide.hide()
            return
        idx = max(0, min(n, idx))
        r = None
        y = None
        if idx <= 0:
            r = self._slot_rect_in_wrap(others[0])
            y = r.top() if r is not None else None
        elif idx >= n:
            r = self._slot_rect_in_wrap(others[-1])
            y = r.bottom() if r is not None else None
        elif _is_hdr(others[idx]):
            # 下方是分类名：把按钮放在它上面那个按钮之后（分组底部）
            r = self._slot_rect_in_wrap(others[idx - 1])
            y = r.bottom() if r is not None else None
        else:
            # 下方是按钮：贴它的顶边（上方若是分类名即分区顶部）
            r = self._slot_rect_in_wrap(others[idx])
            y = r.top() if r is not None else None
        if r is None or y is None:
            guide.hide()
            return
        h = guide.height() or SideDropGuide.H
        guide.setFixedWidth(max(8, r.width()))
        guide.move(r.x(), y - h // 2)
        guide.show()
        guide.raise_()
        ghost = getattr(self, "_side_drag_ghost", None)
        if ghost is not None:
            ghost.raise_()

    def _maybe_autoscroll_nav(self, gpos):
        nav = getattr(self, "nav_scroll", None)
        if nav is None:
            return
        bar = nav.verticalScrollBar()
        if bar.maximum() <= bar.minimum():
            return
        vp = nav.viewport()
        top = vp.mapToGlobal(QPoint(0, 0)).y()
        bot = top + vp.height()
        y = gpos.y()
        band = 22
        if y < top + band:
            bar.setValue(bar.value() - 12)
        elif y > bot - band:
            bar.setValue(bar.value() + 12)

    def _end_side_nav_drag(self, rebuild: bool = True):
        """松手：原位恢复不透明，去掉跟手副本和插入线。"""
        del rebuild
        btn = getattr(self, "_side_drag_btn", None)
        if btn is not None:
            try:
                btn.releaseMouse()
            except Exception:
                pass
            try:
                btn.setGraphicsEffect(None)
            except Exception:
                pass
            try:
                btn.setCursor(Qt.PointingHandCursor)
                btn.setDown(False)
            except Exception:
                pass
        ghost = getattr(self, "_side_drag_ghost", None)
        guide = getattr(self, "_side_drop_guide", None)
        self._side_drag_key = None
        self._side_drag_btn = None
        self._side_drag_grab = None
        self._side_drag_ghost = None
        self._side_drop_guide = None
        for w in (ghost, guide):
            if w is None:
                continue
            try:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            except Exception:
                pass
        self._reposition_leds()

    def _drop_index(self, key: str, global_pos) -> int:
        """把 key 插到 others（去掉 key 的 _side_order）的哪个下标。

        只统计其它可见按钮的“中点”，分类名槽位 @hdr 不参与计数。
        下标 t 的含义：others[t] 之前（0=最前、len=最后）。
        同一缝隙若横跨分类名（上一分组底部 / 下一分区顶部两选一），
        按光标到上下两个按钮边的距离就近选择，插入线只贴按钮边，
        不会停在分类名上。
        """
        if key in _SIDE_LOCKED_KEYS:
            # 锁定项本身不可拖；若误算则保持原位
            try:
                return list(self._side_order).index(key)
            except ValueError:
                return 0
        order = getattr(self, "_side_order", None) or []
        others = [k for k in order if k != key]
        btns = self._side_visible_buttons(others)
        n = len(btns)
        if n <= 0:
            return 0
        y = global_pos.y()
        cnt = 0
        for item in btns:
            b = self._btn_for_key(item)
            try:
                if b.mapToGlobal(b.rect().center()).y() < y:
                    cnt += 1
            except Exception:
                continue
        if cnt <= 0:
            # 最前：放到第一个按钮之前（含它前面可能的槽位）
            return others.index(btns[0])
        if cnt >= n:
            # 最后：放到最后一个按钮之后
            return others.index(btns[-1]) + 1
        up = btns[cnt - 1]
        low = btns[cnt]
        pos_after_up = others.index(up) + 1   # 上一分组底部
        pos_before_low = others.index(low)    # 下一分区顶部
        if pos_after_up == pos_before_low:
            # 两个按钮挨着（中间没有分类名）：同一个缝
            return pos_before_low
        # up 与 low 之间有分类名 / 分隔线 / 弹性空档：按光标距哪边近吸附
        u = self._btn_for_key(up)
        l = self._btn_for_key(low)
        try:
            ub = u.mapToGlobal(QPoint(0, u.height())).y()
            lt = l.mapToGlobal(QPoint(0, 0)).y()
            if y < (ub + lt) / 2.0:
                return pos_after_up
        except Exception:
            pass
        return pos_before_low

    def _reorder_side(self, key: str, index: int):
        """把 key 挪到 others（去掉 key 后的 _side_order）的第 index 位。

        index 与 _drop_index / _place_side_drop_guide 共用同一坐标系：
        插到 others[index] 之前（0=最前、len=最后）。保证插入线的
        缝隙与松手后的最终落点一致，不会被分类名槽位顶乱。锁定项拒绝移动。
        """
        try:
            if key in _SIDE_LOCKED_KEYS:
                return
            order = self._side_order
            if key not in order:
                return
            order.remove(key)
            try:
                index = int(index)
            except (TypeError, ValueError):
                index = 0
            index = max(0, min(len(order), index))
            order.insert(index, key)
            self._normalize_locked_side_order()
            self.side_btns = [
                b for b in (self._btn_for_key(k) for k in self._side_order) if b is not None
            ]
            self._rebuild_nav()
        except Exception:
            log.exception("拖拽重排侧栏失败")

    def _persist_side_order(self):
        """拖拽结束：把侧栏顺序写入 user.txt（ui.side_order），立即落盘。"""
        try:
            self._normalize_locked_side_order()
            prefs = getattr(self, "_user_prefs", None)
            if prefs is None:
                return
            prefs.setdefault("ui", {})["side_order"] = list(self._side_order)
            self._queue_user_prefs()
        except Exception:
            log.exception("保存侧栏顺序失败")

    def _style_sidebar_extras(self):
        """侧边栏分组标签与分割线（随主题内联）。"""
        lbl_qss = (
            f"color: {tk('text_faint')}; font-size: 11px; font-weight: 600; "
            f"padding: 8px 8px 2px 8px; margin: 0; background: transparent;"
        )
        if getattr(self, "lbl_assistant", None) is not None:
            self.lbl_assistant.setStyleSheet(lbl_qss)
        if getattr(self, "lbl_tool", None) is not None:
            self.lbl_tool.setStyleSheet(lbl_qss)
        # 预下载 / 批处理角标主题色
        for badge in (
            getattr(self, "badge_pre_download", None),
            getattr(self, "badge_batch_download", None),
        ):
            if badge is not None and hasattr(badge, "refresh_theme"):
                try:
                    badge.refresh_theme()
                except Exception:
                    pass

    def _show_settings_about(self):
        """兼容旧调用：打开系统总览（原配置内容已并入该页）。"""
        self._goto_overview_page()

    def _clear_shortcut_origin(self, *_):
        overview = getattr(self, "page_overview", None)
        if overview is not None and self.stack.currentWidget() is not overview:
            overview.hotkeys.clear_origin()

    def edit_shortcut(self, action):
        """从实际显示的页面进入，返回时复用原页面，不触发默认页签和滚动重置。"""
        source = self.stack.currentWidget()
        if self._record_home_lock is not None or source is self.page_overview:
            return
        key = next((k for k, spec in _PAGE_LOADERS.items()
                    if getattr(self, spec[2], None) is source), None)
        if key is None:
            return
        self._goto_overview_page()
        if self.stack.currentWidget() is self.page_overview:
            self.page_overview._select_tab(4)
            self.page_overview.hotkeys.focus_action(action, key, self._title_for(source))

    def return_from_shortcuts(self, key):
        source = getattr(self, _PAGE_LOADERS[key][2], None)
        if source is not None and self.stack.indexOf(source) >= 0:
            self._switch(self.stack.indexOf(source), self._btn_for_key(key))

    def _goto_overview_page(self):
        """打开底栏「系统总览」。"""
        if self._record_home_lock is not None:
            return
        page = self._ensure_page("overview")
        btn = getattr(self, "btn_overview", None)
        if page is None:
            log.warning("系统总览未初始化")
            return
        try:
            self._switch(self.stack.indexOf(page), btn)
        except Exception:
            log.exception("打开系统总览失败")
            return
        try:
            if hasattr(page, "on_enter"):
                page.on_enter()
        except Exception:
            log.exception("系统总览 on_enter 失败")

    def _close_app_log_handlers(self):
        """关闭并拦住 app.log，便于删除或被备份替换。"""
        from utils.logger import suspend_file_logging

        suspend_file_logging()

    # ── 数据管理：导出 / 导入 / 重置（覆盖全部本地业务数据）────────
    def _local_data_roots(self):
        """[(zip 前缀, 绝对路径)]：records + 图集下载历史 + 速存 cards。"""
        from utils.app_paths import local_data_roots
        return local_data_roots()

    def _wipe_dir_contents(self, dir_path: str, label: str = ""):
        """删除目录内全部文件/子目录。返回 (cleared_names, errors)。"""
        import shutil

        cleared, errors = [], []
        if not os.path.isdir(dir_path):
            return cleared, errors
        prefix = f"{label}/" if label else ""
        for name in list(os.listdir(dir_path)):
            path = os.path.join(dir_path, name)
            tag = f"{prefix}{name}"
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                cleared.append(tag)
            except Exception as e:
                # Windows 上偶发文件锁：尽量截断为空
                try:
                    if os.path.isfile(path):
                        with open(path, "w", encoding="utf-8") as f:
                            f.truncate(0)
                        cleared.append(f"{tag}(已清空)")
                    else:
                        errors.append(f"{tag}: {e}")
                except Exception as e2:
                    errors.append(f"{tag}: {e2}")
        return cleared, errors

    def _wipe_records_dir(self):
        """兼容旧调用：清空 data/ + records/。"""
        return self._wipe_all_local_data()

    def _wipe_all_local_data(self):
        """清空导出范围内全部本地数据目录。"""
        cleared, errors = [], []
        for label, path in self._local_data_roots():
            c, e = self._wipe_dir_contents(path, label)
            cleared.extend(c)
            errors.extend(e)
        return cleared, errors

    def _apply_prefs_to_all_pages(self, prefs: dict, *, allow_scale_restart: bool = False) -> bool:
        """把 prefs 刷到全部业务页与壳层控件。

        allow_scale_restart=True 且缩放与当前进程不一致时会重启应用并返回 True
        （调用方应立即 return，后续逻辑不会执行）。
        """
        prefs = prefs if isinstance(prefs, dict) else default_prefs()
        self._user_prefs = prefs
        self.hotkey_manager.load(prefs)
        ui_prefs = prefs.get("ui") or {}

        # 主题
        want_light = ui_prefs.get("theme", "dark") != "dark"
        if want_light != bool(getattr(self, "is_light_theme", False)):
            try:
                self._toggle_theme()
            except Exception:
                log.exception("应用主题失败")

        # 侧栏顺序 / 分区名 / 窗口
        try:
            order = ui_prefs.get("side_order") or self._default_side_order()
            self._apply_side_order(order)
        except Exception:
            log.exception("应用侧栏顺序失败")
        try:
            self._apply_section_names(prefs)
        except Exception:
            log.exception("应用分区名称失败")
        try:
            self._apply_window_geometry(ui_prefs)
        except Exception:
            log.exception("应用窗口尺寸失败")

        # 缩放
        try:
            want_scale = float(ui_prefs.get("scale", 1.0) or 1.0)
            want_scale = self._normalize_ui_scale(want_scale)
            self._ui_scale = want_scale
            if allow_scale_restart and abs(want_scale - self._read_active_qt_scale()) > 1e-6:
                self._apply_ui_scale(
                    want_scale, from_prefs=False, save=True, restart=True
                )
                return True
        except Exception:
            log.exception("应用界面缩放失败")

        # 区域录屏路径：空则由公共根 / 截图路径派生（与启动加载一致）
        try:
            rr = dict(prefs.get("region_record") or {})
            derived = _usable_or_derived_save_path(
                prefs, rr.get("save_path"), "RegionRecord"
            )
            if derived != (rr.get("save_path") or "").strip().replace("\\", "/"):
                rr["save_path"] = derived
                prefs["region_record"] = rr
                self._user_prefs = prefs
        except Exception:
            log.exception("派生区域录屏路径失败")

        # 图片处理路径：空则由公共根派生 …/ImageProc
        try:
            ip = dict(prefs.get("image_proc") or {})
            derived = _usable_or_derived_save_path(
                prefs, ip.get("save_path"), "ImageProc"
            )
            if derived != (ip.get("save_path") or "").strip().replace("\\", "/"):
                ip["save_path"] = derived
                prefs["image_proc"] = ip
                self._user_prefs = prefs
        except Exception:
            log.exception("派生图片处理路径失败")

        try:
            vc = dict(prefs.get("voice_clone") or {})
            derived = _usable_or_derived_save_path(
                prefs, vc.get("save_path"), "VoiceClone"
            )
            if derived != (vc.get("save_path") or "").strip().replace("\\", "/"):
                vc["save_path"] = derived
                prefs["voice_clone"] = vc
                self._user_prefs = prefs
        except Exception:
            log.exception("派生语音克隆路径失败")

        # 各业务页设置
        page_keys = (
            (getattr(self, "page_fast", None), "fast_save"),
            (getattr(self, "page_shot", None), "screenshot"),
            (getattr(self, "page_region_rec", None), "region_record"),
            (getattr(self, "page_img_proc", None), "image_proc"),
            (getattr(self, "page_gallery", None), "gallery"),
            (getattr(self, "page_points", None), "points_calc"),
            (getattr(self, "page_sub_usage", None), "sub_usage"),
            (getattr(self, "page_voice", None), "voice_input"),
            (getattr(self, "page_auk", None), "voice_clone"),  # 音频处理 · CosVoice3
            (getattr(self, "page_text_editor", None), "text_editor"),
            (getattr(self, "page_custom_keys", None), "custom_keys"),
            (getattr(self, "page_douyin", None), "video"),  # PageVideo 容器
            (getattr(self, "page_audio", None), "audio"),
            (getattr(self, "page_prompt", None), "prompt_editor"),
            (getattr(self, "page_clock", None), "clock"),
            (getattr(self, "page_tz_fx", None), "timezone_fx"),
        )
        for page, key in page_keys:
            if page is None or not hasattr(page, "apply_settings"):
                continue
            try:
                page.apply_settings(prefs.get(key) or {})
            except Exception:
                log.exception("恢复 %s 设置失败", key)

        # 图集 Pixiv 独立段（与 gallery 嵌套段并存）
        try:
            gal = getattr(self, "page_gallery", None)
            pixiv = getattr(gal, "page_pixiv", None) if gal is not None else None
            if pixiv is not None and hasattr(pixiv, "apply_settings"):
                pixiv.apply_settings(prefs.get("gallery_pixiv") or {})
        except Exception:
            log.exception("恢复 Pixiv 图集设置失败")

        # 自动下载侧栏开关 + 白名单（关于页）
        try:
            ca = prefs.get("clipboard_auto") or {}
            for key in ("video", "gallery"):
                button = getattr(self, f"led_{key}_auto", None)
                if button is not None:
                    button.setChecked(bool(ca.get(key, False)))
        except Exception:
            log.exception("恢复自动下载开关失败")

        # 文件型业务数据：粘贴仓库 / 积分历史 / 时区城市 / 速存 cards
        try:
            if hasattr(self, "page_paste") and hasattr(self.page_paste, "_reload"):
                self.page_paste._reload()
        except Exception:
            log.exception("刷新粘贴助手失败")
        try:
            page = getattr(self, "page_marks", None)
            if page is not None and hasattr(page, "reload_from_disk"):
                section = prefs.get("marks") if isinstance(prefs.get("marks"), dict) else {}
                page.reload_from_disk(section)
        except Exception:
            log.exception("刷新网站收藏夹失败")
        try:
            if hasattr(self, "page_points") and hasattr(self.page_points, "_refresh_records"):
                self.page_points._refresh_records()
        except Exception:
            log.exception("刷新积分记录失败")
        try:
            tz = getattr(self, "page_tz_fx", None)
            if tz is not None and hasattr(tz, "reload_cities_from_disk"):
                tz.reload_cities_from_disk()
        except Exception:
            log.exception("刷新时区城市失败")
        try:
            pf = getattr(self, "page_fast", None)
            if pf is not None and hasattr(pf, "_refresh_record_cards"):
                pf._refresh_record_cards()
        except Exception:
            log.exception("刷新速存记录卡片失败")

        # 侧栏 LED / 设置卡
        try:
            self._sync_fast_led()
        except Exception:
            pass
        try:
            if hasattr(self, "led_shot") and hasattr(self, "page_shot"):
                self.led_shot.setChecked(self.page_shot.checkbox_enable.isChecked())
        except Exception:
            pass
        try:
            if hasattr(self, "page_about") and hasattr(self.page_about, "reload_from_prefs"):
                self.page_about.reload_from_prefs()
        except Exception:
            log.exception("刷新关于页失败")
        try:
            if hasattr(self, "page_overview") and hasattr(self.page_overview, "reload_from_prefs"):
                self.page_overview.reload_from_prefs()
        except Exception:
            log.exception("刷新系统总览设置失败")
        try:
            self._apply_pre_dl_auto_from_prefs(prefs, persist=False)
        except Exception:
            log.exception("应用预下载开关失败")
        # 侧栏剪贴板归属 + 静默复制（导入 / 重置后与 prefs 对齐）
        try:
            self._apply_clipboard_owner_from_prefs(prefs, persist=False)
        except Exception:
            log.exception("应用剪贴板归属失败")
        try:
            self._apply_silent_copy_from_prefs(prefs)
        except Exception:
            log.exception("应用静默复制开关失败")
        self.hotkey_manager.rebind()
        try:
            ca = prefs.get("clipboard_auto") if isinstance(prefs.get("clipboard_auto"), dict) else {}
            self._restore_paste_clipboard_history((ca or {}).get("history"))
        except Exception:
            log.exception("应用粘贴复制记录失败")
        return False

    def _apply_factory_defaults_after_records_reset(self) -> bool:
        """磁盘清空后：界面与内存配置恢复出厂默认，并写回干净 user.txt。

        返回当前进程缩放是否不是 1×。调用方先弹出完成提示，再重启。
        """
        prefs = default_prefs()
        self._user_prefs = prefs
        self._ui_scale = 1.0
        try:
            self._apply_prefs_to_all_pages(prefs, allow_scale_restart=False)
        except Exception:
            log.exception("重置后应用默认设置失败")
        try:
            self._save_user_prefs()
        except Exception:
            log.exception("重置后保存默认 user.txt 失败")
        try:
            return abs(self._read_active_qt_scale() - 1.0) > 1e-6
        except Exception:
            log.exception("重置后检查界面缩放失败")
            return False

    def _run_data_backup(self, parent, title, progress_text, work, completed):
        from PyQt5.QtWidgets import QProgressDialog
        from utils.qthread_util import ResultWorker

        progress = QProgressDialog(progress_text, "", 0, 0, parent)
        progress.setWindowTitle(title)
        progress.setWindowModality(Qt.ApplicationModal)
        progress.setCancelButton(None)
        progress.setWindowFlag(Qt.WindowCloseButtonHint, False)
        progress.setMinimumDuration(0)

        def execute():
            try:
                return work(), None
            except Exception as exc:
                log.exception("%s失败", title)
                return None, str(exc)

        def finish(outcome):
            self._data_backup_worker = None
            progress.close()
            progress.deleteLater()
            result, error = outcome
            if error is not None:
                message_box_critical(parent, title + "失败", error)
            else:
                completed(result)
            self._pre_dl_try_schedule()

        worker = ResultWorker(execute, self)
        self._data_backup_worker = worker
        worker.ready.connect(finish)
        worker.finished.connect(worker.deleteLater)
        progress.show()
        worker.start()

    def _on_export_records(self, parent=None):
        from datetime import datetime
        from PyQt5.QtWidgets import QFileDialog
        from utils.data_backup import export_backup

        if getattr(self, "_data_backup_worker", None) is not None:
            return
        parent = parent or self
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            parent, "导出本地数据", f"桌面助手_数据备份_{stamp}.zip", "ZIP 文件 (*.zip)"
        )
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        if not self._save_user_prefs():
            message_box_critical(parent, "导出失败", "无法保存当前设置。")
            return
        roots = self._local_data_roots()
        self._run_data_backup(
            parent, "导出", "正在创建数据备份…",
            lambda: export_backup(path, roots),
            lambda count: message_box_info(
                parent, "导出完成", f"已导出 {count} 个文件到：\n{path}\n\n备份已排除 API 密钥。"
            ),
        )

    def _on_import_records(self, parent=None):
        from PyQt5.QtWidgets import QFileDialog, QMessageBox
        from utils.data_backup import restore_backup

        if getattr(self, "_data_backup_worker", None) is not None:
            return
        parent = parent or self
        if self._is_any_download_busy():
            message_box_warn(parent, "导入本地数据", "请先停止下载，再导入备份。")
            return
        path, _ = QFileDialog.getOpenFileName(
            parent, "导入本地数据", "", "ZIP 文件 (*.zip);;所有文件 (*.*)"
        )
        if not path:
            return
        self._data_restore_pending = True
        try:
            reply = QMessageBox.warning(
                parent, "导入本地数据",
                "导入会替换备份中包含的本地数据。建议先导出当前数据。\n\n是否继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            if self._is_any_download_busy():
                message_box_warn(parent, "导入本地数据", "后台任务仍在运行，请停止后重试。")
                return
            self._prefs_timer.stop()
            if not self._save_user_prefs():
                message_box_critical(parent, "导入失败", "无法保存当前设置。")
                return
            local = self._collect_user_prefs()
            roots = self._local_data_roots()

            def restore():
                from utils.logger import resume_file_logging
                return restore_backup(
                    path, roots, local,
                    before_replace=self._close_app_log_handlers,
                    after_replace=resume_file_logging,
                )

            def completed(_result):
                try:
                    needs_restart = self._apply_records_from_disk()
                except Exception:
                    log.exception("导入后应用配置失败")
                    message_box_warn(parent, "导入完成", "数据已恢复，请重新启动以刷新界面。")
                    return
                message_box_info(parent, "导入完成", "本地数据已从备份恢复。")
                if needs_restart:
                    self._apply_ui_scale(
                        self._ui_scale, from_prefs=False, save=True, restart=True
                    )

            self._run_data_backup(parent, "导入", "正在验证并恢复备份…", restore, completed)
        finally:
            self._data_restore_pending = False

    def _apply_records_from_disk(self) -> bool:
        """从磁盘重载偏好与各页数据（导入后用）。

        返回是否要在提示之后重启，以套用备份里的界面缩放。
        不在刷新页面的中途重启，否则完成提示会叠在正在退出的窗口上。
        """
        from utils.pre_download import PreDownloadStore

        prefs, _created = load_user_prefs()
        self._pre_dl_store = PreDownloadStore()
        self._refresh_pre_dl_panels()
        self._apply_prefs_to_all_pages(prefs, allow_scale_restart=False)
        try:
            want = self._normalize_ui_scale(float((prefs.get("ui") or {}).get("scale", 1.0) or 1.0))
            return abs(want - self._read_active_qt_scale()) > 1e-6
        except Exception:
            log.exception("导入后检查界面缩放失败")
            return False

    def _on_reset_records(self, parent=None):
        """数据管理「重置」：清空全部本地数据目录并恢复出厂设置。"""
        from PyQt5.QtWidgets import QMessageBox

        if getattr(self, "_data_backup_worker", None) is not None:
            return
        parent = parent or self
        reply = QMessageBox.warning(
            parent,
            "重置本地数据",
            "将清除本机的本地数据，包括：\n"
            "· 用户偏好、粘贴仓库、积分历史、时区城市、日志\n"
            "· 网站集（marks.json）\n"
            "· 已下记录（downloaded.txt）\n"
            "· 速存记录模式卡片\n"
            "· 知识库（游戏助手 gameassist/、游戏大脑 gamebrain/）\n"
            "· 侧栏顺序 / 分区名 / 主题 / 缩放 / 各页保存路径\n\n"
            "此操作不可撤销。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        if not prefs_writer.idle.wait(5):
            message_box_critical(parent, "重置失败", "配置仍在写入，请稍后重试。")
            return
        self._prefs_timer.stop()
        from utils.logger import resume_file_logging

        cleared, errors = [], []
        wipe_exc = None
        try:
            self._close_app_log_handlers()
            cleared, errors = self._wipe_all_local_data()
        except Exception as exc:
            wipe_exc = exc
        finally:
            resume_file_logging()
        if wipe_exc is not None:
            log.error(
                "清空本地数据失败",
                exc_info=(type(wipe_exc), wipe_exc, wipe_exc.__traceback__),
            )
            message_box_critical(parent, "重置失败", "清空本地数据时出错，请查看日志。")
            return

        try:
            log.info("用户重置本地数据：cleared=%s errors=%s", cleared, errors)
        except Exception:
            pass

        needs_restart = False
        try:
            needs_restart = bool(self._apply_factory_defaults_after_records_reset())
        except Exception:
            log.exception("重置后恢复默认设置失败")

        n = len(cleared)
        msg = f"已清除 {n} 项本地数据，设置已恢复默认。"
        if errors:
            msg += "\n\n以下项未能完全删除：\n" + "\n".join(errors[:8])
            if len(errors) > 8:
                msg += f"\n…共 {len(errors)} 项"
        if needs_restart:
            msg += "\n\n当前界面缩放不是 1×，点确定后会重新打开程序。"
        message_box_info(parent, "重置完成", msg)
        if needs_restart:
            try:
                self._apply_ui_scale(1.0, from_prefs=False, save=True, restart=True)
            except Exception:
                log.exception("重置后应用默认缩放失败")

    def _toggle_theme(self):
        self.is_light_theme = not self.is_light_theme
        name = "light" if self.is_light_theme else "dark"

        # 浅色界面显示月亮（切到深色）；深色界面显示太阳（切到浅色）
        self.btn_theme.setText("🌙" if self.is_light_theme else "☀")
        self._set_titlebar_theme(not self.is_light_theme)

        # 1) 应用级 QSS
        self._apply_qss('app_light.qss' if self.is_light_theme else 'app.qss')

        self.update()

        # 2) 广播给所有控件级样式的订阅者
        theme.set_theme(name)

        # 3) 主窗口自身的内联样式
        self._style_sidebar_extras()

        # 5) 全站功能区标准卡：按新主题重刷内联外观（与系统总览三块一致）
        restyle_all_func_cards(self)
        try:
            self._refresh_clock_header_icon()
        except Exception:
            pass
        try:
            self._refresh_bubble_header_icon()
        except Exception:
            pass

    def _set_titlebar_theme(self, is_dark):
        # 动态控制 Windows 原生标题栏颜色
        try:
            hwnd = int(self.winId())
            rounded = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(rounded), 4)
            value = ctypes.c_int(1 if is_dark else 0)
            for attr in (20, 19):   # 20=新版 Win10/11，19=20H1 之前的旧属性号
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass
