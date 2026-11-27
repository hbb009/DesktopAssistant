import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from utils import download_reuse


class DownloadReuseTests(unittest.TestCase):
    def test_concurrent_probes_share_success_and_respect_headers(self):
        started, release = Event(), Event()

        def request(url, headers):
            started.set()
            return release.wait(3)

        request = Mock(side_effect=request)
        probe = download_reuse.MediaProbes(request)
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(probe, "media", {"Referer": "page"})
            self.assertTrue(started.wait(3))
            second = pool.submit(probe, "media", {"referer": "page"})
            release.set()
            self.assertTrue(first.result() and second.result())
        self.assertEqual(request.call_count, 1)
        self.assertTrue(probe("media", {"Referer": "another page"}))
        self.assertEqual(request.call_count, 2)

    def test_transient_failure_can_retry(self):
        probe = download_reuse.MediaProbes(Mock(side_effect=[False, True]))
        self.assertFalse(probe("media"))
        self.assertTrue(probe("media"))
        self.assertTrue(probe("media"))
        self.assertEqual(probe.probe.call_count, 2)

    def test_file_must_match_job_directory_and_saved_signature(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "video.mp4"
            path.write_bytes(b"complete")
            key = ("video", "123", "1080p")
            with patch.object(download_reuse, "records_file", side_effect=root.joinpath):
                download_reuse.remember_file(directory, key, str(path))
                self.assertEqual(download_reuse.completed_file(directory, key), str(path))
                self.assertFalse(download_reuse.completed_file(directory, ("video", "123", "720p")))
                self.assertFalse(download_reuse.completed_file(directory, ("video", "456", "1080p")))
                self.assertFalse(download_reuse.completed_file(str(root / "other"), key))
                path.write_bytes(b"changed")
                self.assertFalse(download_reuse.completed_file(directory, key))
                path.unlink()
                self.assertFalse(download_reuse.completed_file(directory, key))
