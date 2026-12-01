# pages/pre_download_panel.py
# 「预下载记录」：单平台队列（目前没有按钮打开）。
# 「预处理文件」：系统总览开关旁按钮。弹窗本体在 pages/record_list_dialog.py。

from __future__ import annotations

import os
import re
import time
from typing import Callable, Dict, List, Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSizePolicy, QDialog, QDialogButtonBox,
)

from styles.style_all import (
    make_card, install_card_title, restyle_card_title, restyle_card_frame,
    theme, tk,
    CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP,
    apply_mini_button,
    message_box_info, message_box_warn,
)

from utils.pre_download import (
    FAILED_PLAT, PLAT_LABEL, PLAT_WHITELIST_KEY, SECTION_KEYS, normalize_line,
    reclassify_failed,
)
from utils.flow_layout import FlowLayout
from utils.logger import get_logger

log = get_logger(__name__)


# 弹窗按下载页分类，队列仍用具体平台分发下载。
_OTHER_PLATFORMS = tuple(k for k in SECTION_KEYS if PLAT_WHITELIST_KEY.get(k) == "other")
_SECTION_KEYS = tuple(dict.fromkeys(
    "other" if key in _OTHER_PLATFORMS else key for key in SECTION_KEYS
))
_SECTION_LABELS = {**PLAT_LABEL, "other": "其它视频"}


def _section_lines(queues, section):
    if section == "other":
        return list(dict.fromkeys(
            line for key in ("other", *_OTHER_PLATFORMS) for line in queues.get(key, ())
        ))
    return queues.get(section, [])


def _format_sections(queues) -> str:
    return "\n\n".join(
        "\n".join([f"# {_SECTION_LABELS[section]}", *_section_lines(queues, section)])
        for section in _SECTION_KEYS
    ) + "\n"


def format_pre_process_text(get_store: Callable) -> str:
    store = get_store() if callable(get_store) else None
    return _format_sections({k: store.list_platform(k) for k in SECTION_KEYS} if store else {})


def parse_pre_process_text(text: str) -> Dict[str, List[str]]:
    """解析预处理文件文本 → {platform: [url, ...]}。

    分段标题：``# 抖音`` / ``【B站】`` / 裸平台名；未识别段忽略其行。
    """
    label_to_plat = {v.lower(): k for k, v in PLAT_LABEL.items()}
    for k in SECTION_KEYS:
        label_to_plat[k.lower()] = k
    label_to_plat.update({"其它视频": "other", "other": "other"})

    queues: Dict[str, List[str]] = {k: [] for k in SECTION_KEYS}
    queues["other"] = []
    cur: Optional[str] = None
    for raw in (text or "").splitlines():
        s = (raw or "").strip()
        if not s:
            continue
        # 分段标题
        head = s
        if head.startswith("#"):
            head = head.lstrip("#").strip()
        elif head.startswith("【") and head.endswith("】"):
            head = head[1:-1].strip()
        low = head.lower()
        if low in label_to_plat:
            cur = label_to_plat[low]
            continue
        if cur is None:
            continue
        line = normalize_line(s)
        if line and line not in queues[cur]:
            queues[cur].append(line)
    return queues


