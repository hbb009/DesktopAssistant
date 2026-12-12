# pages/page_download.py
# 「下载助手」三个分页：视频下载 / 音频下载 / 图集下载。
# 页签样式与视频页相同。页底「信息」跟着当前分页走。
# 下载、预下载、批处理逻辑不改。

from PyQt5.QtCore import Qt, QSize, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSizePolicy, QLabel,
    QPushButton, QTabWidget,
)

from styles.style_all import (
    ThemedTabPage,
    theme, fmt, tk, TAB_QSS, VIDEO_TAB_QSS, apply_transparent_surface,
    apply_mini_button, CARD_LEFT_GAP,
)
from styles.side_nav_icons import paint_side_nav_icon
from pages.page_video import PageVideo
from pages.page_audio import PageAudio
from pages.page_gallery import PageGallery
from utils.logger import get_logger

log = get_logger(__name__)

# 下载助手只有这三页。视频下载不再套内层页签，九条视频流程都从这一页进入。
_SECTIONS = (
    ("video", "视频下载"),
    ("audio", "音频下载"),
    ("gallery", "图集下载"),
)
# 跟着当前分页显示。视频下载下面是其它视频的六条。plat 为空表示整页一条。
_INFO_LINES = (
    ("video", "other", "即梦", "即梦"),
    ("video", "other", "LibTV", "LibTV"),
    ("video", "other", "XVideos", "XVideos"),
    ("video", "other", "Pornhub", "Pornhub"),
    ("video", "other", "MissAV", "MissAV"),
    ("video", "other", "x.com", "x.com"),
    ("audio", "qishui", "汽水音乐", ""),
    ("gallery", "eh", "e-hentai.org", ""),
    ("gallery", "hitomi", "hitomi.la", ""),
    ("gallery", "nhentai", "nhentai.net", ""),
)
_INFO_ROW_H = 22
_INFO_GAP_V = 10
_INFO_GRAY = "#94a3b8"
_RECORD_SKIP_YELLOW = "#eab308"


def _info_btn_on_qss() -> str:
    """防开着时，记录文件只加蓝色外框，底色仍是原来的小按钮。"""
    if theme.is_dark:
        bg, bg_hover = "rgba(255,255,255,0.06)", "rgba(255,255,255,0.10)"
        fg, fg_hover = "#cfe0ff", "#e6edff"
    else:
        bg, bg_hover = "#f8fafc", "rgba(0,0,0,0.06)"
        fg, fg_hover = "#334155", "#1e293b"
    return (
        "QPushButton{background:%s;color:%s;border:1px solid #3b82f6;"
        "border-radius:6px;padding:0 8px;font-size:12px;font-weight:700;min-height:22px;}"
        "QPushButton:hover{background:%s;color:%s;border-color:#60a5fa;}"
    ) % (bg, fg, bg_hover, fg_hover)


