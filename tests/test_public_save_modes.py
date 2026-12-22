import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication
from utils import app_paths as paths
from utils import user_prefs
from pages import settings_section as settings


class SaveModes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.prefs = user_prefs.default_prefs()

    def test_flat_and_grouped_restart(self):
        for mode, names in (("flat", set()), ("grouped", {"Image", "Audio", "Video", "Gallery"})):
            self.prefs["save_folder_mode"] = mode
            paths.apply_public_save_base(self.prefs, str(self.base), mkdir=True)
            self.assertEqual({p.name for p in self.base.iterdir()}, names)
            self.assertFalse(paths.migrate_video_other_subdir(self.prefs))
            self.assertFalse(paths.sync_gallery_eh_save_path(self.prefs))
            for sec, key, _, _ in paths.PUBLIC_SAVE_SUBDIRS:
                target = Path(paths._pref_save_path(self.prefs, sec, key))
                self.assertEqual(target, self.base if not names else self.base / paths._SAVE_GROUPS[sec])
            with patch.object(paths, "_read_user_prefs_early", return_value=self.prefs):
                self.assertEqual(Path(paths.voice_clone_dir()), self.base / ("Audio" if names else ""))
                self.assertEqual(Path(paths.gallery_eh_public_save_path()), self.base / ("Gallery" if names else ""))

    def test_switch_preserves_files_and_custom_names(self):
        key = paths.subdir_storage_key("video", "other")
        self.prefs["save_subdir_names"] = {key: "Movies"}
        for mode in ("separate", "flat", "grouped", "separate"):
            self.prefs["save_folder_mode"] = mode
            paths.apply_public_save_base(self.prefs, str(self.base), mkdir=True)
            marker = self.base / "Movies" / "old.txt"
            if mode == "separate":
                self.assertEqual(Path(self.prefs["video"]["other"]["save_path"]), marker.parent)
                marker.touch()
            self.assertTrue(marker.exists())

    def test_first_run_and_existing_settings(self):
        self.assertTrue(paths.needs_public_save_setup(self.prefs))
        self.prefs["save_path_base"] = paths.this_machine_downloads_dir()
        self.assertTrue(paths.needs_public_save_setup(self.prefs))
        self.prefs["save_path_base"] = self.base.as_posix()
        self.assertFalse(paths.needs_public_save_setup(self.prefs))
        self.prefs["save_setup_host"] = {"computer": "previous"}
        self.assertTrue(paths.needs_public_save_setup(self.prefs))
        self.prefs["save_setup_host"] = paths.current_save_host()
        self.assertFalse(paths.needs_public_save_setup(self.prefs))

    def test_settings_card(self):
        widget = settings.SettingsSection()
        self.addCleanup(widget.close)
        widget._mw = Mock(_user_prefs=self.prefs)
        with patch.object(user_prefs, "save_user_prefs", return_value=True) as save:
            widget._load_save_path(self.prefs)
            self.assertIsNone(widget.save_choices.checkedButton())
            self.assertTrue(widget.save_names.isHidden())
            widget.save_edit.setText(self.base.as_posix())
            widget.save_edit.setModified(True)
            widget._finish_path_edit()
            save.assert_not_called()
            for mode, count in (("flat", 0), ("grouped", 4)):
                widget.save_buttons[mode].click()
                self.assertEqual(len(list(self.base.iterdir())), count)
                self.assertEqual(self.prefs["save_folder_mode"], mode)
                self.assertFalse(paths.needs_public_save_setup(self.prefs))
                widget._load_save_path(self.prefs)
                self.assertTrue(widget.save_buttons[mode].isChecked())
                self.assertEqual(widget.save_edit.text(), self.base.as_posix())
            self.assertEqual(save.call_count, 2)

    def test_edit_group_names(self):
        widget = settings.SettingsSection()
        self.addCleanup(widget.close)
        widget._mw = Mock(_user_prefs=self.prefs)
        self.prefs["save_path_base"] = self.base.as_posix()
        widget._load_save_path(self.prefs)
        with patch.object(user_prefs, "save_user_prefs", return_value=True) as save:
            widget.save_buttons["grouped"].click()
            self.assertFalse(widget.group_panel.isHidden())
            self.assertEqual(len(widget.group_edits), 4)
            marker = self.base / "Video" / "old.txt"
            marker.touch()
            def change(field, name):
                field.setText(name)
                field.setModified(True)
                field.editingFinished.emit()
            for group, field in widget.group_edits.items():
                change(field, "我的" + group)
                self.assertTrue((self.base / ("我的" + group)).is_dir())
            self.assertTrue(marker.exists())
            self.assertEqual(save.call_count, 5)
            for bad in ("", "..", "A/B", "CON", "我的image"):
                change(widget.group_edits["Video"], bad)
                self.assertEqual(widget.group_edits["Video"].text(), "我的Video")
            self.assertEqual(save.call_count, 5)
            widget.save_buttons["flat"].click()
            self.assertFalse(widget.group_panel.isHidden())
            self.assertFalse(widget.group_panel.isEnabled())
            widget._load_save_path(self.prefs)
            widget.save_buttons["grouped"].click()
            for sec, key, _, _ in paths.PUBLIC_SAVE_SUBDIRS:
                target = self.base / ("我的" + paths._SAVE_GROUPS[sec])
                self.assertEqual(Path(paths._pref_save_path(self.prefs, sec, key)), target)
            self.assertFalse(paths.migrate_video_other_subdir(self.prefs))
            self.assertFalse(paths.sync_gallery_eh_save_path(self.prefs))

    def test_save_mode_geometry_is_stable(self):
        widget = settings.SettingsSection()
        self.addCleanup(widget.close)
        widget._mw = Mock(_user_prefs=self.prefs)
        widget._load_save_path(self.prefs)
        widget.save_edit.setText(self.base.as_posix())
        card = widget.take_public_save_card()
        card.setParent(None)
        self.addCleanup(card.close)
        card.setFixedWidth(350)
        card.show()
        def geometry():
            self.app.processEvents()
            return (card.layout().sizeHint(), widget.group_panel.geometry(),
                    [field.geometry() for field in widget.group_edits.values()])
        initial = geometry()
        with patch.object(user_prefs, "save_user_prefs", return_value=True):
            for mode in ("flat", "grouped", "flat", "grouped"):
                widget.save_buttons[mode].click()
                self.assertEqual(geometry(), initial)
                for field in widget.group_edits.values():
                    self.assertTrue(field.isVisible())
                    self.assertEqual(field.isEnabled(), mode == "grouped")