class PreDownloadPanel(QWidget):
    """展示某平台预下载队列；支持删除选中 / 清空。"""

    changed = pyqtSignal()  # 用户改队列后通知调度刷新

    def __init__(
        self,
        platform: str,
        get_store: Callable,
        parent=None,
        *,
        compact: bool = False,
    ):
        super().__init__(parent)
        self.platform = platform
        self._get_store = get_store
        self._theme_titles = []
        self._theme_frames = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        card = make_card(f"CardPreDl_{platform}", borderless=bool(compact))
        self._theme_frames.append(card)
        box = QVBoxLayout(card)
        box.setContentsMargins(
            CARD_LEFT_GAP if not compact else 10,
            CARD_TOP_GAP if not compact else 8,
            CARD_RIGHT_GAP if not compact else 10,
            CARD_BOTTOM_GAP if not compact else 8,
        )
        box.setSpacing(6)

        title = f"预下载记录 · {PLAT_LABEL.get(platform, platform)}"
        self._theme_titles.append(install_card_title(card, box, title))

        head = QHBoxLayout()
        head.setSpacing(6)
        self.lbl_count = QLabel("0 条")
        self.lbl_count.setStyleSheet(
            f"color:{tk('text_mut')};font-size:12px;background:transparent;border:none;"
        )
        head.addWidget(self.lbl_count, 1)
        self.btn_del = apply_mini_button(QPushButton("删除选中"))
        self.btn_clear = apply_mini_button(QPushButton("清空"))
        self.btn_del.clicked.connect(self._on_delete)
        self.btn_clear.clicked.connect(self._on_clear)
        head.addWidget(self.btn_del)
        head.addWidget(self.btn_clear)
        box.addLayout(head)

        self.list = QListWidget()
        self.list.setObjectName("PreDownloadList")
        self.list.setMinimumHeight(160 if not compact else 120)
        self.list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        box.addWidget(self.list, 1)

        self.lbl_hint = QLabel(
            "复制白名单内链接将自动加入本列表；"
            "自动处理请在「系统总览 → 预下载」打开开关"
            "（开后空闲按序处理，开开关与每条结束都间隔 3 秒）。"
        )
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet(
            f"color:{tk('text_faint')};font-size:11px;background:transparent;border:none;"
        )
        box.addWidget(self.lbl_hint)

        root.addWidget(card)
        try:
            theme.changed.connect(self.refresh_theme)
        except Exception:
            pass
        self.reload()

    def refresh_theme(self, *_):
        for fr in self._theme_frames:
            try:
                restyle_card_frame(fr)
            except Exception:
                pass
        for t in self._theme_titles:
            try:
                restyle_card_title(t)
            except Exception:
                pass
        try:
            self.lbl_count.setStyleSheet(
                f"color:{tk('text_mut')};font-size:12px;background:transparent;border:none;"
            )
            self.lbl_hint.setStyleSheet(
                f"color:{tk('text_faint')};font-size:11px;background:transparent;border:none;"
            )
        except Exception:
            pass

    def reload(self):
        store = self._get_store()
        if store is None:
            return
        lines = store.list_platform(self.platform)
        self.list.clear()
        for line in lines:
            self.list.addItem(QListWidgetItem(line))
        self.lbl_count.setText(f"{len(lines)} 条")

    def _on_delete(self):
        store = self._get_store()
        if store is None:
            return
        row = self.list.currentRow()
        if row < 0:
            return
        store.remove_at(self.platform, row)
        self.reload()
        self.changed.emit()

    def _on_clear(self):
        store = self._get_store()
        if store is None:
            return
        n = store.clear_platform(self.platform)
        if n:
            self.reload()
            self.changed.emit()


def open_pre_download_dialog(
    platform: str,
    get_store: Callable,
    parent=None,
    *,
    on_changed: Optional[Callable] = None,
) -> None:
    """打开单平台「记录文件」弹窗（预下载队列）。"""
    dlg = QDialog(parent)
    dlg.setWindowTitle("记录文件")
    try:
        dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint)
    except Exception:
        pass
    dlg.resize(560, 420)
    dlg.setMinimumSize(400, 280)
    try:
        if parent is not None and parent.styleSheet():
            dlg.setStyleSheet(parent.styleSheet())
    except Exception:
        pass

    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(12, 12, 12, 12)
    lay.setSpacing(10)

    panel = PreDownloadPanel(platform, get_store, dlg, compact=False)
    if on_changed is not None:
        panel.changed.connect(on_changed)
    lay.addWidget(panel, 1)

    bb = QDialogButtonBox(QDialogButtonBox.Close)
    bb.rejected.connect(dlg.reject)
    bb.accepted.connect(dlg.accept)
    try:
        bb.button(QDialogButtonBox.Close).clicked.connect(dlg.accept)
    except Exception:
        pass
    lay.addWidget(bb)

    dlg.exec_()


# 转出记录卡用下载子页标题：e-hentai.org / hitomi.la / 抖音 …
_EXPORT_CARD_NAME = {
    "douyin": "抖音",
    "bilibili": "B站",
    "youtube": "YouTube",
    "ehentai": "e-hentai.org",
    "pixiv": "pixiv",
    "hitomi": "hitomi.la",
    "nhentai": "nhentai.net",
}


