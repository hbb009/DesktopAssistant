# -*- coding: utf-8 -*-
"""
page_image_proc.py  —  图片处理

侧栏「助手 · 主手脚」：粘贴助手 与 积分计算 之间。

布局（比例锁定，随窗口缩放，分区不可拖拽改）：
  · 上 60% / 下 40%
  · 上：左 70%（拖放 / 粘贴 / 选图 / 预览） / 右 30%（缩小 · 放大 · 切割 · 抠图 · 更多修改；未点开只显示标题，点开才展开；底栏格式+保存）
  · 中：在线 OCR / 本地 OCR / 中转站
  · 下：全宽「输出预览」——纵向滚动图片卡（文件名 / 分辨率·大小同行），单击在图片预览区查看

输出目录：公共保存根下 ImageProc；偏好：records/user.txt → image_proc 段。
JPG 固定最高品质（quality=100），无品质控件。
"""

from __future__ import annotations

from styles.action_buttons import mark_action
import io
import os
import re
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from collections import deque
from datetime import datetime
import hashlib
from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt, QSize, QUrl, QTimer, pyqtSignal, QThread, QRectF, QPointF, QEvent
from PyQt5.QtGui import (
    QPixmap, QImage, QImageReader, QDesktopServices, QDragEnterEvent, QDropEvent,
    QPainter, QColor, QPen, QBrush, QPainterPath,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog,
    QRadioButton, QButtonGroup, QSizePolicy, QApplication, QScrollArea,
    QFrame, QGridLayout, QLayout, QToolButton, QDialog, QTextEdit, QMessageBox,
    QCheckBox,
)

from styles.style_all import (
    PAGE_COLUMN_GAP, PAGE_ROW_GAP,
    install_card_title,
    restyle_card_title,
    restyle_card_frame,
    make_card,
    apply_medium_button,
    apply_btn_download,
    BTN_DOWNLOAD_QSS,
    theme,
    tk,
    set_message_box_selectable,
    attach_ok_auto_close,
    CARD_LEFT_GAP,
    CARD_TOP_GAP,
    CARD_RIGHT_GAP,
    CARD_BOTTOM_GAP,
    CARD_RADIUS,
    LIVE_BUTTON_H,
    sp,
)
from styles.file_drop import paint_drop_hint, file_drop_style
from utils.flow_layout import FlowLayout
from utils.logger import get_logger
from utils.file_utils import ensure_dir

log = get_logger(__name__)

# 支持的输入扩展
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
_IMG_FILTER = "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif);;所有文件 (*.*)"

# 与 ui_main / page_paste 相同：程序自己写入剪贴板时带上，避免再被自动粘贴吃回去
_HISTORY_COPY_MIME = "application/x-desktop-assistant-history-copy"

# JPG 最高品质（本页凡写 JPG 统一使用，不暴露滑条）
_JPG_QUALITY = 100
_JPG_SUBSAMPLING = 0  # 4:4:4

# Upscayl / Real-ESRGAN（ncnn-vulkan）：6 个 4× 模型，按钮六选一
# id = model/upscayl 下 .bin/.param 的文件名（无后缀）
# 第四项：输出文件名里的「操作方式」（与缩小/切割并列）
_UPSCAYL_MODELS = (
    ("realesrgan-x4plus", "提高清晰度", "提高清晰度 · REAL-ESRGAN", "放大清晰"),
    ("realesrgan-x4fast", "快速模式", "快速模式 · FAST REAL-ESRGAN", "放大快速"),
    ("remacri", "增强效果", "增强效果 · REMACRI", "放大增强"),
    ("ultramix_balanced", "提高饱和度", "提高色彩饱和度 · ULTRAMIXBALANCED", "放大饱和"),
    ("ultrasharp", "清晰锐化", "提高清晰度和边缘锐化 · ULTRASHARP", "放大锐化"),
    ("realesrgan-x4plus-anime", "数字艺术", "数字艺术-提高颜色和纹理细节 · DIGITALART", "放大数字艺术"),
)
_UPSCAYL_FILE_TAG = {m[0]: m[3] for m in _UPSCAYL_MODELS}

_SPLIT_FILE_TAGS = ("切割左上", "切割右上", "切割左下", "切割右下")
_UPSCAYL_DEFAULT = "realesrgan-x4plus"
_UPSCAYL_DIRECT_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_UPSCAYL_IDS = {m[0] for m in _UPSCAYL_MODELS}
_UPSCAYL_SCALE_MIN = 2
_UPSCAYL_SCALE_MAX = 6
_UPSCAYL_SCALE_DEFAULT = 4
_OP_KEYS = ("scale", "upscale", "split", "matting", "more")
_OP_STATUS_NAMES = {
    "scale": "缩小",
    "upscale": "放大",
    "split": "切割",
    "matting": "抠图",
    "more": "修改",
}
_OP_STATUS_MAX = 10

# 版面锁定比例（窗口缩放时保持，分区不可拖拽改）
_LAYOUT_LEFT_FRAC = 0.70  # 左上 : 右上 = 7 : 3
_LAYOUT_TOP_FRAC = 0.60   # 上 : 下 = 3 : 2


def _has_pillow() -> bool:
    try:
        from PIL import Image  # noqa: F401
        _allow_large_pil()
        return True
    except Exception:
        return False


def _allow_large_pil() -> None:
    """本页会 2×–6× 超分，输出常超过 Pillow 默认 ~89MP 上限。

    不关会刷 DecompressionBombWarning，再大则直接拒绝打开。
    只在图片处理里放开，启动时扫 ImageProc / 再编辑大图才需要。
    """
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
    except Exception:
        pass


def _unique_path(dir_path: str, base: str, ext: str) -> str:
    """dir/base.ext，重名则 base_1.ext、base_2…（临时文件 / 剪贴板用）。"""
    ext = ext if ext.startswith(".") else f".{ext}"
    candidate = os.path.join(dir_path, f"{base}{ext}")
    if not os.path.exists(candidate):
        return candidate
    n = 1
    while True:
        candidate = os.path.join(dir_path, f"{base}_{n}{ext}")
        if not os.path.exists(candidate):
            return candidate
        n += 1


def _mime_is_image(fmt: str) -> bool:
    low = (fmt or "").lower()
    if "html" in low or low.startswith("text/"):
        return False
    return any(k in low for k in (
        "image/", "png", "jpeg", "jpg", "bmp", "gif", "webp", "tiff", "jfif",
    ))


def _clipboard_image():
    """只读取图片内容。资源管理器的文件操作即使附带缩略图也跳过。"""
    cb = QApplication.clipboard()
    if cb is None:
        return None
    try:
        md = cb.mimeData()
        if md is None or any(url.isLocalFile() for url in md.urls()):
            return None
        formats = md.formats()
        file_formats = {"shell idlist array", "filename", "filenamew", "filegroupdescriptor",
                        "filegroupdescriptorw", "preferred dropeffect", "cf_hdrop"}
        for fmt in formats:
            native = fmt.lower().partition(";value=")[2].strip('"')
            if native in file_formats or fmt.lower() in file_formats:
                return None
        if md.hasImage():
            img = md.imageData()
            if isinstance(img, QPixmap):
                img = img.toImage()
            if isinstance(img, QImage) and not img.isNull():
                return img.copy()
    except Exception:
        return None
    for fmt in formats:
        if not _mime_is_image(fmt):
            continue
        try:
            raw = bytes(md.data(fmt))
        except Exception:
            continue
        if not raw:
            continue
        im = QImage()
        if im.loadFromData(raw) and not im.isNull() and im.width() > 0:
            return im
    return None


