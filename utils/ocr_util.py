import os
import tempfile

_MAX_EDGE = 2048


def pixmap_to_png_path(pixmap, *, max_edge: int = _MAX_EDGE) -> str:
    """主线程调用：QPixmap → 临时 PNG 路径（可缩小）。"""
    from PyQt5.QtCore import Qt

    if pixmap is None or pixmap.isNull():
        raise ValueError("空图像")

    img = pixmap.toImage()
    w, h = img.width(), img.height()
    edge = max(w, h)
    if max_edge and edge > max_edge:
        scale = max_edge / float(edge)
        nw = max(1, int(w * scale))
        nh = max(1, int(h * scale))
        img = img.scaled(nw, nh, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    fd, path = tempfile.mkstemp(prefix="da_ocr_", suffix=".png")
    os.close(fd)
    if not img.save(path, "PNG"):
        try:
            os.remove(path)
        except Exception:
            pass
        raise RuntimeError("无法写入临时截图")
    return path
