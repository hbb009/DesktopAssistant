import io
import os
from queue import Queue
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image
from PyQt5.QtCore import QEventLoop, QTimer
from PyQt5.QtWidgets import QApplication

from utils import background_image_download as download
from utils import browser_image_save as capture


@unittest.skipUnless(os.name == "nt", "Windows clipboard and window APIs")
class BrowserMenuWindowsTest(unittest.TestCase):
    def setUp(self):
        import pywintypes
        self.menu = object.__new__(capture._CopyImageMenu)
        self.clip = self.menu._clipboard = MagicMock()
        self.gui = self.menu._gui = MagicMock()
        self.clip.error = self.gui.error = pywintypes.error
        self.busy = pywintypes.error(5, "OpenClipboard", "Access denied")
        self.menu._log = MagicMock()
        # 与 _CopyImageMenu.__init__ 相同：没有传入时直接在当前线程执行剪贴板操作。
        self.menu._main_call = capture._MainThreadCall.direct()
        # MagicMock 的句柄会被当成真实内存句柄传给 GlobalSize，导致堆损坏；返回 0 表示没有数据。
        self.clip.GetClipboardDataHandle.return_value = 0
        # 默认剪贴板里没有文字格式；需要时由各测试自行设置。
        self.clip.IsClipboardFormatAvailable.return_value = False

    def test_edp_marker_uses_browser_without_reading_clipboard_payloads(self):
        self.clip.EnumClipboardFormats.side_effect = [13, 49195, 0]
        self.clip.RegisterClipboardFormat.return_value = 49195
        self.assertIsNone(self.menu._clipboard_snapshot())
        self.clip.GetClipboardData.assert_not_called()
        self.clip.EmptyClipboard.assert_not_called()
        self.clip.CloseClipboard.assert_called_once()

    def test_unreadable_registered_format_keeps_original_clipboard(self):
        self.clip.EnumClipboardFormats.side_effect = [49198, 0]
        self.clip.GetClipboardData.side_effect = self.clip.error(0, "GetClipboardData", "No error message")
        self.assertIsNone(self.menu._clipboard_snapshot())
        self.clip.EmptyClipboard.assert_not_called()
        self.clip.CloseClipboard.assert_called_once()

    def test_foreign_save_dialog_never_receives_input(self):
        from utils import browser_save_dialog as dialog
        with patch.object(dialog.gui, "GetForegroundWindow", return_value=77), patch.object(dialog, "_edit_text") as edit:
            with self.assertRaises(ValueError):
                dialog.submit_save_dialog(1, 2, Path("unused"))
            edit.assert_not_called()

    def test_owned_chromium_dialog_can_run_in_browser_child_process(self):
        from utils import browser_save_dialog as dialog
        browser, child = MagicMock(), MagicMock()
        browser.exe.return_value = child.exe.return_value = r"C:\Browser\chrome.exe"
        child.ppid.return_value = 10
        with patch.object(dialog, "gui") as gui, patch.object(dialog, "win32process") as proc, \
                patch.object(dialog.psutil, "Process", side_effect=lambda pid: {10: browser, 20: child}[pid]):
            gui.GetClassName.return_value = "#32770"
            gui.GetAncestor.return_value = 1
            proc.GetWindowThreadProcessId.side_effect = lambda hwnd: (100, {1: 10, 2: 20}[hwnd])
            self.assertTrue(dialog._belongs_to(2, 1))
            child.ppid.return_value = 99
            self.assertFalse(dialog._belongs_to(2, 1))

    def test_brief_clipboard_lock_retries_before_reading(self):
        self.clip.OpenClipboard.side_effect = [self.busy, None]
        self.clip.EnumClipboardFormats.return_value = 0
        self.clip.GetClipboardSequenceNumber.return_value = 12
        # 现在备份的是剪贴板文字本身，空剪贴板返回空字符串。
        self.assertEqual(self.menu._clipboard_snapshot(), (12, ''))
        self.assertEqual(self.clip.OpenClipboard.call_count, 2)
        self.clip.CloseClipboard.assert_called_once()
        self.clip.EmptyClipboard.assert_not_called()

    def test_held_clipboard_lock_returns_actionable_error(self):
        self.clip.OpenClipboard.side_effect = self.busy
        self.menu._callback_type = lambda fn: fn
        self.menu._log = MagicMock()
        self.menu._user32 = MagicMock()
        self.menu._user32.GetAsyncKeyState.return_value = 0
        self.gui.GetForegroundWindow.return_value = 100
        with patch.object(capture.time, "monotonic", side_effect=[0, 0, 1]):
            link, reason = self.menu.capture(100, capture.wt.POINT(), threading.Event())
        self.assertEqual(link, "")
        self.assertIn("剪贴板正被占用", reason)
        self.menu._log.exception.assert_called_once()
        self.clip.EmptyClipboard.assert_not_called()
        self.gui.CreateWindow.assert_not_called()

    def test_disappearing_window_does_not_hide_browser_popup(self):
        def enumerate_windows(collect, arg):
            for hwnd in (2, 3):
                collect(hwnd, arg)
        self.gui.EnumWindows.side_effect = enumerate_windows
        self.gui.GetAncestor.side_effect = [self.gui.error(1400, "GetAncestor", "Invalid window"), 1]
        self.gui.GetClassName.return_value = "Chrome_WidgetWin_2"
        self.assertEqual(self.menu._popups(1), [3])


