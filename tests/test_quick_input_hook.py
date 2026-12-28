"""Direct mode regression tests. No real hooks, layout changes or keystrokes."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication, QCheckBox
from utils import quick_input_hook as h


class ComposerTests(unittest.TestCase):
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
        self.c = h.KeyboardComposer(Mock(english_mode=QCheckBox()))
        self.c.page.engine.english.suggest.return_value = []
        self.c.page.engine.candidates.return_value = ["你", "尼"]
        self.c.page.symbol_output.return_value = "，"
        self.c._render = Mock()
        self.c._place = Mock(return_value=(1, 2, (3, 4, 5)))
        self.c._editable = Mock(side_effect=self.c._place)

    def press(self, vk, flags=0, msg=h.WM_KEYDOWN):
        return self.c._handle(msg, SimpleNamespace(vkCode=vk, flags=flags))

    def ni(self):
        self.assertTrue(self.press(78))
        self.assertTrue(self.press(73))
        self.send.assert_not_called()

    def test_candidate_stays_on_monitor_even_for_scrolled_web_content(self):
        work = (-1920, -180, 0, 900)
        for y in (-10000, -180, 850, 900, 10000):
            caret = h.wintypes.RECT(-20, y, -18, y + 20)
            x, top = h._bubble_position(caret, work, 450, 56, 2)
            self.assertEqual(x, -450)
            self.assertTrue(-180 <= top <= 844)

    def test_chrome_bubble_uses_pointer_and_keeps_spelling_and_words(self):
        def window_rect(hwnd, out):
            r = out._obj
            r.left, r.top, r.right, r.bottom = 100, 100, 1500, 1000
            return True

        def cursor(out):
            out._obj.x, out._obj.y = 560, 500
            return True

        def monitor(handle, info):
            info[5:9] = [0, 0, 1920, 1040]
            return True

        self.api.GetWindowRect.side_effect = window_rect
        self.api.GetCursorPos.side_effect = cursor
        self.api.GetClassNameW.side_effect = lambda hwnd, name, size: setattr(name, "value", "Chrome_WidgetWin_1")
        self.api.GetMonitorInfoW.side_effect = monitor
        self.api.GetDpiForWindow.return_value = 96
        self.api.GetForegroundWindow.return_value = 1
        self.api.GetWindowLongW.return_value = 0
        window = self.c.window
        self.addCleanup(window.close)
        window.present("ni", ["你", "尼"], 0, (200, 720, 1200, 748))
        self.assertTrue(window.isVisible())
        self.assertEqual(window.spelling, "ni")
        self.assertEqual(window.labels, ["1 你", "2 尼"])
        self.assertFalse(window.grab().isNull())
        self.assertEqual(self.api.SetWindowPos.call_args.args[2:4], (560, 520))
        window.present("nin", ["您"], 0, None)
        self.api.GetCursorPos.assert_called_once()
        window.hide()
        window.present("ni", ["你"], 0, (700, 300, 702, 320))
        self.assertEqual(self.api.SetWindowPos.call_args.args[2:4], (700, 322))
        window.hide()
        window.present("ni", ["你"], 0, (200, 6000, 1200, 6028))
        self.assertEqual(self.api.SetWindowPos.call_args.args[2:4], (560, 520))

    def test_web_caret_refreshes_each_word_without_moving_mouse(self):
        from PyQt5.QtTest import QTest
        self.c.hook = 1
        self.c._place.return_value = (1, 2, None)
        self.c.window.present = Mock()
        self.c.window.isVisible = Mock(return_value=False)
        rect = h.wintypes.RECT
        with patch("utils.quick_input_hint.locate_caret", side_effect=[
                (rect(610, 400, 610, 420), None), (rect(652, 400, 653, 420), None)]) as locate:
            for x in (610, 652):
                self.ni()
                self.c.rect = (100, 600, 900, 628)
                self.c._present_candidates()
                for _ in range(100):
                    QTest.qWait(5)
                    if not self.c._caret_busy:
                        break
                self.assertEqual(self.c.rect, (x, 400, x + 2, 420))
                self.assertEqual(self.c.window.present.call_args.args[-1], self.c.rect)
                self.c._cancel()
            self.assertEqual(locate.call_count, 2)

    def test_late_caret_does_not_reopen_or_move_cancelled_candidates(self):
        self.ni()
        token = self.c._caret_request = object()
        self.c._caret_wait.start()
        self.c._cancel()
        self.c.window.move_to_caret = Mock()
        self.c._apply_caret(token, h.wintypes.RECT(50, 70, 52, 90))
        self.assertFalse(self.c._caret_wait.isActive())
        self.c.window.move_to_caret.assert_not_called()
        self.assertFalse(self.c.window.isVisible())

    def test_slow_web_caret_corrects_fallback_and_missing_caret_keeps_it(self):
        self.ni()
        token = self.c._caret_request = object()
        self.c.window.move_to_caret = Mock()
        with patch.object(self.c.window, "isVisible", return_value=True):
            self.c._apply_caret(token, None)
            self.c.window.move_to_caret.assert_not_called()
            caret = h.wintypes.RECT(810, 550, 811, 570)
            self.c._apply_caret(token, caret)
            self.c.window.move_to_caret.assert_called_once_with(caret)

    def test_candidate_mirror(self):
        from pages.page_quick_input import PageQuickInput
        engine = Mock()
        engine.option.return_value = False
        engine.recent.side_effect = lambda key, fallback=None: fallback
        engine.similar.return_value = ([], [])
        engine.candidates.return_value = list("你尼泥拟呢腻逆妮倪霓匿")
        page = self.c.page = PageQuickInput(engine)
        self.addCleanup(page.close)
        page.editor.setPlainText("原文")
        self.c.window.present = Mock()
        del self.c._render  # 使用真实的延迟渲染，保留模拟的系统接口。
        self.ni()
        self.app.processEvents()
        self.assertEqual(page.status.text(), "ni")
        self.assertEqual(page.choices[0].toolTip(), "你")
        self.c._click_turn(True)
        self.app.processEvents()
        self.assertEqual(page.choices[0].toolTip(), "霓")
        self.press(h.VK_ESCAPE)
        self.app.processEvents()
        self.assertIsNone(page.direct_preview)
        self.ni()
        self.press(h.VK_SPACE)
        self.app.processEvents()
        self.assertIsNone(page.direct_preview)
        self.assertEqual(page.external_count, 1)
        self.assertEqual(page.editor.toPlainText(), "原文")

    def test_space(self):
        self.ni()
        self.press(h.VK_SPACE)
        self.send.assert_called_once_with("你")
        self.c.page.engine.learn.assert_not_called()
        self.app.processEvents()
        self.c.page.engine.learn.assert_called_once_with("ni", "你", "混输", True)

    def test_stop_flushes_learning(self):
        self.ni()
        self.press(h.VK_SPACE)
        self.c.stop()
        self.app.processEvents()
        self.c.page.engine.learn.assert_called_once()

    def test_slow_focus_does_not_queue_or_reuse_a_late_result(self):
        import threading
        started, release = threading.Event(), threading.Event()
        def slow(hwnd):
            started.set()
            release.wait(2)
            return {"editable": True, "hwnd": hwnd}
        with patch.object(h, "_uia_client"), patch.object(h, "probe_caret", side_effect=slow):
            worker = h._FocusWorker()
            try:
                self.assertIsNone(worker.query(1, 0.01))
                self.assertTrue(started.wait(1))
                self.assertIsNone(worker.query(2, 0.01))
                release.set()
                self.assertTrue(worker.busy.acquire(timeout=1))
                worker.busy.release()
                self.assertEqual(worker.query(3, 1)["hwnd"], 3)
            finally:
                release.set()
                worker.stop()
                worker.thread.join(1)
            self.assertFalse(worker.thread.is_alive())

    def test_finished_probe_is_reused_until_focus_changes(self):
        calls = []

        def fake(hwnd):
            calls.append(hwnd)
            return {"editable": True, "hwnd": hwnd, "password": False}

        with patch.object(h, "_uia_client"), patch.object(h, "probe_caret", side_effect=fake):
            worker = h._FocusWorker()
            try:
                self.assertEqual(worker.query(7, 1)["hwnd"], 7)
                self.assertEqual(worker.query(7, 0)["hwnd"], 7)
                self.assertEqual(calls, [7])
                worker.invalidate()
                self.assertEqual(worker.query(8, 1)["hwnd"], 8)
                self.assertEqual(calls, [7, 8])
            finally:
                worker.stop()
                worker.thread.join(1)

    def test_key_hook_does_not_wait_for_focus(self):
        del self.c._editable
        self.c.layout.ensure = Mock(return_value=True)

        def pid(hwnd, out):
            out._obj.value = 9999999
            return 1

        self.api.GetWindowThreadProcessId.side_effect = pid
        self.c._focus_worker = Mock()
        self.c._focus_worker.query.return_value = None
        with patch.object(h, "probe_caret", return_value=None):
            self.assertFalse(self.c._editable())
        self.c._focus_worker.query.assert_called_once_with(1, 0)

    @patch.object(h, "probe_caret", return_value=None)
    def test_timeout_then_password_never_commits(self, native):
        self.ni()
        del self.c._editable
        self.c.layout.ensure = Mock(return_value=True)
        def pid(hwnd, out):
            out._obj.value = 9999999
            return 1
        self.api.GetWindowThreadProcessId.side_effect = pid
        self.c._focus_worker = Mock()
        self.c._focus_worker.query.side_effect = [None, {"editable":True, "password":True}]
        self.press(h.VK_SPACE)
        self.assertEqual(self.c.code, "ni")
        self.press(h.VK_SPACE)
        self.assertFalse(self.c.code)
        self.send.assert_not_called()

    def test_back_escape(self):
        self.ni()
        self.assertTrue(self.press(h.VK_BACK))
        self.assertEqual(self.c.code, "n")
        self.press(h.VK_ESCAPE)
        self.assertFalse(self.c.code)
        self.send.assert_not_called()

    def test_return_cancels_without_leaking_to_target(self):
        self.ni()
        self.assertTrue(self.press(h.VK_RETURN))
        self.assertTrue(self.press(h.VK_RETURN))  # 长按
        self.assertTrue(self.press(h.VK_RETURN, msg=h.WM_KEYUP))
        self.assertFalse(self.c.code)
        self.assertFalse(self.c.words)
        self.send.assert_not_called()
        self.assertFalse(self.press(h.VK_RETURN))

    def test_timeout_retry_checks_focus_again(self):
        self.ni()
        self.c._focus_timeout = True
        self.c._editable.side_effect = [False, self.c._place()]
        self.press(h.VK_SPACE)
        self.assertTrue(self.c._retry_timer.isActive())
        self.c._retry_commit()
        self.send.assert_called_once_with("你")
        self.assertFalse(self.c.code)

    def test_timeout_then_enter_never_sends(self):
        self.ni()
        self.c._focus_timeout = True
        self.c._editable.side_effect = [False]
        self.press(h.VK_SPACE)
        self.press(h.VK_RETURN)
        self.c._retry_commit()
        self.send.assert_not_called()
        self.assertFalse(self.c.code)

    def test_retry_timeout_does_not_leave_stuck_candidates(self):
        self.ni()
        self.c._focus_timeout = True
        self.c._editable.side_effect = [False, False]
        self.press(h.VK_SPACE)
        self.c._retry_commit()
        self.assertFalse(self.c.code)
        self.assertFalse(self.c._retry_timer.isActive())
        self.send.assert_not_called()

    def test_native_edit_without_caret(self):
        def info(tid, out):
            out._obj.hwndFocus = 42
            return True
        def name(hwnd, dest, n):
            dest.value = "Edit"
            return 4
        self.api.GetGUIThreadInfo.side_effect = info
        self.api.GetClassNameW.side_effect = name
        for style in (0, 0x20, 0x800, 0x08000000):
            self.api.GetWindowLongW.return_value = 0x50000000 | style
            result = h.probe_caret(42, native_only=True)
            self.assertEqual(result["editable"], not style)
            self.assertEqual(result["password"], style == 0x20)

    def test_document_focus_in_child_process(self):
        def focus(client, out):
            out._obj.value = 123
            return 0
        props = {30002: 2, 30003: h.UIA_DOCUMENT, 30008: True, 30040: True, 30149: True}
        with patch.object(h, "_uia_client", return_value=1), patch.object(
                h, "_method", return_value=focus), patch.object(h, "_release"), patch.object(
                h, "_uia_prop", side_effect=lambda element, prop: props.get(prop)):
            self.assertTrue(h.uia_focus(1, 2)[0])
            self.assertIsNone(h.uia_focus(1, 3))
            props[30149] = False
            self.assertFalse(h.uia_focus(1, 2)[0])
            props.update({30149: True, 30043: True, 30046: True})
            self.assertFalse(h.uia_focus(1, 2)[0])

    def test_digit_prepares_first_ideographic_comma_without_wait(self):
        from pages.page_quick_input import FULL_WIDTH
        del self.c._editable
        self.c.layout.ensure = Mock(return_value=True)
        self.api.GetWindowThreadProcessId.side_effect = lambda hwnd, out: setattr(out._obj, "value", 999999)
        self.api.GetForegroundWindow.return_value = 1
        self.c.page.typed_text.side_effect = lambda char: char
        self.c.page.symbol_output.side_effect = lambda char: char.translate(FULL_WIDTH)
        allowed = {"editable": True, "password": False, "rect": None}
        with patch.object(h, "probe_caret", return_value=None):
            for key in (ord("1"), ord("3"), 0x61, 0x63):
                with self.subTest(key=key):
                    self.send.reset_mock()
                    worker = self.c._focus_worker = Mock()
                    worker.query.side_effect = [None, allowed, allowed]
                    self.assertFalse(self.press(key))
                    worker.query.assert_called_once_with(1, 0)
                    self.c._place.return_value = (1, 2, (3, key, 5))
                    self.assertTrue(self.press(0xDC))
                    self.send.assert_called_once_with("、")
                    self.press(0xDC, msg=h.WM_KEYUP)
                    self.c._warm_timer.stop()

    def test_click_in_same_window_refreshes_cached_focus(self):
        worker = self.c._focus_worker = Mock()
        self.api.GetForegroundWindow.return_value = 1
        self.c._on_mouse(0, 0x0201, 0)
        worker.invalidate.assert_called_once()
        worker.query.assert_not_called()
        self.assertTrue(self.c._warm_timer.isActive())
        self.c._warm_timer.stop()
        self.c._warm_focus()
        worker.query.assert_called_once_with(1, 0)

    def test_click_candidate_keeps_composition_and_focus(self):
        self.ni()
        worker = self.c._focus_worker = Mock()
        event = h.MSLLHOOKSTRUCT()
        with patch.object(self.c.window, "isVisible", return_value=True):
            self.api.WindowFromPoint.return_value = int(self.c.window.winId())
            self.c._on_mouse(0, 0x0201, h.ctypes.addressof(event))
        worker.invalidate.assert_not_called()
        self.assertEqual(self.c.code, "ni")

    def test_focus_prefetch_retries_busy_but_never_reuses_old_window(self):
        worker = self.c._focus_worker = Mock()
        self.api.GetForegroundWindow.return_value = 7
        worker.query.side_effect = [None, {"editable": True}]
        self.c._prefetch_focus()
        self.assertTrue(self.c._warm_timer.isActive())
        self.c._warm_timer.stop()
        self.c._warm_focus()
        self.assertEqual(worker.query.call_count, 2)
        self.api.GetForegroundWindow.return_value = 8
        self.c._warm_focus()
        self.assertEqual(worker.query.call_count, 2)

    def test_punctuation(self):
        self.ni()
        self.press(0xBC)
        self.send.assert_called_once_with("你，")

    def test_changed_caret_click(self):
        self.ni()
        self.c._place.return_value = (1, 2, (3, 6, 5))
        self.c._click_choose(0)
        self.send.assert_not_called()

    def test_recheck(self):
        self.ni()
        self.c._editable.side_effect = None
        self.c._editable.return_value = False
        self.press(49)
        self.send.assert_not_called()
        self.assertFalse(self.press(65))

    def test_passthrough(self):
        self.assertFalse(self.press(65, h.LLKHF_INJECTED))
        self.ni()
        self.assertFalse(self.press(9))
        self.send.assert_not_called()
        self.assertFalse(self.c.code)

    def test_shift(self):
        self.ni()
        self.api.GetAsyncKeyState.side_effect = lambda vk: 32768 if vk == h.VK_SHIFT else 0
        self.assertFalse(self.press(65))
        self.send.assert_called_once_with("ni")

    def enable_english_popup(self):
        self.c.page.engine.english.suggest.side_effect = lambda prefix: [
            w for w in ("create", "creative") if w.startswith(prefix)]
        if not self.c.page.english_mode.isChecked():
            self.press(0xA1)
            self.press(0xA1, msg=h.WM_KEYUP)
        for key in "CRE":
            self.assertFalse(self.press(ord(key)))

    def test_english_full_width_across_focus(self):
        self.c.page.english_mode.toggle()
        self.c.page.digit_width.isChecked.return_value = True
        self.c.page.typed_text.side_effect = lambda s: "".join(chr(ord(c)+0xfee0) for c in s)
        self.assertTrue(self.press(ord("A")))
        self.send.assert_called_with("ａ")
        self.c._place.return_value = (5, 6, (3, 4, 5))
        self.assertTrue(self.press(ord("B")))
        self.send.assert_called_with("ｂ")
        self.assertFalse(self.c.code)

    def test_english_space_accepts_first_once(self):
        self.enable_english_popup()
        self.assertTrue(self.press(h.VK_SPACE))
        self.send.assert_called_once_with("ate")
        self.assertTrue(self.press(h.VK_SPACE, msg=h.WM_KEYUP))
        self.assertFalse(self.press(h.VK_SPACE))

    def test_english_tab_passes_through(self):
        self.enable_english_popup()
        self.assertFalse(self.press(h.VK_TAB))
        self.assertFalse(self.c.english_prefix.words)
        self.send.assert_not_called()

    def test_english_number_sends_only_suffix(self):
        self.enable_english_popup()
        self.c._place.return_value = (1, 2, (3, 44, 5))
        self.assertTrue(self.press(ord("1")))
        self.send.assert_called_once_with("ate")
        self.c._flush_learning()
        self.c.page.engine.english.learn.assert_called_once_with("create")
        self.assertFalse(self.c.english_prefix.words)

    def test_english_digits_and_click(self):
        self.enable_english_popup()
        self.assertTrue(self.press(ord("2")))
        self.send.assert_called_once_with("ative")
        self.assertFalse(self.press(h.VK_SPACE))
        self.enable_english_popup()
        self.c._click_choose(0)
        self.send.assert_called_with("ate")

    def test_english_focus_change_and_noneditable(self):
        self.enable_english_popup()
        self.c._place.return_value = (9, 2, None)
        self.assertFalse(self.c._complete_english(0))
        self.assertFalse(self.c.english_prefix.words)
        self.enable_english_popup()
        self.c._editable.side_effect = lambda: False
        self.assertFalse(self.c._complete_english(0))
        self.send.assert_not_called()

    def test_english_dismiss_and_backspace(self):
        self.enable_english_popup()
        self.assertFalse(self.press(h.VK_BACK))
        self.assertEqual(self.c.english_prefix.text, "cr")
        self.assertTrue(self.press(h.VK_ESCAPE))
        self.assertFalse(self.press(h.VK_TAB))
        self.send.assert_not_called()

    def test_english(self):
        self.press(0xA1)
        self.press(0xA1, msg=h.WM_KEYUP)
        self.assertFalse(self.press(65))
        self.assertFalse(self.press(h.VK_SPACE))
        self.assertFalse(self.press(65))
        self.press(0xA1)
        self.press(0xA1, msg=h.WM_KEYUP)
        self.assertTrue(self.press(65))

    def test_right_shift_can_exit_english_during_external_focus_timeout(self):
        self.c.page.english_mode.setChecked(True)
        self.c._editable.side_effect = lambda: False
        def set_pid(hwnd, pid):
            pid._obj.value = h.os.getpid() + 1
        self.api.GetWindowThreadProcessId.side_effect = set_pid
        self.press(0xA1)
        self.press(0xA1, msg=h.WM_KEYUP)
        self.assertFalse(self.c.page.english_mode.isChecked())
        self.send.assert_not_called()

    def test_caps_lock_alone_keeps_chinese(self):
        self.api.GetKeyState.return_value = 1
        self.ni()
        self.assertTrue(self.press(h.VK_SPACE))
        self.assertIsNone(self.c.english_at)

    def test_shift_symbol_does_not_start_english(self):
        self.press(0xA1)
        self.api.GetAsyncKeyState.side_effect = lambda vk: 32768 if vk == h.VK_SHIFT else 0
        self.c.page.symbol_output.return_value = "!"
        self.press(ord("1"))
        self.press(0xA1, msg=h.WM_KEYUP)
        self.api.GetAsyncKeyState.side_effect = None
        self.assertIsNone(self.c.english_at)
        self.ni()

    def test_literal_paging_keys(self):
        for shift in (False, True):
            self.api.GetAsyncKeyState.side_effect = lambda vk: 32768 if shift and vk == h.VK_SHIFT else 0
            for vk in ([0xBB] if shift else [0xBD, 0xBB, 0x6B, 0x6D]):
                self.assertFalse(self.press(vk))
        self.send.assert_not_called()
        self.c.page.symbol_output.assert_not_called()

    def test_visible_candidates_only(self):
        self.c.page.engine.candidates.return_value = list("一二三四五六七八九十")
        self.ni()
        with patch.object(self.c.window, "isVisible", return_value=True):
            self.assertTrue(self.press(0xBB))
            self.assertEqual(self.c.offset, 9)
            self.assertTrue(self.press(0xBD))
            self.assertEqual(self.c.offset, 0)
        self.assertFalse(self.press(0xBD))
        self.send.assert_called_once_with("ni")

    def test_english_width_and_focus(self):
        self.press(0xA1)
        self.press(0xA1, msg=h.WM_KEYUP)
        self.assertFalse(self.press(65))
        self.assertTrue(self.press(0xBC))
        self.send.assert_called_once_with("，")
        self.c.page.typed_text.return_value = "５"
        self.assertTrue(self.press(53))
        self.send.assert_called_with("５")
        self.assertIsNone(self.c.english_at)
        self.assertFalse(self.press(66))
        self.press(h.VK_ESCAPE)
        self.c._editable.return_value = None
        self.c._editable.side_effect = None
        self.assertFalse(self.press(0xBC))
        self.assertEqual(self.send.call_count, 2)

    def test_capital_word_until_separator(self):
        # This test exercises half-width pass-through.
        self.c.page.symbol_output.side_effect = lambda key: key
        self.c.page.typed_text.side_effect = lambda key: key
        for end in (h.VK_RETURN, h.VK_SPACE, h.VK_BACK, 0xBD, 0x6D, 49, 0xBE, 9):
            self.api.GetAsyncKeyState.side_effect = lambda vk: 32768 if vk == h.VK_SHIFT else 0
            self.assertFalse(self.press(65))
            self.api.GetAsyncKeyState.side_effect = None
            self.c._place.return_value = (1, 2, (3, end, 5))
            self.assertFalse(self.press(66))
            self.assertFalse(self.press(end))
            self.assertIsNone(self.c.english_at)
            self.assertTrue(self.press(78))
            self.press(h.VK_ESCAPE)
        self.send.assert_not_called()

    def test_english_minus_skips_full_width_conversion(self):
        self.c.page.symbol_output.return_value = "－"
        self.press(0xA1)
        self.press(0xA1, msg=h.WM_KEYUP)
        self.assertFalse(self.press(65))
        self.assertFalse(self.press(0xBD))
        self.c.page.symbol_output.assert_not_called()
        self.assertIsNone(self.c.english_at)
        self.assertFalse(self.press(65))
        self.c.page.english_mode.toggle()
        self.ni()

    def test_send_failure(self):
        self.ni()
        self.send.return_value = False
        with patch.object(h, "QApplication"), self.assertLogs(level="WARNING"):
            self.press(50)
        self.send.assert_called_once_with("尼")
        self.c.page.engine.learn.assert_not_called()
        self.c.page.external_commit.assert_not_called()

    def test_no_eng_keeps_current_layout(self):
        layout = self.c.layout
        self.api.GetKeyboardLayoutList.return_value = 0
        layout.start()
        self.assertTrue(layout.ensure())
        self.ni()
        self.c._check_layout()
        self.assertEqual(self.c.code, "ni")
        layout.restore()
        self.api.PostMessageW.assert_not_called()

    def test_unresponsive_layout_falls_back(self):
        layout = self.c.layout
        layout.us = 9
        layout.target = Mock(return_value=((12, 31), 42, 4))
        with patch.object(h, "monotonic", side_effect=[1, 1.2, 1.6]):
            self.assertFalse(layout.ensure())
            self.assertFalse(layout.ensure())
            self.assertTrue(layout.ensure())
        self.api.PostMessageW.assert_called_once()

    def test_layout_restore(self):
        layout = self.c.layout
        layout.us = 9
        layout.target = Mock(return_value=((12, 31), 42, 4))
        self.assertFalse(layout.ensure())
        self.api.PostMessageW.assert_called_once_with(42, 0x50, 0, 9)
        layout.target.return_value = ((12, 31), 43, 9)
        self.assertTrue(layout.ensure())
        def thread(hwnd, ptr):
            ptr._obj.value = 31
            return 12
        self.api.GetWindowThreadProcessId.side_effect = thread
        self.api.GetKeyboardLayout.return_value = 9
        layout.restore()
        self.api.PostMessageW.assert_called_with(43, 0x50, 0, 4)
        self.assertFalse(layout.saved)

