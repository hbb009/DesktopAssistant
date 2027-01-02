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
        clips = scan(self.root)
        self.assertEqual(len(clips), 2)
        self.assertEqual(delete_clip(self.root, self.clip, variants=clips), 60048)
        self.assertTrue(all(not path.exists() for path in self.media))
        self.assertFalse(scan(self.root))

    def test_delete_keeps_other_video_and_removes_duplicate_segments(self):
        raw = bytearray((self.root / "data_1").read_bytes())
        duplicate = self.root / f"f_{len(raw)//256:06x}"
        _entry(raw, self.root, "/ext_tw_video/123/pu/vid/avc1/320x568/s.m4s", b"0000moof")
        _entry(raw, self.root, "/amplify_video/456/vid/avc1/0/3000/320x568/a.m4s", b"0000styp")
        (self.root / "data_1").write_bytes(raw)
        delete_clip(self.root, self.clip)
        self.assertFalse(duplicate.exists())
        self.assertEqual([c.media_id for c in scan(self.root)], ["456"])

    def test_changed_lower_quality_aborts_before_deleting(self):
        clips = scan(self.root)
        lower = next(c for c in clips if c.resolution == "320x568")
        with (self.root / "data_1").open("r+b") as f:
            f.seek(lower.video[1].offset + 24)
            f.write(bytes(8))
        with self.assertRaises(ValueError):
            delete_clip(self.root, self.clip, variants=clips)
        self.assertTrue(all(p.exists() for p in self.media))

    def test_delete_button_clears_all_qualities_after_confirmation(self):
        from unittest.mock import patch
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication, QMessageBox, QPushButton
        from pages.chrome_cache_panel import ChromeCachePanel

        type(self).app = QApplication.instance() or QApplication([])
        panel = ChromeCachePanel(None)
        self.addCleanup(panel.deleteLater)
        panel.profile.blockSignals(True)
        panel.profile.addItem("Default", self.root)
        panel.profile.blockSignals(False)
        panel._start_thumbs = lambda clips: None
        panel._apply_clips(scan(self.root))
        self.assertEqual(panel.table.rowCount(), 1)
        button = panel.table.cellWidget(0, 6).findChild(QPushButton, "RemoveClip")
        play = panel.table.cellWidget(0, 6).findChild(QPushButton, "PlayClip")
        self.assertEqual(button.text(), "")
        self.assertFalse(button.icon().isNull())
        self.assertEqual((button.width(), button.height()), (28, 28))
        self.assertEqual(button.height(), play.height())
        with patch.object(QMessageBox, "question", side_effect=[QMessageBox.No, QMessageBox.Yes]) as ask, patch.object(
                QMessageBox, "information") as done, patch.object(QMessageBox, "warning") as fail, patch.object(
                panel, "_fill_profiles"):
            button.click()
            for quality in ("720x1280", "320x568"):
                self.assertIn(quality, ask.call_args.args[2])
            self.assertTrue(all(p.exists() for p in self.media))
            button.click()
            for _ in range(200):
                QTest.qWait(10)
                if panel._mode is None:
                    break
            fail.assert_not_called()
            done.assert_called_once()
        self.assertEqual(panel.table.rowCount(), 0)
        self.assertFalse(scan(self.root))
        self.assertTrue(all(not p.exists() for p in self.media))

    def test_non_video_reference_blocks_delete(self):
        raw = bytearray((self.root / "data_1").read_bytes())
        entry = bytearray(256)
        key = b"https://example.org/other.bin"
        struct.pack_into("<iqI", entry, 20, 0, 13300000000000000, len(key))
        struct.pack_into("<I", entry, 44, self.clip.video[1].size)
        struct.pack_into("<I", entry, 60, self.clip.video[1].addr)
        entry[96:96+len(key)] = key
        (self.root / "data_1").write_bytes(raw + entry)
        with self.assertRaises(ValueError):
            delete_clip(self.root, self.clip)
        self.assertTrue(all(p.exists() for p in self.media))

    def test_shared_video_segment_blocks_delete_before_any_removal(self):
        raw = bytearray((self.root / "data_1").read_bytes())
        offset = len(raw)
        _entry(raw, self.root, "/amplify_video/456/vid/avc1/0/3000/720x1280/a.m4s",
               self.media[0].read_bytes())
        struct.pack_into("<I", raw, offset + 60, self.clip.video[1].addr)
        (self.root / "data_1").write_bytes(raw)
        with self.assertRaises(ValueError):
            delete_clip(self.root, self.clip)
        self.assertTrue(all(p.exists() for p in self.media))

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