class FastImageCaptureTest(unittest.TestCase):
    def capture_at_same_point(self, result, delay=0):
        stop, busy = threading.Event(), threading.Event()
        requests, seen = Queue(), []
        requests.put(("operation", 12, 100, 200, time.monotonic() - delay))
        def on_link(*args):
            seen.append(args)
            stop.set()
        user, gui = MagicMock(), MagicMock()
        user.WindowFromPhysicalPoint.return_value = 13
        gui.GetAncestor.return_value = gui.GetForegroundWindow.return_value = 12
        service = capture.BrowserImageSave(MagicMock(), on_link)
        with patch.object(capture, "_AccessibleImage") as tree, patch.object(capture, "_CopyImageMenu") as menu:
            tree.return_value.src_at.return_value = "https://example.test/previous.png"
            menu.return_value.capture.return_value = result
            service._capture_hover_links(stop, requests, busy, user, MagicMock(), gui, MagicMock(), lambda hwnd: True)
            tree.return_value.src_at.assert_not_called()
        return seen[0][1:]

    def test_carousel_uses_rendered_image(self):
        result = ("https://example.test/current.png", "menu")
        self.assertEqual(self.capture_at_same_point(result), result)

    def test_no_current_image_rejects_stale_source(self):
        self.assertEqual(self.capture_at_same_point(("", "missing")), ("", "missing"))

    def test_expired_request_does_not_capture_later_slide(self):
        self.assertEqual(self.capture_at_same_point(("new slide", ""), delay=2)[0], "")


class FastImageTransferTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        pixels = bytes(range(256)) * (2048 * 1024 * 3 // 256)
        with io.BytesIO() as stream:
            Image.frombytes("RGB", (2048, 1024), pixels).save(stream, "PNG", compress_level=0)
            cls.png = stream.getvalue()

    def transfer(self, mode, payload=None):
        payload = payload or self.png
        requests = []

        class Server(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                r = self.headers.get("Range")
                requests.append(r)
                body, code, etag = payload, 200, '"fixture"'
                bounds = None
                if r and mode != "ignore":
                    start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", r).groups())
                    end = min(end, len(body) - 1)
                    bounds = f"bytes {start}-{end}/{len(body)}"
                    body, code = body[start:end + 1], 206
                    if start and mode == "changed":
                        etag = '"changed"'
                    if start and mode == "wrong-range":
                        bounds = f"bytes 0-{end-start}/{len(payload)}"
                    if start and self.headers.get("If-Range") != '"fixture"':
                        code, body = 412, b""
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", etag)
                if bounds:
                    self.send_header("Content-Range", bounds)
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as folder:
            worker = download.BackgroundImageDownload(None, "fast-save-test")
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            saved, errors = [], []
            worker.saved.connect(saved.append)
            worker.failed.connect(errors.append)
            worker.saved.connect(loop.quit)
            worker.failed.connect(loop.quit)
            proxy = f"http://127.0.0.1:{server.server_port}"
            with patch.object(download, "getproxies", return_value={"http": proxy}), \
                 patch.object(download, "proxy_bypass", return_value=False), \
                 patch.dict(os.environ, {"NO_PROXY": ""}):
                worker.submit("http://image.civitai.com/selected.png", folder, "test")
                timer.start(10000)
                loop.exec_()
            worker.stop()
            self.assertFalse(errors, errors)
            self.assertEqual(len(saved), 1)
            self.assertEqual(Path(saved[0]).read_bytes(), payload)
            self.assertEqual([f.name for f in Path(folder).iterdir()], ["selected.png"])
        return requests

    def test_parallel_ranges(self):
        calls = self.transfer("ranges")
        self.assertEqual(len(calls), 4)
        self.assertNotIn(None, calls)

    def test_ignores_range(self):
        self.assertEqual(len(self.transfer("ignore")), 1)

    def test_entity_changed(self):
        self.assertIsNone(self.transfer("changed")[-1])

    def test_bad_content_range(self):
        self.assertIsNone(self.transfer("wrong-range")[-1])

    def test_small_image(self):
        with io.BytesIO() as stream:
            Image.new("RGB", (16, 16)).save(stream, "PNG")
            self.assertEqual(len(self.transfer("ranges", stream.getvalue())), 1)

    @unittest.skipUnless(os.name == "nt", "Windows browser Save As dialog")
    def test_browser_save_waits_for_complete_image_and_keeps_existing_name(self):
        with tempfile.TemporaryDirectory() as folder:
            # TEMP 可能是 8.3 短路径（如 RUNNER~1），下载结果返回的是完整路径，统一解析后再比较。
            destination = Path(folder).resolve()
            (destination / "原图.png").write_bytes(b"existing")
            worker = download.BackgroundImageDownload(None, "test")
            saved = []
            worker.saved.connect(saved.append)
            directories = []
            def submit(browser, dialog, directory):
                directories.append(directory)
                (directory / "image.png.crdownload").write_bytes(self.png)
                return "原图.png"
            with patch("utils.browser_save_dialog.submit_save_dialog", side_effect=submit):
                worker.submit_browser_save(1, 2, folder, "op")
            worker._poll_browser_saves()
            self.assertTrue(worker.busy)
            self.assertFalse(saved)
            (directories[0] / "image.png.crdownload").rename(directories[0] / "image.png")
            worker._poll_browser_saves()
            self.assertFalse(worker.busy)
            self.assertEqual(saved, [str(destination / "原图 (1).png")])
            self.assertEqual(Path(saved[0]).read_bytes(), self.png)
            self.assertEqual((destination / "原图.png").read_bytes(), b"existing")
