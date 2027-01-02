# 预处理文件「重新处理」：队列插到队头，记录行右侧图标可点。
import os
import json
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtCore import Qt, QPoint
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from pages.record_list_dialog import HEADER, RECORD, RecordListDialog
from utils.pre_download import PreDownloadStore, place_in_queue
import utils.pre_download as pre_download


def _classify(line: str) -> str:
    if (line or "").startswith("#"):
        return HEADER
    return RECORD


class PlaceInQueueTests(unittest.TestCase):
    def test_moves_later_item_to_front(self):
        items, failed, status = place_in_queue(
            [("douyin", "A"), ("youtube", "B"), ("douyin", "C")],
            [],
            "youtube",
            "B",
        )
        self.assertEqual(status, "next")
        self.assertEqual(items, [("youtube", "B"), ("douyin", "A"), ("douyin", "C")])
        self.assertEqual(failed, [])

    def test_running_head_stays_until_removed(self):
        """当前条还在队列里。插到队头后，收口删掉当前条，下一条就是点中的这条。"""
        items, _, status = place_in_queue(
            [("douyin", "A"), ("youtube", "B")],
            [],
            "youtube",
            "B",
        )
        self.assertEqual(status, "next")
        self.assertEqual(items[0], ("youtube", "B"))
        left = [pair for pair in items if pair != ("douyin", "A")]
        self.assertEqual(left[0], ("youtube", "B"))

    def test_failed_returns_to_queue(self):
        items, failed, status = place_in_queue(
            [("douyin", "A")],
            ["https://example.com/x"],
            "douyin",
            "https://example.com/x",
        )
        self.assertEqual(status, "next")
        self.assertEqual(items[0], ("douyin", "https://example.com/x"))
        self.assertEqual(failed, [])

    def test_already_front_is_same(self):
        items, failed, status = place_in_queue(
            [("douyin", "A"), ("youtube", "B")],
            [],
            "douyin",
            "  A  ",
        )
        self.assertEqual(status, "same")
        self.assertEqual(items, [("douyin", "A"), ("youtube", "B")])
        self.assertEqual(failed, [])

    def test_invalid_platform(self):
        self.assertEqual(place_in_queue([], [], "nope", "A")[2], "")

    def test_same_url_keeps_one_copy(self):
        items, _, status = place_in_queue(
            [("douyin", "A"), ("bilibili", "A")],
            [],
            "bilibili",
            "A",
        )
        self.assertEqual(status, "next")
        self.assertEqual(items, [("bilibili", "A")])


class StoreRequeueTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self._path = os.path.join(self._dir.name, "pre_download.txt")
        self._orig = pre_download._store_path
        pre_download._store_path = lambda: self._path

    def tearDown(self):
        pre_download._store_path = self._orig
        self._dir.cleanup()

    def test_failed_clipboard_save_can_retry(self):
        from ui_main import MainWindow
        store = PreDownloadStore()
        store.enqueue("youtube", "A")
        store.enqueue("youtube", "B")
        store.move_to_failed("youtube", "B")
        window = Mock(_clipboard_whitelist_enabled=True, _data_backup_worker=None,
                      _data_restore_pending=False, _pre_dl_store=store,
                      _clipboard_auto_pending=deque(["B"]))
        window._detect_pre_download_platform.return_value = "youtube"
        with patch.object(pre_download.os, "replace", side_effect=PermissionError("locked")):
            MainWindow._process_global_clipboard_auto(window)
        window._show_pre_dl_enqueue_toast.assert_not_called()
        window._show_pre_dl_switch_toast.assert_called_once()
        window._pre_dl_try_schedule.assert_not_called()
        self.assertEqual(store.items, [("youtube", "A")])
        self.assertEqual(store.failed, ["B"])
        self.assertEqual(store.items, PreDownloadStore().items)
        self.assertEqual(store.failed, PreDownloadStore().failed)
        window._clipboard_auto_pending.append("B")
        MainWindow._process_global_clipboard_auto(window)
        window._show_pre_dl_enqueue_toast.assert_called_once_with("youtube", n=2, duplicated=False)
        self.assertEqual(PreDownloadStore().list_platform("youtube"), ["A", "B"])
        self.assertFalse(store.enqueue("youtube", "B"))

    def test_cross_platform_order_after_edit_and_restart(self):
        store = PreDownloadStore()
        for plat, url in [("douyin", "A"), ("youtube", "B"), ("douyin", "C"), ("youtube", "D")]:
            store.enqueue(plat, url)
        store.requeue("youtube", "D")
        store.move_to_end("douyin", "A")
        expected = [("youtube", "D"), ("youtube", "B"), ("douyin", "C"), ("douyin", "A")]
        self.assertEqual(PreDownloadStore().items, expected)
        store = PreDownloadStore()
        store.replace_queues(store.queues)
        self.assertEqual(PreDownloadStore().items, expected)
        store.move_to_end("youtube", "D")
        store.replace_queues({"youtube": ["B", "D"], "douyin": ["C", "A"]})
        self.assertEqual(PreDownloadStore().items, expected[1:] + expected[:1])

    def test_failed_changes_leave_last_saved_state(self):
        store = PreDownloadStore()
        store.enqueue("youtube", "B")
        store.enqueue("douyin", "A")
        store.requeue("douyin", "A")
        expected = list(store.items)
        disk = Path(self._path).read_bytes()
        for op, args in [
            (store.requeue, ("youtube", "B")),
            (store.remove_at, ("douyin", 0)),
            (store.clear_platform, ("douyin",)),
            (store.remove_match, ("douyin", "A")),
            (store.move_to_failed, ("douyin", "A")),
            (store.move_to_end, ("douyin", "A")),
            (store.replace_queues, ({"failed": ["A"]},)),
            (store.mark_finished, ()),
        ]:
            with self.subTest(operation=op.__name__):
                with patch.object(pre_download.os, "replace", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        op(*args)
                self.assertEqual(store.items, expected)
                self.assertEqual(store.failed, [])
                self.assertEqual(store.list_platform("douyin"), ["A"])
                self.assertEqual(store._priority_url, "A")
                self.assertEqual(store.last_finish_ts, 0)
                self.assertEqual(Path(self._path).read_bytes(), disk)
                self.assertEqual(list(Path(self._dir.name).glob("*.tmp")), [])

    def test_old_sectioned_file_with_edits_preserves_other_platforms(self):
        path = Path(self._path)
        path.write_text("# last_finish_ts=42\n# douyin\nA\nC\n# youtube\nB\n# failed\nF\n",
                        encoding="utf-8")
        store = PreDownloadStore()
        store.move_to_end("douyin", "C")
        store.replace_queues({"douyin": ["C", "A"], "youtube": ["B"], "failed": ["F"]})
        restored = PreDownloadStore()
        self.assertEqual(restored.items, [("douyin", "C"), ("youtube", "B"), ("douyin", "A")])
        self.assertEqual(restored.failed, ["F"])
        self.assertEqual(restored.last_finish_ts, 42)

    def test_completion_writes_failures_before_queue_and_cooldown(self):
        from ui_main import MainWindow
        store = PreDownloadStore()
        store.enqueue("youtube", "A")
        window = Mock(_pre_dl_store=store, _pre_dl_running=True,
                      _pre_dl_current_plat="youtube", _pre_dl_current_url="A",
                      _pre_dl_user_cancelled=False, _pre_dl_cancel_blocked=False,
                      _batch_waiting_pre_dl=False, _pre_dl_stop_after_current=False)
        with patch.object(pre_download.os, "replace", wraps=os.replace) as replace:
            MainWindow._pre_dl_finish_current(window, ok=False)
        self.assertEqual([Path(c.args[1]).name for c in replace.call_args_list],
                         ["failed_downloads.txt", "pre_download.txt"])
        restored = PreDownloadStore()
        self.assertEqual(restored.items, [])
        self.assertEqual(restored.failed, ["A"])
        self.assertGreater(restored.last_finish_ts, 0)

    def test_legacy_json_order_in_place_and_during_conversion(self):
        from utils.app_paths import _convert_pre_download_json_to_txt
        payload = {"items": [["youtube", "B"], ["douyin", "A"], ["youtube", "C"]],
                   "deferred": [["douyin", "A"]], "failed": ["F"], "last_finish_ts": 42}
        path = Path(self._path)
        path.write_text(json.dumps(payload), encoding="utf-8")
        src = path.with_suffix(".json")
        for convert in (False, True):
            if convert:
                src.write_text(json.dumps(payload), encoding="utf-8")
                path.unlink()
                self.assertTrue(_convert_pre_download_json_to_txt(str(src), str(path)))
            store = PreDownloadStore()
            self.assertEqual(store.items, [("youtube", "B"), ("youtube", "C"), ("douyin", "A")])
            self.assertEqual(store.failed, ["F"])
            self.assertEqual(store.last_finish_ts, 42)

    def test_retry_runs_one_item_even_with_auto_disabled(self):
        from ui_main import MainWindow
        store = PreDownloadStore()
        store.enqueue("douyin", "pending")
        store.record_failure("failed-link")
        saved = Path(self._path).read_bytes()
        w = Mock(_pre_dl_store=store, _pre_dl_paused_for_batch=False,
                 _data_restore_pending=False, _data_backup_worker=None,
                 _pre_dl_stop_after_current=False, _batch_waiting_pre_dl=False,
                 _pre_dl_user_cancelled=False, _pre_dl_cancel_blocked=False)
        w._detect_pre_download_platform.return_value = "youtube"
        w._is_any_download_busy.return_value = False
        w.is_pre_dl_auto_process_enabled.return_value = False
        for outcome in ("failure", "cancel", "success"):
            w._pre_dl_running = False
            MainWindow.retry_failed_download(w, "failed-link")
            w._pre_dl_start.assert_called_with("youtube", "failed-link")
            w._pre_dl_running = True
            w._pre_dl_current_plat = "youtube"
            w._pre_dl_current_url = "failed-link"
            if outcome == "cancel":
                MainWindow._on_pre_dl_page_cancel(w, "youtube")
            MainWindow._pre_dl_finish_current(w, ok=outcome != "failure")
            self.assertEqual(PreDownloadStore().failed, [] if outcome == "success" else ["failed-link"])
            self.assertEqual(Path(self._path).read_bytes(), saved)
        w._pre_dl_try_schedule.assert_not_called()

    def test_video_cancel_stops_item_and_turns_pre_download_off(self):
        from ui_main import MainWindow
        store = PreDownloadStore()
        store.enqueue("douyin", "A")
        store.enqueue("youtube", "B")
        page = Mock(_cancel_flag=[False])
        w = Mock(
            _pre_dl_store=store, _pre_dl_running=True,
            _pre_dl_current_plat="douyin", _pre_dl_current_url="A",
            _pre_dl_user_cancelled=False, _pre_dl_cancel_blocked=False,
            _failed_retry_url="", _batch_waiting_pre_dl=False,
            _pre_dl_stop_after_current=False,
        )
        w.page_douyin = Mock(_batch_active=False)
        w._pre_dl_page_for.return_value = page
        w.is_pre_dl_auto_process_enabled.return_value = True
        MainWindow._on_pre_dl_page_cancel(w, "jimeng")
        w.set_pre_dl_auto_process_enabled.assert_not_called()
        self.assertFalse(page._cancel_flag[0])
        MainWindow._on_pre_dl_page_cancel(w, "douyin")
        self.assertTrue(page._cancel_flag[0])
        self.assertTrue(w._pre_dl_user_cancelled)
        self.assertFalse(w._pre_dl_cancel_blocked)
        self.assertEqual(store.items, [("douyin", "A"), ("youtube", "B")])
        self.assertEqual(store.failed, [])
        w.set_pre_dl_auto_process_enabled.assert_called_once_with(
            False, persist=True, notify=False,
        )
        w._show_pre_dl_switch_toast.assert_called_once_with(
            "已取消", hint="预下载已关", skip=1, accent="info", stay=1800,
        )
        w._pre_dl_user_cancelled = True
        w._pre_dl_stop_after_current = True
        w._pre_dl_running = True
        w.is_pre_dl_auto_process_enabled.return_value = False
        MainWindow._pre_dl_finish_current(w, ok=False)
        self.assertEqual(store.items, [("douyin", "A"), ("youtube", "B")])
        self.assertEqual(store.failed, [])
        w._pre_dl_try_schedule.assert_not_called()
        self.assertEqual(w._show_pre_dl_switch_toast.call_count, 1)

    def test_manual_video_cancel_turns_pre_download_off(self):
        from ui_main import MainWindow
        page = Mock(_cancel_flag=[False])
        host = Mock(_engine_key="douyin", _batch_active=False)
        w = Mock(
            _pre_dl_running=False, _pre_dl_current_plat="", _pre_dl_current_url="",
            _pre_dl_user_cancelled=False,
        )
        w.page_douyin = host
        w._pre_dl_page_for.return_value = page
        w.is_pre_dl_auto_process_enabled.return_value = True
        MainWindow._on_pre_dl_page_cancel(w, "youtube")
        w.set_pre_dl_auto_process_enabled.assert_not_called()
        MainWindow._on_pre_dl_page_cancel(w, "douyin")
        self.assertTrue(page._cancel_flag[0])
        self.assertFalse(w._pre_dl_user_cancelled)
        w.set_pre_dl_auto_process_enabled.assert_called_once_with(
            False, persist=True, notify=False,
        )

    def test_gallery_cancel_still_moves_to_end(self):
        from ui_main import MainWindow
        store = PreDownloadStore()
        store.enqueue("ehentai", "A")
        store.enqueue("pixiv", "B")
        w = Mock(
            _pre_dl_store=store, _pre_dl_running=True,
            _pre_dl_current_plat="ehentai", _pre_dl_current_url="A",
            _pre_dl_user_cancelled=False, _pre_dl_cancel_blocked=False,
            _failed_retry_url="",
        )
        w.page_douyin = Mock(_batch_active=False)
        MainWindow._on_pre_dl_page_cancel(w, "ehentai")
        self.assertEqual(store.items, [("pixiv", "B"), ("ehentai", "A")])
        self.assertTrue(w._pre_dl_user_cancelled)
        w.set_pre_dl_auto_process_enabled.assert_not_called()

    def test_migrate_and_delete_independently(self):
        path = Path(self._path)
        path.write_text("# youtube\nA\n# failed\nB\nC\n", encoding="utf-8")
        target = path.with_name("failed_downloads.txt")
        target.write_text("B\n", encoding="utf-8")
        store = PreDownloadStore()
        self.assertEqual(store.failed, ["B", "C"])
        self.assertNotIn("# failed", path.read_text(encoding="utf-8"))
        queue = path.read_bytes()
        store.remove_failure("B")
        self.assertEqual(path.read_bytes(), queue)
        self.assertEqual(PreDownloadStore().failed, ["C"])
        store.replace_queues({"youtube": ["A", "D"]})
        self.assertEqual(target.read_text(encoding="utf-8"), "C\n")

    def test_save_keeps_requeued_item_first(self):
        store = PreDownloadStore()
        store.enqueue("douyin", "A")
        store.enqueue("youtube", "B")
        self.assertEqual(store.requeue("youtube", "B"), "next")
        self.assertEqual(store.peek_next(), ("youtube", "B"))
        store.replace_queues({
            "douyin": ["A"],
            "youtube": ["B"],
            "failed": [],
        })
        self.assertEqual(store.peek_next(), ("youtube", "B"))
        self.assertEqual(store._priority_url, "B")

    def test_remove_clears_priority(self):
        store = PreDownloadStore()
        store.enqueue("douyin", "A")
        store.enqueue("youtube", "B")
        store.requeue("youtube", "B")
        self.assertTrue(store.remove_match("youtube", "B"))
        self.assertEqual(store._priority_url, "")
        store.replace_queues({"douyin": ["A"], "youtube": []})
        self.assertEqual(store.peek_next(), ("douyin", "A"))


class RecordActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def run_editor(self, init, interact):
        from pages.pre_download_panel import open_pre_process_file_dialog
        from PyQt5.QtWidgets import QPushButton
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "queue.txt")
            with patch.object(pre_download, "_store_path", return_value=path), \
                    patch("utils.app_paths.records_file", return_value=path):
                store = PreDownloadStore()
                init(store)
                def click_save(dlg):
                    interact(dlg, store)
                    next(b for b in dlg.findChildren(QPushButton) if b.text() == "保存并关闭").click()
                    self.assertEqual(dlg.result(), dlg.Accepted)
                    return dlg.result()
                with patch.object(RecordListDialog, "exec_", click_save):
                    open_pre_process_file_dialog(lambda: store)
                return PreDownloadStore()

    def test_editor_excludes_failure_tools(self):
        from PyQt5.QtWidgets import QPushButton
        def inspect(dlg, store):
            self.assertNotIn("无法处理", dlg.toPlainText())
            self.assertNotIn("failure-link", dlg.toPlainText())
            self.assertFalse(any("重新处理" in b.text() or "无法处理" in b.text()
                                 for b in dlg.findChildren(QPushButton)))
        self.assertEqual(self.run_editor(lambda s: s.record_failure("failure-link"), inspect).failed,
                         ["failure-link"])

    def test_untouched_editor_keeps_background_completion_and_arrival(self):
        def background(dlg, store):
            store.remove_match("youtube", "A")
            store.enqueue("youtube", "B")
        final = self.run_editor(lambda s: s.enqueue("youtube", "A"), background)
        self.assertEqual(final.items, [("youtube", "B")])

    def test_edit_keeps_background_failure_and_applies_user_changes(self):
        def init(store):
            for link in ("A", "B", "C"):
                store.enqueue("youtube", link)
        def edit(dlg, store):
            store.move_to_failed("youtube", "A")
            store.enqueue("youtube", "background")
            dlg.setPlainText(dlg.toPlainText().replace("B\nC", "new\nC"))
        final = self.run_editor(init, edit)
        self.assertEqual(final.items, [("youtube", "new"), ("youtube", "C"), ("youtube", "background")])
        self.assertEqual(final.failed, ["A"])

    def test_inserting_before_an_existing_url_preserves_global_fifo(self):
        def edit(dlg, store):
            store.enqueue("douyin", "background")
            dlg.setPlainText(dlg.toPlainText().replace("\nA\n", "\nnew\nA\n"))
        final = self.run_editor(lambda s: s.enqueue("youtube", "A"), edit)
        self.assertEqual(final.items, [("youtube", "new"), ("youtube", "A"), ("douyin", "background")])

    def test_export_then_save_keeps_unseen_arrivals(self):
        from PyQt5.QtWidgets import QPushButton
        def edit(dlg, store):
            card = Path(pre_download._store_path()).with_name("card.txt")
            store.enqueue("youtube", "B")
            with patch("pages.pre_download_panel._new_export_card_path", return_value=str(card)), \
                    patch("pages.pre_download_panel.message_box_info"):
                next(b for b in dlg.findChildren(QPushButton) if b.text() == "转出 YouTube").click()
            self.assertEqual(card.read_text(encoding="utf-8").splitlines(), ["A"])
            self.assertIn("\nB\n", dlg.toPlainText())
            store.enqueue("douyin", "C")
        final = self.run_editor(lambda s: s.enqueue("youtube", "A"), edit)
        self.assertEqual(final.items, [("youtube", "B"), ("douyin", "C")])

    def test_reorder_conflict_leaves_disk_and_draft_intact(self):
        from pages.pre_download_panel import open_pre_process_file_dialog
        from PyQt5.QtWidgets import QPushButton
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "queue.txt")
            with patch.object(pre_download, "_store_path", return_value=path), \
                    patch("utils.app_paths.records_file", return_value=path):
                store = PreDownloadStore()
                for line in ("A", "B", "C"):
                    store.enqueue("youtube", line)
                def conflict(dlg):
                    store.move_to_end("youtube", "A")
                    draft = dlg.toPlainText().replace("A\nB\nC", "C\nB\nA")
                    dlg.setPlainText(draft)
                    next(b for b in dlg.findChildren(QPushButton) if b.text() == "保存并关闭").click()
                    self.assertEqual(dlg.toPlainText(), draft)
                    self.assertNotEqual(dlg.result(), dlg.Accepted)
                    return dlg.Rejected
                with patch.object(RecordListDialog, "exec_", conflict), \
                        patch("pages.pre_download_panel.message_box_warn") as warning:
                    open_pre_process_file_dialog(lambda: store)
                    warning.assert_called_once()
                self.assertEqual(PreDownloadStore().list_platform("youtube"), ["B", "C", "A"])

    def test_icon_click_only_on_record_rows(self):
        hits = []
        dlg = RecordListDialog(
            None,
            "预处理文件",
            os.path.join(tempfile.gettempdir(), "pre_download.txt"),
            default_size=(720, 480),
            minimum_size=(560, 320),
            size_key="preprocess-test",
            classify=_classify,
        )
        dlg.set_record_action(lambda line: hits.append(line), "重新处理")
        dlg.setPlainText("# 抖音\nhttps://example.com/a\nhttps://example.com/b\n")
        dlg.resize(720, 480)
        dlg.show()
        QApplication.processEvents()
        lst = dlg._list
        self.assertTrue(lst.action_rect_for_row(0).isNull())
        rect = lst.action_rect_for_row(1)
        self.assertTrue(rect.isValid())
        vp = lst.viewport()
        pix = vp.grab()
        image = pix.toImage()
        filled = 0
        for x in range(rect.left(), rect.right() + 1):
            for y in range(rect.top(), rect.bottom() + 1):
                if 0 <= x < image.width() and 0 <= y < image.height():
                    if image.pixelColor(x, y).alpha() > 0:
                        filled += 1
        self.assertGreater(filled, 8)
        QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, rect.center())
        QApplication.processEvents()
        self.assertEqual(hits, ["https://example.com/a"])
        text_pos = QPoint(rect.left() - 30, rect.center().y())
        QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, text_pos)
        QApplication.processEvents()
        self.assertEqual(hits, ["https://example.com/a"])
        dlg.close()


if __name__ == "__main__":
    unittest.main()
