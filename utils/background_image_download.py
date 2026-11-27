"""Download image URLs using a managed curl child process."""

from collections import deque
from email import policy
from email.parser import BytesHeaderParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlsplit
from urllib.request import getproxies, proxy_bypass
from xml.etree import ElementTree
import os
import re
import shutil
import time

from PIL import Image, UnidentifiedImageError
from PyQt5.QtCore import QObject, QProcess, QTimer, pyqtSignal


_SUFFIXES = {
    "AVIF": (".avif",), "BMP": (".bmp", ".dib"), "GIF": (".gif",), "ICO": (".ico",),
    "JPEG": (".jpg", ".jpeg", ".jpe", ".jfif"), "MPO": (".mpo", ".jpg", ".jpeg"),
    "JXL": (".jxl",), "PNG": (".png", ".apng"), "SVG": (".svg",),
    "TIFF": (".tiff", ".tif"), "WEBP": (".webp",),
}


def image_http_url(text):
    text = text.strip()
    if re.search(r"[\x00-\x20\x7f\\]", text):
        return None
    try:
        parts = urlsplit(text)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
            return None
        # Validate explicit ports before invoking curl.
        _ = parts.port
    except ValueError:
        return None
    return parts._replace(fragment="").geturl()


def _image_kind(path):
    try:
        with Image.open(path) as image:
            return image.format
    except (UnidentifiedImageError, Image.DecompressionBombError):
        with path.open("rb") as body:
            prefix = body.read(48)
            if prefix.startswith((b"\xff\x0a", b"\x00\x00\x00\x0cJXL \r\n\x87\n")):
                return "JXL"
            if prefix[4:8] == b"ftyp" and prefix[8:12] in (b"avif", b"avis"):
                return "AVIF"
            if prefix.lstrip().startswith((b"<", b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
                body.seek(0)
                try:
                    _, root = next(ElementTree.iterparse(body, events=("start",)))
                    if root.tag in {"svg", "{http://www.w3.org/2000/svg}svg"}:
                        return "SVG"
                except (ElementTree.ParseError, StopIteration):
                    pass
    return None


def _response_headers(headers):
    blocks = headers.replace(b"\r\n", b"\n").split(b"\n\n")
    final = next((block for block in reversed(blocks) if block.startswith(b"HTTP/")), b"")
    return BytesHeaderParser(policy=policy.default).parsebytes(final.partition(b"\n")[2])


_FIRST_RANGE = 1024 * 1024


def _verified_range(headers, path, first, last, total, etag):
    metadata = _response_headers(headers)
    return (
        metadata.get("Content-Range") == f"bytes {first}-{last}/{total}"
        and metadata.get("ETag") == etag
        and metadata.get("Content-Encoding", "identity").lower() == "identity"
        and path.is_file() and path.stat().st_size == last - first + 1
    )


def _download_name(headers, url, suffixes):
    metadata = _response_headers(headers)
    url_name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    raw_name = (metadata.get_filename() or url_name).replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", raw_name).strip(" .")
    stem, suffix = os.path.splitext(name)
    if not stem:
        stem = "image"
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", stem.split(".", 1)[0], re.I):
        stem = "_" + stem
    if suffix.lower() not in suffixes:
        suffix = suffixes[0]
    return (stem[:180].rstrip(" .") or "image") + suffix


def _publish_image(path, folder, name):
    stem, suffix = os.path.splitext(name)
    target = folder / name
    number = 1
    while True:
        try:
            # On Windows rename fails if the destination already exists.
            os.rename(path, target)
            return str(target)
        except FileExistsError:
            target = folder / f"{stem} ({number}){suffix}"
            number += 1


class BackgroundImageDownload(QObject):
    saved = pyqtSignal(str)
    failed = pyqtSignal(str)
    step_changed = pyqtSignal(str, str, bool, str)

    def __init__(self, parent, user_agent):
        super().__init__(parent)
        self._user_agent = user_agent
        self._curl = None
        self._queue = deque()
        self._browser_saves = {}
        self._browser_timer = QTimer(self)
        self._browser_timer.setInterval(200)
        self._browser_timer.timeout.connect(self._poll_browser_saves)
        self._job = None
        self._phase = "full"
        self._process = QProcess(self)
        self._process.started.connect(self._started)
        self._process.finished.connect(self._finished)
        self._process.errorOccurred.connect(self._process_error)

    @property
    def busy(self):
        return self._job is not None or bool(self._queue or self._browser_saves)

    def submit_browser_save(self, browser, dialog, folder, operation_id):
        from utils.browser_save_dialog import submit_save_dialog
        import win32gui
        folder = Path(folder).resolve()
        temp = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            temp = TemporaryDirectory(prefix=".fast-image-", dir=folder, ignore_cleanup_errors=True)
            name = submit_save_dialog(browser, dialog, Path(temp.name))
        except (OSError, ValueError, win32gui.error) as exc:
            if temp:
                temp.cleanup()
            self._fail(operation_id, "process", str(exc))
            return
        self._browser_saves[operation_id] = (temp, folder, name, time.monotonic() + 180)
        self._report(operation_id, "process", True, "已交给浏览器保存")
        self._browser_timer.start()

    def _poll_browser_saves(self):
        for operation_id, (temp, folder, suggested, deadline) in list(self._browser_saves.items()):
            step = "transfer"
            try:
                files = [p for p in Path(temp.name).iterdir() if p.is_file() and
                         (p.name == "image" or p.name.startswith("image.")) and
                         p.suffix.lower() not in {".crdownload", ".tmp", ".part"}]
                if not files:
                    if time.monotonic() < deadline:
                        continue
                    raise ValueError("未收到浏览器保存的图片，可能已取消或下载超时。")
                if len(files) != 1:
                    raise ValueError("浏览器返回了多个文件，无法确定目标图片。")
                body = files[0]
                self._report(operation_id, step, True, "浏览器已完成下载")
                step = "validate"
                kind = _image_kind(body)
                suffixes = _SUFFIXES.get(kind)
                if not suffixes:
                    raise ValueError("浏览器返回的文件无法识别为图片。")
                self._report(operation_id, step, True, f"{kind} · {body.stat().st_size} 字节")
                step = "save"
                name = _download_name(b"", "/" + quote(suggested, safe=""), suffixes)
                path = _publish_image(body, folder, name)
                self._report(operation_id, step, True, path)
                self.saved.emit(path)
            except (OSError, ValueError, SyntaxError) as exc:
                self._fail(operation_id, step, str(exc))
            del self._browser_saves[operation_id]
            temp.cleanup()
        if not self._browser_saves:
            self._browser_timer.stop()

    def submit(self, url, folder, operation_id=""):
        self._queue.append((operation_id, url, Path(folder)))
        self._start_next()

    def stop(self):
        self._browser_timer.stop()
        for operation_id, (temp, *_) in self._browser_saves.items():
            self._report(operation_id, "transfer", False, "速存已关闭。")
            temp.cleanup()
        self._browser_saves.clear()
        self._queue.clear()
        self._phase = "stopping"
        if self._process.state() != QProcess.NotRunning:
            self._process.kill()
            self._process.waitForFinished(1000)
        if self._job is not None:
            self._cleanup()

    def _start_next(self):
        while self._job is None and self._queue:
            operation_id, url, folder = self._queue.popleft()
            curl = self._curl
            if not curl or not os.path.isfile(curl):
                curl = shutil.which("curl.exe") or shutil.which("curl")
            if not curl:
                self._fail(operation_id, "process", "找不到 curl 下载程序。")
                continue
            try:
                temp = TemporaryDirectory(prefix=".image-download-", dir=folder, ignore_cleanup_errors=True)
            except OSError as error:
                code = getattr(error, "winerror", None) or error.errno
                self._fail(operation_id, "process", f"无法在速存目录创建临时文件（{code}）。")
                continue
            self._job = (operation_id, url, folder, temp)
            args = [
                "--disable", "--silent", "--show-error", "--fail", "--location", "--globoff", "--compressed",
                "--proto", "=http,https", "--proto-redir", "=http,https",
                "--connect-timeout", "20", "--max-time", "120",
                "--user-agent", self._user_agent, "--header", "Accept: image/*,*/*;q=0.8",
            ]
            parts = urlsplit(url)
            host = parts.hostname
            for domains, referer in (
                (("pximg.net",), "https://www.pixiv.net/"),
                (("wixmp.com", "deviantart.net", "deviantart.com"), "https://www.deviantart.com/"),
            ):
                if any(host == domain or host.endswith("." + domain) for domain in domains):
                    args += ["--referer", referer]
                    break
            if not proxy_bypass(host):
                proxy = getproxies().get(parts.scheme)
                if proxy:
                    args += ["--proxy", proxy]
            self._curl = curl
            self._base_args = args
            self._phase = "probe" if host == "image.civitai.com" else "full"
            self._start_body()

    def _start_body(self):
        _, url, _, temp = self._job
        root = Path(temp.name)
        args = self._base_args.copy()
        if self._phase == "probe":
            args += ["--header", "Accept-Encoding: identity", "--range", f"0-{_FIRST_RANGE - 1}"]
        self._process.start(self._curl, args + [
            "--dump-header", str(root / "headers"), "--output", str(root / "image"),
            "--write-out", "%{http_code}\n%{url_effective}", "--", url,
        ])

    def _continue_ranges(self, root, effective_url):
        # Some CDNs ignore Range or do not provide a strong version identifier.
        # Never append across different representations or accept a partial image.
        body = root / "image"
        headers = (root / "headers").read_bytes()
        meta = _response_headers(headers)
        match = re.fullmatch(r"bytes 0-(\d+)/(\d+)", meta.get("Content-Range", ""))
        if not match:
            raise ValueError("Missing Content-Range")
        last, total = map(int, match.groups())
        etag = meta.get("ETag")
        if (total <= 0 or last != min(total, _FIRST_RANGE) - 1
                or not _verified_range(headers, body, 0, last, total, etag)):
            raise ValueError("Incomplete first range")
        if last + 1 == total:
            return False
        if total > 64 * 1024 * 1024 or not re.fullmatch(r'"[!#-~]*"', etag or ""):
            raise ValueError("Full transfer required")
        self._range_etag = etag
        self._range_total = total
        self._range_url = effective_url
        width = max(_FIRST_RANGE, (total - _FIRST_RANGE + 2) // 3)
        self._ranges = [(i, min(i + width, total) - 1) for i in range(_FIRST_RANGE, total, width)]
        args = ["--disable", "--parallel", "--parallel-max", "3"]
        for n, (start, end) in enumerate(self._ranges):
            if n:
                args += ["--next"]
            args += self._base_args[1:] + [
                "--header", "Accept-Encoding: identity", "--header", "If-Range: " + etag,
                "--range", f"{start}-{end}", "--max-filesize", str(end - start + 1),
                "--dump-header", str(root / f"headers{n}"), "--output", str(root / f"part{n}"),
                "--write-out", "%{http_code} %{url_effective}\n", "--url", self._job[1],
            ]
        self._phase = "parts"
        self._process.start(self._curl, args)
        return True

    def _join_ranges(self, root, codes):
        if codes.splitlines() != ["206 " + self._range_url] * len(self._ranges):
            return False
        for n, (start, end) in enumerate(self._ranges):
            if not _verified_range((root / f"headers{n}").read_bytes(), root / f"part{n}",
                                   start, end, self._range_total, self._range_etag):
                return False
        with (root / "image").open("ab") as body:
            for n in range(len(self._ranges)):
                with (root / f"part{n}").open("rb") as part:
                    shutil.copyfileobj(part, body, length=1024 * 1024)
        return True

    def _report(self, operation_id, step, passed, detail):
        if operation_id:
            self.step_changed.emit(operation_id, step, passed, detail)

    def _fail(self, operation_id, step, message):
        self._report(operation_id, step, False, message)
        self.failed.emit(message)

    def _started(self):
        if self._job is not None:
            self._report(self._job[0], "process", True, f"curl PID {self._process.processId()}")

    def _cleanup(self):
        _, _, _, temp = self._job
        self._job = None
        temp.cleanup()

    def _process_error(self, error):
        if error == QProcess.FailedToStart and self._job is not None:
            operation_id = self._job[0]
            self._cleanup()
            self._fail(operation_id, "process", f"无法启动 curl 下载程序。{self._process.errorString()}")
            self._start_next()

    def _finished(self, exit_code, exit_status):
        if self._job is None:
            return
        operation_id, original_url, folder, temp = self._job
        output = bytes(self._process.readAllStandardOutput()).decode("utf-8", "replace")
        self._process.readAllStandardError()
        http_code, _, effective_url = output.partition("\n")
        http_code = http_code.strip()
        root = Path(temp.name)
        if self._phase == "stopping":
            self._cleanup()
            return
        if self._phase in {"probe", "parts"}:
            try:
                success = exit_status == QProcess.NormalExit and exit_code == 0
                if self._phase == "parts" and success and self._join_ranges(root, output):
                    http_code, effective_url = "206", self._range_url
                elif self._phase == "probe" and success and http_code == "206":
                    if self._continue_ranges(root, effective_url.strip()):
                        return
                elif self._phase == "parts" or http_code in {"206", "400", "416"}:
                    self._phase = "full"
                    self._start_body()
                    return
            except (OSError, ValueError):
                self._phase = "full"
                self._start_body()
                return
        elif http_code == "206":
            # A server returning an unsolicited partial body cannot be trusted as a full image.
            exit_code = 18
        has_http_code = len(http_code) == 3 and http_code.isascii() and http_code.isdigit() and http_code != "000"
        http = f"HTTP {http_code}" if has_http_code else "未收到 HTTP 状态"
        path, error = "", ""
        step = "transfer"
        try:
            if exit_status != QProcess.NormalExit or exit_code != 0:
                error = f"下载未完成（curl {exit_code}，{http}）。"
            else:
                self._report(operation_id, step, True, http)
                step = "validate"
                root = Path(temp.name)
                body = root / "image"
                kind = _image_kind(body)
                suffixes = _SUFFIXES.get(kind) or ()
                if suffixes:
                    self._report(operation_id, step, True, f"{kind} · {body.stat().st_size} 字节")
                    step = "save"
                    name = _download_name((root / "headers").read_bytes(), effective_url.strip() or original_url, suffixes)
                    path = _publish_image(body, folder, name)
                    self._report(operation_id, step, True, path)
                else:
                    error = "链接返回的内容无法识别为图片。"
        except (OSError, ValueError, SyntaxError) as exc:
            label = "无法写入速存目录" if step == "save" else "无法读取下载的图片"
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            error = f"{label}（系统错误 {code}）。" if code is not None else f"{label}（{type(exc).__name__}）。"
        finally:
            self._cleanup()
        if path:
            self.saved.emit(path)
        else:
            self._fail(operation_id, step, error)
        self._start_next()
