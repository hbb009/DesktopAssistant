"""下载首页回归测试。使用离屏窗口与临时队列，不发起下载。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt, QPoint
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QPushButton, QWidget, QFrame
from pages.download_home import DownloadHome
from pages.record_list_dialog import RecordListDialog
from utils.pre_download import PreDownloadStore


class HomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name, path in (("utils.pre_download._store_path", self.folder / "queue.txt"),
                           ("utils.app_paths.records_file", self.folder / "queue.txt"),
                           ("utils.app_paths.cards_dir", self.folder)):
            p = patch(name, return_value=str(path))
            p.start()
            self.addCleanup(p.stop)
        self.win = win = QWidget()
        self.addCleanup(win.deleteLater)
        self.store = win._pre_dl_store = PreDownloadStore()
        win._clipboard_whitelist_enabled = False
        win.is_pre_dl_auto_process_enabled = Mock(return_value=False)
        win._set_clipboard_whitelist_enabled = Mock()
        win.set_pre_dl_auto_process_enabled = Mock()
        win._pre_dl_current_url = ""
        win._pre_dl_try_schedule = Mock()
        win._detect_pre_download_platform = Mock(return_value="douyin")
        win.retry_failed_download = Mock(return_value="")
        self.home = home = DownloadHome()
        home.setParent(win)
        win._refresh_pre_dl_panels = home.refresh
        home.bind(Mock(record_panel=QFrame()), win)

    def test_mouse_reopens_switches_and_label_clicks(self):
        # click() 绕过 mouseReleaseEvent，必须走实际鼠标事件。
        h, w = self.home, self.win
        self.win.resize(748, 656)
        h.resize(self.win.size())
        self.win.show()
        self.app.processEvents()
        for switch, row, callback in (
            (h.whitelist, h.whitelist_row, w._set_clipboard_whitelist_enabled),
            (h.auto, h.auto_row, w.set_pre_dl_auto_process_enabled),
        ):
            callback.side_effect = switch.setChecked
            switch.setChecked(True)
            for expected in (False, True, False, True):
                QTest.mouseClick(switch, Qt.LeftButton)
                self.assertEqual(switch.isChecked(), expected)
                self.assertFalse(switch.isDown())
                callback.assert_called_with(expected)
            QTest.mouseClick(row, Qt.LeftButton, pos=QPoint(22, 20))
            self.assertFalse(switch.isChecked())
            QTest.keyClick(switch, Qt.Key_Space)
            self.assertTrue(switch.isChecked())
            self.assertEqual(callback.call_count, 6)

    def test_batch_freezes_only_auto_row(self):
        h = self.home
        h.auto.setFrozen(True)
        h.sync_state()
        self.assertFalse(h.auto.isEnabled())
        self.assertTrue(h.whitelist.isEnabled())
        h.auto_row.click()
        self.win.set_pre_dl_auto_process_enabled.assert_not_called()
        h.auto.setFrozen(False)
        h.sync_state()
        self.assertTrue(h.auto.isEnabled())

    def test_record_views_scroll_independently(self):
        h = self.home
        self.win.resize(840, 600)
        h.resize(self.win.size())
        self.store.replace_queues({"douyin": [f"item {i}" for i in range(100)]})
        self.store.failed = [f"failed {i}" for i in range(125)]
        self.win.show()
        h.refresh()
        self.app.processEvents()
        self.assertEqual(h.stack.currentWidget(), h.queue_panel)
        self.assertFalse(h.failures.isVisible())
        queue = h.table.verticalScrollBar()
        self.assertGreater(queue.maximum(), 0)
        queue.setValue(90)
        original = h.stack.geometry()
        h.views.setCurrentIndex(1)
        self.app.processEvents()
        self.assertTrue(h.failures.isVisible())
        self.assertFalse(h.queue_panel.isVisible())
        scroll = h.failures.scroller.verticalScrollBar()
        for _ in range(6):
            self.assertGreater(scroll.maximum(), 0)
            scroll.setValue(scroll.maximum())
            QTest.qWait(10)
        self.assertEqual(h.failures._shown, 125)
        self.assertEqual(h.stack.geometry(), original)
        h.views.setCurrentIndex(0)
        self.app.processEvents()
        self.assertEqual(queue.value(), 90)
        h.views.setCurrentIndex(1)
        self.app.processEvents()
        self.assertGreater(scroll.value(), 0)
        h.failures.search.setText("failed 124")
        h.failures._filter()
        self.assertEqual(h.failures._shown, 1)
        self.assertEqual(scroll.value(), 0)

    def test_empty_tabs_and_selection(self):
        home = self.home
        self.assertTrue(home.tabs.isHidden())
        self.assertFalse(home.export.isEnabled())
        self.store.enqueue("youtube", "Y")
        home.refresh()
        self.assertEqual(home.section, "youtube")
        self.store.enqueue("douyin", "D")
        home.refresh()
        self.assertEqual(home.tabs.count(), 2)
        self.assertEqual(home.section, "youtube")
        self.store.remove_match("youtube", "Y")
        home.refresh()
        self.assertEqual(home.section, "douyin")
        self.assertEqual(home.rows.lines, ["D"])

    def test_export_group_keeps_new_and_unrelated_links(self):
        self.store.replace_queues({"jimeng": ["A"], "xcom": ["B"], "youtube": ["C"]})
        self.home.refresh()
        self.home.tabs.setCurrentIndex(1)
        self.assertEqual(self.home.section, "other")
        self.store.enqueue("jimeng", "arrived")
        self.home.export_section()
        card, = self.folder.glob("card_*.txt")
        self.assertEqual(set(card.read_text(encoding="utf8").splitlines()), {"A", "B"})
        saved = PreDownloadStore()
        self.assertEqual(saved.list_platform("youtube"), ["C"])
        self.assertEqual(saved.list_platform("jimeng"), ["arrived"])
        self.assertEqual(saved.list_platform("xcom"), [])
        self.home.fast._refresh_record_cards.assert_called_once()

    def test_edit_page_merges_live_changes(self):
        self.store.replace_queues({"douyin": ["one", "two"], "youtube": ["other"]})
        self.home.refresh()

        def interact(dialog):
            self.assertEqual(dialog.toPlainText().splitlines(), ["one", "two"])
            self.store.remove_match("douyin", "one")
            self.store.enqueue("douyin", "fresh")
            dialog.setPlainText("one\nnew")
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "保存并关闭").click()
            self.assertEqual(dialog.result(), dialog.Accepted)

        with patch.object(RecordListDialog, "exec_", interact):
            self.home.edit_section()
        self.assertEqual(set(self.store.list_platform("douyin")), {"new", "fresh"})
        self.assertEqual(self.store.list_platform("youtube"), ["other"])

    def test_transfer_to_failed_in_one_click(self):
        self.store.replace_queues({"jimeng": ["A"], "xcom": ["B"]})
        self.home.refresh()
        self.win.resize(850, 640)
        self.home.resize(840, 620)
        self.win.show()
        self.app.processEvents()
        table = self.home.table
        index = self.home.rows.index(self.home.rows.lines.index("B"), 3)
        self.assertEqual(index.data(), "转无法处理")
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=table.visualRect(index).center())
        self.assertEqual(self.home.rows.lines, ["A"])
        self.assertEqual(self.home.views.tabText(1), "无法处理  1")
        saved = PreDownloadStore()
        self.assertEqual(saved.failed, ["B"])
        self.assertEqual(saved.list_platform("xcom"), [])
        self.assertEqual(saved.list_platform("jimeng"), ["A"])
        self.win._pre_dl_current_url = "A"
        self.home.refresh()
        busy = self.home.rows.index(0, 3)
        self.assertEqual(busy.data(), "")
        self.home.row_action(busy)
        self.assertEqual(self.store.failed, ["B"])
        self.assertEqual(self.store.list_platform("jimeng"), ["A"])

    def test_requeue_and_retry_are_separate(self):
        self.store.replace_queues({"douyin": ["A", "B"]})
        self.store.record_failure("C")
        self.home.refresh()
        self.home.row_action(self.home.rows.index(1, 2))
        self.assertEqual(self.store.items, [("douyin", "B"), ("douyin", "A")])
        self.assertEqual(self.store.failed, ["C"])
        self.win.retry_failed_download.assert_not_called()
        self.home.failures._retry("C")
        self.win.retry_failed_download.assert_called_once_with("C")
