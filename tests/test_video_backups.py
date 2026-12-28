"""Offline fixtures. No live media or page requests."""
import json
import unittest
from unittest.mock import Mock, patch

from utils import parse_priority
from utils.bili_backup import BiliBackup


class BackupTests(unittest.TestCase):
    def setUp(self):
        state = patch.object(parse_priority, "priority", parse_priority.ParserPriority())
        state.start()
        self.addCleanup(state.stop)
        self.url = "https://www.bilibili.com/video/av123?p=2"
        self.meta = dict(aid=123, title="Title", pages=[dict(cid=10), dict(cid=20, part="Two")])
        self.play = dict(dash=dict(video=[dict(baseUrl="https://cdn.test/v", height=1080, width=1920)],
                                   audio=[dict(base_url="https://cdn.test/a")]))

    def test_bili_api_after_failure(self):
        from pages import page_bilibili as b
        with patch.object(b, "_run_one_extract_strategy", return_value={"ok": False}), patch(
                "utils.bili_backup.requests.get") as get:
            get.side_effect = [Mock(**{"json.return_value": dict(data=d)}) for d in (self.meta, self.play)]
            info, profile = b.extract_with_strategies(self.url, probe=lambda *_: True)
            self.assertEqual(get.call_args.kwargs["params"]["cid"], 20)
            self.assertEqual(profile["name"], "公开播放接口")
            selector = b.build_quality_options(info)[0][1]
            self.assertEqual(b._pick_formats_for_selector(selector, info["formats"])[0], "merge")

    def test_bili_embedded_and_page_validation(self):
        from pages import page_bilibili as b
        def body(cid):
            state = dict(videoData=self.meta, cid=cid)
            return ("window.__INITIAL_STATE__="+json.dumps(state)+";window.__playinfo__="
                    +json.dumps(dict(data=self.play))+";").encode()
        with patch.object(b, "_run_one_extract_strategy", return_value={"ok": False}), patch(
                "utils.bili_backup.requests.get") as get:
            get.side_effect = [TimeoutError(), Mock(content=body(20)), Mock(content=body(10))]
            info, profile = b.extract_with_strategies(self.url)
            self.assertIn("P2", info["title"])
            self.assertEqual(profile["name"], "网页内嵌数据")
            with self.assertRaisesRegex(ValueError, "分P"):
                BiliBackup(self.url).embedded()

    def test_no_partial_clip(self):
        with self.assertRaises(ValueError):
            BiliBackup(self.url)._info(self.meta, self.meta["pages"][1],
                {"format": "mp4", "durl": [{"url": "https://cdn.test/1"}, {"url": "https://cdn.test/2"}]})

    def test_primary_stops(self):
        from utils import xvideos
        with patch.object(xvideos, "_parse_native", return_value=("ok", [])), patch(
                "utils.video_backup.load_ytdlp") as backup:
            xvideos.parse_xvideos("https://www.xvideos.com/video123/test")
            backup.assert_not_called()

    def test_ytdlp_backup(self):
        from utils import xvideos, pornhub
        for module, parse, link in (
                (xvideos, xvideos.parse_xvideos, "https://www.xvideos.com/video123/test"),
                (pornhub, pornhub.parse_pornhub, "https://www.pornhub.com/view_video.php?viewkey=abc")):
            with patch.object(module, "_parse_native", side_effect=ValueError()), patch(
                    "utils.video_backup.load_ytdlp") as backend:
                ydl = backend.return_value.YoutubeDL.return_value.__enter__.return_value
                ydl.extract_info.return_value = {"formats": [
                    dict(url="https://cdn.test/low", height=360, ext="mp4"),
                    dict(url="https://cdn.test/high.m3u8", height=1080, protocol="m3u8_native"),
                    dict(url="https://cdn.test/silent", height=2160, acodec="none", ext="mp4")]}
                info, specs = parse(link)
                ydl.extract_info.assert_called_once_with(link, download=False)
                self.assertEqual(info["page_url"], link)
                self.assertEqual([s["height"] for s in specs], [1080, 360])

    def test_jimeng_invalid_page(self):
        from pages import page_jimeng as j
        item = {"video": {"originVideo": {"videoUrl": "https://cdn.test/v.mp4"}}}
        url = "https://jimeng.jianying.com/share/123456789012345678"
        with patch.object(j, "_http_get_text", return_value=("bad", url)), patch.object(
                j, "_fetch_item_info") as fetch, patch.object(j, "_api_item_to_value", return_value=item):
            self.assertEqual(j.load_jimeng_value(url), item)
            fetch.assert_called_once()

    def test_liblib_rsc(self):
        from pages import page_liblib as lib
        link = "https://cdn.test/out.mp4?sig=1"
        with patch.object(lib, "_fetch_detail", side_effect=["{}",json.dumps(dict(finalOutput=link))]) as fetch, patch(
                "urllib.request.urlopen", side_effect=TimeoutError()):
            _, items = lib.load_liblib_detail("https://libtv.com/test")
            self.assertTrue(fetch.call_args.args[1])
            self.assertEqual(items[0].url, link)

    def test_missav_plain(self):
        from utils.missav import parse_missav_page
        _, specs = parse_missav_page('source = "https://cdn.test/720p/video.m3u8";', "mock")
        self.assertEqual(specs[0]["url"], "https://cdn.test/720p/video.m3u8")

    def test_share_metadata(self):
        from pages.page_douyin import _qishui_page_data
        data = {"loaderData": {"ugc_video_page": {"id": 42}}}
        for body in (json.dumps(data), "window._ROUTER_DATA=JSON.parse("+json.dumps(json.dumps(data))+")"):
            self.assertEqual(_qishui_page_data("<script>"+body+"</script>", None), data)

    def test_refresh_keeps_protocol_and_quality(self):
        from pages import page_other_video as other
        worker = other.OtherDownloadWorker([], ".", [False])
        job = dict(platform="xvideos", label="1080p · HLS",
                   page_url="https://www.xvideos.com/video123/test", url="https://cdn.test/old.m3u8")
        specs = [dict(label="1080p · 直链", url="https://cdn.test/file.mp4"),
                 dict(label="720p · HLS", url="https://cdn.test/low.m3u8"),
                 dict(label="1080p · HLS", url="https://cdn.test/new.m3u8")]
        with patch.object(other, "parse_xvideos", return_value=({}, specs)):
            self.assertEqual(worker._refresh_url(job), specs[2]["url"])
            specs.pop()
            with self.assertRaisesRegex(RuntimeError, "同一档"):
                worker._refresh_url(job)

    def test_native_recovery_after_cooldown(self):
        from utils import xvideos
        now = 0
        parse_priority.priority.clock = lambda: now
        url = "https://www.xvideos.com/video123/test"
        with patch.object(xvideos, "_parse_native", side_effect=[ValueError(), ValueError(), "native"]) as native, patch(
                "utils.video_backup.ytdlp_video", return_value="fallback"):
            for _ in range(3):
                self.assertEqual(xvideos.parse_xvideos(url), "fallback")
            self.assertEqual(native.call_count, 2)
            now = 300
            self.assertEqual(xvideos.parse_xvideos(url), "native")