class CacheScanTests(unittest.TestCase):
    def test_stream_url_after_long_partition_prefix(self):
        from utils.chrome_cache import _stream_parts
        path = "/amplify_video/123/vid/avc1/0/1000/640x360/body.m4s"
        key = b"prefix " + b"a" * 180 + b" https://video.twimg.com" + path.encode()
        raw = bytearray(8192 + 512)
        struct.pack_into("<iqI", raw, 8192+20, 0, 13300000000000000, len(key))
        struct.pack_into("<I", raw, 8192+44, 32)
        struct.pack_into("<I", raw, 8192+60, 0xa0000000)
        raw[8192+96:8192+96+len(key)] = key
        self.assertEqual([name for name, _ in _stream_parts(Path("."), bytes(raw))], [path])

    def test_audio_coverage_before_bitrate(self):
        from utils.chrome_cache import _audio_rank
        self.assertGreater(_audio_rank([1, 1, 1, None], "128000"),
                           _audio_rank([1, 1, None, None], "32000"))
        self.assertGreater(_audio_rank([1, 1], "128000"), _audio_rank([1, 1], "64000"))

    def test_thumbnail_can_use_later_segment(self):
        from unittest.mock import patch
        from utils.chrome_cache import Clip, thumbnail
        clip = Clip("1", "1280x720", 6, [1, None, 3], [], "缺音轨", 1, 12)
        with patch("utils.chrome_cache.track_file") as track, patch(
                "utils.chrome_cache.make_image", return_value=b"image"):
            self.assertEqual(thumbnail(clip), b"image")
            self.assertEqual(track.call_args.args[1], [1, 3])

    def test_standalone_x_mp4_and_failed_thumbnail(self):
        from unittest.mock import patch
        from utils.chrome_cache import cached_files, scan_files
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = bytearray(8192)
            body = b"0000ftyp" + bytes(4088)
            _entry(raw, root, "/tweet_video/example.mp4", body)
            header = b"Content-Length: 4096"
            (root / "f_000100").write_bytes(header)
            struct.pack_into("<I", raw, 8192+40, len(header))
            struct.pack_into("<I", raw, 8192+56, 0x80000100)
            (root / "data_1").write_bytes(raw)
            self.assertEqual([c.source for c in cached_files(root, bytes(raw))], ["X"])
            with patch("utils.chrome_cache.probe_file", return_value=True):
                found = list(scan_files(root, bytes(raw)))
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].image, b"")

    def test_x_codec_range_mp4(self):
        from utils.chrome_cache import CHUNK, cached_files
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = bytearray(8192)
            url = b"https://video.twimg.com/amplify_video/123/vid/avc1/704x1280/demo.mp4?tag=1"
            total = CHUNK * 4 + 957767

            def entry(key, streams):
                offset = len(raw)
                raw.extend(bytes(256))
                struct.pack_into("<iqI", raw, offset+20, 0, 13300000000000000, len(key))
                raw[offset+96:offset+96+len(key)] = key
                for index, data in streams.items():
                    addr = offset//256 * 4 + index
                    (root / f"f_{addr:06x}").write_bytes(data)
                    struct.pack_into("<I", raw, offset+40+index*4, len(data))
                    struct.pack_into("<I", raw, offset+56+index*4, 0x80000000 + addr)

            entry(url, {0: f"Content-Range: bytes 0-{total-1}/{total}".encode()})
            for i in range(5):
                size = min(CHUNK, total - i * CHUNK)
                blocks, tail = divmod(size, 1024)
                info = bytearray(192)
                struct.pack_into("<ii", info, 16, blocks, tail)
                info[64:] = ((1 << blocks)-1).to_bytes(128, "little")
                entry(b"Range_" + url + f":abc:{i}".encode(),
                      {1: b"0000ftypisom" + bytes(size-12), 2: info})
            self.assertEqual(list(cached_files(root, bytes(raw[:-256]))), [])
            clips = list(cached_files(root, bytes(raw)))
            self.assertEqual([(c.source, c.size, len(c.video)) for c in clips], [("X", total, 5)])

    def test_x_codec_excludes_timed_init(self):
        from utils.chrome_cache import cached_files
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path, expected in (("hvc1/720x1280", 1), ("avc1/0/0/720x1280", 0)):
                raw = bytearray(8192)
                tag = b"mdat" if expected else b"moov"
                body = struct.pack(">I4s4sI4s", 12, b"ftyp", b"isom", 4084, tag) + bytes(4076)
                _entry(raw, root, "/ext_tw_video/123/pu/vid/" + path + "/clip.mp4", body)
                header = b"Content-Length: 4096"
                (root / "f_000100").write_bytes(header)
                struct.pack_into("<I", raw, 8192+40, len(header))
                struct.pack_into("<I", raw, 8192+56, 0x80000100)
                self.assertEqual(len(list(cached_files(root, bytes(raw)))), expected)

    def test_image_ftyp_is_not_listed(self):
        from utils.chrome_cache import cached_files

        def listed(brand):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                raw = bytearray(8192)
                body = b"0000ftyp" + brand + bytes(4084)
                _entry(raw, root, "/tweet_video/example.mp4", body)
                header = b"Content-Length: 4096"
                (root / "f_000100").write_bytes(header)
                struct.pack_into("<I", raw, 8192 + 40, len(header))
                struct.pack_into("<I", raw, 8192 + 56, 0x80000100)
                (root / "data_1").write_bytes(raw)
                return list(cached_files(root, bytes(raw)))

        self.assertEqual(listed(b"avif"), [])
        self.assertEqual(listed(b"mif1"), [])
        self.assertEqual(len(listed(b"isom")), 1)

    def test_complete_file_thumbnail_reads_the_body_later(self):
        from unittest.mock import Mock, patch
        from utils.chrome_cache import Clip, thumbnail
        clip = Clip("1", "1280x720", 6, [Mock()], [], "", 1, 12, "Web", ".mp4")
        with patch("utils.chrome_cache.write_file") as write, patch(
                "utils.chrome_cache.make_image", return_value=b"png") as image:
            self.assertEqual(thumbnail(clip), b"png")
        write.assert_called_once()
        self.assertEqual(image.call_args.args[0], write.call_args.args[0])
        clip.image = b"ready"
        with patch("utils.chrome_cache.write_file") as write:
            self.assertEqual(thumbnail(clip), b"ready")
            write.assert_not_called()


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


