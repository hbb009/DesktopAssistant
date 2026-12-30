import os
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtGui import QFont
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication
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

    def test_picker_in_action_bar(self):
        from pages.page_overview import PageOverview
        from PyQt5.QtWidgets import QWidget
        from PyQt5.QtCore import Qt
        from utils.color_pick import format_clip_hex
        page = PageImageProc()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        owner = PageOverview.__new__(PageOverview)
        QWidget.__init__(owner)
        self.addCleanup(owner.deleteLater)
        owner._build_color_picker()
        page.attach_color_picker(owner.color_pick_card)
        page.setAttribute(Qt.WA_DontShowOnScreen)
        from pathlib import Path
        page.setStyleSheet((Path(__file__).resolve().parents[1] / "assets/app.qss").read_text("utf8"))
        page.resize(684, 560)
        page.show()
        for _ in range(4):
            self.app.processEvents()
        bar = page.btn_transfer.parentWidget()
        self.assertIs(owner.color_pick_card.parentWidget(), bar)
        self.assertFalse(hasattr(page, "btn_ocr_settings"))
        self.assertLessEqual(abs(page.btn_transfer.geometry().center().x() - bar.rect().center().x()), 1)
        self.assertGreater(owner.color_pick_card.x(), page.btn_transfer.geometry().right())
        from pages.page_custom_keys import reserved_reason
        self.assertFalse(reserved_reason(["ctrl"], 0x32))
        self.assertFalse(hasattr(owner, "sw_color_hotkey"))
        with patch("pages.page_overview.QApplication.clipboard") as cb, patch("utils.cursor_toast.show_cursor_toast"):
            owner._on_color_picked(250, 180, 40)
            cb.return_value.setText.assert_called_once_with(format_clip_hex(250, 180, 40))
            cb.reset_mock()
            self.app.processEvents()
            label = owner._color_value
            QTest.mouseClick(label, Qt.LeftButton, pos=label.rect().center())
            cb.return_value.setText.assert_called_once_with("FAB428")
        self.assertEqual(owner._color_swatch.toolTip(), "RGB(250, 180, 40)")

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

