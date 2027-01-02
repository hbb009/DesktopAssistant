# pages/page_video.py
# 视频下载这一页直接显示原来的「其它视频」控件，不再套四个子页签。
# 九条流程都从这一页进入：即梦、LibTV、XVideos、Pornhub、MissAV、x.com 在本页解析；
# 抖音、B站、YouTube 仍用各自的页面对象，藏在这一页后面跑。汽水音乐在「音频下载」。

import os
import re

from PyQt5.QtCore import Qt, QTimer, QRectF, QSize, QPointF, pyqtSignal
from PyQt5.QtGui import (
    QIcon, QPixmap, QPainter, QColor, QPen, QBrush, QPainterPath, QLinearGradient,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QFileDialog,
    QDialog, QPlainTextEdit, QApplication, QHBoxLayout, QPushButton,
)

from styles.style_all import (
    ThemedTabPage,
    theme,
    fmt,
    tk,
    TAB_QSS,
    VIDEO_TAB_QSS,
    apply_transparent_surface,
    attach_ok_auto_close,
    message_box_info,
)
from pages.page_douyin import PageDouyin
from pages.page_other_video import PageOtherVideo
from utils.logger import get_logger
from utils.qt_safe import prune_deleted
from utils.cursor_toast import (
    show_cursor_toast,
    show_batch_progress_toast,
    stop_batch_progress_toast,
    set_batch_progress_note,
    batch_platform_label,
    sanitize_batch_record_name,
)

log = get_logger(__name__)

# 其它视频子页能下的平台。分发、清进度、写状态都走这一组。
_BATCH_OTHER_KEYS = ("jimeng", "liblib", "xvideos", "pornhub", "missav", "xcom")
# 一条没有任何进度就跳过。和下载看门狗一样，只看静默，不看总时长。
_BATCH_STALL_MS = 180_000


class _BatchReport(QDialog):
    """与主窗口共用玻璃背景，报告明细可选择、复制。"""
    def __init__(self, parent, summary, detail, ok, err):
        from styles.glass_window import DragBar
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("批量下载报告")
        self.setObjectName("BatchReport")
        self.light = not theme.is_dark
        self.blur = False
        screen = parent.screen() if parent is not None else QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.resize(min(590, int(area.width() * .85)), min(430, int(area.height() * .78)))
        ink = "#20242b" if self.light else "#f2f4f8"
        muted = "#515966" if self.light else "#bdc4cf"
        surface = "rgba(255,255,255,175)" if self.light else "rgba(0,0,0,50)"
        self.setStyleSheet(f"""
            QDialog#BatchReport, DragBar, QLabel {{background:transparent; border:none;}}
            QLabel {{color:{ink};font-size:14px;}}
            QLabel#ReportTitle {{font-size:15px;font-weight:600;}}
            QLabel#ReportSummary {{color:{muted};font-size:13px;}}
            QPlainTextEdit {{color:{ink};background:{surface};border-radius:12px;
                border:1px solid rgba(132,142,158,65);padding:8px;font-size:13px;}}
            QPushButton {{border:none;padding:0;margin:0;}}
            QPushButton#ReportOK {{color:white;background:#1478ec;border-radius:15px;font-size:13px;}}
            QPushButton#ReportOK:hover {{background:#328afa;}}
            QPushButton#ReportOK:pressed {{background:#115ec1;}}
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 17)
        root.setSpacing(12)
        header = DragBar(self)
        bar = QHBoxLayout(header)
        bar.setContentsMargins(0, 4, 0, 4)
        bar.setSpacing(8)
        for label, color, action in (
            ("关闭", "#ff5f57", self.reject),
            ("最小化", "#ffbd2e", self.showMinimized),
            ("最大化或还原", "#28c840", lambda: self.showNormal() if self.isMaximized() else self.showMaximized()),
        ):
            btn = QPushButton()
            btn.setAccessibleName(label)
            btn.setAutoDefault(False)
            btn.setFixedSize(13, 13)
            btn.setStyleSheet(f"QPushButton{{background:{color};border-radius:6px;}}")
            btn.clicked.connect(action)
            bar.addWidget(btn)
        title = QLabel(self.windowTitle())
        title.setObjectName("ReportTitle")
        title.setAlignment(Qt.AlignCenter)
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        bar.addWidget(title, 1)
        bar.addSpacing(53)
        root.addWidget(header)
        head = QLabel(summary)
        head.setTextFormat(Qt.PlainText)
        head.setObjectName("ReportSummary")
        head.setWordWrap(True)
        head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(head)
        mid = QPlainTextEdit()
        mid.setReadOnly(True)
        mid.setPlainText(detail or "暂无链接明细")
        root.addWidget(mid, 1)
        footer = QHBoxLayout()
        state = QLabel("全部完成" if not err else ("部分下载失败" if ok else "存在失败记录"))
        state_color = ("#994400" if err else "#137a42") if self.light else tk("warn" if err else "ok")
        state.setStyleSheet(f"color:{state_color};font-size:13px;font-weight:600;")
        footer.addWidget(state, 1)
        button = QPushButton("完成")
        button.setObjectName("ReportOK")
        button.setFixedSize(112, 30)
        button.setDefault(True)
        button.clicked.connect(self.accept)
        footer.addWidget(button)
        root.addLayout(footer)
        attach_ok_auto_close(self, button, 10)

    def showEvent(self, event):
        super().showEvent(event)
        if QApplication.platformName() == "windows":
            from styles.glass_window import _apply_backdrop
            self.blur = _apply_backdrop(int(self.winId()))
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        tint = QColor("#edf2f8" if self.light else "#20252c")
        tint.setAlpha(215 if self.blur else 255)
        painter.setPen(QPen(QColor(128, 137, 152, 100)))
        painter.setBrush(tint)
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 16, 16)


def _show_batch_done_dialog(parent, summary: str, detail: str, ok: int, err: int):
    dialog = _BatchReport(parent, summary, detail, ok, err)
    try:
        dialog.exec_()
    finally:
        dialog.deleteLater()


def _apply_tab_page_bg(widget, object_name: str, extra_qss: str = ""):
    """子页透出下载助手背景。"""
    widget.setObjectName(object_name)
    widget.setAttribute(Qt.WA_StyledBackground, True)
    widget.setAutoFillBackground(False)
    bg = "transparent"
    widget.setStyleSheet(
        f"#{object_name}{{background:{bg};border:none;}}\n{extra_qss or ''}"
    )


def _paint_douyin_icon(size: int = 22, selected: bool = True, dark: bool = True) -> QIcon:
    """抖音风格徽章：深色圆角底 + 双色音符（青/玫红叠影），未选中时整体降饱和。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    s = float(size)
    m = s * 0.06
    body = QRectF(m, m, s - 2 * m, s - 2 * m)

    if selected:
        # 近黑底 + 微青边，偏品牌质感
        base = QColor("#121212") if dark else QColor("#1a1a1a")
        rim = QColor("#25F4EE")
        rim.setAlpha(200)
        note_a = QColor("#25F4EE")
        note_b = QColor("#FE2C55")
    else:
        # 未选中：灰化、半透明
        base = QColor("#3a3f4a") if dark else QColor("#c5ccd6")
        base.setAlpha(120 if dark else 140)
        rim = QColor("#6b7280")
        rim.setAlpha(90)
        note_a = QColor("#9ca3af")
        note_a.setAlpha(150)
        note_b = QColor("#9ca3af")
        note_b.setAlpha(100)

    p.setPen(QPen(rim, max(1.0, s * 0.06)))
    p.setBrush(QBrush(base))
    p.drawRoundedRect(body, s * 0.22, s * 0.22)

    # 双音符：玫红轻偏，青色主影（抖音经典叠色）
    def _note(ox: float, oy: float, col: QColor, scale: float = 1.0):
        p.save()
        p.translate(ox, oy)
        p.scale(scale, scale)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(col))
        # 符头
        p.drawEllipse(QRectF(s * 0.22, s * 0.48, s * 0.28, s * 0.22))
        # 符杆
        p.drawRoundedRect(QRectF(s * 0.44, s * 0.22, s * 0.07, s * 0.40), 1.5, 1.5)
        # 符旗
        flag = QPainterPath()
        flag.moveTo(s * 0.51, s * 0.22)
        flag.cubicTo(s * 0.72, s * 0.18, s * 0.78, s * 0.38, s * 0.58, s * 0.42)
        flag.lineTo(s * 0.51, s * 0.42)
        flag.closeSubpath()
        p.drawPath(flag)
        p.restore()

    _note(s * 0.04, s * 0.02, note_b, 0.92)
    _note(0.0, 0.0, note_a, 1.0)

    # 选中时顶部细高光
    if selected:
        hi = QLinearGradient(0, m, 0, m + s * 0.35)
        hi.setColorAt(0, QColor(255, 255, 255, 40 if dark else 55))
        hi.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(hi))
        p.drawRoundedRect(QRectF(m + 1, m + 1, s - 2 * m - 2, s * 0.38), s * 0.18, s * 0.18)

    p.end()
    return QIcon(pm)