def _pref_bool(value, default: bool = False) -> bool:
    """user.txt 里的开关：兼容 bool / 0-1 / true-false。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on", "y"):
        return True
    if s in ("0", "false", "no", "off", "n", ""):
        return False
    return default


def _clipboard_seq():
    """Windows 剪贴板世代号；读失败时返回 None。"""
    try:
        import ctypes
        return int(ctypes.windll.user32.GetClipboardSequenceNumber())
    except Exception:
        return None


def _clipboard_fingerprint(img) -> Optional[tuple]:
    """当前剪贴板图片的廉价指纹：(世代号, 内容标识)。"""
    seq = _clipboard_seq()
    if img is None or img.isNull():
        return None
    w, h = int(img.width()), int(img.height())
    digest = ""
    try:
        nbytes = int(img.byteCount()) if hasattr(img, "byteCount") else int(img.sizeInBytes())
        ptr = img.constBits() if hasattr(img, "constBits") else img.bits()
        try:
            ptr.setsize(nbytes)
        except Exception:
            pass
        raw = bytes(ptr) if nbytes > 0 else b""
        hh = hashlib.sha1()
        hh.update(("%dx%d:%d" % (w, h, len(raw))).encode("ascii"))
        if raw:
            hh.update(raw[:4096])
            if len(raw) > 8192:
                mid = len(raw) // 2
                hh.update(raw[mid:mid + 4096])
                hh.update(raw[-4096:])
            elif len(raw) > 4096:
                hh.update(raw[4096:])
        digest = hh.hexdigest()
    except Exception:
        try:
            digest = "ck:%s" % int(img.cacheKey())
        except Exception:
            digest = "%dx%d" % (w, h)
    return (seq, ("image", w, h, digest))



def _clip_content_reliable(content) -> bool:
    """路径或像素哈希可用时，比世代号更准。"""
    if not content:
        return False
    kind = content[0] if isinstance(content, tuple) else None
    if kind == "path":
        return True
    if kind == "image" and len(content) >= 4:
        digest = str(content[3] or "")
        return bool(digest) and not digest.startswith("ck:")
    return False


def _src_stem(path: str) -> str:
    """当前图的「原名」（无扩展名）；去掉 Windows 非法字符。"""
    name = os.path.splitext(os.path.basename(path or ""))[0]
    name = (name or "image").strip()
    for ch in '<>:"/\\|?*':
        name = name.replace(ch, "_")
    return name or "image"


def _max_op_version(dir_path: str, stem: str, date: str, ops, ext: str) -> int:
    """已有 {stem}_{date}_{op}_{NN} 的最大版本号；没有则 0。"""
    ext_l = (ext if str(ext).startswith(".") else f".{ext}").lower()
    if isinstance(ops, str):
        ops = (ops,)
    prefixes = [f"{stem}_{date}_{op}_" for op in ops]
    max_n = 0
    try:
        names = os.listdir(dir_path)
    except OSError:
        return 0
    for name in names:
        base, e = os.path.splitext(name)
        if e.lower() != ext_l:
            continue
        for prefix in prefixes:
            if not base.startswith(prefix):
                continue
            tail = base[len(prefix):]
            if tail.isdigit():
                try:
                    max_n = max(max_n, int(tail))
                except (TypeError, ValueError):
                    pass
            break
    return max_n


def _op_save_path(dir_path: str, stem: str, op: str, ext: str, ver: int = None) -> str:
    """原名_日期_操作方式_版本号（版本从 01 起）。ver 给定则用该号。"""
    date = datetime.now().strftime("%Y%m%d")
    ext = ext if str(ext).startswith(".") else f".{ext}"
    if ver is None:
        ver = _max_op_version(dir_path, stem, date, (op,), ext) + 1
    if ver < 1:
        ver = 1
    return os.path.join(dir_path, f"{stem}_{date}_{op}_{ver:02d}{ext}")


def _open_pil(path: str):
    from PIL import Image, ImageOps
    _allow_large_pil()
    img = Image.open(path)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        log.debug("EXIF 方向校正失败 path=%s", path, exc_info=True)
    return img


def _to_rgb_for_jpg(img):
    from PIL import Image
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        return bg
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _save_jpg(img, path: str) -> None:
    rgb = _to_rgb_for_jpg(img)
    rgb.save(
        path,
        format="JPEG",
        quality=_JPG_QUALITY,
        subsampling=_JPG_SUBSAMPLING,
        optimize=True,
    )


def _qimage_to_pil(qimg: QImage):
    """剪贴板位图交给 Pillow 存成 JPG。"""
    from PyQt5.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if qimg is None or qimg.isNull() or not qimg.save(buf, "PNG"):
        raise RuntimeError("无法读取剪贴板图片")
    data = bytes(buf.data())
    buf.close()
    from PIL import Image

    return Image.open(io.BytesIO(data))


def _save_png(img, path: str) -> None:
    if img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        img = img.convert("RGBA")
    img.save(path, format="PNG", optimize=True)


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


def _read_image_meta(path: str) -> tuple:
    """返回 (w, h, size_bytes)。只读文件头，不把整张图解码进内存。"""
    size = 0
    try:
        size = os.path.getsize(path)
    except OSError:
        pass
    w = h = 0
    try:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        sz = reader.size()
        if sz.isValid():
            w, h = sz.width(), sz.height()
    except Exception:
        pass
    return w, h, size


def _read_output_thumb(path, width, height):
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and size.width() > 0 and size.height() > 0:
        scale = min(width / size.width(), height / size.height())
        reader.setScaledSize(QSize(max(1, int(size.width() * scale)), max(1, int(size.height() * scale))))
    return reader.read(), size


def _pil_to_qpixmap(img) -> QPixmap:
    """把 Pillow 图转成 QPixmap，供未落盘的预览使用。"""
    tmp = img
    if tmp.mode not in ("RGB", "RGBA"):
        tmp = tmp.convert("RGBA")
    buf = io.BytesIO()
    tmp.save(buf, format="PNG")
    pm = QPixmap()
    pm.loadFromData(buf.getvalue())
    return pm


def _pil_transpose_flag(name: str):
    from PIL import Image as PILImage
    src = getattr(PILImage, "Transpose", PILImage)
    return getattr(src, name)


def _upscayl_model_ok(folder: str, name: str) -> bool:
    if not folder or not name:
        return False
    return (
        os.path.isfile(os.path.join(folder, name + ".bin"))
        and os.path.isfile(os.path.join(folder, name + ".param"))
    )


def _upscayl_exe_and_models() -> Tuple[str, str]:
    """返回 (upscayl-bin.exe, 模型目录)。优先项目 model/upscayl，其次本机 Upscayl 安装目录。"""
    local = ""
    try:
        from utils.app_paths import model_file
        local = model_file("upscayl")
    except Exception:
        local = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "model", "upscayl",
        )
    pf_exe = os.path.join(
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        "Upscayl", "resources", "bin", "upscayl-bin.exe",
    )
    pf_models = os.path.join(
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        "Upscayl", "resources", "models",
    )
    local_exe = os.path.join(local, "upscayl-bin.exe") if local else ""
    local_models = os.path.join(local, "models") if local else ""
    pairs = (
        (local_exe, local_models),
        (local_exe, local),
        (pf_exe, local_models),
        (pf_exe, pf_models),
    )
    for exe, models in pairs:
        if exe and os.path.isfile(exe) and _upscayl_model_ok(models, _UPSCAYL_DEFAULT):
            return exe, models
    return local_exe if os.path.isfile(local_exe) else "", local or ""


class _UpscaylWorker(QThread):
    """调用 upscayl-bin 做超分；-z 固定模型 4×，-s 为输出倍数 2–6。"""

    progress = pyqtSignal(int)
    finished_ok = pyqtSignal(str)
    finished_err = pyqtSignal(str)

    def __init__(
        self, exe: str, model_dir: str, model_name: str, src: str, dst: str,
        scale: int = 4,
    ):
        super().__init__()
        self._exe = exe
        self._model_dir = model_dir
        self._model_name = model_name
        self._src = src
        self._dst = dst
        try:
            self._scale = max(_UPSCAYL_SCALE_MIN, min(_UPSCAYL_SCALE_MAX, int(scale)))
        except (TypeError, ValueError):
            self._scale = _UPSCAYL_SCALE_DEFAULT
        self._cancel = False
        self._proc = None

    def stop(self):
        self._cancel = True
        try:
            self.requestInterruption()
        except Exception:
            pass
        proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def run(self):
        cmd = [
            self._exe,
            "-i", self._src,
            "-o", self._dst,
            "-m", self._model_dir,
            "-n", self._model_name,
            "-z", "4",
            "-s", str(self._scale),
            "-f", "png",
        ]
        env = os.environ.copy()
        exe_dir = os.path.dirname(self._exe)
        env["PATH"] = exe_dir + os.pathsep + env.get("PATH", "")
        try:
            kw = dict(
                args=cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=exe_dir or None,
            )
            if os.name == "nt":
                kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            self._proc = subprocess.Popen(**kw)
            pct_re = re.compile(rb"(\d+(?:\.\d+)?)\s*%")
            last = -1
            buf = b""
            while True:
                if self._cancel or self.isInterruptionRequested():
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                    return
                chunk = self._proc.stdout.read(256) if self._proc.stdout else b""
                if not chunk:
                    break
                buf += chunk
                while True:
                    m = pct_re.search(buf)
                    if not m:
                        if len(buf) > 4096:
                            buf = buf[-512:]
                        break
                    try:
                        pct = int(float(m.group(1)))
                    except (TypeError, ValueError):
                        pct = last
                    buf = buf[m.end():]
                    if pct != last:
                        last = pct
                        self.progress.emit(max(0, min(100, pct)))
            code = self._proc.wait()
        except Exception as e:
            if not self._cancel:
                self.finished_err.emit("%s: %s" % (type(e).__name__, e))
            return
        if self._cancel:
            return
        ok_file = os.path.isfile(self._dst) and os.path.getsize(self._dst) >= 32
        if code != 0 or not ok_file:
            self.finished_err.emit("放大失败（退出码 %s）" % code)
            return
        self.progress.emit(100)
        self.finished_ok.emit(self._dst)


def _birefnet_onnx_path() -> str:
    try:
        from utils.matting_job import find_birefnet_onnx
        return find_birefnet_onnx() or ""
    except Exception:
        log.debug("查找 BiRefNet 模型失败", exc_info=True)
        return ""


class _MattingWorker(QThread):
    """无 Qt 子进程跑 BiRefNet-general；stdout 的 PCT n 作进度。"""

    progress = pyqtSignal(int)
    finished_ok = pyqtSignal(str)
    finished_err = pyqtSignal(str)

    def __init__(self, src: str, dst: str, model: str = ""):
        super().__init__()
        self._src = src
        self._dst = dst
        self._model = model or ""
        self._cancel = False
        self._proc = None

    def stop(self):
        self._cancel = True
        try:
            self.requestInterruption()
        except Exception:
            pass
        proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def run(self):
        import json
        import tempfile

        td = tempfile.mkdtemp(prefix="da_matting_")
        meta_path = os.path.join(td, "meta.json")
        payload = {"image": self._src, "out": self._dst}
        if self._model:
            payload["model"] = self._model
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
        except Exception as e:
            self.finished_err.emit("无法写任务文件：%s" % e)
            return
        try:
            from utils.app_paths import app_root, is_frozen
            frozen = is_frozen()
            root = app_root()
        except Exception:
            frozen = bool(getattr(sys, "frozen", False)) or hasattr(sys, "_MEIPASS")
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if frozen:
            cmd = [sys.executable, "--matting-job", meta_path]
        else:
            cmd = [sys.executable, "-m", "utils.matting_job", meta_path]
        env = os.environ.copy()
        env.setdefault("OMP_NUM_THREADS", "1")
        env.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        env["DESKASSIST_MATTING_JOB"] = "1"
        env.pop("QT_PLUGIN_PATH", None)
        env.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
        try:
            kw = dict(
                args=cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=root,
            )
            if os.name == "nt":
                kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            self._proc = subprocess.Popen(**kw)
            pct_re = re.compile(rb"PCT\s+(\d+)")
            last = -1
            buf = b""
            err_tail = b""
            while True:
                if self._cancel or self.isInterruptionRequested():
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                    return
                chunk = self._proc.stdout.read(256) if self._proc.stdout else b""
                if not chunk:
                    break
                buf += chunk
                err_tail = (err_tail + chunk)[-12000:]
                while True:
                    m = pct_re.search(buf)
                    if not m:
                        if len(buf) > 4096:
                            buf = buf[-512:]
                        break
                    try:
                        pct = int(m.group(1))
                    except (TypeError, ValueError):
                        pct = last
                    buf = buf[m.end():]
                    if pct != last:
                        last = pct
                        self.progress.emit(max(0, min(100, pct)))
            code = self._proc.wait()
        except Exception as e:
            if not self._cancel:
                self.finished_err.emit("%s: %s" % (type(e).__name__, e))
            return
        if self._cancel:
            return
        ok_file = os.path.isfile(self._dst) and os.path.getsize(self._dst) >= 32
        if code != 0 or not ok_file:
            detail = ""
            try:
                detail = err_tail.decode("utf-8", errors="replace").strip()
            except Exception:
                detail = ""
            lines = [
                ln.strip() for ln in detail.splitlines()
                if ln.strip() and not ln.startswith("PCT ")
            ]
            prefer = (
                "加载 ONNX", "推理失败", "缺少 ", "找不到", "写出失败",
                "CUDA 不可用", "改用 CPU",
            )
            msg = ""
            for ln in reversed(lines):
                if ln.startswith("*") or set(ln) <= {"*", " "}:
                    continue
                if ln.startswith("EP Error") or ln.startswith("when using") or ln.startswith("Falling back"):
                    continue
                if any(p in ln for p in prefer):
                    msg = ln
                    break
                if not msg:
                    msg = ln
            if not msg:
                msg = "抠图失败（退出码 %s）" % code
            self.finished_err.emit(msg)
            return
        self.progress.emit(100)
        self.finished_ok.emit(self._dst)


# ── 省略标签（对齐抖音页） ─────────────────────────────────────────────────
class _ElideLabel(QLabel):
    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full = text or ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def setFullText(self, text: str):
        self._full = text or ""
        self._apply_elide()

    def _apply_elide(self):
        fm = self.fontMetrics()
        avail = max(0, self.width() - 2)
        super().setText(fm.elidedText(self._full, Qt.ElideRight, avail))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_elide()


# ── 输出图片卡（参考抖音 MediaCard：缩略图 + 信息行） ──────────────────────
def _format_badge_text(path: str) -> str:
    """由扩展名得到类型标识：JPG / PNG；其它取大写扩展名（最多 4 字）。"""
    ext = os.path.splitext(path or "")[1].lower().lstrip(".")
    if ext in ("jpg", "jpeg"):
        return "JPG"
    if ext == "png":
        return "PNG"
    if not ext:
        return "?"
    return ext.upper()[:4]


class OutputImageCard(QFrame):
    """输出预览卡：完整缩略图 + 文件名 / 分辨率·体积同行；单击在图片预览区查看。"""

    THUMB_W = 131
    THUMB_H = 90
    LINE_H = 16
    # 最小窗口宽 920，扣除侧栏和内边距后五张卡含间距共占 677px，缩略图高度保持原值。
    CARD_W = 133
    CARD_H = THUMB_H + 4 + LINE_H * 2 + 6
    BADGE_W = 33
    BADGE_H = 16
    BADGE_MARGIN = 4  # 距缩略图右/下边距

    clicked_open = pyqtSignal(str)  # 文件路径
    edit_requested = pyqtSignal(str)  # 把输出图送回左边再编辑
    delete_requested = pyqtSignal(str)  # 删除对应文件

    def __init__(self, path: str, parent=None, *, preview=None):
        super().__init__(parent)
        self.path = path
        self.setToolTip("点击在图片预览区查看")
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_StyledBackground, True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        # 缩略图容器：底图 + 右下角 EDIT / 类型标签叠层
        self.thumb_host = QWidget()
        self.thumb_host.setFixedSize(self.THUMB_W, self.THUMB_H)
        self.thumb_host.setAttribute(Qt.WA_StyledBackground, True)
        self.thumb_host.setAttribute(Qt.WA_TranslucentBackground, True)
        self.thumb_host.setAutoFillBackground(False)

        self.thumb = QLabel("?", self.thumb_host)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setAttribute(Qt.WA_TranslucentBackground, True)
        self.thumb.setAutoFillBackground(False)
        self.thumb.setGeometry(0, 0, self.THUMB_W, self.THUMB_H)

        badge_x = self.THUMB_W - self.BADGE_W - self.BADGE_MARGIN
        y_del = self.THUMB_H - self.BADGE_H - self.BADGE_MARGIN
        y_fmt = y_del - self.BADGE_MARGIN - self.BADGE_H
        y_edit = y_fmt - self.BADGE_MARGIN - self.BADGE_H

        self.btn_edit = QPushButton("EDIT", self.thumb_host)
        self.btn_edit.setObjectName("ImgProcEditBadge")
        self.btn_edit.setFixedSize(self.BADGE_W, self.BADGE_H)
        self.btn_edit.setCursor(Qt.PointingHandCursor)
        self.btn_edit.setFocusPolicy(Qt.NoFocus)
        self.btn_edit.setToolTip("放到预览区再次编辑")
        self.btn_edit.move(badge_x, y_edit)
        self.btn_edit.clicked.connect(self._on_edit_clicked)

        self.lbl_fmt = QLabel(_format_badge_text(path), self.thumb_host)
        self.lbl_fmt.setObjectName("ImgProcFmtBadge")
        self.lbl_fmt.setFixedSize(self.BADGE_W, self.BADGE_H)
        self.lbl_fmt.setAlignment(Qt.AlignCenter)
        self.lbl_fmt.move(badge_x, y_fmt)

        self.btn_del = QPushButton("DEL", self.thumb_host)
        self.btn_del.setObjectName("ImgProcDelBadge")
        self.btn_del.setFixedSize(self.BADGE_W, self.BADGE_H)
        self.btn_del.setCursor(Qt.PointingHandCursor)
        self.btn_del.setFocusPolicy(Qt.NoFocus)
        self.btn_del.setToolTip("删除此文件（进回收站）")
        self.btn_del.move(badge_x, y_del)
        self.btn_del.clicked.connect(self._on_del_clicked)
        self.btn_edit.raise_()
        self.lbl_fmt.raise_()
        self.btn_del.raise_()
        lay.addWidget(self.thumb_host, 0, Qt.AlignHCenter)

        name = os.path.basename(path)
        if preview is None:
            w, h, nbytes = _read_image_meta(path)
            image, _ = _read_output_thumb(path, self.THUMB_W, self.THUMB_H)
        else:
            image, size, nbytes = preview
            w, h = size.width(), size.height()
        res = f"{w}×{h}" if w and h else "—×—"
        size_s = _fmt_size(nbytes)

        self.lbl_name = _ElideLabel(name)
        self.lbl_name.setFullText(name)
        self.lbl_name.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.lbl_name.setFixedHeight(self.LINE_H)
        lay.addWidget(self.lbl_name)

        self.lbl_info = QLabel(f"{res} · {size_s}")
        self.lbl_info.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.lbl_info.setFixedHeight(self.LINE_H)
        lay.addWidget(self.lbl_info)

        self._selected = False
        self.refresh_theme()
        self._set_thumbnail(image)

    def set_selected(self, on: bool):
        on = bool(on)
        if on == getattr(self, "_selected", False):
            self.update()
            return
        self._selected = on
        self._apply_select_frame()

    def _apply_select_frame(self):
        # 缩略图宿主开了半透明，QSS 边框在 Windows 上经常画不出来；改由 paintEvent 描。
        host = getattr(self, "thumb_host", None)
        if host is not None:
            host.setStyleSheet("background:transparent;border:none;")
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not getattr(self, "_selected", False):
            return
        host = getattr(self, "thumb_host", None)
        if host is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            acc = QColor(tk("accent"))
        except Exception:
            acc = QColor("#eab308")
        r = QRectF(host.geometry()).adjusted(1.0, 1.0, -1.0, -1.0)
        pen = QPen(acc, 2.0)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 3.0, 3.0)

    def refresh_theme(self, *_):
        self.setStyleSheet("QFrame{background:transparent;border:none;}")
        self._apply_select_frame()
        self.thumb.setStyleSheet(
            f"font-size:28px;background:transparent;border:none;"
            f"color:{tk('text_mut')};"
        )
        self.lbl_name.setStyleSheet(
            f"color:{tk('text')};font-size:11px;font-weight:600;"
            f"background:transparent;border:none;"
        )
        # 分辨率 · 大小：比 text_mut 提亮，贴近正文色
        try:
            meta_color = tk("text")
        except Exception:
            meta_color = "#e2e8f0"
        self.lbl_info.setStyleSheet(
            f"color:{meta_color};font-size:10px;"
            f"background:transparent;border:none;"
        )
        self._style_fmt_badge()
        self._style_edit_badge()
        self._style_del_badge()

    def _style_edit_badge(self):
        btn = getattr(self, "btn_edit", None)
        if btn is None:
            return
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            is_dark = True
        accent = "#eab308"
        if is_dark:
            bg = "rgba(15, 23, 42, 0.78)"
        else:
            bg = "rgba(255, 255, 255, 0.88)"
        btn.setStyleSheet(
            f"QPushButton#ImgProcEditBadge{{"
            f"color:{accent};font-size:9px;font-weight:700;"
            f"background:{bg};border:1px solid {accent};"
            f"border-radius:3px;padding:0;}}"
            f"QPushButton#ImgProcEditBadge:hover{{"
            f"color:#111111;background:{accent};}}"
        )

    def _on_edit_clicked(self):
        self.edit_requested.emit(self.path)

    def _on_del_clicked(self):
        self.delete_requested.emit(self.path)

    def _style_del_badge(self):
        btn = getattr(self, "btn_del", None)
        if btn is None:
            return
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            is_dark = True
        accent = "#ef4444"
        if is_dark:
            bg = "rgba(15, 23, 42, 0.78)"
        else:
            bg = "rgba(255, 255, 255, 0.88)"
        btn.setStyleSheet(
            f"QPushButton#ImgProcDelBadge{{"
            f"color:{accent};font-size:9px;font-weight:700;"
            f"background:{bg};border:1px solid {accent};"
            f"border-radius:3px;padding:0;}}"
            f"QPushButton#ImgProcDelBadge:hover{{"
            f"color:#ffffff;background:{accent};}}"
        )

    def _style_fmt_badge(self):
        """类型标签：33×16、1px 描边；PNG 亮绿 / JPG 亮蓝，字号保持 11。"""
        lbl = getattr(self, "lbl_fmt", None)
        if lbl is None:
            return
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            is_dark = True
        kind = (lbl.text() or "").strip().upper()
        if kind == "PNG":
            accent = "#4ade80"  # 亮绿
        elif kind == "JPG":
            accent = "#60a5fa"  # 亮蓝
        else:
            try:
                accent = tk("text_mut")
            except Exception:
                accent = "#94a3b8"
        # 半透明底，保证压在任意缩略图上仍可读
        if is_dark:
            bg = "rgba(15, 23, 42, 0.78)"
        else:
            bg = "rgba(255, 255, 255, 0.88)"
        lbl.setStyleSheet(
            f"QLabel#ImgProcFmtBadge{{"
            f"color:{accent};font-size:11px;font-weight:700;"
            f"background:{bg};border:1px solid {accent};"
            f"border-radius:3px;padding:0;}}"
        )

    def _set_thumbnail(self, img):
        if img.isNull():
            return
        src = QPixmap.fromImage(img)
        if src.isNull():
            return
        scaled = src
        canvas = QPixmap(self.THUMB_W, self.THUMB_H)
        canvas.fill(Qt.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        x = max(0, (self.THUMB_W - scaled.width()) // 2)
        y = max(0, (self.THUMB_H - scaled.height()) // 2)
        painter.drawPixmap(x, y, scaled)
        painter.end()
        self.thumb.setPixmap(canvas)
        if getattr(self, "btn_edit", None) is not None:
            self.btn_edit.raise_()
        if getattr(self, "lbl_fmt", None) is not None:
            self.lbl_fmt.raise_()
        if getattr(self, "btn_del", None) is not None:
            self.btn_del.raise_()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked_open.emit(self.path)
            e.accept()
            return
        super().mousePressEvent(e)


# ── 左侧预览 ───────────────────────────────────────────────────────────────
# 底栏操作键：与 live 同高，避免橙按钮 padding 把「保存」切字
_ACTION_BTN_H = max(26, int(LIVE_BUTTON_H))


def _apply_save_button(btn: QPushButton) -> QPushButton:
    """能写出图片的主操作：全站橙色（BtnDownload），高度够排下汉字。"""
    apply_btn_download(btn)
    try:
        btn.setStyleSheet(
            BTN_DOWNLOAD_QSS
            + "QPushButton#BtnDownload{padding:1px 12px 3px 12px;min-height:24px;}"
        )
        btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        btn.setFixedHeight(int(_ACTION_BTN_H))
        btn.setMinimumWidth(64)
        btn.setCursor(Qt.PointingHandCursor)
    except Exception:
        pass
    return btn


class _ClearPreviewBtn(QToolButton):
    """保存右侧：清除左边预览、恢复本页初始状态。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImgProcClearBtn")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip("清除预览，恢复初始状态")
        self.setFixedSize(int(_ACTION_BTN_H), int(_ACTION_BTN_H))
        self.setAutoRaise(True)

    def enterEvent(self, e):
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        try:
            bd = QColor(tk("border"))
            acc = QColor(tk("accent"))
            if self.isEnabled():
                fg = QColor(tk("text"))
            else:
                fg = QColor(tk("text_mut"))
        except Exception:
            bd = QColor("#25345c")
            acc = QColor("#3a8ee0")
            fg = QColor("#d7def7") if self.isEnabled() else QColor("#9fb0d7")
        hover = self.underMouse() and self.isEnabled()
        r = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        if hover:
            fill = QColor(acc)
            fill.setAlpha(40)
            p.setBrush(QBrush(fill))
            p.setPen(QPen(acc, 1))
        else:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(bd, 1))
        p.drawRoundedRect(r, 6.0, 6.0)
        m = min(w, h) * 0.30
        p.setPen(QPen(fg, 1.8, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(m, m), QPointF(w - m, h - m))
        p.drawLine(QPointF(w - m, m), QPointF(m, h - m))
        p.end()


class _OutputPreviewWorker(QThread):
    batch_ready = pyqtSignal(list)
    BATCH_SIZE = 6

    def __init__(self, folder, parent=None):
        super().__init__(parent)
        self.folder = folder

    def run(self):
        files = []
        try:
            with os.scandir(self.folder) as entries:
                for entry in entries:
                    if self.isInterruptionRequested():
                        return
                    name = entry.name.lower()
                    if name.startswith((".", "_upscale_in", "_matting_in")) or os.path.splitext(name)[1] not in _IMG_EXTS:
                        continue
                    try:
                        if entry.is_file():
                            info = entry.stat()
                            files.append((info.st_mtime, entry.path, info.st_size))
                    except OSError:
                        continue
        except OSError:
            return
        files.sort(key=lambda item: (item[0], item[1].lower()))
        batch = []
        for _, path, nbytes in files:
            if self.isInterruptionRequested():
                return
            image, size = _read_output_thumb(path, OutputImageCard.THUMB_W, OutputImageCard.THUMB_H)
            batch.append((path, (image, size, nbytes)))
            if len(batch) == self.BATCH_SIZE:
                self.batch_ready.emit(batch)
                batch = []
        if batch and not self.isInterruptionRequested():
            self.batch_ready.emit(batch)


class _ImagePreview(QLabel):
    pick_requested = pyqtSignal()
    locate_requested = pyqtSignal()
    paths_dropped = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._src: Optional[QPixmap] = None
        self._checker = False  # PNG / 透明图：灰白格衬底，便于看抠图效果
        self._drop_hover = False
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(120, 120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.show_empty()

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(120, 120)

    def sizeHint(self):
        return QSize(240, 280)

    def refresh_theme(self, *_):
        self._apply_style()

    def _apply_style(self):
        style = "background:transparent;border:none;"
        if self._src is None or self._drop_hover:
            style = file_drop_style("img_proc", active=self._drop_hover)
        self.setStyleSheet(f"QLabel{{{style}padding:0;}}")

    def show_empty(self):
        self.setToolTip("点击选择图片，拖入图片，或按 Ctrl+V 粘贴")
        self._src = None
        self._checker = False
        self._apply_style()
        self.clear()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._src is not None:
            return
        paint_drop_hint(self, "松开即可打开" if self._drop_hover else "拖入图片，或点击选择", "也可按 Ctrl+V 粘贴图片", active=self._drop_hover)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            if self._src is None:
                self.pick_requested.emit()
            else:
                self.locate_requested.emit()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.pick_requested.emit()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _checkerboard(w: int, h: int, cell: int = 10) -> QPixmap:
        """灰白棋盘格，衬在半透明 PNG 下面。"""
        pm = QPixmap(max(1, w), max(1, h))
        light = QColor(255, 255, 255)
        dark = QColor(204, 204, 204)
        painter = QPainter(pm)
        for y in range(0, h, cell):
            for x in range(0, w, cell):
                painter.fillRect(
                    x, y, cell, cell,
                    dark if ((x // cell) + (y // cell)) % 2 else light,
                )
        painter.end()
        return pm

    def set_image_path(self, path: str) -> bool:
        pm = QPixmap(path)
        # 仅 PNG 文件走灰白格（抠图结果也是 .png）
        checker = os.path.splitext(path or "")[1].lower() == ".png"
        return not pm.isNull() and self.set_pixmap(pm, checker=checker)

    def set_pixmap(self, pm: QPixmap, checker: Optional[bool] = None) -> bool:
        if pm is None or pm.isNull():
            self.show_empty()
            return False
        was_empty = self._src is None
        self._src = pm
        self.setToolTip("点击定位源文件，按 Enter 选择其他图片")
        if was_empty:
            self._apply_style()
        if checker is None:
            # 无路径时：有透明通道则同样加衬底（如内存里的工作预览）
            try:
                checker = bool(pm.hasAlphaChannel())
            except Exception:
                checker = False
        self._checker = bool(checker)
        self.setText("")
        self._rescale()
        return True

    def _rescale(self):
        if self._src is None:
            return
        avail = self.size() - QSize(16, 16)
        if avail.width() < 8 or avail.height() < 8:
            return
        scaled = self._src.scaled(avail, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if self._checker and not scaled.isNull():
            canvas = self._checkerboard(scaled.width(), scaled.height())
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawPixmap(0, 0, scaled)
            painter.end()
            self.setPixmap(canvas)
        else:
            self.setPixmap(scaled)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rescale()

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData() and (e.mimeData().hasUrls() or e.mimeData().hasImage()):
            self._drop_hover = True
            self._apply_style()
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._drop_hover = False
        self._apply_style()
        super().dragLeaveEvent(e)

    def dropEvent(self, e: QDropEvent):
        self._drop_hover = False
        self._apply_style()
        md = e.mimeData()
        if md is None:
            return
        if md.hasUrls():
            for url in md.urls():
                p = url.toLocalFile()
                if not p:
                    continue
                ext = os.path.splitext(p)[1].lower()
                if ext in _IMG_EXTS and os.path.isfile(p):
                    self.paths_dropped.emit(p)
                    e.acceptProposedAction()
                    return
        e.ignore()


class _MattingLine(QWidget):
    """抠图进度：固定 2px 占位；空闲不画，开任务才从左往右填色。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImgProcMattingBar")
        self._pct = 0
        self._color = QColor(0, 0, 0, 0)
        self.setFixedHeight(2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("background:transparent;border:none;")

    def sizeHint(self):
        return QSize(80, 2)

    def minimumSizeHint(self):
        return QSize(0, 2)

    def set_progress(self, pct: int, color: str = ""):
        try:
            n = max(0, min(100, int(pct)))
        except (TypeError, ValueError):
            n = 0
        c = QColor(0, 0, 0, 0)
        if n > 0 and color and color != "transparent":
            try:
                c = QColor(color)
            except Exception:
                c = QColor(0, 0, 0, 0)
            if not c.isValid():
                c = QColor(0, 0, 0, 0)
        self._pct = n
        self._color = c
        self.update()

    def paintEvent(self, _e):
        if self._pct <= 0 or self._color.alpha() <= 0:
            return
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        fill_w = max(1, int(round(w * self._pct / 100.0)))
        p = QPainter(self)
        p.fillRect(0, 0, fill_w, h, self._color)


class _ScaleSlider(QWidget):
    """2–6 五档滑条：轨道上 5 个点，当前倍数画在圆形把手上（如 4x）。"""

    valueChanged = pyqtSignal(int)

    HANDLE_D = 22  # 容纳 4x 等两字符；字号 11
    HANDLE_FONT = 11  # 原 9 + 2
    DOT_D = 6
    TRACK_H = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImgProcUpscaleScale")
        self._min = _UPSCAYL_SCALE_MIN
        self._max = _UPSCAYL_SCALE_MAX
        self._value = _UPSCAYL_SCALE_DEFAULT
        self._drag = False
        self._prog = None          # None | "busy" | "run"
        self._prog_pct = 0
        self._prog_color = QColor("#94a3b8")
        self.setMinimumHeight(self.HANDLE_D + 4)
        self.setFixedHeight(self.HANDLE_D + 4)
        self.setMinimumWidth(self.HANDLE_D * 5 + 8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def value(self) -> int:
        return int(self._value)

    def setValue(self, v: int):
        try:
            n = int(v)
        except (TypeError, ValueError):
            n = _UPSCAYL_SCALE_DEFAULT
        n = max(self._min, min(self._max, n))
        if n == self._value:
            self.update()
            return
        self._value = n
        self.update()
        if not self.signalsBlocked():
            self.valueChanged.emit(n)

    def set_progress_busy(self):
        self._prog = "busy"
        self._prog_pct = 0
        self._prog_color = QColor("#94a3b8")
        self.update()

    def set_progress(self, pct: int, color: str = ""):
        self._prog = "run"
        try:
            self._prog_pct = max(0, min(100, int(pct)))
        except (TypeError, ValueError):
            self._prog_pct = 0
        if color:
            try:
                self._prog_color = QColor(color)
            except Exception:
                self._prog_color = QColor(_progress_gradient_color(self._prog_pct))
        else:
            self._prog_color = QColor(_progress_gradient_color(self._prog_pct))
        self.update()

    def hide_progress(self):
        self._prog = None
        self._prog_pct = 0
        self.update()

    def sizeHint(self):
        return QSize(180, self.HANDLE_D + 4)

    def _stops_x(self):
        steps = self._max - self._min
        r = self.HANDLE_D / 2.0
        left = r
        right = max(left, float(self.width()) - r)
        if steps <= 0:
            return [left]
        span = right - left
        return [left + span * i / steps for i in range(steps + 1)]

    def _value_at_x(self, x: float) -> int:
        xs = self._stops_x()
        best_i = 0
        best_d = 1e9
        for i, px in enumerate(xs):
            d = abs(px - x)
            if d < best_d:
                best_d = d
                best_i = i
        return self._min + best_i

    def paintEvent(self, _e):
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            bd = QColor(tk("border"))
            acc = QColor(tk("accent"))
            groov = QColor(tk("panel_deep"))
            mut = QColor(tk("text_mut"))
            is_dark = bool(theme.is_dark)
        except Exception:
            bd = QColor("#25345c")
            acc = QColor("#3a8ee0")
            groov = QColor("#080f1c")
            mut = QColor("#9fb0d7")
            is_dark = True
        handle_fg = QColor("#ffffff") if (is_dark or acc.lightness() < 160) else QColor("#0f172a")
        in_prog = bool(self._prog)
        if not self.isEnabled() and not in_prog:
            acc = mut
            handle_fg = mut

        cy = h / 2.0
        xs = self._stops_x()
        track_y = cy - self.TRACK_H / 2.0
        track = QRectF(xs[0], track_y, max(0.0, xs[-1] - xs[0]), self.TRACK_H)
        p.setPen(QPen(bd, 1))
        p.setBrush(QBrush(groov))
        p.drawRoundedRect(track, 2, 2)

        if in_prog:
            # 进度画在拖拽轨道上；倍数圆暂时不画
            x0, x1 = xs[0], xs[-1]
            tw = max(0.0, x1 - x0)
            if self._prog == "busy":
                by = cy - 0.5
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(QColor("#94a3b8")))
                p.drawRect(QRectF(x0, by, tw, 1.0))
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(QColor("#64748b")))
                p.drawRoundedRect(track, 2, 2)
                pw = tw * (self._prog_pct / 100.0)
                if pw > 0:
                    p.setBrush(QBrush(self._prog_color))
                    p.drawRoundedRect(QRectF(x0, track_y, pw, self.TRACK_H), 2, 2)
            p.end()
            return

        idx = self._value - self._min
        hx = xs[max(0, min(len(xs) - 1, idx))]
        if hx > xs[0]:
            filled = QRectF(xs[0], track_y, hx - xs[0], self.TRACK_H)
            p.setPen(QPen(acc, 1))
            p.setBrush(QBrush(acc))
            p.drawRoundedRect(filled, 2, 2)

        dr = self.DOT_D / 2.0
        for i, px in enumerate(xs):
            v = self._min + i
            if v == self._value:
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(acc if px <= hx else mut))
            p.drawEllipse(QPointF(px, cy), dr, dr)

        hr = self.HANDLE_D / 2.0
        p.setPen(QPen(acc.darker(110) if not is_dark else acc, 1))
        p.setBrush(QBrush(acc))
        p.drawEllipse(QPointF(hx, cy), hr, hr)

        font = self.font()
        font.setPixelSize(self.HANDLE_FONT)
        font.setBold(True)
        p.setFont(font)
        p.setPen(handle_fg)
        p.drawText(
            QRectF(hx - hr, cy - hr, float(self.HANDLE_D), float(self.HANDLE_D)),
            Qt.AlignCenter,
            "%sx" % self._value,
        )

    def mousePressEvent(self, e):
        if self._prog:
            e.accept()
            return
        if e.button() == Qt.LeftButton and self.isEnabled():
            self._drag = True
            self.grabMouse()
            self.setValue(self._value_at_x(e.x()))
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._prog:
            e.accept()
            return
        if self._drag and self.isEnabled():
            self.setValue(self._value_at_x(e.x()))
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._drag:
            self._drag = False
            try:
                self.releaseMouse()
            except Exception:
                pass
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if not self.isEnabled():
            super().keyPressEvent(e)
            return
        if e.key() in (Qt.Key_Left, Qt.Key_Down):
            self.setValue(self._value - 1)
            e.accept()
            return
        if e.key() in (Qt.Key_Right, Qt.Key_Up):
            self.setValue(self._value + 1)
            e.accept()
            return
        super().keyPressEvent(e)


def _progress_gradient_color(pct: int) -> str:
    """与视频下载进度线相同：0–50 红→黄，50–100 黄→绿。"""
    pct = max(0, min(100, int(pct)))
    red, yellow, green = (239, 68, 68), (234, 179, 8), (34, 197, 94)
    if pct <= 50:
        c0, c1, t = red, yellow, pct / 50.0
    else:
        c0, c1, t = yellow, green, (pct - 50) / 50.0
    r = round(c0[0] + (c1[0] - c0[0]) * t)
    g = round(c0[1] + (c1[1] - c0[1]) * t)
    b = round(c0[2] + (c1[2] - c0[2]) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


class _OpGlass(QWidget):
    """盖在冻结功能卡上：灰色蒙层 + 点击激活。"""

    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImgProcOpGlass")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        if parent is not None:
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())
            self.raise_()

    def _fit_parent(self):
        p = self.parentWidget()
        if p is None:
            return
        self.setGeometry(p.rect())
        if self.isVisible():
            self.raise_()

    def eventFilter(self, obj, event):
        if obj is self.parent():
            t = event.type()
            if t in (QEvent.Resize, QEvent.Show):
                self._fit_parent()
        return False

    def showEvent(self, e):
        super().showEvent(e)
        self._fit_parent()

    def paintEvent(self, _e):
        # 折叠成标题时只负责接收点击，不盖灰，标题保持可读。
        if not getattr(self, "_dim", True):
            return
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            is_dark = bool(theme.is_dark)
        except Exception:
            is_dark = True
        if is_dark:
            fill = QColor(8, 14, 28, 168)
        else:
            fill = QColor(226, 232, 240, 176)
        try:
            r = float(sp(CARD_RADIUS))
        except Exception:
            r = float(CARD_RADIUS)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), r, r)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(fill))
        p.drawPath(path)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
            e.accept()
            return
        super().mousePressEvent(e)


class _CardRing(QWidget):
    """盖在「激活功能卡」上的高亮描边环（2px，亮色）。

    只画外框、不占布局、对鼠标透明：改线宽不再影响卡片 sizeHint，
    切换激活区就不会像 QSS border 1px↔2px 那样带动整列卡片抖动。
    与 _OpGlass 同套路：跟随父级尺寸、显示时自动 raise_。
    """

    PEN_W = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()
        if parent is not None:
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())

    def eventFilter(self, obj, event):
        if obj is self.parent():
            t = event.type()
            if t in (QEvent.Resize, QEvent.Show):
                self.setGeometry(obj.rect())
                if self.isVisible():
                    self.raise_()
        return False

    def paintEvent(self, _e):
        w, h = self.width(), self.height()
        if w <= self.PEN_W + 1 or h <= self.PEN_W + 1:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            color = QColor(tk("accent"))
            if theme.is_dark:
                # 暗色下再向亮蓝提亮，激活描边更醒目
                hi = QColor(tk("sel_text"))
                def _m(a, b):
                    return int(round(a + (b - a) * 0.45))
                color = QColor(
                    _m(color.red(), hi.red()),
                    _m(color.green(), hi.green()),
                    _m(color.blue(), hi.blue()),
                )
        except Exception:
            color = QColor("#6db5ff")
        try:
            r = max(2, int(float(sp(CARD_RADIUS)) - 1))
        except Exception:
            r = int(float(CARD_RADIUS) - 1)
        half = self.PEN_W / 2.0
        rect = QRectF(half, half, w - self.PEN_W, h - self.PEN_W)
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
        p.setPen(QPen(color, self.PEN_W))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def mousePressEvent(self, e):
        e.ignore()


class _QuietScroll(QScrollArea):
    """四选区：内容按自身高度，不压扁；滚轮可滑，永不画出滚动条。

    widgetResizable=True 时 Qt 会把内容压进视口来避免出现滚动条，
    六个放大按钮就会叠在一起。这里按内容算高、宽跟视口走。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollBar:horizontal{height:0px;}"
        )

    def setWidget(self, w):
        old = self.widget()
        if old is not None:
            old.removeEventFilter(self)
        super().setWidget(w)
        if w is not None:
            w.setMinimumWidth(0)
            w.installEventFilter(self)
            self._sync()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync()

    def eventFilter(self, obj, event):
        if obj is self.widget() and event.type() in (
            QEvent.LayoutRequest, QEvent.Resize, QEvent.Show,
        ):
            QTimer.singleShot(0, self._sync)
        return super().eventFilter(obj, event)

    def _sync(self):
        inner = self.widget()
        if inner is None:
            return
        vw = max(1, self.viewport().width())
        inner.setMinimumWidth(0)
        inner.setMaximumWidth(16777215)
        hint = inner.sizeHint()
        minh = inner.minimumSizeHint()
        h = max(1, int(hint.height()), int(minh.height()))
        if inner.width() != vw or inner.height() != h:
            inner.setFixedSize(vw, h)


class _RatioRow(QWidget):
    """左右按固定比例切宽。用 setGeometry 摆放，避免 setFixedWidth 把 min=max 锁死。"""

    def __init__(self, left_frac: float = 0.7, spacing: int = 8, parent=None):
        super().__init__(parent)
        self._left_frac = float(left_frac)
        self._spacing = int(spacing)
        self._left = None
        self._right = None
        self._placing = False
        self.setMinimumWidth(0)
        self.setMinimumHeight(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(240, 180)

    def set_columns(self, left: QWidget, right: QWidget):
        self._left = left
        self._right = right
        for w in (left, right):
            w.setParent(self)
            w.setMinimumWidth(0)
            w.setMaximumWidth(16777215)
            w.setMinimumHeight(0)
            w.setMaximumHeight(16777215)
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            w.show()
        self._place()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _place(self):
        if self._left is None or self._right is None or self._placing:
            return
        w = self.width()
        h = self.height()
        if w <= 0 or h <= 0:
            return
        self._placing = True
        try:
            total = max(0, w - self._spacing)
            lw = int(round(total * self._left_frac)) if total else 0
            lw = max(0, min(total, lw))
            rw = total - lw
            # 与第二行输出卡右缘对齐（同属 _RatioCol 的 width），不再额外内缩
            self._left.setMinimumWidth(0)
            self._right.setMinimumWidth(0)
            self._left.setGeometry(0, 0, lw, h)
            self._right.setGeometry(lw + self._spacing, 0, rw, h)
        finally:
            self._placing = False


class _RatioCol(QWidget):
    """上下按固定比例切高。用 setGeometry 摆放，避免 setFixedHeight 把 min=max 锁死。"""

    def __init__(self, top_frac: float = 0.6, spacing: int = 8, parent=None):
        super().__init__(parent)
        self._top_frac = float(top_frac)
        self._spacing = int(spacing)
        self._top = None
        self._bottom = None
        self._placing = False
        self.setMinimumWidth(0)
        self.setMinimumHeight(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(240, 280)

    def set_rows(self, top: QWidget, actions: QWidget, bottom: QWidget):
        self._actions = actions
        self._top = top
        self._bottom = bottom
        for w in (top, actions, bottom):
            w.setParent(self)
            w.setMinimumWidth(0)
            w.setMaximumWidth(16777215)
            w.setMinimumHeight(0)
            w.setMaximumHeight(16777215)
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            w.show()
        self._place()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _place(self):
        if self._top is None or self._bottom is None or self._placing:
            return
        w = self.width()
        h = self.height()
        if w <= 0 or h <= 0:
            return
        self._placing = True
        try:
            bar_height = self._actions.sizeHint().height()
            total = max(0, h - 2 * self._spacing - bar_height)
            th = int(round(total * self._top_frac)) if total else 0
            th = max(0, min(total, th))
            bh = total - th
            self._top.setGeometry(0, 0, w, th)
            self._actions.setGeometry(0, th + self._spacing, w, bar_height)
            self._bottom.setGeometry(0, th + 2 * self._spacing + bar_height, w, bh)
        finally:
            self._placing = False


class _ImgProcOcrWorker(QThread):
    """仅接收磁盘路径；禁止把 QPixmap / QWidget 传入子线程。"""

    finished_ok = pyqtSignal(str, str)  # text, engine
    finished_err = pyqtSignal(str)

    def __init__(self, png_path: str, *, online_key="", cleanup: bool = True, parent=None):
        super().__init__(parent)
        self._online_key = online_key
        self._path = png_path
        self._cleanup = bool(cleanup)
        self._cancel = False

    def stop(self):
        self._cancel = True
        try:
            self.requestInterruption()
        except Exception:
            pass

    def run(self):
        path = self._path
        try:
            if self._cancel or self.isInterruptionRequested():
                return
            if self._online_key:
                from utils.online_ocr import recognize
                text = recognize(path, self._online_key, self.isInterruptionRequested)
                eng = "ocr-space"
            else:
                from utils.windows_ocr import recognize
                text = recognize(path, self.isInterruptionRequested)
                eng = "windows"
                if not text and not self._cancel:
                    self.finished_err.emit("未识别到文字，请尝试更清晰的图片。")
                    return
            if self._cancel or self.isInterruptionRequested():
                return
            self.finished_ok.emit(text, eng)
        except Exception as e:
            if not self._cancel:
                self.finished_err.emit("%s: %s" % (type(e).__name__, e))
        finally:
            if self._cleanup and path:
                try:
                    os.remove(path)
                except Exception:
                    pass


class _ImgProcOcrDialog(QDialog):
    """提取文字结果窗：可编辑文本 + 复制全部，样式跟随当前主题。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("提取文字")
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setMinimumSize(420, 320)
        self.resize(480, 380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        self.lbl = QLabel("引擎：…")
        self.lbl.setWordWrap(False)
        self.lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.led = QLabel("识别中")
        self.led.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.lbl, 1)
        head.addWidget(self.led, 0, Qt.AlignRight | Qt.AlignVCenter)
        lay.addLayout(head)
        self.edit = QTextEdit()
        self.edit.setReadOnly(False)
        self.edit.setPlaceholderText("识别结果将显示在这里…")
        lay.addWidget(self.edit, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_copy = QPushButton("复制全部")
        self.btn_copy.setObjectName("primary")
        self.btn_copy.clicked.connect(self._copy)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.accept)
        row.addWidget(self.btn_copy)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.btn_copy.setEnabled(False)
        self._apply_theme()

    def _apply_theme(self):
        try:
            panel, text = tk("panel"), tk("text")
            mut, border = tk("text_mut"), tk("border")
            inp, p3, b3 = tk("input_bg"), tk("panel_3"), tk("border_3")
            sel, accent = tk("sel_bg"), tk("accent")
        except Exception:
            panel, text, mut = "#ffffff", "#334155", "#64748b"
            border, inp, p3 = "#e2e8f0", "#f8fafc", "#f1f5f9"
            b3, sel, accent = "#cbd5e1", "#eef2ff", "#6366f1"
        self.setStyleSheet(
            "QDialog{background:%s;color:%s;}"
            "QTextEdit{background:%s;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:8px;font-size:13px;}"
            "QLabel{color:%s;background:transparent;}"
            "QPushButton{background:%s;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:6px 14px;min-height:28px;}"
            "QPushButton:hover{background:%s;}"
            "QPushButton#primary{background:%s;color:#fff;border-color:%s;}"
            % (panel, text, inp, text, border, mut, p3, text, b3, sel, accent, accent)
        )
        state = getattr(self, "_led_state", "busy")
        self._set_led(state)

    def _set_led(self, state: str):
        self._led_state = state if state in ("busy", "ok", "bad") else "bad"
        cap = {
            "busy": ("识别中", "#eab308"),
            "ok": ("完成", "#22c55e"),
            "bad": ("不可用", "#ef4444"),
        }
        text, color = cap[self._led_state]
        self.led.setText(text)
        self.led.setStyleSheet(
            "QLabel{color:%s;background:transparent;font-size:12px;}" % color
        )

    def set_loading(self, hint: str = ""):
        engine = (hint or "").strip()
        if engine.startswith("引擎：") or engine.startswith("引擎:"):
            self.lbl.setText(engine)
        else:
            self.lbl.setText("引擎：%s" % engine if engine else "引擎：…")
        self._set_led("busy")
        self.edit.setPlainText("")
        self.btn_copy.setEnabled(False)

    def set_result(self, text: str, engine: str):
        eng_map = {
            "ocr-space": "OCR.Space 在线识别",
            "windows": "Windows 本地 OCR",
            "none": "无引擎",
        }
        self.lbl.setText("引擎：%s" % eng_map.get(engine, engine))
        self.edit.setPlainText(text or "")
        failed = (engine == "none") or str(text or "").startswith("❌")
        self._set_led("bad" if failed else "ok")
        self.btn_copy.setEnabled(bool(text) and not str(text).startswith("❌"))

    def set_error(self, msg: str):
        self.lbl.setText("引擎：不可用")
        self._set_led("bad")
        self.edit.setPlainText(msg)
        self.btn_copy.setEnabled(False)

    def _copy(self):
        page = self.parent()
        begin = getattr(page, "_begin_clip_suppress", None)
        end = getattr(page, "_end_clip_suppress", None)
        if callable(begin):
            try:
                begin()
            except Exception:
                pass
        try:
            QApplication.clipboard().setText(self.edit.toPlainText())
        finally:
            # 等过本页约 250ms 的剪贴板防抖，避免把本次「复制文字」当成新图贴回来
            if callable(end):
                QTimer.singleShot(350, end)
        base = self.lbl.text().split(" ·")[0]
        self.lbl.setText(base + " · 已复制")

# ── 主页面 ─────────────────────────────────────────────────────────────────

class _AutoPasteTick(QCheckBox):
    """「粘贴」按钮左侧的自动粘贴勾，跟随主题手绘，避免系统原生勾跑偏。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImgProcAutoPasteChk")
        self.setText("")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(18, 18)
        self.setAttribute(Qt.WA_StyledBackground, True)

    def enterEvent(self, e):
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        try:
            bd = QColor(tk("border"))
            acc = QColor(tk("accent"))
            txt = QColor(tk("text"))
        except Exception:
            bd = QColor("#25345c")
            acc = QColor("#3a8ee0")
            txt = QColor("#d7def7")
        hover = self.underMouse() and self.isEnabled()
        checked = self.isChecked()
        r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        if checked:
            fill = QColor(acc)
            if not self.isEnabled():
                fill.setAlpha(120)
            p.setBrush(QBrush(fill))
            p.setPen(QPen(acc, 1))
        elif hover:
            fill = QColor(acc)
            fill.setAlpha(40)
            p.setBrush(QBrush(fill))
            p.setPen(QPen(acc, 1))
        else:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(bd, 1))
        p.drawRoundedRect(r, 3.5, 3.5)
        if checked:
            mark = QColor("#ffffff") if self.isEnabled() else txt
            p.setPen(QPen(mark, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath()
            path.moveTo(w * 0.22, h * 0.52)
            path.lineTo(w * 0.42, h * 0.72)
            path.lineTo(w * 0.78, h * 0.28)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        p.end()


class PageImageProc(QWidget):
    open_station_requested = pyqtSignal()
    transfer_finished = pyqtSignal(str, bool)
    def __init__(self):
        super().__init__()
        self.setObjectName("PageRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAcceptDrops(True)

        self._src_path: str = ""
        self._save_path: str = ""
        self._work_img = None
        self._work_dirty = False
        self._prefs_dirty_cb = None
        self._theme_frames: List[QFrame] = []
        self._theme_titles: List[QLabel] = []
        self._out_cards: List[OutputImageCard] = []
        self._upscale_worker: Optional[_UpscaylWorker] = None
        self._upscale_temp = ""
        self._upscale_busy = False
        self._upscale_ignore = False
        self._upscale_want_jpg = False
        self._matting_worker: Optional[_MattingWorker] = None
        self._matting_temp = ""
        self._matting_busy = False
        self._matting_ignore = False
        self._op_cards = {}
        self._active_op = "scale"
        self._open_op = ""
        self._output_preview_pending = False
        self._output_worker = None
        self._output_workers = set()
        self._output_queue = deque()
        self._output_live_cards = []
        self._output_loading = False
        self._output_timer = QTimer(self)
        self._output_timer.setSingleShot(True)
        self._output_timer.setInterval(16)
        self._output_timer.timeout.connect(self._insert_output_batch)
        # 剪贴板载入时界面改选 JPG，但不把这次自动选择写进偏好。
        self._clip_fmt_held = False
        self._fmt_before_clip = "jpg"
        self._clip_jpg_after_matting = False
        self._fmt_quiet = False
        self._ocr_worker: Optional[QThread] = None
        self._ocr_dlg = None
        self._paste_clip_fp = None
        self._paste_origin = False
        self._auto_paste_guard = False
        self._clip_watch_connected = False
        self._clip_suppress = 0
        self._clip_debounce = QTimer(self)
        self._clip_debounce.setSingleShot(True)
        self._clip_debounce.setInterval(250)
        self._clip_debounce.timeout.connect(self._on_clip_watch_settled)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        actions = self._build_image_actions()
        left = self._build_left()
        right = self._build_right()
        top = _RatioRow(_LAYOUT_LEFT_FRAC, PAGE_COLUMN_GAP)
        top.setObjectName("ImgProcTop")
        top.set_columns(left, right)

        bottom = self._build_output_preview()
        split = _RatioCol(_LAYOUT_TOP_FRAC, PAGE_ROW_GAP)
        split.setObjectName("ImgProcSplit")
        split.set_rows(top, actions, bottom)
        root.addWidget(split, 1)

        try:
            theme.changed.connect(self.refresh_theme)
        except Exception:
            pass

        for r in (
            self.radio_25, self.radio_50, self.radio_75,
            self.radio_save_jpg, self.radio_save_png,
        ):
            r.toggled.connect(self._on_option_toggled)
        for b in getattr(self, "_upscale_model_btns", []) or []:
            b.toggled.connect(self._on_option_toggled)

        self._update_actions_enabled()

    def _on_option_toggled(self, checked: bool):
        if not checked or getattr(self, "_fmt_quiet", False):
            return
        sender = self.sender()
        if sender is getattr(self, "radio_save_jpg", None) or sender is getattr(self, "radio_save_png", None):
            # 用户自己点了格式，就按这个选择记住，不再维持剪贴板的临时 JPG。
            self._clip_fmt_held = False
            self._clip_jpg_after_matting = False
        self._notify_prefs()

    # ── 布局：左 ────────────────────────────────────────────
    def attach_color_picker(self, card):
        self._image_right_actions.addWidget(card, 0, Qt.AlignVCenter)
        card.show()

    def _build_image_actions(self):
        card = make_card("CardImgProcActions")
        self._theme_frames.append(card)
        grid = self._action_grid = QGridLayout(card)
        grid.setContentsMargins(CARD_LEFT_GAP, 6, CARD_RIGHT_GAP, 6)
        grid.setSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(2, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        grid.addLayout(row, 0, 0)
        self.btn_ocr = apply_medium_button(QPushButton("在线 OCR"))
        self.btn_local_ocr = apply_medium_button(QPushButton("本地 OCR"))
        for button in (self.btn_ocr, self.btn_local_ocr):
            mark_action(button)
            button.setProperty("showFullPath", True)
            row.addWidget(button)
        row.addStretch(1)
        self.btn_ocr.setToolTip("上传当前图片到 OCR.Space 识别")
        self.btn_local_ocr.setToolTip("仅在本机识别，不上传图片")
        self.btn_ocr.clicked.connect(self._on_ocr_clicked)
        self.btn_local_ocr.clicked.connect(self._on_local_ocr)
        self.btn_transfer = apply_medium_button(QPushButton("中转站"))
        self.btn_transfer.setStyleSheet(
            "QPushButton { background-color: #f6c84e; color: #342600; border: 1px solid #ad8017; }"
            "QPushButton:hover { background-color: #ffdb72; }"
            "QPushButton:pressed { background-color: #e6b539; }"
            "QPushButton:disabled { background-color: #e4d8b5; color: #70664b; }"
        )
        self.btn_transfer.setToolTip("将当前图片放入中转站的文件箱")
        self.btn_transfer.clicked.connect(self._send_to_station)
        self.transfer_finished.connect(self._transfer_done)
        self._transferring = False
        grid.addWidget(self.btn_transfer, 0, 1, Qt.AlignCenter)
        right = self._image_right_actions = QHBoxLayout()
        right.setSpacing(6)
        grid.addLayout(right, 0, 2)
        right.addStretch(1)
        self.btn_paste = apply_medium_button(QPushButton("粘贴"))
        self.btn_paste.setStyleSheet("QPushButton { padding-left: 23px; padding-right: 4px; }")
        self.btn_paste.setFixedWidth(max(88, self.btn_paste.sizeHint().width()))
        self.btn_paste.clicked.connect(self._on_paste_clicked)
        self.chk_auto_paste = _AutoPasteTick(self.btn_paste)
        paste_layout = QHBoxLayout(self.btn_paste)
        paste_layout.setContentsMargins(4, 0, 0, 0)
        paste_layout.addWidget(self.chk_auto_paste, 0, Qt.AlignLeft | Qt.AlignVCenter)
        self.chk_auto_paste.setToolTip("自动粘贴剪贴板图片")
        self.chk_auto_paste.toggled.connect(self._on_auto_paste_toggled)
        right.addWidget(self.btn_paste)
        self.btn_clear = _ClearPreviewBtn()
        self.btn_clear.clicked.connect(self._clear_preview)
        right.addWidget(self.btn_clear, 0, Qt.AlignRight | Qt.AlignVCenter)
        return card

    def _on_local_ocr(self):
        self._on_ocr_clicked(online=False)

    def _build_left(self) -> QWidget:
        wrap = QWidget()
        wrap.setObjectName("ImgProcLeft")
        wrap.setAttribute(Qt.WA_StyledBackground, True)
        wrap.setStyleSheet("#ImgProcLeft{background:transparent;}")
        wrap.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay = QVBoxLayout(wrap)
        # 顶边 2px：与右列对齐，避免卡片上描边被父级裁掉
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(6)

        card = make_card("CardImgProcPreview")
        self._theme_frames.append(card)
        box = QVBoxLayout(card)
        box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        box.setSpacing(6)

        self.preview = _ImagePreview()
        self.preview.pick_requested.connect(self._on_pick_file)
        self.preview.locate_requested.connect(self._locate_preview)
        self.preview.paths_dropped.connect(self._load_image)
        box.addWidget(self.preview, 1)

        foot_row = QHBoxLayout()
        foot_row.setContentsMargins(0, 0, 0, 0)
        foot_row.setSpacing(8)
        self.lbl_meta = _ElideLabel("")
        self.lbl_meta.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_meta.setStyleSheet(
            f"color:{tk('text_mut')};background:transparent;border:none;"
        )
        foot_row.addWidget(self.lbl_meta, 1)
        self.lbl_meta_info = QLabel("")
        self.lbl_meta_info.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_meta_info.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.lbl_meta_info.setStyleSheet(
            f"color:{tk('text_mut')};background:transparent;border:none;"
        )
        self.lbl_meta_info.hide()
        foot_row.addWidget(self.lbl_meta_info, 0)
        box.addLayout(foot_row)

        lay.addWidget(card, 1)
        return wrap

    # ── 布局：右 ────────────────────────────────────────────
    def _build_right(self) -> QWidget:
        wrap = QWidget()
        wrap.setObjectName("ImgProcRight")
        wrap.setAttribute(Qt.WA_StyledBackground, True)
        wrap.setStyleSheet("#ImgProcRight{background:transparent;}")
        wrap.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        wrap.setMinimumWidth(0)

        outer = QVBoxLayout(wrap)
        outer.setContentsMargins(0, 1, 0, 0)
        outer.setSpacing(PAGE_ROW_GAP)
        try:
            outer.setSizeConstraint(QLayout.SetNoConstraint)
        except Exception:
            pass

        inner = QWidget()
        inner.setObjectName("ImgProcRightInner")
        inner.setAttribute(Qt.WA_StyledBackground, True)
        inner.setStyleSheet("#ImgProcRightInner{background:transparent;}")
        inner.setMinimumWidth(0)
        inner.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(PAGE_ROW_GAP)
        lay.setAlignment(Qt.AlignTop)
        try:
            lay.setSizeConstraint(QLayout.SetMinimumSize)
        except Exception:
            pass

        def _pack_card(card: QFrame, box: QVBoxLayout) -> None:
            """卡片高度跟内容走，不能被压扁（否则放大六键会重叠）。"""
            card.setMinimumWidth(0)
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
            try:
                box.setSizeConstraint(QLayout.SetMinimumSize)
            except Exception:
                pass
            box.setAlignment(Qt.AlignTop)

        # ① 图片缩小
        card_scale = make_card("CardImgProcScale")
        self._theme_frames.append(card_scale)
        vb = QVBoxLayout(card_scale)
        vb.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        vb.setSpacing(6)
        self._theme_titles.append(install_card_title(card_scale, vb, "图片缩小"))

        row_pct = QHBoxLayout()
        row_pct.setSpacing(12)
        self._scale_group = QButtonGroup(self)
        self.radio_25 = QRadioButton("25%")
        self.radio_50 = QRadioButton("50%")
        self.radio_75 = QRadioButton("75%")
        self.radio_50.setChecked(True)
        for i, r in enumerate((self.radio_25, self.radio_50, self.radio_75)):
            r.setStyleSheet("background:transparent;")
            self._scale_group.addButton(r, i)
            row_pct.addWidget(r)
        row_pct.addStretch(1)
        vb.addLayout(row_pct)
        _pack_card(card_scale, vb)
        lay.addWidget(card_scale, 0, Qt.AlignTop)

        # ② 图片放大 —— 6 个模型按钮六选一（不用下拉）
        card_up = make_card("CardImgProcUpscale")
        self._theme_frames.append(card_up)
        vb_up = QVBoxLayout(card_up)
        vb_up.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        vb_up.setSpacing(6)
        self._theme_titles.append(install_card_title(card_up, vb_up, "图片放大"))

        self._upscale_model_group = QButtonGroup(self)
        self._upscale_model_group.setExclusive(True)
        self._upscale_model_btns: List[QPushButton] = []
        grid_up = QGridLayout()
        grid_up.setContentsMargins(0, 0, 0, 0)
        grid_up.setHorizontalSpacing(6)
        grid_up.setVerticalSpacing(6)
        for i, (mid, title, _tip, _ftag) in enumerate(_UPSCAYL_MODELS):
            btn = QPushButton(title)
            btn.setObjectName("ImgProcUpscaleModel")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setProperty("modelId", mid)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self._upscale_model_group.addButton(btn, i)
            self._upscale_model_btns.append(btn)
            grid_up.addWidget(btn, i // 2, i % 2)
        for r in range(3):
            grid_up.setRowMinimumHeight(r, 26)
        if self._upscale_model_btns:
            self._upscale_model_btns[0].setChecked(True)
        vb_up.addLayout(grid_up)
        self._style_upscale_model_btns()

        self.slider_upscale = _ScaleSlider()
        self.slider_upscale.setValue(_UPSCAYL_SCALE_DEFAULT)
        self.slider_upscale.valueChanged.connect(self._on_upscale_scale_changed)
        vb_up.addWidget(self.slider_upscale)
        _pack_card(card_up, vb_up)
        lay.addWidget(card_up, 0, Qt.AlignTop)

        # ③ 四分切割
        card_split = make_card("CardImgProcSplit")
        self._theme_frames.append(card_split)
        vb2 = QVBoxLayout(card_split)
        vb2.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        vb2.setSpacing(6)
        self._theme_titles.append(install_card_title(card_split, vb2, "四分切割"))
        self.lbl_split_hint = QLabel("保存时均分成四块")
        self.lbl_split_hint.setStyleSheet(
            f"color:{tk('text_mut')};background:transparent;border:none;"
        )
        vb2.addWidget(self.lbl_split_hint)
        _pack_card(card_split, vb2)
        lay.addWidget(card_split, 0, Qt.AlignTop)

        # ④ 抠图（BiRefNet-general）
        card_mat = make_card("CardImgProcMatting")
        self._theme_frames.append(card_mat)
        vb_mat = QVBoxLayout(card_mat)
        vb_mat.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        vb_mat.setSpacing(6)
        title_mat = install_card_title(card_mat, vb_mat, "抠图")
        self._theme_titles.append(title_mat)
        self.lbl_matting_pct = QLabel("")
        self.lbl_matting_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_matting_pct.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        title_mat.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        head = title_mat.parentWidget()
        head_l = head.layout() if head is not None else None
        if head_l is not None:
            head_l.removeWidget(title_mat)
            title_row = QHBoxLayout()
            title_row.setContentsMargins(0, 0, 0, 0)
            title_row.setSpacing(8)
            title_row.addWidget(title_mat, 1)
            title_row.addWidget(self.lbl_matting_pct, 0, Qt.AlignRight | Qt.AlignVCenter)
            head_l.addLayout(title_row)
        self.lbl_matting_hint = QLabel("")
        self.lbl_matting_hint.setWordWrap(True)
        self.lbl_matting_hint.setStyleSheet(
            f"color:{tk('text_mut')};background:transparent;border:none;"
        )
        mat_tail = QWidget()
        mat_tail.setAttribute(Qt.WA_StyledBackground, True)
        mat_tail.setStyleSheet("background:transparent;border:none;")
        tail_l = QVBoxLayout(mat_tail)
        tail_l.setContentsMargins(0, 0, 0, 0)
        tail_l.setSpacing(2)
        tail_l.addWidget(self.lbl_matting_hint)
        self.bar_matting = _MattingLine()
        tail_l.addWidget(self.bar_matting)
        vb_mat.addWidget(mat_tail)
        self._matting_ui_mode = "idle"
        self._matting_ui_pct = 0
        self._refresh_matting_hint()
        self._style_matting_ui()
        _pack_card(card_mat, vb_mat)
        lay.addWidget(card_mat, 0, Qt.AlignTop)

        # ⑤ 更多修改（镜像 / 旋转）
        card_more = make_card("CardImgProcMore")
        self._theme_frames.append(card_more)
        vb3 = QVBoxLayout(card_more)
        vb3.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        vb3.setSpacing(6)
        self._theme_titles.append(install_card_title(card_more, vb3, "更多修改"))

        self.btn_flip_h = QPushButton("水平")
        self.btn_flip_v = QPushButton("垂直")
        self.btn_rot_cw = QPushButton("顺90度")
        self.btn_rot_ccw = QPushButton("逆90度")
        self._geom_btns = [
            self.btn_flip_h, self.btn_flip_v, self.btn_rot_cw, self.btn_rot_ccw,
        ]
        for b in self._geom_btns:
            b.setObjectName("ImgProcGeomBtn")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_flip_h.clicked.connect(lambda: self._apply_geom("FLIP_LEFT_RIGHT", "水平镜像"))
        self.btn_flip_v.clicked.connect(lambda: self._apply_geom("FLIP_TOP_BOTTOM", "垂直镜像"))
        self.btn_rot_cw.clicked.connect(lambda: self._apply_geom("ROTATE_270", "顺时针旋转"))
        self.btn_rot_ccw.clicked.connect(lambda: self._apply_geom("ROTATE_90", "逆时针旋转"))

        grid_geom = QGridLayout()
        grid_geom.setContentsMargins(0, 0, 0, 0)
        grid_geom.setHorizontalSpacing(6)
        grid_geom.setVerticalSpacing(6)
        grid_geom.addWidget(self.btn_flip_h, 0, 0)
        grid_geom.addWidget(self.btn_flip_v, 0, 1)
        grid_geom.addWidget(self.btn_rot_cw, 1, 0)
        grid_geom.addWidget(self.btn_rot_ccw, 1, 1)
        for r in range(2):
            grid_geom.setRowMinimumHeight(r, 26)
        vb3.addLayout(grid_geom)
        self._style_geom_btns()

        _pack_card(card_more, vb3)
        lay.addWidget(card_more, 0, Qt.AlignTop)

        self._install_op_card("scale", card_scale)
        self._install_op_card("upscale", card_up)
        self._install_op_card("split", card_split)
        self._install_op_card("matting", card_mat)
        self._install_op_card("more", card_more)

        scroll = _QuietScroll()
        scroll.setObjectName("ImgProcRightScroll")
        self._right_scroll = scroll
        try:
            scroll.viewport().setAutoFillBackground(False)
            scroll.viewport().setStyleSheet("background:transparent;")
        except Exception:
            pass
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)

        # 底栏：状态一行 + 格式/保存（钉在列底，不随功能区滚动）
        foot = QWidget()
        foot.setObjectName("ImgProcSaveRow")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        foot.setStyleSheet("#ImgProcSaveRow{background:transparent;border:none;}")
        foot.setMinimumWidth(0)
        foot.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Maximum)
        foot_v = QVBoxLayout(foot)
        foot_v.setContentsMargins(CARD_LEFT_GAP, 2, CARD_RIGHT_GAP, 2)
        foot_v.setSpacing(4)
        try:
            foot_v.setSizeConstraint(QLayout.SetNoConstraint)
        except Exception:
            pass

        self.lbl_op_status = QLabel("等待操作")
        self.lbl_op_status.setObjectName("ImgProcOpStatus")
        self.lbl_op_status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_op_status.setFixedHeight(18)
        self.lbl_op_status.setWordWrap(False)
        self.lbl_op_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._style_op_status()
        foot_v.addWidget(self.lbl_op_status)

        foot_l = QHBoxLayout()
        foot_l.setContentsMargins(0, 0, 0, 0)
        foot_l.setSpacing(8)
        self._save_fmt_group = QButtonGroup(self)
        self.radio_save_jpg = QRadioButton("JPG")
        self.radio_save_png = QRadioButton("PNG")
        self.radio_save_jpg.setChecked(True)
        for i, r in enumerate((self.radio_save_jpg, self.radio_save_png)):
            r.setStyleSheet("background:transparent;")
            r.setMinimumWidth(0)
            self._save_fmt_group.addButton(r, i)
            foot_l.addWidget(r, 0, Qt.AlignVCenter)
        foot_l.addStretch(1)
        self.btn_save = _apply_save_button(QPushButton("保存"))
        self.btn_save.setMinimumWidth(0)
        self.btn_save.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.btn_save.clicked.connect(self._on_save_clicked)
        foot_l.addWidget(self.btn_save, 0, Qt.AlignVCenter)
        foot_v.addLayout(foot_l)
        outer.addWidget(foot, 0)
        return wrap

    # ── 布局：底 · 输出预览 ─────────────────────────────────
    def _build_output_preview(self) -> QWidget:
        card = make_card("CardImgProcOut")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._theme_frames.append(card)
        box = QVBoxLayout(card)
        box.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        box.setSpacing(6)
        self._theme_titles.append(install_card_title(card, box, "输出预览"))

        # 纵向滚动：图片卡流式换行；高度由上下 60/40 比例区决定
        self.out_scroll = QScrollArea()
        self.out_scroll.setObjectName("ImgProcOutScroll")
        self.out_scroll.setWidgetResizable(True)
        self.out_scroll.setFrameShape(QFrame.NoFrame)
        self.out_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.out_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.out_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.out_scroll.setStyleSheet(
            "QScrollArea#ImgProcOutScroll{background:transparent;border:none;}"
            "QScrollArea#ImgProcOutScroll > QWidget > QWidget{background:transparent;}"
            "QScrollBar:horizontal{height:0px;}"
        )
        try:
            self.out_scroll.viewport().setAutoFillBackground(False)
            self.out_scroll.viewport().setStyleSheet("background:transparent;")
        except Exception:
            pass

        self._out_host = QWidget()
        self._out_host.setObjectName("ImgProcOutHost")
        self._out_host.setAttribute(Qt.WA_StyledBackground, True)
        self._out_host.setStyleSheet(
            "#ImgProcOutHost{background:transparent;border:none;}"
        )
        self._out_lay = FlowLayout(self._out_host, margin=0, h_spacing=3, v_spacing=10)

        self.out_scroll.setWidget(self._out_host)
        self._empty_output = QLabel("处理完成后，输出图片会显示在这里")
        self._empty_output.setAlignment(Qt.AlignCenter)
        self._empty_output.setProperty("typo", "muted")
        box.addWidget(self._empty_output, 1)
        box.addWidget(self.out_scroll, 1)
        self.out_scroll.hide()
        return card

    # ── 窗口高度保护 ────────────────────────────────────────
    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(720, 560)

    def _outline_btn_qss(self, obj_name: str, with_checked: bool = False) -> str:
        """描边胶囊：与「图片放大」六键同一套。"""
        try:
            bd = tk("border")
            bg = "transparent"
            fg = tk("text")
            mut = tk("text_mut")
            on_bd = tk("accent")
            on_bg = tk("sel_bg")
            on_fg = tk("sel_text")
        except Exception:
            bd, bg, fg = "#25345c", "transparent", "#d7def7"
            mut = "#9fb0d7"
            on_bd, on_bg, on_fg = "#3a8ee0", "#1f3a8a", "#93c5fd"
        qss = (
            f"QPushButton#{obj_name}{{"
            f"background:{bg};color:{fg};border:1px solid {bd};"
            f"border-radius:6px;padding:2px 4px;font-size:12px;font-weight:600;"
            f"min-height:24px;max-height:26px;}}"
            f"QPushButton#{obj_name}:hover{{"
            f"border-color:{on_bd};color:{on_fg};}}"
            f"QPushButton#{obj_name}:disabled{{"
            f"color:{mut};border-color:{bd};}}"
        )
        if with_checked:
            qss += (
                f"QPushButton#{obj_name}:checked{{"
                f"background:{on_bg};border-color:{on_bd};color:{on_fg};}}"
            )
        return qss

    def _style_upscale_model_btns(self):
        qss = self._outline_btn_qss("ImgProcUpscaleModel", with_checked=True)
        for b in getattr(self, "_upscale_model_btns", []) or []:
            b.setStyleSheet(qss)

    def _style_geom_btns(self):
        qss = self._outline_btn_qss("ImgProcGeomBtn", with_checked=False)
        for b in getattr(self, "_geom_btns", []) or []:
            b.setStyleSheet(qss)

    def _style_upscale_scale_slider(self):
        sl = getattr(self, "slider_upscale", None)
        if sl is not None:
            sl.update()

    def _upscale_scale(self) -> int:
        sl = getattr(self, "slider_upscale", None)
        try:
            n = int(sl.value()) if sl is not None else _UPSCAYL_SCALE_DEFAULT
        except (TypeError, ValueError):
            n = _UPSCAYL_SCALE_DEFAULT
        return max(_UPSCAYL_SCALE_MIN, min(_UPSCAYL_SCALE_MAX, n))

    def _on_upscale_scale_changed(self, value: int):
        try:
            n = max(_UPSCAYL_SCALE_MIN, min(_UPSCAYL_SCALE_MAX, int(value)))
        except (TypeError, ValueError):
            n = _UPSCAYL_SCALE_DEFAULT
        self._notify_prefs()

    def _upscale_model_id(self) -> str:
        for b in getattr(self, "_upscale_model_btns", []) or []:
            if b.isChecked():
                mid = str(b.property("modelId") or "").strip()
                if mid in _UPSCAYL_IDS:
                    return mid
        return _UPSCAYL_DEFAULT

    # ── 主题 ────────────────────────────────────────────────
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
            self.preview.refresh_theme()
        except Exception:
            pass
        try:
            self.lbl_meta.setStyleSheet(
                f"color:{tk('text_mut')};background:transparent;border:none;"
            )
            info = getattr(self, "lbl_meta_info", None)
            if info is not None:
                info.setStyleSheet(
                    f"color:{tk('text_mut')};background:transparent;border:none;"
                )
        except Exception:
            pass
        try:
            self._style_op_status()
        except Exception:
            pass
        try:
            if getattr(self, "lbl_split_hint", None) is not None:
                self.lbl_split_hint.setStyleSheet(
                    f"color:{tk('text_mut')};background:transparent;border:none;"
                )
        except Exception:
            pass
        try:
            self._refresh_matting_hint()
        except Exception:
            pass
        for c in self._out_cards:
            try:
                c.refresh_theme()
            except Exception:
                pass
        self._style_upscale_model_btns()
        self._style_geom_btns()
        self._style_upscale_scale_slider()
        dlg = getattr(self, "_ocr_dlg", None)
        if dlg is not None:
            try:
                dlg._apply_theme()
            except Exception:
                pass
        btn_c = getattr(self, "btn_clear", None)
        if btn_c is not None:
            btn_c.update()
        chk = getattr(self, "chk_auto_paste", None)
        if chk is not None:
            chk.update()
        btn_s = getattr(self, "btn_save", None)
        if btn_s is not None:
            _apply_save_button(btn_s)
        for card in (getattr(self, "_op_cards", None) or {}).values():
            glass = getattr(card, "_op_glass", None)
            if glass is not None:
                try:
                    glass.update()
                except Exception:
                    pass
            ring = getattr(card, "_op_ring", None)
            if ring is not None:
                try:
                    ring.update()
                except Exception:
                    pass
        self._update_actions_enabled()

    # ── 偏好 ────────────────────────────────────────────────
    def set_prefs_dirty_callback(self, cb):
        self._prefs_dirty_cb = cb

    def _notify_prefs(self):
        if callable(self._prefs_dirty_cb):
            try:
                self._prefs_dirty_cb()
            except Exception:
                pass

    def export_settings(self) -> dict:
        pct = 50
        if self.radio_25.isChecked():
            pct = 25
        elif self.radio_75.isChecked():
            pct = 75
        if getattr(self, "_clip_fmt_held", False):
            fmt = getattr(self, "_fmt_before_clip", None) or "jpg"
        else:
            fmt = "jpg" if self._save_is_jpg() else "png"
        return {
            "save_path": (self._save_path or "").replace("\\", "/"),
            "scale_pct": pct,
            "save_format": fmt,
            "split_format": fmt,
            "convert_format": fmt,
            "upscale_model": self._upscale_model_id(),
            "upscale_scale": self._upscale_scale(),
            "active_op": self._active_op if self._active_op in _OP_KEYS else "scale",
            "auto_paste": self._auto_paste_enabled(),
        }

    def apply_settings(self, d: dict):
        if not isinstance(d, dict):
            return
        sp = (d.get("save_path") or "").strip()
        if sp:
            new = sp.replace("\\", "/")
            path_changed = new != (self._save_path or "")
            self._save_path = new
            if path_changed:
                self._cancel_output_preview()
            if path_changed or (not self._out_cards and not self._output_loading):
                self._output_preview_pending = True

        try:
            pct = int(d.get("scale_pct", 50) or 50)
        except (TypeError, ValueError):
            pct = 50
        if pct <= 25:
            self.radio_25.setChecked(True)
        elif pct >= 75:
            self.radio_75.setChecked(True)
        else:
            self.radio_50.setChecked(True)

        raw_fmt = d.get("save_format") or d.get("convert_format") or d.get("split_format") or "jpg"
        fmt = str(raw_fmt).lower()
        if fmt in ("png",):
            self.radio_save_png.setChecked(True)
        else:
            self.radio_save_jpg.setChecked(True)

        chk = getattr(self, "chk_auto_paste", None)
        if chk is not None and "auto_paste" in d:
            chk.blockSignals(True)
            try:
                chk.setChecked(_pref_bool(d.get("auto_paste"), False))
            finally:
                chk.blockSignals(False)

        mid = str(d.get("upscale_model") or _UPSCAYL_DEFAULT).strip()
        if mid not in _UPSCAYL_IDS:
            mid = _UPSCAYL_DEFAULT
        for b in getattr(self, "_upscale_model_btns", []) or []:
            if str(b.property("modelId") or "") == mid:
                b.setChecked(True)
                break

        try:
            xs = int(d.get("upscale_scale", _UPSCAYL_SCALE_DEFAULT) or _UPSCAYL_SCALE_DEFAULT)
        except (TypeError, ValueError):
            xs = _UPSCAYL_SCALE_DEFAULT
        xs = max(_UPSCAYL_SCALE_MIN, min(_UPSCAYL_SCALE_MAX, xs))
        sl = getattr(self, "slider_upscale", None)
        if sl is not None:
            sl.blockSignals(True)
            sl.setValue(xs)
            sl.blockSignals(False)
            self._on_upscale_scale_changed(xs)

        # 每次启动都从「图片缩小」开始，其余功能区默认盖冻结层
        self._active_op = "scale"
        self._update_actions_enabled()
        if self.isVisible():
            self.ensure_output_preview()

    def ensure_output_preview(self):
        """首次进入时启动后台扫描和解码。"""
        if not self._output_preview_pending:
            return
        self._output_preview_pending = False
        if (self._save_path or "").strip():
            self._reload_output_cards()

    # ── 输入 ────────────────────────────────────────────────
    def _send_to_station(self):
        if self._transferring or not self._src_path:
            return
        from utils import yun_host

        source = Path(self._src_path)
        edited = self._work_img.copy() if self._work_dirty else None
        self._transferring = True
        self.btn_transfer.setEnabled(False)

        def upload():
            try:
                if not yun_host.remote_active():
                    state = yun_host.ensure()
                    if not state["ok"]:
                        raise RuntimeError(state["message"])
                if edited is None:
                    yun_host.upload(source)
                else:
                    with TemporaryDirectory() as folder:
                        path = Path(folder) / (source.stem + ".png")
                        edited.save(path, "PNG")
                        yun_host.upload(path)
            except Exception as exc:
                self.transfer_finished.emit(f"传输失败：{exc}", False)
            else:
                self.transfer_finished.emit("图片已放入文件箱", True)
            finally:
                if edited is not None:
                    edited.close()

        threading.Thread(target=upload, daemon=True).start()

    def _transfer_done(self, message, ok):
        self._transferring = False
        self._update_actions_enabled()
        self._status(message, ok=ok, hint=message)
        if ok:
            self.open_station_requested.emit()

    def _on_pick_file(self):
        start = ""
        if self._src_path and os.path.isfile(self._src_path):
            start = os.path.dirname(self._src_path)
        elif self._save_path:
            start = self._save_path
        path, _ = QFileDialog.getOpenFileName(self, "选择图片", start, _IMG_FILTER)
        if path:
            self._load_image(path)

    def _load_image(self, path: str, from_clip: bool = False):
        path = (path or "").strip()
        if not path or not os.path.isfile(path):
            self._status("无效路径", ok=False, hint="无效路径")
            return
        ext = os.path.splitext(path)[1].lower()
        if ext not in _IMG_EXTS:
            self._status(f"不支持的格式：{ext or '无扩展名'}", ok=False, hint="格式不支持")
            return
        if not self.preview.set_image_path(path):
            self._status(f"无法预览：{os.path.basename(path)}", ok=False, hint="无法预览")
            return
        self._discard_work()
        self._src_path = path
        self._set_upscale_bar(0, hide=True)
        self._refresh_meta()
        self._update_actions_enabled()
        self._sync_edit_frames()
        self._set_op_status("已载入图片")
        if from_clip:
            self._paste_origin = True
            self._apply_clip_jpg()
        else:
            self._paste_origin = False
            self._release_clip_jpg()

    def _refresh_meta(self):
        p = self._src_path
        info = getattr(self, "lbl_meta_info", None)
        if not p:
            self.lbl_meta.setFullText("")
            if info is not None:
                info.clear()
                info.hide()
            return
        name = os.path.basename(p)
        w = h = 0
        size = 0
        if self._work_img is not None:
            w, h = self._work_img.size
        if os.path.isfile(p):
            fw, fh, size = _read_image_meta(p)
            if w <= 0 or h <= 0:
                w, h = fw, fh
        elif w <= 0:
            self.lbl_meta.setFullText("")
            if info is not None:
                info.clear()
                info.hide()
            return
        res = f"{w}×{h}" if w and h else "—×—"
        size_s = _fmt_size(size) if size else "—"
        self.lbl_meta.setFullText(name)
        if info is not None:
            info.setText(f"·  {res}  ·  {size_s}")
            info.show()

    def _wrap_op_body(self, card: QFrame) -> None:
        """标题留在卡片上，其余控件收进一块，没点开时整块隐藏。"""
        lay = card.layout()
        if lay is None or lay.count() <= 1 or getattr(card, "_op_body", None) is not None:
            return
        body = QWidget(card)
        body.setObjectName("ImgProcOpBody")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body.setStyleSheet("#ImgProcOpBody{background:transparent;border:none;}")
        box = QVBoxLayout(body)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(max(0, lay.spacing()))
        while lay.count() > 1:
            item = lay.takeAt(1)
            widget = item.widget()
            sub = item.layout()
            if widget is not None:
                box.addWidget(widget)
            elif sub is not None:
                sub.setParent(None)
                box.addLayout(sub)
        lay.addWidget(body)
        body.hide()
        card._op_body = body

    def _install_op_card(self, key: str, card: QFrame) -> None:
        self._wrap_op_body(card)
        glass = _OpGlass(card)
        glass._dim = False
        glass.clicked.connect(lambda _=False, k=key: self._set_active_op(k))
        card._op_glass = glass
        ring = _CardRing(card)
        card._op_ring = ring
        self._op_cards[key] = card
        glass.hide()
        ring.hide()

    def _sync_right_scroll(self) -> None:
        scroll = getattr(self, "_right_scroll", None)
        if scroll is not None:
            QTimer.singleShot(0, scroll._sync)

    def _set_active_op(self, key: str) -> None:
        if key not in _OP_KEYS:
            return
        self._open_op = key
        has_src = bool(self._src_path and os.path.isfile(self._src_path))
        if not has_src:
            self._active_op = key
            if key == "matting":
                r = getattr(self, "radio_save_png", None)
                if r is not None and not r.isChecked():
                    r.setChecked(True)
            elif getattr(self, "_clip_jpg_after_matting", False):
                self._clip_jpg_after_matting = False
                self._check_clip_jpg()
            self._update_actions_enabled()
            self._set_op_status("请先选择图片")
            return
        if getattr(self, "_active_op", "") == key:
            self._update_actions_enabled()
            return
        self._active_op = key
        if key == "matting":
            r = getattr(self, "radio_save_png", None)
            if r is not None and not r.isChecked():
                r.setChecked(True)
        elif getattr(self, "_clip_jpg_after_matting", False):
            self._clip_jpg_after_matting = False
            self._check_clip_jpg()
        self._update_actions_enabled()
        self._notify_prefs()
        self._set_op_status("已选%s" % _OP_STATUS_NAMES.get(key, "功能"))

    def _update_actions_enabled(self):
        ok = bool(self._src_path and os.path.isfile(self._src_path))
        busy = bool(self._upscale_busy or self._matting_busy)
        active = getattr(self, "_active_op", "") or ""
        opened = getattr(self, "_open_op", "") or ""
        cards = getattr(self, "_op_cards", None) or {}

        for key, card in cards.items():
            is_open = key == opened
            body = getattr(card, "_op_body", None)
            if body is not None and body.isVisible() != is_open:
                body.setVisible(is_open)
            on = bool(ok) and is_open
            ring = getattr(card, "_op_ring", None)
            if ring is not None:
                if on:
                    ring.setGeometry(card.rect())
                    ring.show()
                    ring.raise_()
                else:
                    ring.hide()
            glass = getattr(card, "_op_glass", None)
            if glass is not None:
                glass._dim = False
                glass.setVisible(not is_open)
                if not is_open:
                    glass._fit_parent()
            # 已载入图片后，当前激活操作卡背景提亮（描边由 _CardRing 叠加，不占布局）
            want_active = "1" if (ok and on) else "0"
            try:
                if str(card.property("cardActive") or "0") != want_active:
                    card.setProperty("cardActive", want_active)
                    restyle_card_frame(card)
            except Exception:
                pass
        self._sync_right_scroll()

        def _en(w, want):
            if w is None:
                return
            try:
                w.setEnabled(bool(want))
            except Exception:
                pass

        ocr_running = False
        w = getattr(self, "_ocr_worker", None)
        try:
            ocr_running = w is not None and w.isRunning()
        except Exception:
            ocr_running = False
        _en(getattr(self, "btn_save", None), bool(active) and ok and not busy)
        _en(self.btn_transfer, ok and not busy and not self._transferring)
        _en(getattr(self, "btn_clear", None), ok)
        _en(getattr(self, "btn_paste", None), not busy)
        for button in (self.btn_ocr, self.btn_local_ocr):
            _en(button, ok and not busy and not ocr_running)
        _en(getattr(self, "radio_save_png", None), not busy)
        _en(getattr(self, "radio_save_jpg", None), not busy and active != "matting")
        for b in (
            getattr(self, "btn_flip_h", None), getattr(self, "btn_flip_v", None),
            getattr(self, "btn_rot_cw", None), getattr(self, "btn_rot_ccw", None),
        ):
            _en(b, active == "more" and ok and not busy)
        for b in getattr(self, "_upscale_model_btns", []) or []:
            _en(b, active == "upscale" and ok and not busy)
        _en(getattr(self, "slider_upscale", None), active == "upscale" and ok and not busy)
        for r in (
            getattr(self, "radio_25", None), getattr(self, "radio_50", None),
            getattr(self, "radio_75", None),
        ):
            _en(r, active == "scale" and ok)

    # ── 拖放 / 粘贴 ─────────────────────────────────────────
    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)
        self._sync_clip_watch()
        QTimer.singleShot(0, self._maybe_auto_paste)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)
        self._sync_clip_watch()

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData() and e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e: QDropEvent):
        md = e.mimeData()
        if not md or not md.hasUrls():
            e.ignore()
            return
        for url in md.urls():
            p = url.toLocalFile()
            if p and os.path.isfile(p) and os.path.splitext(p)[1].lower() in _IMG_EXTS:
                self._load_image(p)
                e.acceptProposedAction()
                return
        e.ignore()

    def keyPressEvent(self, event):
        if self._is_paste_shortcut(event) and self._try_paste_clipboard():
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):
        """页面可见时，Ctrl+V 直接载入剪贴板图片。焦点在搜索框等文字框里时不拦截。"""
        try:
            if event is None or event.type() != QEvent.KeyPress or not self.isVisible():
                return False
            if not self._is_paste_shortcut(event):
                return False
            if self._focus_wants_text_paste():
                return False
            if self._upscale_busy or self._matting_busy:
                return True
            if self._try_paste_clipboard():
                return True
        except Exception:
            log.debug("粘贴快捷键失败", exc_info=True)
        return False

    @staticmethod
    def _is_paste_shortcut(event) -> bool:
        try:
            if event.isAutoRepeat():
                return False
            if event.key() != Qt.Key_V:
                return False
            mods = event.modifiers()
        except Exception:
            return False
        if mods & (Qt.AltModifier | Qt.ShiftModifier | Qt.MetaModifier):
            return False
        return bool(mods & Qt.ControlModifier)

    def _focus_wants_text_paste(self) -> bool:
        w = QApplication.focusWidget()
        while w is not None:
            name = type(w).__name__
            if name in (
                "QLineEdit", "QTextEdit", "QPlainTextEdit",
                "QAbstractSpinBox", "QSpinBox", "QDoubleSpinBox",
            ):
                return True
            w = w.parentWidget()
        return False

    def _ensure_ocr_dialog(self) -> "_ImgProcOcrDialog":
        dlg = getattr(self, "_ocr_dlg", None)
        if dlg is not None:
            try:
                dlg.isVisible()
                return dlg
            except RuntimeError:
                self._ocr_dlg = None
        self._ocr_dlg = _ImgProcOcrDialog(self)
        return self._ocr_dlg

    def _prepare_ocr_png(self) -> str:
        # 主线程把当前图写成临时 PNG，供 OCR 子线程使用（勿把 QPixmap 传入线程）。
        from utils.ocr_util import pixmap_to_png_path

        if self._work_img is not None:
            pm = _pil_to_qpixmap(self._work_img)
            if pm is None or pm.isNull():
                raise RuntimeError("工作图无法导出")
            return pixmap_to_png_path(pm)
        path = self._src_path
        if not path or not os.path.isfile(path):
            raise RuntimeError("没有可识别的图片")
        pm = QPixmap(path)
        if pm.isNull():
            img = _open_pil(path)
            pm = _pil_to_qpixmap(img)
        if pm is None or pm.isNull():
            raise RuntimeError("无法读取当前图片")
        return pixmap_to_png_path(pm)

    def _request_ocr_key(self):
        from PyQt5.QtWidgets import QLineEdit
        from utils.online_ocr import SIGNUP, save_key
        dlg = QDialog(self)
        dlg.setWindowTitle("OCR.Space 在线识别")
        box = QVBoxLayout(dlg)
        box.addWidget(QLabel("在线识别会上传当前图片。敏感图片请用「本地 OCR」。"))
        field = QLineEdit()
        field.setEchoMode(QLineEdit.Password)
        field.setPlaceholderText("点「免费申请」，粘贴邮件中的密钥")
        box.addWidget(field)
        notice = QLabel("密钥保存在本机，保存失败时仅本次有效。")
        box.addWidget(notice)
        row = QHBoxLayout()
        box.addLayout(row)
        signup = QPushButton("免费申请")
        signup.setAutoDefault(False)
        signup.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SIGNUP)))
        row.addWidget(signup)
        row.addStretch()
        result = []

        def submit():
            key = field.text().strip()
            if not key or not key.isascii() or not key.isprintable() or " " in key or len(key) > 256:
                notice.setText("请检查密钥，不能包含空格或换行。")
                return
            try:
                save_key(key)
            except Exception:
                self._ocr_session_key = key
                self._status("密钥仅本次运行有效", hint="OCR")
            else:
                self._ocr_session_key = ""
            result.append(key)
            dlg.accept()

        cancel = QPushButton("取消")
        cancel.clicked.connect(dlg.reject)
        row.addWidget(cancel)
        ok = QPushButton("保存并上传识别")
        ok.clicked.connect(lambda: submit())
        ok.setDefault(True)
        row.addWidget(ok)
        field.setFocus()
        dlg.exec_()
        field.clear()
        dlg.deleteLater()
        return result[0] if result else ""

    def _ocr_key(self):
        from utils.online_ocr import load_key
        try:
            return getattr(self, "_ocr_session_key", "") or load_key()
        except (ImportError, RuntimeError):
            return ""

    def _on_ocr_clicked(self, *, online=True):
        w = getattr(self, "_ocr_worker", None)
        if w is not None and w.isRunning():
            dlg = getattr(self, "_ocr_dlg", None)
            if dlg is not None:
                try:
                    dlg.show()
                    dlg.raise_()
                    dlg.activateWindow()
                except Exception:
                    pass
            return
        if not self._require_src():
            return

        key = ""
        if online:
            if not getattr(self, "_ocr_key_invalid", False):
                key = self._ocr_key()
            if not key:
                key = self._request_ocr_key()
                self._ocr_key_invalid = not bool(key)
            if not key:
                return

        try:
            path = self._prepare_ocr_png()
            hint = "OCR.Space 在线识别" if key else "Windows 本地 OCR"
        except Exception as e:
            dlg = self._ensure_ocr_dialog()
            dlg.set_error("准备图像失败：%s" % e)
            dlg.show()
            dlg.raise_()
            return

        dlg = self._ensure_ocr_dialog()
        dlg.set_loading("引擎：%s" % hint)
        dlg.show()
        dlg.raise_()

        worker = _ImgProcOcrWorker(path, online_key=key, cleanup=True, parent=None)
        self._ocr_worker = worker
        worker.finished_ok.connect(self._on_ocr_ok)
        worker.finished_err.connect(self._on_ocr_err)
        worker.finished.connect(self._on_ocr_thread_finished)
        worker.start()
        self._update_actions_enabled()
        self._status("正在识别文字…", hint="OCR")

    def _on_ocr_ok(self, text: str, eng: str):
        dlg = getattr(self, "_ocr_dlg", None)
        if dlg is not None:
            try:
                dlg.set_result(text, eng)
                dlg.show()
                dlg.raise_()
            except RuntimeError:
                self._ocr_dlg = None
        failed = (eng == "none") or str(text or "").startswith("❌")
        if failed:
            self._status("文字识别失败", ok=False, hint="OCR")
        else:
            self._status("文字识别完成", hint="OCR")

    def _on_ocr_err(self, msg: str):
        if "重新输入密钥" in msg:
            self._ocr_key_invalid = True
        dlg = getattr(self, "_ocr_dlg", None)
        if dlg is not None:
            try:
                dlg.set_error(msg)
                dlg.show()
                dlg.raise_()
            except RuntimeError:
                self._ocr_dlg = None
        self._status("文字识别失败", ok=False, hint="OCR")

    def _on_ocr_thread_finished(self):
        w = self.sender()
        if w is self._ocr_worker:
            self._ocr_worker = None
        if w is not None:
            try:
                w.deleteLater()
            except Exception:
                pass
        self._update_actions_enabled()

    def _stop_ocr_worker(self):
        w = getattr(self, "_ocr_worker", None)
        self._ocr_worker = None
        if w is None:
            return
        try:
            w.stop()
        except Exception:
            pass
        try:
            from utils.qthread_util import stop_qthread
            stop_qthread(w, name="imgproc-ocr")
        except Exception:
            log.exception("停止 OCR 线程失败")

    def _on_auto_paste_toggled(self, _checked: bool = False):
        self._notify_prefs()
        self._sync_clip_watch()

    def _auto_paste_enabled(self) -> bool:
        chk = getattr(self, "chk_auto_paste", None)
        try:
            return bool(chk is not None and chk.isChecked())
        except Exception:
            return False

    def _same_clipboard(self, fp) -> bool:
        """同一份剪贴板图：先比内容指纹。世代号只在指纹不可靠时作补充。"""
        last = getattr(self, "_paste_clip_fp", None)
        if not fp or not last:
            return False
        try:
            last_seq, last_content = last
            seq, content = fp
        except Exception:
            return fp == last
        if content == last_content:
            return True
        # Qt 自设或 offscreen 时 Win32 世代号可能不变，不能只凭世代号判相同。
        if _clip_content_reliable(content) and _clip_content_reliable(last_content):
            return False
        if seq is not None and last_seq is not None and seq == last_seq:
            return True
        return False

    def _begin_clip_suppress(self):
        self._clip_suppress = int(getattr(self, "_clip_suppress", 0) or 0) + 1

    def _end_clip_suppress(self):
        self._clip_suppress = max(0, int(getattr(self, "_clip_suppress", 0) or 0) - 1)

    def _clip_should_ignore(self) -> bool:
        """程序自己写入剪贴板、或主窗已有抑制标记时，不要自动贴。"""
        if int(getattr(self, "_clip_suppress", 0) or 0) > 0:
            return True
        try:
            w = self.window()
        except Exception:
            w = None
        if w is not None:
            if int(getattr(w, "_clip_suppress", 0) or 0) > 0:
                return True
            if int(getattr(w, "_f7_sel_suppress", 0) or 0) > 0:
                return True
            cap = getattr(w, "_sel_capture", None)
            if getattr(cap, "busy", False):
                return True
        try:
            cb = QApplication.clipboard()
            md = cb.mimeData() if cb is not None else None
            if md is not None and md.hasFormat(_HISTORY_COPY_MIME):
                return True
        except Exception:
            pass
        return False

    def _stop_clip_watch(self):
        """关闭页面时无条件断开剪贴板监听。"""
        timer = getattr(self, "_clip_debounce", None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        if not getattr(self, "_clip_watch_connected", False):
            return
        try:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.dataChanged.disconnect(self._on_clip_watch)
        except Exception:
            pass
        self._clip_watch_connected = False

    def _sync_clip_watch(self):
        """只在本页可见且勾上自动粘贴时监听 dataChanged。"""
        want = bool(self._auto_paste_enabled() and self.isVisible())
        cb = None
        try:
            cb = QApplication.clipboard()
        except Exception:
            cb = None
        connected = bool(getattr(self, "_clip_watch_connected", False))
        if want and cb is not None and not connected:
            try:
                cb.dataChanged.connect(self._on_clip_watch)
                self._clip_watch_connected = True
            except Exception:
                log.debug("图片处理接入剪贴板监听失败", exc_info=True)
                self._clip_watch_connected = False
            return
        if (not want) and connected:
            if cb is not None:
                try:
                    cb.dataChanged.disconnect(self._on_clip_watch)
                except Exception:
                    pass
            self._clip_watch_connected = False
            timer = getattr(self, "_clip_debounce", None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass

    def _on_clip_watch(self):
        if not self._auto_paste_enabled() or not self.isVisible():
            return
        if self._upscale_busy or self._matting_busy:
            return
        if self._clip_should_ignore():
            return
        timer = getattr(self, "_clip_debounce", None)
        if timer is not None:
            timer.start()

    def _on_clip_watch_settled(self):
        if not self._auto_paste_enabled() or not self.isVisible():
            return
        if self._upscale_busy or self._matting_busy:
            return
        self._maybe_auto_paste(from_watch=True)

    def _maybe_auto_paste(self, *, from_watch: bool = False):
        """勾上自动粘贴时：切到本页，或已停在本页时新复制了图片，就贴进来。"""
        if not self._auto_paste_enabled() or not self.isVisible():
            return
        if self._upscale_busy or self._matting_busy:
            return
        if from_watch and self._clip_should_ignore():
            return
        if getattr(self, "_auto_paste_guard", False):
            return
        self._auto_paste_guard = True
        try:
            got = _clipboard_image()
            if got is None:
                return
            fp = _clipboard_fingerprint(got)
            if (
                self._same_clipboard(fp)
                and getattr(self, "_paste_origin", False)
                and (self._src_path or "")
            ):
                return
            self._try_paste_clipboard(got)
        except Exception:
            log.debug("自动粘贴失败", exc_info=True)
        finally:
            self._auto_paste_guard = False

    def _on_paste_clicked(self):
        if self._upscale_busy or self._matting_busy:
            return
        if not self._try_paste_clipboard():
            self._status("剪贴板里没有图片", ok=False, hint="没有图片")

    def _try_paste_clipboard(self, got=None) -> bool:
        if got is None:
            got = _clipboard_image()
        if got is None:
            return False
        fp = _clipboard_fingerprint(got)
        ok = self._save_pasted_jpg(got)
        if ok:
            self._paste_clip_fp = fp
            self._paste_origin = True
        return ok

    def _save_pasted_jpg(self, qimg: QImage) -> bool:
        """剪贴板里的图直接写成输出目录里的 JPG，并出现在输出预览。"""
        if not _has_pillow():
            self._status("未安装 Pillow，请 pip install Pillow", ok=False, hint="缺少组件")
            return False
        out_dir = self._ensure_out_dir()
        if not out_dir:
            return False
        dst = _op_save_path(out_dir, "剪贴板", "粘贴", ".jpg")
        img = None
        try:
            img = _qimage_to_pil(qimg)
            _save_jpg(img, dst)
        except Exception as e:
            log.exception("粘贴保存失败")
            self._status("剪贴板图片保存失败：%s" % e, ok=False, hint="保存失败")
            return False
        finally:
            if img is not None:
                try:
                    img.close()
                except Exception:
                    pass
        if not os.path.isfile(dst) or os.path.getsize(dst) < 32:
            self._status("剪贴板图片保存失败", ok=False, hint="保存失败")
            return False
        self._add_output_cards([dst])
        self._load_image(dst, from_clip=True)
        self._status("已粘贴保存：%s" % os.path.basename(dst), hint="已存成JPG")
        return True

    def _set_save_fmt_quiet(self, fmt: str) -> None:
        jpg = getattr(self, "radio_save_jpg", None)
        png = getattr(self, "radio_save_png", None)
        target = jpg if fmt == "jpg" else png
        if target is None or target.isChecked():
            return
        self._fmt_quiet = True
        try:
            target.blockSignals(True)
            target.setChecked(True)
            target.blockSignals(False)
        finally:
            self._fmt_quiet = False

    def _hold_fmt_before_clip(self) -> None:
        if getattr(self, "_clip_fmt_held", False):
            return
        self._fmt_before_clip = "jpg" if self._save_is_jpg() else "png"
        self._clip_fmt_held = True

    def _check_clip_jpg(self) -> None:
        """剪贴板来的图用 JPG。抠图当时仍只能 PNG，离开抠图后再拨过来。"""
        self._hold_fmt_before_clip()
        if getattr(self, "_active_op", "") == "matting":
            self._clip_jpg_after_matting = True
            return
        self._clip_jpg_after_matting = False
        self._set_save_fmt_quiet("jpg")

    def _apply_clip_jpg(self) -> None:
        self._check_clip_jpg()

    def _release_clip_jpg(self) -> None:
        self._clip_jpg_after_matting = False
        if not getattr(self, "_clip_fmt_held", False):
            return
        prev = getattr(self, "_fmt_before_clip", "jpg") or "jpg"
        self._clip_fmt_held = False
        if getattr(self, "_active_op", "") == "matting":
            return
        self._set_save_fmt_quiet(prev)

    # ── 输出目录 ────────────────────────────────────────────
    def _ensure_out_dir(self) -> str:
        d = (self._save_path or "").strip()
        if not d:
            d = os.path.join(os.path.expanduser("~/Downloads"), "ImageProc")
            self._save_path = d.replace("\\", "/")
        try:
            ensure_dir(d)
            return d
        except Exception as e:
            self._status(f"输出目录不可用：{e}", ok=False, hint="目录不可用")
            return ""

    def _locate_preview(self):
        if not os.path.isfile(self._src_path):
            self._status("源文件已移动或删除", ok=False, hint="找不到源文件")
            return
        path = os.path.abspath(self._src_path)
        if os.name == "nt":
            try:
                subprocess.Popen(["explorer", "/select,", path])
                return
            except OSError:
                pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    def _preview_output(self, path: str):
        if self._upscale_busy or self._matting_busy:
            self._set_op_status("图片处理中，请稍后切换")
            return
        if self._work_dirty and os.path.isfile(path):
            if QMessageBox.question(
                self, "切换图片", "当前图片有未保存的修改，放弃修改并切换图片？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
        self._load_image(path)

    # ── 输出预览卡 ──────────────────────────────────────────
    def _add_output_cards(self, paths, *, scroll: bool = True, silent: bool = False, previews=None):
        """追加输出卡（流式换行），并滚到最底。"""
        existing = set()
        for c in self._out_cards:
            p = getattr(c, "path", "") or ""
            if p:
                try:
                    existing.add(os.path.normcase(os.path.abspath(p)))
                except Exception:
                    existing.add(os.path.normcase(p))
        added = False
        for path in paths or []:
            if not path or (previews is None and not os.path.isfile(path)):
                continue
            try:
                key = os.path.normcase(os.path.abspath(path))
            except Exception:
                key = os.path.normcase(path)
            if key in existing:
                continue
            card = OutputImageCard(path, preview=previews.get(path) if previews is not None else None)
            card.clicked_open.connect(self._preview_output)
            card.edit_requested.connect(self._preview_output)
            card.delete_requested.connect(self._delete_output)
            self._out_lay.addWidget(card)
            self._out_cards.append(card)
            if previews is None and self._output_loading:
                self._output_live_cards.append(card)
            existing.add(key)
            added = True
            if not silent:
                log.info("输出：%s", path)

        self._sync_edit_frames()
        if added:
            self._relayout_out_cards()
            if scroll:
                QTimer.singleShot(0, self._scroll_out_to_end)
                QTimer.singleShot(50, self._scroll_out_to_end)

    def _clear_output_cards(self):
        lay = getattr(self, "_out_lay", None)
        for card in list(self._out_cards):
            if lay is not None:
                try:
                    lay.removeWidget(card)
                except Exception:
                    pass
            card.setParent(None)
            card.deleteLater()
        self._out_cards = []
        self._relayout_out_cards()

    def _reload_output_cards(self):
        self._cancel_output_preview()
        self._clear_output_cards()
        worker = _OutputPreviewWorker(self._save_path, self)
        self._output_worker = worker
        self._output_workers.add(worker)
        self._output_loading = True
        worker.batch_ready.connect(self._queue_output_previews)
        worker.finished.connect(self._output_scan_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _cancel_output_preview(self):
        if self._output_worker is not None:
            self._output_worker.requestInterruption()
            self._output_worker = None
        self._output_timer.stop()
        self._output_queue.clear()
        self._output_live_cards.clear()
        self._output_loading = False

    def _queue_output_previews(self, batch):
        if self.sender() is not self._output_worker:
            return
        self._output_queue.extend(batch)
        if not self._output_timer.isActive():
            self._output_timer.start()

    def _insert_output_batch(self):
        count = min(_OutputPreviewWorker.BATCH_SIZE, len(self._output_queue))
        previews = dict(self._output_queue.popleft() for _ in range(count))
        if previews:
            self._add_output_cards(previews, scroll=False, silent=True, previews=previews)
        if self._output_queue:
            self._output_timer.start()
        elif self._output_worker is None:
            self._complete_output_preview()

    def _output_scan_finished(self):
        worker = self.sender()
        self._output_workers.discard(worker)
        if worker is not self._output_worker:
            return
        self._output_worker = None
        if not self._output_queue:
            self._complete_output_preview()

    def _complete_output_preview(self):
        live = [card for card in self._output_live_cards if card in self._out_cards]
        if live:
            for card in live:
                self._out_lay.removeWidget(card)
                self._out_lay.addWidget(card)
            self._out_cards = [card for card in self._out_cards if card not in live] + live
            self._relayout_out_cards()
        self._output_live_cards.clear()
        self._output_loading = False
        if self._out_cards:
            QTimer.singleShot(0, self._scroll_out_to_end)

    def _delete_output(self, path: str):
        path = (path or "").strip()
        if not path:
            return
        try:
            key = os.path.normcase(os.path.abspath(path))
        except Exception:
            key = os.path.normcase(path)
        if os.path.isfile(path):
            try:
                from pages.page_dup_clean import _send_to_recycle
                _send_to_recycle(path)
            except Exception:
                try:
                    os.remove(path)
                except Exception as e:
                    self._status("删除失败：%s" % e, ok=False, hint="删除失败")
                    return
        lay = getattr(self, "_out_lay", None)
        kept = []
        for card in self._out_cards:
            cp = getattr(card, "path", "") or ""
            try:
                ck = os.path.normcase(os.path.abspath(cp)) if cp else ""
            except Exception:
                ck = os.path.normcase(cp)
            if ck == key:
                if lay is not None:
                    try:
                        lay.removeWidget(card)
                    except Exception:
                        pass
                card.setParent(None)
                card.deleteLater()
            else:
                kept.append(card)
        self._out_cards = kept
        src = getattr(self, "_src_path", "") or ""
        try:
            sk = os.path.normcase(os.path.abspath(src)) if src else ""
        except Exception:
            sk = os.path.normcase(src)
        if sk and sk == key:
            self._clear_preview()
        else:
            self._sync_edit_frames()
        self._relayout_out_cards()
        self._set_op_status("已删除")

    def _relayout_out_cards(self):
        """卡片增删后通知滚动区，内容高度由当前宽度的 heightForWidth 决定。"""
        self._empty_output.setVisible(not self._out_cards)
        self.out_scroll.setVisible(bool(self._out_cards))
        self._out_lay.invalidate()
        self._out_host.updateGeometry()

    def _scroll_out_to_end(self):
        bar = self.out_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _style_op_status(self) -> None:
        lbl = getattr(self, "lbl_op_status", None)
        if lbl is None:
            return
        try:
            color = tk("accent")
        except Exception:
            color = "#3a8ee0"
        lbl.setStyleSheet(
            f"color:{color};background:transparent;border:none;"
            f"font-size:12px;font-weight:600;"
        )

    def _set_op_status(self, text: str) -> None:
        """保存按钮上一行：最多 10 字，单行显示。"""
        s = (text or "").replace("\n", "").strip()
        if len(s) > _OP_STATUS_MAX:
            s = s[:_OP_STATUS_MAX]
        lbl = getattr(self, "lbl_op_status", None)
        if lbl is not None:
            lbl.setText(s)

    def _status(self, msg: str, ok: bool = True, hint: str = ""):
        """写日志，并在底栏状态行给出不超过 10 字的短提示。"""
        if ok:
            log.info("%s", msg)
        else:
            log.warning("%s", msg)
        self._set_op_status((hint or "").strip() or (msg or ""))

    def _save_is_jpg(self) -> bool:
        r = getattr(self, "radio_save_jpg", None)
        if r is None:
            return True
        return bool(r.isChecked())

    def _save_ext(self) -> str:
        return ".jpg" if self._save_is_jpg() else ".png"

    def _on_save_clicked(self):
        op = getattr(self, "_active_op", "") or "scale"
        if op == "scale":
            self._do_scale()
        elif op == "upscale":
            self._do_upscale()
        elif op == "split":
            self._do_split()
        elif op == "matting":
            self._do_matting()
        else:
            self._do_save()

    # ── 业务：缩小 ──────────────────────────────────────────
    def _scale_pct(self) -> int:
        if self.radio_25.isChecked():
            return 25
        if self.radio_75.isChecked():
            return 75
        return 50

    def _do_scale(self):
        if not self._require_src():
            return
        if not _has_pillow():
            self._status("未安装 Pillow，请 pip install Pillow", ok=False, hint="缺少组件")
            return
        out_dir = self._ensure_out_dir()
        if not out_dir:
            return
        pct = self._scale_pct()
        self._notify_prefs()
        self._set_op_status("正在缩小")
        try:
            from PIL import Image as PILImage
            try:
                resample = PILImage.Resampling.LANCZOS
            except AttributeError:
                resample = PILImage.LANCZOS
            img = self._open_current()
            w, h = img.size
            nw = max(1, int(w * pct / 100))
            nh = max(1, int(h * pct / 100))
            resized = img.resize((nw, nh), resample)
            stem = _src_stem(self._src_path)
            ext = self._save_ext()
            out = _op_save_path(out_dir, stem, "缩小%s" % pct, ext)
            if ext == ".jpg":
                _save_jpg(resized, out)
            else:
                _save_png(resized, out)
            if img is not self._work_img:
                img.close()
            try:
                resized.close()
            except Exception:
                pass
            self._discard_work()
            self._src_path = out
            self._add_output_cards([out])
            self.preview.set_image_path(out)
            self._refresh_meta()
            self._set_op_status("缩小完成")
        except Exception as e:
            log.exception("图片缩小失败")
            self._status(f"缩小失败：{e}", ok=False, hint="缩小失败")

    # ── 业务：放大（Upscayl / Real-ESRGAN，2×–6×）────────────
    def _refresh_matting_hint(self) -> None:
        lbl = getattr(self, "lbl_matting_hint", None)
        if lbl is None:
            return
        has = bool(_birefnet_onnx_path())
        if has:
            text = "保存时去除背景，输出透明 PNG"
            color = tk("text_mut")
        else:
            text = "缺少模型：python tools\\download_models.py --only birefnet-general"
            color = tk("text_mut")
        lbl.setText(text)
        lbl.setStyleSheet(
            f"color:{color};background:transparent;border:none;"
        )
        self._style_matting_ui()

    def _style_matting_ui(self) -> None:
        bar = getattr(self, "bar_matting", None)
        pct = getattr(self, "lbl_matting_pct", None)
        mode = getattr(self, "_matting_ui_mode", "idle") or "idle"
        try:
            acc = tk("accent")
            okc = tk("ok")
            errc = tk("err")
            mut = tk("text_mut")
        except Exception:
            acc, okc, errc, mut = "#3a8ee0", "#22c55e", "#ef4444", "#94a3b8"
        if mode == "ok":
            chunk = okc
        elif mode == "err":
            chunk = errc
        elif mode == "run":
            chunk = acc
        else:
            chunk = "transparent"
        if bar is not None and hasattr(bar, "set_progress"):
            n = 0
            if mode == "ok":
                n = 100
            elif mode == "run":
                try:
                    n = max(0, min(100, int(getattr(self, "_matting_ui_pct", 0) or 0)))
                except (TypeError, ValueError):
                    n = 0
            elif mode == "err":
                n = 100
            bar.set_progress(n, chunk)
        if pct is None:
            return
        if mode == "ok":
            color, weight = okc, "700"
        elif mode == "err":
            color, weight = errc, "700"
        elif mode == "run":
            color, weight = acc, "700"
        else:
            color, weight = mut, "600"
        pct.setStyleSheet(
            f"color:{color};background:transparent;border:none;"
            f"font-size:12px;font-weight:{weight};"
        )

    def _set_matting_ui(self, *, mode: str = "idle", pct: int = 0) -> None:
        self._matting_ui_mode = mode
        try:
            self._matting_ui_pct = max(0, min(100, int(pct)))
        except (TypeError, ValueError):
            self._matting_ui_pct = 0
        bar = getattr(self, "bar_matting", None)
        lab = getattr(self, "lbl_matting_pct", None)
        n = self._matting_ui_pct
        if lab is not None:
            if mode == "run":
                lab.setText("%s%%" % n)
            elif mode == "ok":
                lab.setText("完成")
            elif mode == "err":
                lab.setText("失败")
            else:
                lab.setText("")
        self._style_matting_ui()

    def _do_upscale(self):
        if self._upscale_busy or self._matting_busy:
            return
        if not self._require_src():
            return
        exe, models = _upscayl_exe_and_models()
        if not exe or not os.path.isfile(exe):
            self._status("未找到 upscayl-bin.exe（请放在 model/upscayl）", ok=False, hint="缺少程序")
            return
        mid = self._upscale_model_id()
        if not _upscayl_model_ok(models, mid):
            self._status("缺少模型文件：%s.bin / .param" % mid, ok=False, hint="缺少模型")
            return
        out_dir = self._ensure_out_dir()
        if not out_dir:
            return
        self._notify_prefs()
        src, is_temp = self._prepare_upscale_input(out_dir)
        if not src:
            return
        stem = _src_stem(self._src_path)
        x = self._upscale_scale()
        tag = "%s%sx" % (_UPSCAYL_FILE_TAG.get(mid, "放大清晰"), x)
        dst = _op_save_path(out_dir, stem, tag, ".png")
        self._upscale_temp = src if is_temp else ""
        w = _UpscaylWorker(exe, models, mid, src, dst, scale=x)
        w.progress.connect(self._on_upscale_progress)
        w.finished_ok.connect(self._on_upscale_ok)
        w.finished_err.connect(self._on_upscale_err)
        w.finished.connect(self._on_upscale_thread_done)
        self._upscale_worker = w
        self._upscale_busy = True
        self._upscale_ignore = False
        self._upscale_want_jpg = self._save_is_jpg()
        self._update_actions_enabled()
        self._set_upscale_bar(0, busy=True)
        self._set_op_status("正在放大")
        self._status("开始放大 %s×（%s）" % (x, tag), hint="正在放大")
        w.start()

    def _prepare_upscale_input(self, out_dir: str, kind: str = "放大") -> Tuple[str, bool]:
        """子进程只吃常见位图；有未保存修改或其它格式时先落一张临时 PNG。"""
        src = self._src_path
        ext = os.path.splitext(src)[1].lower()
        need_tmp = bool(self._work_img is not None and self._work_dirty)
        if not need_tmp and ext in _UPSCAYL_DIRECT_EXTS and os.path.isfile(src):
            return src, False
        if not _has_pillow():
            self._status("未安装 Pillow，无法转换后%s" % kind, ok=False, hint="缺少组件")
            return "", False
        try:
            img = self._open_current()
            tmp = _unique_path(out_dir, "_%s_in" % ("matting" if kind == "抠图" else "upscale"), ".png")
            _save_png(img, tmp)
            if img is not self._work_img:
                try:
                    img.close()
                except Exception:
                    pass
            return tmp, True
        except Exception as e:
            log.exception("%s前转 PNG 失败", kind)
            self._status("%s前转换失败：%s" % (kind, e), ok=False, hint="转换失败")
            return "", False

    def _set_upscale_bar(self, pct: int, *, busy: bool = False, hide: bool = False):
        sl = getattr(self, "slider_upscale", None)
        if sl is None:
            return
        try:
            if hide:
                sl.hide_progress()
                return
            if busy:
                sl.set_progress_busy()
                return
            n = max(0, min(100, int(pct)))
            sl.set_progress(n, _progress_gradient_color(n))
        except Exception:
            pass

    def _sync_edit_frames(self):
        """输出卡外框：仅当前左边底图对应的那张亮着。"""
        src = getattr(self, "_src_path", "") or ""
        key = ""
        if src:
            try:
                key = os.path.normcase(os.path.abspath(src))
            except Exception:
                key = os.path.normcase(src)
        for c in getattr(self, "_out_cards", None) or []:
            ck = ""
            p = getattr(c, "path", "") or ""
            if p:
                try:
                    ck = os.path.normcase(os.path.abspath(p))
                except Exception:
                    ck = os.path.normcase(p)
            try:
                c.set_selected(bool(key) and ck == key)
            except Exception:
                pass

    def _on_upscale_progress(self, pct: int):
        if getattr(self, "_upscale_ignore", False):
            return
        try:
            n = max(0, min(100, int(pct)))
            self._set_upscale_bar(n)
            if n >= 100:
                self._set_op_status("放大完成")
            else:
                self._set_op_status("放大中 %s%%" % n)
        except Exception:
            pass

    def _reset_upscale_btn_text(self):
        btn = getattr(self, "btn_save", None)
        if btn is None:
            return
        try:
            btn.setText("保存")
        except Exception:
            pass

    def _finalize_upscale_path(self, path: str) -> str:
        """upscayl 固定出 PNG；用户选 JPG 时再转一层。"""
        if not path or not os.path.isfile(path):
            return path
        if not getattr(self, "_upscale_want_jpg", False):
            return path
        ext = os.path.splitext(path)[1].lower()
        if ext in (".jpg", ".jpeg"):
            return path
        try:
            img = _open_pil(path)
            dst = os.path.splitext(path)[0] + ".jpg"
            if os.path.exists(dst):
                stem = os.path.splitext(os.path.basename(path))[0]
                dst = _unique_path(os.path.dirname(path), stem, ".jpg")
            _save_jpg(img, dst)
            try:
                img.close()
            except Exception:
                pass
            try:
                os.remove(path)
            except Exception:
                log.debug("删除放大 PNG 失败 path=%s", path, exc_info=True)
            return dst
        except Exception:
            log.exception("放大结果转 JPG 失败")
            return path

    def _on_upscale_ok(self, path: str):
        if getattr(self, "_upscale_ignore", False):
            self._cleanup_upscale_temp()
            self._upscale_busy = False
            return
        self._cleanup_upscale_temp()
        self._upscale_busy = False
        self._reset_upscale_btn_text()
        path = self._finalize_upscale_path(path)
        self._discard_work()
        self._src_path = path
        self._add_output_cards([path])
        try:
            self.preview.set_image_path(path)
        except Exception:
            pass
        self._refresh_meta()
        self._set_upscale_bar(0, hide=True)
        self._update_actions_enabled()
        self._status("放大完成：%s" % os.path.basename(path), hint="放大完成")

    def _on_upscale_err(self, msg: str):
        if getattr(self, "_upscale_ignore", False):
            self._cleanup_upscale_temp()
            self._upscale_busy = False
            return
        self._cleanup_upscale_temp()
        self._upscale_busy = False
        self._reset_upscale_btn_text()
        self._set_upscale_bar(0, hide=True)
        self._update_actions_enabled()
        self._status(msg or "放大失败", ok=False, hint="放大失败")

    def _on_upscale_thread_done(self):
        w = self._upscale_worker
        self._upscale_worker = None
        if w is not None:
            try:
                w.deleteLater()
            except Exception:
                pass
        if self._upscale_busy:
            self._upscale_busy = False
            self._reset_upscale_btn_text()
            self._update_actions_enabled()

    def _clear_preview(self):
        """清掉左边预览和工作图，功能区重新冻结，进度条归零。"""
        self._upscale_ignore = True
        w = getattr(self, "_upscale_worker", None)
        if w is not None:
            try:
                w.stop()
            except Exception:
                pass
        self._upscale_busy = False
        self._cleanup_upscale_temp()
        self._stop_matting_worker()
        self._cleanup_matting_temp()
        self._discard_work()
        self._src_path = ""
        self._paste_origin = False
        try:
            self.preview.show_empty()
        except Exception:
            pass
        self._set_upscale_bar(0, hide=True)
        self._set_matting_ui(mode="idle")
        self._active_op = "scale"
        self._open_op = ""
        self._release_clip_jpg()
        self._refresh_meta()
        self._update_actions_enabled()
        self._sync_edit_frames()
        self._set_op_status("等待操作")

    def _cleanup_upscale_temp(self):
        p = self._upscale_temp
        self._upscale_temp = ""
        if p and os.path.isfile(p):
            try:
                os.remove(p)
            except Exception:
                log.debug("删除放大临时文件失败 path=%s", p, exc_info=True)

    def shutdown(self):
        """主窗关闭：停掉放大子进程，避免 QThread 残留。"""
        from utils.qthread_util import stop_qthreads

        self._stop_clip_watch()
        self._cancel_output_preview()
        stop_qthreads(list(self._output_workers))
        w = self._upscale_worker
        self._upscale_worker = None
        self._upscale_busy = False
        self._reset_upscale_btn_text()
        if w is not None:
            try:
                w.stop()
            except Exception:
                pass
            try:
                from utils.qthread_util import stop_qthread
                stop_qthread(w, name="upscayl")
            except Exception:
                log.exception("停止放大线程失败")
        self._cleanup_upscale_temp()
        self._stop_ocr_worker()
        self._stop_matting_worker()
        mw = getattr(self, "_matting_worker", None)
        self._matting_worker = None
        if mw is not None:
            try:
                from utils.qthread_util import stop_qthread
                stop_qthread(mw, name="matting")
            except Exception:
                log.exception("停止抠图线程失败")
        self._cleanup_matting_temp()

    # ── 业务：抠图（BiRefNet-general）────────────────────────
    def _do_matting(self):
        if self._matting_busy or self._upscale_busy:
            return
        if not self._require_src():
            return
        model = _birefnet_onnx_path()
        if not model:
            self._refresh_matting_hint()
            self._status(
                "缺少 BiRefNet-general，请运行 python tools\\download_models.py --only birefnet-general",
                ok=False, hint="缺少模型",
            )
            return
        out_dir = self._ensure_out_dir()
        if not out_dir:
            return
        png = getattr(self, "radio_save_png", None)
        if png is not None and not png.isChecked():
            png.setChecked(True)
        self._notify_prefs()
        src, is_temp = self._prepare_upscale_input(out_dir, kind="抠图")
        if not src:
            return
        stem = _src_stem(self._src_path)
        dst = _op_save_path(out_dir, stem, "抠图", ".png")
        self._matting_temp = src if is_temp else ""
        w = _MattingWorker(src, dst, model)
        w.progress.connect(self._on_matting_progress)
        w.finished_ok.connect(self._on_matting_ok)
        w.finished_err.connect(self._on_matting_err)
        w.finished.connect(self._on_matting_thread_done)
        self._matting_worker = w
        self._matting_busy = True
        self._matting_ignore = False
        self._update_actions_enabled()
        self._set_matting_ui(mode="run", pct=0)
        self._set_op_status("正在抠图")
        self._status("开始抠图（BiRefNet-general）", hint="正在抠图")
        w.start()

    def _on_matting_progress(self, pct: int):
        if getattr(self, "_matting_ignore", False):
            return
        try:
            n = max(0, min(100, int(pct)))
            self._set_matting_ui(mode="run", pct=n)
            if n >= 100:
                self._set_op_status("抠图完成")
            else:
                self._set_op_status("抠图中 %s%%" % n)
        except Exception:
            pass

    def _on_matting_ok(self, path: str):
        if getattr(self, "_matting_ignore", False):
            self._cleanup_matting_temp()
            self._matting_busy = False
            return
        self._cleanup_matting_temp()
        self._matting_busy = False
        self._discard_work()
        self._src_path = path
        self._add_output_cards([path])
        try:
            self.preview.set_image_path(path)
        except Exception:
            pass
        self._refresh_meta()
        self._update_actions_enabled()
        self._set_matting_ui(mode="ok", pct=100)
        self._status("抠图完成：%s" % os.path.basename(path), hint="抠图完成")

    def _on_matting_err(self, msg: str):
        if getattr(self, "_matting_ignore", False):
            self._cleanup_matting_temp()
            self._matting_busy = False
            return
        self._cleanup_matting_temp()
        self._matting_busy = False
        self._update_actions_enabled()
        self._set_matting_ui(mode="err")
        self._status(msg or "抠图失败", ok=False, hint="抠图失败")

    def _on_matting_thread_done(self):
        w = self._matting_worker
        self._matting_worker = None
        if w is not None:
            try:
                w.deleteLater()
            except Exception:
                pass
        if self._matting_busy:
            self._matting_busy = False
            self._update_actions_enabled()

    def _stop_matting_worker(self):
        self._matting_ignore = True
        w = getattr(self, "_matting_worker", None)
        if w is not None:
            try:
                w.stop()
            except Exception:
                pass
        self._matting_busy = False

    def _cleanup_matting_temp(self):
        p = self._matting_temp
        self._matting_temp = ""
        if p and os.path.isfile(p):
            try:
                os.remove(p)
            except Exception:
                log.debug("删除抠图临时文件失败 path=%s", p, exc_info=True)

    # ── 业务：四分切割 ──────────────────────────────────────
    def _do_split(self):
        if not self._require_src():
            return
        if not _has_pillow():
            self._status("未安装 Pillow，请 pip install Pillow", ok=False, hint="缺少组件")
            return
        out_dir = self._ensure_out_dir()
        if not out_dir:
            return
        use_jpg = self._save_is_jpg()
        ext = ".jpg" if use_jpg else ".png"
        self._notify_prefs()
        self._set_op_status("正在切割")
        try:
            img = self._open_current()
            w, h = img.size
            mid_x, mid_y = w // 2, h // 2
            quads = (
                (_SPLIT_FILE_TAGS[0], (0, 0, mid_x, mid_y)),
                (_SPLIT_FILE_TAGS[1], (mid_x, 0, w, mid_y)),
                (_SPLIT_FILE_TAGS[2], (0, mid_y, mid_x, h)),
                (_SPLIT_FILE_TAGS[3], (mid_x, mid_y, w, h)),
            )
            stem = _src_stem(self._src_path)
            date = datetime.now().strftime("%Y%m%d")
            ver = _max_op_version(out_dir, stem, date, _SPLIT_FILE_TAGS, ext) + 1
            outs = []
            for tag, box in quads:
                crop = img.crop(box)
                out = _op_save_path(out_dir, stem, tag, ext, ver=ver)
                if use_jpg:
                    _save_jpg(crop, out)
                else:
                    _save_png(crop, out)
                try:
                    crop.close()
                except Exception:
                    pass
                outs.append(out)
            if img is not self._work_img:
                img.close()
            self._discard_work()
            self._add_output_cards(outs)
            # 四块落到输出预览；左边仍显示原图，不换成某一角
            if self._src_path and os.path.isfile(self._src_path):
                try:
                    self.preview.set_image_path(self._src_path)
                except Exception:
                    pass
            self._refresh_meta()
            self._set_op_status("切割完成")
        except Exception as e:
            log.exception("四分切割失败")
            self._status(f"切割失败：{e}", ok=False, hint="切割失败")

    # ── 业务：更多修改（镜像 / 旋转 / 保存） ────────────────
    def _discard_work(self) -> None:
        img = self._work_img
        self._work_img = None
        self._work_dirty = False
        if img is None:
            return
        try:
            img.close()
        except Exception:
            log.debug("关闭工作图失败", exc_info=True)

    def _ensure_work(self):
        if self._work_img is None:
            self._work_img = _open_pil(self._src_path)
            self._work_dirty = False
        return self._work_img

    def _open_current(self):
        if self._work_img is not None:
            return self._work_img.copy()
        return _open_pil(self._src_path)

    def _show_work_preview(self) -> bool:
        img = self._work_img
        if img is None:
            return False
        pm = _pil_to_qpixmap(img)
        if not self.preview.set_pixmap(pm):
            self._status("预览刷新失败", ok=False, hint="预览失败")
            return False
        return True

    def _apply_geom(self, op: str, label: str) -> None:
        if not self._require_src():
            return
        if not _has_pillow():
            self._status("未安装 Pillow，请 pip install Pillow", ok=False, hint="缺少组件")
            return
        try:
            flag = _pil_transpose_flag(op)
            img = self._ensure_work()
            nxt = img.transpose(flag)
            if nxt is not img:
                try:
                    img.close()
                except Exception:
                    log.debug("关闭上一张工作图失败", exc_info=True)
            self._work_img = nxt
            self._work_dirty = True
            self._show_work_preview()
            self._refresh_meta()
            done = {
                "水平镜像": "已水平镜像",
                "垂直镜像": "已垂直镜像",
                "顺时针旋转": "已顺时针转",
                "逆时针旋转": "已逆时针转",
            }.get(label, "修改完成")
            self._set_op_status(done)
        except Exception as e:
            log.exception("%s失败", label)
            fail = "旋转失败" if "旋转" in (label or "") else "镜像失败"
            self._status(f"{label}失败：{e}", ok=False, hint=fail)

    def _do_save(self):
        if not self._require_src():
            return
        if not _has_pillow():
            self._status("未安装 Pillow，请 pip install Pillow", ok=False, hint="缺少组件")
            return
        out_dir = self._ensure_out_dir()
        if not out_dir:
            return
        to_jpg = self._save_is_jpg()
        ext = ".jpg" if to_jpg else ".png"
        self._notify_prefs()
        self._set_op_status("正在保存")
        owned = False
        img = self._work_img
        if img is None:
            img = _open_pil(self._src_path)
            owned = True
        try:
            stem = os.path.splitext(os.path.basename(self._src_path))[0]
            out = _unique_path(out_dir, stem, ext)
            if to_jpg:
                _save_jpg(img, out)
            else:
                _save_png(img, out)
            self._discard_work()
            self._src_path = out
            self._add_output_cards([out])
            self.preview.set_image_path(out)
            self._refresh_meta()
            self._update_actions_enabled()
            self._set_op_status("保存完成")
        except Exception as e:
            log.exception("保存失败")
            self._status(f"保存失败：{e}", ok=False, hint="保存失败")
        finally:
            if owned and img is not None:
                try:
                    img.close()
                except Exception:
                    log.debug("关闭保存用临时图失败", exc_info=True)

    def _require_src(self) -> bool:
        if not self._src_path or not os.path.isfile(self._src_path):
            self._status("请先选择或拖入一张图片", ok=False, hint="尚未选图")
            return False
        return True
