"""Offline regression for the X link -> download page -> worker -> completion path."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class XDownloadFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_enter_runs_x_download_with_vx_first(self):
        import requests
        from PyQt5.QtTest import QTest
        from pages import page_other_video as other
        from utils import xcom, parse_priority
        state = parse_priority.ParserPriority()
        for module in (xcom, parse_priority):
            isolated = patch.object(module, "priority", state)
            isolated.start()
            self.addCleanup(isolated.stop)

        url = "https://x.com/example/status/123/video/1"
        direct = "https://video.twimg.com/amplify_video/456/vid/avc1/1080x1080/test.mp4"
        payload = b"\0\0\0\x18ftypisom" + bytes(256)

        def get(target, **opts):
            response = requests.Response()
            response.url = target
            response.status_code = 200
            response._content_consumed = True
            if target == xcom._SYNDICATION:
                response.status_code = 403
            elif target == "https://api.vxtwitter.com/example/status/123":
                response.json = lambda: {"tweetID": "123", "user_name": "Sample", "text": "Test",
                    "media_extended": [{"type": "video", "duration_millis": 58866, "url": direct}]}
            elif target == direct:
                response.headers["Content-Length"] = str(len(payload))
                response.headers["Content-Type"] = "video/mp4"
                response._content = payload
            else:
                raise AssertionError(target)
            return response

        with tempfile.TemporaryDirectory() as folder, patch.object(
                state, "promote", wraps=state.promote) as promote, patch.object(
                xcom, "_ytdlp_entries", side_effect=xcom.XComError("No video could be found")) as ydl, patch(
                "requests.get", side_effect=get) as http, patch.object(other, "active_names", return_value=set()), patch.object(
                other, "add_records", return_value=[]) as records, patch.object(other, "remember_download"), patch(
                "pages.page_jimeng.show_cursor_toast"), patch("pages.page_jimeng.report_download_failure"):
            page = other.PageOtherVideo()
            self.addCleanup(page.deleteLater)
            page._batch_mode = True
            page.notify_batch_item_done = Mock()
            page.save_edit.setText(folder)
            page.url_edit.setText(url)
            page.url_edit.returnPressed.emit()
            for _ in range(500):
                QTest.qWait(10)
                if page.notify_batch_item_done.called:
                    break
            for worker in (page._parse_worker, page._dl_worker):
                if worker is not None:
                    self.assertTrue(worker.wait(2000))
            ydl.assert_not_called()
            self.assertEqual(http.call_count, 2)
            self.assertTrue(page._last_download_ok)
            promote.assert_called_once_with("xcom", "VxTwitter")
            self.assertEqual(page.progress.value(), 100)
            self.assertEqual(page._dl_total, 1)
            self.assertEqual(page._info["page_url"], url)
            self.assertEqual(page._info["platform"], "xcom")
            page.notify_batch_item_done.assert_called_once()
            self.assertTrue(page.notify_batch_item_done.call_args.args[0])
            self.assertEqual(page.notify_batch_item_done.call_args.kwargs["source"], "xcom")
            self.assertEqual(http.call_args.args[0], direct)
            self.assertEqual(http.call_args.kwargs["headers"]["Referer"], "https://x.com/")
            files = list(Path(folder).glob("*.mp4"))
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].read_bytes(), payload)
            self.assertEqual(records.call_args.args[0][0]["name"], files[0].name)
