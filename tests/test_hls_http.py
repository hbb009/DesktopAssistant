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