def _put(raw, root, key, payload):
    key = key.encode() if isinstance(key, str) else key
    entry = bytearray(256)
    num = len(raw) // 256
    struct.pack_into("<iqI", entry, 20, 0, 13300000000000000, len(key))
    struct.pack_into("<I", entry, 44, len(payload))
    struct.pack_into("<I", entry, 60, 0x80000000 + num)
    entry[96:96 + len(key)] = key
    raw.extend(entry)
    (root / f"f_{num:06x}").write_bytes(payload)
    return root / f"f_{num:06x}"


class DashTests(unittest.TestCase):
    def test_dash_60_seconds_export(self):
        import json
        import shutil
        import subprocess
        from utils.chrome_cache import export_clip, thumbnail
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "media"
            media.mkdir()
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=160x90:r=10:d=60",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=60",
                "-c:v", "libx264", "-g", "50", "-c:a", "aac", "-seg_duration", "5",
                "-f", "dash", "trailer.mpd"], cwd=media, check=True, timeout=30)
            raw = bytearray(8192)
            for file in media.iterdir():
                _put(raw, root, "1/0/_dk_https://store.steampowered.com https://cdn.example/" + file.name,
                     file.read_bytes())
            (root / "data_1").write_bytes(raw)
            clip, = scan(root)
            self.assertEqual(clip.status, "")
            self.assertEqual(clip.seconds, 60)
            self.assertTrue(thumbnail(clip))
            result = export_clip(clip, root)
            self.assertTrue(result.name.startswith("store.steampowered.com_"))
            report = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
                "-of", "json", str(result)], timeout=15))
            self.assertEqual({s["codec_type"] for s in report["streams"]}, {"video", "audio"})
            for stream in report["streams"]:
                self.assertAlmostEqual(float(stream["duration"]), 60, delta=0.15)

    def test_steam_style_manifest_lists_complete_quality(self):
        from utils.chrome_cache import dash_clips
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "Cache" / "Cache_Data"
        root.mkdir(parents=True)
        (root / "index").write_bytes(bytes.fromhex("c3ca03c100000300"))
        raw = bytearray(8192)
        mpd = """<?xml version="1.0"?>
<MPD mediaPresentationDuration="PT6.0S">
  <Period>
    <AdaptationSet contentType="video">
      <Representation id="0" mimeType="video/mp4" codecs="av01.0.05M.08" bandwidth="2600000" width="1280" height="720">
        <SegmentTemplate timescale="1000000" duration="3000000" startNumber="1"
          initialization="dash/init-stream$RepresentationID$.m4s"
          media="dash/chunk-stream$RepresentationID$-$Number%05d$.m4s"/>
      </Representation>
      <Representation id="1" mimeType="video/mp4" codecs="av01.0.01M.08" bandwidth="800000" width="640" height="360">
        <SegmentTemplate timescale="1000000" duration="3000000" startNumber="1"
          initialization="dash/init-stream$RepresentationID$.m4s"
          media="dash/chunk-stream$RepresentationID$-$Number%05d$.m4s"/>
      </Representation>
    </AdaptationSet>
    <AdaptationSet contentType="audio">
      <Representation id="3" mimeType="audio/mp4" codecs="mp4a.40.2" bandwidth="192000">
        <SegmentTemplate timescale="1000000" duration="3000000" startNumber="1"
          initialization="dash/init-stream$RepresentationID$.m4s"
          media="dash/chunk-stream$RepresentationID$-$Number%05d$.m4s"/>
      </Representation>
    </AdaptationSet>
    <AdaptationSet contentType="image">
      <Representation id="thumb" mimeType="image/avif" width="1280" height="720"/>
    </AdaptationSet>
  </Period>
</MPD>""".encode()

        def key(url):
            return f"1/0/_dk_https://store.example https://store.example {url}"

        base = "https://cdn.example/trailer"
        mpd_file = _put(raw, root, key(base + "/dash.mpd"), mpd)
        media = []
        for name, payload in (
            ("dash/init-stream0.m4s", b"0000ftyp"),
            ("dash/chunk-stream0-00001.m4s", b"0000styp" + bytes(30)),
            ("dash/chunk-stream0-00002.m4s", b"0000styp" + bytes(40)),
            ("dash/init-stream1.m4s", b"0000ftyp"),
            ("dash/chunk-stream1-00002.m4s", b"0000styp" + bytes(10)),
            ("dash/init-stream3.m4s", b"0000ftyp"),
            ("dash/chunk-stream3-00001.m4s", b"0000styp" + bytes(4)),
            ("dash/chunk-stream3-00002.m4s", b"0000styp" + bytes(4)),
        ):
            media.append(_put(raw, root, key(base + "/" + name), payload))
        (root / "data_1").write_bytes(raw)
        clips = dash_clips(root, bytes(raw))
        by_res = {clip.resolution: clip for clip in clips}
        self.assertEqual(set(by_res), {"1280x720", "640x360"})
        hd, low = by_res["1280x720"], by_res["640x360"]
        self.assertEqual(hd.source, "store.example")
        self.assertEqual(hd.seconds, 6)
        self.assertEqual(hd.status, "")
        self.assertEqual(hd.media_id, low.media_id)
        self.assertEqual(len(hd.video), 3)
        self.assertTrue(all(hd.video) and all(hd.audio))
        self.assertEqual(low.status, "缺 1 片")
        if os.name == "nt":
            expected = sum(path.stat().st_size for path in media)
            removed = delete_clip(root, hd, variants=tuple(clips))
            self.assertEqual(removed, expected)
            self.assertFalse(any(path.exists() for path in media))
            self.assertTrue(mpd_file.exists())
            self.assertFalse(dash_clips(root, (root / "data_1").read_bytes()))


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

    def test_only_highest_resolution_even_when_incomplete(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QPushButton, QMessageBox
        self.use_profile()
        p = self.panel
        p._start_thumbs = lambda *args, **kwargs: None
        hd = self.clip(resolution="1280x720", size=1048576)
        low = self.clip(resolution="640x360", size=3*1048576)
        partial = self.clip(resolution="1920x1080", status="缺 1 片")
        other = self.clip(source="Web")
        p._apply_clips([low, hd, partial, other])
        self.assertEqual(p.table.rowCount(), 2)
        self.assertIs(p.clips[0], partial)
        self.assertIsNone(p.table.cellWidget(0, 3))
        self.assertEqual(p.table.item(0, 3).text(), "1920 × 1080")
        self.assertIsNone(p.table.cellWidget(0, 5))
        self.assertEqual(p.table.item(0, 5).text(), "缺 1 片")
        refreshed = self.clip(resolution="1920x1080", size=4*1048576)
        p._apply_clips([hd, refreshed, low, other])
        self.assertIs(p.clips[0], refreshed)
        self.assertEqual(p.table.item(0, 4).text(), "4.00 MB")
        with patch.object(p, "start", side_effect=lambda fn: fn(None)), patch.object(
                p, "save_folder", return_value=str(self.root)), patch(
                "pages.chrome_cache_panel.export_clip") as export:
            p.table.cellWidget(0, 5).findChild(QPushButton, "SaveClip").click()
            export.assert_called_once_with(refreshed, str(self.root))
            p.preview_row(0, 0)
            export.assert_called_with(refreshed, p.temp.path())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), patch.object(
                p, "start", side_effect=lambda fn: fn(None)), patch(
                "pages.chrome_cache_panel.delete_clip") as delete:
            p.table.cellWidget(0, 6).findChild(QPushButton, "RemoveClip").click()
            delete.assert_called_once_with(self.root, refreshed, variants=(hd, refreshed, low))
        p._apply_clips([hd, other])
        self.assertIsNone(p.table.cellWidget(0, 3))
        self.assertIs(p.clips[0], hd)

    def test_incomplete_quality_keeps_highest_until_complete(self):
        p = self.panel
        p._start_thumbs = lambda *args, **kwargs: None
        from utils.chrome_cache import Part
        part = Part(Path("."), 8192, bytes(96), 0x80000001, 1, 1700000000)
        hd = self.clip(status="缺 1 片", video=[None, part, None], audio=[None, part, part])
        low = self.clip(status="缺 2 片", resolution="320x180",
                        video=[None] + [part]*8 + [None]*2, audio=[None] + [part]*10)
        p._apply_clips([hd, low])
        self.assertEqual(p.clips, [hd])
        hd.status = ""
        p._apply_clips([hd, low])
        self.assertEqual(p.clips, [hd])
        self.assertIsNotNone(p.table.cellWidget(0, 5))

    def test_play_button_tracks_highest_quality_and_busy_state(self):
        from PyQt5.QtWidgets import QPushButton
        from unittest.mock import patch
        p = self.panel
        p._start_thumbs = lambda *args, **kwargs: None
        low = self.clip(resolution="320x320")
        incomplete = self.clip(status="缺 3 片")
        p._apply_clips([low, incomplete])
        play = p.table.cellWidget(0, 6).findChild(QPushButton, "PlayClip")
        with patch.object(p, "extract") as extract:
            p.buttons()
            self.assertFalse(play.isEnabled())
            play.click()
            extract.assert_not_called()
            p._apply_clips([low, self.clip()])
            self.assertTrue(play.isEnabled())
            p._mode = "export"
            p.buttons()
            self.assertFalse(play.isEnabled())
            p._mode = None
            p.buttons()
            self.assertTrue(play.isEnabled())
            play.click()
            extract.assert_called_once_with(0, preview=True)
            p._apply_clips([incomplete, low])
            self.assertFalse(play.isEnabled())

    def test_latest_time_tracks_lower_quality_without_replacing_hd(self):
        from datetime import datetime
        p = self.panel
        p._start_thumbs = lambda *args, **kwargs: None
        hd = self.clip(stamp=1700000000, status="缺 3 片")
        low = self.clip(resolution="320x320", stamp=1700000010)
        for stamp in (1700000010, 1700000020):
            low.stamp = stamp
            p._apply_clips([low, hd])
            self.assertIs(p.clips[0], hd)
            self.assertIn(datetime.fromtimestamp(stamp).strftime("%H:%M:%S"), p.table.item(0, 1).text())
            self.assertEqual(p.table.item(0, 5).text(), hd.status)

    def test_recheck_unchanged_token(self):
        from unittest.mock import patch
        self.use_profile()
        p = self.panel
        p._watch.ack(p._cache_token(self.root))
        p._recheck_at = 100
        with patch("pages.chrome_cache_panel.time.monotonic", return_value=99) as clock, patch.object(p, "reload") as reload:
            p._poll_cache()
            reload.assert_not_called()
            clock.return_value = 101
            p._poll_cache()
            reload.assert_called_once_with(auto=True)

    def test_external_cache_creation_changes_token(self):
        before = self.panel._cache_token(self.root)
        (self.root / "f_000001").write_bytes(b"new")
        os.utime(self.root, (1700000123, 1700000123))
        self.assertNotEqual(before, self.panel._cache_token(self.root))

    def test_thumbnail_retries_when_segments_arrive(self):
        from unittest.mock import Mock
        p = self.panel
        p._start_thumbs = Mock()
        p._apply_clips([self.clip(status="缺 2 片")])
        newer = self.clip(status="缺 1 片", size=3000000)
        p._apply_clips([newer])
        p._start_thumbs.assert_called_with([newer], missing_only=True)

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

    def test_work_starts_during_scan(self):
        from unittest.mock import patch
        panel = self.panel
        panel._mode = "scan"
        panel._scan_timer.start()
        with patch.object(panel, "_run") as run:
            panel.start(lambda send: None)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[1], "work")
        self.assertFalse(panel._scan_timer.isActive())
        self.assertIsNone(panel._pending)
        panel._mode = "work"
        with patch.object(panel, "_run") as run:
            panel.start(lambda send: None)
            panel._occupy(lambda send: None, "scan")
            run.assert_not_called()
        self.assertEqual(panel._pending[1], "work")

    def test_save_does_not_scroll_or_resize_table(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QPushButton
        from unittest.mock import patch

        p = self.panel
        p._start_thumbs = lambda *args, **kwargs: None
        p.resize(660, 400)
        p.show()
        p._apply_clips([self.clip(media_id=str(i)) for i in range(45)])
        QTest.qWait(30)
        table = p.table
        table.setCurrentCell(2, 1)
        table.setFocus()
        bar = table.verticalScrollBar()
        bar.setValue(24)
        QTest.qWait(30)
        geometry = table.geometry()
        changes = []
        bar.valueChanged.connect(changes.append)
        dest = self.root / ("long_folder_" * 6 + "saved") / "video_1920x1080.mp4"
        dest.parent.mkdir()
        dest.write_bytes(b"video")
        button = table.cellWidget(26, 5).findChild(QPushButton, "SaveClip")
        with patch.object(p, "save_folder", return_value=str(self.root)), patch(
                "pages.chrome_cache_panel.QThreadPool.globalInstance") as pool:
            QTest.mouseClick(button, Qt.LeftButton)
            QTest.qWait(30)
            pool.return_value.start.assert_called_once()
            self.assertTrue(p.busy)
            self.assertEqual(table.geometry(), geometry)
            self.assertEqual(changes, [])
            self.assertEqual(table.currentRow(), 2)
            # 导出期间用户主动滚动，完成后也不能被拉回原位置。
            bar.setValue(31)
            changes.clear()
            p._on_done(p._gen, "work", dest)
            QTest.qWait(30)
        self.assertEqual(changes, [])
        self.assertEqual(bar.value(), 31)
        self.assertEqual(table.geometry(), geometry)
        self.assertEqual(table.item(26, 5).text(), "已保存")
        self.assertIn(str(dest), p.note.toolTip())
        self.assertEqual(table.currentRow(), 2)

    def test_save_note_shows_the_path(self):
        panel = self.panel
        panel._start_thumbs = lambda *args, **kwargs: None
        clip = self.clip(source="steampowered.com")
        panel._apply_clips([clip])
        dest = self.root / "steampowered.com_1_1920x1080.mp4"
        dest.write_bytes(b"mp4")
        panel.exporting = (0, False)
        panel._mode = "work"
        panel._gen = 1
        panel._on_done(1, "work", dest)
        self.assertEqual(panel.table.item(0, 5).text(), "已保存")
        self.assertIn(str(dest), panel.note.text())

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
