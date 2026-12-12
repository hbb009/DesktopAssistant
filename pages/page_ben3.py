# -*- coding: utf-8 -*-
"""
page_ben3.py  —  BEN3（抠图 · 抠视频）

侧栏「助手 · 主手脚」：Ollama 上一格。
模型：model/BEN3/ben3.pth（PramaLLC/BEN3 开源版，MIT；内含 DINOv3 编码器）。
推理一律在子进程 mainv921.py --ben3-job 里跑，本页不导入 torch，界面不卡；
取消 = 直接结束子进程。
布局：上方用页签切换「抠图」「抠视频」两个子页（左原图 / 右完成图对比），下方「任务与输出」卡不变。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import List, Optional

from PyQt5.QtCore import Qt, QSize, QUrl, QThread, QRectF, pyqtSignal
from PyQt5.QtGui import QPixmap, QPainter, QColor, QPainterPath, QDesktopServices
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog,
    QRadioButton, QButtonGroup, QCheckBox, QProgressBar, QLineEdit,
    QSizePolicy, QColorDialog, QTabWidget,
)

from styles.style_all import (
    install_card_title,
    restyle_card_title,
    restyle_card_frame,
    make_card,
    apply_medium_button,
    apply_btn_download,
    fmt,
    SCAN_PROGRESS_QSS,
    TAB_QSS,
    VIDEO_TAB_QSS,
    apply_transparent_surface,
    theme,
    tk,
    CARD_LEFT_GAP,
    CARD_TOP_GAP,
    CARD_RIGHT_GAP,
    CARD_BOTTOM_GAP,
)
from styles.file_drop import file_drop_pixmap, paint_file_drop_outline
from utils.flow_layout import FlowLayout
from utils.logger import get_logger

log = get_logger(__name__)

_PAGE_KEY = "ben3"
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
_VID_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".wmv"}
_IMG_FILTER = "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff);;所有文件 (*.*)"
_VID_FILTER = "视频 (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.flv *.wmv);;所有文件 (*.*)"

# 图片输出格式：(key, 按钮文字)。默认透明 PNG。
_IMAGE_FMTS = (
    ("png", "透明 PNG"),
    ("webp", "透明 WebP"),
    ("white_jpg", "白底 JPG"),
    ("green_jpg", "绿底 JPG"),
)
_IMAGE_FMT_DEFAULT = "png"
_IMAGE_FMT_HINTS = {
    "png": "输出透明背景 PNG（文件名后加 _BEN3）",
    "webp": "输出透明背景 WebP（文件名后加 _BEN3）",
    "white_jpg": "输出白底 JPG（文件名后加 _BEN3_白底）",
    "green_jpg": "输出绿底 JPG（文件名后加 _BEN3_绿底）",
}

# 视频输出格式：(key, 按钮文字)。默认绿幕 MP4。
_VIDEO_FMTS = (
    ("green", "绿幕 MP4"),
    ("white", "白底 MP4"),
    ("pngseq", "透明 PNG 序列"),
    ("webm", "透明 WebM"),
    ("custom", "自定义底色 MP4"),
)
_VIDEO_FMT_DEFAULT = "green"
_VIDEO_FMT_HINTS = {
    "green": "输出绿幕 MP4，可选择保留原音",
    "white": "输出白底 MP4，可选择保留原音",
    "pngseq": "按帧导出透明 PNG 到「文件名_BEN3_PNG序列」文件夹；有音轨则另存 音轨.m4a",
    "webm": "输出透明背景 VP9 WebM，可选择保留原音",
    "custom": "输出指定底色的 MP4，可选择保留原音",
}


def _default_out_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Downloads", "BEN3").replace("\\", "/")


def _model_path() -> str:
    try:
        from utils.app_paths import model_file
        return model_file("BEN3", "ben3.pth")
    except Exception:
        return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "model", "BEN3", "ben3.pth")


def _app_root() -> str:
    try:
        from utils.app_paths import app_root
        return app_root()
    except Exception:
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _is_frozen() -> bool:
    try:
        from utils.app_paths import is_frozen
        return bool(is_frozen())
    except Exception:
        return bool(getattr(sys, "frozen", False)) or hasattr(sys, "_MEIPASS")


def _job_cmd(meta_path: str) -> List[str]:
    """打包：exe --ben3-job；开发：python mainv921.py --ben3-job（不弹黑窗）。"""
    if _is_frozen():
        return [sys.executable, "--ben3-job", meta_path]
    exe = sys.executable or "python"
    if os.path.basename(exe).lower() == "pythonw.exe":
        cand = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.isfile(cand):
            exe = cand
    return [exe, os.path.join(_app_root(), "mainv921.py"), "--ben3-job", meta_path]


def _fmt_size(n: int) -> str:
    if n >= 1024 ** 3:
        return "%.2f GB" % (n / 1024 ** 3)
    if n >= 1024 ** 2:
        return "%.1f MB" % (n / 1024 ** 2)
    return "%.0f KB" % (n / 1024)


def _find_ffmpeg() -> str:
    import shutil
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    for d in (r"C:\ffmpeg\bin", r"D:\ffmpeg\bin"):
        pth = os.path.join(d, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        if os.path.isfile(pth):
            return pth
    return ""


def _grab_video_frame(path: str) -> Optional[QPixmap]:
    """取视频靠前的一帧作原图预览。失败则返回空。"""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg or not path or not os.path.isfile(path):
        return None
    td = os.path.join(_app_root(), "temp", "ben3_jobs")
    try:
        os.makedirs(td, exist_ok=True)
    except Exception:
        return None
    tmp = os.path.join(td, "thumb_%s.png" % abs(hash(path)) )
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-ss", "0.4", "-i", path, "-frames:v", "1", tmp]
    kw = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        r = subprocess.run(cmd, timeout=12, **kw)
        if r.returncode == 0 and os.path.isfile(tmp):
            pix = QPixmap(tmp)
            if not pix.isNull():
                return pix
    except Exception:
        pass
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return None


# ── 子进程任务线程 ─────────────────────────────────────────────────────────
class _Ben3Worker(QThread):
    """拉起 --ben3-job 子进程，按行解析 STAGE / PCT / OUT / INFO / PREVIEW / ERR。"""

    progress = pyqtSignal(int)
    stage = pyqtSignal(str)
    finished_ok = pyqtSignal(list, list, str)   # 产出文件、统计、预览图
    finished_err = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, meta: dict):
        super().__init__()
        self._meta = dict(meta)
        self._cancel = False
        self._proc = None

    def stop(self):
        self._cancel = True
        proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def run(self):
        job_dir = os.path.join(_app_root(), "temp", "ben3_jobs")
        try:
            os.makedirs(job_dir, exist_ok=True)
        except Exception:
            pass
        stamp = time.strftime("%Y%m%d_%H%M%S") + "_%d" % (int(time.time() * 1000) % 1000)
        meta_path = os.path.join(job_dir, "job_%s.json" % stamp)
        self._meta["preview_dir"] = job_dir
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(self._meta, f, ensure_ascii=False)
        except Exception as e:
            self.finished_err.emit("无法写任务文件：%s" % e)
            return
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env.pop("QT_PLUGIN_PATH", None)
        env.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
        kw = dict(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                  env=env, cwd=_app_root())
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        outs: List[str] = []
        infos: List[str] = []
        errs: List[str] = []
        tail: List[str] = []
        preview = ""
        code = -1
        try:
            self._proc = subprocess.Popen(_job_cmd(meta_path), **kw)
            for raw in iter(self._proc.stdout.readline, b""):
                if self._cancel:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    continue
                tag, _, rest = line.partition(" ")
                if tag == "PCT":
                    try:
                        self.progress.emit(max(0, min(100, int(rest))))
                    except ValueError:
                        pass
                elif tag == "STAGE":
                    self.stage.emit(rest)
                elif tag == "OUT":
                    outs.append(rest.strip())
                elif tag == "INFO":
                    infos.append(rest.strip())
                elif tag == "PREVIEW":
                    preview = rest.strip()
                elif tag == "ERR":
                    errs.append(rest.strip())
                else:
                    tail = (tail + [line])[-40:]
            code = self._proc.wait()
        except Exception as e:
            if not self._cancel:
                self.finished_err.emit("%s: %s" % (type(e).__name__, e))
            return
        finally:
            try:
                os.remove(meta_path)
            except OSError:
                pass
        if self._cancel:
            try:
                self._proc.kill()
            except Exception:
                pass
            self.cancelled.emit()
            return
        if code == 0 and outs:
            self.finished_ok.emit(outs, infos, preview)
            return
        msg = errs[-1] if errs else ""
        if not msg:
            for ln in reversed(tail):
                if ln.strip() and not ln.startswith(" "):
                    msg = ln.strip()
                    break
        if tail:
            log.warning("BEN3 子进程失败 code=%s\n%s", code, "\n".join(tail))
        self.finished_err.emit(msg or ("处理失败（退出码 %s）" % code))


# ── 拖放 + 预览区 ───────────────────────────────────────────────────────────
class _DropPreview(QWidget):
    """虚线拖放框：空时显示提示；有图时等比预览（透明图垫棋盘格）。单击选文件。"""

    files_dropped = pyqtSignal(list)
    clicked = pyqtSignal()

    def __init__(self, exts, hint: str, parent=None, interactive: bool = True, caption: str = ""):
        super().__init__(parent)
        self._exts = set(exts)
        self._hint = hint
        self._caption = caption or ""
        self._lines: List[str] = []
        self._pix: Optional[QPixmap] = None
        self._scaled: Optional[QPixmap] = None
        self._checker = False
        self._active = False
        self._interactive = bool(interactive)
        if self._interactive:
            self.setAcceptDrops(True)
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setAcceptDrops(False)
            self.setCursor(Qt.ArrowCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(120)
        self.setAttribute(Qt.WA_StyledBackground, False)

    def sizeHint(self):
        return QSize(320, 200)

    def set_pixmap(self, pix: Optional[QPixmap], checker: bool = False, lines=None):
        self._pix = pix if (pix is not None and not pix.isNull()) else None
        self._scaled = None
        self._checker = bool(checker)
        self._lines = list(lines or [])
        self.update()

    def set_lines(self, lines):
        self._pix = None
        self._scaled = None
        self._lines = list(lines or [])
        self.update()

    def _accept(self, path: str) -> bool:
        return os.path.isfile(path) and os.path.splitext(path)[1].lower() in self._exts

    def _paths(self, event) -> List[str]:
        md = event.mimeData()
        if md is None or not md.hasUrls():
            return []
        return [u.toLocalFile() for u in md.urls() if u.isLocalFile() and self._accept(u.toLocalFile())]

    def dragEnterEvent(self, event):
        if self._paths(event):
            self._active = True
            self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._active = False
        self.update()

    def dropEvent(self, event):
        paths = self._paths(event)
        self._active = False
        self.update()
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)

    def mouseReleaseEvent(self, event):
        if self._interactive and event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event):
        self._scaled = None
        super().resizeEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.fillPath(path, QColor(tk("input_bg")))
        text_h = 20 if (self._pix is not None and self._lines) else 0
        top_pad = 10
        if self._caption:
            top_pad = 8 + self.fontMetrics().height() + 4 + 6
        area = r.adjusted(10, top_pad, -10, -10 - text_h)
        if self._pix is not None and area.width() > 4 and area.height() > 4:
            if self._scaled is None or self._scaled.size() != self._pix.size().scaled(
                    int(area.width()), int(area.height()), Qt.KeepAspectRatio):
                self._scaled = self._pix.scaled(
                    int(area.width()), int(area.height()), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            sw, sh = self._scaled.width(), self._scaled.height()
            x = area.x() + (area.width() - sw) / 2.0
            y = area.y() + (area.height() - sh) / 2.0
            tgt = QRectF(x, y, sw, sh)
            if self._checker:
                p.save()
                p.setClipRect(tgt)
                c1 = QColor("#ffffff") if not theme.is_dark else QColor("#3a4257")
                c2 = QColor("#d9dde5") if not theme.is_dark else QColor("#2a3043")
                cell = 10
                p.fillRect(tgt, c1)
                yy = int(y)
                row = 0
                while yy < y + sh:
                    xx = int(x) + (cell if row % 2 else 0)
                    while xx < x + sw:
                        p.fillRect(QRectF(xx, yy, cell, cell), c2)
                        xx += cell * 2
                    yy += cell
                    row += 1
                p.restore()
            p.drawPixmap(tgt.topLeft(), self._scaled)
            if self._lines:
                p.setPen(QColor(tk("text_mut")))
                p.drawText(QRectF(r.x() + 10, r.bottom() - 6 - text_h, r.width() - 20, text_h),
                           Qt.AlignCenter | Qt.TextSingleLine,
                           self.fontMetrics().elidedText(" · ".join(self._lines), Qt.ElideMiddle, int(r.width() - 20)))
        else:
            icon = file_drop_pixmap(self, 32)
            lines = self._lines or [self._hint]
            fm = self.fontMetrics()
            lh = fm.height() + 2
            total = icon.height() + 8 + lh * len(lines)
            top = r.center().y() - total / 2.0
            p.drawPixmap(int(r.center().x() - icon.width() / 2), int(top), icon)
            p.setPen(QColor(tk("text_mut")))
            yy = top + icon.height() + 8
            for ln in lines:
                p.drawText(QRectF(r.x() + 10, yy, r.width() - 20, lh), Qt.AlignCenter | Qt.TextSingleLine,
                           fm.elidedText(ln, Qt.ElideMiddle, int(r.width() - 20)))
                yy += lh
        paint_file_drop_outline(p, self.rect(), _PAGE_KEY, active=self._active)
        if self._caption:
            self._paint_caption(p)
        p.end()

    def _paint_caption(self, p):
        """左上角半透明标题胶囊，仅绘制，不拦截鼠标。"""
        text = self._caption
        fm = self.fontMetrics()
        pad_x, pad_y = 8, 2
        tw = fm.horizontalAdvance(text)
        th = fm.height()
        pill = QRectF(8, 8, tw + pad_x * 2, th + pad_y * 2)
        path = QPainterPath()
        path.addRoundedRect(pill, 7, 7)
        if theme.is_dark:
            bg = QColor(10, 14, 24, 165)
        else:
            bg = QColor(255, 255, 255, 200)
        p.fillPath(path, bg)
        fg = QColor(tk("text"))
        fg.setAlpha(235)
        p.setPen(fg)
        p.drawText(pill, Qt.AlignCenter | Qt.TextSingleLine, text)


# ── 页面 ───────────────────────────────────────────────────────────────────
class PageBen3(QWidget):
    # 与其它页同一套：切断整页 heightForWidth，避免拖窗口时推荐高度被抬高
    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def __init__(self):
        super().__init__()
        self.setObjectName("PageRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._cards = []
        self._titles = []
        self._mut_labels: List[QLabel] = []
        self._img_inputs: List[str] = []
        self._vid_input = ""
        self._out_dir = _default_out_dir()
        self._custom_rgb = (0, 120, 255)
        self._prefs_dirty_cb = None
        self._applying = False
        self._worker: Optional[_Ben3Worker] = None
        self._busy_kind = ""
        self._t_start = 0.0
        self._status_kind = "idle"

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # ① 抠图 / 抠视频：同一区域、两个子页签（程序统一的 VideoTabWidget 样式）
        self.tabs = QTabWidget()
        self.tabs.setObjectName("VideoTabWidget")
        self.tabs.setDocumentMode(True)

        page_img = QWidget()
        page_img.setObjectName("TabBen3Image")
        apply_transparent_surface(page_img, "TabBen3Image")
        vb = QVBoxLayout(page_img)
        vb.setContentsMargins(2, 2, 2, 2)
        vb.setSpacing(8)
        cmp_img, self.view_img_src, self.view_img_dst = self._make_compare(
            _IMG_EXTS, "拖入图片，或点击选择（可多张）", "完成图将显示在这里")
        self.view_img_src.files_dropped.connect(self._set_images)
        self.view_img_src.clicked.connect(self._pick_images)
        vb.addWidget(cmp_img, 1)
        lbl_ifmt = QLabel("输出格式")
        self._mut_labels.append(lbl_ifmt)
        vb.addWidget(lbl_ifmt)
        img_fmt_host = QWidget()
        img_fmt_host.setStyleSheet("background:transparent;")
        img_flow = FlowLayout(img_fmt_host)
        try:
            img_flow.setContentsMargins(0, 0, 0, 0)
        except Exception:
            pass
        self._img_fmt_group = QButtonGroup(self)
        self._img_fmt_radios = {}
        for i, (key, text) in enumerate(_IMAGE_FMTS):
            rb = QRadioButton(text)
            rb.setStyleSheet("background:transparent;")
            rb.setProperty("fmtKey", key)
            self._img_fmt_group.addButton(rb, i)
            self._img_fmt_radios[key] = rb
            img_flow.addWidget(rb)
        self._img_fmt_radios[_IMAGE_FMT_DEFAULT].setChecked(True)
        self._img_fmt_group.buttonToggled.connect(lambda *_: self._on_img_fmt_changed())
        vb.addWidget(img_fmt_host)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_img_pick = apply_medium_button(QPushButton("选择图片"))
        self.btn_img_pick.clicked.connect(self._pick_images)
        self.chk_mask = QCheckBox("同时保存遮罩")
        self.chk_mask.setStyleSheet("background:transparent;")
        self.chk_mask.stateChanged.connect(self._mark_dirty)
        self.btn_img_run = QPushButton("开始抠图")
        apply_btn_download(self.btn_img_run)
        self.btn_img_run.setCursor(Qt.PointingHandCursor)
        self.btn_img_run.clicked.connect(self._run_images)
        row.addWidget(self.btn_img_pick)
        row.addWidget(self.chk_mask)
        row.addStretch(1)
        row.addWidget(self.btn_img_run)
        vb.addLayout(row)
        self.lbl_img_hint = QLabel(_IMAGE_FMT_HINTS[_IMAGE_FMT_DEFAULT])
        self._mut_labels.append(self.lbl_img_hint)
        vb.addWidget(self.lbl_img_hint)

        page_vid = QWidget()
        page_vid.setObjectName("TabBen3Video")
        apply_transparent_surface(page_vid, "TabBen3Video")
        vv = QVBoxLayout(page_vid)
        vv.setContentsMargins(2, 2, 2, 2)
        vv.setSpacing(8)
        cmp_vid, self.view_vid_src, self.view_vid_dst = self._make_compare(
            _VID_EXTS, "拖入视频，或点击选择", "完成图将显示在这里")
        self.view_vid_src.files_dropped.connect(lambda ps: self._set_video(ps[0]))
        self.view_vid_src.clicked.connect(self._pick_video)
        vv.addWidget(cmp_vid, 1)
        lbl_fmt = QLabel("输出格式")
        self._mut_labels.append(lbl_fmt)
        vv.addWidget(lbl_fmt)
        fmt_host = QWidget()
        fmt_host.setStyleSheet("background:transparent;")
        flow = FlowLayout(fmt_host)
        try:
            flow.setContentsMargins(0, 0, 0, 0)
        except Exception:
            pass
        self._fmt_group = QButtonGroup(self)
        self._fmt_radios = {}
        for i, (key, text) in enumerate(_VIDEO_FMTS):
            rb = QRadioButton(text)
            rb.setStyleSheet("background:transparent;")
            rb.setProperty("fmtKey", key)
            self._fmt_group.addButton(rb, i)
            self._fmt_radios[key] = rb
            flow.addWidget(rb)
        self.btn_color = QPushButton("")
        self.btn_color.setFixedSize(QSize(46, 22))
        self.btn_color.setCursor(Qt.PointingHandCursor)
        self.btn_color.setToolTip("选择自定义底色")
        self.btn_color.clicked.connect(self._pick_color)
        flow.addWidget(self.btn_color)
        self._fmt_radios[_VIDEO_FMT_DEFAULT].setChecked(True)
        self._fmt_group.buttonToggled.connect(lambda *_: self._on_vid_fmt_changed())
        vv.addWidget(fmt_host)
        self.lbl_vid_hint = QLabel(_VIDEO_FMT_HINTS[_VIDEO_FMT_DEFAULT])
        self._mut_labels.append(self.lbl_vid_hint)
        vv.addWidget(self.lbl_vid_hint)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.btn_vid_pick = apply_medium_button(QPushButton("选择视频"))
        self.btn_vid_pick.clicked.connect(self._pick_video)
        self.chk_audio = QCheckBox("保留原音")
        self.chk_audio.setChecked(True)
        self.chk_audio.setStyleSheet("background:transparent;")
        self.chk_audio.stateChanged.connect(self._mark_dirty)
        self.btn_vid_run = QPushButton("开始抠视频")
        apply_btn_download(self.btn_vid_run)
        self.btn_vid_run.setCursor(Qt.PointingHandCursor)
        self.btn_vid_run.clicked.connect(self._run_video)
        row2.addWidget(self.btn_vid_pick)
        row2.addWidget(self.chk_audio)
        row2.addStretch(1)
        row2.addWidget(self.btn_vid_run)
        vv.addLayout(row2)

        self.tabs.addTab(page_img, "抠图")
        self.tabs.addTab(page_vid, "抠视频")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        # ③ 任务与输出
        card_task = make_card("CardBen3Task")
        self._cards.append(card_task)
        vt = QVBoxLayout(card_task)
        vt.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        vt.setSpacing(8)
        self._titles.append(install_card_title(card_task, vt, "任务与输出"))
        prow = QHBoxLayout()
        prow.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.lbl_pct = QLabel("")
        self.lbl_pct.setMinimumWidth(40)
        self.lbl_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.btn_cancel = apply_medium_button(QPushButton("取消"))
        self.btn_cancel.clicked.connect(self._cancel)
        prow.addWidget(self.bar, 1)
        prow.addWidget(self.lbl_pct)
        prow.addWidget(self.btn_cancel)
        vt.addLayout(prow)
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        vt.addWidget(self.lbl_status)

        orow = QHBoxLayout()
        orow.setSpacing(8)
        lbl_out = QLabel("输出目录")
        self._mut_labels.append(lbl_out)
        self.inp_out = QLineEdit(self._out_dir)
        self.inp_out.setReadOnly(True)
        self.btn_out_change = apply_medium_button(QPushButton("更改"))
        self.btn_out_change.clicked.connect(self._pick_out_dir)
        self.btn_out_open = apply_medium_button(QPushButton("打开目录"))
        self.btn_out_open.clicked.connect(self._open_out_dir)
        orow.addWidget(lbl_out)
        orow.addWidget(self.inp_out, 1)
        orow.addWidget(self.btn_out_change)
        orow.addWidget(self.btn_out_open)
        vt.addLayout(orow)
        self.lbl_model = QLabel("")
        self.lbl_model.setWordWrap(True)
        vt.addWidget(self.lbl_model)
        self.lbl_note = QLabel("说明：开源版 BEN3 不含官方付费的融合网络，发丝等细边缘可能略逊于官网演示。"
                               "推理在独立进程里跑，处理中界面照常可用。")
        self.lbl_note.setWordWrap(True)
        self._mut_labels.append(self.lbl_note)
        vt.addWidget(self.lbl_note)
        root.addWidget(card_task, 0)

        self._sync_fmt_ui()
        self._refresh_model_status()
        self._set_busy("")
        self._restyle()
        try:
            theme.changed.connect(lambda *_: self._restyle())
        except Exception:
            pass

    # ── 样式 ───────────────────────────────────────────────────────────
    def _previews(self):
        return [w for w in (
            getattr(self, "view_img_src", None), getattr(self, "view_img_dst", None),
            getattr(self, "view_vid_src", None), getattr(self, "view_vid_dst", None),
        ) if w is not None]

    def _make_compare(self, exts, src_hint: str, dst_hint: str):
        """左原图（可拖入）+ 右完成图，两边等宽等高。"""
        row = QWidget()
        row.setStyleSheet("background:transparent;")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)

        src = _DropPreview(exts, src_hint, interactive=True, caption="原图")
        dst = _DropPreview(exts, dst_hint, interactive=False, caption="完成图")
        dst.set_lines(["尚未处理"])
        h.addWidget(src, 1)
        h.addWidget(dst, 1)
        return row, src, dst

    def _style_tabs(self):
        tabs = getattr(self, "tabs", None)
        if tabs is None:
            return
        try:
            tabs.setStyleSheet(fmt(TAB_QSS + VIDEO_TAB_QSS))
        except Exception:
            pass
        first = "true" if tabs.currentIndex() == 0 else "false"
        tabs.setProperty("firstSelected", first)
        st = tabs.style()
        if st is not None:
            st.unpolish(tabs)
            st.polish(tabs)
        tabs.update()

    def _on_tab_changed(self, _index: int = 0):
        self._style_tabs()
        self._mark_dirty()

    def _restyle(self):

        for c in self._cards:
            try:
                restyle_card_frame(c)
            except Exception:
                pass
        for t in self._titles:
            try:
                restyle_card_title(t)
            except Exception:
                pass
        mut = "color:%s;background:transparent;border:none;" % tk("text_mut")
        for lb in self._mut_labels:
            lb.setStyleSheet(mut)
        self.lbl_pct.setStyleSheet(mut)
        try:
            self.bar.setStyleSheet(fmt(SCAN_PROGRESS_QSS))
        except Exception:
            pass
        self._apply_status_color()
        self._refresh_model_status()
        self._paint_color_btn()
        self._style_tabs()
        for v in self._previews():
            v.update()

    def _apply_status_color(self):
        color = {"ok": tk("ok"), "err": tk("err")}.get(self._status_kind, tk("text"))
        self.lbl_status.setStyleSheet("color:%s;background:transparent;border:none;" % color)

    def _status(self, text: str, kind: str = "idle"):
        self._status_kind = kind
        self.lbl_status.setText(text)
        self._apply_status_color()

    def _paint_color_btn(self):
        r, g, b = self._custom_rgb
        self.btn_color.setStyleSheet(
            "QPushButton{background:rgb(%d,%d,%d);border:1px solid %s;border-radius:4px;}"
            "QPushButton:disabled{background:rgba(%d,%d,%d,90);}" % (r, g, b, tk("border_3"), r, g, b))

    def _sync_fmt_ui(self):
        key = self._video_fmt()
        self.btn_color.setEnabled(key == "custom" and not bool(self._busy_kind))
        if key == "webm":
            self.chk_audio.setToolTip("透明 WebM 的音轨编码为 Opus")
        elif key == "pngseq":
            self.chk_audio.setToolTip("有音轨时，会在序列文件夹里另存 音轨.m4a")
        else:
            self.chk_audio.setToolTip("")
        hint = getattr(self, "lbl_vid_hint", None)
        if hint is not None:
            hint.setText(_VIDEO_FMT_HINTS.get(key, ""))

    def _image_fmt(self) -> str:
        b = self._img_fmt_group.checkedButton()
        return str(b.property("fmtKey")) if b is not None else _IMAGE_FMT_DEFAULT

    def _on_img_fmt_changed(self):
        key = self._image_fmt()
        self.lbl_img_hint.setText(_IMAGE_FMT_HINTS.get(key, ""))
        self._mark_dirty()

    def _on_vid_fmt_changed(self):
        self._sync_fmt_ui()
        self._mark_dirty()

    def _video_fmt(self) -> str:
        b = self._fmt_group.checkedButton()
        return str(b.property("fmtKey")) if b is not None else _VIDEO_FMT_DEFAULT

    def _set_fmt_radio(self, radios: dict, key: str, default: str):
        k = key if key in radios else default
        btn = radios.get(k)
        if btn is not None:
            btn.setChecked(True)

    def set_prefs_dirty_callback(self, cb):
        self._prefs_dirty_cb = cb

    def _mark_dirty(self, *_args):
        if self._applying:
            return
        cb = self._prefs_dirty_cb
        if callable(cb):
            cb()

    def export_settings(self) -> dict:
        path = (self._out_dir or "").replace(chr(92), "/")
        return {
            "save_path": path,
            "image_fmt": self._image_fmt(),
            "video_fmt": self._video_fmt(),
            "save_mask": bool(self.chk_mask.isChecked()),
            "audio": bool(self.chk_audio.isChecked()),
            "custom_rgb": list(self._custom_rgb),
            "sub_page": "video" if self.tabs.currentIndex() == 1 else "image",
        }

    def apply_settings(self, data: dict):
        d = data or {}
        self._applying = True
        try:
            sp = str(d.get("save_path") or "").strip().replace(chr(92), "/")
            if sp:
                self._out_dir = sp
                self.inp_out.setText(sp)
            self._set_fmt_radio(self._img_fmt_radios, str(d.get("image_fmt") or ""), _IMAGE_FMT_DEFAULT)
            self.lbl_img_hint.setText(_IMAGE_FMT_HINTS.get(self._image_fmt(), ""))
            self._set_fmt_radio(self._fmt_radios, str(d.get("video_fmt") or ""), _VIDEO_FMT_DEFAULT)
            self.chk_mask.setChecked(bool(d.get("save_mask")))
            if "audio" in d:
                self.chk_audio.setChecked(bool(d.get("audio")))
            rgb = d.get("custom_rgb")
            if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
                try:
                    self._custom_rgb = tuple(max(0, min(255, int(v))) for v in rgb)
                except (TypeError, ValueError):
                    pass
            self._sync_fmt_ui()
            self._paint_color_btn()
            sub = str(d.get("sub_page") or "image").strip().lower()
            self.tabs.setCurrentIndex(1 if sub == "video" else 0)
            self._style_tabs()
        finally:
            self._applying = False

    def _refresh_model_status(self):
        p = _model_path()
        try:
            ok = os.path.isfile(p) and os.path.getsize(p) > 100_000_000
            size = os.path.getsize(p) if ok else 0
        except OSError:
            ok, size = False, 0
        if ok:
            self.lbl_model.setText("模型：BEN3 开源版 · model/BEN3/ben3.pth（%s）· 显卡推理" % _fmt_size(size))
            self.lbl_model.setStyleSheet("color:%s;background:transparent;border:none;" % tk("text_mut"))
        else:
            self.lbl_model.setText("缺少模型：请运行 python tools\\download_models.py --only ben3，"
                                   "或把 ben3.pth 放到 model/BEN3/")
            self.lbl_model.setStyleSheet("color:%s;background:transparent;border:none;" % tk("err"))
        self._model_ok = ok
        self._set_busy(self._busy_kind)

    # ── 输入 ───────────────────────────────────────────────────────────
    def _pick_images(self):
        start = os.path.dirname(self._img_inputs[0]) if self._img_inputs else ""
        paths, _ = QFileDialog.getOpenFileNames(self, "选择图片", start, _IMG_FILTER)
        if paths:
            self._set_images(paths)

    def _set_images(self, paths):
        paths = [p for p in paths if os.path.splitext(p)[1].lower() in _IMG_EXTS and os.path.isfile(p)]
        if not paths:
            return
        self._img_inputs = paths
        pix = QPixmap(paths[0])
        info = os.path.basename(paths[0])
        if len(paths) > 1:
            info = "已选 %d 张 · 首张 %s" % (len(paths), info)
        elif not pix.isNull():
            info = "%s · %d×%d" % (info, pix.width(), pix.height())
        self.view_img_src.set_pixmap(pix, checker=False, lines=[info])
        self.view_img_dst.set_lines(["尚未处理"])
        self._status("已选图片 %d 张，点「开始抠图」" % len(paths))

    def _pick_video(self):
        start = os.path.dirname(self._vid_input) if self._vid_input else ""
        path, _ = QFileDialog.getOpenFileName(self, "选择视频", start, _VID_FILTER)
        if path:
            self._set_video(path)

    def _set_video(self, path: str):
        if not path or not os.path.isfile(path):
            return
        self._vid_input = path
        try:
            size = _fmt_size(os.path.getsize(path))
        except OSError:
            size = ""
        cap = "%s · %s" % (os.path.basename(path), size) if size else os.path.basename(path)
        pix = _grab_video_frame(path)
        if pix is not None and not pix.isNull():
            self.view_vid_src.set_pixmap(pix, checker=False, lines=[cap])
        else:
            self.view_vid_src.set_lines([cap, "点「开始抠视频」"])
        self.view_vid_dst.set_lines(["尚未处理"])
        self._status("已选视频：%s" % os.path.basename(path))

    def _pick_color(self):
        c = QColorDialog.getColor(QColor(*self._custom_rgb), self, "自定义底色")
        if c.isValid():
            self._custom_rgb = (c.red(), c.green(), c.blue())
            self._paint_color_btn()
            self._mark_dirty()

    def _pick_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", self._out_dir)
        if d:
            self._out_dir = d.replace("\\", "/")
            self.inp_out.setText(self._out_dir)
            self._mark_dirty()

    def _open_out_dir(self):
        try:
            os.makedirs(self._out_dir, exist_ok=True)
        except Exception:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._out_dir))

    # ── 任务 ───────────────────────────────────────────────────────────
    def _set_busy(self, kind: str):
        self._busy_kind = kind
        busy = bool(kind)
        ok = bool(getattr(self, "_model_ok", False))
        self.btn_img_run.setEnabled(not busy and ok)
        self.btn_vid_run.setEnabled(not busy and ok)
        self.btn_cancel.setEnabled(busy)
        self.btn_out_change.setEnabled(not busy)
        self.btn_img_run.setText("抠图中…" if kind == "image" else "开始抠图")
        self.btn_vid_run.setText("抠视频中…" if kind == "video" else "开始抠视频")

    def _start(self, meta: dict, kind: str):
        if self._worker is not None:
            return
        try:
            os.makedirs(self._out_dir, exist_ok=True)
        except Exception as e:
            self._status("输出目录不可用：%s" % e, "err")
            return
        meta["out_dir"] = self._out_dir
        meta["model"] = _model_path()
        w = _Ben3Worker(meta)
        w.progress.connect(self._on_progress)
        w.stage.connect(lambda s: self._status(s))
        w.finished_ok.connect(self._on_ok)
        w.finished_err.connect(self._on_err)
        w.cancelled.connect(self._on_cancelled)
        w.finished.connect(self._on_thread_done)
        self._worker = w
        self._t_start = time.perf_counter()
        self.bar.setValue(0)
        self.lbl_pct.setText("0%")
        self._set_busy(kind)
        self._status("正在启动 BEN3（首次加载模型约需十几秒到一两分钟）")
        w.start()

    def _run_images(self):
        if not self._img_inputs:
            self._pick_images()
            if not self._img_inputs:
                return
        self._start({"mode": "image", "inputs": list(self._img_inputs),
                     "image_fmt": self._image_fmt(),
                     "save_mask": self.chk_mask.isChecked()}, "image")

    def _run_video(self):
        if not self._vid_input:
            self._pick_video()
            if not self._vid_input:
                return
        fmt_key = self._video_fmt()
        meta = {"mode": "video", "inputs": [self._vid_input], "video_fmt": fmt_key,
                "audio": self.chk_audio.isChecked(), "batch": 4}
        if fmt_key == "custom":
            meta["rgb"] = list(self._custom_rgb)
        self._start(meta, "video")

    def _cancel(self):
        w = self._worker
        if w is not None:
            self._status("正在取消…")
            w.stop()

    def _on_progress(self, n: int):
        self.bar.setValue(n)
        self.lbl_pct.setText("%d%%" % n)

    def _elapsed(self) -> str:
        return "%.1fs" % (time.perf_counter() - self._t_start)

    def _on_ok(self, outs: list, infos: list, preview: str):
        kind = self._busy_kind
        self._on_progress(100)
        names = [os.path.basename(p) for p in outs]
        extra = "；".join(i for i in infos if i.startswith("显存"))
        msg = "完成（用时 %s）：%s" % (self._elapsed(), "、".join(names[:4]) + (" 等" if len(names) > 4 else ""))
        if extra:
            msg += "  ·  " + extra
        self._status(msg, "ok")
        if kind == "image":
            pngs = [p for p in outs if not p.endswith("_遮罩.png")]
            if pngs:
                pix = QPixmap(pngs[-1])
                checker = self._image_fmt() in ("png", "webp")
                self.view_img_dst.set_pixmap(pix, checker=checker, lines=["完成：" + os.path.basename(pngs[-1])])
        elif kind == "video":
            shown = outs[0] if outs else ""
            name = os.path.basename(shown.rstrip("/" + chr(92)))
            pix = QPixmap(preview) if preview and os.path.isfile(preview) else None
            if pix is not None and not pix.isNull():
                self.view_vid_dst.set_pixmap(
                    pix, checker=self._video_fmt() in ("webm", "pngseq"),
                    lines=["完成：" + name],
                )
            else:
                self.view_vid_dst.set_lines(["完成：" + name, "点「打开目录」查看"])
            if preview:
                try:
                    os.remove(preview)
                except OSError:
                    pass
        log.info("BEN3 完成 kind=%s outs=%s infos=%s", kind, outs, infos)

    def _on_err(self, msg: str):
        self._status("失败：%s" % msg, "err")
        log.warning("BEN3 失败：%s", msg)

    def _on_cancelled(self):
        self._status("已取消")
        self.bar.setValue(0)
        self.lbl_pct.setText("")
        # 清掉视频半成品目录（*.part）
        try:
            for name in os.listdir(self._out_dir):
                if name.endswith(".part") and "_BEN3_" in name:
                    shutil.rmtree(os.path.join(self._out_dir, name), ignore_errors=True)
        except Exception:
            pass

    def _on_thread_done(self):
        w = self._worker
        self._worker = None
        if w is not None:
            w.deleteLater()
        self._set_busy("")

    # ── 主窗口回调 ─────────────────────────────────────────────────────
    def on_enter(self):
        self._refresh_model_status()

    def shutdown(self):
        w = self._worker
        if w is not None:
            try:
                w.stop()
                w.wait(3000)
            except Exception:
                pass