class _InfoHint(QLabel):
    """其它视频单平台的防重信息。够宽就全文，不够才省略。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self._host = None
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

    def setFullText(self, text: str):
        self._full = text or ""
        self._paint()
        host = self._host
        if host is not None:
            host._restyle_rows_for_hint(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._paint()

    def _paint(self):
        full = self._full or ""
        fm = QFontMetrics(self.font())
        need = max(fm.horizontalAdvance(full), fm.boundingRect(full).width()) + 8
        avail = self.width()
        if avail >= need or avail < 8:
            QLabel.setText(self, full)
            return
        QLabel.setText(self, fm.elidedText(full, Qt.ElideRight, max(0, avail)))


def open_download_section(widget, section: str, *, auto: bool = False) -> bool:
    """切到下载助手，并选中视频 / 音频 / 图集分页。"""
    win = None
    if widget is not None:
        try:
            win = widget.window()
        except Exception:
            win = None
    fn = getattr(win, "open_download", None)
    if not callable(fn):
        return False
    try:
        return bool(fn(section, auto=auto))
    except Exception:
        log.exception("打开下载助手分页失败 section=%s", section)
        return False


_DOWNLOAD_SURFACE = """
#PageDownload {background:transparent;border:none;}
#PageDownload QTabWidget#VideoTabWidget::pane {background:transparent;border:none;padding:8px 0px;}
#PageDownload QTabWidget#VideoTabWidget > QTabBar {background:rgba(145,150,165,40);border-radius:16px;}
#PageDownload QTabWidget#VideoTabWidget > QTabBar::tab {
 border:none;border-radius:15px;background:transparent;margin:2px;padding:5px 18px;
}
#PageDownload QTabWidget#VideoTabWidget > QTabBar::tab:selected {background:rgba(151,163,184,95);color:palette(window-text);}
#PageDownload QTabWidget#VideoTabWidget > QTabBar::tab:hover {background:rgba(151,163,184,70);}
"""


class PageDownload(ThemedTabPage):
    """侧栏一个入口，里面三页：视频下载、音频下载、图集下载。"""

    section_changed = pyqtSignal(str)

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        tabs = getattr(self, "tabs", None)
        current = tabs.currentWidget() if tabs is not None else None
        if current is None:
            return QSize(0, 0)
        sh = current.sizeHint()
        bar = tabs.tabBar()
        bar_h = bar.sizeHint().height() if bar is not None else 0
        width = sh.width() if sh.isValid() else 0
        height = (sh.height() if sh.isValid() else 0) + bar_h
        info = getattr(self, "_info_panel", None)
        if info is not None:
            height += max(info.height(), info.sizeHint().height())
        return QSize(max(0, width), max(0, height))

    def __init__(self):
        super().__init__()
        apply_transparent_surface(self, "PageDownload")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet(
            fmt(TAB_QSS + VIDEO_TAB_QSS)
            + _DOWNLOAD_SURFACE
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.page_video = PageVideo()
        self.page_audio = PageAudio()
        self.page_gallery = PageGallery()
        self.tabs = QTabWidget()
        self.tabs.setObjectName("VideoTabWidget")
        self.tabs.setIconSize(QSize(20, 20))
        try:
            from ui_main import install_tight_pre_dl_tab_bar
            install_tight_pre_dl_tab_bar(self.tabs)
        except Exception:
            log.exception("安装下载助手页签条失败")
        self.tabs.addTab(self.page_video, "视频下载")
        self.tabs.addTab(self.page_audio, "音频下载")
        self.tabs.addTab(self.page_gallery, "图集下载")
        try:
            from ui_main import TabPreDlBadgeHost
            self._group_badge_host = TabPreDlBadgeHost(
                self.tabs, _SECTIONS, parent=self,
            )
        except Exception:
            log.exception("安装下载助手页签角标失败")
            self._group_badge_host = None
        root.addWidget(self.tabs, 1)
        self._refresh_tabs()
        self.tabs.currentChanged.connect(lambda _i: self._refresh_tabs())
        self._build_info_area()

    def _tab_index(self, key: str) -> int:
        for i, (k, _label) in enumerate(_SECTIONS):
            if k == key:
                return i
        return -1

    def show_section(self, section: str):
        """切到视频下载 / 音频下载 / 图集下载。其它写法都回到视频下载。"""
        key = (section or "").strip()
        idx = self._tab_index(key)
        if idx < 0:
            idx = 0
        if self.tabs.currentIndex() != idx:
            self.tabs.setCurrentIndex(idx)
        else:
            self._refresh_tabs()

    def current_section(self) -> str:
        """侧栏进度按视频 / 音频 / 图集三组。"""
        idx = self.tabs.currentIndex() if self.tabs is not None else -1
        if 0 <= idx < len(_SECTIONS):
            return _SECTIONS[idx][0]
        return "video"

    def set_pre_dl_counts(self, counts: dict):
        host = getattr(self, "_group_badge_host", None)
        if host is not None:
            host.set_counts(counts or {})

    def set_batch_counts(self, counts: dict):
        host = getattr(self, "_group_badge_host", None)
        if host is not None and hasattr(host, "set_batch_counts"):
            host.set_batch_counts(counts or {})

    def set_section_title(self, section: str, title: str = ""):
        """空标题恢复默认名。角标刷新会按基准文案改回页签，所以基准一起改。"""
        key = (section or "").strip()
        idx = self._tab_index(key)
        if idx < 0:
            return
        label = (title or "").strip() or _SECTIONS[idx][1]
        host = getattr(self, "_group_badge_host", None)
        specs = getattr(host, "_specs", None) if host is not None else None
        if isinstance(specs, list) and idx < len(specs) and specs[idx][0] == key:
            if specs[idx][1] != label:
                specs[idx] = (key, label)
        if self.tabs.tabText(idx) == label:
            return
        self.tabs.setTabText(idx, label)
        bar = self.tabs.tabBar()
        refresh = getattr(bar, "_refresh_tab_layout", None) if bar is not None else None
        if callable(refresh):
            refresh()
        elif bar is not None:
            bar.updateGeometry()
            bar.update()

    def _refresh_tabs(self):
        for i, (key, _label) in enumerate(_SECTIONS):
            try:
                self.tabs.setTabIcon(i, paint_side_nav_icon(key, 20))
            except Exception:
                pass
        idx = self.tabs.currentIndex()
        first = "true" if idx == 0 else "false"
        self.tabs.setProperty("firstSelected", first)
        st = self.tabs.style()
        if st is not None:
            st.unpolish(self.tabs)
            st.polish(self.tabs)
        self.tabs.update()
        bar = self.tabs.tabBar()
        if bar is not None:
            from PyQt5.QtGui import QColor
            sel, idle = QColor(tk("text_strong")), QColor(tk("text_mut"))
            idle.setAlpha(235 if theme.is_dark else 210)
            for i in range(self.tabs.count()):
                bar.setTabTextColor(i, sel if i == idx else idle)
            try:
                bar.setDrawBase(False)
            except Exception:
                pass
        host = getattr(self, "_group_badge_host", None)
        if host is not None:
            host.reposition()
        try:
            self.section_changed.emit(self.current_section())
        except Exception:
            pass
        self._sync_info_section()
        self.updateGeometry()

    def _info_source(self, key: str):
        """这一行对应的子页。没有防重记录的类别返回 None。"""
        video = getattr(self, "page_video", None)
        gallery = getattr(self, "page_gallery", None)
        audio = getattr(self, "page_audio", None)
        page = None
        if key == "other":
            page = getattr(video, "page_other", None)
        elif key == "qishui":
            page = getattr(audio, "page_qishui", None)
        elif key == "eh":
            page = getattr(gallery, "page_eh", None)
        elif key == "hitomi":
            page = getattr(gallery, "page_hitomi", None)
        elif key == "nhentai":
            page = getattr(gallery, "page_nhentai", None)
        if page is None or getattr(page, "lbl_record_hint", None) is None:
            return None
        record_key = getattr(page, "_record_key", None)
        if record_key is not None and not str(record_key).strip():
            return None
        btn = getattr(page, "btn_records", None) or getattr(page, "btn_view_file", None)
        if btn is None:
            return None
        return page

    def _build_info_area(self):
        """页底信息。无外框。只建有防重记录的类别，显示哪几行由当前分页决定。"""
        panel = QWidget(self)
        panel.setObjectName("DownloadInfoArea")
        panel.setAttribute(Qt.WA_StyledBackground, True)
        panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        panel.setStyleSheet(
            "#DownloadInfoArea{background:rgba(148,163,184,22);border:1px solid rgba(148,163,184,54);border-radius:12px;}"
        )
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, _INFO_GAP_V, 0, _INFO_GAP_V)
        lay.setSpacing(_INFO_GAP_V)

        cat_font = QFont(panel.font())
        cat_font.setPixelSize(12)
        fm = QFontMetrics(cat_font)

        self._info_cat_labels = []
        self._info_rows = []
        other_lines = None
        for section, key, name, plat in _INFO_LINES:
            page = self._info_source(key)
            if page is None:
                log.warning("下载信息行缺少防重页 key=%s", key)
                continue
            cat_w = max(fm.horizontalAdvance(name), fm.boundingRect(name).width()) + 10
            line = ""
            if plat:
                if other_lines is None:
                    other_lines = self._other_platform_lines()
                line = other_lines.get(plat) or "已有 0条"
            row = self._make_info_row(
                section, key, name, plat, page, cat_font, cat_w, line,
            )
            lay.addWidget(row["widget"], 0)
            self._info_rows.append(row)
        btn_w = 0
        row_h = _INFO_ROW_H
        for row in self._info_rows:
            btn = row["button"]
            bfm = btn.fontMetrics()
            text = btn.text() or "记录文件"
            text_w = max(bfm.horizontalAdvance(text), bfm.boundingRect(text).width())
            # 小按钮左右各 8px 内边距，再留一截，避免「记录文件」被边框切掉
            btn_w = max(btn_w, text_w + 28, btn.sizeHint().width() + 8)
            row_h = max(row_h, btn.sizeHint().height(), btn.minimumSizeHint().height())
        for row in self._info_rows:
            btn = row["button"]
            btn.setMinimumWidth(btn_w)
            btn.setFixedWidth(btn_w)
            if row_h >= btn.sizeHint().height():
                btn.setFixedHeight(row_h)
            row["widget"].setFixedHeight(row_h)
            cat = row["category"]
            cat.setFixedHeight(row_h)
            cat.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            hint = row["hint"]
            hint.setMinimumHeight(0)
            hint.setFixedHeight(row_h)
            hint.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._info_row_h = row_h
        self._info_panel = panel
        root = self.layout()
        root.addWidget(panel, 0)
        self._restyle_info_labels()
        self._restyle_info_rows()
        self._sync_info_section()

    def _sync_info_section(self):
        """信息区只留当前分页里的防重行。行与行之间、以及整块上下，各空 10px。"""
        panel = getattr(self, "_info_panel", None)
        rows = getattr(self, "_info_rows", None)
        if panel is None or not rows:
            return
        key = self.current_section()
        n = 0
        for row in rows:
            show = row["section"] == key
            row["widget"].setVisible(show)
            if show:
                n += 1
        if n <= 0:
            panel.setFixedHeight(0)
            panel.hide()
            return
        panel.show()
        row_h = int(getattr(self, "_info_row_h", _INFO_ROW_H) or _INFO_ROW_H)
        height = _INFO_GAP_V + n * row_h + n * _INFO_GAP_V
        panel.setFixedHeight(height)

    def _make_info_row(
        self, section: str, key: str, name: str, plat: str, page,
        cat_font: QFont, cat_w: int, line: str = "",
    ) -> dict:
        row = QWidget(self)
        row.setObjectName("DownloadInfoRow")
        row.setFixedHeight(_INFO_ROW_H)
        row.setStyleSheet("#DownloadInfoRow{background:transparent;border:none;}")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(CARD_LEFT_GAP, 0, CARD_LEFT_GAP, 0)
        lay.setSpacing(8)

        sw = self._make_info_switch(page, plat)
        lay.addWidget(sw, 0, Qt.AlignVCenter)

        if plat:
            self._hook_other_record_hint(page)
            btn = apply_mini_button(QPushButton("记录文件", row))
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setToolTip("查看和编辑已下载记录")
            opener = getattr(page, "_open_records_dialog", None)
            if callable(opener):
                btn.clicked.connect(
                    lambda checked=False, p=plat, fn=opener: fn(p)
                )
            hint = _InfoHint("", row)
            hint._host = self
            hint.setFont(cat_font)
            hint.setFullText(line or "已有 0条")
        else:
            hint = page.lbl_record_hint
            btn = getattr(page, "btn_records", None) or page.btn_view_file
            self._take_widget(hint)
            self._take_widget(btn)
            btn.setText("记录文件")
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self._fit_hint_width(hint)
        lay.addWidget(btn, 0, Qt.AlignVCenter)

        cat = QLabel(name, row)
        cat.setFont(cat_font)
        cat.setFixedWidth(cat_w)
        cat.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(cat, 0, Qt.AlignVCenter)
        self._info_cat_labels.append(cat)

        hint.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        # 不传对齐，标签才会铺满剩余宽度；文字本身仍左对齐、垂直居中
        lay.addWidget(hint, 1)
        hint.show()
        btn.show()
        self._hide_record_bar(page)
        return {
            "section": section,
            "key": key,
            "plat": plat,
            "page": page,
            "widget": row,
            "switch": sw,
            "hint": hint,
            "button": btn,
            "category": cat,
        }

    @staticmethod
    def _hide_record_bar(page):
        if getattr(page, "_info_bar_hidden", False):
            return
        bar = getattr(page, "_record_bar", None)
        if bar is not None:
            bar.hide()
            bar.setMaximumHeight(0)
        page._info_bar_hidden = True

    def _fit_hint_width(self, hint):
        """防重信息按全文显示。页内省略标签会按略窄的宽度再切一刀，这里关掉。"""
        host = self

        def _need(lbl, full):
            fm = QFontMetrics(lbl.font())
            return max(fm.horizontalAdvance(full), fm.boundingRect(full).width()) + 8

        def _paint(lbl=hint):
            full = getattr(lbl, "_full", "") or ""
            need = _need(lbl, full)
            avail = lbl.width()
            if avail >= need or avail < 8:
                QLabel.setText(lbl, full)
                return
            fm = QFontMetrics(lbl.font())
            QLabel.setText(lbl, fm.elidedText(full, Qt.ElideRight, max(0, avail)))

        def _show(text, lbl=hint):
            full = text or ""
            lbl._full = full
            lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            lbl.setMinimumWidth(0)
            lbl.setMaximumWidth(16777215)
            _paint(lbl)
            host._restyle_rows_for_hint(lbl)

        hint.setFullText = lambda text, fn=_show: fn(text)
        hint._apply_elide = _paint
        full = getattr(hint, "_full", None)
        if not full:
            full = hint.text()
        _show(full)

    def _make_info_switch(self, page, plat: str = ""):
        from ui_main import SidePreDlSlot

        sw = SidePreDlSlot(parent=self, glyph="防", on_color=_RECORD_SKIP_YELLOW)
        if page is None:
            sw.setEnabled(False)
            sw.setChecked(False)
            sw.setToolTip("这一类还没有防重复下载记录")
            return sw
        on = True
        if plat:
            saved = getattr(page, "_plat_skip_saved", None) or {}
            if plat in saved:
                on = bool(saved[plat])
            else:
                fn = getattr(page, "_record_skip_enabled", None)
                if callable(fn):
                    try:
                        on = bool(fn())
                    except Exception:
                        on = True
        else:
            fn = getattr(page, "_record_skip_enabled", None)
            if callable(fn):
                try:
                    on = bool(fn())
                except Exception:
                    on = True
        tip = ""
        old = getattr(page, "sw_record_skip_bar", None) or getattr(page, "sw_record_skip", None)
        if old is not None:
            try:
                tip = old.toolTip() or ""
            except Exception:
                tip = ""
        sw.setChecked(on)
        sw.setToolTip(tip)
        if plat:
            # 每个平台自己一颗，不进整页开关列表，点一个不会带动其余
            sw._info_plat = plat
            plats = getattr(page, "_info_plat_switches", None)
            if not isinstance(plats, dict):
                plats = {}
                page._info_plat_switches = plats
            plats[plat] = sw
        else:
            bag = getattr(page, "_info_skip_switches", None)
            if not isinstance(bag, list):
                bag = []
                page._info_skip_switches = bag
            if sw not in bag:
                bag.append(sw)
            current = getattr(page, "sw_record_skip_bar", None)
            if current not in bag:
                page.sw_record_skip_bar = sw
        sw.clicked.connect(lambda _=False, p=page, s=sw: self._on_info_skip_clicked(p, s))
        return sw

    def _on_info_skip_clicked(self, page, sw):
        plat = getattr(sw, "_info_plat", "") or ""
        if plat and hasattr(page, "_on_plat_skip_toggled"):
            page._on_plat_skip_toggled(plat, sw)
            self._restyle_row_for_switch(sw)
            return
        if hasattr(page, "_on_record_skip_toggled"):
            page._on_record_skip_toggled(sw)
        else:
            from pages.page_gallery import _gallery_on_record_skip_toggled
            _gallery_on_record_skip_toggled(page, sw)
        self._restyle_page_rows(page)

    def _hook_other_record_hint(self, page):
        if getattr(page, "_info_hint_hooked", False):
            return
        orig = page._refresh_record_hint

        def wrapped(added_names=None, _orig=orig, _page=page, _host=self):
            _orig(added_names)
            _host._fill_other_platform_hints(_page)

        page._refresh_record_hint = wrapped
        page._info_hint_hooked = True

    def _fill_other_platform_hints(self, page):
        lines = self._other_platform_lines()
        for row in getattr(self, "_info_rows", ()) or ():
            if row.get("page") is not page or not row.get("plat"):
                continue
            hint = row.get("hint")
            if hint is None:
                continue
            text = lines.get(row["plat"]) or "已有 0条"
            if hasattr(hint, "setFullText"):
                hint.setFullText(text)
            else:
                hint.setText(text)
                self._restyle_row(row)

    def _other_platform_lines(self) -> dict:
        from utils.other_video_records import PLAT_ORDER, _KIND_ORDER, load_entries

        counts = {p: 0 for p in PLAT_ORDER}
        kinds = {p: {} for p in PLAT_ORDER}
        try:
            entries = load_entries()
        except Exception:
            log.exception("读取其它视频记录失败")
            entries = []
        for e in entries or []:
            if not e or e.get("suspect"):
                continue
            plat = e.get("platform") or ""
            if plat not in counts:
                continue
            counts[plat] += 1
            kind = (e.get("kind") or "").strip()
            if not kind:
                continue
            bucket = kinds[plat]
            bucket[kind] = bucket.get(kind, 0) + 1
        out = {}
        for plat in PLAT_ORDER:
            bits = ["已有 %d条" % counts[plat]]
            seen = set()
            for kind in _KIND_ORDER:
                c = kinds[plat].get(kind) or 0
                if c > 0:
                    bits.append("%s %d" % (kind, c))
                    seen.add(kind)
            for kind, c in kinds[plat].items():
                if kind not in seen and c > 0:
                    bits.append("%s %d" % (kind, c))
            out[plat] = " · ".join(bits)
        return out

    @staticmethod
    def _take_widget(widget):
        parent = widget.parentWidget()
        lay = parent.layout() if parent is not None else None
        if lay is not None:
            lay.removeWidget(widget)

    def _restyle_info_labels(self):
        color = tk("text")
        for lbl in getattr(self, "_info_cat_labels", ()) or ():
            lbl.setStyleSheet(
                f"color:{color};font-size:12px;background:transparent;border:none;"
            )

    def _restyle_info_rows(self):
        for row in getattr(self, "_info_rows", ()) or ():
            self._restyle_row(row)

    def _restyle_page_rows(self, page):
        for row in getattr(self, "_info_rows", ()) or ():
            if row.get("page") is page:
                self._restyle_row(row)

    def _restyle_rows_for_hint(self, hint):
        for row in getattr(self, "_info_rows", ()) or ():
            if row.get("hint") is hint:
                self._restyle_row(row)

    def _restyle_row_for_switch(self, sw):
        for row in getattr(self, "_info_rows", ()) or ():
            if row.get("switch") is sw:
                self._restyle_row(row)

    def _restyle_row(self, row):
        """防关：信息灰色。防开：信息用正文色，记录文件加蓝色外框。类别名不跟着变。"""
        sw = row.get("switch")
        on = False
        if sw is not None:
            try:
                on = bool(sw.isChecked())
            except Exception:
                on = False
        hint = row.get("hint")
        if hint is not None:
            color = tk("text") if on else _INFO_GRAY
            ss = (
                "color:%s;font-size:12px;background:transparent;"
                "border:none;padding:0px;"
            ) % color
            if hint.styleSheet() != ss:
                hint.setStyleSheet(ss)
        btn = row.get("button")
        if btn is None:
            return
        if on:
            qss = _info_btn_on_qss()
            if btn.styleSheet() != qss:
                btn.setStyleSheet(qss)
        elif btn.styleSheet():
            apply_mini_button(btn)

    def refresh_theme(self, *_):
        self.setStyleSheet(
            fmt(TAB_QSS + VIDEO_TAB_QSS)
            + _DOWNLOAD_SURFACE
        )
        # Each child already subscribes to theme.changed.
        self._refresh_tabs()
        self._restyle_info_labels()
        self._restyle_info_rows()
        host = getattr(self, "_group_badge_host", None)
        if host is not None:
            host.refresh_theme()
