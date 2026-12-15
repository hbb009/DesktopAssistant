"""下载助手的白名单和粘贴历史应可独立使用。"""
from collections import deque
from unittest import TestCase
from unittest.mock import Mock, patch

from ui_main import MainWindow


class ClipboardRoutingTests(TestCase):
    def setUp(self):
        self.w = w = Mock(_clipboard_last_sequence=0, _f7_sel_suppress=0,
                           _sel_capture=None, _clipboard_auto_pending=deque(),
                           _assist_watch_lock=False, _clipboard_owner="paste",
                           _clipboard_whitelist_enabled=True)
        w.get_clipboard_owner = MainWindow.get_clipboard_owner.__get__(w)
        w._queue_whitelist_text = MainWindow._queue_whitelist_text.__get__(w)

    @patch("ui_main.clip_seq", return_value=0)
    @patch("ui_main.QApplication")
    def test_independent_switches(self, app, seq):
        w = self.w
        cb = app.clipboard.return_value.mimeData.return_value
        cb.hasFormat.return_value = False
        cb.text.return_value = "https://example.org/video"
        for history in (True, False):
            for whitelist in (True, False):
                with self.subTest(history=history, whitelist=whitelist):
                    w._clipboard_owner = "paste" if history else ""
                    w._clipboard_whitelist_enabled = whitelist
                    w._append_paste_clipboard_record.reset_mock()
                    w._clipboard_auto_pending.clear()
                    MainWindow._on_global_clipboard_changed(w)
                    self.assertEqual(w._append_paste_clipboard_record.called, history)
                    self.assertEqual(list(w._clipboard_auto_pending),
                                     [cb.text.return_value] if whitelist else [])

    def test_only_disabling_whitelist_clears_pending(self):
        w = self.w
        w._clipboard_auto_pending.append("https://example.org/video")
        MainWindow.set_clipboard_owner(w, "", persist=False)
        self.assertEqual(len(w._clipboard_auto_pending), 1)
        MainWindow._set_clipboard_whitelist_enabled(w, False, persist=False)
        self.assertFalse(w._clipboard_auto_pending)
        w._clipboard_auto_timer.stop.assert_called_once()
