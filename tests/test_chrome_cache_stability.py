"""Chrome cache regressions. All media and profiles are temporary fixtures."""
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from utils import chrome_cache as cc


class CacheRegression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_variable_segments_and_independent_audio(self):
        parts = {}
        for track, codec, quality, ends in (
                ("vid", "avc1", "640x360", [0, 3000, 5600, 6100]),
                ("aud", "mp4a", "128000", [0, 2000, 4000, 6100])):
            for a, b in zip(ends, ends[1:]):
                path = f"/amplify_video/55/{track}/{codec}/{a}/{b}/{quality}/a.m4s"
                parts[path] = SimpleNamespace(size=5, stamp=1)
        clip, = cc.segment_clips(parts, set())
        self.assertEqual((clip.status, clip.seconds, clip.size), ("", 6.1, 30))
        self.assertEqual(len(clip.audio), 4)

    def test_gap_with_short_tail_is_not_complete(self):
        part = SimpleNamespace(stamp=1)
        track, _ = cc._align_track([(0, 2000, part), (3000, 3300, part)], 3.3, 3000)
        self.assertEqual(track, [None, part, None, part])

    def test_bad_audio_quality_is_ignored(self):
        parts = {"/a/1/vid/hvc1/0/3000/320x240/a.m4s": SimpleNamespace(size=1, stamp=1),
                 "/a/1/aud/mp4a/0/3000/x/b.m4s": SimpleNamespace(size=1, stamp=1)}
        clip, = cc.segment_clips(parts, set())
        self.assertEqual(cc._video_format(clip), "hevc")
        self.assertTrue(clip.status)

    def test_replaced_entry_during_read(self):
        entry = self.root / "data_1"
        entry.write_bytes(bytes(128))
        part = cc.Part(self.root, 0, bytes(128), 0x80000001, 5, 1)
        def mutate(*args):
            entry.write_bytes(bytes(24) + b"x" + bytes(103))
            return b"wrong"
        with patch.object(cc, "read", side_effect=mutate), self.assertRaises(ValueError):
            part.payload()

    def test_aac_short_final_segment(self):
        path = self.root / "audio.aac"
        with patch.object(cc, "fragment_samples", side_effect=lambda x: [b"a"] * x):
            cc._write_adts(path, [SimpleNamespace(payload=lambda n=n: n) for n in (140, 25)], 3.52)
        self.assertEqual(cc._AAC_RATES[(path.read_bytes()[2] >> 2) & 15], 48000)

    def test_truncated_sample_table(self):
        def box(name, data):
            return struct.pack(">I", len(data)+8) + name + data
        data = (box(b"tfhd", struct.pack(">III", 16, 1, 4)) +
                box(b"trun", struct.pack(">II", 256, 1)) + box(b"mdat", b"1234"))
        with self.assertRaises(ValueError):
            cc.fragment_samples(data)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_real_mp4_cache_export_and_rescan(self):
        path = self.root / "f_000001"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=25:d=1", "-f", "lavfi", "-i",
                        "anullsrc=r=48000:cl=stereo:d=1", "-c:v", "libx264", "-c:a", "aac",
                        "-f", "mp4", str(path)], check=True, timeout=20)
        key = b"https://video.twimg.com/new/path/future_codec/stream?tag=3"
        header = f"Content-Length: {path.stat().st_size}".encode()
        (self.root / "f_000002").write_bytes(header)
        raw = bytearray(8192 + 256)
        struct.pack_into("<iqI", raw, 8192+20, 0, 13300000000000000, len(key))
        struct.pack_into("<II", raw, 8192+40, len(header), path.stat().st_size)
        struct.pack_into("<II", raw, 8192+56, 0x80000002, 0x80000001)
        raw[8192+96:8192+96+len(key)] = key
        (self.root / "data_1").write_bytes(raw)
        metadata = {}
        with patch.object(cc, "probe_file", wraps=cc.probe_file) as probe:
            clip, = cc.scan(self.root, metadata=metadata)
            self.assertEqual(clip.source, "X")
            self.assertEqual(clip.resolution, "320x180")
            self.assertFalse(clip.image)
            self.assertTrue(cc.thumbnail(clip))
            cc.scan(self.root, metadata=metadata)
            self.assertEqual(probe.call_count, 1)
            os.utime(path, (1700000000, 1700000000))
            cc.scan(self.root, metadata=metadata)
            self.assertEqual(probe.call_count, 2)
        result = cc.export_clip(clip, self.root)
        self.assertEqual(result.read_bytes(), path.read_bytes())
        self.assertNotEqual(result, cc.export_clip(clip, self.root))


    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_fragment_mux_and_preview(self):
        tracks = []
        for name, source, codec in (
                ("video", "testsrc2=s=320x180:r=25:d=2", "libx264"),
                ("audio", "anullsrc=r=48000:cl=stereo:d=2", "aac")):
            file = self.root / (name + ".mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source,
                            "-c", codec, "-movflags", "+empty_moov+default_base_moof",
                            "-frag_duration", "1000000", str(file)], check=True, timeout=20)
            data = file.read_bytes()
            offsets = [0] + [pos for kind, pos, _, _ in cc._boxes(data, 0, len(data))
                             if kind == b"moof"] + [len(data)]
            self.assertGreaterEqual(len(offsets), 4)
            tracks.append([SimpleNamespace(payload=lambda data=data[a:b]: data)
                           for a, b in zip(offsets, offsets[1:])])
        clip = cc.Clip("44", "320x180", 2, *tracks, "", 1, 1)
        self.assertTrue(cc.thumbnail(clip))
        movie = cc.export_clip(clip, self.root)
        self.assertTrue(movie.is_file())
        clip.audio[0] = None
        movie = cc.export_clip(clip, self.root)
        result = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                          "stream=codec_type,duration", "-of", "json", str(movie)],
                                         timeout=20)
        streams = json.loads(result)["streams"]
        self.assertEqual([s["codec_type"] for s in streams], ["video", "audio"])
        for stream in streams:
            self.assertAlmostEqual(float(stream["duration"]), 2, delta=0.15)


class PanelRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from pages.chrome_cache_panel import ChromeCachePanel
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "data_1").write_bytes(b"cache")
        p = self.panel = ChromeCachePanel(None)
        self.addCleanup(p.deleteLater)
        p.profile.blockSignals(True)
        p.profile.addItem("Default", self.root)
        p.profile.addItem("Profile 1", self.root / "other")
        p.profile.blockSignals(False)
        p._start_thumbs = lambda *args, **kwargs: None

    def test_moved_export_restores_save_button(self):
        p = self.panel
        clip = cc.Clip("1", "320x240", 1, [], [], "", 1700000000, 1)
        saved = self.root / "saved.mp4"
        saved.touch()
        p.saved_paths[p.clip_key(clip)] = saved
        p._apply_clips([clip])
        self.assertEqual(p.table.item(0, 5).text(), "已保存")
        saved.unlink()
        p._apply_clips([clip])
        self.assertIsNotNone(p.table.cellWidget(0, 5))
        self.assertEqual(p.table.item(0, 5).text(), "")

    def test_same_size_replacement_invalidates_preview_and_thumbnail(self):
        p = self.panel
        def make(addr):
            part = cc.Part(self.root, 8192, bytes(96), addr, 1, 1700000000)
            return cc.Clip("1", "320x240", 1, [None, part], [], "", part.stamp, 1)
        old, new = make(0x80000001), make(0x80000002)
        p._apply_clips([old])
        with patch.object(p, "_start_thumbs") as thumbs:
            p._apply_clips([new])
            thumbs.assert_called_once_with([new])
        self.assertNotEqual(p.clip_key(old), p.clip_key(new))
        self.assertNotEqual(p._thumb_key(old), p._thumb_key(new))

    def test_recovered_image_updates_unchanged_row(self):
        p = self.panel
        clip = cc.Clip("1", "320x240", 1, [], [], "", 1700000000, 1, extension=".mp4")
        p._apply_clips([clip])
        clip.image = b"recovered"
        with patch.object(p, "_start_thumbs") as thumbs:
            p._apply_clips([clip])
            thumbs.assert_called_once_with([clip], missing_only=True)

    def test_stale_profile_results(self):
        p = self.panel
        clip = cc.Clip("1", "320x240", 1, [], [], "", 1700000000, 1)
        p._apply_clips([clip])
        p._mode = "scan"
        with patch.object(p, "_fill_profiles"):
            p.profile.setCurrentIndex(1)
            p._on_update(p._gen, ("clips", self.root, ("old",), [clip]))
            self.assertEqual(p.table.rowCount(), 0)
            self.assertIsNone(p._watch.token)
            with patch.object(p, "_scan_current") as scan:
                p._on_done(p._gen, "scan", None)
                scan.assert_called_once()

    def test_failed_scan_retries_without_file_change(self):
        p = self.panel
        token = p._cache_token(self.root)
        p._watch.ack(token)
        with patch("pages.chrome_cache_panel.time.monotonic", return_value=100) as clock, patch.object(p, "reload") as reload:
            p._on_done(p._gen, "scan", PermissionError())
            p._poll_cache()
            reload.assert_not_called()
            clock.return_value = 103
            p._poll_cache()
            reload.assert_called_once_with(auto=True)