def _paint_bilibili_icon(size: int = 22, selected: bool = True, dark: bool = True) -> QIcon:
    """B站风格徽章：粉蓝圆角底 + 电视壳（天线 + 屏），未选中时降饱和。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    s = float(size)
    m = s * 0.08
    body = QRectF(m, m, s - 2 * m, s - 2 * m)

    if selected:
        # B站经典粉 #FB7299
        grad = QLinearGradient(body.topLeft(), body.bottomLeft())
        grad.setColorAt(0, QColor("#FF8FB3"))
        grad.setColorAt(1, QColor("#F25D8E"))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(body, s * 0.22, s * 0.22)
        ink = QColor("#FFFFFF")
        screen = QColor(255, 255, 255, 45)
    else:
        base = QColor("#6b7280") if dark else QColor("#b0b8c4")
        base.setAlpha(130 if dark else 150)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(base))
        p.drawRoundedRect(body, s * 0.22, s * 0.22)
        ink = QColor("#e5e7eb") if dark else QColor("#f8fafc")
        ink.setAlpha(170)
        screen = QColor(255, 255, 255, 28 if dark else 40)

    # 电视天线（两根斜线）
    pen = QPen(ink, max(1.4, s * 0.07))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    cx = body.center().x()
    top = body.top() + s * 0.14
    p.drawLine(QPointF(cx - s * 0.12, top + s * 0.10), QPointF(cx - s * 0.02, top))
    p.drawLine(QPointF(cx + s * 0.12, top + s * 0.10), QPointF(cx + s * 0.02, top))

    # 电视外框
    tv = QRectF(body.left() + s * 0.14, body.top() + s * 0.28,
                body.width() - s * 0.28, body.height() - s * 0.40)
    p.setPen(QPen(ink, max(1.2, s * 0.06)))
    p.setBrush(QBrush(screen))
    p.drawRoundedRect(tv, s * 0.08, s * 0.08)

    # 屏内笑眼两点（小圆）
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(ink))
    eye_y = tv.center().y() - s * 0.02
    er = s * 0.045
    p.drawEllipse(QPointF(tv.center().x() - s * 0.08, eye_y), er, er)
    p.drawEllipse(QPointF(tv.center().x() + s * 0.08, eye_y), er, er)
    # 小嘴弧
    mouth = QPainterPath()
    mx, my = tv.center().x(), tv.center().y() + s * 0.06
    mouth.moveTo(mx - s * 0.07, my)
    mouth.quadTo(mx, my + s * 0.06, mx + s * 0.07, my)
    p.setPen(QPen(ink, max(1.1, s * 0.055)))
    p.setBrush(Qt.NoBrush)
    p.drawPath(mouth)

    p.end()
    return QIcon(pm)


def _paint_youtube_icon(size: int = 22, selected: bool = True, dark: bool = True) -> QIcon:
    """YouTube 风格徽章：圆角播放胶囊 + 三角，未选中时降饱和。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    s = float(size)
    m = s * 0.08
    body = QRectF(m, m + s * 0.08, s - 2 * m, s - 2 * m - s * 0.16)

    if selected:
        # 轻微纵向渐变，更「厚」
        grad = QLinearGradient(body.topLeft(), body.bottomLeft())
        grad.setColorAt(0, QColor("#FF2A2A"))
        grad.setColorAt(1, QColor("#CC0000"))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(body, body.height() * 0.28, body.height() * 0.28)
        # 内边高光
        p.setPen(QPen(QColor(255, 255, 255, 35), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(body.adjusted(0.5, 0.5, -0.5, -0.5), body.height() * 0.28, body.height() * 0.28)
        tri = QColor("#FFFFFF")
    else:
        base = QColor("#6b7280") if dark else QColor("#b0b8c4")
        base.setAlpha(130 if dark else 150)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(base))
        p.drawRoundedRect(body, body.height() * 0.28, body.height() * 0.28)
        tri = QColor("#e5e7eb") if dark else QColor("#f8fafc")
        tri.setAlpha(160)

    # 播放三角（略居中偏右一点更像品牌标）
    cx, cy = body.center().x() + s * 0.02, body.center().y()
    tw, th = s * 0.18, s * 0.22
    path = QPainterPath()
    path.moveTo(cx - tw * 0.45, cy - th * 0.55)
    path.lineTo(cx - tw * 0.45, cy + th * 0.55)
    path.lineTo(cx + tw * 0.65, cy)
    path.closeSubpath()
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(tri))
    p.drawPath(path)

    p.end()
    return QIcon(pm)



def _paint_jimeng_icon(size: int = 22, selected: bool = True, dark: bool = True) -> QIcon:
    """即梦徽章：青绿圆角底 +「即」字，未选中时降饱和。"""
    from PyQt5.QtGui import QFont
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    s = float(size)
    m = s * 0.06
    body = QRectF(m, m, s - 2 * m, s - 2 * m)
    if selected:
        base = QColor("#0d9488") if dark else QColor("#14b8a6")
        rim = QColor("#5eead4"); rim.setAlpha(220)
        fg = QColor("#ecfdf5")
    else:
        base = QColor("#3a3f4a") if dark else QColor("#c5ccd6")
        base.setAlpha(120 if dark else 140)
        rim = QColor("#6b7280"); rim.setAlpha(90)
        fg = QColor("#9ca3af"); fg.setAlpha(180)
    p.setPen(QPen(rim, max(1.0, s * 0.06)))
    p.setBrush(QBrush(base))
    p.drawRoundedRect(body, s * 0.22, s * 0.22)
    font = QFont(); font.setFamily("Microsoft YaHei UI"); font.setBold(True)
    font.setPixelSize(max(9, int(s * 0.52)))
    p.setFont(font); p.setPen(QPen(fg))
    p.drawText(body, int(Qt.AlignCenter), "即")
    if selected:
        hi = QLinearGradient(0, m, 0, m + s * 0.35)
        hi.setColorAt(0, QColor(255, 255, 255, 45 if dark else 60))
        hi.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen); p.setBrush(QBrush(hi))
        p.drawRoundedRect(QRectF(m + 1, m + 1, s - 2 * m - 2, s * 0.38), s * 0.18, s * 0.18)
    p.end()
    return QIcon(pm)



def _paint_liblib_icon(size: int = 22, selected: bool = True, dark: bool = True) -> QIcon:
    """LibTV 徽章：靛蓝圆角底 +「L」字，未选中时降饱和。"""
    from PyQt5.QtGui import QFont
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    s = float(size)
    m = s * 0.06
    body = QRectF(m, m, s - 2 * m, s - 2 * m)
    if selected:
        base = QColor("#4f46e5") if dark else QColor("#6366f1")
        rim = QColor("#a5b4fc"); rim.setAlpha(220)
        fg = QColor("#eef2ff")
    else:
        base = QColor("#3a3f4a") if dark else QColor("#c5ccd6")
        base.setAlpha(120 if dark else 140)
        rim = QColor("#6b7280"); rim.setAlpha(90)
        fg = QColor("#9ca3af"); fg.setAlpha(180)
    p.setPen(QPen(rim, max(1.0, s * 0.06)))
    p.setBrush(QBrush(base))
    p.drawRoundedRect(body, s * 0.22, s * 0.22)
    font = QFont(); font.setFamily("Microsoft YaHei UI"); font.setBold(True)
    font.setPixelSize(max(9, int(s * 0.52)))
    p.setFont(font); p.setPen(QPen(fg))
    p.drawText(body, int(Qt.AlignCenter), "L")
    if selected:
        hi = QLinearGradient(0, m, 0, m + s * 0.35)
        hi.setColorAt(0, QColor(255, 255, 255, 45 if dark else 60))
        hi.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen); p.setBrush(QBrush(hi))
        p.drawRoundedRect(QRectF(m + 1, m + 1, s - 2 * m - 2, s * 0.38), s * 0.18, s * 0.18)
    p.end()
    return QIcon(pm)


