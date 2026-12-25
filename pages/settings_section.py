# pages/settings_section.py
# 「看图器 / 文件阅读器 / 界面缩放 / 公共保存 / 数据管理 / 功能与说明」设置区。
# 原属「关于」页，现搬到「系统总览」页，抽成可复用组件。

from __future__ import annotations

import os
from typing import Dict, List

from pathlib import Path
from PyQt5.QtCore import Qt, QTimer, QEvent, QRectF, pyqtSignal, QSize
from PyQt5.QtGui import QPixmap, QPainter, QPen, QBrush, QColor
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QFileDialog, QRadioButton, QCheckBox, QButtonGroup, QSizePolicy, QAbstractButton,
    QStackedLayout, QFrame,
)

from styles.style_all import (
    PAGE_ROW_GAP,
    make_card, install_card_title, restyle_card_title, theme, tk,
    format_ui_scale, UI_SCALE_OPTIONS,
    CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP,
    apply_mini_button,
    message_box_critical,
)
from utils.app_paths import (
    user_downloads_dir,
    needs_public_save_setup, is_other_user_profile_path,
    apply_public_save_base, this_machine_downloads_dir, current_save_host, public_save_base,
    PUBLIC_SAVE_SUBDIRS, resolved_subdir_name, save_group_name, clean_subdir_name,
)
from utils.flow_layout import FlowLayout
from utils.logger import get_logger

log = get_logger(__name__)

_CK_BTN_H = 22

# 功能说明图：扫描 guides；底部圆点数=真实图片数；≥2 张时 15 秒轮播
_GUIDE_SLOTS = 12
_GUIDE_CAROUSEL_MS = 15_000
# 功能与说明卡固定高度（px）：避免跟右侧五卡对高后图区过矮、上下被裁
_GUIDE_CARD_H = 590  # 展示图区：600-10
_GUIDE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")

# 圆点配色：与粘贴助手仓库七色同源，12 点循环取色
_GUIDE_DOT_COLORS = (
    "#ef4444",  # 红
    "#f97316",  # 橙
    "#eab308",  # 黄
    "#22c55e",  # 绿
    "#06b6d4",  # 青
    "#3b82f6",  # 蓝
    "#a855f7",  # 紫
)


