"""Compatibility fixes for direct mode. No real hooks, layout changes or keystrokes."""
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication
from utils import focus_process as fp
from utils import quick_input_hook as h

ROOT = Path(__file__).resolve().parents[1]


class CloseTimeoutProc:
    """A child that never exits in time, like a helper stuck on a slow disk."""
    def __init__(self):
        self.killed = False

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired("helper", timeout)

    def kill(self):
        self.killed = True


class FocusProcessTests(unittest.TestCase):
    def test_close_never_raises_when_child_will_not_exit(self):
        helper = fp.FocusProcess()
        proc = helper.proc = CloseTimeoutProc()
        helper.conn = Mock()
        helper.conn.close.side_effect = OSError("pipe")
        helper.close()  # must not raise
        self.assertTrue(proc.killed)
        self.assertIsNone(helper.proc)
        self.assertIsNone(helper.conn)

    def test_probe_failure_returns_none_and_backoff_is_short(self):
        helper = fp.FocusProcess()
        helper.proc = CloseTimeoutProc()
        helper.conn = Mock()
        helper.conn.send_bytes.side_effect = BrokenPipeError()
        with patch("utils.logger.get_logger"):
            self.assertIsNone(helper.probe(1))
        self.assertLessEqual(helper.resume - time.monotonic(), fp.MAX_BACKOFF + 0.01)
        self.assertLessEqual(fp.MAX_BACKOFF, 2)

    def test_startup_timeout_allows_slow_mechanical_disk(self):
        self.assertGreaterEqual(fp.STARTUP_TIMEOUT, 8)
        self.assertLessEqual(fp.STARTUP_TIMEOUT, 10)


class FailingHelper:
    def __init__(self):
        self.closed = 0
        self.started = 0

    def start(self):
        self.started += 1
        raise TimeoutError("focus helper startup")

    def close(self):
        self.closed += 1
        raise subprocess.TimeoutExpired("helper", 1)

    def probe(self, hwnd):
        return None


class FocusWorkerTests(unittest.TestCase):
    def test_start_and_close_timeouts_do_not_kill_thread_and_fall_back_locally(self):
        helper = FailingHelper()
        local = Mock(return_value={"editable": True, "password": False, "hwnd": 5})
        with patch.object(h, "probe_caret", local), patch.object(h.ole32, "CoInitializeEx", return_value=0):
            worker = h._FocusWorker(helper)
            try:
                result = worker.query(5, 2)
                self.assertTrue(worker.thread.is_alive())
                self.assertEqual(result["hwnd"], 5)
                local.assert_called_with(5)
            finally:
                worker.stop()
                worker.thread.join(2)
        self.assertGreaterEqual(helper.closed, 1)

    def test_dead_worker_thread_is_respawned_and_busy_lock_reset(self):
        with patch.object(h, "probe_caret", return_value={"editable": True, "hwnd": 3}):
            worker = h._FocusWorker()
            try:
                worker.stop()
                worker.thread.join(2)
                self.assertFalse(worker.thread.is_alive())
                worker._stopped = False  # 模拟线程意外退出，而不是正常停止
                worker.busy.acquire()  # 模拟线程退出时没释放 busy
                self.assertEqual(worker.query(3, 2)["hwnd"], 3)
                self.assertTrue(worker.thread.is_alive())
            finally:
                worker.stop()
                worker.thread.join(2)

    def test_helper_result_is_used_without_local_probe(self):
        helper = Mock()
        helper.probe.return_value = {"editable": False, "hwnd": 9}
        local = Mock()
        with patch.object(h, "probe_caret", local):
            worker = h._FocusWorker(helper)
            try:
                self.assertEqual(worker.query(9, 2)["hwnd"], 9)
            finally:
                worker.stop()
                worker.thread.join(2)
        local.assert_not_called()


class ComposerCompatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        def replace(name):
            p = patch.object(h, name)
            self.addCleanup(p.stop)
            return p.start()
        self.api = replace("user32")
        self.api.GetAsyncKeyState.return_value = self.api.GetKeyState.return_value = 0
        self.send = replace("send_text")
        self.keys = replace("send_keys")
        self.keys.return_value = True
        self.c = h.KeyboardComposer(Mock())
        self.c.hook = 1  # 模拟跨应用输入已开启
        self.addCleanup(self.c.window.close)
        self.c.page.engine.english.suggest.return_value = []
        self.c.page.engine.candidates.return_value = ["你", "尼"]
        self.c._render = Mock()
        self.place = (1, 2, (3, 4, 5))
        self.c._place = Mock(side_effect=lambda: self.place)

    def press(self, vk, flags=0, msg=h.WM_KEYDOWN):
        return self.c._handle(msg, SimpleNamespace(vkCode=vk, flags=flags))

    def pending_then(self, results):
        """_editable stub: None means focus still pending."""
        seq = list(results)

        def editable():
            value = seq.pop(0) if len(seq) > 1 else seq[0]
            self.c._focus_timeout = value is None
            return self.place if value else False
        self.c._editable = Mock(side_effect=editable)

    def test_pending_focus_buffers_letters_then_composes_when_editable(self):
        self.pending_then([None, None, True])
        self.assertTrue(self.press(78))
        self.assertTrue(self.press(73))
        self.assertEqual(self.c.code, "")
        self.assertEqual(len(self.c._buffered), 2)
        self.keys.assert_not_called()
        self.c._check_buffer()
        self.assertEqual(self.c.code, "ni")
        self.assertFalse(self.c._buffered)
        self.keys.assert_not_called()

    def test_pending_focus_replays_letters_in_order_when_not_editable(self):
        self.pending_then([None, False])
        self.assertTrue(self.press(78))
        # 第二个字母到来时已确认不可输入：先补发暂存的 n，再放行 i，顺序不变。
        self.assertFalse(self.press(73))
        self.keys.assert_called_once_with([78])
        self.assertFalse(self.c._buffered)
        self.keys.reset_mock()
        self.pending_then([None, None, False])
        self.assertTrue(self.press(78))
        self.assertTrue(self.press(73))
        self.c._check_buffer()
        self.keys.assert_called_once_with([78, 73])
        self.assertFalse(self.c.code)
        self.assertFalse(self.c._buffered)

    def test_pending_focus_replays_after_timeout(self):
        self.pending_then([None])
        self.assertTrue(self.press(78))
        self.c._buffer_started -= 1  # 超过缓冲时间
        self.c._check_buffer()
        self.keys.assert_called_once_with([78])
        self.assertFalse(self.c._buffer_timer.isActive())

    def test_buffered_key_release_is_swallowed(self):
        self.pending_then([None])
        self.press(78)
        self.assertTrue(self.press(78, msg=h.WM_KEYUP))

    def test_non_letter_flushes_buffer_before_itself(self):
        self.pending_then([None, True])
        self.press(78)
        self.press(73)
        self.assertTrue(self.press(h.VK_SPACE))
        self.send.assert_called_once_with("你")
        self.keys.assert_not_called()

    def test_enter_after_buffer_keeps_order_when_not_editable(self):
        self.pending_then([None, False])
        self.press(78)
        self.assertFalse(self.press(h.VK_RETURN))
        self.keys.assert_called_once_with([78])

    def test_modifier_flushes_buffer(self):
        self.pending_then([None, False])
        self.press(78)
        self.api.GetAsyncKeyState.side_effect = lambda vk: 32768 if vk == h.VK_CONTROL else 0
        self.assertFalse(self.press(67))
        self.keys.assert_called_once_with([78])

    def test_window_change_drops_buffer_instead_of_typing_elsewhere(self):
        self.pending_then([None])
        self.press(78)
        self.place = (7, 8, None)
        self.c._check_buffer()
        self.keys.assert_not_called()
        self.assertFalse(self.c._buffered)

    def test_confirmed_non_editable_letter_is_not_buffered(self):
        self.pending_then([False])
        self.assertFalse(self.press(78))
        self.assertFalse(self.c._buffered)

    def test_replayed_keys_carry_marker_and_injected_flag_passes(self):
        self.assertFalse(self.press(78, h.LLKHF_INJECTED))

    def test_tab_invalidates_focus_cache(self):
        worker = self.c._focus_worker = Mock()
        self.c._editable = Mock(return_value=self.place)
        self.assertFalse(self.press(h.VK_TAB))
        worker.invalidate.assert_called_once()

    def test_hook_refresh_skips_while_composing_and_replaces_when_idle(self):
        self.c.hook, self.c.mouse_hook = 11, 12
        self.api.SetWindowsHookExW.side_effect = [21, 22]
        self.c.code = "ni"
        self.c._keep_hooks()
        self.api.SetWindowsHookExW.assert_not_called()
        self.c.code = ""
        self.c._keep_hooks()
        self.assertEqual((self.c.hook, self.c.mouse_hook), (21, 22))
        removed = [call.args[0] for call in self.api.UnhookWindowsHookEx.call_args_list]
        self.assertEqual(removed, [11, 12])

    def test_hook_refresh_failure_keeps_old_hooks(self):
        self.c.hook, self.c.mouse_hook = 11, 12
        self.api.SetWindowsHookExW.side_effect = [21, 0]
        self.c._keep_hooks()
        self.assertEqual((self.c.hook, self.c.mouse_hook), (11, 12))
        self.api.UnhookWindowsHookEx.assert_called_once_with(21)


class CaretPasswordTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(h, "user32")
        self.api = p.start()
        self.addCleanup(p.stop)

        def info(tid, out):
            out._obj.hwndFocus = 42
            out._obj.hwndCaret = 42
            out._obj.rcCaret.left = 10
            out._obj.rcCaret.top = 10
            out._obj.rcCaret.bottom = 30
            return True

        def name(hwnd, dest, n):
            dest.value = "CustomPasswordBox"
            return 4
        self.api.GetGUIThreadInfo.side_effect = info
        self.api.GetClassNameW.side_effect = name
        self.api.GetForegroundWindow.return_value = 42
        self.api.FindWindowExW.return_value = 0

    def probe(self, uia=None, msaa=None):
        with patch.object(h, "uia_focus", return_value=uia), patch.object(h, "msaa_focus", return_value=msaa):
            return h.probe_caret(42)

    def test_caret_in_uia_password_field_is_rejected(self):
        result = self.probe(uia=(False, True, None, h.UIA_EDIT, False))
        self.assertFalse(result["editable"])
        self.assertTrue(result["password"])

    def test_caret_in_readonly_or_disabled_field_is_rejected(self):
        result = self.probe(uia=(False, False, None, h.UIA_DOCUMENT, True))
        self.assertFalse(result["editable"])

    def test_caret_in_msaa_protected_field_is_rejected(self):
        result = self.probe(msaa=(True, True, (0, 0, 10, 10), h.ROLE_TEXT, h.STATE_PROTECTED))
        self.assertFalse(result["editable"])

    def test_caret_in_normal_field_stays_editable_with_caret_rect(self):
        result = self.probe(uia=(True, False, (0, 0, 100, 100), h.UIA_EDIT, False))
        self.assertTrue(result["editable"])
        self.assertEqual(result["source"], "caret")
        self.assertEqual(result["rect"][0], 10)


class CandidateCacheTests(unittest.TestCase):
    def setUp(self):
        from utils.quick_input import InputEngine
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.engine = InputEngine(ROOT / "assets" / "quick_input", Path(self.tmp.name) / "m.sqlite3")
        self.addCleanup(self.engine.db.close)

    def test_repeated_lookup_uses_cache_and_learning_invalidates_it(self):
        first = self.engine.candidates("ni", "混输", True)
        with patch.object(self.engine, "_candidates_uncached", wraps=self.engine._candidates_uncached) as spy:
            again = self.engine.candidates("ni", "混输", True)
            spy.assert_not_called()
        self.assertEqual(first, again)
        again.clear()
        self.assertEqual(self.engine.candidates("ni", "混输", True), first)
        target = first[-1]
        self.engine.learn("ni", target, "混输", True)
        with patch.object(self.engine, "_candidates_uncached", wraps=self.engine._candidates_uncached) as spy:
            learned = self.engine.candidates("ni", "混输", True)
            spy.assert_called_once()
        self.assertIn(target, learned)

    def test_custom_word_invalidates_cache(self):
        self.engine.candidates("ceshi", "混输", True)
        self.engine.add_custom_word("测试缓存词", ["ceshi"])
        self.assertIn("测试缓存词", self.engine.candidates("ceshi", "混输", True))


if __name__ == "__main__":
    unittest.main()
