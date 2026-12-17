"""下载落盘前的内容校验、临时文件和同名保护。"""
import os
import tempfile
from contextlib import contextmanager

from utils.download_watchdog import StalledDownloadError, find_socket


class InvalidMedia(ValueError):
    pass


@contextmanager
def staging(dest, suffix=".part"):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(dest)),
                               prefix=".download-", suffix=suffix)
    os.close(fd)
    try:
        yield tmp
    finally:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass


def publish(tmp, dest, overwrite=False):
    """同目录提交；Windows 上 rename 遇到同名会失败，避免先检查再覆盖。"""
    if overwrite:
        os.replace(tmp, dest)
        return dest
    stem, ext = os.path.splitext(dest)
    n = 0
    while True:
        path = dest if not n else f"{stem}_{n}{ext}"
        try:
            if os.name == "nt":
                os.rename(tmp, path)
            else:
                os.link(tmp, path)
                os.remove(tmp)
            return path
        except FileExistsError:
            n += 1


def check_response(headers, size):
    mime = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if mime.startswith("text/") or mime.endswith(("json", "xml", "html")):
        raise InvalidMedia(f"服务器返回 {mime}，不是媒体文件")
    length = headers.get("Content-Length")
    if (headers.get("Content-Encoding", "identity").lower() in ("", "identity")
            and length and str(length).isdigit() and int(length) != size):
        raise InvalidMedia(f"下载不完整：{size}/{length} 字节")
    cr = headers.get("Content-Range", "")
    if cr and cr.strip().lower() != f"bytes 0-{size - 1}/{size}":
        raise InvalidMedia("服务器仅返回部分媒体")


def image_format(head):
    for magic, ext in ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"),
                       (b"GIF87a", "gif"), (b"GIF89a", "gif"), (b"BM", "bmp"),
                       (b"II*\0", "tif"), (b"MM\0*", "tif"), (b"\xff\x0a", "jxl")):
        if head.startswith(magic):
            return ext
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    if head[4:8] == b"ftyp":
        if b"avif" in head[:40] or b"avis" in head[:40]:
            return "avif"
        if head[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
            return "heic"
    if head[4:8] == b"JXL ":
        return "jxl"
    return ""


def check_media(path, kind="media"):
    size = os.path.getsize(path)
    if size < 64:
        raise InvalidMedia(f"文件过小（{size} 字节）")
    with open(path, "rb") as f:
        head = f.read(512)
    image = image_format(head)
    if kind == "image":
        if not image:
            raise InvalidMedia("未识别到有效的图片文件头")
        if image in ("jpg", "png"):
            with open(path, "rb") as f:
                f.seek(max(0, size - 4096))
                tail = f.read()
            marker = b"\xff\xd9" if image == "jpg" else b"IEND\xaeB\x60\x82"
            if marker not in tail:
                raise InvalidMedia("图片缺少结束标记，可能下载不完整")
        if image == "webp" and int.from_bytes(head[4:8], "little") + 8 > size:
            raise InvalidMedia("WebP 图片数据不完整")
        return image
    container = (head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"styp")
                 or head.startswith((b"\x1aE\xdf\xa3", b"FLV", b"OggS", b"\x00\x00\x01\xba"))
                 or head[0] == 0x47 and head[188:189] == b"G"
                 or head.startswith(b"RIFF") and head[8:12] == b"AVI ")
    audio = (head.startswith((b"ID3", b"fLaC", b"MAC "))
             or head[0] == 255 and head[1] & 0xe0 == 0xe0
             or head.startswith(b"RIFF") and head[8:12] == b"WAVE")
    if image or not (container or (audio and kind != "video")):
        raise InvalidMedia("未识别到有效的音视频文件头")


def fetch_video(worker, url, path, key, headers, wd, stall_msg, job_index, job_total,
                requests_module):
    """即梦、LibTV、其他视频共用直链下载。"""
    wd.begin(key)
    try:
        def check():
            if worker._cancel and worker._cancel[0]:
                raise InterruptedError()
            if wd.is_dead(key):
                raise StalledDownloadError(stall_msg)

        check()
        if requests_module:
            response = requests_module.get(url, headers=headers, stream=True, timeout=60)
        else:
            import urllib.request
            response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)
        with response as r, staging(path) as tmp:
            if requests_module:
                r.raise_for_status()
            wd.attach_socket(key, find_socket(r))
            length = int(r.headers.get("Content-Length") or 0)
            size = 0
            chunks = r.iter_content(65536) if requests_module else iter(lambda: r.read(65536), b"")
            last = -1
            with open(tmp, "wb") as f:
                for chunk in chunks:
                    check()
                    if not chunk:
                        continue
                    f.write(chunk)
                    size += len(chunk)
                    wd.touch(key)
                    pct = size * 100 // length if length else 0
                    if pct != last:
                        worker._emit_job_progress(job_index, job_total, size, length)
                        last = pct
            check()
            check_response(r.headers, size)
            check_media(tmp, "video")
            if os.name == "nt":
                os.rename(tmp, path)
            else:
                os.link(tmp, path)
            return size
    finally:
        wd.end(key)
