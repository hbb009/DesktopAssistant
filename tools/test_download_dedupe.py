import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from utils import download_confirm as confirm


class RenamedDownloadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_same_size_different_tail_and_exact_copy(self):
        original, new = self.root / "video.mp4", self.root / "video_1.mp4"
        prefix = b"x" * (1024 * 1024)
        original.write_bytes(prefix + b"A")
        new.write_bytes(prefix + b"B")
        compare = lambda: confirm.dedupe_by_size_after_rename(str(original), str(new))
        self.assertEqual(compare(), str(new))
        self.assertEqual(new.read_bytes(), prefix + b"B")
        new.write_bytes(original.read_bytes())
        self.assertEqual(compare(), str(original))
        self.assertFalse(new.exists())

    def test_gallery_includes_nested_hidden_files_and_empty_directories(self):
        original, new = self.root / "gallery", self.root / "gallery_1"
        for path in (original, new):
            (path / "chapter").mkdir(parents=True)
            (path / "chapter" / "001.jpg").write_bytes(b"abc")
        def compare():
            return confirm.dedupe_dir_by_size_after_rename(str(original), str(new))
        page = new / "chapter" / "001.jpg"
        page.write_bytes(b"xyz")
        self.assertEqual(compare(), str(new))
        self.assertEqual(page.read_bytes(), b"xyz")
        page.write_bytes(b"abc")
        (new / ".notes").write_bytes(b"unique")
        self.assertEqual(compare(), str(new))
        (original / ".notes").write_bytes(b"unique")
        (new / "empty").mkdir()
        self.assertEqual(compare(), str(new))
        (original / "empty").mkdir()
        self.assertEqual(compare(), str(original))
        self.assertFalse(new.exists())
        self.assertTrue((original / ".notes").exists())

    def test_read_error_keeps_both_downloads(self):
        original, new = self.root / "video.mp4", self.root / "video_1.mp4"
        for path in (original, new):
            path.write_bytes(b"sample")
        with patch("builtins.open", side_effect=PermissionError("locked")):
            self.assertEqual(confirm.dedupe_by_size_after_rename(str(original), str(new)), str(new))
        self.assertEqual(original.read_bytes(), new.read_bytes())

    def test_numbered_siblings_always_keep_one_copy(self):
        canonical = self.root / "video.mp4"
        siblings = [self.root / "video_1.mp4", self.root / "video_2.mp4"]
        for path in siblings:
            path.write_bytes(b"same")
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(confirm.dedupe_by_size_after_rename, str(canonical), str(path))
                    for path in siblings]
            kept = [Path(job.result()) for job in jobs]
        self.assertEqual(kept[0], kept[1])
        self.assertEqual(kept[0].read_bytes(), b"same")

    def test_gallery_changed_during_comparison_is_kept(self):
        original, new = self.root / "gallery", self.root / "gallery_1"
        for path in (original, new):
            path.mkdir()
            (path / "001.jpg").write_bytes(b"same")
        compare = confirm._same_file_contents
        def late_arrival(left, right):
            matches = compare(left, right)
            (new / "002.jpg").write_bytes(b"new")
            return matches
        with patch.object(confirm, "_same_file_contents", side_effect=late_arrival):
            self.assertEqual(confirm.dedupe_dir_by_size_after_rename(str(original), str(new)), str(new))
        self.assertEqual((new / "002.jpg").read_bytes(), b"new")
        self.assertTrue((new / "001.jpg").is_file())

    def test_gallery_enumeration_error_keeps_all_files(self):
        original, new = self.root / "gallery", self.root / "gallery_1"
        for path in (original, new):
            (path / "chapter").mkdir(parents=True)
            (path / "chapter" / "001.jpg").write_bytes(b"same")
        with patch.object(confirm.os, "scandir", side_effect=PermissionError("locked")):
            self.assertEqual(confirm.dedupe_dir_by_size_after_rename(str(original), str(new)), str(new))
        self.assertTrue((new / "chapter" / "001.jpg").exists())