def _new_export_card_path(label: str) -> str:
    """在 data/ 根生成不冲突路径：card_e-hentai.org_01.txt / card_抖音_02.txt …"""
    try:
        from utils.app_paths import cards_dir
        rec_dir = cards_dir()
    except Exception:
        rec_dir = os.path.normpath(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "userdata")
        )
    try:
        os.makedirs(rec_dir, exist_ok=True)
    except Exception:
        pass
    # 文件名去掉路径非法字符；下载名本身可含 . -
    safe = re.sub(r'[\\/:*?"<>|]+', "_", (label or "未命名").strip()) or "未命名"
    for i in range(1, 100):
        path = os.path.join(rec_dir, f"card_{safe}_{i:02d}.txt")
        if not os.path.isfile(path):
            return path
    return os.path.join(rec_dir, f"card_{safe}_{int(time.time())}.txt")


def _refresh_fast_record_cards(parent) -> None:
    """转出后刷新速存页记录卡网格。"""
    w = parent
    seen = set()
    while w is not None and id(w) not in seen:
        seen.add(id(w))
        pf = getattr(w, "page_fast", None)
        if pf is not None and hasattr(pf, "_refresh_record_cards"):
            try:
                pf._refresh_record_cards()
            except Exception:
                log.exception("刷新速存记录卡失败")
            return
        try:
            w = w.parent()
        except Exception:
            break


