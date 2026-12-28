"""Offline tests for download-based promotion."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import requests

from utils import parse_priority as pp, xcom


class DownloadRankTests(TestCase):
    names = ["VxTwitter", "yt-dlp", "Syndication"]

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "ranks.json"
        self.now = 0
        self.state = pp.ParserPriority(clock=lambda: self.now, storage=self.file)
        for module in (pp, xcom):
            p = patch.object(module, "priority", self.state)
            p.start()
            self.addCleanup(p.stop)
        self.state.order("xcom", self.names)

    def order(self):
        return self.state.order("xcom", self.names)

    def test_single_step_per_task_and_restart(self):
        route = ("xcom", "Syndication")
        pp.promote_downloads([route, route, None])
        self.assertEqual(self.order(), ["VxTwitter", "Syndication", "yt-dlp"])
        self.assertEqual(pp.ParserPriority(storage=self.file).order("xcom", self.names), self.order())
        pp.promote_downloads([route])
        pp.promote_downloads([route])
        self.assertEqual(self.order(), ["Syndication", "VxTwitter", "yt-dlp"])
        self.assertEqual(self.state.order("other", self.names), self.names)

    def test_cooldown_is_separate(self):
        self.state.promote("xcom", "yt-dlp")
        for _ in range(2):
            self.state.record("xcom", "yt-dlp", False)
        self.assertEqual(self.order()[-1], "yt-dlp")
        self.now = 301
        self.assertEqual(self.order()[0], "yt-dlp")

    def test_parse_only_does_not_promote(self):
        with patch.object(xcom, "_vx_tweet", side_effect=ValueError()), patch.object(
                xcom, "_ytdlp_entries", side_effect=ValueError()), patch.object(
                xcom, "fetch_tweet", return_value={"video": {"variants": [
                    {"src": "https://video.twimg.com/vid/720x480/test.mp4"}]}}):
            info, _ = xcom.parse_xcom("https://x.com/example/status/123/video/1")
        self.assertEqual(info["_download_route"], ("xcom", "Syndication"))
        self.assertEqual(self.order(), self.names)
        self.assertFalse(self.file.exists())

    def run_worker(self, status, refresh=False, cancelled=False):
        from pages import page_other_video as other
        job = dict(filename="test.mp4", label="720p", platform="xcom",
                   url="https://video.twimg.com/old.mp4", _download_route=("xcom", "yt-dlp"))
        if refresh:
            job["page_url"] = "https://x.com/example/status/123/video/1"
        worker = other.OtherDownloadWorker([job], str(self.root), [cancelled])
        def reply(url, **kwargs):
            r = requests.Response()
            r.url = url
            r.status_code = status if "old" in url else 200
            r._content = b"\0\0\0\x18ftypisom" + bytes(15000)
            r._content_consumed = True
            r.headers["Content-Type"] = "video/mp4"
            r.headers["Content-Length"] = str(len(r._content))
            return r
        new = (dict(_download_route=("xcom", "Syndication")),
               [dict(label="720p", url="https://video.twimg.com/new.mp4")])
        with patch("requests.get", side_effect=reply), patch.object(other, "parse_xcom", return_value=new):
            worker.run()

    def test_refresh_promotes_only_final_route(self):
        self.run_worker(404, refresh=True)
        self.assertTrue((self.root / "test.mp4").is_file())
        self.assertEqual(self.order(), ["VxTwitter", "Syndication", "yt-dlp"])

    def test_failure_cancel_and_success(self):
        self.run_worker(404)
        self.run_worker(200, cancelled=True)
        self.assertFalse(self.file.exists())
        self.run_worker(200)
        self.assertEqual(self.order(), ["yt-dlp", "VxTwitter", "Syndication"])

    def test_reused_file_is_not_a_download(self):
        from pages import page_douyin as dy
        names = ["分享页", "网页详情", "Mobile"]
        self.state.order("douyin", names)
        link = "https://cdn.example.org/video.mp4"
        info = {"aweme_id": "123", "aweme_type": 4, "_download_route": ("douyin", "Mobile"),
                "video": {"play_addr": {"url_list": [link]}}}
        items = dy.parse_media(info)
        self.assertTrue(items)
        worker = dy.DownloadWorker(items, "author", "demo", 0, str(self.root), [False], video_info=info)
        with patch("utils.download_reuse.completed_file", return_value=str(self.root / "existing.mp4")) as reuse, patch.object(
                dy.req_lib, "get") as get:
            worker.run()
            reuse.assert_called()
            get.assert_not_called()
        self.assertFalse(self.file.exists())
        self.assertEqual(self.state.order("douyin", names), names)

    def test_defaults_not_persisted_for_other_platforms(self):
        import json
        self.state.order("other", ["a", "b"])
        self.state.promote("xcom", "Syndication")
        self.assertEqual(list(json.loads(self.file.read_text(encoding="utf-8"))), ["xcom"])
        self.assertEqual(self.state.order("other", ["b", "a"]), ["b", "a"])
