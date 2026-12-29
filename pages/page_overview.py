# pages/page_overview.py

from styles.action_buttons import mark_action
from PyQt5.QtCore import Qt, QThread, QTimer, QSize, QEvent, QAbstractNativeEventFilter, QCoreApplication, pyqtSignal
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QProgressBar,
    QButtonGroup, QScrollArea, QFrame, QSizePolicy, QPushButton, QApplication,
)
import ctypes
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen
from styles.tool_widgets import tool_icon
import platform, shutil, sys, subprocess
from styles.style_all import (
    PAGE_COLUMN_GAP, PAGE_ROW_GAP, SegmentButton,
    install_card_title,
    make_card,
    make_grid_row,
    restyle_card_frame,
    restyle_card_title,
    content_primary_color,
    content_secondary_color,
    CARD_TOP_GAP,
    CARD_LEFT_GAP,
    CARD_RIGHT_GAP,
    CARD_BOTTOM_GAP,
    theme,
    tk,
    apply_mini_button,
)
from pages.settings_section import SettingsSection
from utils.logger import get_logger
from utils.qthread_util import stop_qthread

log = get_logger(__name__)

# 首页两列与指南高度对齐。
OVERVIEW_ROW_H = 23
OVERVIEW_FONT_PX = 13

# 屏幕取色全局热键 Ctrl+2。id 避开速存 0x1002–0x1006、截图 0x1010、粘贴 0x1020、F7 0x1030。
_WM_HOTKEY = 0x0312
_MOD_CONTROL = 0x0002
_MOD_NOREPEAT = 0x4000
_COLOR_HOTKEY_ID = 0x1040
_VK_2 = 0x32
_COLOR_HOTKEY_LABEL = "Ctrl+2"

try:
    import ctypes.wintypes as _wintypes
except Exception:  # pragma: no cover
    _wintypes = None


class _ColorHotkeyFilter(QAbstractNativeEventFilter):
    """把 Ctrl+2 的 WM_HOTKEY 转到主线程。"""

    def __init__(self, callback, hotkey_id: int):
        super().__init__()
        self._cb = callback
        self._hid = int(hotkey_id)

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType not in ("windows_generic_MSG", "windows_dispatcher_MSG"):
                return False, 0
            if _wintypes is None:
                return False, 0
            msg = _wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and int(msg.wParam) == self._hid:
                cb = self._cb
                if callable(cb):
                    try:
                        cb()
                    except Exception:
                        log.exception("取色热键回调失败")
                return True, 0
        except Exception:
            log.exception("取色热键消息过滤失败")
        return False, 0


