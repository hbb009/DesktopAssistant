"""文件操作仅使用临时目录，快捷键注册使用模拟接口。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QPoint
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication
from pages import page_custom_keys as keys


class RuleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.file = self.source / "Photo.JPG"
        self.file.write_bytes(b"photo")
        self.dest = self.root / "output"
        self.dest.mkdir()

    def test_conditions_and_older_settings(self):
        rule = keys.rule_from_json(dict(extensions=".jpg，png", name_contains="photo",
                                       under_folder=str(self.source), dest=str(self.dest)))
        self.assertEqual(rule["condition"], "filter")
        self.assertEqual(rule["dests"], [str(self.dest)])
        self.assertTrue(keys.path_matches(str(self.file), rule))
        rule["extensions"] = "txt"
        self.assertFalse(keys.path_matches(str(self.file), rule))
        rule["condition"] = "none"
        rule["under_folder"] = str(self.root / "missing")
        self.assertTrue(keys.path_matches(str(self.file), rule))

    def test_copy_does_not_overwrite(self):
        existing = self.dest / self.file.name
        existing.write_bytes(b"old")
        rule = dict(dest=str(self.dest), source="clipboard", condition="none", extensions="txt")
        collect = Mock(return_value=([str(self.file), str(self.file)], ""))
        self.assertEqual(keys.run_rule(rule, collect)[2:], (1, 0, 0))
        collect.assert_called_once_with("clipboard")
        self.assertTrue(self.file.exists())
        self.assertEqual(existing.read_bytes(), b"old")
        self.assertEqual((self.dest / "Photo (1).JPG").read_bytes(), b"photo")

    def test_move_only_to_selected_destination(self):
        rule = dict(dest=str(self.dest), dests=[str(self.root), str(self.dest)], action="move")
        self.assertEqual(keys.run_rule(rule, lambda _: ([self.file], ""))[2:], (1, 0, 0))
        self.assertFalse(self.file.exists())
        self.assertTrue((self.dest / self.file.name).is_file())
        self.assertFalse((self.root / self.file.name).exists())

    def test_nested_and_recursive_destinations(self):
        self.assertEqual(keys.prune_nested([self.file, self.source]), [str(self.source)])
        result = keys.execute_transfers([self.source], str(self.source), "move")
        self.assertEqual(result["skip"], 1)
        self.assertTrue(self.file.exists())

    @staticmethod
    def explorer_window(tab, paths, hwnd=10):
        window = Mock(HWND=hwnd, FullName="explorer.exe", tab=tab)
        items = window.Document.SelectedItems.return_value
        items.Count = len(paths)
        items.Item.side_effect = lambda index: Mock(Path=str(paths[index]))
        return window

    def test_move_only_from_active_explorer_tab(self):
        other = self.source / "other.jpg"
        other.write_bytes(b"untouched")
        background = self.explorer_window(1, [other])
        active = self.explorer_window(2, [self.file])
        gui = Mock()
        gui.GetForegroundWindow.return_value = 10
        gui.FindWindowEx.side_effect = lambda hwnd, prev, *_: 2 if not prev else 1
        def collect(_):
            return keys._read_explorer_view([background, active], gui, (10, 2, True))
        with patch.object(keys, "_tab_handle", side_effect=lambda w: w.tab):
            result = keys.run_rule(dict(action="move", dest=str(self.dest)), collect)
        self.assertEqual(result[2:], (1, 0, 0))
        self.assertTrue((self.dest / self.file.name).is_file())
        self.assertTrue(other.is_file())
        background.Document.SelectedItems.assert_not_called()

    def test_empty_or_unresolved_tab_never_uses_background(self):
        hidden = self.explorer_window(1, [self.file])
        empty = self.explorer_window(2, [])
        gui = Mock()
        gui.GetForegroundWindow.return_value = 10
        gui.FindWindowEx.side_effect = lambda hwnd, prev, *_: 2 if not prev else 1
        with patch.object(keys, "_tab_handle", side_effect=lambda w: w.tab):
            self.assertEqual(keys._read_explorer_view([hidden, empty], gui, (10, 2, True))[0], [])
            self.assertEqual(keys._read_explorer_view([hidden], gui, (10, 2, True))[0], [])
        hidden.Document.SelectedItems.assert_not_called()

    def test_single_view_and_focus_change(self):
        gui = Mock()
        gui.GetForegroundWindow.return_value = 10
        gui.FindWindowEx.return_value = 0
        windows = [self.explorer_window(0, [self.file])]
        self.assertEqual(keys._read_explorer_view(windows, gui, (10, 0, False))[0],
                         [str(self.file)])
        gui.GetForegroundWindow.return_value = 11
        self.assertEqual(keys._read_explorer_view(windows, gui, (10, 0, False))[0], [])

    def test_conflicts(self):
        self.assertTrue(keys.reserved_reason(["alt"], 0x73))
        rule = dict(id="old", mods=["ctrl"], vk=0x70)
        self.assertTrue(keys.combo_taken([rule], "new", ["ctrl"], 0x70))
        self.assertFalse(keys.combo_taken([rule], "old", ["ctrl"], 0x70))


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        for name in ("register_hotkey", "unregister_hotkey"):
            mock = patch.object(keys, name, return_value=True)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.page = p = keys.PageCustomKeys()
        self.addCleanup(p.deleteLater)
        self.addCleanup(p.shutdown)
        p.apply_settings({})
        p._add()

    def bind_rule(self, vk, mods=()):
        from utils.hotkey_manager import HotkeyManager
        p = self.page
        host = Mock(page_custom_keys=p, _user_prefs={})
        with patch.object(keys.hkmap, "NativeActions"):
            manager = HotkeyManager(host)
        manager.rebind = p._rebind
        current = keys.hkmap.current.copy()
        chords = keys.hkmap.chords.copy()
        self.addCleanup(keys.hkmap.current.update, current)
        self.addCleanup(keys.hkmap.current.clear)
        self.addCleanup(keys.hkmap.chords.update, chords)
        self.addCleanup(keys.hkmap.chords.clear)
        data = manager.snapshot()
        data["rule:" + p._current()["id"]] = keys.hkmap.compose(keys.mods_to_bits(mods), vk) if vk else ""
        manager.install(data, False)

    def test_deselect_rule_without_disabling_hotkey(self):
        p = self.page
        p.setAttribute(keys.Qt.WA_DontShowOnScreen)
        p.resize(684, 720)
        p.show()
        self.addCleanup(p.hide)
        self.app.processEvents()
        self.bind_rule(0x71)
        data = p.export_settings()
        view = p.rules.viewport()
        row = p.rules.visualItemRect(p.rules.item(0))
        blank = view.rect().center()
        self.assertIsNone(p.rules.itemAt(blank))
        for pos in (QPoint(row.left() + 34, row.center().y()), blank):
            QTest.mouseClick(view, keys.Qt.LeftButton, pos=pos)
            self.assertEqual(p.rules.currentRow(), -1)
            self.assertFalse(p.rules.selectedItems())
            self.assertIsNone(p._current())
            self.assertFalse(p.rule_on.isEnabled())
            self.assertEqual(p.export_settings(), data)
            self.assertEqual(p.hotkey_inventory()[0]["state"], "ok")
            QTest.mouseClick(view, keys.Qt.LeftButton, pos=QPoint(row.left() + 34, row.center().y()))
            self.assertEqual(p._current()["id"], data["rules"][0]["id"])
        QTest.mouseClick(view, keys.Qt.LeftButton, pos=QPoint(row.left() + 34, row.center().y()))
        QTest.mouseDClick(view, keys.Qt.LeftButton, pos=QPoint(row.left() + 34, row.center().y()))
        self.assertEqual(self.editor().selectedText(), data["rules"][0]["name"])

    def editor(self):
        self.app.processEvents()
        return next(e for e in self.page.rules.findChildren(keys.QLineEdit) if e.isVisible())

    def show_page(self):
        self.page.setAttribute(keys.Qt.WA_DontShowOnScreen)
        self.page.resize(684, 720)
        self.page.show()
        QApplication.setActiveWindow(self.page)
        self.addCleanup(self.page.hide)
        self.app.processEvents()

    def test_inline_create_edit_and_delete(self):
        from PyQt5.QtGui import QInputMethodEvent
        p = self.page
        p.apply_settings({})
        self.show_page()
        QTest.mouseClick(p.btn_add, keys.Qt.LeftButton)
        edit = self.editor()
        event = QInputMethodEvent()
        event.setCommitString("图片归档")
        self.app.sendEvent(edit, event)
        QTest.keyClick(edit, keys.Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(p._current()["name"], "图片归档")
        p.btn_add.click()
        edit = self.editor()
        QTest.keyClicks(edit, "Videos")
        QTest.keyClick(edit, keys.Qt.Key_Return)
        self.app.processEvents()
        data = p.export_settings()
        self.assertEqual([r["name"] for r in data["rules"]], ["图片归档", "Videos"])
        p.apply_settings(data)
        p.rules.setCurrentRow(1)
        row = p.rules.visualItemRect(p.rules.item(0))
        QTest.mouseClick(p.rules.viewport(), keys.Qt.LeftButton, pos=keys._delete_rect(row).center())
        self.assertEqual(p.rules.count(), 1)
        self.assertEqual(p._current()["name"], "Videos")
        self.assertEqual(p._current()["id"], data["rules"][1]["id"])
        QTest.mouseClick(p.rules.viewport(), keys.Qt.LeftButton, pos=keys._delete_rect(row).center())
        self.assertEqual(p.rules.count(), 0)
        self.assertIsNone(p._current())

    def test_editor_link_and_switch(self):
        p = self.page
        self.assertFalse(hasattr(p, "key_group"))
        p.edit_shortcut = Mock()
        p.hk_link.click()
        p.edit_shortcut.assert_called_once_with("rule:" + p._current()["id"])
        self.bind_rule(0x71)
        self.assertEqual(p._current()["vk"], 0x71)
        self.bind_rule(0x71, ["ctrl"])
        self.assertEqual(p._current()["mods"], ["ctrl"])
        self.assertEqual(p.hotkey_inventory()[0]["state"], "ok")
        p.rule_on.setChecked(False)
        self.assertEqual(p.hotkey_inventory()[0]["state"], "off")
        self.unregister_hotkey.assert_called()
        p.rule_on.setChecked(True)
        self.bind_rule(0)
        self.assertEqual(p._current()["vk"], 0)

    def test_switch_and_legacy_file_copy(self):
        p = self.page
        self.assertFalse(p._condition_card.isEnabled())
        self.assertTrue(p.dests.isHidden())
        p.act_move.click()
        p._add_dest("target")
        p.act_copy.click()
        data = p.export_settings()
        p.apply_settings(data)
        self.assertEqual(p._current()["action"], "copy_text")
        p.act_move.click()
        self.assertEqual(p._current()["dest"], "target")
        self.assertEqual(p._current()["action"], "move")
        data["rules"][0]["action"] = "copy"
        p.apply_settings(data)
        p.cond_filter.click()
        self.assertEqual(p._current()["action"], "copy")
        self.assertFalse(p.legacy_tip.isHidden())

    def test_drop_folders(self):
        from PyQt5.QtCore import QMimeData, QPoint, QPointF, QUrl
        from PyQt5.QtGui import QDragEnterEvent, QDropEvent
        p = self.page
        p.act_move.click()
        with tempfile.TemporaryDirectory() as tmp:
            folders = [Path(tmp) / name for name in ("图片", "视频")]
            for folder in folders:
                folder.mkdir()
            file = Path(tmp) / "test.txt"
            file.touch()
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(f)) for f in [*folders, file, folders[-1]]])
            args = (keys.Qt.CopyAction | keys.Qt.MoveAction, mime, keys.Qt.LeftButton, keys.Qt.NoModifier)
            for event in (QDragEnterEvent(QPoint(3, 3), *args), QDropEvent(QPointF(3, 3), *args)):
                QApplication.sendEvent(p.dests.viewport(), event)
                self.assertTrue(event.isAccepted())
                self.assertEqual(event.dropAction(), keys.Qt.CopyAction)
            self.assertEqual(p._current()["dests"], list(map(str, folders)))
            self.assertEqual(p._current()["dest"], str(folders[-1]))
            self.assertTrue(file.exists())

    def test_f7_copy_text_and_silent_capture(self):
        from utils import selection_capture as capture
        p = self.page
        p._sel_capture = capture.SelectionCapture(p)
        silent = Mock()
        p._sel_capture.captured.connect(silent)
        self.bind_rule(0x76)
        self.assertEqual(p._current()["vk"], 0x76)
        clipboard = Mock()
        clipboard.mimeData.return_value = capture.QMimeData()
        clipboard.text.side_effect = ["before", "选中的文字", "before", "before"]
        with patch.object(capture, "QApplication") as app, patch.object(
                capture, "try_local_selection_text", return_value="选中的文字") as local, patch.object(
                keys, "show_cursor_toast"), patch.object(capture, "restore_mime") as restore:
            app.clipboard.return_value = clipboard
            p._fire(p._current()["id"])
            self.app.processEvents()
            clipboard.setText.assert_called_once_with("选中的文字")
            silent.assert_not_called()
            restore.assert_not_called()
            self.assertFalse(p._running)
            self.assertNotIn("选中的文字", p.log.item(0).text())
            p._sel_capture.start()
            self.app.processEvents()
            silent.assert_called_once_with("选中的文字")
            restore.assert_called_once()
            local.return_value = ""
            p._sel_capture.start(clipboard_done=Mock())
            p._sel_capture._finish_fail("没有选中文本")
            self.assertEqual(restore.call_count, 2)
            clipboard.setText.assert_called_once()

    def test_rules_and_settings(self):
        p = self.page
        dirty = Mock()
        p.set_prefs_dirty_callback(dirty)
        p.act_move.click()
        p._rename(p._selected, "整理图片")
        self.assertTrue(p.cond_none.isChecked())
        self.assertFalse(p.ext.isEnabled())
        p.cond_filter.click()
        self.assertTrue(p.ext.isEnabled())
        p.ext.setText("jpg")
        p._add_dest("first")
        p._add_dest("second")
        p._add_dest("first")
        p.dests.setCurrentRow(1)
        data = p.export_settings()
        self.assertEqual(data["rules"][0]["dest"], "second")
        self.assertEqual(data["rules"][0]["dests"], ["first", "second"])
        p.apply_settings(data)
        self.assertEqual(p.export_settings(), data)
        self.assertEqual(p._current()["name"], "整理图片")
        self.assertTrue(dirty.called)
        p._delete(p._selected)
        self.assertEqual(p.export_settings()["rules"], [])

    def test_compact_layout_and_history(self):
        p = self.page
        p.act_move.click()
        p.setAttribute(keys.Qt.WA_DontShowOnScreen)
        p.resize(684, 720)
        p.show()
        self.addCleanup(p.hide)
        self.app.processEvents()
        self.assertEqual(p._list_card.height(), 355 - 5 * p.rules.sizeHintForRow(0))
        self.assertEqual(p._condition_card.height(), p._list_card.height())
        self.assertGreater(p._condition_card.x(), p._list_card.geometry().right())
        history = p.log.parentWidget()
        self.assertEqual(history.objectName(), "CustomKeysHistory")
        action = p.dests.parentWidget()
        self.assertEqual(history.width(), p._hotkey_card.width())
        self.assertEqual(history.x(), p._hotkey_card.x())
        self.assertEqual(action.y(), p._hotkey_card.y())
        self.assertEqual(action.geometry().bottom(), history.geometry().bottom())
        self.assertEqual(p.btn_dest_remove.x() - p.btn_dest_add.geometry().right() - 1,
                         keys.CARD_TITLE_BODY_GAP)
        for button in (p.btn_dest_add, p.btn_dest_remove):
            self.assertFalse(button.icon().isNull())
            self.assertTrue(button.accessibleName())
        self.assertEqual(history.y() - p._hotkey_card.geometry().bottom() - 1, keys.PAGE_ROW_GAP)
        p.resize(684, 560)
        self.app.processEvents()
        self.assertGreaterEqual(p.rules.viewport().height(), p.rules.sizeHintForRow(0))
        rows = [p.src_clip.parentWidget(), p.ext.parentWidget(), p.contains.parentWidget(),
                p.under.parentWidget().parentWidget()]
        for prev, current in zip(rows, rows[1:]):
            self.assertEqual(current.y() - prev.geometry().bottom() - 1, keys.CARD_TITLE_BODY_GAP)
        self.assertTrue(p._condition_card.rect().contains(rows[-1].geometry()))
        self.assertTrue(p._hotkey_card.rect().contains(p.hk_link.geometry()))

    def test_rename_and_restore_empty_name(self):
        p = self.page
        self.show_page()
        p._rename(p._selected, "图片归档")
        for text, key in (("", keys.Qt.Key_Return), ("取消", keys.Qt.Key_Escape)):
            p.rules.editItem(p.rules.currentItem())
            edit = self.editor()
            self.assertEqual(edit.selectedText(), "图片归档")
            edit.setText(text)
            QTest.keyClick(edit, key)
            self.app.processEvents()
            self.assertEqual(p._current()["name"], "图片归档")
        p.rules.editItem(p.rules.currentItem())
        self.editor().setText("工作文件")
        self.assertTrue(self.editor().hasFocus())
        p.btn_add.setFocus()
        self.assertTrue(p.btn_add.hasFocus())
        self.app.processEvents()
        self.assertEqual(p._current()["name"], "工作文件")
        p.apply_settings(p.export_settings())
        self.assertEqual(p.rules.item(0).data(keys.Qt.UserRole + 2)[0], "工作文件")

    def test_clear_history_keeps_rules_and_layout(self):
        p = self.page
        data = p.export_settings()
        self.assertFalse(p.btn_clear_log.isEnabled())
        for i in range(20):
            p._log_line(str(i))
        self.assertTrue(p.btn_clear_log.isEnabled())
        p.btn_clear_log.click()
        self.assertEqual(p.log.count(), 0)
        self.assertFalse(p.btn_clear_log.isEnabled())
        self.assertEqual(p.export_settings(), data)

    def test_activity_log_limit(self):
        for i in range(50):
            self.page._log_line(str(i))
        self.assertEqual(self.page.log.count(), 40)
        self.assertEqual(self.page.log.item(0).text(), "10")

    def test_sidebar_and_heading(self):
        import ui_main
        from styles import tool_pages, side_nav_icons
        from utils import clock_idle, user_prefs
        self.assertEqual(ui_main._PAGE_LOADERS["custom_keys"],
                         ("pages.page_custom_keys", "PageCustomKeys", "page_custom_keys"))
        self.assertIn("custom_keys", ui_main._HOTKEY_PAGE_KEYS)
        self.assertEqual(clock_idle._PAGE_ATTR["custom_keys"], "page_custom_keys")
        self.assertIn("custom_keys", side_nav_icons._DRAWERS)
        self.assertNotIn("设定快捷键", tool_pages._HEADINGS["custom_keys"])
        self.assertEqual(user_prefs.default_prefs()["custom_keys"], {"enabled": True, "rules": []})
