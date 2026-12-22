import os
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtGui import QFont
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QFrame
from pages import page_voice_input as voice
from pages.page_image_proc import PageImageProc
from ui_main import DownloadMainTabBar


class PageInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_main_tab_counts(self):
        bar = DownloadMainTabBar()
        self.addCleanup(bar.close)
        for title in ["首页", "首页", "图片", "视频"]:
            bar.addTab(title)
        bar.resize(800, 40)
        bar.show()
        self.app.processEvents()
        bar.set_pre_dl_counts([9, 7, 0, 0])
        self.assertEqual(bar._active_count(0), ("", 0))
        self.assertEqual(bar._active_count(1), ("", 7))
        self.assertEqual(bar._badge_font().weight(), QFont.Normal)
        self.assertLess(bar.tabRect(0).width(), bar.tabRect(1).width())
        width = bar.tabRect(1).width()
        bar.set_pre_dl_counts([9, 1234, 0, 0])
        self.app.processEvents()
        self.assertGreater(bar.tabRect(1).width(), width)
        bar.set_batch_counts([0, 2, 0, 0])
        self.assertEqual(bar._active_count(1), ("批", 2))

    def test_download_progress_stays_in_count_slot(self):
        bar = DownloadMainTabBar()
        self.addCleanup(bar.close)
        titles = ["首页", "视频下载", "音频下载", "图集下载"]
        for title in titles:
            bar.addTab(title)
        bar.resize(800, 40)
        bar.show()
        bar.set_pre_dl_counts([0, 7, 0, 12])
        self.app.processEvents()
        def layout():
            return [(bar.tabRect(i), bar._info_slot_w(i), bar.tabText(i)) for i in range(4)]
        before = layout()
        bar.set_download_progress(0, True, 30)
        for i in (1, 2, 3):
            for pct in (0, 9, 42, 99, 100):
                bar.set_download_progress(i, True, pct)
                bar.grab()
                self.assertEqual(layout(), before)
                self.assertEqual(bar._progress[i], pct)
        self.assertEqual(bar._progress, {1: 100, 2: 100, 3: 100})
        bar.set_pre_dl_counts([0, 8, 0, 11])
        bar.set_batch_counts([0, 0, 3, 0])
        bar.set_download_progress(1, False, 0)
        bar.set_download_progress(2, True, -1)
        self.assertEqual(bar._progress, {3: 100})
        self.assertEqual(bar._active_count(1), ("", 8))
        self.assertEqual(bar._active_count(2), ("批", 3))
        self.assertEqual(layout(), before)

    def test_picker_first_in_operations(self):
        page = PageImageProc()
        self.addCleanup(page.deleteLater)
        card = QFrame()
        page.attach_color_picker(card)
        self.assertIs(page._operation_column.itemAt(0).widget(), card)

    def test_background_scans(self):
        release = threading.Event()
        started = threading.Event()
        threads = []

        def slow_scan(*args):
            threads.append(threading.get_ident())
            started.set()
            release.wait(2)
            return []

        with patch.object(voice, "list_voice_edit_records", slow_scan), \
             patch.object(voice, "scan_local_models", slow_scan), \
             patch.object(voice, "voice_deps_ok", return_value=(True, [])) as check:
            page = voice.PageVoiceInput()
            self.addCleanup(page.deleteLater)
            self.addCleanup(page.close)
            self.addCleanup(page.shutdown)
            try:
                page.apply_settings({})
                page.show()
                self.app.processEvents()
                self.assertTrue(started.wait(1))
                self.assertFalse(page._capture_deps_ready)
            finally:
                release.set()
            for _ in range(100):
                QTest.qWait(10)
                if page._capture_deps_ready and len(threads) == 2:
                    break
            self.assertEqual(len(threads), 2)
            self.assertNotIn(threading.get_ident(), threads)
            check.assert_called_once()
            self.assertTrue(page._capture_deps_ready)
            page._dependencies_ready(page._deps_generation - 1, None, "stale")
            self.assertTrue(page._capture_deps_ready)

