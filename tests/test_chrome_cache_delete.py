import os
import struct
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from utils.chrome_cache import (
    scan, delete_clip, shared, stream_clips, fragment_samples, annexb_sample, CacheWatch)


@unittest.skipUnless(os.name == "nt", "Windows exclusive handles")
class CacheDeleteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name) / "Cache" / "Cache_Data"
        root.mkdir(parents=True)
        (root / "index").write_bytes(bytes.fromhex("c3ca03c100000300"))
        raw = bytearray(8192)
        self.media = []
        for i, (codec, quality) in enumerate([
                ("avc1", "720x1280"), ("avc1", "320x568"), ("mp4a", "128000")]):
            prefix = "/ext_tw_video/123/pu/"
            stem = prefix + ("aud" if i == 2 else "vid") + "/" + codec + "/" + quality
            playlist = (f'#EXTM3U\n#EXT-X-MAP:URI="{stem}/i.mp4"\n'
                        f'#EXTINF:3,\n{stem}/s.m4s\n#EXT-X-ENDLIST').encode()
            for path, data in [(prefix + "pl/" + codec + "/" + quality + "/p.m3u8", playlist),
                               (stem + "/i.mp4", b"0000ftyp"), (stem + "/s.m4s", b"0000moof" + bytes(20000))]:
                key = ("https://video.twimg.com" + path).encode()
                entry = bytearray(256)
                num = len(raw) // 256
                struct.pack_into("<iqI", entry, 20, 0, 13300000000000000, len(key))
                struct.pack_into("<I", entry, 44, len(data))
                struct.pack_into("<I", entry, 60, 0x80000000 + num)
                entry[96:96+len(key)] = key
                raw.extend(entry)
                f = root / f"f_{num:06x}"
                f.write_bytes(data)
                if path.endswith(".m4s"):
                    self.media.append(f)
        (root / "data_1").write_bytes(raw)
        self.clip = next(c for c in scan(root) if c.resolution == "720x1280")

    def test_delete_and_rescan(self):
        a, b, audio = self.media
        self.assertEqual(delete_clip(self.root, self.clip), 20016)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists() and audio.exists())
        remaining = scan(self.root)
        self.assertEqual([c.resolution for c in remaining], ["320x568"])
        self.assertFalse(remaining[0].status)
        self.assertEqual(delete_clip(self.root, remaining[0]), 40032)
        self.assertFalse(b.exists() or audio.exists())
        self.assertFalse(scan(self.root))

    def test_busy(self):
        for name in ("index", "data_1"):
            with shared(self.root / name):
                with self.assertRaises(RuntimeError):
                    delete_clip(self.root, self.clip)
            self.assertTrue(all(p.exists() for p in self.media))

    def test_reused_entry(self):
        with (self.root / "data_1").open("r+b") as f:
            f.seek(self.clip.video[1].offset + 24)
            f.write(bytes(8))
        with self.assertRaises(ValueError):
            delete_clip(self.root, self.clip)
        self.assertTrue(all(p.exists() for p in self.media))


def _entry(raw, root, path, payload):
    key = ("https://video.twimg.com" + path).encode()
    entry = bytearray(256)
    num = len(raw) // 256
    struct.pack_into("<iqI", entry, 20, 0, 13300000000000000, len(key))
    struct.pack_into("<I", entry, 44, len(payload))
    struct.pack_into("<I", entry, 60, 0x80000000 + num)
    entry[96:96 + len(key)] = key
    raw.extend(entry)
    (root / f"f_{num:06x}").write_bytes(payload)