def open_pre_process_file_dialog(
    get_store: Callable,
    parent=None,
    *,
    on_changed: Optional[Callable] = None,
    detect_platform: Optional[Callable[[str], str]] = None,
    title: str = "",
) -> None:
    """打开「预处理文件」弹窗：编辑队列；可「转出」某平台到 F6 记录卡。"""
    from pages.record_list_dialog import HEADER, RECORD, RecordListDialog

    try:
        from utils.app_paths import records_file as _records_file
        _rec_file = _records_file("pre_download.txt")
    except Exception:
        _rec_file = os.path.normpath(
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..", "userdata", "pre_download.txt",
            )
        )

    def _classify_pre(line: str) -> str:
        head = (line or "").strip()
        if head.startswith("#"):
            head = head[1:].strip()
        elif head.startswith("【") and head.endswith("】"):
            head = head[1:-1].strip()
        labels = {v.lower() for v in _SECTION_LABELS.values()}
        labels.update(k.lower() for k in list(SECTION_KEYS) + ["other"])
        labels.add("其它视频")
        if head.lower() in labels:
            return HEADER
        return RECORD

    dlg = RecordListDialog(
        parent,
        (title or "").strip() or "预处理文件",
        _rec_file,
        default_size=(720, 760),
        minimum_size=(560, 420),
        size_key="preprocess",
        classify=_classify_pre,
        hint="按「# 平台名」分段，每行一条。「转出」写入速存记录卡并清空该段。",
    )
    preview = dlg
    lbl_total = dlg
    known_sources = {}
    try:
        store = get_store()
        initial = {k: store.list_platform(k) for k in SECTION_KEYS} if store else {}
        known_sources = {line: k for k in _OTHER_PLATFORMS for line in initial.get(k, [])}
        preview.setPlainText(_format_sections(initial))
    except Exception:
        log.exception("加载预处理文件文本失败")
        preview.setPlainText("（无法读取预处理文件）")

    def _editor_count() -> int:
        try:
            queues = parse_pre_process_text(preview.toPlainText())
        except Exception:
            return 0
        return sum(len(v or []) for v in queues.values())

    def _set_total_text(extra: str = ""):
        lbl_total.set_count_text(f"共 {_editor_count()} 条" + (extra or ""))

    preview.textChanged.connect(lambda: _set_total_text())
    _set_total_text()

    def _make_btn(text, bg=None, fg=None, bd=None, hover_bg=None, *, compact=False):
        if compact:
            return dlg.make_button(text, "export", compact=True)
        if bg:
            return dlg.make_button(text, "primary")
        return dlg.make_button(text, "plain")

    def _apply_queues_to_store(queues: Dict[str, List[str]]) -> bool:
        store = get_store() if callable(get_store) else None
        if store is None:
            message_box_warn(dlg, "保存失败", "预下载存储未初始化。")
            return False
        # 编辑器把六个平台合在一段。旧记录沿用原来源，新粘贴的链接再识别。
        grouped = queues.pop("other", [])
        if grouped:
            detect = _resolve_detect()
            if detect is None:
                from pages.page_other_video import detect_other_platform as detect
            for line in grouped:
                source = known_sources.get(line)
                if source is None:
                    source = detect(line)
                key = source if source in _OTHER_PLATFORMS else FAILED_PLAT
                if line not in queues[key]:
                    queues[key].append(line)
        known_sources.update((line, k) for k in _OTHER_PLATFORMS for line in queues[k])
        store.replace_queues(queues)
        if on_changed is not None:
            try:
                on_changed()
            except Exception:
                log.exception("预处理文件 on_changed 失败")
        return True

    def _sync_preview_from_queues(queues: Dict[str, List[str]]):
        """用内存队列重写文本区（不读盘，避免与未保存编辑不同步）。"""
        preview.setPlainText(_format_sections(queues))

    export_btns: Dict[str, QPushButton] = {}

    def _refresh_export_btn_states(*_args):
        """无本类记录 → 冻结对应「转出」键；编辑区变更 / 转出后调用。"""
        try:
            queues = parse_pre_process_text(preview.toPlainText())
        except Exception:
            queues = {k: [] for k in SECTION_KEYS}
        for plat, btn in export_btns.items():
            n = len(_section_lines(queues, plat))
            lab = _SECTION_LABELS[plat]
            has = n > 0
            btn.setEnabled(has)
            if has:
                btn.setCursor(Qt.PointingHandCursor)
                btn.setToolTip(
                    f"把「{lab}」{n} 条写入速存记录卡，并清空预处理中该段"
                )
            else:
                btn.setCursor(Qt.ForbiddenCursor)
                btn.setToolTip(f"「{lab}」暂无记录 · 按钮已冻结")

    def _do_save() -> bool:
        try:
            queues = parse_pre_process_text(preview.toPlainText())
            if not _apply_queues_to_store(queues):
                return False
            store = get_store()
            log.info(
                "预处理文件已保存 total=%s",
                store.total_count() if store is not None else -1,
            )
            _refresh_export_btn_states()
            return True
        except Exception as e:
            log.exception("预处理文件保存失败")
            message_box_warn(dlg, "保存失败", str(e))
            return False

    def _do_save_and_close():
        if _do_save():
            dlg.accept()

    def _export_to_record_card(plat: str):
        """把某平台记录转出为 cards/ 记录卡，并清空预处理侧该段。"""
        lab = _EXPORT_CARD_NAME.get(plat, _SECTION_LABELS[plat])
        try:
            # 以当前编辑区为准（含未点保存的修改）
            queues = parse_pre_process_text(preview.toPlainText())
            lines = _section_lines(queues, plat)
            if not lines:
                _refresh_export_btn_states()
                return
            path = _new_export_card_path(lab)
            body = "\n".join(lines) + "\n"
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(body)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            os.replace(tmp, path)
            queues[plat] = []
            if plat == "other":
                for source in _OTHER_PLATFORMS:
                    queues[source] = []
            if not _apply_queues_to_store(queues):
                log.error("转出后写回预处理队列失败 plat=%s path=%s", plat, path)
                return
            _sync_preview_from_queues(queues)
            _refresh_export_btn_states()
            _refresh_fast_record_cards(parent if parent is not None else dlg)
            fname = os.path.basename(path)
            log.info(
                "预下载转出记录卡 plat=%s n=%s file=%s",
                plat, len(lines), fname,
            )
            message_box_info(
                dlg,
                "已转出",
                f"已将「{lab}」{len(lines)} 条写入记录卡：\n{fname}\n\n"
                f"可到「速存图文」找到该卡，点开后走批处理。",
            )
        except Exception as e:
            log.exception("转出记录卡失败 plat=%s", plat)
            message_box_warn(dlg, "转出失败", str(e))

    _EXPORT_SHORT = {"qishui": "汽水", "ehentai": "EH", "hitomi": "hitomi", "nhentai": "nhentai"}
    export_host = QWidget()
    export_host.setMinimumWidth(0)
    export_host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    export_flow = FlowLayout(export_host, margin=0, h_spacing=8, v_spacing=6)
    for plat in _SECTION_KEYS:
        short = _EXPORT_SHORT.get(plat, _SECTION_LABELS[plat])
        b = _make_btn(f"转出 {short}", compact=True)
        b.setMinimumWidth(0)
        b.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        b.clicked.connect(lambda checked=False, p=plat: _export_to_record_card(p))
        export_btns[plat] = b
        export_flow.addWidget(b)
    dlg.set_extra(export_host)
    preview.textChanged.connect(_refresh_export_btn_states)
    _refresh_export_btn_states()

    def _resolve_detect():
        """Prefer caller-provided detect; else main window _detect_pre_download_platform."""
        if callable(detect_platform):
            return detect_platform
        candidates = []
        hint = parent if parent is not None else dlg
        if hint is not None:
            candidates.append(hint)
            try:
                w = hint.window() if hasattr(hint, "window") else None
                if w is not None and w not in candidates:
                    candidates.append(w)
            except Exception:
                pass
        try:
            from PyQt5.QtWidgets import QApplication
            app = QApplication.instance()
            if app is not None:
                for tl in app.topLevelWidgets():
                    if tl not in candidates:
                        candidates.append(tl)
        except Exception:
            pass
        for w in candidates:
            fn = getattr(w, "_detect_pre_download_platform", None)
            if callable(fn):
                return fn
        return None

    def _do_reprocess():
        """Re-detect each FAILED_PLAT URL; move matches into platform queues and persist."""
        detect = _resolve_detect()
        if not callable(detect):
            message_box_warn(dlg, "重新处理失败", "无法获取平台识别（主窗口未就绪）。")
            return
        try:
            queues = parse_pre_process_text(preview.toPlainText())
            failed = list(queues.get(FAILED_PLAT) or [])
            if not failed:
                _refresh_reprocess_btn_state()
                return
            moved, still_n = reclassify_failed(queues, detect)
            if not _apply_queues_to_store(queues):
                return
            _sync_preview_from_queues(queues)
            _refresh_export_btn_states()
            _refresh_reprocess_btn_state()
            log.info(
                "pre-process reclassify moved=%s still=%s",
                moved, still_n,
            )
            if moved:
                message_box_info(
                    dlg,
                    "重新处理",
                    f"已移入平台队列 {moved} 条；仍无法处理 {still_n} 条。",
                )
            else:
                message_box_info(
                    dlg,
                    "重新处理",
                    f"未匹配到平台；仍无法处理 {still_n} 条。",
                )
        except Exception as e:
            log.exception("reprocess failed")
            message_box_warn(dlg, "重新处理失败", str(e))

    def _refresh_reprocess_btn_state(*_args):
        try:
            queues = parse_pre_process_text(preview.toPlainText())
        except Exception:
            queues = {FAILED_PLAT: []}
        n = len(queues.get(FAILED_PLAT) or [])
        has = n > 0
        btn_reprocess.setEnabled(has)
        if has:
            btn_reprocess.setCursor(Qt.PointingHandCursor)
            btn_reprocess.setToolTip(
                f"对「无法处理」{n} 条用当前剪贴板白名单重新识别平台"
            )
        else:
            btn_reprocess.setCursor(Qt.ForbiddenCursor)
            btn_reprocess.setToolTip("「无法处理」列表为空")


    # 下栏：左边重新处理，右边保存并关闭 / 关闭。转出在这一栏上面。
    btn_reprocess = _make_btn("重新处理")
    btn_reprocess.clicked.connect(_do_reprocess)
    dlg.add_left(btn_reprocess)
    btn_ok = _make_btn("保存并关闭", bg="#14532d")
    btn_ok.clicked.connect(_do_save_and_close)
    dlg.add_right(btn_ok)
    btn_close = _make_btn("关闭")
    btn_close.clicked.connect(dlg.reject)
    dlg.add_right(btn_close)

    preview.textChanged.connect(_refresh_reprocess_btn_state)
    _refresh_reprocess_btn_state()

    dlg.exec_()
