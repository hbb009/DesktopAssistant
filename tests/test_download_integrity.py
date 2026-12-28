"""下载失败、媒体校验、同名保护和回退；仅使用本地临时目录和模拟响应。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from pages import page_bilibili as bili, page_youtube as yt, page_douyin as dy
from pages import page_gallery as gallery, page_other_video as other
from pages import page_jimeng as jimeng, page_liblib as liblib
from utils import download_media as dm


URL = "https://cdn.example.invalid/v.mp4"
MP4 = b"\0\0\0\x18ftypisom" + bytes(15000)
HTML = b"<html>error</html>" * 900


def response(data=MP4, status=200, mime="application/octet-stream"):
    r = requests.Response()
    r.status_code = status
    r.url = URL
    r.headers.update({"Content-Type": mime, "Content-Length": str(len(data))})
    r._content = data
    r._content_consumed = True
    return r


class MediaTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.target = self.folder / "test.mp4"
        self.job = dict(filename=self.target.name, url=URL, label="原片",
                        record={"name": self.target.name})
        self.cancel = [False]

    def run_jobs(self, replies, cls=other.OtherDownloadWorker):
        w = cls([self.job], str(self.folder), self.cancel)
        result = []
        w.done.connect(lambda folder, n: result.append(n))
        w.cancelled.connect(lambda: result.append("cancel"))
        with patch("requests.get", side_effect=replies) as get:
            w.run()
        self.assertTrue(w._wd._stop.is_set())
        self.assertFalse(w._wd._items)
        self.assertEqual(len(result), 1)
        self.calls = [c.args[0] for c in get.call_args_list]
        self.saved = getattr(w, "_saved_records", [])
        return result[0]

    def test_fake_video(self):
        for cls in (other.OtherDownloadWorker, jimeng.DownloadWorker, liblib.DownloadWorker):
            with self.subTest(cls=cls):
                self.assertEqual(self.run_jobs([response(HTML)], cls), 0)
                self.assertFalse(self.saved)
                self.assertFalse(list(self.folder.iterdir()))

    def test_cancel(self):
        def chunks(size):
            yield MP4
            self.cancel[0] = True
        r = response()
        r.iter_content = chunks
        self.assertEqual(self.run_jobs([r]), "cancel")
        self.assertFalse(list(self.folder.iterdir()))

    def test_disconnect(self):
        def chunks(size):
            yield MP4[:512]
            raise requests.ConnectionError()
        r = response()
        r.iter_content = chunks
        self.assertEqual(self.run_jobs([r]), 0)
        self.assertFalse(list(self.folder.iterdir()))

    def test_alternative(self):
        self.job["url_alts"] = [URL, URL + "?new"]
        self.assertEqual(self.run_jobs([response(HTML), response()]), 1)
        self.assertEqual(self.calls, [URL, URL + "?new"])
        self.assertEqual(self.target.read_bytes(), MP4)
        self.assertEqual(len(self.saved), 1)

    def test_refresh_same_quality(self):
        self.job.update(platform="jimeng", page_url="https://example.invalid/share")
        track = dy.MediaItem("video", "原片 · 1080p", URL + "?new", ".mp4")
        with patch.object(other, "load_jimeng_value"), patch.object(
                other, "build_media_specs", return_value=({}, [track])) as parse:
            self.assertEqual(self.run_jobs([response(status=404), response()]), 1)
            parse.assert_called_once()
        self.assertEqual(self.calls, [URL, track.url])

    def test_refresh_never_downgrades(self):
        self.job.update(platform="liblib", page_url="https://example.invalid/share")
        track = dy.MediaItem("video", "另一档", URL + "?new", ".mp4")
        with patch.object(other, "load_liblib_detail", return_value=({}, [track])) as parse:
            self.assertEqual(self.run_jobs([response(status=410)]), 0)
            parse.assert_called_once()
        self.assertFalse(self.saved)

    def test_hls_segment(self):
        self.job["url"] = "https://example.invalid/index.m3u8"
        manifest = b'#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:1,\nv.m4s\n#EXT-X-ENDLIST'
        self.assertEqual(self.run_jobs([response(manifest), response(), response(HTML)]), 0)
        self.assertFalse(list(self.folder.iterdir()))
        segment = b"\0\0\0\x40moof" + bytes(56)
        self.assertEqual(self.run_jobs([response(manifest), response(), response(segment)]), 1)
        self.assertEqual(self.target.read_bytes(), MP4 + segment)

    def test_video_protected_on_audio_error(self):
        self.target.write_bytes(b"existing video")
        self.job.update(filename="test.mp3", extract_audio=True)
        with patch.object(other, "_ffmpeg_extract_audio", return_value=(False, "error")):
            self.assertEqual(self.run_jobs([response()]), 0)
        self.assertEqual(self.target.read_bytes(), b"existing video")
        self.assertEqual(list(self.folder.iterdir()), [self.target])

    def test_audio_collision(self):
        dest = self.target.with_suffix(".mp3")
        dest.write_bytes(b"original")
        def convert(**kw):
            Path(kw["args"][-1]).write_bytes(b"ID3" + bytes(100))
            return Mock(returncode=0)
        with patch("utils.region_recorder.find_ffmpeg", return_value="ffmpeg"), \
                patch("subprocess.run", side_effect=convert):
            ok, new = dy._ffmpeg_extract_audio(str(self.target), ".mp3")
        self.assertTrue(ok)
        self.assertNotEqual(Path(new), dest)
        self.assertEqual(dest.read_bytes(), b"original")

    def test_music_bad_response(self):
        item = dy.MediaItem("audio", "song", URL, ".m4a")
        item._record_name = "song.m4a"
        w = dy.DownloadWorker([item], "a", "b", 0, str(self.folder), self.cancel)
        with patch("requests.get", return_value=response(HTML)):
            w.run()
        self.assertFalse(w._saved_records)
        self.assertFalse(list(self.folder.iterdir()))

    def test_direct_content_and_length(self):
        self.target.write_bytes(b"old")
        for mod in (bili, yt):
            for r in (response(HTML), response(b""), response()):
                if r.content == MP4:
                    r.headers["Content-Length"] = str(len(MP4) + 512)
                with patch("requests.get", return_value=r), self.assertRaises(Exception):
                    mod._http_download(URL, str(self.target))
                self.assertEqual(self.target.read_bytes(), b"old")
                self.assertFalse(list(self.folder.glob("*.part")))
            with patch("requests.get", return_value=response()):
                dest = self.folder / (mod.__name__ + ".mp4")
                mod._http_download(URL, str(dest))
                self.assertEqual(dest.read_bytes(), MP4)

    def test_gallery_curl_rejects_html(self):
        def curl(cmd, **kw):
            Path(cmd[cmd.index("-o") + 1]).write_bytes(HTML)
            return Mock(returncode=0, stdout="200", stderr="")
        session = Mock()
        session.get.side_effect = RuntimeError("unavailable")
        with patch("subprocess.run", side_effect=curl) as run, patch.object(
                gallery, "_system_proxy_for_curl", return_value=""):
            for host in ("i.pximg.net", "test.hath.network"):
                with self.assertRaises(RuntimeError):
                    gallery.download_one_image(session, f"https://{host}/1.jpg",
                                               str(self.folder / "1"), referer=URL)
                self.assertFalse(list(self.folder.iterdir()))
            self.assertEqual(run.call_count, 3)

    def test_gallery_stream_rejects_error(self):
        session = Mock()
        session.get.return_value = response(HTML)
        with self.assertRaises(dm.InvalidMedia):
            gallery.download_one_image(session, URL, str(self.folder / "1"))
        self.assertFalse(list(self.folder.iterdir()))