class _SubdirNameLabel(QLabel):
    """单行子目录名。列宽不够时省略，避免把总览两列的最小宽度顶开。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setWordWrap(False)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._elide()

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._elide()

    def fullText(self) -> str:
        return self._full

    def _elide(self):
        fm = self.fontMetrics()
        super().setText(fm.elidedText(self._full, Qt.ElideRight, max(0, self.width())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def showEvent(self, e):
        super().showEvent(e)
        self._elide()


class _FlatNameEdit(QLineEdit):
    """就地改名输入框。尺寸提示固定为 0，避免长文件名把总览列宽顶开。"""

    def sizeHint(self):
        return QSize(0, 22)

    def minimumSizeHint(self):
        return QSize(0, 22)


class _SubdirNameField(QWidget):
    """点文件夹名就地修改。平时省略显示，编辑时换成单行输入。"""

    edit_started = pyqtSignal()
    submitted = pyqtSignal(str)

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setFixedHeight(22)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点击修改文件夹名")
        self._editing = False
        self._cancel = False
        self.label = _SubdirNameLabel(text)
        self.label.setCursor(Qt.PointingHandCursor)
        self.edit = _FlatNameEdit(text)
        self.edit.setMinimumWidth(0)
        self.edit.setFixedHeight(22)
        self.edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.edit.setFrame(False)
        self.edit.hide()
        self.label.installEventFilter(self)
        self.edit.installEventFilter(self)
        self.edit.editingFinished.connect(self._on_editing_finished)
        lay = QStackedLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.label)
        lay.addWidget(self.edit)
        self._stack = lay

    def setText(self, text):
        self.label.setText(text or "")
        if not self._editing:
            self.edit.setText(self.label.fullText())

    def fullText(self) -> str:
        return self.label.fullText()

    def setPlaceholderText(self, text: str):
        self.edit.setPlaceholderText(text or "")

    def apply_styles(self, name_qss: str, edit_qss: str):
        self.label.setStyleSheet(name_qss)
        self.edit.setStyleSheet(edit_qss)
        self.label._elide()

    def eventFilter(self, obj, event):
        if (
            obj is self.label
            and event.type() == QEvent.MouseButtonPress
            and event.button() == Qt.LeftButton
        ):
            self.begin_edit()
            return True
        if (
            obj is self.edit
            and event.type() == QEvent.KeyPress
            and event.key() == Qt.Key_Escape
        ):
            self._cancel = True
            self.edit.clearFocus()
            return True
        return super().eventFilter(obj, event)

    def begin_edit(self):
        if self._editing:
            return
        self._editing = True
        self._cancel = False
        self.edit.setText(self.label.fullText())
        self._stack.setCurrentWidget(self.edit)
        self.edit.setFocus()
        self.edit.selectAll()
        self.setCursor(Qt.IBeamCursor)
        self.edit_started.emit()
        QTimer.singleShot(0, self._select_all_if_editing)

    def _select_all_if_editing(self):
        if self._editing:
            self.edit.setFocus()
            self.edit.selectAll()

    def _show_label(self):
        self._editing = False
        self._stack.setCurrentWidget(self.label)
        self.setCursor(Qt.PointingHandCursor)
        self.label._elide()

    def _on_editing_finished(self):
        if not self._editing:
            return
        cancel = self._cancel
        text = self.edit.text()
        self._cancel = False
        self._show_label()
        if not cancel:
            self.submitted.emit(text)

    def minimumSizeHint(self):
        return QSize(0, 22)


class GuidePageDot(QAbstractButton):
    """功能说明翻页圆点。

    · 槽位固定不抖布局
    · 未选中直径 7px；选中直径 12px
    · 自绘抗锯齿圆 + 主题描边
    """

    D_ON = 12   # 选中直径（px）——大点不减
    D_OFF = 7   # 未选中直径（px）——小点减 1px
    # 槽位略大于选中圆，保证可点区域；相对旧 33px 收约 30% → 中心距更紧
    SLOT = max(D_ON + 4, int(round(33 * 0.70)))  # 23

    def __init__(self, color_hex: str, parent=None):
        super().__init__(parent)
        self._color = color_hex or "#3b82f6"
        self._dim = False  # 该槽暂无图片时略淡
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(self.SLOT, self.SLOT)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")

    def set_dim(self, dim: bool):
        dim = bool(dim)
        if self._dim != dim:
            self._dim = dim
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        checked = self.isChecked()
        d = float(self.D_ON if checked else self.D_OFF)
        x = (self.width() - d) / 2.0
        y = (self.height() - d) / 2.0

        fill = QColor(self._color)
        if self._dim and not checked:
            fill.setAlpha(100)
        p.setBrush(QBrush(fill))

        is_dark = True
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            pass

        if checked:
            ring = QColor("#ffffff") if is_dark else QColor("#0f172a")
            pen = QPen(ring, 2.0)
        elif self.underMouse():
            if is_dark:
                pen = QPen(QColor(255, 255, 255, 200), 1.4)
            else:
                pen = QPen(QColor(15, 23, 42, 140), 1.4)
        else:
            if is_dark:
                pen = QPen(QColor(255, 255, 255, 60), 1.0)
            else:
                pen = QPen(QColor(15, 23, 42, 50), 1.0)
        p.setPen(pen)
        p.drawEllipse(QRectF(x, y, d, d))
        p.end()

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


def _app_root_dir() -> str:
    try:
        from utils.app_paths import app_root
        return app_root()
    except Exception:
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _guides_dir() -> str:
    """用户放置功能图：平铺在 data/ 根，图片带 guide_ 前缀（如 guide_001.jpg）。"""
    try:
        from utils.app_paths import guides_user_dir
        return guides_user_dir()
    except Exception:
        d = _app_root_dir()
        try:
            os.makedirs(os.path.join(d, "userdata"), exist_ok=True)
        except Exception:
            pass
        return os.path.join(d, "userdata")


def _guides_scan_dirs() -> List[str]:
    """扫描顺序：用户 userdata/ 根优先，其次内置 assets/guides。"""
    user_d = _guides_dir()
    dirs: List[str] = [user_d]
    try:
        from utils.app_paths import guides_bundled_dir
        bundled = guides_bundled_dir()
        if os.path.normcase(os.path.normpath(bundled)) != os.path.normcase(
            os.path.normpath(user_d)
        ):
            dirs.append(bundled)
    except Exception:
        bundled = os.path.join(_app_root_dir(), "assets", "guides")
        if os.path.isdir(bundled):
            dirs.append(bundled)
    return dirs


def _list_guide_image_paths() -> List[str]:
    """扫描功能图，按文件名排序（最多 32 张）。

    · 用户图放 data/ 根、以 guide_ 开头（如 guide_0810.jpg）
    · 内置图在 assets/guides/（0801.jpg 之类）
    · 按“去掉 guide_ 前缀后的文件名”去重，用户目录优先，可覆盖内置同名图
    """
    by_key: Dict[str, str] = {}
    user_d = _guides_dir()
    for d in _guides_scan_dirs():
        if not os.path.isdir(d):
            continue
        is_user = os.path.normcase(os.path.normpath(d)) == os.path.normcase(
            os.path.normpath(user_d)
        )
        try:
            names = os.listdir(d)
        except Exception:
            continue
        for f in names:
            low = f.lower()
            if not any(low.endswith(ext) for ext in _GUIDE_EXTS):
                continue
            if is_user:
                if not f.startswith("guide_"):
                    continue  # data/ 根只认 guide_ 开头的用户图
                key = f[len("guide_"):].lower()
            else:
                key = low
            if key in by_key:
                continue  # 用户图已占同名
            by_key[key] = os.path.join(d, f)
    files = sorted(by_key.values(), key=lambda p: os.path.basename(p).lower())
    return files[:32]


class SettingsSection(QWidget):
    """左：功能与说明；右：看图器 + 界面缩放 + 公共保存 + 数据管理。

    系统总览页用 ``install_into(left_layout, right_layout)`` 把两栏
    嵌进整页两列，使「功能与说明」与「环境信息」同列、始终等宽。
    独立使用时仍可整块挂载本控件（左右 1:1，忽略 sizeHint 干扰）。
    """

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

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mw = None
        self._theme_titles: List[QLabel] = []
        self._loading = False
        self._guide_paths: List[str] = []
        self._guide_pixmaps: Dict[int, QPixmap] = {}
        self._guide_loaded = False
        self._guide_index = 0
        self._guide_pix_full = None  # type: QPixmap | None  # 当前显示的原图
        self._guide_dots: List[GuidePageDot] = []
        self._guide_dot_group = None  # type: QButtonGroup | None
        self._installed_split = False

        # 功能说明自动轮播（≥2 张图时启用）
        self._guide_carousel = QTimer(self)
        self._guide_carousel.setSingleShot(False)
        self._guide_carousel.setInterval(_GUIDE_CAROUSEL_MS)
        self._guide_carousel.timeout.connect(self._guide_carousel_tick)

        # 左右面板：可整块挂载，也可拆进系统总览的整页两列
        self.left_panel = QWidget()
        self.left_panel.setObjectName("SettingsLeftPanel")
        self.left_panel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.left_panel.setMinimumWidth(0)
        left_col = QVBoxLayout(self.left_panel)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(PAGE_ROW_GAP)
        left_col.setAlignment(Qt.AlignTop)
        # 右栏设置卡：看图器 → 文件阅读器 → 数据管理
        # 「界面缩放」总览 take 后改挂到右列列首；「公共保存」改挂到左列热键下方
        self._public_save_card = self._build_public_save_card()
        self._scale_card = self._build_scale_card()
        self._settings_cards = [
            self._build_photo_viewer_card(),
            self._build_md_reader_card(),
            self._scale_card,
            self._public_save_card,
            self._build_data_card(),
        ]
        for card in self._settings_cards:
            left_col.addWidget(card)

        self.right_panel = QWidget()
        self.right_panel.setObjectName("SettingsRightPanel")
        self.right_panel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.right_panel.setMinimumWidth(0)
        right_col = QVBoxLayout(self.right_panel)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(PAGE_ROW_GAP)
        right_col.setAlignment(Qt.AlignTop)
        right_col.addWidget(self._build_guide_card(), 0, Qt.AlignTop)
        self.right_panel.installEventFilter(self)
        self.left_panel.installEventFilter(self)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        root.addWidget(self.right_panel, 1)
        root.addWidget(self.left_panel, 1)

        # 看图里按 / 会改 user.txt 的自适应。只在设置卡可见时低频检查，避免后台空转读盘。
        self._pv_fit_timer = QTimer(self)
        self._pv_fit_timer.setInterval(1500)
        self._pv_fit_timer.timeout.connect(self._poll_pv_auto_fit)

    def take_public_save_card(self):
        """从本栏取出「公共保存」卡，供总览挂到热键占用下方（只取一次）。"""
        card = getattr(self, "_public_save_card", None)
        if card is None:
            return None
        self._public_save_card = None
        cards = getattr(self, "_settings_cards", None)
        if isinstance(cards, list) and card in cards:
            try:
                cards.remove(card)
            except ValueError:
                pass
        lay = self.left_panel.layout() if getattr(self, "left_panel", None) is not None else None
        if lay is not None:
            lay.removeWidget(card)
        card.setParent(None)
        return card

    def take_scale_card(self):
        """取出「界面缩放」，供总览挂到右列列首（只取一次）。"""
        card = getattr(self, "_scale_card", None)
        if card is None:
            return None
        self._scale_card = None
        cards = getattr(self, "_settings_cards", None)
        if isinstance(cards, list) and card in cards:
            try:
                cards.remove(card)
            except ValueError:
                pass
        lay = self.left_panel.layout() if getattr(self, "left_panel", None) is not None else None
        if lay is not None:
            lay.removeWidget(card)
        card.setParent(None)
        return card

    def install_into(self, left_layout, right_layout):
        """把左右栏嵌进外部两列布局（与上方环境/资源监控同列对齐）。"""
        if self._installed_split:
            return
        # 从本控件 layout 中取出面板，交给外部列布局
        lay = self.layout()
        if lay is not None:
            lay.removeWidget(self.left_panel)
            lay.removeWidget(self.right_panel)
        left_layout.addWidget(self.right_panel, 0, Qt.AlignTop)
        right_layout.addWidget(self.left_panel, 0, Qt.AlignTop)
        self._installed_split = True
        # 壳控件不再占位（面板已重挂到外部列）
        self.hide()
        self.setFixedSize(0, 0)
        QTimer.singleShot(0, self._sync_guide_to_settings_height)

    # ── 对外 API ─────────────────────────────────────────────
    def set_main_window(self, mw):
        self._mw = mw

    def reload_from_prefs(self, prefs=None):
        """从主窗口内存偏好刷新控件。"""
        if prefs is None:
            prefs = getattr(self._mw, "_user_prefs", None) if self._mw is not None else None
        if not isinstance(prefs, dict):
            prefs = {}
        self._loading = True
        try:
            self._load_save_path(prefs)
            self._load_scale()
            self._load_photo_viewer(prefs)
            self._load_md_reader(prefs)
        finally:
            self._loading = False

    def restyle_theme(self):
        """主题切换后重刷本组件内联样式。"""
        for lbl in self._theme_titles:
            try:
                restyle_card_title(lbl)
            except Exception:
                pass
        self._style_path_buttons()
        self._style_subdir_rows()
        self._style_guide_placeholder()
        self._style_guide_dots()
        self._style_pv_labels()
        self._style_md_labels()
        QTimer.singleShot(0, self._sync_guide_to_settings_height)

    def _shrinkable_card(self, card):
        """窄窗时卡片随列宽收缩，不把整页最小宽度顶爆。"""
        card.setMinimumWidth(0)
        card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Maximum)
        return card

    # ── 卡片：数据管理（导出 / 导入 / 重置）──────────────────
    def _build_data_card(self):
        card = self._shrinkable_card(make_card("CardAboutInfo"))
        box = QVBoxLayout(card)
        box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        box.setSpacing(0)
        # 标题与三按钮同一行
        if hasattr(card, "setTitle"):
            try:
                card.setTitle("")
            except Exception:
                pass
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        lbl = QLabel("数据管理")
        lbl.setProperty("role", "card-title")
        restyle_card_title(lbl)
        lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._theme_titles.append(lbl)
        row.addWidget(lbl, 0, Qt.AlignVCenter)
        row.addStretch(1)
        for text, slot in (
            ("导出", self._on_export),
            ("导入", self._on_import),
            ("重置", self._on_reset),
        ):
            b = apply_mini_button(QPushButton(text))
            b.setMinimumWidth(0)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            row.addWidget(b, 0, Qt.AlignVCenter)
        box.addLayout(row)
        return card

    # ── 卡片：功能与说明（右侧）──────────────────────────────
    def _build_guide_card(self):
        card = self._shrinkable_card(make_card("CardFeatureGuide"))
        self.guide_card = card
        box = QVBoxLayout(card)
        # 展示图上下各留 6px；无标题，整卡留给说明图 + 圆点
        box.setContentsMargins(CARD_LEFT_GAP, 6, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        box.setSpacing(6)
        # 无卡片标题：整卡留给说明图 + 圆点

        self.lbl_guide_img = QLabel()
        self.lbl_guide_img.setObjectName("FeatureGuideImage")
        # 竖图等比缩放后高度常小于控件：垂直居中
        self.lbl_guide_img.setAlignment(Qt.AlignCenter)
        # 高度由右边 5 张设置卡决定，图区跟着卡片收；不要让原图像素 sizeHint 把卡撑高
        self.lbl_guide_img.setMinimumHeight(300)
        self.lbl_guide_img.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_guide_img.setScaledContents(False)
        box.addWidget(self.lbl_guide_img, 1)

        # 底部圆点：数量=真实图片数；固定一行水平排列
        self._guide_dot_host = QWidget()
        self._guide_dot_host.setObjectName("FeatureGuideDots")
        self._guide_dot_row = QHBoxLayout(self._guide_dot_host)
        self._guide_dot_row.setContentsMargins(0, 0, 0, 0)
        self._guide_dot_row.setSpacing(max(1, int(round(2 * 0.70))))
        self._guide_dot_row.addStretch(1)
        self._guide_dots = []
        self._guide_dot_group = QButtonGroup(self)
        self._guide_dot_group.setExclusive(True)
        box.addWidget(self._guide_dot_host)

        # 冷启动先出壳再扫功能图目录，避免阻塞主窗口首帧显示。
        self._style_guide_placeholder()
        QTimer.singleShot(0, self._ensure_guide_images_loaded)
        return card

    def _ensure_guide_images_loaded(self):
        if getattr(self, "_guide_loaded", False):
            return
        self._guide_loaded = True
        self._load_guide_images()
        self._rebuild_guide_dots()
        self._apply_guide_index(0)
        self._style_guide_placeholder()
        self._style_guide_dots()
        self._restart_guide_carousel()
        QTimer.singleShot(0, self._fit_guide_image)

    def _sync_pv_fit_timer(self):
        timer = getattr(self, "_pv_fit_timer", None)
        if timer is None:
            return
        panel = getattr(self, "left_panel", None)
        visible = bool(panel.isVisible()) if getattr(self, "_installed_split", False) and panel is not None else bool(self.isVisible())
        if visible:
            if not timer.isActive():
                timer.start()
                QTimer.singleShot(0, self._poll_pv_auto_fit)
        else:
            if timer.isActive():
                timer.stop()

    def _load_guide_images(self):
        """只记路径。原图大约一百多 MB，轮到哪张再读哪张。"""
        self._guide_paths = _list_guide_image_paths()
        self._guide_pixmaps = {}

    def _guide_count(self) -> int:
        return len(getattr(self, "_guide_paths", []) or [])

    def _guide_pixmap(self, idx: int) -> QPixmap:
        paths = getattr(self, "_guide_paths", []) or []
        cache = getattr(self, "_guide_pixmaps", None)
        if cache is None:
            cache = {}
            self._guide_pixmaps = cache
        if idx < 0 or idx >= len(paths):
            return QPixmap()
        pix = cache.get(idx)
        if pix is not None:
            return pix
        loaded = QPixmap(paths[idx])
        if loaded.isNull():
            loaded = QPixmap()
        cache[idx] = loaded
        return loaded

    def _rebuild_guide_dots(self):
        """按当前图片数重建底部轮播点（有几张图就几个点，单行居中）。"""
        row = getattr(self, "_guide_dot_row", None)
        group = getattr(self, "_guide_dot_group", None)
        if row is None:
            return
        while row.count():
            item = row.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                if group is not None:
                    try:
                        group.removeButton(w)
                    except Exception:
                        pass
                w.setParent(None)
                w.deleteLater()
        self._guide_dots = []
        if group is None:
            group = QButtonGroup(self)
            group.setExclusive(True)
            self._guide_dot_group = group

        row.addStretch(1)
        n = self._guide_count()
        for i in range(n):
            color = _GUIDE_DOT_COLORS[i % len(_GUIDE_DOT_COLORS)]
            d = GuidePageDot(color)
            d.setObjectName("FeatureGuideDot")
            group.addButton(d, i)
            d.clicked.connect(lambda checked=False, idx=i: self._set_guide_index(idx))
            self._guide_dots.append(d)
            row.addWidget(d)
        row.addStretch(1)
        self._style_guide_dots()

    def _guide_carousel_tick(self):
        """15 秒轮播：在有效图片间循环（跳过加载失败的空图）。"""
        n = self._guide_count()
        if n <= 1:
            self._guide_carousel.stop()
            return
        cur = int(getattr(self, "_guide_index", 0) or 0)
        nxt = cur
        for _ in range(n):
            nxt = (nxt + 1) % n
            pix = self._guide_pixmap(nxt)
            if pix is not None and not pix.isNull():
                break
        else:
            return
        self._apply_guide_index(nxt)

    def _restart_guide_carousel(self):
        """≥2 张图时启动/重置 15s 轮播；否则停止。"""
        t = getattr(self, "_guide_carousel", None)
        if t is None:
            return
        n = self._guide_count()
        if n <= 1:
            t.stop()
            return
        t.start()

    def _set_guide_index(self, idx: int):
        n = max(0, self._guide_count())
        if n <= 0:
            idx = 0
        else:
            idx = max(0, min(n - 1, int(idx)))
        if idx == self._guide_index and self._guide_pix_full is not None:
            # 仍刷新点样式，避免主题切换后状态不一致
            self._style_guide_dots()
            self._restart_guide_carousel()  # 手动点选也重计 15s
            return
        self._apply_guide_index(idx)
        self._restart_guide_carousel()

    def _apply_guide_index(self, idx: int):
        n = self._guide_count()
        if n <= 0:
            self._guide_index = 0
        else:
            self._guide_index = max(0, min(n - 1, int(idx)))
        lbl = getattr(self, "lbl_guide_img", None)
        if lbl is None:
            return

        if n == 0:
            self._guide_pix_full = None
            lbl.clear()
            guide_abs = _guides_dir()
            lbl.setText(
                "（未找到功能图）" + chr(10) + "请将图片放入：" + chr(10)
                + f"{guide_abs}" + chr(10)
                + "（文件名以 guide_ 开头，如 guide_001.jpg · "
                + "支持 jpg/png 等 · 有几张图底部就几个圆点 · ≥2 张 15 秒轮播）"
            )
        else:
            pix = self._guide_pixmap(self._guide_index)
            if pix is not None and not pix.isNull():
                self._guide_pix_full = pix
                lbl.setText("")
            else:
                self._guide_pix_full = None
                lbl.clear()
                lbl.setText(f"（第 {self._guide_index + 1} 张加载失败）")

        self._style_guide_placeholder()
        self._style_guide_dots()
        self._fit_guide_image()

    def _style_guide_dots(self):
        """同步圆点选中态（点数=真实图片数，无空槽）。"""
        for i, d in enumerate(getattr(self, "_guide_dots", []) or []):
            active = i == getattr(self, "_guide_index", 0)
            d.blockSignals(True)
            d.setChecked(active)
            d.blockSignals(False)
            if hasattr(d, "set_dim"):
                d.set_dim(False)
            d.update()

    def _style_guide_placeholder(self):
        lbl = getattr(self, "lbl_guide_img", None)
        if lbl is None:
            return
        try:
            mut = tk("text_mut")
        except Exception:
            mut = "#94a3b8"
        if self._guide_pix_full is None:
            lbl.setStyleSheet(
                f"QLabel#FeatureGuideImage{{color:{mut};font-size:12px;"
                f"background:transparent;border:none;}}"
            )
        else:
            lbl.setStyleSheet(
                "QLabel#FeatureGuideImage{background:transparent;border:none;}"
            )

    def _fit_guide_image(self):
        """功能图完整显示在卡内（等比缩放，高度方向居中，不裁切）。"""
        lbl = getattr(self, "lbl_guide_img", None)
        pix = getattr(self, "_guide_pix_full", None)
        if lbl is None:
            return
        if pix is None or pix.isNull():
            return
        w = max(40, lbl.width())
        h = max(40, lbl.height())
        scaled = pix.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        lbl.setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        try:
            self._fit_guide_image()
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_pv_fit_timer()
        self._ensure_guide_images_loaded()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_pv_fit_timer()

    def eventFilter(self, obj, event):
        # 拆列后右栏 resize 不再经过本控件，靠 filter 缩放功能图
        if obj is self.right_panel:
            if event.type() == QEvent.Resize:
                try:
                    self._fit_guide_image()
                except Exception:
                    pass
            elif event.type() == QEvent.Show:
                self._ensure_guide_images_loaded()
                if self._guide_count() >= 2 and not self._guide_carousel.isActive():
                    self._guide_carousel.start()
            elif event.type() == QEvent.Hide:
                if self._guide_carousel.isActive():
                    self._guide_carousel.stop()
        if obj is self.left_panel:
            if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
                try:
                    self._sync_guide_to_settings_height()
                except Exception:
                    pass
            elif event.type() in (QEvent.Show, QEvent.Hide):
                self._sync_pv_fit_timer()
        return super().eventFilter(obj, event)

    def _card_content_height(self, w, col_w: int) -> int:
        """单张设置卡在当前列宽下的内容高度（不用未约束 sizeHint）。"""
        if w is None:
            return 0
        if col_w > 1 and w.hasHeightForWidth():
            return max(0, int(w.heightForWidth(col_w)))
        if w.height() > 1:
            return max(0, int(w.height()))
        return max(0, int(w.sizeHint().height()))

    def _settings_stack_height(self) -> int:
        """右边 5 张设置卡 + 卡间距的总高度。

        必须按当前列宽实排。换行控件在宽度未定时 sizeHint 会偏高，
        旧逻辑再和实际高度取 max，会把「功能与说明」撑得比右边五卡高一截。
        """
        cards = [w for w in (getattr(self, "_settings_cards", None) or []) if w is not None and w.isVisible()]
        lp = getattr(self, "left_panel", None)
        lay = lp.layout() if lp is not None else None
        sp = int(lay.spacing()) if lay is not None else 8
        extra = 0
        if lay is not None:
            m = lay.contentsMargins()
            extra = int(m.top()) + int(m.bottom())
        if not cards:
            return extra
        col_w = int(lp.width()) if lp is not None and lp.width() > 1 else 0
        if lay is not None and col_w > 1 and lay.hasHeightForWidth():
            h = int(lay.heightForWidth(col_w))
            if h >= 80:
                return h
        total = extra
        for w in cards:
            total += self._card_content_height(w, col_w)
        if len(cards) > 1:
            total += sp * (len(cards) - 1)
        return total

    def _sync_guide_to_settings_height(self):
        """功能与说明用固定高度，保证图不被上下裁切。"""
        card = getattr(self, "guide_card", None)
        if card is None:
            return
        h = int(_GUIDE_CARD_H)
        if card.minimumHeight() == h and card.maximumHeight() == h:
            return
        card.setFixedHeight(h)
        card.updateGeometry()
        parent = card.parentWidget()
        if parent is not None:
            parent.updateGeometry()
        QTimer.singleShot(0, self._fit_guide_image)

    # ── 卡片：ACDSeeMini（右列最上面）────────────────────────
    def _build_photo_viewer_card(self):
        from utils.photo_viewer_cfg import DEFAULT_EXTS, PIERCE_NEXT, PIERCE_STAY

        card = self._shrinkable_card(make_card("CardPhotoViewer"))
        box = QVBoxLayout(card)
        box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        box.setSpacing(6)
        self._theme_titles.append(install_card_title(card, box, "看图器"))

        self._pv_labels: List[QLabel] = []
        self._pv_checks: Dict[str, QCheckBox] = {}
        self._pv_prev: Dict[str, str] = {}

        def _section(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self._pv_labels.append(lab)
            return lab

        box.addWidget(_section("文件关联"))
        ext_host = QWidget()
        ext_host.setMinimumWidth(0)
        ext_flow = FlowLayout(ext_host, margin=0, h_spacing=10, v_spacing=2)
        for ext in DEFAULT_EXTS:
            cb = QCheckBox("WebP" if ext == ".webp" else ext[1:].upper())
            cb.setStyleSheet("QCheckBox{background:transparent;}")
            cb.setCursor(Qt.PointingHandCursor)
            cb.setMinimumWidth(0)
            cb.toggled.connect(lambda checked, e=ext: self._on_pv_ext_toggled(e, checked))
            ext_flow.addWidget(cb)
            self._pv_checks[ext] = cb
        box.addWidget(ext_host)

        box.addWidget(_section("文件夹穿透"))
        pierce_host = QWidget()
        pierce_host.setMinimumWidth(0)
        pierce_flow = FlowLayout(pierce_host, margin=0, h_spacing=12, v_spacing=2)
        self._pv_pierce_group = QButtonGroup(self)
        self._pv_pierce_group.setExclusive(True)
        self.rb_pv_stay = QRadioButton("留在当前文件夹")
        self.rb_pv_next = QRadioButton("前往下一个文件夹")
        self.rb_pv_stay.setChecked(True)
        for rb, val in ((self.rb_pv_stay, PIERCE_STAY), (self.rb_pv_next, PIERCE_NEXT)):
            rb.setStyleSheet("QRadioButton{background:transparent;}")
            rb.setCursor(Qt.PointingHandCursor)
            rb.setMinimumWidth(0)
            self._pv_pierce_group.addButton(rb)
            pierce_flow.addWidget(rb)
            rb.toggled.connect(lambda checked, v=val: self._on_pv_pierce_toggled(checked, v))
        box.addWidget(pierce_host)

        opt_host = QWidget()
        opt_host.setMinimumWidth(0)
        opt_flow = FlowLayout(opt_host, margin=0, h_spacing=12, v_spacing=2)
        self.cb_pv_lock_scale = QCheckBox("锁定比例")
        self.cb_pv_auto_window = QCheckBox("窗口随图")
        self.cb_pv_auto_fit = QCheckBox("自适应")
        self.cb_pv_auto_fit.setChecked(True)
        for cb, slot in (
            (self.cb_pv_lock_scale, self._on_pv_lock_scale_toggled),
            (self.cb_pv_auto_window, self._on_pv_auto_window_toggled),
            (self.cb_pv_auto_fit, self._on_pv_auto_fit_toggled),
        ):
            cb.setStyleSheet("QCheckBox{background:transparent;}")
            cb.setCursor(Qt.PointingHandCursor)
            cb.setMinimumWidth(0)
            cb.toggled.connect(slot)
            opt_flow.addWidget(cb)
        box.addWidget(opt_host)

        self._pv_hk_header = QLabel("快捷键")
        self._pv_hk_header.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        box.addWidget(self._pv_hk_header)
        box.addWidget(self._build_pv_hotkey_list())

        self._pv_status = QLabel("")
        self._pv_status.setWordWrap(True)
        self._pv_status.setVisible(False)
        self._pv_labels.append(self._pv_status)
        box.addWidget(self._pv_status)
        self._style_pv_labels()
        return card

    def _style_pv_labels(self):
        try:
            mut = tk("text_mut")
            warn = tk("warn")
        except Exception:
            mut, warn = "#94a3b8", "#f59e0b"
        for lab in getattr(self, "_pv_labels", []) or []:
            if lab is getattr(self, "_pv_status", None):
                lab.setStyleSheet(
                    f"QLabel{{color:{warn};font-size:12px;"
                    f"background:transparent;border:none;}}"
                )
                continue
            weight = "600" if lab.text() in ("文件关联", "文件夹穿透") else "400"
            lab.setStyleSheet(
                f"QLabel{{color:{mut};font-size:12px;font-weight:{weight};"
                f"background:transparent;border:none;}}"
            )
        self._style_pv_hotkeys()

    def _build_pv_hotkey_list(self) -> QWidget:
        """快捷键行：左键名、右说明。对齐总览左列「速存图文」。"""
        rows = (
            ("*", "去黑边"),
            ("/", "开关自适应"),
            ("滚轮", "缩放"),
            ("←→", "翻页"),
            ("A / 退格 / PageUp", "上一张"),
            ("D / 空格 / PageDown", "下一张"),
            ("Home", "第一张"),
            ("End", "最后一张"),
            ("Del", "删除当前图片"),
            ("Esc", "退出"),
        )
        self._pv_hk_keys: List[QLabel] = []
        self._pv_hk_names: List[QLabel] = []
        host = QWidget()
        host.setMinimumWidth(0)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        for key, name in rows:
            line = QWidget()
            line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            hl = QHBoxLayout(line)
            hl.setContentsMargins(0, 2, 0, 2)
            hl.setSpacing(8)
            key_lbl = QLabel(key)
            key_lbl.setFixedWidth(248)
            key_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            name_lbl = QLabel(name)
            name_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            name_lbl.setMinimumWidth(0)
            hl.addWidget(key_lbl)
            hl.addWidget(name_lbl, 1)
            self._pv_hk_keys.append(key_lbl)
            self._pv_hk_names.append(name_lbl)
            lay.addWidget(line)
        return host

    def _style_pv_hotkeys(self):
        try:
            text = tk("text")
            mut = tk("text_mut")
            accent = tk("accent")
        except Exception:
            text, mut, accent = "#e5e7eb", "#94a3b8", "#38bdf8"
        hdr = getattr(self, "_pv_hk_header", None)
        if hdr is not None:
            hdr.setStyleSheet(
                f"QLabel{{color:{accent};font-size:13px;font-weight:700;"
                f"background:transparent;border:none;}}"
            )
        key_qss = (
            f"QLabel{{color:{mut};font-size:14px;"
            f"background:transparent;border:none;}}"
        )
        name_qss = (
            f"QLabel{{color:{text};font-size:14px;"
            f"background:transparent;border:none;}}"
        )
        for lab in getattr(self, "_pv_hk_keys", []) or []:
            lab.setStyleSheet(key_qss)
        for lab in getattr(self, "_pv_hk_names", []) or []:
            lab.setStyleSheet(name_qss)

    def _set_pv_status(self, text: str):
        lab = getattr(self, "_pv_status", None)
        if lab is None:
            return
        lab.setText(text or "")
        lab.setVisible(bool(text))

    def _load_photo_viewer(self, prefs: dict):
        from utils.photo_viewer_cfg import section_from_prefs, PIERCE_NEXT

        sec = section_from_prefs(prefs if isinstance(prefs, dict) else {})
        self._pv_prev = dict(sec.get("prev_prog") or {})
        chosen = set(sec.get("exts") or [])
        for ext, cb in self._pv_checks.items():
            cb.blockSignals(True)
            cb.setChecked(ext in chosen)
            cb.blockSignals(False)
        nxt = sec.get("pierce") == PIERCE_NEXT
        self.rb_pv_next.blockSignals(True)
        self.rb_pv_stay.blockSignals(True)
        self.rb_pv_next.setChecked(nxt)
        self.rb_pv_stay.setChecked(not nxt)
        self.rb_pv_next.blockSignals(False)
        self.rb_pv_stay.blockSignals(False)
        lock = bool(sec.get("lock_scale"))
        self.cb_pv_lock_scale.blockSignals(True)
        self.cb_pv_lock_scale.setChecked(lock)
        self.cb_pv_lock_scale.blockSignals(False)
        auto_window = bool(sec.get("auto_window"))
        self.cb_pv_auto_window.blockSignals(True)
        self.cb_pv_auto_window.setChecked(auto_window)
        self.cb_pv_auto_window.blockSignals(False)
        auto_fit = bool(sec.get("auto_fit", True))
        self.cb_pv_auto_fit.blockSignals(True)
        self.cb_pv_auto_fit.setChecked(auto_fit)
        self.cb_pv_auto_fit.blockSignals(False)
        # 启动时只恢复界面；关联只在用户点勾选时写，避免每次启动跑 PowerShell。

    def _checked_pv_exts(self) -> List[str]:
        from utils.photo_viewer_cfg import DEFAULT_EXTS
        return [ext for ext in DEFAULT_EXTS if self._pv_checks[ext].isChecked()]

    def _write_photo_viewer_prefs(self):
        if self._mw is None:
            return
        from utils.user_prefs import save_user_prefs, default_prefs
        from utils.photo_viewer_cfg import PIERCE_NEXT

        cur = getattr(self._mw, "_user_prefs", None)
        if not isinstance(cur, dict):
            cur = default_prefs()
            self._mw._user_prefs = cur
        cur["photo_viewer"] = {
            "exts": self._checked_pv_exts(),
            "pierce": PIERCE_NEXT if self.rb_pv_next.isChecked() else "stay",
            "lock_scale": self.cb_pv_lock_scale.isChecked(),
            "auto_window": self.cb_pv_auto_window.isChecked(),
            "auto_fit": self.cb_pv_auto_fit.isChecked(),
            "prev_prog": dict(getattr(self, "_pv_prev", {}) or {}),
        }
        save_user_prefs(cur)

    def _persist_photo_viewer(self):
        if self._loading or self._mw is None:
            return
        try:
            self._write_photo_viewer_prefs()
        except Exception:
            log.exception("保存看图设置失败")

    def _on_pv_ext_toggled(self, ext: str, checked: bool):
        if self._loading:
            return
        from utils.photo_viewer_cfg import associate_ext, unassociate_ext

        prev = getattr(self, "_pv_prev", None)
        if not isinstance(prev, dict):
            prev = {}
            self._pv_prev = prev
        try:
            warning = ""
            if checked:
                warning = associate_ext(ext, prev)
            else:
                unassociate_ext(ext, prev)
        except Exception as ex:
            log.exception("切换看图文件关联失败 ext=%s", ext)
            cb = self._pv_checks.get(ext)
            if cb is not None:
                cb.blockSignals(True)
                cb.setChecked(not checked)
                cb.blockSignals(False)
            self._set_pv_status("文件关联没有写上：" + str(ex))
            return
        self._set_pv_status(warning)
        self._persist_photo_viewer()

    def _on_pv_pierce_toggled(self, checked: bool, _value: str):
        if not checked or self._loading:
            return
        self._persist_photo_viewer()

    def _on_pv_lock_scale_toggled(self, _checked: bool):
        if self._loading:
            return
        self._persist_photo_viewer()

    def _on_pv_auto_window_toggled(self, _checked: bool):
        if self._loading:
            return
        self._persist_photo_viewer()

    def _on_pv_auto_fit_toggled(self, _checked: bool):
        if self._loading:
            return
        self._persist_photo_viewer()

    def _remember_pv_auto_fit(self, on: bool) -> None:
        mw = getattr(self, "_mw", None)
        if mw is None:
            return
        cur = getattr(mw, "_user_prefs", None)
        if not isinstance(cur, dict):
            return
        pv = cur.get("photo_viewer")
        if not isinstance(pv, dict):
            pv = {}
            cur["photo_viewer"] = pv
        pv["auto_fit"] = bool(on)

    def apply_auto_fit_from_disk_value(self, on: bool) -> None:
        """按磁盘上的自适应改勾选。不发 toggled，避免再写一遍文件。"""
        if getattr(self, "_loading", False):
            return
        cb = getattr(self, "cb_pv_auto_fit", None)
        if cb is None:
            return
        on = bool(on)
        if cb.isChecked() != on:
            cb.blockSignals(True)
            cb.setChecked(on)
            cb.blockSignals(False)
        self._remember_pv_auto_fit(on)
        # 勾选已经跟上磁盘。再点这一下是新的选择，不能被刚才的 / 盖掉。
        try:
            from utils.photo_viewer_cfg import note_saved_auto_fit
            note_saved_auto_fit(on)
        except Exception:
            pass

    def _poll_pv_auto_fit(self) -> None:
        if getattr(self, "_loading", False):
            return
        cb = getattr(self, "cb_pv_auto_fit", None)
        if cb is None:
            return
        try:
            from utils.photo_viewer_cfg import read_auto_fit
            on = bool(read_auto_fit())
        except Exception:
            return
        mem = None
        mw = getattr(self, "_mw", None)
        cur = getattr(mw, "_user_prefs", None) if mw is not None else None
        if isinstance(cur, dict) and isinstance(cur.get("photo_viewer"), dict):
            mem = bool(cur["photo_viewer"].get("auto_fit", True))
        if cb.isChecked() == on and mem == on:
            return
        self.apply_auto_fit_from_disk_value(on)

    # ── 卡片：文件阅读器（紧挨 ACDSeeMini 下面）──────────
    def _build_md_reader_card(self):
        from ui_main import SideToggleSwitch
        from utils.md_reader_cfg import EXT_GROUPS

        card = self._shrinkable_card(make_card("CardMdReader"))
        box = QVBoxLayout(card)
        box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        box.setSpacing(6)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self._theme_titles.append(install_card_title(card, title_row, "阅读器", gap=0))
        title_row.addStretch(1)
        self.btn_md_open = apply_mini_button(QPushButton("打开文件"))
        self.btn_md_open.clicked.connect(self._open_md_reader)
        title_row.addWidget(self.btn_md_open, 0, Qt.AlignVCenter)
        box.addLayout(title_row)

        self._md_labels: List[QLabel] = []
        self._md_names: List[QLabel] = []
        self._md_switches: Dict[str, SideToggleSwitch] = {}
        self._md_group_exts: Dict[str, tuple] = {}
        self._md_prev: Dict[str, str] = {}

        sec = QLabel("文件关联")
        sec.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._md_labels.append(sec)
        box.addWidget(sec)

        for label, exts in EXT_GROUPS:
            line = QWidget()
            line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 2, 0, 2)
            row.setSpacing(8)
            name = QLabel(label)
            name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            name.setMinimumWidth(0)
            self._md_names.append(name)
            sw = SideToggleSwitch(on_color="#7AA2FF", parent=card)
            sw.setChecked(False)
            sw.clicked.connect(lambda *args, name=label: self._on_md_ext_clicked(name))
            self._md_switches[label] = sw
            self._md_group_exts[label] = tuple(exts)
            row.addWidget(name, 1)
            row.addWidget(sw, 0, Qt.AlignVCenter)
            box.addWidget(line)

        hint = QLabel("打开后，这类文件双击用阅读器打开。")
        hint.setWordWrap(True)
        self._md_labels.append(hint)
        box.addWidget(hint)

        self._md_status = QLabel("")
        self._md_status.setWordWrap(True)
        self._md_status.setVisible(False)
        self._md_labels.append(self._md_status)
        box.addWidget(self._md_status)
        self._style_md_labels()
        return card

    def _style_md_labels(self):
        try:
            text = tk("text")
            mut = tk("text_mut")
            warn = tk("warn")
        except Exception:
            text, mut, warn = "#e5e7eb", "#94a3b8", "#f59e0b"
        for lab in getattr(self, "_md_labels", []) or []:
            if lab is getattr(self, "_md_status", None):
                lab.setStyleSheet(
                    f"QLabel{{color:{warn};font-size:12px;"
                    f"background:transparent;border:none;}}"
                )
                continue
            weight = "600" if lab.text() == "文件关联" else "400"
            lab.setStyleSheet(
                f"QLabel{{color:{mut};font-size:12px;font-weight:{weight};"
                f"background:transparent;border:none;}}"
            )
        name_qss = (
            f"QLabel{{color:{text};font-size:14px;"
            f"background:transparent;border:none;}}"
        )
        for lab in getattr(self, "_md_names", []) or []:
            lab.setStyleSheet(name_qss)

    def _set_md_status(self, text: str):
        lab = getattr(self, "_md_status", None)
        if lab is None:
            return
        lab.setText(text or "")
        lab.setVisible(bool(text))

    def _open_md_reader(self):
        from utils.md_reader_cfg import launch_reader

        try:
            launch_reader()
        except OSError as exc:
            log.exception("打开阅读器失败")
            self._set_md_status(f"打开阅读器失败（{exc}）")

    def _load_md_reader(self, prefs: dict):
        from utils.md_reader_cfg import DEFAULT_EXTS, is_ours, section_from_prefs

        sec = section_from_prefs(prefs if isinstance(prefs, dict) else {})
        self._md_prev = dict(sec.get("prev_prog") or {})
        chosen = set(sec.get("exts") or [])
        for label, exts in self._md_group_exts.items():
            sw = self._md_switches[label]
            sw.setChecked(any(ext in chosen for ext in exts))
        # 恢复用户的选择，同时检查 Windows 是否仍将这些文件交给阅读器。
        self._md_blocked = [ext for ext in DEFAULT_EXTS if ext in chosen and not is_ours(ext)]
        missing = "、".join(self._md_blocked)
        self._set_md_status(f"关联尚未生效（{missing}）" if missing else "")

    def _checked_md_exts(self) -> List[str]:
        out: List[str] = []
        for label, exts in self._md_group_exts.items():
            sw = self._md_switches.get(label)
            if sw is not None and sw.isChecked():
                out.extend(exts)
        return out

    def _write_md_reader_prefs(self):
        if self._mw is None:
            return
        from utils.user_prefs import save_user_prefs, default_prefs

        cur = getattr(self._mw, "_user_prefs", None)
        if not isinstance(cur, dict):
            cur = default_prefs()
            self._mw._user_prefs = cur
        cur["md_reader"] = {
            "exts": self._checked_md_exts(),
            "prev_prog": dict(getattr(self, "_md_prev", {}) or {}),
            "assoc_blocked": list(getattr(self, "_md_blocked", []) or []),
        }
        if hasattr(self._mw, "_queue_user_prefs"):
            self._mw._queue_user_prefs()
        else:
            save_user_prefs(cur)

    def _persist_md_reader(self):
        if self._loading or self._mw is None:
            return
        try:
            self._write_md_reader_prefs()
        except Exception:
            log.exception("保存文件阅读器设置失败")

    def _on_md_ext_clicked(self, label: str):
        if self._loading:
            return
        from utils.md_reader_cfg import associate_exts, is_ours, summarize_notes, unassociate_ext

        exts = tuple(self._md_group_exts.get(label) or ())
        sw = self._md_switches.get(label)
        checked = bool(sw.isChecked()) if sw is not None else False
        prev = getattr(self, "_md_prev", None)
        if not isinstance(prev, dict):
            prev = {}
            self._md_prev = prev
        notes: List[str] = []
        blocked = [e for e in (getattr(self, "_md_blocked", None) or []) if e not in exts]
        try:
            if checked:
                notes = associate_exts(exts, prev, interactive=True)
            else:
                for ext in exts:
                    unassociate_ext(ext, prev, interactive=True)
        except Exception as ex:
            log.exception("切换文件阅读器关联失败 label=%s", label)
            if sw is not None:
                sw.setChecked(not checked)
            msg = (str(ex).strip().splitlines() or ["设置文件关联失败"])[0]
            if "受系统保护" in msg:
                self._set_md_status(msg)
            else:
                self._set_md_status("文件关联没有写上：" + msg)
            return
        if checked:
            blocked.extend(ext for ext in exts if not is_ours(ext))
        self._md_blocked = blocked
        status = summarize_notes(notes)
        if checked and any(ext in blocked for ext in exts):
            status = ("系统保护拦截，关联未生效。" + status).strip()
        self._set_md_status(status)
        self._persist_md_reader()

    # ── 卡片：界面缩放 ───────────────────────────────────────
    def _build_scale_card(self):
        card = self._shrinkable_card(make_card("CardAboutScale"))
        box = QVBoxLayout(card)
        box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        self._theme_titles.append(install_card_title(card, box, "界面缩放"))

        hint = QLabel("整站缩放 · 切换倍数后自动重启应用")
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f"QLabel{{color:{tk('text_mut')};font-size:12px;"
            f"background:transparent;border:none;}}"
        )
        box.addWidget(hint)

        scale_host = QWidget()
        scale_host.setMinimumWidth(0)
        scale_row = FlowLayout(scale_host, margin=0, h_spacing=12, v_spacing=4)
        self._scale_group = QButtonGroup(self)
        self._scale_group.setExclusive(True)
        self._scale_radios: Dict[float, QRadioButton] = {}
        for opt in UI_SCALE_OPTIONS:
            rb = QRadioButton(format_ui_scale(opt))
            rb.setStyleSheet("QRadioButton{background:transparent;}")
            rb.setCursor(Qt.PointingHandCursor)
            rb.setMinimumWidth(0)
            self._scale_group.addButton(rb)
            scale_row.addWidget(rb)
            self._scale_radios[float(opt)] = rb
            rb.toggled.connect(
                lambda checked, s=float(opt): self._on_scale_toggled(checked, s)
            )
        box.addWidget(scale_host)
        return card

    def _load_scale(self):
        cur = 1.0
        if self._mw is not None and hasattr(self._mw, "_read_active_qt_scale"):
            try:
                cur = float(self._mw._read_active_qt_scale())
            except Exception:
                cur = 1.0
        for opt, rb in self._scale_radios.items():
            rb.blockSignals(True)
            rb.setChecked(abs(float(opt) - cur) < 1e-6)
            rb.blockSignals(False)
        if not any(rb.isChecked() for rb in self._scale_radios.values()):
            nearest = min(UI_SCALE_OPTIONS, key=lambda x: abs(x - cur))
            self._scale_radios[float(nearest)].blockSignals(True)
            self._scale_radios[float(nearest)].setChecked(True)
            self._scale_radios[float(nearest)].blockSignals(False)

    def _on_scale_toggled(self, checked: bool, s: float):
        if not checked or self._loading or self._mw is None:
            return
        try:
            cur = float(self._mw._read_active_qt_scale())
        except Exception:
            cur = 1.0
        if abs(float(s) - cur) < 1e-6:
            return
        try:
            self._mw._apply_ui_scale(s, from_prefs=False, save=True, restart=True)
        except Exception:
            log.exception("切换界面缩放失败")


    # ── 卡片：公共保存 ────────────────────────────────────────
    def _build_public_save_card(self):
        card = self._shrinkable_card(make_card("CardPublicSave"))
        box = QVBoxLayout(card)
        box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        self._theme_titles.append(install_card_title(card, box, "公共保存"))

        from styles.tool_widgets import tool_icon
        box.setSpacing(10)

        self.save_location = QFrame()
        self.save_location.setObjectName("SaveLocation")
        save_row = QHBoxLayout(self.save_location)
        save_row.setContentsMargins(11, 9, 9, 9)
        save_row.setSpacing(8)
        folder = QLabel()
        folder.setPixmap(tool_icon("folder", 24, tint="#2196ed"))
        save_row.addWidget(folder)
        self.save_edit = QLineEdit()
        self.save_edit.setAccessibleName("公共保存目录")
        self.save_edit.setPlaceholderText("系统下载目录")
        self.save_edit.setMinimumWidth(0)
        self.save_edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.save_edit.editingFinished.connect(self._finish_path_edit)
        self.save_edit.textChanged.connect(self.save_edit.setToolTip)
        save_row.addWidget(self.save_edit, 1)
        self.btn_browse = QPushButton("选择…")
        self.btn_browse.setCursor(Qt.PointingHandCursor)
        self.btn_browse.clicked.connect(self._browse_save_dir)
        save_row.addWidget(self.btn_browse)
        box.addWidget(self.save_location)

        self.save_switch = QFrame()
        self.save_switch.setObjectName("SaveSwitch")
        switch = QHBoxLayout(self.save_switch)
        switch.setContentsMargins(3, 3, 3, 3)
        switch.setSpacing(3)
        self.save_choices = QButtonGroup(self)
        self.save_buttons = {}
        for mode, label in (("flat", "A   直接保存"), ("grouped", "B   分类保存")):
            segment = QPushButton(label)
            segment.setCheckable(True)
            segment.setCursor(Qt.PointingHandCursor)
            segment.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            segment.setMinimumWidth(0)
            segment.setFixedHeight(31)
            self.save_choices.addButton(segment)
            self.save_buttons[mode] = segment
            segment.clicked.connect(lambda checked, key=mode: self._choose_save_mode(key))
            switch.addWidget(segment, 1)
        box.addWidget(self.save_switch)
        self.group_note = QLabel("选 B 可点击右侧改名，已有文件不移动。")
        self.group_note.setToolTip(self.group_note.text())
        self._subdir_err = QLabel()
        self.save_feedback = QStackedLayout()
        for label in (self.group_note, self._subdir_err):
            label.setTextFormat(Qt.PlainText)
            label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            label.setWordWrap(False)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            label.setMinimumWidth(0)
            label.setFixedHeight(20)
            self.save_feedback.addWidget(label)
        box.addLayout(self.save_feedback)

        self.group_panel = QFrame()
        self.group_panel.setObjectName("SaveGroups")
        rows = QVBoxLayout(self.group_panel)
        rows.setContentsMargins(12, 2, 12, 2)
        rows.setSpacing(0)
        self.group_edits = {}
        for key, title in (("Image", "图片"), ("Video", "视频与录屏"),
                           ("Audio", "音频"), ("Gallery", "图集")):
            if self.group_edits:
                divider = QFrame()
                divider.setObjectName("GroupDivider")
                divider.setFixedHeight(1)
                rows.addWidget(divider)
            row = QHBoxLayout()
            row.setContentsMargins(0, 10, 0, 10)
            row.setSpacing(9)
            icon = QLabel()
            icon.setPixmap(tool_icon(key.lower(), 25))
            row.addWidget(icon)
            label = QLabel(title)
            label.setFixedWidth(72)
            row.addWidget(label)
            row.addSpacing(4)
            field = QLineEdit()
            field.setAccessibleName(title + "子目录名")
            field.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            field.setMinimumWidth(0)
            field.setFixedHeight(32)
            field.setPlaceholderText(key)
            field.editingFinished.connect(lambda group=key: self._commit_group_name(group))
            field.textEdited.connect(self._clear_subdir_err)
            field.textChanged.connect(field.setToolTip)
            label.setBuddy(field)
            self.group_edits[key] = field
            row.addWidget(field, 1)
            rows.addLayout(row)
        box.addWidget(self.group_panel)

        # 每个功能一行：功能名 + 当前文件夹名。点文件夹名就地修改。
        self._subdir_feat_labels: List[QLabel] = []
        self._subdir_name_labels: List[tuple] = []
        self.save_names = QWidget()
        names_box = QVBoxLayout(self.save_names)
        names_box.setContentsMargins(0, 2, 0, 0)
        names_box.setSpacing(2)
        for row in PUBLIC_SAVE_SUBDIRS:
            section, sub_key, default, label = row[0], row[1], row[2], row[3]
            line_w = QWidget()
            line_w.setObjectName("PubSaveRow")
            line_w.setStyleSheet("#PubSaveRow{background:transparent;}")
            line_w.setMinimumWidth(0)
            line_w.setFixedHeight(22)
            line_w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            line = QHBoxLayout(line_w)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            feat = QLabel(label)
            feat.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            feat.setFixedWidth(84)
            name = _SubdirNameField(default)
            name.setPlaceholderText(default)
            name.edit_started.connect(self._clear_subdir_err)
            name.submitted.connect(
                lambda text, s=section, k=sub_key, d=default, lab=label, field=name:
                self._commit_subdir_name(s, k, d, lab, field, text)
            )
            line.addWidget(feat, 0)
            line.addWidget(name, 1)
            names_box.addWidget(line_w)
            self._subdir_feat_labels.append(feat)
            self._subdir_name_labels.append((section, sub_key, default, label, name))
        box.addWidget(self.save_names)
        self.save_names.hide()
        self._show_save_mode(None)

        self._style_path_buttons()
        self._style_subdir_rows()
        return card

    def _show_save_mode(self, mode):
        self._save_mode = mode
        self.save_choices.setExclusive(False)
        for key, radio in self.save_buttons.items():
            radio.setChecked(key == mode)
        self.save_choices.setExclusive(True)
        self.group_panel.setEnabled(mode == "grouped")
        self.save_names.setEnabled(mode == "separate")
        self._clear_subdir_err()

    def _finish_path_edit(self):
        if self._loading or not self.save_edit.isModified():
            return
        self.save_edit.setModified(False)
        if self._save_mode is not None:
            self._persist_now()

    def _choose_save_mode(self, mode):
        self._show_save_mode(mode)
        self._persist_now()

    def _commit_group_name(self, group):
        field = self.group_edits[group]
        if self._loading or self._save_mode != "grouped" or not field.isModified():
            return
        field.setModified(False)
        prefs = self._mw._user_prefs
        previous = save_group_name(prefs, group)
        name = clean_subdir_name(field.text())
        if not name or Path(name).is_reserved():
            field.setText(previous)
            self._show_subdir_err("请填写有效的文件夹名，不能留空或包含路径。")
            return
        if any(name.casefold() == save_group_name(prefs, other).casefold()
               for other in self.group_edits if other != group):
            field.setText(previous)
            self._show_subdir_err("各分类的目录名不能重复。")
            return
        field.setText(name)
        if name != previous:
            self._persist_now(group_change=(group, name))

    def _style_subdir_rows(self):
        try:
            mut = tk("text_mut")
            text = tk("text")
            hover = tk("accent_hover")
            err_c = tk("err")
        except Exception:
            mut, text, hover, err_c = "#94a3b8", "#e2e8f0", "#60a5fa", "#ef4444"
        feat_qss = (
            f"QLabel{{color:{mut};font-size:12px;font-weight:600;"
            f"background:transparent;border:none;}}"
        )
        name_qss = (
            f"QLabel{{color:{text};font-size:12px;"
            f"background:transparent;border:none;}}"
            f"QLabel:hover{{color:{hover};}}"
        )
        edit_qss = (
            f"QLineEdit, QLineEdit:focus{{color:{text};font-size:12px;"
            f"padding:0;margin:0;background:transparent;"
            f"border:none;border-radius:0;outline:none;}}"
        )
        for lab in getattr(self, "_subdir_feat_labels", []) or []:
            lab.setStyleSheet(feat_qss)
        for _section, _sub, _default, _label, lab in getattr(self, "_subdir_name_labels", []) or []:
            lab.apply_styles(name_qss, edit_qss)
        err = getattr(self, "_subdir_err", None)
        if err is not None:
            err.setStyleSheet(
                f"QLabel{{color:{err_c};font-size:12px;"
                f"background:transparent;border:none;}}"
            )

    def _refresh_subdir_names(self, prefs=None):
        """按当前配置刷新每个功能的文件夹名。"""
        rows = getattr(self, "_subdir_name_labels", None) or []
        if not rows:
            return
        if prefs is None:
            prefs = getattr(self._mw, "_user_prefs", None) if self._mw is not None else {}
        if not isinstance(prefs, dict):
            prefs = {}
        for section, sub_key, default, _label, lab in rows:
            name = resolved_subdir_name(prefs, section, sub_key, default)
            lab.setText(name)
            tip = "点击修改文件夹名"
            if name != default:
                tip = f"{name}（出厂名 {default}）\n{tip}"
            lab.setToolTip(tip)

    def _clear_subdir_err(self):
        err = getattr(self, "_subdir_err", None)
        if err is None:
            return
        err.clear()
        self.save_feedback.setCurrentWidget(self.group_note)

    def _show_subdir_err(self, text: str, field=None):
        err = getattr(self, "_subdir_err", None)
        if err is not None:
            err.setText(text)
            err.setToolTip(text)
            self.save_feedback.setCurrentWidget(err)
        if field is not None:
            field.setToolTip(text)


    def _style_path_buttons(self):
        dark = theme.is_dark
        ink, muted = tk("text"), tk("text_mut")
        fill = "rgba(255,255,255,13)" if dark else "rgba(255,255,255,195)"
        edge = "rgba(255,255,255,27)" if dark else "rgba(35,42,57,27)"
        track = "rgba(0,0,0,54)" if dark else "rgba(30,38,60,20)"
        input_bg = "rgba(0,0,0,37)" if dark else "rgba(40,50,70,10)"
        accent = "#0a84ff" if dark else "#007aff"
        common = f"""
            QFrame#SaveLocation, QFrame#SaveGroups {{
                background:{fill};border:1px solid {edge};border-radius:12px;
            }}
            QFrame#GroupDivider {{background:{edge};border:none;}}
            QLabel {{color:{ink};font-size:13px;background:transparent;border:none;}}
            QLineEdit {{background:{input_bg};color:{ink};font-size:13px;
                border:1px solid transparent;border-radius:7px;padding:0 9px;}}
            QLineEdit:hover {{border-color:{edge};}}
            QLineEdit:focus {{border-color:{accent};background:{fill};}}
        """
        self.group_panel.setStyleSheet(common + f"""
            QLabel:disabled, QLineEdit:disabled {{color:{muted};}}
            QLineEdit:disabled {{border-color:transparent;background:transparent;}}
        """)
        self.save_location.setStyleSheet(common + f"""
            QFrame#SaveLocation QLineEdit {{background:transparent;padding:0 4px;min-height:28px;}}
            QPushButton {{color:{ink};font-size:12px;font-weight:500;background:{fill};
                border:1px solid {edge};border-radius:7px;min-height:26px;padding:0 10px;}}
            QPushButton:hover {{border-color:{accent};}}
            QPushButton:pressed {{background:{accent};color:white;}}
        """)
        self.save_switch.setStyleSheet(f"""
            QFrame#SaveSwitch {{background:{track};border:none;border-radius:10px;}}
            QPushButton {{background:transparent;border:none;border-radius:8px;
                padding:0;color:{ink};font-weight:500;font-size:13px;}}
            QPushButton:hover {{background:{fill};}}
            QPushButton:checked {{background:{accent};color:white;font-weight:600;}}
        """)
        self.group_note.setStyleSheet(f"color:{muted};background:transparent;border:none;font-size:12px;padding:0 3px;")

    def _load_save_path(self, prefs: dict):
        mode = prefs.get("save_folder_mode", "separate")
        if needs_public_save_setup(prefs):
            mode = None
        elif mode not in self.save_buttons:
            mode = "separate"
        for group, field in self.group_edits.items():
            field.setText(save_group_name(prefs, group))
        # 旧版自定义配置仅在载入时决定是否展示，切换 A/B 不重排卡片。
        self.save_names.setVisible(mode == "separate")
        self._show_save_mode(mode)
        self.save_edit.setText(public_save_base(prefs).replace(chr(92), "/"))
        self._refresh_subdir_names(prefs)

    def _browse_save_dir(self):
        start = self.save_edit.text().strip() or user_downloads_dir() or os.path.expanduser("~")
        p = QFileDialog.getExistingDirectory(self._data_dialog_parent(), "选择公共保存目录", start)
        if p:
            self.save_edit.setText(p.replace("\\", "/"))
            if self._save_mode is not None:
                self._persist_now()

    def _commit_subdir_name(self, section, sub_key, default, label, field, raw):
        """点某一行的文件夹名改完后保存。只动这一行，规则与原先整表保存相同。"""
        from utils.app_paths import (
            PUBLIC_SAVE_SUBDIRS, clean_subdir_name, resolved_subdir_name,
            subdir_storage_key,
        )

        cleaned = clean_subdir_name(raw)
        if not cleaned:
            self._show_subdir_err(
                f"「{label}」的目录名不能为空，也不能包含 \\ / : * ? \" < > |",
                field,
            )
            return
        if self._mw is None:
            self._show_subdir_err("设置还没接上主窗口", field)
            return
        cur = getattr(self._mw, "_user_prefs", None)
        if not isinstance(cur, dict):
            self._show_subdir_err("读不到当前配置", field)
            return
        old_names = cur.get("save_subdir_names") if isinstance(cur.get("save_subdir_names"), dict) else {}
        target = subdir_storage_key(section, sub_key)
        current = resolved_subdir_name(
            {"save_subdir_names": old_names}, section, sub_key, default
        )
        if cleaned == current:
            field.setText(current)
            self._clear_subdir_err()
            return

        names = {}
        seen = {}
        rows = []
        for row in PUBLIC_SAVE_SUBDIRS:
            sec, sk, dflt, lab = row[0], row[1], row[2], row[3]
            key = subdir_storage_key(sec, sk)
            name = cleaned if key == target else resolved_subdir_name(
                {"save_subdir_names": old_names}, sec, sk, dflt
            )
            fold = name.casefold()
            if fold in seen:
                self._show_subdir_err(
                    f"「{lab}」和「{seen[fold]}」不能用同一个目录名",
                    field,
                )
                return
            seen[fold] = lab
            names[key] = name
            rows.append((sec, sk, dflt, lab, key))

        base = (self.save_edit.text() or "").strip()
        if base and os.path.isdir(base):
            moves = []
            leaving = set()
            planned = []
            for sec, sk, dflt, lab, key in rows:
                old = resolved_subdir_name(
                    {"save_subdir_names": old_names}, sec, sk, dflt
                )
                new = names[key]
                if old == new:
                    continue
                old_dir = os.path.join(base, old)
                new_dir = os.path.join(base, new)
                planned.append((old_dir, new_dir, lab))
                if os.path.isdir(old_dir):
                    leaving.add(os.path.normcase(os.path.abspath(old_dir)))
            for old_dir, new_dir, lab in planned:
                if not os.path.isdir(old_dir):
                    continue
                if os.path.normcase(os.path.abspath(old_dir)) == os.path.normcase(os.path.abspath(new_dir)):
                    continue
                if os.path.exists(new_dir) and os.path.normcase(os.path.abspath(new_dir)) not in leaving:
                    self._show_subdir_err(
                        f"「{lab}」要改成的 {os.path.basename(new_dir)} 已经存在，没有改名",
                        field,
                    )
                    return
                moves.append((old_dir, new_dir))
            temps = []
            try:
                for old_dir, new_dir in moves:
                    tmp = old_dir + ".__renaming"
                    n = 1
                    while os.path.exists(tmp):
                        tmp = old_dir + ".__renaming%d" % n
                        n += 1
                    os.rename(old_dir, tmp)
                    temps.append((tmp, new_dir, old_dir))
                for tmp, new_dir, _old_dir in temps:
                    os.rename(tmp, new_dir)
            except Exception as exc:
                for tmp, new_dir, old_dir in reversed(temps):
                    try:
                        if os.path.isdir(new_dir) and not os.path.exists(old_dir):
                            os.rename(new_dir, old_dir)
                        elif os.path.isdir(tmp) and not os.path.exists(old_dir):
                            os.rename(tmp, old_dir)
                    except Exception:
                        log.exception("回滚子目录改名失败")
                log.exception("重命名子目录失败")
                self._show_subdir_err("改名没有完成：%s" % exc, field)
                return
        cur["save_subdir_names"] = names
        self._persist_now()
        self._refresh_subdir_names(cur)
        self._clear_subdir_err()

    # ── 数据管理 ─────────────────────────────────────────────
    def _data_dialog_parent(self):
        """文件框和提示挂在可见主窗口上。

        设置区嵌进系统总览后，本控件被 hide 并缩成 0×0，不能再当对话框的父窗口。
        """
        window = self.window()
        if window is not None and window is not self:
            return window
        return self._mw or self

    def _run_data_action(self, title, method_name):
        parent = self._data_dialog_parent()
        try:
            window = self._mw
            method = getattr(window, method_name, None) if window is not None else None
            if not callable(method):
                return
            method(parent)
        except Exception:
            log.exception("%s本地数据失败", title)
            try:
                message_box_critical(parent, title + "失败", title + "没有完成，请查看日志。")
            except Exception:
                pass

    def _on_export(self):
        self._run_data_action("导出", "_on_export_records")

    def _on_import(self):
        self._run_data_action("导入", "_on_import_records")

    def _on_reset(self):
        self._run_data_action("重置", "_on_reset_records")

    # ── 持久化 ───────────────────────────────────────────────
    def _persist_now(self, *, group_change=None):
        if self._mw is None or self._save_mode is None:
            return
        try:
            from utils.user_prefs import save_user_prefs, default_prefs
            import copy

            cur = getattr(self._mw, "_user_prefs", None)
            if not isinstance(cur, dict):
                cur = default_prefs()
                self._mw._user_prefs = cur
            # 就地更新，避免 _load_user_prefs 里仍握着旧 dict 的引用
            new_prefs = copy.deepcopy(cur)

            base = self.save_edit.text().strip()
            # 换电脑留下的 Users\\旧用户 路径：即使框里还有，也改回本机下载目录，绝不 mkdir 去造
            if not base or is_other_user_profile_path(base):
                base = this_machine_downloads_dir() or os.path.expanduser("~/Downloads")
                shown = base.replace("\\", "/")
                if (self.save_edit.text() or "").strip().replace("\\", "/") != shown:
                    self.save_edit.blockSignals(True)
                    self.save_edit.setText(shown)
                    self.save_edit.blockSignals(False)
            if not os.path.isabs(base):
                self._load_save_path(cur)
                self._show_subdir_err("请指定绝对路径", None)
                return
            if group_change:
                group, name = group_change
                names = new_prefs.get("save_group_names")
                if not isinstance(names, dict):
                    names = {}
                names[group] = name
                new_prefs["save_group_names"] = names
            new_prefs["save_folder_mode"] = self._save_mode
            new_prefs["save_setup_host"] = current_save_host()
            apply_public_save_base(new_prefs, base, mkdir=True)
            if not save_user_prefs(new_prefs):
                raise OSError("无法写入用户设置")
            self._clear_subdir_err()
            cur.clear()
            cur.update(new_prefs)
            self._mw._user_prefs = cur

            # 同步到各业务页
            try:
                self._mw.page_douyin.apply_settings(new_prefs.get("video") or {})
            except Exception:
                pass
            try:
                pa = getattr(self._mw, "page_audio", None)
                if pa is not None and hasattr(pa, "apply_settings"):
                    pa.apply_settings(new_prefs.get("audio") or {})
            except Exception:
                pass
            try:
                self._mw.page_gallery.apply_settings(new_prefs.get("gallery") or {})
                pixiv = getattr(self._mw.page_gallery, "page_pixiv", None)
                if pixiv and hasattr(pixiv, "apply_settings"):
                    pixiv.apply_settings(new_prefs.get("gallery_pixiv") or {})
                hitomi = getattr(self._mw.page_gallery, "page_hitomi", None)
                gal = new_prefs.get("gallery") or {}
                if hitomi and hasattr(hitomi, "apply_settings") and isinstance(gal, dict):
                    hitomi.apply_settings(gal.get("hitomi") or {})
                nhentai = getattr(self._mw.page_gallery, "page_nhentai", None)
                if nhentai and hasattr(nhentai, "apply_settings") and isinstance(gal, dict):
                    nhentai.apply_settings(gal.get("nhentai") or {})
            except Exception:
                pass
            try:
                self._mw.page_fast.apply_settings(new_prefs.get("fast_save") or {})
            except Exception:
                pass
            try:
                self._mw.page_shot.apply_settings(new_prefs.get("screenshot") or {})
            except Exception:
                pass
            try:
                self._mw.page_region_rec.apply_settings(new_prefs.get("region_record") or {})
            except Exception:
                pass
            try:
                page_ip = getattr(self._mw, "page_img_proc", None)
                if page_ip is not None and hasattr(page_ip, "apply_settings"):
                    page_ip.apply_settings(new_prefs.get("image_proc") or {})
            except Exception:
                pass
            try:
                # 语音克隆 = 「音频处理」页的 CosVoice3 页签
                page_a = getattr(self._mw, "page_auk", None)
                page_vc = getattr(page_a, "page_cosvoice3", None) if page_a is not None else None
                if page_vc is not None and hasattr(page_vc, "apply_settings"):
                    page_vc.apply_settings(new_prefs.get("voice_clone") or {})
            except Exception:
                pass
            log.info("系统总览设置已落盘")
        except Exception:
            log.exception("系统总览保存设置失败")
            self._load_save_path(self._mw._user_prefs)
            self._show_subdir_err("保存失败，请确认目录可写。", None)
