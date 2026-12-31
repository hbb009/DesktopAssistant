import unittest
from unittest.mock import Mock, patch

from pages.hotkey_settings import Capture, HotkeySettings
from PyQt5.QtWidgets import QApplication
from utils import hotkey_map as keys


class BindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        saved = keys.current.copy()
        self.addCleanup(lambda: keys.current.update(saved))
        self.addCleanup(keys.current.clear)
        keys.load({})

    def test_key_codes(self):
        self.assertEqual(keys.decode("Ctrl+Alt+A"), (65, 0x4003))
        for key in list(keys.DEFAULT.values()) + ["Ctrl+Shift+Num4", "Alt+Win+J"]:
            if key:
                vk, bits = keys.decode(key)
                self.assertEqual(keys.compose(bits, vk), key)
        for key in ("F", "A", "Alt+1", "Alt+F4", "Ctrl+C", "Ctrl+Alt+Alt+A"):
            with self.assertRaises(ValueError):
                keys.decode(key)

    def test_migration_and_explicit_unbind(self):
        keys.load({"screenshot": {"hotkey_mod": "Shift", "hotkey_key": "X"}})
        self.assertEqual(keys.current["shot"], "Shift+X")
        keys.load({"ui": {"hotkeys": {"shot": "", "text": "Ctrl+Alt+A", "folder": "oops"}}})
        fn = Mock(return_value=(True, 0))
        self.assertEqual(keys.register(fn, 12, "shot"), (False, 0))
        fn.assert_not_called()
        keys.register(fn, 12, "text")
        fn.assert_called_once_with(12, 65, 0x4003)
        self.assertEqual(keys.current["folder"], "F9")

    def test_capture(self):
        dlg = Capture(None)
        dlg.read(3, 65)
        self.assertEqual(dlg.key, "Ctrl+Alt+A")
        dlg.read(0, 65)
        self.assertFalse(dlg.ok.isEnabled())
        dlg.deleteLater()

    def editor(self):
        p = HotkeySettings()
        self.addCleanup(p.deleteLater)
        p.host = Mock()
        p.host.is_silent_copy_enabled.return_value = True
        p.manager = Mock()
        p.host._side_order = ["download", "fast", "paste"]
        state = {s: keys.DEFAULT.get(s, "") for a in keys.DEFAULT for s in keys.slots(a)}
        p.manager.snapshot.side_effect = state.copy

        def apply(data, enabled):
            state.update(data)
            p.host.is_silent_copy_enabled.return_value = enabled

        p.manager.apply.side_effect = apply
        p.manager.rules.return_value = {}
        p.manager.status.return_value = {}
        p.reload()
        return p

    def test_jump_and_return(self):
        p = self.editor()
        self.assertTrue(p.return_btn.isHidden())
        p.unbound.setChecked(True)
        p.focus_action("folder", "fast", "速存图文")
        self.assertFalse(p.unbound.isChecked())
        self.assertEqual(p.selected, "folder")
        self.assertFalse(p.return_btn.isHidden())
        p.return_btn.click()
        p.host.return_from_shortcuts.assert_called_once_with("fast")
        p.clear_origin()
        self.assertTrue(p.return_btn.isHidden())
        self.assertIsNone(p.origin)

    def test_edit_and_undo(self):
        p = self.editor()
        self.assertEqual(len(p.buttons), len(keys.DEFAULT.keys() - {"silent"}) * 3)
        self.assertFalse(any(a.startswith("page:") for a in p.data))
        from PyQt5.QtWidgets import QMessageBox
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            p.assign("text", "F6")
            self.assertEqual(p.data["text"], "F4")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            p.assign("text", "F6")
        self.assertEqual(p.data["record"], "F4")
        p.back()
        self.assertEqual(p.data["record"], "F6")
        p.clear_buttons["text"].click()
        p.unbound.setChecked(True)
        self.assertTrue(p.rows["shot"][0].isHidden())
        self.assertFalse(p.rows["text"][0].isHidden())
        p.unbound.setChecked(False)
        p.back()
        self.assertEqual(p.manager.apply.call_count, 4)
        self.assertEqual(p.manager.snapshot()["text"], "F4")

    def test_selection_and_headers(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QPushButton

        p = self.editor()
        self.assertEqual(list(p.groups)[:3], ["download", "fast", "paste"])
        self.assertTrue(p.groups["fast"][0].testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(p.groups["download"][3], ["record"])
        self.assertFalse(p.capture_btn.isEnabled())
        QTest.mouseClick(p.rows["text"][0], Qt.LeftButton)
        self.assertTrue(p.capture_btn.isEnabled())
        self.assertTrue(p.rows["text"][0].property("active"))
        self.assertIs(p.capture_btn.parentWidget(), p.upper)
        self.assertFalse(hasattr(p, "search"))
        p.unbound.setChecked(True)
        self.assertFalse(p.capture_btn.isEnabled())
        self.assertTrue(p.groups["fast"][0].isHidden())
        self.assertFalse(any(b.text() == "应用更改" for b in p.findChildren(QPushButton)))
        self.assertFalse(p.undo.icon().isNull())
        self.assertTrue(p.retry_btn.isHidden())

    def test_conflict_reverts_without_history(self):
        p = self.editor()
        p.manager.apply.side_effect = RuntimeError("占用")
        p.assign("text", "F10")
        self.assertEqual(p.data["text"], "F4")
        self.assertFalse(p.history)
        self.assertIn("占用", p.info.text())
        p.status["text"] = False
        p.refresh()
        self.assertFalse(p.retry_btn.isHidden())

    def test_split_and_compact(self):
        p = self.editor()

        def labels(a):
            return [p.buttons[s].text() for s in p.cells(a)]

        self.assertEqual(labels("paste1"), ["Ctrl", "Alt", "1"])
        self.assertEqual(labels("shot"), ["Alt", "A", "＋"])
        self.assertEqual(labels("text"), ["F4", "＋", "＋"])
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        QTest.mouseClick(p.buttons["paste1@2"], Qt.RightButton)
        self.assertEqual(labels("paste1"), ["Ctrl", "Alt", "1"])
        p.manager.apply.assert_not_called()
        p.clear_buttons["paste1"].click()
        self.assertEqual(labels("paste1"), ["＋"] * 3)
        self.assertFalse(p.clear_buttons["paste1"].isEnabled())
        self.assertEqual(p.manager.snapshot()["paste1"], "")
        p.back()
        self.assertEqual(labels("paste1"), ["Ctrl", "Alt", "1"])
        p.clear_buttons["text"].click()
        p.assign("text@3", "1")
        p.assign("text@3", "A")
        p.assign("text@3", "Ctrl")
        self.assertEqual(labels("text"), ["Ctrl", "A", "1"])

    def test_remove_color(self):
        keys.load(
            {
                "ui": {
                    "hotkeys": {"color": "F10", "color#2": "F11"},
                    "hotkey_chords": {"color": "Ctrl+J+2"},
                }
            }
        )
        self.assertNotIn("color", keys.current)
        self.assertNotIn("color#2", keys.current)
        self.assertNotIn("color", keys.chords)
        self.assertNotIn("color", self.editor().rows)

    def test_switch_mirroring(self):
        from PyQt5.QtWidgets import QCheckBox
        from ui_main import SideToggleSwitch

        p = self.editor()
        p.host.led_shot = SideToggleSwitch()
        p.host.led_region_rec = SideToggleSwitch()
        p.host.led_quick = SideToggleSwitch()
        p.host.page_paste.btn_assist_watch = QCheckBox()
        p.reload()
        p.host.led_shot.setChecked(True)
        self.assertTrue(p.switches["shot"].isChecked())
        p.switches["shot"].click()
        self.assertFalse(p.host.led_shot.isChecked())
        self.assertEqual(set(p.switches), {"shot", "quick"})
        self.assertNotIn("silent", p.rows)
        p.switches["quick"].click()
        p.host._quick_system.toggle.assert_called_once_with()

    def test_single_key_clear(self):
        p = self.editor()
        p.select_action("paste1")
        p.buttons["paste1@2"].click()
        self.assertEqual(p.manager.snapshot()["paste1"], "Ctrl+1")
        self.assertEqual(p.buttons["paste1@2"].text(), "1")
        p.back()
        self.assertEqual(p.data["paste1"], "Ctrl+Alt+1")
        p.select_action("folder")
        p.buttons["folder"].click()
        self.assertEqual(p.manager.snapshot()["folder"], "")
        self.assertIn("清除", p.help_text.text())

    def test_clear_main_key_releases_binding(self):
        p = self.editor()
        p.select_action("paste1")
        p.buttons["paste1@3"].click()
        self.assertEqual(p.manager.snapshot()["paste1"], "")
        self.assertEqual(p.data["paste1"], "Ctrl+Alt")
        next(b for b in p.board if b.code == "8").click()
        self.assertEqual(p.manager.snapshot()["paste1"], "Ctrl+Alt+8")

    def test_digit_keeps_binding(self):
        p = self.editor()
        p.select_action("folder")
        for key in ("5", "A"):
            next(b for b in p.board if b.code == key).click()
            self.assertEqual(p.data["folder"], "F9")
            self.assertFalse(p.buttons["folder"].property("failed"))
            self.assertIn("Ctrl", p.info.text())
        p.manager.apply.assert_not_called()
        for key in ("Ctrl", "5"):
            next(b for b in p.board if b.code == key).click()
        self.assertEqual(p.manager.snapshot()["folder"], "Ctrl+5")

    def test_row_click_restores_folder_shortcut(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QPushButton

        p = self.editor()
        QTest.mouseClick(p.clear_buttons["folder"], Qt.LeftButton)
        self.assertEqual(p.manager.snapshot()["folder"], "")
        QTest.mouseClick(p.rows["folder"][0], Qt.LeftButton)
        f9 = next(b for b in p.board if b.code == "F9")
        QTest.mouseClick(f9, Qt.LeftButton)
        self.assertEqual(p.data["folder"], "F9")
        self.assertEqual(p.manager.snapshot()["folder"], "F9")
        self.assertEqual(p.pending, "")
        self.assertEqual(p.buttons["folder"].text(), "F9")
        self.assertTrue(p.clear_buttons["folder"].isEnabled())
        p.undo.click()
        self.assertEqual(p.manager.snapshot()["folder"], "")
        self.assertFalse(any(b.text() in ("清除选择", "恢复默认") for b in p.findChildren(QPushButton)))

    def test_row_vs_cell_selection(self):
        p = self.editor()

        def tap(code):
            next(b for b in p.board if b.code == code).click()

        p.select_action("paste1")
        tap("F10")
        self.assertEqual(p.manager.snapshot()["paste1"], "F10")
        tap("Ctrl")
        tap("Alt")
        tap("J")
        self.assertEqual(p.manager.snapshot()["paste1"], "Ctrl+Alt+J")
        p.buttons["paste1@3"].click()
        tap("K")
        self.assertEqual(p.manager.snapshot()["paste1"], "Ctrl+Alt+K")
        p.cancel()
        tap("F11")
        p.select_action("folder")
        self.assertEqual(p.manager.snapshot()["folder"], "F11")

    def test_board_input(self):
        p = self.editor()

        def tap(code):
            next(b for b in p.board if b.code == code).click()

        p.buttons["text"].click()
        tap("Ctrl")
        p.manager.apply.assert_not_called()
        tap("Alt")
        tap("J")
        self.assertEqual(p.data["text"], "Ctrl+Alt+J")
        self.assertEqual([p.buttons[s].text() for s in p.cells("text")], ["Ctrl", "Alt", "J"])
        p.clear_buttons["text"].click()
        self.assertEqual(p.data["text"], "")
        p.undo.click()
        self.assertEqual(p.manager.snapshot()["text"], "Ctrl+Alt+J")

    def test_special_combinations(self):
        self.assertEqual(keys.ordered(["5", "A", "F2"]), "F2+A+5")
        self.assertEqual(keys.ordered(["K", "Alt", "Ctrl"]), "Ctrl+Alt+K")
        for k in ("Ctrl+A+1", "F2+A+5", "Ctrl+Alt+J", "F5"):
            keys.validate(k)
        for k in ("Ctrl", "Ctrl+Alt", "A+3", "Ctrl+A+J", "Alt+Ctrl+F3", "Ctrl+Alt+Shift+K"):
            with self.assertRaises(ValueError):
                keys.validate(k)

    def test_slots_migration(self):
        keys.load(
            {
                "ui": {
                    "hotkeys": {
                        "text": "F2",
                        "text#3": "Ctrl+Alt+J",
                        "rule:x#2": "F10",
                        "page:fast": "F3",
                    }
                }
            }
        )
        self.assertEqual(keys.current["text#3"], "Ctrl+Alt+J")
        self.assertEqual(keys.current["rule:x#2"], "F10")
        self.assertNotIn("page:fast", keys.current)
        self.assertEqual(keys.decode("Ctrl+Alt+Space"), (32, 0x4003))
        self.assertEqual(keys.decode("Ctrl+;"), (186, 0x4002))
