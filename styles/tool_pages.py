"""Local styling for the assistant and utility pages. No application-wide selectors."""
from PyQt5.QtCore import Qt, QObject, QEvent, QSize
from PyQt5.QtWidgets import QWidget, QLabel, QPushButton, QFrame
from styles.side_nav_icons import paint_side_nav_icon
from styles.tool_widgets import tool_icon
from styles.style_all import theme, tk, restyle_card_frame, restyle_card_title

# Only static headings are decorated. User content, records and dialogs keep their own styles.
_HEADINGS = {
    "boot": {"目录":"folder", "程序":"boot", "网站":"marks"},
    "marks": {"整理":"marks", "导入":"download"},
    "paste": {"辅助粘贴":"paste"},
    "img_proc": {"图片缩小":"image", "图片放大":"img_proc", "四分切割":"gallery",
                 "抠图":"shot", "更多修改":"options", "输出预览":"preview"},
    "video_proc": {"视频":"video", "音频":"audio", "操作记录":"history",
                   "新建映射":"dir_link", "映射记录":"folder"},
    "voice": {"识别设置":"options", "上传音频":"audio", "转写结果":"text", "操作记录":"history"},
    "auk": {"记录":"history", "降噪":"audio", "配音":"voice", "改词":"text"},
    "points": {"计算参数":"points", "计算记录":"history"}, "media": {}, "prompt": {},
    "ratio": {"比例换算":"ratio", "金额大写":"points", "汉字速查":"text",
              "公式计算":"quick_input", "计算器":"options"},
    "text_edit": {"编辑区":"text", "操作记录":"history"},
    "yun": {"局域网主机":"yun", "本机身份":"options", "写字板":"text",
            "文件箱":"folder", "信息箱":"paste"},
    "tz_fx": {"世界时钟":"history", "汇率转换器（CNY 基准）":"tz_fx"},
    "sub_usage": {"用量":"sub_usage"},
}

_PRIMARY = {
    "boot": ("btn_all",), "marks": ("btn_add",), "paste": ("btn_save",),
    "img_proc": ("btn_save",), "points": ("btn_save",), "sub_usage": ("btn_add",),
}
_ACTIONS = {"video_proc":{"选择视频","创建映射"}, "ratio":{"转换","计算"},
            "text_edit":{"速存"}, "tz_fx":{"刷新实时汇率"}, "auk":{"生成"}}


class _TitleIcon(QLabel):
    def __init__(self, label, kind):
        super().__init__(label)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setStyleSheet("background:transparent;border:none;padding:0;margin:0;")
        size = 18 if label.maximumHeight() < 22 else 20
        self.setFixedSize(size, size)
        if kind in {"folder","text","history","preview","options","image"}:
            self.setPixmap(tool_icon(kind, size))
        else:
            self.setPixmap(paint_side_nav_icon(kind, size).pixmap(size, size))
        label.setContentsMargins(size + 6, 0, 0, 0)
        label.setMinimumHeight(min(size, label.maximumHeight()))
        label.installEventFilter(self)
        self.move(0, max(0, (label.height() - size) // 2))
        self.show()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.move(0, max(0, (obj.height() - self.height()) // 2))
        return False


class _ToolDesign(QObject):
    def __init__(self, page, key):
        super().__init__(page)
        self.key = key
        self.titles = []
        self.actions = []
        self.bars = []
        titles = _HEADINGS[key]
        for label in page.findChildren(QLabel):
            if label.window() is not page.window() or label.isHidden():
                continue
            kind = titles.get(label.text())
            if kind and (label.property("role") == "card-title" or label.font().bold()
                         or key in ("marks","yun","paste","auk")):
                self.titles.append(_TitleIcon(label, kind))
        for attr in _PRIMARY.get(key, ()):
            button = getattr(page, attr, None)
            if isinstance(button, QPushButton):
                self.actions.append(button)
        if key in _ACTIONS:
            for button in page.findChildren(QPushButton):
                if button.window() is page.window() and button.text() in _ACTIONS[key]:
                    self.actions.append(button)
        if key == "text_edit":
            self.bars.append(page.tool_tabs.tabBar())
        if key == "media":
            page.setIconSize(QSize(20, 20))
            for i, icon in enumerate(("video_proc","auk","voice")[:page.count()]):
                page.setTabIcon(i, paint_side_nav_icon(icon, 20))
        self.refresh()
        theme.changed.connect(self.refresh)

    def refresh(self, *_):
        page = self.parent()
        dark = theme.is_dark
        fg = tk("text")
        muted = "#b5becd" if dark else "#516074"
        fill = "rgba(255,255,255,18)" if dark else "rgba(33,57,96,13)"
        line = "rgba(255,255,255,32)" if dark else "rgba(33,57,96,30)"
        for icon in self.titles:
            title = icon.parentWidget()
            if title.property("role") == "card-title":
                restyle_card_title(title)
        for button in self.actions:
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(f"""
                QPushButton {{background:#0879e7; color:white; border:1px solid #0a84ff;
                    border-radius:7px; font-weight:600;}}
                QPushButton:hover {{background:#0a84ff;}}
                QPushButton:pressed {{background:#0063c4;}}
                QPushButton:disabled {{background:{fill};border-color:{line};color:{muted};}}
            """)
        for bar in self.bars:
            bar.setStyleSheet(f"""
                QTabBar {{background:transparent; border:none;}}
                QTabBar::tab {{background:{fill};color:{muted};border:1px solid transparent;
                    border-radius:8px; margin:1px 3px 3px 0;padding:5px 12px;}}
                QTabBar::tab:hover {{background:{line};color:{fg};}}
                QTabBar::tab:selected {{background:#0879e7;color:white;border-color:#0a84ff;}}
                QTabBar::tab:disabled {{background:transparent;color:{muted};}}
            """)
        if self.key == "marks":
            page.ed_search.setStyleSheet(f"""
                QLineEdit {{border:1px solid {line};border-radius:10px;background:{fill};
                    color:{fg};padding:3px 10px;min-height:23px;}}
                QLineEdit:focus {{border-color:#0a84ff;}}
            """)
        if self.key == "paste":
            for name in ("CardPasteEntry", "CardPasteWarehouse", "CardPasteClipboard"):
                card = page.findChild(QFrame, name)
                if card:
                    restyle_card_frame(card)
        if self.key == "points":
            for header in page.findChildren(QWidget, "RecordHeader"):
                header.setStyleSheet(f"#RecordHeader{{background:{fill};border:none;border-radius:7px;}}")
            for cell in page.findChildren(QLabel, "RecordHeaderCell"):
                cell.setStyleSheet(f"background:transparent;color:{muted};font-weight:600;")
            for metric in page.findChildren(QLabel, "MetricValue"):
                metric.setStyleSheet(f"background:transparent;color:{fg};font-weight:600;font-size:18px;")


def install_tool_design(page, key):
    if key in _HEADINGS and not hasattr(page, "_tool_design"):
        page._tool_design = _ToolDesign(page, key)
