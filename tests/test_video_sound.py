"""Small real FFmpeg fixtures. No user media or settings are read."""
import os
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from PyQt5.QtTest import QTest
from array import array
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QMimeData, QPoint, QUrl, Qt
from PyQt5.QtGui import QDragEnterEvent, QDropEvent
from PyQt5.QtWidgets import QApplication, QRadioButton
from pages.page_video_proc import PageVideoProc
from utils.video_audio_extract import ffmpeg_bin, ffprobe_bin, ExtractCancelled, ExtractError, _hidden_proc_kwargs
from utils.video_audio_replace import duration, replace_sound


def ff(*args):
    return subprocess.check_output([ffmpeg_bin(), "-nostdin", "-v", "error", *map(str, args)],
                                   **_hidden_proc_kwargs())


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "FFmpeg tools required")
class SoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.video = cls.base / "原 片.mp4"
        cls.sound = cls.base / "新.wav"
        cls.silent = cls.base / "无声.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=s=128x96:r=25:d=2",
           "-f", "lavfi", "-i", "sine=f=220:d=2", "-c:v", "libx264", "-c:a", "aac", cls.video)
        ff("-f", "lavfi", "-i", "sine=f=660:d=0.72", cls.sound)
        ff("-i", cls.video, "-an", "-c:v", "copy", "-t", "1", cls.silent)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def samples(self, video):
        data = ff("-i", video, "-map", "0:a:0", "-ac", 1, "-ar", 8000, "-f", "s16le", "-")
        return array("h", data)

    def test_modes_and_unique_names(self):
        original = self.video.read_bytes()
        packets = ff("-i", self.video, "-map", "0:v", "-c", "copy", "-f", "h264", "-")
        for n, mode in enumerate(("keep", "loop", "fit", "short")):
            with self.subTest(mode=mode):
                output = Path(replace_sound(self.video, self.sound, self.folder, mode))
                self.assertEqual(output.stem, "原 片_换音" + (f"_{n:02d}" if n else ""))
                length = .72 if mode == "short" else 2
                self.assertAlmostEqual(duration(output, True), length, delta=.045)
                self.assertAlmostEqual(duration(output, False), length, delta=.05)
                if mode != "short":
                    self.assertEqual(packets, ff("-i", output, "-map", "0:v", "-c", "copy", "-f", "h264", "-"))
                samples = self.samples(output)
                # Count upward zero crossings: 660 Hz replacement, not 220 Hz original.
                self.assertAlmostEqual(sum(a <= 0 < b for a, b in zip(samples[:3999], samples[1:4000])), 330, delta=8)
                if mode != "short":
                    self.assertEqual(max(samples[11000:14000]) > 100, mode != "keep")
        self.assertEqual(self.video.read_bytes(), original)

    def test_source_video_long_audio_and_mute(self):
        out = replace_sound(self.silent, self.video, self.folder, volume=0)
        self.assertAlmostEqual(duration(out, False), duration(self.silent, True), delta=.05)
        self.assertEqual(max(self.samples(out)), 0)
        with self.assertRaises(ExtractError):
            replace_sound(self.video, self.silent, self.folder)

    def test_cancel_removes_temp(self):
        def stop():
            return any(self.folder.iterdir())
        with self.assertRaises(ExtractCancelled):
            replace_sound(self.video, self.sound, self.folder, stop=stop)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_extract_then_reuse_record(self):
        p = PageVideoProc()
        self.addCleanup(p.close)
        self.addCleanup(p.shutdown)
        p._save_dir = lambda: str(self.folder)

        def wait():
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                self.app.processEvents()
                if not p.sound.jobs and not p._worker:
                    self.app.processEvents()
                    return
                time.sleep(.02)
            self.fail("media worker timeout")

        p.resize(850, 600)
        p.show()
        self.app.processEvents()
        self.assertTrue(p.btn_clear.isHidden())
        self.assertEqual(p.btn_replace.size(), p.dir_link.btn_run.size())
        self.assertEqual(p.drop_zone.height(), 64)
        self.assertEqual(p.sound_drop.height(), p.drop_zone.height())
        with patch("PyQt5.QtWidgets.QFileDialog.getOpenFileNames",
                   return_value=([str(self.video)], "")) as picker:
            QTest.mouseClick(p.drop_zone, Qt.LeftButton)
            picker.assert_called_once()
        wait()
        self.assertEqual(len(p._rows), 1)
        self.assertIn(self.video.name, p.drop_zone.accessibleName())
        self.assertIn("00:02.0", p.drop_zone.accessibleName())
        self.assertFalse(p.replace_card.isHidden())
        self.assertFalse(p.sound.isEnabled())
        self.assertTrue(p.modes.button(0).isChecked())
        p.modes.button(1).click()
        p.modes.button(1).click()
        self.assertTrue(p.modes.button(1).isChecked())
        self.assertFalse(p.modes.button(0).isChecked())
        self.assertTrue(p.sound.isEnabled())
        with patch("PyQt5.QtWidgets.QFileDialog.getOpenFileName",
                   side_effect=[(str(self.silent), ""), (str(self.sound), ""), ("", "")]):
            QTest.mouseClick(p.drop_zone, Qt.LeftButton)
            QTest.mouseClick(p.sound_drop, Qt.LeftButton)
            QTest.mouseClick(p.sound_drop, Qt.LeftButton)
        wait()
        self.assertIn(self.silent.name, p.drop_zone.accessibleName())
        self.assertIn(self.sound.name, p.sound_drop.accessibleName())
        self.assertIn("00:00.7", p.sound_drop.accessibleName())
        p._rows[0].use_video.click()
        p._rows[0].use_audio.click()
        wait()
        self.assertTrue(p.btn_replace.isEnabled())
        self.assertEqual(p.sound.paths[True], str(self.video))
        self.assertTrue(all(isinstance(b, QRadioButton) for b in p.modes.buttons()))
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(self.sound))])
        args = (QPoint(10, 10), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
        enter = QDragEnterEvent(*args)
        self.app.sendEvent(p.sound_drop, enter)
        self.assertTrue(enter.isAccepted())
        self.assertTrue(p.sound_drop._active)
        drop = QDropEvent(*args)
        self.app.sendEvent(p.sound_drop, drop)
        self.assertTrue(drop.isAccepted())
        self.assertFalse(p.sound_drop._active)
        self.assertEqual(Path(p.sound.paths[False]), self.sound)
        self.assertEqual(p.sound.paths[True], str(self.video))
        wait()
        self.assertIn(self.sound.name, p.sound_drop.accessibleName())
        self.assertIn("00:00.7", p.sound_drop.accessibleName())
        p.btn_replace.click()
        wait()
        self.assertEqual(len(p._rows), 2)
        self.assertTrue(Path(p._rows[1].path).exists())
        p.modes.button(0).click()
        self.assertFalse(hasattr(p, "btn_pick"))
        self.assertFalse(p.sound.isHidden())
        self.assertFalse(p.sound.isEnabled())
        self.assertFalse(p.btn_replace.isEnabled())
        self.assertFalse(p.sound.listen.isEnabled())
        p.modes.button(1).click()
        self.assertTrue(p.btn_replace.isEnabled())
        self.assertTrue(p.btn_clear.isVisible())
        p.sound.select(False, str(self.sound))
        p.btn_clear.click()
        wait()
        self.assertTrue(p.btn_clear.isHidden())
        self.assertFalse(p.btn_replace.isEnabled())
        self.assertFalse(p.sound.listen.isEnabled())
        self.assertFalse(p.drop_zone.path or p.sound_drop.path)
        self.assertEqual(len(p._rows), 2)
        self.assertTrue(self.video.exists() and self.sound.exists())
