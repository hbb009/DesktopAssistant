import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from pages.page_other_video import OtherDownloadWorker
from utils.hls_http import get_playlist
from utils.missav import fetch_text


URL = "https://cdn.example.invalid/test/video.m3u8"
EOF = requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING")


def response(data, status=200):
    r = requests.Response()
    r.status_code = status
    r.url = URL
    r.headers["Content-Length"] = str(len(data))
    r._content = data
    r._content_consumed = True
    return r


@patch("utils.hls_http.time.sleep")
class PlaylistTests(unittest.TestCase):
    def test_master_reconnects(self, sleep):
        client, log = Mock(), Mock()
        client.get.side_effect = [EOF, response(b"#EXTM3U")]
        url = URL.replace("video", "playlist")
        self.assertEqual(fetch_text(url, session=client, log_cb=log), "#EXTM3U")
        log.assert_called_once()
        self.assertEqual(client.get.call_args_list[0], client.get.call_args_list[1])
        sleep.assert_called_once_with(0.5)

    def test_exhaustion_and_certificate(self, sleep):
        for error, attempts in [(EOF, 3), (requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED"), 1)]:
            client = Mock()
            client.get.side_effect = error
            with self.assertRaises(requests.exceptions.SSLError):
                get_playlist(client, URL, headers={}, timeout=10)
            self.assertEqual(client.get.call_count, attempts)

    def test_http_status_preserved(self, sleep):
        client = Mock()
        client.get.return_value = response(b"", 403)
        self.assertEqual(get_playlist(client, URL, headers={}, timeout=10).status_code, 403)
        client.get.assert_called_once()
        sleep.assert_not_called()

    def test_cancel_between_attempts(self, sleep):
        client = Mock()
        client.get.side_effect = EOF
        with self.assertRaises(InterruptedError):
            get_playlist(client, URL, headers={}, timeout=10, cancelled=Mock(side_effect=[False, True]))
        client.get.assert_called_once()

    def test_media_playlist_and_segments_share_session(self, sleep):
        job = dict(url=URL, filename="test.mp4", platform="missav", label="1080p")
        manifest = b'#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:1,\nv.m4s\n#EXT-X-ENDLIST'
        init = b"\0\0\0\x18ftypisom" + bytes(15000)
        segment = b"\0\0\0\x40moof" + bytes(56)
        with tempfile.TemporaryDirectory() as folder, patch("requests.Session") as factory:
            client = factory.return_value
            client.get.side_effect = [EOF, response(manifest), response(init), response(segment)]
            worker = OtherDownloadWorker([job], folder, [False])
            worker.run()
            self.assertEqual((Path(folder) / "test.mp4").read_bytes(), init + segment)
            self.assertEqual(client.get.call_count, 4)
            client.close.assert_called_once()

    def test_invalid_segment_retries_without_refresh(self, sleep):
        worker = OtherDownloadWorker([], ".", [False])
        client, wd = Mock(), Mock()
        wd.is_dead.return_value = False
        ts = b"G" + bytes(187)
        client.get.side_effect = [response(b"broken"), response(ts)]
        self.assertEqual(worker._hls_get_segment(URL, {}, "k", wd, "", client), ts)
        self.assertEqual(client.get.call_count, 2)

    def test_persistent_segment_error_reports_position_and_status(self, sleep):
        job = dict(platform="missav", page_url="https://missav.live/cn/test-123", label="1080p")
        manifest = b"#EXTM3U\n#EXTINF:1,\na.ts\n#EXTINF:1,\nb.ts\n#EXT-X-ENDLIST"
        ts = b"G" + bytes(187)
        with tempfile.TemporaryDirectory() as folder, patch("requests.Session") as factory, \
                patch("pages.page_other_video.parse_missav") as parse:
            parse.return_value = ({}, [{"label":"1080p", "url":URL}])
            client = factory.return_value
            client.get.side_effect = [response(manifest), response(ts), response(b"", 404),
                                      response(manifest), response(b"", 404)]
            worker = OtherDownloadWorker([], folder, [False])
            wd = Mock()
            wd.is_dead.return_value = False
            with self.assertRaisesRegex(RuntimeError, "2/2.*HTTP 404"):
                worker._fetch_hls(job, URL, str(Path(folder)/"test.mp4"), "k", {}, wd, "")
            parse.assert_called_once()
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_ts_partial_tail_only_after_sync_and_length_checks(self, sleep):
        worker = OtherDownloadWorker([], ".", [False])
        worker._emit = Mock()
        client, wd = Mock(), Mock()
        wd.is_dead.return_value = False
        packet = b"G" + bytes(187)
        full = packet * 5555
        data = full + packet[:140]
        client.get.return_value = response(data)
        self.assertEqual(worker._hls_get_segment(URL, {}, "k", wd, "", client, ts_index=222), full)
        self.assertIn("140", worker._emit.call_args.args[0])
        client.get.assert_called_once()
        from pages.page_other_video import _HlsExpired
        for payload, index, length in [
            (data, None, len(data)),
            (data, 222, len(data)+48),
            (packet + bytes(188) + data, 222, len(data)+376),
            (full+b"error", 222, len(full)+5),
        ]:
            client.get.return_value = response(payload)
            client.get.return_value.headers["Content-Length"] = str(length)
            with self.assertRaises(_HlsExpired):
                worker._hls_get_segment(URL, {}, "k", wd, "", client, ts_index=index)
