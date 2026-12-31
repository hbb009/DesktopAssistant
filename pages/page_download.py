# pages/page_download.py
# 「下载助手」视频下载 / 音频下载 / 图集下载 / 无法处理。
# 页签样式与视频页相同。页底「信息」跟着当前分页走。

from PyQt5.QtCore import Qt, QSize, pyqtSignal
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSizePolicy, QLabel,
    QPushButton, QTabWidget, QMenu,
)

from styles.style_all import (
    ThemedTabPage,
    theme, fmt, tk, TAB_QSS, VIDEO_TAB_QSS, apply_transparent_surface,
    apply_mini_button, CARD_LEFT_GAP,
)
from styles.side_nav_icons import paint_side_nav_icon
from pages.download_home import DownloadHome, title_icon
from PyQt5.QtGui import QIcon
from pages.page_video import PageVideo
from pages.page_audio import PageAudio
from pages.page_gallery import PageGallery
from utils.logger import get_logger

log = get_logger(__name__)

# 下载助手视频下载不再套内层页签，九条视频流程都从这一页进入。
_SECTIONS = (
    ("home", "首页 "),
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
_INFO_GRAY = "#94a3b8"
_RECORD_SKIP_YELLOW = "#eab308"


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
    """侧栏一个入口，包含下载页和失败记录。"""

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
        if info is not None and not info.isHidden():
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
        self._record_tab_states = None
        self.tabs = QTabWidget()
        self.tabs.setObjectName("VideoTabWidget")
        self.tabs.setIconSize(QSize(20, 20))
        try:
            from ui_main import DownloadMainTabBar
            self.tabs.setTabBar(DownloadMainTabBar())
        except Exception:
            log.exception("安装下载助手页签条失败")
        self.home = DownloadHome()
        self.page_failed = self.home.failures
        self.tabs.addTab(self.home, _SECTIONS[0][1])
        self.tabs.addTab(self.page_video, "视频下载")
        self.tabs.addTab(self.page_audio, "音频下载")
        self.tabs.addTab(self.page_gallery, "图集下载")
        bar = self.tabs.tabBar()
        if hasattr(bar, "set_download_progress"):
            for page in (self.page_video, self.page_audio, self.page_gallery):
                page.nav_progress.connect(
                    lambda active, pct, color, i=self.tabs.indexOf(page):
                    bar.set_download_progress(i, active, pct)
                )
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
        self.tabs.currentChanged.connect(self._on_download_tab_changed)
        self._build_info_area()

    def install_download_controls(self, fast, mw):
        self.home.bind(fast, mw)
        self.whitelist_switch = self.home.whitelist
        self.sw_pre_dl_auto = self.home.auto

    def _tab_index(self, key: str) -> int:
        for i, (k, _label) in enumerate(_SECTIONS):
            if k == key:
                return i
        return -1

    def set_record_home_locked(self, locked):
        """仅禁用分页入口，后台下载任务仍可继续运行。"""
        bar = self.tabs.tabBar()
        if locked and self._record_tab_states is None:
            self._record_tab_states = [bar.isTabEnabled(i) for i in range(bar.count())]
            self.tabs.setCurrentWidget(self.home)
            for i in range(bar.count()):
                if self.tabs.widget(i) is not self.home:
                    bar.setTabEnabled(i, False)
        elif not locked and self._record_tab_states is not None:
            states, self._record_tab_states = self._record_tab_states, None
            for i, enabled in enumerate(states):
                bar.setTabEnabled(i, enabled)

    def _on_download_tab_changed(self, index):
        if self._record_tab_states is not None and self.tabs.widget(index) is not self.home:
            self.tabs.setCurrentWidget(self.home)
            return
        self._refresh_tabs()

    def show_section(self, section: str):
        """切到视频下载 / 音频下载 / 图集下载。其它写法都回到首页。"""
        if self._record_tab_states is not None:
            return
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

    def refresh_failures(self):
        if self.current_section() == "home":
            self.home.refresh()

    def _refresh_tabs(self):
        self.refresh_failures()
        for i, (key, _label) in enumerate(_SECTIONS):
            try:
                icon = QIcon(title_icon("home", theme.is_dark)) if key == "home" else paint_side_nav_icon(key, 20)
                self.tabs.setTabIcon(i, icon)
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
        """每个平台保留独立防重开关，同一分页共用记录入口。"""
        panel = QWidget(self)
        panel.setObjectName("DownloadInfoArea")
        panel.setAttribute(Qt.WA_StyledBackground, True)
        panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        panel.setStyleSheet(
            "#DownloadInfoArea{background:rgba(148,163,184,22);"
            "border:1px solid rgba(148,163,184,54);border-radius:10px;}"
        )
        lay = QHBoxLayout(panel)
        lay.setContentsMargins(CARD_LEFT_GAP, 6, CARD_LEFT_GAP, 6)
        lay.setSpacing(10)
        self._info_title = QLabel("防重复下载", panel)
        lay.addWidget(self._info_title)
        self._info_rows = []
        self._audio_hint = None
        for section, key, name, plat in _INFO_LINES:
            page = self._info_source(key)
            if page is None:
                log.warning("下载信息行缺少防重页 key=%s", key)
                continue
            self._hide_record_bar(page)
            group = QWidget(panel)
            pair = QHBoxLayout(group)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(3)
            sw = self._make_info_switch(page, plat)
            sw.setAccessibleName(name + " 防重复下载")
            pair.addWidget(sw)
            label = QPushButton(name, group)
            label.setCursor(Qt.PointingHandCursor)
            label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            label.clicked.connect(sw.click)
            pair.addWidget(label)
            lay.addWidget(group)
            self._info_rows.append(dict(section=section, plat=plat, page=page,
                                        widget=group, switch=sw, category=label))
            if section == "audio":
                self._audio_hint = page.lbl_record_hint

        if self._audio_hint is not None:
            self._audio_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self._audio_hint.setMinimumWidth(0)
            self._audio_hint.setFixedHeight(22)
            lay.addWidget(self._audio_hint, 1)
        lay.addStretch()
        self._records_btn = apply_mini_button(QPushButton("记录文件", panel))
        self._records_btn.clicked.connect(self._show_info_records)
        lay.addWidget(self._records_btn)
        self._info_panel = panel
        self.layout().addWidget(panel)
        self._restyle_info_rows()
        self._sync_info_section()

    def _sync_info_section(self):
        panel = getattr(self, "_info_panel", None)
        if panel is None:
            return
        key = self.current_section()
        active = [row for row in self._info_rows if row["section"] == key]
        for row in self._info_rows:
            row["widget"].setVisible(row["section"] == key)
        if self._audio_hint is not None:
            self._audio_hint.setVisible(key == "audio")
        self._records_btn.setText("记录文件 ∨" if len(active) > 1 else "记录文件")
        panel.setVisible(bool(active))

    def _show_info_records(self):
        key = self.current_section()
        rows = [row for row in self._info_rows if row["section"] == key]
        if not rows:
            return
        row = rows[0]
        if len(rows) > 1:
            # 只在打开菜单时统计视频记录，避免切换分页时反复读文件。
            lines = self._other_platform_lines() if key == "video" else {}
            btn = self._records_btn
            menu = QMenu(btn)
            bg = "#252b36" if theme.is_dark else "#ffffff"
            menu.setStyleSheet(
                f"QMenu{{background:{bg};color:{tk('text')};border:1px solid #94a3b8;padding:4px;}}"
                "QMenu::item{padding:6px 12px;border-radius:4px;}"
                "QMenu::item:selected{background:rgba(59,130,246,45);}"
            )
            actions = {}
            for item in rows:
                hint = item["page"].lbl_record_hint
                text = lines.get(item["plat"]) or hint.toolTip() or hint.text()
                text = menu.fontMetrics().elidedText(text, Qt.ElideRight, max(180, self.width() - 180))
                title = item["category"].text() + "    " + text
                actions[menu.addAction(title.replace("&", "&&"))] = item
            pos = btn.geometry().topRight()
            pos.setX(pos.x() - menu.sizeHint().width() + 1)
            pos.setY(pos.y() - menu.sizeHint().height() - 4)
            row = actions.get(menu.exec_(btn.parentWidget().mapToGlobal(pos)))
            menu.deleteLater()
            if row is None:
                return
        page = row["page"]
        if row["plat"]:
            page._open_records_dialog(row["plat"])
        else:
            (getattr(page, "btn_records", None) or page.btn_view_file).click()

    @staticmethod
    def _hide_record_bar(page):
        if getattr(page, "_info_bar_hidden", False):
            return
        bar = getattr(page, "_record_bar", None)
        if bar is not None:
            bar.hide()
            bar.setMaximumHeight(0)
        page._info_bar_hidden = True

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
            self._restyle_page_rows(page)
            return
        if hasattr(page, "_on_record_skip_toggled"):
            page._on_record_skip_toggled(sw)
        else:
            from pages.page_gallery import _gallery_on_record_skip_toggled
            _gallery_on_record_skip_toggled(page, sw)
        self._restyle_page_rows(page)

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

    def _restyle_info_rows(self):
        self._records_btn.setStyleSheet(
            f"QPushButton{{color:{tk('text')};background:rgba(127,150,180,18);"
            "border:1px solid rgba(127,150,180,105);border-radius:6px;"
            "font-size:12px;padding:0 8px;min-height:22px;}"
            "QPushButton:hover{background:rgba(59,130,246,40);border-color:#60a5fa;}"
        )
        self._info_title.setStyleSheet(
            f"color:{tk('text')};font-size:12px;font-weight:600;background:transparent;border:none;"
        )
        for row in self._info_rows:
            self._restyle_row(row)

    def _restyle_page_rows(self, page):
        for row in self._info_rows:
            if row["page"] is page:
                self._restyle_row(row)

    def _restyle_row(self, row):
        color = tk("text") if row["switch"].isChecked() else _INFO_GRAY
        row["category"].setStyleSheet(
            f"QPushButton{{color:{color};font-size:12px;background:transparent;"
            "border:none;padding:0;min-width:0;min-height:22px;}"
            "QPushButton:hover{color:#3b82f6;}"
        )
        if row["section"] == "audio":
            self._audio_hint.setStyleSheet(
                f"color:{color};font-size:12px;background:transparent;border:none;"
            )

    def refresh_theme(self, *_):
        self.setStyleSheet(
            fmt(TAB_QSS + VIDEO_TAB_QSS)
            + _DOWNLOAD_SURFACE
        )
        # Each child already subscribes to theme.changed.
        self._refresh_tabs()
        self._restyle_info_rows()
        host = getattr(self, "_group_badge_host", None)
        if host is not None:
            host.refresh_theme()
