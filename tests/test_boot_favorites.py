import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QMimeData, QPoint, Qt, QUrl
from PyQt5.QtGui import QDragEnterEvent, QDropEvent
from PyQt5.QtWidgets import QApplication, QPushButton
from pages.page_boot import PageBoot, MIME_BOOT_CARD
from pages.page_marks import PageMarks


class FavoriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.boot = b = PageBoot()
        self.addCleanup(b.close)
        self.marks = PageMarks(store_path=str(self.folder / "marks.json"))
        b.attach_marks(self.marks)
        b.apply_settings({"dirs": [{"path": str(self.folder), "id": "dir", "name": "目录"}],
                          "sites": [{"url": "https://example.org", "id": "old", "name": "原网站"}]})
        b.resize(760, 700)
        b.show()
        self.app.processEvents()

    def drop(self, mime):
        target = self.boot.card_sites["host"]
        for cls in (QDragEnterEvent, QDropEvent):
            event = cls(QPoint(5, 5), Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(target, event)
            self.assertTrue(event.isAccepted())
        self.app.processEvents()

    def test_shared_five_step_undo(self):
        b, m = self.boot, self.marks
        self.assertFalse(b.btn_undo.isEnabled())
        self.assertEqual(b.btn_all.text(), "打开全部")
        self.assertFalse(b.btn_undo.icon().isNull())
        for i in range(6):
            b._append_favorites([{"url": "https://example.com/%s" % i}])
        for _ in range(5):
            b.btn_undo.click()
        self.assertEqual(len(b._sites), 2)
        self.assertFalse(b.btn_undo.isEnabled())
        b._pick("dirs", b._dirs[0])
        self.assertEqual(b.btn_undo.width(), b.btn_undo.height())
        for key in ("btn_rename", "btn_address", "btn_delete"):
            self.assertFalse(hasattr(b, key))
        self.assertFalse(m.detail.ed_name.isReadOnly())
        m.detail.ed_name.setText("已改名")
        m._commit_detail()
        b.tabs.setCurrentWidget(m)
        m._add()
        self.assertFalse(b._inline.isWindow())
        b._inline.ed_url.setText("https://example.net")
        b._inline.ed_name.setText("网站")
        b._inline.accept()
        self.assertIsNone(b._inline)
        self.assertEqual(m.store.bookmark_count(), 1)
        self.assertEqual(len(b._steps), 2)
        from PyQt5.QtTest import QTest
        from pages.page_marks import _remove_rect
        self.app.processEvents()
        rect = m.view.visualRect(m.model.index(0, 0))
        QTest.mouseClick(m.view.viewport(), Qt.LeftButton, pos=_remove_rect(rect).center())
        self.assertEqual(m.store.bookmark_count(), 0)
        b.btn_undo.click()
        self.assertEqual(m.store.bookmark_count(), 1)
        m._undo()
        self.assertEqual(m.store.bookmark_count(), 0)
        b.btn_undo.click()
        self.assertEqual(b._dirs[0]["name"], "目录")
        self.assertFalse(b.btn_undo.isEnabled())

    def test_no_window_for_add_and_file_operations(self):
        from PyQt5.QtWidgets import QLineEdit
        b, m = self.boot, self.marks
        for show in (b._add_app, b._add_dir, m._import, m._export, m._new_folder):
            show()
            self.assertFalse(b._inline.isWindow())
            b._inline.reject()
            self.assertTrue(b.tabs.isVisible())
        b._add_favorite()
        b._inline.findChild(QLineEdit).setText("https://example.net")
        b._inline.accept()
        self.assertEqual(len(b._sites), 2)
        b.card_sites["box"].itemAt(1).widget().findChild(QPushButton, "BootRemove").click()
        self.assertEqual(len(b._sites), 1)
        b.btn_undo.click()
        self.assertEqual(len(b._sites), 2)

    def test_delete_program_and_restore_shortcut(self):
        b = self.boot
        link = self.folder / "app.lnk"
        link.write_bytes(b"test shortcut")
        with patch("pages.page_boot.boot_desk.shortcuts_dir", return_value=str(self.folder)):
            b.apply_settings({"apps": [{"id": "1", "lnk": link.name, "target": str(link)}]})
            b._pick("apps", b._apps[0])
            b.card_apps["box"].itemAt(0).widget().findChild(QPushButton, "BootRemove").click()
            self.assertEqual(b._apps, [])
            self.assertFalse(link.exists())
            b.btn_undo.click()
            self.assertEqual(link.read_bytes(), b"test shortcut")
            self.assertEqual(len(b._apps), 1)

    def test_inline_folder_move_export_import_and_cancel(self):
        from PyQt5.QtWidgets import QLineEdit
        b, m = self.boot, self.marks
        b.tabs.setCurrentWidget(m)
        m._new_folder()
        b._inline.findChild(QLineEdit).setText("分类")
        b._inline.accept()
        folder = m.store.child_folders("")[0]["id"]
        m._save_add("测试", "https://example.net", "")
        ident = m._selected[0]
        m._move()
        self.assertFalse(b._inline.isWindow())
        tree = b._inline.tree
        tree.setCurrentItem(tree.topLevelItem(0).child(0))
        b._inline.accept()
        self.assertEqual(m.store.get(ident)["parent"], folder)
        data = self.folder / "export.json"
        m._export()
        b._inline.findChild(QLineEdit).setText(str(data))
        b._inline.accept()
        self.assertTrue(data.is_file())
        self.assertEqual(len(b._steps), 3)
        m._import()
        b._inline.reject()
        self.assertEqual(len(b._steps), 3)
        for _ in range(3):
            b.btn_undo.click()
        self.assertEqual(m.store.bookmark_count(), 0)
        m._import()
        b._inline.findChild(QLineEdit).setText(str(data))
        b._inline.accept()
        self.assertEqual(m.store.bookmark_count(), 1)
        b.btn_undo.click()
        self.assertEqual(m.store.bookmark_count(), 0)
        self.assertTrue(data.exists())

    def test_local_and_web_shortcuts(self):
        b = self.boot
        doc = self.folder / "说明.txt"
        doc.write_text("test")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(doc)), QUrl("https://example.com"),
                      QUrl.fromLocalFile(str(doc)), QUrl.fromLocalFile(str(self.folder / "test.lnk"))])
        self.drop(mime)
        self.assertEqual(len(b._sites), 4)
        self.assertEqual(b._sites[0]["id"], "old")
        b._pick("sites", b._sites[1])
        detail = self.marks.detail
        self.assertFalse(detail.ed_url.isReadOnly())
        self.assertEqual(detail.ed_url.text(), str(doc))
        detail.ed_name.setText("说明书")
        detail.ed_note.setText("测试")
        data = b.export_settings()
        b.apply_settings(data)
        self.assertEqual(b._sites[1]["note"], "测试")
        self.assertEqual(b._sites[1]["name"], "说明书")
        with patch("pages.page_boot.os.startfile") as launch:
            b._open_site(b._sites[1])
            launch.assert_called_once_with(str(doc))
        b._drop_items([("sites", b._sites[1])])
        self.assertTrue(doc.exists())
        b._pick("sites", b._sites[0])
        self.assertFalse(detail.ed_url.isReadOnly())

    def test_row_delete_does_not_remove_other_selected_items(self):
        b = self.boot
        b._pick("dirs", b._dirs[0])
        b._pick("sites", b._sites[0], multi=True)
        self.assertEqual(len(b._sel), 2)
        b.card_sites["box"].itemAt(0).widget().findChild(QPushButton, "BootRemove").click()
        self.assertEqual(len(b._dirs), 1)
        self.assertEqual(b._sites, [])
        self.assertEqual(b._sel, [("dirs", "dir")])
        b.btn_undo.click()
        self.assertEqual(len(b._sites), 1)

    def test_path_edit_and_row_delete(self):
        b = self.boot
        field = self.marks.detail.ed_url
        target = self.folder / "new"
        target.mkdir()
        b._pick("dirs", b._dirs[0])
        field.setText(str(target))
        field.editingFinished.emit()
        self.assertEqual(b._dirs[0]["path"], str(target))
        field.setText("bad-path")
        field.editingFinished.emit()
        self.assertEqual(field.text(), str(target))
        b.card_dirs["box"].itemAt(0).widget().findChild(QPushButton, "BootRemove").click()
        self.assertEqual(b._dirs, [])
        self.assertTrue(target.is_dir())
        b.btn_undo.click()
        self.assertEqual(b._dirs[0]["path"], str(target))

    def test_edited_app_uses_new_target(self):
        b = self.boot
        link = self.folder / "app.lnk"
        link.touch()
        target = self.folder / "new.exe"
        target.touch()
        with patch("pages.page_boot.boot_desk.shortcuts_dir", return_value=str(self.folder)), \
                patch("pages.page_boot.os.startfile") as launch:
            b.apply_settings({"apps": [{"id": "1", "lnk": link.name, "target": str(link)}]})
            b._pick("apps", b._apps[0])
            self.marks.detail.ed_url.setText(str(target))
            b.apply_settings(b.export_settings())
            b._open_app(b._apps[0])
            b._open_all()
            self.assertEqual([call.args[0] for call in launch.call_args_list], [str(target)] * 2)

    def test_import_sources_share_one_button(self):
        from PyQt5.QtWidgets import QComboBox, QTreeView, QLineEdit
        b, m = self.boot, self.marks
        b.tabs.setCurrentWidget(m)
        with patch.object(m, "_import_chrome") as chrome, patch.object(m, "_import_path") as file:
            m.btn_import.click()
            form = b._inline
            source = form.findChild(QComboBox)
            self.assertEqual(source.currentIndex(), 0)
            source.setCurrentIndex(1)
            self.assertTrue(form.findChild(QTreeView).isHidden())
            chrome.assert_not_called()
            form.accept()
            chrome.assert_called_once_with()
            file.assert_not_called()
            m.btn_import.click()
            path = self.folder / "web.json"
            path.write_text("[]")
            b._inline.findChild(QLineEdit).setText(str(path))
            b._inline.accept()
            file.assert_called_once_with(str(path))

    def test_program_drag_and_reorder(self):
        b = self.boot
        program = self.folder / "sample.exe"
        program.touch()
        b._apps = [dict(id="app", name="示例程序", target=str(program), lnk="sample.lnk")]
        mime = QMimeData()
        mime.setData(MIME_BOOT_CARD, b"apps\tapp")
        with patch("pages.page_boot.boot_desk.shortcut_path", return_value=""):
            self.drop(mime)
            self.assertEqual(b._sites[-1]["path"], str(program))
            self.assertEqual(b._sites[-1]["name"], "示例程序")
            b._apply_reorder("sites", b._sites[-1]["id"], "old", False)
            self.app.processEvents()
            self.assertEqual(b._sites[0]["name"], "示例程序")
            with patch("pages.page_boot.os.startfile") as launch, patch("pages.page_boot.QDesktopServices.openUrl", return_value=True):
                b._open_all()
                self.assertEqual(launch.call_count, 2)
            b._drop_items([("sites", b._sites[0])])
            self.assertTrue(program.exists())
            self.assertEqual(len(b._apps), 1)

    def test_copy_from_sections_and_scroll_list(self):
        b = self.boot
        mime = QMimeData()
        mime.setData(MIME_BOOT_CARD, b"dirs\tdir")
        self.drop(mime)
        self.assertEqual(b._sites[-1]["path"], str(self.folder))
        self.assertEqual(len(b._dirs), 1)
        node = self.marks.store.add_bookmark("", "网站", "https://example.net", "注")
        mime = QMimeData()
        mime.setData("application/x-marks-ids", node["id"].encode())
        self.drop(mime)
        self.assertEqual(b._sites[-1]["name"], "网站")
        self.assertTrue(self.marks.store.get(node["id"]))
        b._append_favorites([{"url": "https://example.org/%d" % i} for i in range(10)])
        self.app.processEvents()
        self.app.processEvents()
        cards = b._host_cards(b.card_sites["host"])
        self.assertEqual(len(cards), len(b._sites))
        self.assertEqual(len({c.x() for c in cards}), 1)
        bar = b.card_sites["scroll"].verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertGreater(bar.value(), 0)
        with patch("pages.page_boot.os.startfile") as launch, patch("pages.page_boot.QDesktopServices.openUrl", return_value=True):
            b._open_all()
            launch.assert_called_once_with(str(self.folder))