class TimedSegmentTests(unittest.TestCase):
    def test_segments_without_playlist(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "Cache" / "Cache_Data"
        root.mkdir(parents=True)
        raw = bytearray(8192)
        base = "/amplify_video/999"
        files = [
            (f"{base}/vid/avc1/0/0/1920x1080/i.mp4", b"0000ftyp"),
            (f"{base}/vid/avc1/0/3000/1920x1080/a.m4s", b"0000styp" + bytes(8)),
            (f"{base}/vid/avc1/3000/6000/1920x1080/b.m4s", b"0000styp" + bytes(8)),
            (f"{base}/aud/mp4a/0/0/128000/i.mp4", b"0000ftyp"),
            (f"{base}/aud/mp4a/0/3000/128000/a.m4s", b"0000styp"),
            (f"{base}/aud/mp4a/3000/6000/128000/b.m4s", b"0000styp"),
        ]
        for path, payload in files:
            _entry(raw, root, path, payload)
        clips = stream_clips(root, bytes(raw))
        self.assertEqual(len(clips), 1)
        clip = clips[0]
        self.assertEqual(clip.media_id, "999")
        self.assertEqual(clip.resolution, "1920x1080")
        self.assertEqual(clip.seconds, 6)
        self.assertEqual(clip.status, "")
        self.assertEqual(len(clip.video), 3)
        self.assertEqual(len(clip.audio), 3)
        self.assertTrue(all(clip.video) and all(clip.audio))

    def test_gap_still_lists_the_video(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "Cache" / "Cache_Data"
        root.mkdir(parents=True)
        raw = bytearray(8192)
        base = "/amplify_video/999/vid/avc1"
        for path in (f"{base}/3000/6000/1280x720/a.m4s", f"{base}/9000/12000/1280x720/c.m4s"):
            _entry(raw, root, path, b"0000styp")
        clips = stream_clips(root, bytes(raw))
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0].resolution, "1280x720")
        self.assertIn("缺", clips[0].status)
        self.assertEqual(clips[0].seconds, 12)

    def test_complete_media_does_not_need_init(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "Cache" / "Cache_Data"
        root.mkdir(parents=True)
        raw = bytearray(8192)
        base = "/amplify_video/999"
        files = [
            (f"{base}/vid/avc1/0/3000/1920x1080/a.m4s", b"0000styp"),
            (f"{base}/vid/avc1/3000/6000/1920x1080/b.m4s", b"0000styp"),
            (f"{base}/aud/mp4a/0/3000/128000/a.m4s", b"0000styp"),
            (f"{base}/aud/mp4a/3000/6000/128000/b.m4s", b"0000styp"),
        ]
        for path, payload in files:
            _entry(raw, root, path, payload)
        clip = stream_clips(root, bytes(raw))[0]
        self.assertIsNone(clip.video[0])
        self.assertIsNone(clip.audio[0])
        self.assertEqual(clip.status, "")
        self.assertTrue(all(clip.video[1:]) and all(clip.audio[1:]))


class CacheWatchTests(unittest.TestCase):
    def test_quiet_and_cap(self):
        watch = CacheWatch(quiet=1.2, cap=4)
        self.assertFalse(watch.due(("a", 1), 0))
        self.assertFalse(watch.due(("b", 2), 0.5))
        self.assertFalse(watch.due(("c", 3), 3.9))
        self.assertTrue(watch.due(("d", 4), 4))
        watch.ack(("d", 4))
        self.assertFalse(watch.due(("d", 4), 9))
        self.assertFalse(watch.due(("e", 5), 10))
        self.assertTrue(watch.due(("e", 5), 12))


class FragmentSampleTests(unittest.TestCase):
    def test_length_prefixed_sample_becomes_annexb(self):
        sample = (4).to_bytes(4, "big") + b"\x67abc"

        def box(name, body):
            return (len(body) + 8).to_bytes(4, "big") + name + body

        tfhd = struct.pack(">IIII", 0x18, 1, 1000, len(sample))
        trun = struct.pack(">III", 1, 1, 0)
        traf = box(b"traf", box(b"tfhd", tfhd) + box(b"trun", trun))
        data = box(b"moof", box(b"mfhd", struct.pack(">II", 0, 1)) + traf) + box(b"mdat", sample)
        self.assertEqual(fragment_samples(data), [sample])
        self.assertEqual(annexb_sample(sample), b"\x00\x00\x00\x01\x67abc")


class PanelWatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from types import SimpleNamespace
        from PyQt5.QtWidgets import QFrame
        from pages.chrome_cache_panel import ChromeCachePanel
        from utils.chrome_cache import Clip

        self.Clip = Clip
        self.QFrame = QFrame
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "data_1").write_bytes(b"cache")
        self.panel = ChromeCachePanel(SimpleNamespace())
        self.addCleanup(self.panel.deleteLater)
        self.panel.showEvent = lambda event: self.QFrame.showEvent(self.panel, event)
        self.panel._poll.stop()

    def use_profile(self):
        self.panel.profile.blockSignals(True)
        self.panel.profile.addItem("Default", self.root)
        self.panel.profile.blockSignals(False)

    def tearDown(self):
        from PyQt5.QtCore import QThreadPool
        self.panel._poll.stop()
        QThreadPool.globalInstance().waitForDone(3000)

    def clip(self, **kwargs):
        fields = dict(media_id="1", resolution="1920x1080", seconds=3, video=[], audio=[],
                      status="", stamp=1_700_000_000, size=2 * 1048576, source="X")
        fields.update(kwargs)
        return self.Clip(**fields)

    def test_size_change_keeps_the_row_and_delete(self):
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QMessageBox, QPushButton
        from unittest.mock import patch

        self.panel.resize(900, 160)
        self.panel.show()
        clips = [self.clip(media_id=str(i)) for i in range(12)]
        self.panel._apply_clips(clips)
        QTest.qWait(20)
        bar = self.panel.table.verticalScrollBar()
        bar.setValue(bar.maximum())
        kept = bar.value()
        self.assertGreater(kept, 0)
        button = self.panel.table.cellWidget(0, 6).findChild(QPushButton, "RemoveClip")
        grown = [self.clip(media_id=str(i), size=3 * 1048576) for i in range(12)]
        self.panel._apply_clips(grown)
        self.assertEqual(self.panel.table.rowCount(), 12)
        self.assertEqual(self.panel.table.item(0, 4).text(), "3.00 MB")
        self.assertIs(self.panel.table.cellWidget(0, 6).findChild(QPushButton, "RemoveClip"), button)
        self.assertEqual(bar.value(), kept)
        self.use_profile()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question:
            button.clicked.emit(False)
            same = [self.clip(media_id=str(i), size=3 * 1048576) for i in range(12)]
            self.panel._apply_clips(same)
            button.clicked.emit(False)
        self.assertEqual(question.call_count, 2)
        self.assertIs(self.panel.clips[0], same[0])

    def test_auto_scan_does_not_blank_or_spin(self):
        from PyQt5.QtTest import QTest
        from unittest.mock import patch

        self.use_profile()
        self.panel._apply_clips([self.clip()])
        bigger = self.clip(size=4 * 1048576)
        with patch("pages.chrome_cache_panel.scan", return_value=[bigger]), \
                patch("pages.chrome_cache_panel.thumbnail", return_value=b""):
            self.panel.reload(auto=True)
            self.assertFalse(self.panel._scan_timer.isActive())
            self.assertEqual(self.panel.table.item(0, 4).text(), "2.00 MB")
            for _ in range(50):
                QTest.qWait(20)
                if self.panel._mode is None and self.panel.table.item(0, 4).text() == "4.00 MB":
                    break
        self.assertEqual(self.panel.table.rowCount(), 1)
        self.assertEqual(self.panel.table.item(0, 4).text(), "4.00 MB")
        self.assertFalse(self.panel._scan_timer.isActive())

    def test_poll_reloads_only_after_the_cache_changes(self):
        self.use_profile()
        token = self.panel._cache_token(self.root)
        self.panel._watch.ack(token)
        calls = []
        self.panel.reload = lambda auto=False: calls.append(auto)
        self.panel._poll_cache()
        self.assertEqual(calls, [])
        (self.root / "data_1").write_bytes(b"changed")
        self.panel._watch.due = lambda token, now: True
        self.panel._mode = "scan"
        self.panel._poll_cache()
        self.assertEqual(calls, [])
        self.panel._mode = None
        self.panel._poll_cache()
        self.assertEqual(calls, [True])

    def test_showing_the_page_scans_only_when_needed(self):
        from PyQt5.QtGui import QShowEvent

        from pages.chrome_cache_panel import ChromeCachePanel
        calls = []
        self.panel.reload = lambda auto=False: calls.append(auto)
        self.panel.showEvent = ChromeCachePanel.showEvent.__get__(self.panel, ChromeCachePanel)
        event = QShowEvent()
        self.panel.showEvent(event)
        self.assertEqual(calls, [False])
        self.use_profile()
        self.panel._watch.ack(self.panel._cache_token(self.root))
        self.panel.showEvent(event)
        self.assertEqual(calls, [False])
        (self.root / "data_1").write_bytes(b"newer")
        self.panel.showEvent(event)
        self.assertEqual(calls, [False, True])
        self.panel._poll.stop()
