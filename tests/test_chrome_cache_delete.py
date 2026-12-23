import os
import struct
import tempfile
import unittest
from pathlib import Path
from utils.chrome_cache import scan, delete_clip, shared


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