class _ShrinkLabel(QLabel):
    """单行文字：宽度可压到 0，超出用省略号。避免把总览两列最小宽度顶爆。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self.setToolTip(self._full)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setWordWrap(False)
        self._elide()

    def setText(self, text):
        self._full = text or ""
        self._elide()

    def _elide(self):
        fm = self.fontMetrics()
        super().setText(fm.elidedText(self._full, Qt.ElideRight, max(0, self.width())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def showEvent(self, e):
        super().showEvent(e)
        self._elide()


class _OverviewScrollHost(QWidget):
    """总览滚动内容：横向最小宽度为 0，避免 QScrollArea 按子控件 sizeHint 撑出窗口。"""

    def minimumSizeHint(self):
        s = super().minimumSizeHint()
        return QSize(0, s.height())

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(0, s.height())


class _EqualWidthRow(QWidget):
    """整页两列容器：始终按当前宽度 1:1 切，且不把最小宽度锁死。

    QHBoxLayout 的 stretch 只分配「超出 sizeHint 的剩余空间」，窄窗时两列
    会按 sizeHint 比例偏一边。旧实现用 setFixedWidth 强制对半，但 setFixedWidth
    会把 min=max 锁在当次宽度上——窗口从大缩到最小时列宽收不回去，右侧（含
    「重置」）被滚动区裁掉。这里改成 setGeometry，min/max 保持可收缩。
    """

    def __init__(self, spacing: int = 8, parent=None):
        super().__init__(parent)
        self._spacing = int(spacing)
        self._left = None
        self._right = None
        self._placing = False
        self._place_queued = False
        self.setMinimumWidth(0)
        pol = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        pol.setHeightForWidth(True)
        self.setSizePolicy(pol)

    def set_columns(self, left: QWidget, right: QWidget):
        self._left = left
        self._right = right
        for w in (left, right):
            w.setParent(self)
            w.setMinimumWidth(0)
            w.setMaximumWidth(16777215)
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            w.show()
        self.updateGeometry()
        self._place()

    def minimumSizeHint(self):
        return QSize(0, self._needed_height(max(1, self.width())))

    def sizeHint(self):
        return QSize(0, self._needed_height(max(1, self.width())))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._needed_height(w)

    def _half(self, total_w):
        return max(1, (max(0, int(total_w)) - self._spacing) // 2)

    def _col_h(self, col, half):
        if col is None:
            return 0
        # 流式控件按当前列宽换行，避免窄宽度下的默认 sizeHint 留出整屏空白。
        h = col.heightForWidth(half) if col.hasHeightForWidth() else -1
        if h <= 0:
            h = col.sizeHint().height()
        return max(1, h, col.minimumSizeHint().height(), col.minimumHeight())

    def _needed_height(self, total_w):
        half = self._half(total_w)
        return max(self._col_h(self._left, half), self._col_h(self._right, half), 1)

    def event(self, e):
        if e.type() == QEvent.LayoutRequest and not self._placing:
            self.updateGeometry()
            self._queue_place()
        return super().event(e)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _queue_place(self):
        if self._place_queued or self._placing:
            return
        self._place_queued = True
        QTimer.singleShot(0, self._flush_place)

    def _flush_place(self):
        self._place_queued = False
        self._place()

    def _place(self):
        if self._left is None or self._right is None or self._placing:
            return
        w = self.width()
        if w <= 0:
            return
        self._placing = True
        try:
            half = self._half(w)
            # 列高至少要能放下布局真实内容；过矮 setGeometry 会把子控件叠在一起
            lh = max(1, self._col_h(self._left, half), int(self._left.minimumSizeHint().height()))
            rh = max(1, self._col_h(self._right, half), int(self._right.minimumSizeHint().height()))
            needed = max(lh, rh, 1)
            rw = w - half - self._spacing
            rx = half + self._spacing
            lg = self._left.geometry()
            rg = self._right.geometry()
            # 矩形没变也 setGeometry 会再发一次布局请求，总览两列跟着重切，画面抖
            if (
                lg.x() == 0 and lg.y() == 0 and lg.width() == half and lg.height() == lh
                and rg.x() == rx and rg.y() == 0 and rg.width() == rw and rg.height() == rh
                and self.minimumHeight() == needed
                and self.maximumHeight() >= needed
                and self.height() >= needed
            ):
                return
            # 各列按自身内容高度（顶对齐），避免矮列被拉高后在「环境信息」下留空
            self._left.setGeometry(0, 0, half, lh)
            self._right.setGeometry(rx, 0, rw, rh)
            self.setMinimumHeight(needed)
            if self.maximumHeight() < needed:
                self.setMaximumHeight(16777215)
            if self.height() < needed:
                self.resize(w, needed)
        finally:
            self._placing = False

# 资源监控进度条：已达段颜色 / 未达轨道（浅色）
_BAR_CHUNK = {
    "BarDisk": "#ff9f30",
    "BarTemp": "#f07f3c",
    "BarPower": "#9b59b6",
}


def _meter_track_color() -> str:
    """进度条未达部分（浅色轨道）。"""
    return "#4a5575" if theme.is_dark else "#e8edf5"


def _apply_meter_bar_style(bar: QProgressBar, chunk: str) -> None:
    """内联刷进度条：半粗 4px + 浅色轨道 + 无外框 + 彩色已达段。

    不用只依赖全局 QSS：行容器若曾用无选择器透明背景，会冲掉轨道底色。
    """
    track = _meter_track_color()
    bar.setStyleSheet(
        f"QProgressBar{{"
        f"background:{track};border:none;border-radius:2px;"
        f"min-height:4px;max-height:4px;height:4px;"
        f"padding:0;text-align:center;color:transparent;}}"
        f"QProgressBar::chunk{{background:{chunk};border-radius:2px;}}"
    )


_IS_WIN = sys.platform.startswith("win")


# ══════════════ Windows 集成显卡利用率（PDH 性能计数器） ══════════════
# 说明：nvidia-smi 只适用于 NVIDIA 独显。笔记本常见的 Intel/AMD 集显读不到数据，
# 会导致“资源监控”里 GPU 相关几项全空。这里用 Windows 自带的性能计数器
# “\GPU Engine(*)\Utilization Percentage” 读取任意厂商 GPU 的利用率作为兜底。
# 全程 try/except 包裹，任何异常都安全退回 None，绝不影响主界面刷新。
if _IS_WIN:
    import ctypes
    from ctypes import wintypes

    class _PDH_UNION(ctypes.Union):
        _fields_ = [
            ("longValue", ctypes.c_long),
            ("doubleValue", ctypes.c_double),
            ("largeValue", ctypes.c_longlong),
            ("AnsiStringValue", ctypes.c_char_p),
            ("WideStringValue", ctypes.c_wchar_p),
        ]

    class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
        _fields_ = [("CStatus", wintypes.DWORD), ("value", _PDH_UNION)]

    class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
        _fields_ = [("szName", ctypes.c_wchar_p),
                    ("FmtValue", _PDH_FMT_COUNTERVALUE)]

    _PDH_FMT_DOUBLE = 0x00000200

    class _PdhGpu:
        """读取整机 GPU 利用率（取各引擎实例的最大值，近似任务管理器口径）。"""
        def __init__(self):
            self._ok = False
            self.hq = None
            try:
                self.pdh = ctypes.WinDLL("pdh")
                self.hq = wintypes.HANDLE()
                if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.hq)) != 0:
                    return
                self.counter = wintypes.HANDLE()
                path = r"\GPU Engine(*)\Utilization Percentage"
                if self.pdh.PdhAddEnglishCounterW(
                        self.hq, path, 0, ctypes.byref(self.counter)) != 0:
                    return
                # 首次采样（计数器需要两次采样才能计算）
                self.pdh.PdhCollectQueryData(self.hq)
                self._ok = True
            except Exception:
                self._ok = False

        def read(self):
            if not self._ok:
                return None
            try:
                if self.pdh.PdhCollectQueryData(self.hq) != 0:
                    return None
                size = wintypes.DWORD(0)
                count = wintypes.DWORD(0)
                # 第一次调用取所需缓冲区大小
                self.pdh.PdhGetFormattedCounterArrayW(
                    self.counter, _PDH_FMT_DOUBLE,
                    ctypes.byref(size), ctypes.byref(count), None)
                if size.value == 0 or count.value == 0:
                    return None
                buf = ctypes.create_string_buffer(size.value)
                if self.pdh.PdhGetFormattedCounterArrayW(
                        self.counter, _PDH_FMT_DOUBLE,
                        ctypes.byref(size), ctypes.byref(count), buf) != 0:
                    return None
                item_sz = ctypes.sizeof(_PDH_FMT_COUNTERVALUE_ITEM_W)
                # 防越界：以缓冲区实际容量为准
                safe_n = min(count.value, size.value // item_sz)
                best = 0.0
                for i in range(safe_n):
                    item = _PDH_FMT_COUNTERVALUE_ITEM_W.from_buffer(buf, i * item_sz)
                    v = item.FmtValue.value.doubleValue
                    if v == v and v > best:   # 过滤 NaN
                        best = v
                return max(0, min(100, int(round(best))))
            except Exception:
                return None


def _detect_gpu_name():
    """返回主显卡名称（用于占位提示），失败返回空串。仅 Windows。"""
    if not _IS_WIN:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128),
                ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128),
                ("DeviceKey", wintypes.WCHAR * 128),
            ]
        i = 0
        names = []
        while True:
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            s = dd.DeviceString.strip()
            if s and s not in names:
                names.append(s)
            i += 1
            if i > 16:
                break
        return names[0] if names else ""
    except Exception:
        return ""


def _detect_cpu_name():
    """从注册表读取友好的 CPU 名称（比 platform.processor() 更可读）。仅 Windows。"""
    if not _IS_WIN:
        return ""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
        winreg.CloseKey(key)
        return (val or "").strip()
    except Exception:
        return ""

try:
    import psutil  # 可选
except Exception:
    psutil = None

class _GpuPoll(QThread):
    """每秒在后台读一次显卡。界面线程只接收结果。"""

    sampled = pyqtSignal(object)

    def __init__(self, query, parent=None):
        super().__init__(parent)
        self._query = query
        self.watch = False
        self._pdh = None

    def run(self):
        while not self.isInterruptionRequested():
            if self.watch:
                info = None
                try:
                    info = self._query()
                except Exception:
                    info = None
                if info is None:
                    info = self._pdh_sample()
                if not self.isInterruptionRequested():
                    self.sampled.emit(info)
            for _ in range(10):
                if self.isInterruptionRequested():
                    return
                self.msleep(100)

    def _pdh_sample(self):
        if not _IS_WIN:
            return None
        if self._pdh is None:
            try:
                self._pdh = _PdhGpu()
            except Exception:
                self._pdh = False
        if not self._pdh:
            return {"pdh": None}
        try:
            return {"pdh": self._pdh.read()}
        except Exception:
            return {"pdh": None}


class _UsageRing(QProgressBar):
    """复用监控值和无障碍进度信息，圆心显示原始读数。"""
    def __init__(self, caption, color):
        super().__init__()
        self.setAccessibleName(caption)
        self.setFixedSize(62, 62)
        self.setRange(0, 100)
        self.color = QColor(color)
        self.reading = QLabel("--", self)
        self.reading.setGeometry(self.rect())
        self.reading.setAlignment(Qt.AlignCenter)
        self.reading.setStyleSheet("background:transparent;border:none;font:600 14px 'Segoe UI';")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(5, 5, -5, -5)
        track = QColor(self.color)
        track.setAlpha(49 if theme.is_dark else 35)
        painter.setPen(QPen(track, 5))
        painter.drawEllipse(rect)
        if self.value() > 0:
            painter.setPen(QPen(self.color, 5, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(rect, 90 * 16, -round(self.value() * 57.6))


class PageOverview(QWidget):
    # ===== 窗口高度 BUG 防护（与截图/速存/时区汇率页同一套路）=====
    # FlowLayout / wordWrap 会让整页 hasHeightForWidth()=True，Qt 拖窗口时抬高推荐高度。
    # 切断整页 HFW；内部滚动/换行照常。
    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        sh = super().sizeHint()
        if not sh.isValid() or sh.height() <= 0:
            return QSize(0, 0)
        cap = 700
        if int(sh.height()) > cap:
            return QSize(sh.width(), cap)
        return sh

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(PAGE_ROW_GAP)
        self._tabs = QButtonGroup(self)
        strip = QFrame()
        strip.setObjectName("OverviewTabs")
        strip.setStyleSheet("""
            QFrame#OverviewTabs {background:rgba(145,150,165,40);border:none;border-radius:16px;}
            QFrame#OverviewTabs QPushButton {background:transparent;border:none;border-radius:15px;
                padding:0;font-size:13px;font-weight:500;}
            QFrame#OverviewTabs QPushButton:hover {background:rgba(145,160,185,54);}
            QFrame#OverviewTabs QPushButton:checked {background:rgba(145,160,185,105);}
        """)
        buttons = QHBoxLayout(strip)
        buttons.setContentsMargins(2, 2, 2, 2)
        buttons.setSpacing(2)
        for index, (name, icon) in enumerate((
            ("系统状态", "history"), ("工具设置", "options"), ("保存下载", "folder"),
            ("模型组件", "text"),
        )):
            tint = "#2785ed" if icon == "options" else None
            btn = SegmentButton(QIcon(tool_icon(icon, 16, tint=tint)), name)
            btn.setAccessibleName(name)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(30)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self._tabs.addButton(btn, index)
            buttons.addWidget(btn, 1)
        strip.setMaximumWidth(440)
        outer.addWidget(strip)

        scroll = QScrollArea(self)
        scroll.setObjectName("OverviewScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setAttribute(Qt.WA_StyledBackground, True)
        scroll.setStyleSheet(
            "QScrollArea#OverviewScroll{background:transparent;border:none;}"
            "QScrollArea#OverviewScroll > QWidget > QWidget{background:transparent;}"
        )
        try:
            scroll.viewport().setAutoFillBackground(False)
            scroll.viewport().setStyleSheet("background:transparent;")
        except Exception:
            pass
        outer.addWidget(scroll)

        host = _OverviewScrollHost()
        host.setObjectName("OverviewScrollHost")
        host.setMinimumWidth(0)
        host.setAttribute(Qt.WA_StyledBackground, True)
        host.setStyleSheet("#OverviewScrollHost{background:transparent;border:none;}")
        scroll.setWidget(host)

        # 主内容区 ContentRoot 已有约 18px 内边距；这里若再套 12px，
        # 左右会叠出约「两个汉字」宽的空白。总览贴齐主区，只保留卡片之间的间距。
        root = QVBoxLayout(host)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(PAGE_ROW_GAP)
        root.setAlignment(Qt.AlignTop)

        self._scroll = scroll
        self._rows = []
        self._positions = {}
        self._current = 0

        def columns():
            row = _EqualWidthRow(spacing=PAGE_COLUMN_GAP)
            sides = [QWidget(), QWidget()]
            for side in sides:
                layout = QVBoxLayout(side)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(PAGE_ROW_GAP)
                layout.setAlignment(Qt.AlignTop)
            row.set_columns(*sides)
            row.setVisible(False)
            root.addWidget(row, 0, Qt.AlignTop)
            self._rows.append(row)
            return tuple(side.layout() for side in sides)

        self._theme_frames = []          # 卡片外框（背景/边框）
        self._theme_titles = []          # 标题 QLabel
        self._theme_primary_labels = []  # 资源监控·第1列标签（常规字重）
        self._theme_primary_nums = []    # 资源监控·右侧数值
        self._theme_secondary_bold = []    # 环境信息·字段名
        self._theme_secondary_plain = []   # 环境信息·字段值

        self._dashboard = make_card("CardUsage")
        self._theme_frames.append(self._dashboard)
        dashboard = QVBoxLayout(self._dashboard)
        dashboard.setContentsMargins(12, 7, 12, 6)
        dashboard.setSpacing(4)
        self._theme_titles.append(install_card_title(self._dashboard, dashboard, "资源监控"))
        rings = QHBoxLayout()
        dashboard.addLayout(rings)
        rings.setSpacing(4)

        def gauge(title, color):
            column = QVBoxLayout()
            column.setSpacing(2)
            ring = _UsageRing(title, color)
            column.addWidget(ring, 0, Qt.AlignCenter)
            label = QLabel(title)
            label.setAlignment(Qt.AlignCenter)
            self._theme_primary_labels.append(label)
            column.addWidget(label)
            rings.addLayout(column, 1)
            return ring, ring.reading

        self.bar_cpu, self.txt_cpu = gauge("CPU", "#3395ff")
        self.bar_mem, self.txt_mem = gauge("内存", "#ac79f5")
        self.bar_gpu, self.txt_gpu = gauge("GPU", "#27c78a")
        self.bar_vram, self.txt_vram = gauge("显存使用", "#3aa0ff")

        status, guide = columns()
        tools, photos = columns()
        save_paths, downloads = columns()
        models, components = columns()
        self._cols_row = self._rows[1]  # 热键清单异步更新时检查所在列高度

        card_env = make_card("CardEnv")
        card_env.setMinimumWidth(0)
        self._theme_frames.append(card_env)

        _env_box = QVBoxLayout(card_env)
        _env_box.setContentsMargins(CARD_LEFT_GAP, 8, CARD_RIGHT_GAP, 8)
        _env_box.setSpacing(0)
        self._theme_titles.append(install_card_title(card_env, _env_box, "环境信息"))

        for label_text, value_text in self._env_fields():
            row_widget, row_lay = make_grid_row(OVERVIEW_ROW_H, spacing=0)
            row_widget.setMinimumWidth(0)
            row_widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            lab = _ShrinkLabel(label_text)
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lab.setStyleSheet(
                f"background:transparent; color:{content_secondary_color()}; "
                f"font-weight:600; font-size:{OVERVIEW_FONT_PX}px;"
            )
            val = _ShrinkLabel(value_text)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setStyleSheet(
                f"background:transparent; color:{content_secondary_color()}; "
                f"font-size:{OVERVIEW_FONT_PX}px;"
            )
            lab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            lab.setFixedWidth(68)
            row_lay.addWidget(lab)
            row_lay.addWidget(val, 1)
            _env_box.addWidget(row_widget)
            self._theme_secondary_bold.append(lab)
            self._theme_secondary_plain.append(val)

        card_res = make_card("CardRes")
        card_res.setMinimumWidth(0)
        self._theme_frames.append(card_res)

        res_layout = QVBoxLayout(card_res)
        res_layout.setContentsMargins(CARD_LEFT_GAP, 8, CARD_RIGHT_GAP, 8)
        res_layout.setSpacing(0)
        self._theme_titles.append(install_card_title(card_res, res_layout, "显卡状态"))

        def meter_row(label_text: str):
            row_widget, row = make_grid_row(OVERVIEW_ROW_H, spacing=0)
            row_widget.setMinimumWidth(0)
            row_widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

            lab = _ShrinkLabel(label_text)
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lab.setStyleSheet(
                f"background:transparent; color:{content_primary_color()}; "
                f"font-weight:400; font-size:{OVERVIEW_FONT_PX}px;"
            )

            # 进度条：半粗 4px / 浅色未达轨道 / 无外框（内联样式，避免被祖先 QSS 冲掉）
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setProperty("variant", "thin")
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setMinimumWidth(0)

            # 右侧数字：宽度预留防抖动（如 “13W / 320W”）；窄列时允许再收
            num = QLabel("--")
            num.setStyleSheet(
                f"background:transparent; color:{content_primary_color()}; "
                f"font-weight:600; font-size:{OVERVIEW_FONT_PX}px;"
            )
            num.setMinimumWidth(0)
            num.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
            num.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

            # 右区（80%）：进度条 + 数字，起点对齐本区 20%
            # 必须 #id 限定透明，否则 border/background 会级联到进度条
            right = QWidget()
            right.setObjectName("MeterRight")
            right.setMinimumWidth(0)
            right.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            right.setStyleSheet("#MeterRight{background:transparent;}")
            right_l = QHBoxLayout(right)
            right_l.setContentsMargins(0, 0, 0, 0)
            right_l.setSpacing(8)
            right_l.addWidget(bar, 1)
            right_l.addWidget(num, 0)

            lab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            lab.setFixedWidth(68)
            row.addWidget(lab)
            row.addWidget(right, 4)

            res_layout.addWidget(row_widget)
            self._theme_primary_labels.append(lab)
            self._theme_primary_nums.append(num)
            return bar, num

        self._meter_bars = []
        def metric(title, name):
            bar, number = meter_row(title)
            bar.setObjectName(name)
            self._meter_bars.append((bar, _BAR_CHUNK[name]))
            return bar, number

        self.bar_disk, self.txt_disk = metric("系统盘", "BarDisk")
        self.bar_temp, self.txt_temp = metric("温度", "BarTemp")
        self.bar_power, self.txt_power = metric("功耗", "BarPower")

        # 集显利用率读取器（仅 Windows 且无 NVIDIA 时兜底使用）
        self._pdh_gpu = None
        if _IS_WIN:
            try:
                self._pdh_gpu = _PdhGpu()
            except Exception:
                self._pdh_gpu = None

        # 检测显卡名称（监控占位/日志用）
        self._gpu_name = _detect_gpu_name()
        gpu = _ShrinkLabel(self._gpu_name or "未识别显卡")
        gpu.setFixedHeight(OVERVIEW_ROW_H)
        self._theme_secondary_plain.append(gpu)
        res_layout.insertWidget(1, gpu)

        # 屏幕取色：HEX 进剪贴板，卡片保留 RGB。
        self._color_overlay = None
        self._picked_rgb = None
        card_pick = make_card("CardColorPick")
        card_pick.setMinimumWidth(0)
        # 总览在启动时创建，始终负责全局热键。图片处理首次打开时接收取色卡。
        self.color_pick_card = card_pick
        card_pick.setParent(self)
        card_pick.hide()
        pick_box = QVBoxLayout(card_pick)
        pick_box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        pick_box.setSpacing(6)
        pick_title_row = QHBoxLayout()
        pick_title_row.setContentsMargins(0, 0, 0, 0)
        pick_title_row.setSpacing(8)
        pick_title = install_card_title(card_pick, pick_title_row, "屏幕取色", gap=0)
        self._pick_title = pick_title
        icon = QLabel()
        icon.setPixmap(tool_icon("camera", 18))
        icon.setFixedSize(18, 18)
        pick_title_row.insertWidget(0, icon)
        pick_title_row.addStretch(1)
        from ui_main import SideToggleSwitch
        self.sw_color_hotkey = SideToggleSwitch(on_color="#38bdf8", parent=card_pick)
        self.sw_color_hotkey.setChecked(True)
        self.sw_color_hotkey.setToolTip(
            "开：可以用 Ctrl+2 取色\n关：只能点「取色」按钮"
        )
        self.sw_color_hotkey.clicked.connect(self._on_color_hotkey_switch)
        pick_title_row.addWidget(self.sw_color_hotkey, 0, Qt.AlignVCenter)
        self._color_hk_hint = QLabel(_COLOR_HOTKEY_LABEL)
        self._color_hk_hint.setMinimumWidth(0)
        pick_title_row.addWidget(self._color_hk_hint, 0, Qt.AlignVCenter)
        self.btn_color_pick = apply_mini_button(QPushButton("取色"))
        self.btn_color_pick.setMinimumWidth(0)
        mark_action(self.btn_color_pick)
        self.btn_color_pick.clicked.connect(self._toggle_color_pick)
        pick_box.addLayout(pick_title_row)

        def _mk_swatch(oid: str, size: int = 16) -> QFrame:
            sw = QFrame()
            sw.setObjectName(oid)
            sw.setAttribute(Qt.WA_StyledBackground, True)
            sw.setFixedSize(size, size)
            return sw

        self._color_text_labels = []
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(2)
        rgb_pre = QLabel("RGB(")
        self._color_text_labels.append(rgb_pre)
        line.addWidget(rgb_pre, 0, Qt.AlignVCenter)
        self._color_ch_labs = []
        self._color_ch_swatches = []
        for i, ch in enumerate("RGB"):
            if i:
                comma = QLabel(",")
                self._color_text_labels.append(comma)
                line.addWidget(comma, 0, Qt.AlignVCenter)
            lab = QLabel("--")
            lab.setMinimumWidth(0)
            sw = _mk_swatch("ColorPickCh%s" % ch)
            self._color_ch_labs.append(lab)
            self._color_ch_swatches.append(sw)
            self._color_text_labels.append(lab)
            line.addWidget(lab, 0, Qt.AlignVCenter)
            line.addWidget(sw, 0, Qt.AlignVCenter)
        rgb_post = QLabel(")")
        self._color_text_labels.append(rgb_post)
        line.addWidget(rgb_post, 0, Qt.AlignVCenter)
        line.addStretch(1)
        pick_box.addLayout(line)
        # 右侧窄列中让十六进制色值和取色按钮独占一行。
        action = QHBoxLayout()
        action.setSpacing(6)
        self._color_value = QLabel("尚未取色")
        self._color_value.setMinimumWidth(0)
        self._color_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._color_text_labels.append(self._color_value)
        self._color_swatch = _mk_swatch("ColorPickSwatch", 18)
        action.addWidget(self._color_swatch, 0, Qt.AlignVCenter)
        action.addWidget(self._color_value, 0, Qt.AlignVCenter)
        action.addStretch(1)
        action.addWidget(self.btn_color_pick, 0, Qt.AlignVCenter)
        pick_box.addLayout(action)
        theme.changed.connect(self._refresh_picker_theme)
        self._refresh_picker_theme()
        self._color_hotkey_ok = False
        self._color_hotkey_filter = None
        QTimer.singleShot(0, self._bind_color_hotkey)

        from pages.page_about import PageAbout
        settings = self.settings_section = SettingsSection(self)
        about = self.about_section = PageAbout(embedded=True)
        status.addWidget(self._dashboard)
        status.addWidget(card_env)
        status.addWidget(card_res)
        status.addWidget(settings.take_scale_card())
        save_paths.addWidget(settings.take_public_save_card())
        settings.install_into(guide, photos)
        about.install_into(tools, components)

        # 移动原有卡片，保持设置、下载进度和快捷键的信号连接。
        def move(panel, name, target):
            card = panel.findChild(QFrame, name, Qt.FindDirectChildrenOnly)
            target.addWidget(card)

        tools.insertWidget(0, settings.left_panel.findChild(QFrame, "CardMdReader", Qt.FindDirectChildrenOnly))
        move(settings.left_panel, "CardAboutInfo", save_paths)
        downloads.setAlignment(Qt.Alignment())
        move(about.left_panel, "CardAboutAutoDl", downloads)
        move(about.right_panel, "CardAboutModels", models)
        icons = {
            "CardUsage": "history", "CardEnv": "options", "CardRes": "image",
            "CardAboutScale": "preview", "CardAboutInfo": "folder",
            "CardPhotoViewer": "image", "CardMdReader": "text", "CardPublicSave": "folder",
            "CardAboutModels": "options", "CardAboutComponents": "history",
            "CardAboutHotkeys": "keyboard", "CardAboutAutoDl": "preview",
        }
        for name, kind in icons.items():
            card = host.findChild(QFrame, name)
            head = card.findChild(QWidget, "CardTitleHead", Qt.FindDirectChildrenOnly) if card else None
            if head is not None:
                line = head.layout()
                line.setDirection(QHBoxLayout.LeftToRight)
            elif card and name in ("CardAboutInfo", "CardAboutAutoDl", "CardAboutHotkeys"):
                line = card.layout().itemAt(0).layout()
            else:
                continue
            if line is not None:
                line.setSpacing(6)
                glyph = QLabel()
                glyph.setPixmap(tool_icon(kind, 18))
                glyph.setFixedSize(18, 18)
                line.insertWidget(0, glyph)
        self._tabs.buttonClicked[int].connect(self._select_tab)
        self._select_tab(0)

        # 定时刷新（每 1s）。显卡查询在后台线程，避免 nvidia-smi 堵住界面。
        self._gpu_poll = _GpuPoll(self._query_nvidia, self)
        self._gpu_poll.sampled.connect(self._show_gpu)
        self._gpu_poll.start()
        self.timer = QTimer(self); self.timer.timeout.connect(self._tick)
        self.timer.start(1000)  # 每 1 秒刷新一次；首次也等定时器，不挡窗口出现

        # v9.9.2：这几张卡片改用内联样式画外观，不再随全局 QSS 自动换肤，
        # 所以要监听主题切换信号，手动重刷一遍配色（背景/边框/标题/正文）。
        theme.changed.connect(self._apply_theme)
        self._theme_pending = True

    def show_save_downloads(self):
        self._select_tab(2)

    def _select_tab(self, index):
        bar = self._scroll.verticalScrollBar()
        self._positions[self._current] = bar.value()
        self._current = index
        self._tabs.button(index).setChecked(True)
        for i, row in enumerate(self._rows):
            row.setVisible(i == index)
        self.relayout_columns()
        self._scroll.widget().layout().activate()
        # 等滚动区按新分页的高度更新范围，再恢复该页的阅读位置。
        QTimer.singleShot(0, self._restore_position)

    def _restore_position(self):
        self._scroll.verticalScrollBar().setValue(self._positions.get(self._current, 0))


    def shutdown(self):
        """主窗口关窗：停资源监控定时器。"""
        if self.about_section is not None:
            self.about_section.shutdown()
        ov = getattr(self, "_color_overlay", None)
        if ov is not None:
            try:
                ov.cancel()
            except Exception:
                pass
            self._color_overlay = None
        try:
            self._unbind_color_hotkey()
        except Exception:
            log.exception("系统总览关窗解绑取色热键失败")
        t = getattr(self, "timer", None)
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass
        poller = getattr(self, "_gpu_poll", None)
        if poller is not None:
            poller.watch = False
            stop_qthread(poller, timeout_ms=1600, name="overview-gpu")

    def _refresh_picker_theme(self, *_):
        restyle_card_frame(self.color_pick_card)
        restyle_card_title(self._pick_title)
        self._style_color_pick_value()

    def _paint_swatch(self, swatch: QFrame, fill: str, border: str):
        if swatch is None:
            return
        oid = swatch.objectName() or "ColorPickSwatch"
        swatch.setStyleSheet(
            f"QFrame#{oid}{{background:{fill};border:1px solid {border};"
            f"border-radius:3px;}}"
        )

    def _style_color_pick_value(self):
        swatch = getattr(self, "_color_swatch", None)
        lab = getattr(self, "_color_value", None)
        if swatch is None or lab is None:
            return
        rgb = getattr(self, "_picked_rgb", None)
        empty = "#4a5575" if theme.is_dark else "#cbd5e1"
        border = "#000000" if (rgb is not None and theme.is_dark) else (
            "#94a3b8" if rgb is not None else tk("border")
        )
        if rgb is None:
            fill = empty
            ch_fills = (empty, empty, empty)
            ch_text = ("--", "--", "--")
        else:
            r, g, b = rgb
            fill = "rgb(%d,%d,%d)" % rgb
            ch_fills = ("rgb(%d,0,0)" % r, "rgb(0,%d,0)" % g, "rgb(0,0,%d)" % b)
            ch_text = (str(r), str(g), str(b))
        self._paint_swatch(swatch, fill, border)
        for i, ch_sw in enumerate(getattr(self, "_color_ch_swatches", []) or ()):
            self._paint_swatch(ch_sw, ch_fills[i], border)
        for i, ch_lab in enumerate(getattr(self, "_color_ch_labs", []) or ()):
            ch_lab.setText(ch_text[i])
        qss = (
            f"background:transparent; color:{content_secondary_color()}; "
            f"font-size:{OVERVIEW_FONT_PX}px;"
        )
        for item in getattr(self, "_color_text_labels", None) or (lab,):
            item.setStyleSheet(qss)
        hint = getattr(self, "_color_hk_hint", None)
        if hint is not None:
            hot = self._color_hotkey_enabled()
            hint_color = tk("text_mut") if hot else tk("text_faint")
            hint.setStyleSheet(
                f"background:transparent; color:{hint_color}; "
                f"font-size:12px;"
            )

    def _toggle_color_pick(self):
        ov = getattr(self, "_color_overlay", None)
        if ov is not None:
            try:
                ov.cancel()
            except Exception:
                pass
            return
        from utils.color_pick import ColorPickOverlay
        self.btn_color_pick.setText("取消")
        try:
            self._color_overlay = ColorPickOverlay(
                self._on_color_picked, self._on_color_pick_cancel
            )
        except Exception:
            self._on_color_overlay_gone()
            try:
                from utils.cursor_toast import show_cursor_toast
                show_cursor_toast("取色失败", accent="err")
            except Exception:
                pass

    def _on_color_overlay_gone(self):
        self._color_overlay = None
        btn = getattr(self, "btn_color_pick", None)
        if btn is not None:
            btn.setText("取色")

    def _on_color_pick_cancel(self):
        self._on_color_overlay_gone()

    def _on_color_picked(self, r, g, b):
        self._on_color_overlay_gone()
        self._picked_rgb = (int(r), int(g), int(b))
        from utils.color_pick import format_clip_hex, format_hex_hash
        clip = format_clip_hex(*self._picked_rgb)
        shown = format_hex_hash(*self._picked_rgb)
        lab = getattr(self, "_color_value", None)
        if lab is not None:
            lab.setText(shown)
        self._style_color_pick_value()
        try:
            QApplication.clipboard().setText(clip)
        except Exception:
            pass
        try:
            from utils.cursor_toast import show_cursor_toast
            show_cursor_toast(shown, "已复制", accent="ok")
        except Exception:
            pass

    def _color_hotkey_enabled(self) -> bool:
        sw = getattr(self, "sw_color_hotkey", None)
        if sw is None:
            return True
        try:
            return bool(sw.isChecked())
        except Exception:
            return True

    def _on_color_hotkey_switch(self):
        on = self._color_hotkey_enabled()
        self._remember_color_hotkey(on)
        if on:
            self._bind_color_hotkey()
        else:
            self._unbind_color_hotkey()
        self._style_color_pick_value()
        about = getattr(self, "about_section", None)
        refresh = getattr(about, "_refresh_hotkey_card", None) if about is not None else None
        if callable(refresh):
            try:
                refresh()
            except Exception:
                log.exception("刷新取色热键清单失败")

    def _remember_color_hotkey(self, on: bool):
        """写入当前内存里的 user.txt，不另读一份盖掉还没落盘的设置。"""
        mw = None
        sec = getattr(self, "settings_section", None)
        if sec is not None:
            mw = getattr(sec, "_mw", None)
        if mw is None:
            try:
                mw = self.window()
            except Exception:
                mw = None
        prefs = getattr(mw, "_user_prefs", None) if mw is not None else None
        if not isinstance(prefs, dict):
            return
        ui = prefs.get("ui")
        if not isinstance(ui, dict):
            ui = {}
            prefs["ui"] = ui
        ui["color_pick_hotkey"] = bool(on)
        save = getattr(mw, "_schedule_save_user_prefs", None)
        if callable(save):
            save()

    def _load_color_hotkey(self, prefs):
        ui = prefs.get("ui") if isinstance(prefs, dict) else None
        on = True
        if isinstance(ui, dict) and "color_pick_hotkey" in ui:
            on = bool(ui.get("color_pick_hotkey"))
        sw = getattr(self, "sw_color_hotkey", None)
        if sw is not None:
            sw.setChecked(on)
        if on:
            self._bind_color_hotkey()
        else:
            self._unbind_color_hotkey()
        self._style_color_pick_value()

    def _bind_color_hotkey(self):
        """开关开着时注册 Ctrl+2。关着只解开，取色按钮仍可用。"""
        self._unbind_color_hotkey()
        if not self._color_hotkey_enabled():
            return
        if not sys.platform.startswith("win"):
            return
        try:
            ok = bool(ctypes.windll.user32.RegisterHotKey(
                None, int(_COLOR_HOTKEY_ID),
                int(_MOD_CONTROL | _MOD_NOREPEAT), int(_VK_2),
            ))
        except Exception:
            log.exception("注册取色热键失败")
            return
        if not ok:
            log.info("取色热键 Ctrl+2 未挂上，可能被其它程序占用")
            return
        if self._color_hotkey_filter is None:
            self._color_hotkey_filter = _ColorHotkeyFilter(
                self._toggle_color_pick, _COLOR_HOTKEY_ID
            )
            app = QCoreApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self._color_hotkey_filter)
        self._color_hotkey_ok = True

    def _unbind_color_hotkey(self):
        try:
            ctypes.windll.user32.UnregisterHotKey(None, int(_COLOR_HOTKEY_ID))
        except Exception:
            pass
        self._color_hotkey_ok = False

    def hotkey_inventory(self):
        if not self._color_hotkey_enabled():
            st = "off"
        elif getattr(self, "_color_hotkey_ok", False):
            st = "ok"
        else:
            st = "busy"
        return [{
            "group": "系统总览",
            "name": "屏幕取色",
            "key": _COLOR_HOTKEY_LABEL,
            "state": st,
        }]

    def rebind_hotkeys(self):
        self._bind_color_hotkey()
        return [("屏幕取色", _COLOR_HOTKEY_LABEL, bool(getattr(self, "_color_hotkey_ok", False)))]

    def _apply_theme(self, *_args):
        """主题切换（深色/浅色）时，重新刷新本页这几张"内联样式"卡片的配色。"""
        self._theme_pending = not self.isVisible()
        if self._theme_pending:
            return
        for frame in self._theme_frames:
            restyle_card_frame(frame)
        for title_lbl in self._theme_titles:
            restyle_card_title(title_lbl)
        primary = content_primary_color()
        secondary = content_secondary_color()
        for lbl in self._theme_primary_labels:
            lbl.setStyleSheet(
                f"background:transparent; color:{primary}; "
                f"font-weight:400; font-size:{OVERVIEW_FONT_PX}px;"
            )
        for lbl in self._theme_primary_nums:
            lbl.setStyleSheet(
                f"background:transparent; color:{primary}; "
                f"font-weight:600; font-size:{OVERVIEW_FONT_PX}px;"
            )
        for bar, chunk in getattr(self, "_meter_bars", []):
            _apply_meter_bar_style(bar, chunk)
        for lbl in self._theme_secondary_bold:
            lbl.setStyleSheet(
                f"background:transparent; color:{secondary}; "
                f"font-weight:600; font-size:{OVERVIEW_FONT_PX}px;"
            )
        for lbl in self._theme_secondary_plain:
            lbl.setStyleSheet(
                f"background:transparent; color:{secondary}; "
                f"font-size:{OVERVIEW_FONT_PX}px;"
            )
        # 设置卡（界面缩放 / 数据管理；公共保存在左栏）主题重刷
        if getattr(self, "settings_section", None) is not None:
            self.settings_section.restyle_theme()
        about = getattr(self, "about_section", None)
        if about is not None and hasattr(about, "restyle_theme"):
            about.restyle_theme()

    # ---------------- internal ----------------
    def _env_fields(self):
        """返回环境信息的 [(标签, 值), ...] 列表，供逐行固定高度布局使用
        （替代原来的单个富文本 QLabel，从根源上解决与"资源监控"逐行对不齐的问题）。"""
        import psutil
        from pathlib import Path

        node = platform.node() or "Unknown"
        cpu  = _detect_cpu_name() or platform.processor() or platform.uname().processor or "Unknown CPU"
        ram_gb = round(psutil.virtual_memory().total / (1024**3))
        arch = platform.machine() or "x64"
        sys_release = platform.win32_ver()[1] or platform.release()
        sys_version = platform.win32_ver()[2] or platform.version()

        try:
            home = Path.home()
            root_drive = home.drive + "\\" if home.drive else "/"
            du = shutil.disk_usage(root_drive)
            disk_total = round(du.total / (1024**3))
            disk_free  = round(du.free  / (1024**3))
            disk_line = f"{disk_free} GB 可用 / 共 {disk_total} GB"
        except Exception:
            disk_line = "未知"

        py = platform.python_version()

        return [
            ("设备名",     node),
            ("处理器",     cpu),
            ("内存",   f"{ram_gb} GB"),
            ("系统架构",   f"{platform.architecture()[0]} · {arch}"),
            ("系统版本",   f"Windows {sys_release} {sys_version}"),
            ("Python",    py),
            ("磁盘空间",   disk_line),
        ]

    # ---------------- 主窗口对接（设置卡） ----------------
    def set_main_window(self, mw):
        """主窗口注入：设置卡需要读写 _user_prefs / 缩放 / 导出导入。"""
        if getattr(self, "settings_section", None) is not None:
            self.settings_section.set_main_window(mw)
        about = getattr(self, "about_section", None)
        if about is not None and hasattr(about, "set_main_window"):
            about.set_main_window(mw)

    def relayout_columns(self):
        """热键占用等异步内容填入后，按新 sizeHint 重切两列高度。"""
        row = self._rows[self._current]
        if row is None:
            return
        try:
            row.updateGeometry()
            row._place()
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        if getattr(self, "_theme_pending", False):
            self._apply_theme()
        # 仅刷新清单；不在 show 时杀进程/重注册（启动会极慢）
        about = getattr(self, "about_section", None)
        if about is not None and hasattr(about, "_refresh_hotkey_card"):
            QTimer.singleShot(0, about._refresh_hotkey_card)

    def on_enter(self):
        about = getattr(self, "about_section", None)
        if about is not None and hasattr(about, "on_enter"):
            about.on_enter()

    def export_whitelist(self):
        about = getattr(self, "about_section", None)
        if about is not None and hasattr(about, "export_whitelist"):
            return about.export_whitelist()
        return {}

    def has_prefs_loaded(self) -> bool:
        about = getattr(self, "about_section", None)
        if about is not None and hasattr(about, "has_prefs_loaded"):
            return bool(about.has_prefs_loaded())
        return False

    def reload_from_prefs(self):
        """偏好已加载/导入/重置后，刷新设置卡与下半配置区。"""
        about = getattr(self, "about_section", None)
        if about is not None and hasattr(about, "reload_from_prefs"):
            try:
                about.reload_from_prefs()
            except Exception:
                pass
        if getattr(self, "settings_section", None) is None:
            return
        mw = getattr(self.settings_section, "_mw", None)
        prefs = getattr(mw, "_user_prefs", None) if mw is not None else None
        loaded = isinstance(prefs, dict)
        try:
            self.settings_section.reload_from_prefs(prefs if loaded else {})
        except Exception:
            pass
        if not loaded:
            return
        try:
            self._load_color_hotkey(prefs)
        except Exception:
            log.exception("恢复屏幕取色快捷键开关失败")

    def _query_nvidia(self):
        """
        返回：dict 或 None
        keys: util(%)、vram_used(MiB)、vram_total(MiB)、temp(°C)、pwr_draw(W)、pwr_limit(W)
        说明：在 Windows 下调用 nvidia-smi 时，显式隐藏控制台窗口，避免打包 exe 时闪窗。
        """
        try:
            # —— Windows 下隐藏子进程控制台窗口（关键）——————————————
            si = None
            cf = 0
            if sys.platform.startswith("win"):                     # 仅在 Windows 使用
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW      # 使用隐藏窗口
                si.wShowWindow = 0                                  # SW_HIDE
                cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # 避免出现新控制台窗口

            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit",
                "--format=csv,noheader,nounits",
                ],
                stderr=subprocess.DEVNULL,          # 屏蔽错误输出
                universal_newlines=True,            # Python 3.10：文本模式
                timeout=1.2,                        # 略放宽一点，降低偶发超时
                startupinfo=si,                     # ★ 隐藏窗口（Windows）
                creationflags=cf                    # ★ 隐藏窗口（Windows）
            )

            line = out.strip().splitlines()[0]
            util, mu, mt, temp, pwr, lim = [s.strip() for s in line.split(",")]
            return {
                "util": int(float(util)),
                "vram_used": float(mu),
                "vram_total": max(1.0, float(mt)),
                "temp": int(float(temp)),
                "pwr_draw": float(pwr),
                "pwr_limit": max(1.0, float(lim)),
            }
        except Exception:
            return None

    def _tick(self):
        """每 1s 刷新本机 CPU / 内存 / 磁盘。显卡在后台线程采样。"""
        poller = getattr(self, "_gpu_poll", None)
        watching = self.isVisible() and self._current == 0
        if poller is not None:
            poller.watch = watching
        if not watching:
            return
        self._show_host_meters()

    def _show_gpu(self, info):
        """把后台采到的显卡数据显示到资源条上。只在这一页可见时改控件。"""
        if not self.isVisible() or self._current != 0:
            return
        if isinstance(info, dict) and "util" in info:
            # GPU 使用率（0~100）
            util = max(0, min(100, int(info["util"])))
            self.bar_gpu.setValue(util)
            self.txt_gpu.setText(f"{util}%")

            # 显存使用率（由已用/总量计算）
            vram_pct = int(info["vram_used"] / info["vram_total"] * 100)
            self.bar_vram.setValue(vram_pct)
            self.txt_vram.setText(f"{vram_pct}%")

            # 温度（刻度给到 110℃）
            self.bar_temp.setRange(0, 110)
            temp = int(info["temp"])
            self.bar_temp.setValue(temp)
            self.txt_temp.setText(f"{temp}℃")

            # 功耗（按功耗占比画条；右侧显示 “xW / yW”）
            p_pct = int(info["pwr_draw"] / info["pwr_limit"] * 100)
            p_pct = max(0, min(100, p_pct))
            self.bar_power.setValue(p_pct)
            self.txt_power.setText(f"{info['pwr_draw']:.0f}W / {info['pwr_limit']:.0f}W")
        else:
            # 无 NVIDIA 独显（或查询失败）：后台线程已用性能计数器读过集显利用率
            util = info.get("pdh") if isinstance(info, dict) else None
            self.bar_temp.setRange(0, 100)  # 复位刻度（NVIDIA 分支曾改成 110）
            if util is not None:
                self.bar_gpu.setValue(util)
                self.txt_gpu.setText(f"{util}%")
            else:
                self.bar_gpu.setValue(0)
                self.txt_gpu.setText("N/A")
            # 显存 / 温度 / 功耗：集显一般无法读取，用 N/A 明确占位（而非空白）
            for bar, lab in (
                (self.bar_vram, self.txt_vram),
                (self.bar_temp, self.txt_temp),
                (self.bar_power, self.txt_power),
            ):
                bar.setValue(0)
                lab.setText("N/A")

    def _show_host_meters(self):
        """CPU / 内存 / 磁盘。这三项实测都在 1 毫秒内，留在界面线程。"""
        if psutil:
            try:
                # CPU：瞬时百分比（非阻塞）
                cpu = int(psutil.cpu_percent(interval=0))
                self.bar_cpu.setValue(cpu)
                self.txt_cpu.setText(f"{cpu}%")

                # 内存：百分比
                mem = int(psutil.virtual_memory().percent)
                self.bar_mem.setValue(mem)
                self.txt_mem.setText(f"{mem}%")

                # 磁盘：系统盘百分比（Windows 取用户主目录所在盘；其它平台取“/”）
                from pathlib import Path
                home = Path.home()
                root_drive = home.drive + "\\" if getattr(home, "drive", "") else "/"
                du = psutil.disk_usage(root_drive)
                disk_pct = int(du.percent)
                self.bar_disk.setToolTip(f"已用 {du.used / 1024**3:.1f} GB / 共 {du.total / 1024**3:.1f} GB")
                self.bar_disk.setValue(disk_pct)
                self.txt_disk.setText(f"{disk_pct}%")
            except Exception:
                # 即使 psutil 异常，也不中断 UI
                pass
        else:
            # 未安装 psutil：显示占位
            self.txt_cpu.setText("--")
            self.txt_mem.setText("--")
            self.txt_disk.setText("--")