class PageVideo(ThemedTabPage):
    """视频下载：界面是原来的其它视频。九条流程都从这一页进入。"""

    # 侧栏「视频下载」底边进度线（汇总各平台）
    nav_progress = pyqtSignal(bool, int, str)
    platform_ready = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        apply_transparent_surface(self, "PageVideo")
        self.setStyleSheet(
            fmt(TAB_QSS + VIDEO_TAB_QSS)
            + "\n#PageVideo{background:transparent;border:none;}"
        )
        # 各子页最近一次进度；任一活跃则侧栏显示，都闲时隐藏
        self._nav_sources = {
            "douyin": (False, 0, ""),
            "bilibili": (False, 0, ""),
            "youtube": (False, 0, ""),
            "jimeng": (False, 0, ""),
            "liblib": (False, 0, ""),
            "qishui": (False, 0, ""),
            "xvideos": (False, 0, ""),
            "pornhub": (False, 0, ""),
            "missav": (False, 0, ""),
            "xcom": (False, 0, ""),
            "other": (False, 0, ""),
        }

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        # 内层页签已去掉。self.tabs 留空，避免还有人把它当成页签容器。
        self.tabs = None

        # ── 自动下载（记录列表 · 跨平台混链共用；速存/图集批处理统一走此引擎）──
        self._batch_urls = []
        self._batch_index = 0
        self._batch_mode = False
        self._batch_file_path = ""
        self._batch_ok = 0
        self._batch_err = 0
        self._batch_skip = 0          # 已下载过（记录命中）
        self._batch_active = False
        self._batch_stop_requested = False  # F6：当前条完成后中止
        self._batch_current_platform = ""
        self._batch_current_url = ""   # 当前正在下载的 URL（精准删行用）
        self._batch_ok_urls = []       # 新下成功的链接
        self._batch_err_urls = []      # 失败 / 无法识别
        self._batch_skip_urls = []     # 已下载过
        self._batch_mixed = False      # 文件内 ≥2 类平台
        self._batch_n_platforms = 0
        self._batch_platform_counts = {}  # key → 条数
        self._batch_item_gen = 0       # 本条世代号，防迟到信号误结算
        self._batch_timer = QTimer(self)
        self._batch_timer.setSingleShot(True)
        self._batch_timer.timeout.connect(self._batch_check_next)
        self._batch_stall_timer = QTimer(self)
        self._batch_stall_timer.setSingleShot(True)
        self._batch_stall_timer.timeout.connect(self._batch_on_stall)
        self._batch_flushed = False
        self._batch_busy_waits = 0

        self.page_douyin = PageDouyin()
        self.page_bilibili = None
        self.page_youtube = None
        self._video_prefs = {}
        self.page_other = PageOtherVideo()
        # 兼容旧引用：即梦 / LibTV / 汽水都走这一页
        self.page_jimeng = self.page_other
        self.page_liblib = self.page_other
        self.page_douyin.setParent(self)
        self.page_douyin.hide()
        _apply_tab_page_bg(self.page_douyin, "TabDouyin")
        _apply_tab_page_bg(self.page_other, "TabOtherVideo")
        root.addWidget(self.page_other, 1)

        # 预下载条数仍按这四个键收下。页签没了，数字只记着，不画出来。
        self._pre_dl_tab_specs = (
            ("douyin", "douyin"),
            ("bilibili", "bilibili.com"),
            ("youtube", "YouTube"),
            ("other", "其它视频"),
        )
        self._pre_dl_counts = {k: 0 for k, _ in self._pre_dl_tab_specs}
        self._pre_dl_badge_host = None
        self._engine_key = "other"
        self._attach_visible_mirror(self.page_douyin, "douyin")
        self._rewire_media_actions()
        btn_cancel = getattr(self.page_other, "btn_cancel", None)
        if btn_cancel is not None:
            btn_cancel.clicked.connect(self._cancel_visible_engine)

        # 子页解析/下载进度 → 统一侧栏线（隐藏的抖音/B站/YouTube 也走这里）
        try:
            self.page_douyin.nav_progress.connect(
                lambda a, p, c: self._on_child_nav_progress("douyin", a, p, c)
            )
            self.page_other.nav_progress.connect(self._on_other_nav_progress)
        except Exception:
            log.exception("连接视频子页侧栏进度线失败")


    def platform_page(self, platform, *, create=False):
        key = platform if platform in ("douyin", "bilibili", "youtube") else "other"
        attribute = "page_" + key
        page = getattr(self, attribute, None)
        if page is not None or not create or key == "douyin":
            return page
        if key == "bilibili":
            from pages.page_bilibili import PageBilibili
            page = PageBilibili()
            _apply_tab_page_bg(page, "TabBilibili")
        elif key == "youtube":
            from pages.page_youtube import PageYoutube
            page = PageYoutube()
            _apply_tab_page_bg(page, "TabYoutube")
        else:
            return page
        page.setParent(self)
        page.hide()
        try:
            page.apply_settings(self._video_prefs.get(key) or {})
        except Exception:
            page.deleteLater()
            raise
        page.nav_progress.connect(
            lambda active, pct, color, k=key: self._on_child_nav_progress(k, active, pct, color)
        )
        self._attach_visible_mirror(page, key)
        setattr(self, attribute, page)
        self.platform_ready.emit(page)
        return page

    def _visible_platform_page(self):
        """用户看得到的只有这一页，批处理日志写到这里。"""
        return getattr(self, "page_other", None)

    def _attach_visible_mirror(self, page, key: str):
        """隐藏页的日志和状态抄到当前这一页，解析和下载仍在原来的页面对象里跑。"""
        if page is None or page is getattr(self, "page_other", None):
            return
        if getattr(page, "_visible_mirror_on", False):
            return
        page._visible_mirror_on = True
        orig_log = page._log
        orig_status = page._set_status

        def _log(msg, level="info", _orig=orig_log):
            try:
                _orig(msg, level)
            except Exception:
                pass
            vis = getattr(self, "page_other", None)
            if vis is None:
                return
            try:
                vis._log(msg, level)
            except Exception:
                pass

        def _set_status(text, color=None, _orig=orig_status, _key=key):
            try:
                _orig(text, color)
            except Exception:
                pass
            if getattr(self, "_engine_key", "") != _key:
                return
            vis = getattr(self, "page_other", None)
            if vis is None:
                return
            try:
                vis._set_status(text, color)
            except Exception:
                pass

        page._log = _log
        page._set_status = _set_status
        self._attach_visible_media(page, key)
        self._bind_visible_flow(page, key)

    def _bind_visible_flow(self, page, key: str):
        """粘贴、批处理、预下载，只要这条流程开跑，上半部分就跟着它。

        预下载是直接调用隐藏页的 _start_flow，不会先走 handoff。
        不在这里抢先挂上的话，运行日志会动，地址、状态、进度线和媒体卡仍留在隐藏页。
        """
        if page is None or page is getattr(self, "page_other", None):
            return
        if getattr(page, "_visible_flow_bound", False):
            return
        page._visible_flow_bound = True
        orig = page._start_flow

        def _start_flow(use_clipboard=True, _orig=orig, _key=key, _page=page):
            try:
                self._use_engine(_key)
            except Exception:
                log.exception("挂接视频页上半部分失败")
            try:
                return _orig(use_clipboard)
            finally:
                # 开跑过程中若已经改去别的平台，不要把地址写回去盖掉
                if getattr(self, "_engine_key", "") == _key:
                    self._mirror_engine_url(_page)

        page._start_flow = _start_flow

    def _mirror_engine_url(self, page):
        vis = getattr(self, "page_other", None)
        if page is None or vis is None or page is vis:
            return
        try:
            box = getattr(page, "url_edit", None)
            text = (box.text() or "").strip() if box is not None else ""
            if text and hasattr(vis, "url_edit"):
                vis.url_edit.setText(text)
        except Exception:
            pass

    def _attach_visible_media(self, page, key: str):
        """隐藏页去改「全选 / 选中下载 / 取消」时，同步到当前这一页的按钮。"""
        if page is None or page is getattr(self, "page_other", None):
            return
        if getattr(page, "_visible_media_on", False):
            return
        page._visible_media_on = True
        vis = getattr(self, "page_other", None)
        if vis is None:
            return
        for attr in ("btn_all", "btn_none", "btn_dl_sel", "btn_cancel"):
            src = getattr(page, attr, None)
            dst = getattr(vis, attr, None)
            if src is None or dst is None:
                continue
            orig = src.setEnabled

            def _set(on, _orig=orig, _dst=dst, _key=key):
                _orig(bool(on))
                if getattr(self, "_engine_key", "") != _key:
                    return
                try:
                    _dst.setEnabled(bool(on))
                except Exception:
                    pass

            src.setEnabled = _set

    def _page_for_engine(self, key: str):
        if key == "douyin":
            return getattr(self, "page_douyin", None)
        if key == "bilibili":
            return getattr(self, "page_bilibili", None)
        if key == "youtube":
            return getattr(self, "page_youtube", None)
        return getattr(self, "page_other", None)

    def _prune_engine_cards(self):
        """卡片布局跨页借用，清掉各平台页里已被别处 deleteLater 的引用。"""
        for attr in ("page_douyin", "page_bilibili", "page_youtube", "page_other"):
            page = getattr(self, attr, None)
            if page is None:
                continue
            for name in ("_cards", "_quality_cards"):
                seq = getattr(page, name, None)
                if isinstance(seq, list):
                    prune_deleted(seq)

    def _use_engine(self, key: str):
        """当前这条流程的媒体卡片画到可见的「媒体内容」里。"""
        key = key or "other"
        self._prune_engine_cards()
        prev = getattr(self, "_engine_key", "") or "other"
        if prev != key:
            self._release_visible_media(self._page_for_engine(prev))
        self._engine_key = key
        if key in ("douyin", "bilibili", "youtube"):
            page = self._page_for_engine(key)
            self._borrow_visible_media(page)
            self._sync_media_buttons(page)

    def _borrow_visible_media(self, page):
        vis = getattr(self, "page_other", None)
        if page is None or vis is None or page is vis:
            return
        lay = getattr(vis, "_card_layout", None)
        if lay is None:
            return
        if not hasattr(page, "_own_card_layout"):
            page._own_card_layout = page._card_layout
        page._card_layout = lay

    def _release_visible_media(self, page):
        if page is None or page is getattr(self, "page_other", None):
            return
        own = getattr(page, "_own_card_layout", None)
        if own is not None:
            page._card_layout = own

    def _sync_media_buttons(self, page):
        vis = getattr(self, "page_other", None)
        if page is None or vis is None or page is vis:
            return
        if getattr(self, "_engine_key", "") not in ("douyin", "bilibili", "youtube"):
            return
        for attr in ("btn_all", "btn_none", "btn_dl_sel", "btn_cancel"):
            src = getattr(page, attr, None)
            dst = getattr(vis, attr, None)
            if src is None or dst is None:
                continue
            try:
                dst.setEnabled(src.isEnabled())
            except Exception:
                pass

    def _rewire_media_actions(self):
        """这一页上的全选、选中下载、打开目录，交给正在跑的那条流程。"""
        vis = getattr(self, "page_other", None)
        if vis is None:
            return
        for attr, name in (
            ("btn_all", "_select_all"),
            ("btn_none", "_deselect_all"),
            ("btn_dl_sel", "_download_selected"),
            ("btn_open_dir", "_open_save_dir"),
        ):
            btn = getattr(vis, attr, None)
            if btn is None:
                continue
            try:
                btn.clicked.disconnect()
            except Exception:
                pass
            btn.clicked.connect(lambda _=False, n=name: self._media_action(n))

    def _media_action(self, name: str):
        page = self._page_for_engine(getattr(self, "_engine_key", "") or "other")
        if page is None:
            page = getattr(self, "page_other", None)
        fn = getattr(page, name, None) if page is not None else None
        if not callable(fn):
            return
        try:
            fn()
        except Exception:
            log.exception("媒体内容操作失败 action=%s", name)

    def _cancel_visible_engine(self, *_):
        """这一页的取消按钮，停掉正在跑的抖音 / B站 / YouTube。"""
        key = getattr(self, "_engine_key", "") or ""
        named = {
            "douyin": getattr(self, "page_douyin", None),
            "bilibili": getattr(self, "page_bilibili", None),
            "youtube": getattr(self, "page_youtube", None),
        }
        pages = []
        primary = named.get(key)
        if primary is not None:
            pages.append(primary)
        for page in named.values():
            if page is None or page in pages:
                continue
            if self._hidden_download_active(page):
                pages.append(page)
        for page in pages:
            flag = getattr(page, "_cancel_flag", None)
            if isinstance(flag, list) and flag:
                flag[0] = True
            # 预下载的关闭接在隐藏页的取消按钮上，这里补一次
            btn = getattr(page, "btn_cancel", None)
            if btn is None:
                continue
            try:
                btn.clicked.emit(False)
            except Exception:
                pass

    @staticmethod
    def _hidden_download_active(page) -> bool:
        worker = getattr(page, "_dl_worker", None)
        try:
            if worker is not None and worker.isRunning():
                return True
        except Exception:
            pass
        btn = getattr(page, "btn_cancel", None)
        try:
            return bool(btn is not None and btn.isEnabled())
        except Exception:
            return False

    def _mirror_engine_line(self, source: str, active: bool, pct: int, color: str):
        """抖音 / B站 / YouTube 的细进度线画在当前可见的输入框下面。"""
        if source not in ("douyin", "bilibili", "youtube"):
            return
        if getattr(self, "_engine_key", "") != source:
            return
        vis = getattr(self, "page_other", None)
        if vis is None:
            return
        line = getattr(vis, "_dl_progress_line", None)
        btn = getattr(vis, "btn_cancel", None)
        if not active:
            if line is not None:
                try:
                    line.hide_line()
                except Exception:
                    pass
            if btn is not None:
                try:
                    btn.setEnabled(False)
                except Exception:
                    pass
            return
        if btn is not None:
            try:
                btn.setEnabled(True)
            except Exception:
                pass
        if line is None:
            return
        try:
            if int(pct) < 0:
                line.set_busy(True)
            else:
                line.set_progress(int(pct), color or "")
        except Exception:
            pass

    def _arm_engine(self, key: str, page, link_text: str, auto_start: bool):
        if page is None:
            return
        if key in ("douyin", "bilibili", "youtube"):
            self._attach_visible_mirror(page, key)
        self._use_engine(key)
        text = (link_text or "").strip()
        if text and hasattr(page, "url_edit"):
            page.url_edit.setText(text)
        vis = getattr(self, "page_other", None)
        if vis is not None and page is not vis and text and hasattr(vis, "url_edit"):
            try:
                vis.url_edit.setText(text)
            except Exception:
                pass
        if auto_start and text and hasattr(page, "_start_flow"):
            QTimer.singleShot(0, lambda p=page: p._start_flow(False))

    def _on_other_nav_progress(self, active: bool, pct: int, color: str):
        plat = (getattr(self.page_other, "_current_platform", None) or "other").strip()
        if plat not in self._nav_sources:
            plat = "other"
        self._on_child_nav_progress(plat, active, pct, color)

    def _record_batch_error(self, url):
        from utils.pre_download import report_download_failure
        self._batch_err += 1
        if url:
            self._batch_err_urls.append(url)
            cancelled = getattr(self, "_cancelled_batch_gen", None) == self._batch_item_gen
            if not cancelled and not self._batch_stop_requested and (
                self._batch_current_platform or re.search(r"https?://", url, re.I)
            ):
                report_download_failure(self, batch_line=url)

    def notify_batch_item_done(self, ok: bool, note: str = "", source: str = "", gen=None):
        """子页显式上报本条结果：校验通过才删记录行，再续跑下一条。

        与 nav_progress 空闲信号双通道；_batch_active 做单飞，避免重复结算。
        gen 必须等于当前条的世代号，过期信号（上一条迟到）直接丢掉。
        ok=True / 已下载过：从记录文件删除当前 URL 对应行。
        """
        if not getattr(self, "_batch_mode", False) or not getattr(self, "_batch_active", False):
            return
        cur_gen = int(getattr(self, "_batch_item_gen", 0) or 0)
        try:
            got = None if gen is None else int(gen)
        except (TypeError, ValueError):
            got = None
        if got != cur_gen:
            log.info(
                "批处理忽略过期结果 gen=%s current=%s source=%s",
                gen, cur_gen, source,
            )
            return
        self._batch_disarm_stall()
        src = (source or getattr(self, "_batch_current_platform", "") or "").strip()
        cur = (getattr(self, "_batch_current_platform", "") or "").strip()
        if src and cur and src != cur:
            # 非当前平台的迟到信号，忽略
            return
        note = (note or "").strip() or ("成功" if ok else "失败")
        cur_url = (self._batch_current_url or "").strip()
        # 先落锁，防止 nav_progress 与显式回调各结算一次
        self._batch_active = False
        is_skip = ok and note in ("已下载过", "已存在", "跳过")
        if is_skip:
            self._batch_skip += 1
            if cur_url:
                self._batch_skip_urls.append(cur_url)
            removed = self._batch_remove_current_line()
            log.info(
                "自动下载本条跳过(已下过) platform=%s removed=%s url=%s",
                cur or src, removed, (cur_url or "")[:80],
            )
        elif ok:
            self._batch_ok += 1
            if cur_url:
                self._batch_ok_urls.append(cur_url)
            removed = self._batch_remove_current_line()
            log.info(
                "自动下载本条成功 platform=%s note=%s removed=%s url=%s",
                cur or src, note, removed, (cur_url or "")[:80],
            )
        else:
            self._record_batch_error(cur_url)
            log.info(
                "自动下载本条失败 platform=%s note=%s url=%s",
                cur or src, note, (cur_url or "")[:80],
            )
        self._batch_progress_toast(note=note)
        self._notify_batch_badges()
        if getattr(self, "_batch_stop_requested", False):
            self._batch_finish()
        else:
            # 混链时稍长间隔，给切页/worker 收尾；跳过则更快
            delay = 1200 if is_skip else 2800
            self._batch_timer.start(delay)

    def _on_child_nav_progress(self, source: str, active: bool, pct: int, color: str):
        """汇总抖音/B站/YouTube（图集信号仅用于批量完成续跑，不更新视频侧栏进度线）。"""
        # 图集信号：只走批量完成逻辑，不碰视频侧栏进度线（图集有自己的侧栏线）
        if source in ("ehentai", "pixiv", "hitomi", "nhentai", "qishui"):
            if (
                active
                and self._batch_mode
                and self._batch_active
                and source == self._batch_current_platform
            ):
                self._batch_arm_stall()
            if not active and self._batch_mode and self._batch_active and source == self._batch_current_platform:
                if source == "qishui":
                    p = self._qishui_page()
                else:
                    p = self._gallery_subs().get(source)
                ok = bool(p is not None and getattr(p, "_last_download_ok", False))
                note = ""
                if p is not None:
                    note = (getattr(p, "_last_batch_note", None) or "").strip()
                    try:
                        p._last_batch_note = ""
                    except Exception:
                        pass
                self.notify_batch_item_done(
                    ok, note=note, source=source, gen=self._batch_result_gen(p),
                )
            return

        # 视频源：更新视频侧栏进度线 + 批量完成
        self._mirror_engine_line(
            source, bool(active), int(pct if pct is not None else 0), color or ""
        )
        self._nav_sources[source] = (bool(active), int(pct if pct is not None else 0), color or "")
        if active:
            if (
                self._batch_mode
                and self._batch_active
                and source == self._batch_current_platform
            ):
                self._batch_arm_stall()
            try:
                self.nav_progress.emit(True, int(pct if pct is not None else 0), color or "")
            except Exception:
                log.exception("视频侧栏进度信号发送失败 source=%s", source)
            return

        # 本源结束：侧栏优先显示其它仍在忙的平台；批处理续跑不受此影响
        # （混链批时若另一平台残留 active 标志，旧逻辑会 return 导致整批卡住）
        other_busy = False
        for key, (oa, op, oc) in self._nav_sources.items():
            if key == source:
                continue
            if oa:
                other_busy = True
                try:
                    self.nav_progress.emit(True, op, oc)
                except Exception:
                    log.exception("视频侧栏进度信号发送失败 source=%s", key)
                break
        if not other_busy:
            try:
                self.nav_progress.emit(False, 0, "")
            except Exception:
                log.exception("视频侧栏进度清零信号发送失败")

        # 自动下载：当前子页空闲 → 结算本条（与 notify_batch_item_done 单飞）
        if self._batch_mode and self._batch_active and source == self._batch_current_platform:
            p = {
                "douyin": getattr(self, "page_douyin", None),
                "bilibili": getattr(self, "page_bilibili", None),
                "youtube": getattr(self, "page_youtube", None),
                "jimeng": getattr(self, "page_other", None),
                "liblib": getattr(self, "page_other", None),
                "xvideos": getattr(self, "page_other", None),
                "pornhub": getattr(self, "page_other", None),
                "missav": getattr(self, "page_other", None),
                "xcom": getattr(self, "page_other", None),
                "other": getattr(self, "page_other", None),
            }.get(source)
            ok = bool(p is not None and getattr(p, "_last_download_ok", False))
            note = ""
            if p is not None:
                note = (getattr(p, "_last_batch_note", None) or "").strip()
                try:
                    p._last_batch_note = ""
                except Exception:
                    pass
            self.notify_batch_item_done(
                ok, note=note, source=source, gen=self._batch_result_gen(p),
            )

    def _install_pre_dl_tab_badges(self):
        """页签右侧内边距叠数字角标（不占按钮位）。超过两位时该页签加数字宽。"""
        from ui_main import TabPreDlBadgeHost

        tabs = getattr(self, "tabs", None)
        if tabs is None:
            return None
        return TabPreDlBadgeHost(
            tabs, getattr(self, "_pre_dl_tab_specs", ()), parent=self
        )

    def set_pre_dl_counts(self, counts: dict):
        """子页页签右侧显示预下载条数；0 条隐藏。到三位数起该页签加一格数字宽。"""
        counts = counts or {}
        for key, _base in getattr(self, "_pre_dl_tab_specs", ()):
            try:
                n = max(0, int(counts.get(key, 0) or 0))
            except (TypeError, ValueError):
                n = 0
            self._pre_dl_counts[key] = n
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None:
            host.set_counts(self._pre_dl_counts)

    def set_batch_counts(self, counts: dict):
        """子页页签显示批处理剩余「批N」；0 条隐藏。"""
        counts = counts or {}
        data = {}
        for key, _base in getattr(self, "_pre_dl_tab_specs", ()):
            try:
                n = max(0, int(counts.get(key, 0) or 0))
            except (TypeError, ValueError):
                n = 0
            data[key] = n
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None and hasattr(host, "set_batch_counts"):
            host.set_batch_counts(data)

    def batch_remaining_by_platform(self) -> dict:
        """批处理尚未完成的链接（含当前条）按平台计数。"""
        if not getattr(self, "_batch_mode", False):
            return {}
        urls = list(getattr(self, "_batch_urls", None) or [])
        if not urls:
            return {}
        try:
            idx = max(0, int(getattr(self, "_batch_index", 0) or 0))
        except (TypeError, ValueError):
            idx = 0
        if getattr(self, "_batch_active", False) and idx > 0:
            start = idx - 1
        else:
            start = idx
        start = max(0, min(start, len(urls)))
        counts = {}
        for u in urls[start:]:
            plat = self._batch_platform_for(u)
            if not plat:
                continue
            counts[plat] = counts.get(plat, 0) + 1
        return counts

    def _notify_batch_badges(self):
        """通知主窗口刷新侧栏 / 页签「批N」。"""
        targets = []
        try:
            win = self.window()
        except Exception:
            win = None
        if win is not None:
            targets.append(win)
        w = self
        while w is not None:
            if w not in targets:
                targets.append(w)
            try:
                w = w.parent()
            except Exception:
                break
        for t in targets:
            if hasattr(t, "refresh_batch_badges"):
                try:
                    t.refresh_batch_badges()
                except Exception:
                    log.exception("刷新批处理角标失败")
                return

    def _apply_pre_dl_tab_texts(self):
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None:
            host.set_counts(getattr(self, "_pre_dl_counts", {}))

    def _refresh_platform_tabs(self):
        """内层页签已去掉，这里不再画图标。"""
        return

    def _install_other_record_skip_slot(self):
        """页签没了。整页 check_records 留在隐藏的记录条上，不带动信息区六条。"""
        return

    # ── 跨平台交接：链接交给对应流程，界面仍停在这一页 ──

    # ── 自动下载（记录列表 · 跨平台混链共用）──

    def _batch_choose_file(self):
        """文件对话框入口 → start_batch_from_file。"""
        try:
            from utils.app_paths import records_dir
            base = records_dir()
            rec_dir = os.path.join(base, "batch")
            try:
                os.makedirs(rec_dir, exist_ok=True)
            except Exception:
                rec_dir = base
        except Exception:
            rec_dir = os.path.normpath(
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "userdata")
            )
            try:
                os.makedirs(rec_dir, exist_ok=True)
            except Exception:
                pass
        path, _ = QFileDialog.getOpenFileName(
            self, "选择链接文件", rec_dir, "文本文件 (*.txt);;所有文件 (*)"
        )
        if path:
            self.start_batch_from_file(path)

    def start_batch_from_file(self, filepath: str) -> bool:
        """统一入口：从记录/链接文件启动自动下载（混链按行识别平台）。

        速存记录卡、图集页「批处理」、本页选文件 均应走此方法。
        """
        path = (filepath or "").strip()
        if not path or not os.path.isfile(path):
            self._log_to_current("记录文件不存在", "warn")
            return False
        if getattr(self, "_batch_mode", False):
            self._log_to_current("已有自动下载在进行，请先 F6 中止或等待结束", "warn")
            return False

        urls = []
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        urls.append(line)
        except Exception as e:
            self._log_to_current(f"读取文件失败：{e}", "err")
            return False
        if not urls:
            self._log_to_current("文件中未找到有效链接", "warn")
            return False

        # 预分析平台构成（混链提示）
        counts = {}
        unknown = 0
        for u in urls:
            p = self._batch_platform_for(u)
            if not p:
                unknown += 1
                continue
            counts[p] = counts.get(p, 0) + 1
        n_plat = len(counts)
        mixed = n_plat >= 2

        try:
            self._batch_timer.stop()
        except Exception:
            pass
        self._batch_urls = urls
        self._batch_index = 0
        self._batch_mode = True
        self._batch_file_path = path
        self._batch_ok = 0
        self._batch_err = 0
        self._batch_skip = 0
        self._batch_active = False
        self._batch_stop_requested = False
        self._batch_current_platform = ""
        self._batch_current_url = ""
        self._batch_ok_urls = []
        self._batch_err_urls = []
        self._batch_skip_urls = []
        self._batch_mixed = mixed
        self._batch_n_platforms = n_plat
        self._batch_platform_counts = dict(counts)
        self._batch_item_gen = 0
        self._batch_flushed = False
        self._batch_busy_waits = 0
        self._batch_disarm_stall()
        # 用户手动开的批处理优先：预下载不再开下一条；当前条下完再让路
        waiting = bool(self._set_clipboard_auto_frozen(True))

        # 摘要
        if mixed:
            parts = []
            for k, n in sorted(counts.items(), key=lambda kv: -kv[1]):
                parts.append(f"{batch_platform_label(k) or k}×{n}")
            mix_s = "、".join(parts)
            if unknown:
                mix_s += f"、未识别×{unknown}"
            self._log_to_current(
                f"自动下载：共 {len(urls)} 条 · 混链 {n_plat} 类（{mix_s}）",
                "ok",
            )
        else:
            only = next(iter(counts), "")
            lab = batch_platform_label(only) if only else "未知"
            extra = f" · 未识别 {unknown} 条" if unknown else ""
            self._log_to_current(
                f"自动下载：共 {len(urls)} 条 · {lab}{extra}",
                "ok",
            )
        self._notify_batch_badges()
        if waiting:
            self._log_to_current("预下载当前条下完后再开始批处理", "warn")
            self._batch_progress_toast(note="等预下载当前条")
        else:
            self._batch_next()
        return True

    def _set_clipboard_auto_frozen(self, frozen: bool) -> bool:
        """通知主窗口冻结/解冻；返回预下载是否还在下当前条（批处理需等待）。"""
        w = self
        while w is not None:
            if hasattr(w, "set_clipboard_auto_frozen"):
                try:
                    return bool(w.set_clipboard_auto_frozen(bool(frozen)))
                except Exception:
                    log.exception("通知主窗口冻结自动下载开关失败 frozen=%s", frozen)
                    return False
            try:
                w = w.parent()
            except Exception:
                break
        return False

    def _abort_active_download_pages(self):
        """给当前各下载子页打取消标记，尽快停掉正在进行的任务。"""
        pages = [
            getattr(self, "page_douyin", None),
            getattr(self, "page_bilibili", None),
            getattr(self, "page_youtube", None),
            getattr(self, "page_other", None),
            self._qishui_page(),
        ]
        pages.extend(self._gallery_subs().values())
        for p in pages:
            if p is None:
                continue
            for attr in ("_cancel_flag", "_cancel"):
                flag = getattr(p, attr, None)
                try:
                    if isinstance(flag, list) and len(flag) > 0:
                        flag[0] = True
                except Exception:
                    pass

    def request_batch_stop(self) -> bool:
        """F6：用户中止。立刻取消当前下载并收口回待机。"""
        if not getattr(self, "_batch_mode", False):
            return False
        if getattr(self, "_batch_stop_requested", False):
            set_batch_progress_note("用户中止")
            return True
        self._batch_stop_requested = True
        set_batch_progress_note("用户中止")
        try:
            self._log_to_current("用户中止：已停止批处理", "warn")
        except Exception:
            pass
        try:
            self._batch_timer.stop()
        except Exception:
            pass
        self._abort_active_download_pages()
        self._batch_disarm_stall()
        # 先落锁，避免取消收尾时再结算下一条
        self._batch_active = False
        QTimer.singleShot(0, self._batch_finish)
        return True

    def _batch_check_next(self):
        self._batch_next()

    @staticmethod
    def _batch_platform_for(url: str) -> str:
        """识别 URL 所属平台。"""
        low = (url or "").lower()
        if "qishui.douyin.com" in low or "music.douyin.com/qishui" in low:
            return "qishui"
        if "douyin.com" in low or "tiktok.com" in low or "v.douyin.com" in low:
            return "douyin"
        if "youtube.com" in low or "youtu.be" in low:
            return "youtube"
        if "jimeng.jianying.com" in low or "jimeng.com" in low:
            return "jimeng"
        if "liblib.tv" in low:
            return "liblib"
        if re.search(r"xvideos\d*\.com/video", low):
            return "xvideos"
        try:
            from utils.pornhub import looks_like_pornhub
            if looks_like_pornhub(url):
                return "pornhub"
        except Exception:
            pass
        try:
            from utils.missav import looks_like_missav
            if looks_like_missav(url):
                return "missav"
        except Exception:
            pass
        try:
            from utils.xcom import looks_like_xcom
            if looks_like_xcom(url):
                return "xcom"
        except Exception:
            pass
        if ("bilibili.com" in low or "b23.tv" in low or "bili2233.cn" in low
                or bool(re.search(r"\bBV[0-9A-Za-z]{10}\b|\bav\d+\b", url or "", re.I))):
            return "bilibili"
        if "e-hentai.org" in low or "exhentai.org" in low:
            return "ehentai"
        if "pixiv.net" in low:
            return "pixiv"
        if "hitomi.la" in low:
            return "hitomi"
        if "nhentai.net" in low:
            return "nhentai"
        return ""

    def _qishui_page(self):
        """汽水子页在「音频下载」上，不在本视频容器里。"""
        w = self.window()
        page = getattr(w, "page_audio", None)
        if page is None and hasattr(w, "_ensure_page"):
            try:
                page = w._ensure_page("audio")
            except Exception:
                log.exception("批处理创建音频下载页失败")
                page = None
        return getattr(page, "page_qishui", None) if page is not None else None

    def _ensure_host_page(self, key: str):
        """主窗口上的页面用到才建。批处理不能假定用户已经点开过。"""
        w = self.window()
        if w is None or not hasattr(w, "_ensure_page"):
            return None
        try:
            return w._ensure_page(key)
        except Exception:
            log.exception("批处理创建页面失败 key=%s", key)
            return None

    def _batch_page(self, platform: str, create: bool = False):
        """当前平台对应的下载子页。create 时顺带把还没打开过的页建出来。"""
        if platform == "douyin":
            return getattr(self, "page_douyin", None)
        if platform == "bilibili":
            return self.platform_page("bilibili", create=create)
        if platform == "youtube":
            return self.platform_page("youtube", create=create)
        if platform == "qishui":
            return self._qishui_page()
        if platform in _BATCH_OTHER_KEYS or platform == "other":
            return getattr(self, "page_other", None)
        if platform in ("ehentai", "pixiv", "hitomi", "nhentai"):
            if create:
                self._ensure_host_page("gallery")
            return self._gallery_subs().get(platform)
        return None

    def _stamp_batch_gen(self, page) -> None:
        if page is None:
            return
        try:
            page._batch_run_gen = self._batch_item_gen
            page._batch_emit_gen = None
        except Exception:
            pass

    def _batch_result_gen(self, page):
        if page is None:
            return None
        emitted = getattr(page, "_batch_emit_gen", None)
        if emitted is not None:
            return emitted
        return getattr(page, "_batch_run_gen", None)

    def _batch_workers_busy(self, page) -> bool:
        if page is None:
            return False
        for attr in ("_parse_worker", "_dl_worker", "_worker"):
            worker = getattr(page, attr, None)
            try:
                if worker is not None and worker.isRunning():
                    return True
            except Exception:
                continue
        return False

    def _batch_arm_stall(self) -> None:
        try:
            self._batch_stall_timer.start(_BATCH_STALL_MS)
        except Exception:
            pass

    def _batch_disarm_stall(self) -> None:
        try:
            self._batch_stall_timer.stop()
        except Exception:
            pass

    def _batch_on_stall(self) -> None:
        """当前条 180 秒没有任何进度：取消它，记失败，继续下一条。"""
        if not getattr(self, "_batch_mode", False) or not getattr(self, "_batch_active", False):
            return
        gen = int(getattr(self, "_batch_item_gen", 0) or 0)
        plat = (getattr(self, "_batch_current_platform", "") or "").strip()
        self._log_to_current("180秒无进度，跳过当前条", "warn")
        page = self._batch_page(plat, create=False)
        if page is not None:
            try:
                page._batch_run_gen = None
                page._batch_emit_gen = None
            except Exception:
                pass
        self._abort_active_download_pages()
        self.notify_batch_item_done(False, note="180秒无进度", source=plat, gen=gen)

    def _start_qishui_batch(self, url: str):
        """混链批处理里的汽水链接：切到音频下载页再解析。"""
        sub = self._qishui_page()
        if sub is None:
            self._record_batch_error(url)
            self._batch_active = False
            self._batch_disarm_stall()
            self._notify_batch_badges()
            self._batch_timer.start(500)
            return
        if not getattr(self, "_qishui_batch_wired", False):
            self._qishui_batch_wired = True
            try:
                sub.nav_progress.connect(
                    lambda a, p, c: self._on_child_nav_progress("qishui", a, p, c)
                )
            except Exception:
                log.exception("接入汽水批处理进度失败")
        try:
            from pages.page_download import open_download_section
            open_download_section(self, "audio", auto=True)
        except Exception:
            log.exception("批处理切换到音频下载失败")
        try:
            sub.url_edit.setText(url)
        except Exception:
            pass
        QTimer.singleShot(100, lambda s=sub: s._start_flow(False))

    def _get_gallery_pages(self):
        """延迟获取图集子页引用（通过主窗口）。返回 (eh, pixiv, hitomi, page_gallery)。

        nhentai 不放进这个四元组，避免旧的拆包位次变化。用 _gallery_subs。
        """
        w = self
        while w:
            pg = getattr(w, "page_gallery", None)
            if pg is not None:
                return (
                    getattr(pg, "page_eh", None),
                    getattr(pg, "page_pixiv", None),
                    getattr(pg, "page_hitomi", None),
                    pg,
                )
            w = w.parent()
        return None, None, None, None

    def _gallery_subs(self):
        eh, pixiv, hitomi, pg = self._get_gallery_pages()
        nh = getattr(pg, "page_nhentai", None) if pg is not None else None
        return {"ehentai": eh, "pixiv": pixiv, "hitomi": hitomi, "nhentai": nh}

    def _batch_next(self):
        if getattr(self, "_batch_stop_requested", False):
            self._batch_finish()
            return
        if not self._batch_mode or not self._batch_urls or self._batch_index >= len(self._batch_urls):
            self._batch_finish()
            return
        url = self._batch_urls[self._batch_index].strip()
        platform = self._batch_platform_for(url)
        if platform:
            page = self._batch_page(platform, create=True)
            if self._batch_workers_busy(page):
                waits = int(getattr(self, "_batch_busy_waits", 0) or 0)
                if waits < 20:
                    # 还在等上一条收尾：不推进下标。等满之后只再让出一次事件循环，然后照常开跑。
                    self._batch_busy_waits = waits + 1
                    self._batch_flushed = False
                    self._batch_timer.start(400)
                    return
            if not getattr(self, "_batch_flushed", False):
                self._batch_flushed = True
                QTimer.singleShot(0, self._batch_next)
                return
        self._batch_flushed = False
        self._batch_busy_waits = 0
        self._batch_index += 1
        self._batch_current_platform = platform

        self._cancelled_batch_gen = None
        if not platform:
            self._record_batch_error(url)
            self._batch_current_url = url
            self._log_to_current(
                f"未识别链接，保留记录 ({self._batch_index}/{len(self._batch_urls)})",
                "warn",
            )
            self._batch_active = False
            self._batch_progress_toast(note="无法识别")
            self._notify_batch_badges()
            if getattr(self, "_batch_stop_requested", False):
                self._batch_finish()
            else:
                self._batch_timer.start(600)
            return

        self._batch_item_gen = int(getattr(self, "_batch_item_gen", 0) or 0) + 1
        self._batch_active = True
        self._batch_current_url = url
        self._notify_batch_badges()
        lab = batch_platform_label(platform) or platform
        self._log_to_current(
            f"[{lab}] {url[:60]}… ({self._batch_index}/{len(self._batch_urls)})",
            "ok",
        )
        # 每条开始时刷新气泡（含混链/累计）
        self._batch_progress_toast()
        # 开跑前清目标页成功标志，避免混链时读到上一次的成功结果
        self._batch_reset_ok_flag(platform)
        # 视频三平台：清其它源残留 active，避免侧栏逻辑干扰（批处理续跑已不依赖此）
        if platform in ("douyin", "bilibili", "youtube") or platform in _BATCH_OTHER_KEYS:
            for k in list(self._nav_sources.keys()):
                if k != platform:
                    self._nav_sources[k] = (False, 0, "")
        self._stamp_batch_gen(self._batch_page(platform, create=False))
        self._batch_arm_stall()
        if platform == "douyin":
            self.handoff_to_douyin(url, auto_start=True)
        elif platform == "qishui":
            self._start_qishui_batch(url)
        elif platform in _BATCH_OTHER_KEYS or platform == "other":
            self.handoff_to_other(url, auto_start=True)
        elif platform == "bilibili":
            self.handoff_to_bilibili(url, auto_start=True)
        elif platform == "youtube":
            self.handoff_to_youtube(url, auto_start=True)
        elif platform in ("ehentai", "pixiv", "hitomi", "nhentai"):
            subs = self._gallery_subs()
            sub = subs.get(platform)
            pg = self._get_gallery_pages()[3]
            if sub is None or pg is None:
                self._record_batch_error(url)
                self._batch_active = False
                self._batch_disarm_stall()
                self._notify_batch_badges()
                self._batch_timer.start(500)
                return
            # 首次调度图集链接时，把图集子页的完成信号接到自动下载引擎
            if not getattr(self, "_gallery_batch_wired", False):
                self._gallery_batch_wired = True
                try:
                    for key, page in subs.items():
                        if page is None:
                            continue
                        page.nav_progress.connect(
                            lambda a, p, c, _k=key: self._on_child_nav_progress(_k, a, p, c)
                        )
                except Exception:
                    pass
            # 切到下载助手的图集分页 + 对应子页
            try:
                from pages.page_download import open_download_section
                open_download_section(self, "gallery", auto=True)
            except Exception:
                log.exception("批处理切换到图集下载失败")
            tabs = getattr(pg, "tabs", None)
            if tabs is not None:
                tabs.setCurrentWidget(sub)
            sub.url_edit.setText(url)
            # 用默认参数钉住 sub，避免后续混链时闭包指到别的子页
            QTimer.singleShot(100, lambda s=sub: s._start_flow(False))

    def _batch_reset_ok_flag(self, platform: str) -> None:
        """每条开跑前把对应子页的 _last_download_ok / _last_batch_note 置空。"""
        page = None
        if platform == "douyin":
            page = getattr(self, "page_douyin", None)
        elif platform == "qishui":
            page = self._qishui_page()
        elif platform in _BATCH_OTHER_KEYS or platform == "other":
            page = getattr(self, "page_other", None)
        elif platform == "bilibili":
            page = getattr(self, "page_bilibili", None)
        elif platform == "youtube":
            page = getattr(self, "page_youtube", None)
        elif platform in ("ehentai", "pixiv", "hitomi", "nhentai"):
            page = self._gallery_subs().get(platform)
        if page is not None:
            try:
                page._last_download_ok = False
            except Exception:
                pass
            try:
                page._last_batch_note = ""
            except Exception:
                pass

    @staticmethod
    def _batch_line_matches_url(line: str, url: str) -> bool:
        """判断记录文件中的一行是否对应当前批处理 URL。

        支持：整行相等、行内包含链接、尾斜杠差异、分享文案里夹链接。
        """
        a = (line or "").strip()
        b = (url or "").strip()
        if not a or not b:
            return False
        if a == b:
            return True
        # 尾斜杠宽容
        a0, b0 = a.rstrip("/"), b.rstrip("/")
        if a0 and b0 and a0 == b0:
            return True
        # 分享文案：「…… https://… ……」整行写入时，按包含匹配
        if b in a or b0 in a:
            return True
        if a in b or a0 in b0:
            return True
        # 从行里再抽一次 http(s)
        try:
            m = re.search(r"(https?://[^\s<>\"']+)", a, re.I)
            if m:
                u = m.group(1).rstrip(").,];'\"")
                if u == b or u.rstrip("/") == b0:
                    return True
        except Exception:
            pass
        return False

    def _batch_remove_current_line(self) -> bool:
        """校验成功后：从源记录文件删除当前 URL 对应的行。返回是否已删除。"""
        url = (self._batch_current_url or "").strip()
        path = (self._batch_file_path or "").strip()
        if not url or not path or not os.path.isfile(path):
            msg = f"  ⚠ 删行跳过：url 或文件路径无效 path={path!r}"
            self._log_to_current(msg, "warn")
            log.warning("批处理删行跳过 url=%r path=%r", url[:80], path)
            return False
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                lines = f.readlines()
        except Exception as e:
            self._log_to_current(f"  ⚠ 删行读取失败：{e}", "warn")
            log.exception("批处理删行读取失败 path=%s", path)
            return False
        new_lines = []
        found = False
        for line in lines:
            if not found and self._batch_line_matches_url(line, url):
                found = True
                continue
            new_lines.append(line)
        if not found:
            self._log_to_current(f"  ⚠ 删行未匹配：{url[:60]}…", "warn")
            log.warning("批处理删行未匹配 url=%s path=%s", url[:120], path)
            return False
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            log.info("批处理已删记录行 url=%s remain=%s", url[:120], len(new_lines))
            return True
        except Exception as e:
            self._log_to_current(f"  ⚠ 删行写入失败：{e}", "warn")
            log.exception("批处理删行写入失败 path=%s", path)
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            return False

    def _batch_record_display_name(self) -> str:
        """气泡用记录卡名：去扩展名；下划线改空格；剥掉「预下载」前缀。"""
        base = os.path.basename(self._batch_file_path)
        name, _ext = os.path.splitext(base)
        return sanitize_batch_record_name(name or base) or "批处理"

    def _batch_progress_toast(self, note: str = ""):
        """气泡两行：上行 记录名 · X/Y；下行 成跳败 · 按F6中止。"""
        try:
            total = len(self._batch_urls or [])
            if total > 0:
                show_batch_progress_toast(
                    "",
                    self._batch_index,
                    total,
                    note=note or "",
                    ok=int(getattr(self, "_batch_ok", 0) or 0),
                    err=int(getattr(self, "_batch_err", 0) or 0),
                    skip=int(getattr(self, "_batch_skip", 0) or 0),
                    record_name=self._batch_record_display_name(),
                )
        except Exception:
            pass

    def _batch_finish(self):
        try:
            self._batch_timer.stop()
        except Exception:
            pass
        self._batch_disarm_stall()
        try:
            stop_batch_progress_toast()
        except Exception:
            pass
        # 批处理收口：强制清掉各子页简易进度线 + 侧栏线，避免某条异常路径漏 hide
        try:
            self.nav_progress.emit(False, 0, "")
        except Exception:
            pass
        for page in (
            getattr(self, "page_douyin", None),
            getattr(self, "page_bilibili", None),
            getattr(self, "page_youtube", None),
            getattr(self, "page_other", None),
        ):
            if page is not None and hasattr(page, "_emit_nav_progress"):
                try:
                    page._emit_nav_progress(False)
                except Exception:
                    pass
        eh, pixiv, hitomi, _pg = self._get_gallery_pages()
        for page in (eh, pixiv, hitomi):
            if page is not None and hasattr(page, "_emit_nav_progress"):
                try:
                    page._emit_nav_progress(False)
                except Exception:
                    pass
        cnt = self._batch_index
        ok = self._batch_ok
        err = self._batch_err
        skip = int(getattr(self, "_batch_skip", 0) or 0)
        path = self._batch_file_path
        ok_urls = list(self._batch_ok_urls)
        err_urls = list(self._batch_err_urls)
        skip_urls = list(getattr(self, "_batch_skip_urls", None) or [])
        mixed = bool(getattr(self, "_batch_mixed", False))
        plat_counts = dict(getattr(self, "_batch_platform_counts", None) or {})
        stopped = bool(getattr(self, "_batch_stop_requested", False))
        self._batch_urls = []
        self._batch_index = 0
        self._batch_mode = False
        self._batch_file_path = ""
        self._batch_ok = 0
        self._batch_err = 0
        self._batch_skip = 0
        self._batch_active = False
        self._batch_stop_requested = False
        self._batch_current_platform = ""
        self._batch_current_url = ""
        self._batch_ok_urls = []
        self._batch_err_urls = []
        self._batch_skip_urls = []
        self._batch_mixed = False
        self._batch_n_platforms = 0
        self._batch_platform_counts = {}
        self._notify_batch_badges()
        # 批处理结束：解冻侧栏自动下载开关（状态保持批处理前的开/关）
        self._set_clipboard_auto_frozen(False)
        if cnt > 0:
            show_cursor_toast(
                "自动下载",
                "用户中止" if stopped else "完成",
                current=cnt, total=cnt,
                ok=ok, skip=skip, err=err,
                accent="info" if stopped else "ok",
            )
            # 结果只在回到「下载助手」后弹报告
            file_deleted = False
            if err == 0 and path and os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8-sig") as f:
                        remaining = [
                            l for l in f
                            if l.strip() and not l.strip().startswith("#")
                        ]
                    if not remaining:
                        os.remove(path)
                        file_deleted = True
                except Exception:
                    pass
            fname = os.path.basename(path) if path else "—"
            if file_deleted:
                file_note = f"记录文件「{fname}」已全部完成，已自动删除"
            elif err > 0:
                file_note = f"记录文件「{fname}」已保留（含 {err} 条失败/未识别）"
            else:
                file_note = f"记录文件「{fname}」"
            mix_note = ""
            if mixed and plat_counts:
                bits = [
                    f"{batch_platform_label(k) or k}×{n}"
                    for k, n in sorted(plat_counts.items(), key=lambda kv: -kv[1])
                ]
                mix_note = " · 混链 " + "、".join(bits)
            skip_part = f" · 已下过 {skip}" if skip else ""
            summary_text = (
                f"共 {cnt} 条 · 成功 {ok}{skip_part} · 失败 {err}{mix_note}\n{file_note}"
            )
            detail_lines = []
            if ok_urls:
                detail_lines.append(f"新下载（{len(ok_urls)}）：")
                for u in ok_urls:
                    detail_lines.append(f"  · {u}")
            if skip_urls:
                if detail_lines:
                    detail_lines.append("")
                detail_lines.append(f"已下载过（{len(skip_urls)}）：")
                for u in skip_urls:
                    detail_lines.append(f"  · {u}")
            if err_urls:
                if detail_lines:
                    detail_lines.append("")
                detail_lines.append(f"失败/未识别（{len(err_urls)}）：")
                for u in err_urls:
                    detail_lines.append(f"  · {u}")
            detail_text = "\n".join(detail_lines) if detail_lines else "（无链接明细）"
            # 切回下载助手页面并弹窗
            mw = None
            w = self
            while w:
                if hasattr(w, "page_download") and hasattr(w, "btn_download") and hasattr(w, "stack"):
                    mw = w
                    break
                w = w.parent()
            if mw:
                try:
                    from PyQt5.QtCore import QTimer as _QtTimer

                    def _show_report(
                        _mw=mw,
                        _summary=summary_text,
                        _detail=detail_text,
                        _ok=ok,
                        _err=err,
                    ):
                        try:
                            if hasattr(_mw, "open_download"):
                                _mw.open_download("home", auto=True)
                            else:
                                _mw._switch(_mw.stack.indexOf(_mw.page_download), _mw.btn_download)
                        except Exception:
                            pass
                        # 回到下载助手：刷新记录卡片（处理完的文件可能已被删除），
                        # 并在运行记录区补一条简报，关掉弹窗后仍有历史可查
                        try:
                            pf = getattr(_mw, "page_fast", None)
                            if pf is not None:
                                try:
                                    pf._refresh_record_cards()
                                except Exception:
                                    pass
                                try:
                                    lines = [
                                        l for l in str(_summary or "").splitlines() if l.strip()
                                    ]
                                    if lines:
                                        pf.list_widget.addItem(
                                            f"📊 {'；'.join(lines)}"
                                        )
                                        pf.list_widget.scrollToBottom()
                                except Exception:
                                    pass
                        except Exception:
                            pass
                        try:
                            _show_batch_done_dialog(_mw, _summary, _detail, _ok, _err)
                        except Exception:
                            # 兜底：极简 MessageBox（同样 10 秒倒计时关闭）
                            message_box_info(
                                _mw, "批量下载完成", _summary, auto_close_sec=10,
                            )

                    _QtTimer.singleShot(500, _show_report)
                except Exception:
                    pass

    def _log_to_current(self, msg: str, level: str = "ok"):
        """日志写到当前可见子页的运行日志区。汽水写到音频页。"""
        if (getattr(self, "_batch_current_platform", "") or "") == "qishui":
            page = self._qishui_page()
            if page is not None and hasattr(page, "_log"):
                try:
                    page._log(msg, level)
                except Exception:
                    pass
                return
        cur = self._visible_platform_page()
        if cur is not None and hasattr(cur, "_log"):
            try:
                cur._log(msg, level)
            except Exception:
                pass

    def _status_to_platform(self, platform: str, text: str, color: str = None):
        """状态总结写到指定平台子页提示行；无平台时退回当前视频子页。"""
        page = None
        plat = (platform or "").strip().lower()
        if plat in ("douyin", "bilibili", "youtube", "other") or plat in _BATCH_OTHER_KEYS:
            page = getattr(self, "page_other", None)
        elif plat == "qishui":
            page = self._qishui_page()
        elif plat in ("ehentai", "pixiv", "hitomi", "nhentai"):
            page = self._gallery_subs().get(plat)
        if page is None:
            page = self._visible_platform_page()
        if page is None:
            return
        try:
            if hasattr(page, "_set_status"):
                page._set_status(text or "", color)
                return
        except Exception:
            pass
        for attr in ("lbl_batch_hint", "lbl_hint"):
            lbl = getattr(page, attr, None)
            if lbl is None:
                continue
            try:
                lbl.setText(text or "")
                col = color or "#94a3b8"
                weight = "700" if color else "600"
                lbl.setStyleSheet(
                    f"color:{col}; font-weight:{weight}; font-size:13px;"
                )
            except Exception:
                pass
            break

    def shutdown(self):
        """主窗口关窗：停抖音/B站/YouTube 子页 worker + 自动下载。"""
        try:
            self._batch_timer.stop()
            self._batch_disarm_stall()
            self._batch_mode = False
        except Exception:
            pass
        try:
            self._notify_batch_badges()
        except Exception:
            pass
        try:
            self._set_clipboard_auto_frozen(False)
        except Exception:
            pass
        for p in (
            getattr(self, "page_douyin", None),
            getattr(self, "page_bilibili", None),
            getattr(self, "page_youtube", None),
        ):
            if p is not None and hasattr(p, "shutdown"):
                try:
                    p.shutdown()
                except Exception:
                    pass

    def handoff_to_youtube(self, link_text: str, auto_start: bool = True):
        """把链接交给 YouTube 流程。页面藏着，日志写在当前这一页。"""
        page = self.platform_page("youtube", create=True)
        self._arm_engine("youtube", page, link_text, auto_start)

    def handoff_to_douyin(self, link_text: str, auto_start: bool = True):
        """把链接交给抖音流程。页面藏着，日志写在当前这一页。"""
        self._arm_engine("douyin", self.page_douyin, link_text, auto_start)

    def handoff_to_bilibili(self, link_text: str, auto_start: bool = True):
        """把链接交给 B站 流程。页面藏着，日志写在当前这一页。"""
        page = self.platform_page("bilibili", create=True)
        self._arm_engine("bilibili", page, link_text, auto_start)

    def handoff_to_other(self, link_text: str, auto_start: bool = True):
        """把链接交给这一页上的即梦 / LibTV / XVideos / Pornhub / MissAV / x.com。"""
        self._use_engine("other")
        text = (link_text or "").strip()
        if text:
            self.page_other.url_edit.setText(text)
        if auto_start and text:
            QTimer.singleShot(0, lambda: self.page_other._start_flow(False))

    def handoff_to_jimeng(self, link_text: str, auto_start: bool = True):
        self.handoff_to_other(link_text, auto_start=auto_start)

    def handoff_to_liblib(self, link_text: str, auto_start: bool = True):
        self.handoff_to_other(link_text, auto_start=auto_start)

    def refresh_theme(self, *_):
        self.setStyleSheet(
            fmt(TAB_QSS + VIDEO_TAB_QSS)
            + "\n#PageVideo{background:transparent;border:none;}"
        )
        # 先让子页刷新控件级样式，再盖回 pane 底色（子页 setStyleSheet 会冲掉底色）
        if hasattr(self.page_douyin, "refresh_theme"):
            self.page_douyin.refresh_theme()
        if hasattr(self.page_bilibili, "refresh_theme"):
            self.page_bilibili.refresh_theme()
        if hasattr(self.page_youtube, "refresh_theme"):
            self.page_youtube.refresh_theme()
        if hasattr(self.page_other, "refresh_theme"):
            self.page_other.refresh_theme()
        _apply_tab_page_bg(self.page_douyin, "TabDouyin")
        if self.page_bilibili is not None:
            _apply_tab_page_bg(self.page_bilibili, "TabBilibili")
        if self.page_youtube is not None:
            _apply_tab_page_bg(self.page_youtube, "TabYoutube")
        _apply_tab_page_bg(self.page_other, "TabOtherVideo")
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None:
            host.refresh_theme()

    # ── 用户习惯（records/user.txt · video 段）─────────────────────────────
    def export_settings(self) -> dict:
        """导出各子页设置，供 user_prefs 落盘。"""
        result = dict(self._video_prefs)
        for key, page in (
            ("douyin", getattr(self, "page_douyin", None)),
            ("bilibili", getattr(self, "page_bilibili", None)),
            ("youtube", getattr(self, "page_youtube", None)),
            ("other", getattr(self, "page_other", None)),
        ):
            if page is not None and hasattr(page, "export_settings"):
                try:
                    result[key] = page.export_settings()
                except Exception:
                    log.exception("导出视频子页设置失败 platform=%s", key)
        return result

    def apply_settings(self, d: dict):
        """从 user.txt 恢复各子页设置。未知/空字段保持现状。"""
        if not isinstance(d, dict):
            return
        self._video_prefs = dict(d)
        for key, page in (
            ("douyin", getattr(self, "page_douyin", None)),
            ("bilibili", getattr(self, "page_bilibili", None)),
            ("youtube", getattr(self, "page_youtube", None)),
            ("other", getattr(self, "page_other", None)),
        ):
            if page is not None and hasattr(page, "apply_settings"):
                try:
                    page.apply_settings(d.get(key) or {})
                except Exception:
                    pass
        other = getattr(self, "page_other", None)
        if other is not None and hasattr(other, "apply_settings"):
            merged = {}
            for k in ("jimeng", "liblib", "other"):
                sub = d.get(k)
                if isinstance(sub, dict):
                    merged.update(sub)
            if merged:
                try:
                    other.apply_settings(merged)
                except Exception:
                    pass
