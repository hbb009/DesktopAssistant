"""抖音普通视频回退下载。无网络请求，不写入下载历史。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pages import page_douyin as dy

APP = "https://aweme.snssdk.com/aweme/v1/play/?video_id=123"
CDN = "https://cdn.example.org/video.mp4"
MP4 = b"\x00\x00\x00\x18ftypisom" + bytes(12000)


def detail(*urls, aid="123"):
    return {"aweme_id": aid, "aweme_type": 4,
            "video": {"play_addr": {"url_list": list(urls)}}}


class VideoRetryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.cancel = [False]
        self.web = self.mock("pages.page_douyin.line_s_web_detail")
        self.mobile = self.mock("pages.page_douyin.line_a_mobile")
        self.get = self.mock("pages.page_douyin.req_lib.get")
        self.mock("utils.download_reuse.completed_file").return_value = ""
        self.remember = self.mock("utils.download_reuse.remember_file")

    def mock(self, name):
        ctx = patch(name)
        self.addCleanup(ctx.stop)
        return ctx.start()

    def download(self, responses, info=None):
        def get(url, **kwargs):
            r = dy.req_lib.Response()
            r.status_code, r._content = responses[url]
            r._content_consumed = True
            r.url = url
            return r

        self.get.side_effect = get
        info = info or detail(APP)
        worker = dy.DownloadWorker(dy.parse_media(info), "作者", "测试", 0,
                                   str(self.folder), self.cancel, video_info=info)
        result = []
        worker.done.connect(lambda _, count: result.append(count))
        worker.cancelled.connect(lambda: result.append("cancel"))
        worker.run()
        self.assertEqual(len(result), 1)
        return result[0]

    def speed_case(self, first, rest, refresh=True, known_size=True):
        # 用模拟时钟覆盖 5 秒窗口，不实际等待或请求网络。
        from PyQt5.QtCore import Qt
        info = detail(APP)
        info["_parsed_via"] = "分享页"
        self.web.return_value = detail(CDN if refresh else APP)
        now = [0.0]
        events, result = [], []

        def get(url, **kwargs):
            r = dy.req_lib.Response()
            r.status_code, r.url = 200, url
            r._content_consumed = True
            if url == APP:
                if known_size:
                    r.headers["Content-Length"] = str(len(first) + len(rest))

                def chunks(size):
                    now[0] += 5.1
                    yield first
                    now[0] += 1
                    yield rest
                r.iter_content = chunks
            else:
                r._content = MP4
                r.headers["Content-Length"] = str(len(MP4))
            return r

        self.get.side_effect = get
        worker = dy.DownloadWorker(dy.parse_media(info), "作者", "测试", 0,
                                   str(self.folder), self.cancel, video_info=info)
        worker.transfer.connect(lambda pct, text: events.append((pct, text)), Qt.DirectConnection)
        worker.done.connect(lambda _, n: result.append(n))
        with patch.object(dy, "time", wraps=dy.time) as clock:
            clock.monotonic.side_effect = lambda: now[0]
            worker.run()
        self.assertEqual(result, [1])
        self.assertFalse(list(self.folder.glob("*.part")))
        self.mobile.assert_not_called()
        return events, next(self.folder.glob("*.mp4")).read_bytes()

    def test_slow_switch_and_progress(self):
        events, data = self.speed_case(MP4, bytes(len(MP4) * 3))
        self.assertEqual([c.args[0] for c in self.get.call_args_list], [APP, CDN])
        self.assertTrue(any(p == 25 and "KB/s" in msg and "MB" in msg for p, msg in events))
        self.assertEqual(data, MP4)
        self.web.assert_called_once()

    def test_fast_does_not_refresh(self):
        first = MP4 + bytes(3 * 1024 * 1024)
        _, data = self.speed_case(first, MP4)
        self.assertEqual(data, first + MP4)
        self.web.assert_not_called()

    def test_nearly_finished_does_not_restart(self):
        _, data = self.speed_case(MP4, bytes(500))
        self.assertEqual(data, MP4 + bytes(500))
        self.web.assert_not_called()

    def test_slow_no_alternative_keeps_stream(self):
        events, data = self.speed_case(MP4, MP4, refresh=False, known_size=False)
        self.assertTrue(any("KB/s" in msg and "%" not in msg for _, msg in events))
        self.assertEqual(data, MP4 + MP4)
        self.get.assert_called_once()
        self.web.assert_called_once()

    def test_404_refresh(self):
        self.web.return_value = detail(APP, CDN)
        self.assertEqual(self.download({APP: (404, b""), CDN: (200, MP4)}), 1)
        self.assertEqual([c.args[0] for c in self.get.call_args_list], [APP, CDN])
        self.assertEqual(next(self.folder.glob("*.mp4")).read_bytes(), MP4)
        self.remember.assert_called_once()
        self.mobile.assert_not_called()

    def test_bad_body_and_mismatched_id(self):
        self.web.return_value = detail(CDN, aid="456")
        self.mobile.return_value = detail(CDN)
        self.assertEqual(self.download({APP: (200, b"<html>" * 3000), CDN: (200, MP4)}), 1)
        self.mobile.assert_called_once_with("123", "")

    def test_no_repeated_url(self):
        self.web.return_value = self.mobile.return_value = detail(APP)
        self.assertEqual(self.download({APP: (200, b"")}), 0)
        self.get.assert_called_once()
        self.remember.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_access_block_stops_retry(self):
        self.web.side_effect = dy.DouyinAccessBlocked("不可访问")
        self.assertEqual(self.download({APP: (404, b"")}), 0)
        self.mobile.assert_not_called()

    def test_cancel_during_refresh(self):
        def cancel(aid):
            self.cancel[0] = True
            return detail(CDN)
        self.web.side_effect = cancel
        self.assertEqual(self.download({APP: (404, b"")}), "cancel")
        self.get.assert_called_once()
        self.mobile.assert_not_called()

    def test_preserve_original_order_without_extra_bitrates(self):
        info = detail(APP, CDN)
        video = info["video"]
        video["bit_rate"] = [{"play_addr": {"url_list": [CDN + "?extra"]}}]
        video["bitRate"] = [{"playAddr": {"urlList": [CDN + "?more"]}}]
        self.assertEqual(dy._all_play_urls(video), [APP, CDN])
        self.assertEqual(self.download({APP: (200, MP4)}, info), 1)
        self.assertEqual([call.args[0] for call in self.get.call_args_list], [APP])
        self.web.assert_not_called()

    def test_original_uri_priority(self):
        info = detail(APP)
        info["video"]["play_addr"]["uri"] = CDN
        item = dy.parse_media(info)[0]
        self.assertEqual([item.url] + item.url_alts, [CDN, APP])

    def test_refresh_ignores_extra_bitrate(self):
        self.web.return_value = detail(CDN)
        self.web.return_value["video"]["bit_rate"] = [
            {"play_addr": {"url_list": [CDN + "?extra"]}}]
        self.mobile.return_value = detail(APP)
        self.assertEqual(self.download({APP: (404, b""), CDN: (404, b"")}), 0)
        self.assertEqual([call.args[0] for call in self.get.call_args_list], [APP, CDN])

    def test_slides_do_not_refresh(self):
        info = detail(APP)
        info["aweme_type"] = 68
        info["video"]["duration"] = 5000
        self.assertEqual(self.download({APP: (404, b"")}, info), 0)
        self.web.assert_not_called()
        self.mobile.assert_not_called()
