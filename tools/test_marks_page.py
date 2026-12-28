# 网站收藏夹页面冒烟与侧栏图标。收藏库逻辑在 test_marks_store，这里不重复。
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt, QRect
from PyQt5.QtGui import QColor, QFontMetrics, QImage, QKeyEvent, QMouseEvent, QPainter, QTextOption
from PyQt5.QtWidgets import (
    QApplication, QLayout, QWidget, QVBoxLayout, QLabel, QLineEdit, QListView,
    QFrame, QPlainTextEdit, QPushButton, QStyleOptionViewItem,
)

_APP = QApplication.instance() or QApplication([])

from pages.page_marks import PageMarks, _ICON_H, _ICON_W
from styles.side_nav_icons import _DRAWERS, _NAV_COLORS, _raster_nav


class TestMarksPage(unittest.TestCase):
    def test_shared_actions_follow_selected_object(self):
        from unittest.mock import patch
        from pages.page_boot import PageBoot
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        boot = PageBoot()
        self.addCleanup(boot.close)
        marks = PageMarks(store_path=os.path.join(tmp.name, "marks.json"))
        marks.apply_settings({})
        mark = marks.store.add_bookmark("", "示例", "https://example.org/", "")
        boot.attach_marks(marks)
        boot.apply_settings({"dirs": [{"path": tmp.name, "name": "目录甲"}],
                             "sites": [{"name": "常用", "url": "https://example.com"}]})
        boot.resize(820, 610)
        boot.show()
        QApplication.processEvents()
        self.assertEqual([boot.tabs.tabText(i) for i in range(2)], ["开机项", "网站集"])
        self.assertLess(boot.btn_delete.geometry().bottom(), marks.bottom.y())
        self.assertLess(marks.bottom.geometry().bottom(), boot.tabs.y())
        self.assertTrue(boot.card_sites["title"].isVisible())
        self.assertFalse(boot.btn_delete.isEnabled())
        boot._pick("dirs", boot._dirs[0])
        with patch.object(boot, "_open_selected") as opened:
            boot.btn_open_sel.click()
            opened.assert_called_once()
        boot._pick("sites", boot._sites[0], multi=True)
        self.assertFalse(boot.btn_rename.isEnabled())
        self.assertTrue(boot.btn_delete.isEnabled())
        boot.tabs.setCurrentIndex(1)
        self.assertFalse(boot.btn_delete.isEnabled())
        self.assertTrue(marks.btn_delete.isHidden())
        marks._select_ids([mark["id"]])
        with patch.object(marks, "_delete") as delete, patch.object(boot, "_delete_selected") as local:
            boot.btn_delete.click()
            delete.assert_called_once()
            local.assert_not_called()
            boot._pick("sites", boot._sites[0])
            boot.btn_delete.click()
            local.assert_called_once()
            delete.assert_called_once()
        boot._clear_selection()
        marks._select_ids([mark["id"]])
        with patch("pages.page_boot.QApplication") as app:
            boot.btn_address.click()
            app.clipboard.return_value.setText.assert_called_once_with(mark["url"])
        marks.ed_search.setText("不存在的网站")
        marks._apply_search()
        self.assertFalse(boot.btn_delete.isEnabled())
        self.assertFalse(boot.btn_address.isEnabled())

    def test_combined_tabs_selection_and_fields(self):
        from PyQt5.QtTest import QTest
        from pages.page_boot import PageBoot
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        boot = PageBoot()
        self.addCleanup(boot.close)
        marks = PageMarks(store_path=os.path.join(tmp.name, "marks.json"))
        marks.apply_settings({})
        mark = marks.store.add_bookmark("", "网址", "https://example.org/", "网站备注")
        boot.attach_marks(marks)
        boot.apply_settings({"dirs": [{"path": tmp.name, "name": "目录甲"}],
                             "apps": [{"lnk": "a.lnk", "target": "D:/demo.exe"}],
                             "sites": [{"name": "常用", "url": "https://example.com"}]})
        boot.resize(900, 660)
        boot.show()
        QApplication.processEvents()
        self.assertEqual(boot.tabs.count(), 2)
        self.assertIs(boot.tabs.currentWidget(), boot.local)
        detail = marks.detail
        folder = boot.findChild(QFrame, "BootDirCard")
        app = boot.findChild(QFrame, "BootAppTile")
        QTest.mouseClick(folder, Qt.LeftButton)
        self.assertTrue(detail.isVisible())
        self.assertEqual(detail.ed_url.text(), tmp.name)
        self.assertTrue(detail.ed_url.isReadOnly())
        height = marks.bottom.height()
        for window_height in (540, 880):
            boot.resize(900, window_height)
            QApplication.processEvents()
            self.assertEqual(marks.bottom.height(), height)
            self.assertLessEqual(detail.form.height() - detail.row_note.geometry().bottom() - 1, 2)
            self.assertTrue(detail.form.rect().contains(detail.row_note.geometry()))
        detail.ed_note.setText("目录备注")
        QTest.mouseClick(app, Qt.LeftButton)
        self.assertEqual(len(boot._sel), 1)
        self.assertEqual(detail.ed_url.text(), "D:/demo.exe")
        QTest.mouseClick(folder, Qt.LeftButton, Qt.ControlModifier)
        self.assertEqual(len(boot._sel), 2)
        self.assertTrue(detail.form.isHidden())
        QTest.mouseClick(folder, Qt.LeftButton, Qt.ControlModifier)
        self.assertEqual(len(boot._sel), 1)
        detail.ed_note.setText("程序备注")
        boot.tabs.setCurrentIndex(1)
        QApplication.processEvents()
        self.assertFalse(boot._sel)
        self.assertTrue(detail.isVisible())
        marks._select_ids([mark["id"]])
        self.assertFalse(detail.ed_url.isReadOnly())
        self.assertEqual(detail.ed_note.text(), "网站备注")
        QTest.mouseClick(boot.findChild(QFrame, "BootSiteCard"), Qt.LeftButton)
        self.assertFalse(marks._selected)
        self.assertEqual(detail.ed_name.text(), "常用")
        detail.ed_note.setText("常用备注")
        boot.tabs.setCurrentIndex(0)
        saved = boot.export_settings()
        boot.apply_settings(saved)
        for group, text in (("dirs", "目录备注"), ("apps", "程序备注"), ("sites", "常用备注")):
            self.assertEqual(boot.export_settings()[group][0]["note"], text)
        self.assertEqual(marks.store.get(mark["id"])["note"], "网站备注")

    def test_open_note_and_export_do_not_create_file(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "marks.json")
        page = PageMarks(store_path=path)
        page.apply_settings({})
        self.assertEqual(page.path_text(), "根目录")
        self.assertFalse(hasattr(page, "tree"))
        self.assertFalse(os.path.isfile(path))
        self.assertFalse(hasattr(page, "ed_note"))
        self.assertIsNotNone(page.boot_sites_host)
        self.assertEqual(page.view.selectionMode(), QListView.NoSelection)
        self.assertEqual(page.btn_add.property("kind"), "medium")
        self.assertEqual(page.btn_chrome.text(), "Chrome 导入")
        self.assertFalse(hasattr(page, "btn_boot"))
        self.assertEqual(page.btn_open.text(), "打开选中")
        self.assertEqual(page.btn_restore.accessibleName(), "恢复选中")
        self.assertEqual(page.btn_undo.accessibleName(), "撤销")
        self.assertFalse(page.btn_restore.icon().isNull())
        self.assertFalse(page.btn_undo.icon().isNull())
        lay = page.path_bar.lay
        order = [lay.itemAt(i).widget() for i in range(lay.count())]
        self.assertLess(order.index(page.btn_paste), order.index(page.btn_restore))
        self.assertLess(order.index(page.btn_restore), order.index(page.btn_undo))
        self.assertIn("选中一个网站", page.detail.body.toPlainText())
        self.assertIn("border:none", page.detail.body.styleSheet())
        self.assertEqual(page.btn_import.property("kind"), "medium")
        got = page.export_settings()
        self.assertEqual(set(got), {"last_folder", "import_mode", "expanded"})
        self.assertEqual(got["last_folder"], "")
        self.assertEqual(got["import_mode"], "into_current")
        self.assertEqual(got["expanded"], [])
        self.assertFalse(os.path.isfile(path))
        page.store.add_bookmark("", "示例", "example.com/a", "")
        page._refresh()
        self.assertEqual(page.model.rowCount(), 1)
        self.assertTrue(os.path.isfile(path))
        page.reload_from_disk({"last_folder": "missing", "import_mode": "nope", "expanded": ["gone"]})
        self.assertEqual(page.export_settings()["last_folder"], "")
        self.assertEqual(page.export_settings()["import_mode"], "into_current")
        self.assertEqual(page.model.rowCount(), 1)

    def test_folder_and_link_share_one_list(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "marks.json")
        page = PageMarks(store_path=path)
        page.apply_settings({})
        group = page.store.add_folder("", "工作")
        page.store.add_bookmark(group["id"], "示例", "https://example.com/a", "")
        page._refresh()
        self.assertEqual(page.model.rowCount(), 1)
        self.assertEqual(page.model.rows[0]["kind"], "folder")
        self.assertEqual(page.model.rows[0]["title"], "工作")
        page.resize(640, 480)
        page.show()
        QApplication.processEvents()
        page.view.viewport().repaint()
        QApplication.processEvents()
        page._enter(group["id"])
        self.assertEqual(page.path_text(), "根目录 / 工作")
        self.assertEqual(page.model.rowCount(), 1)
        self.assertEqual(page.model.rows[0]["kind"], "bookmark")
        self.assertEqual(page.model.rows[0]["title"], "示例")

    def test_icon_grid_back_up_and_copy(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "marks.json")
        page = PageMarks(store_path=path)
        page.apply_settings({})
        self.assertEqual(page.view.viewMode(), QListView.IconMode)
        # 分组标题「整理」「导入」已在界面调整中移除，改为检查导入、导出按钮。
        self.assertEqual(page.btn_import.text(), "导入")
        self.assertEqual(page.btn_export.text(), "导出")
        self.assertNotIn("收藏", [widget.text() for widget in page.findChildren(QLabel)])
        self.assertEqual(page.btn_back.text(), "回退")
        self.assertEqual(page.btn_up.text(), "向上")
        self.assertEqual(page.btn_copy.text(), "复制")
        self.assertEqual(page.btn_cut.text(), "剪切")
        self.assertEqual(page.btn_paste.text(), "粘贴")
        self.assertFalse(page.btn_up.isEnabled())
        group = page.store.add_folder("", "工作")
        page.store.add_bookmark(group["id"], "示例", "https://example.com/a", "")
        nested = page.store.add_folder(group["id"], "内层")
        page._refresh()
        page._add_selected(group["id"])
        self.assertTrue(page.btn_copy.isEnabled())
        page._copy_items()
        page._paste_items()
        names = [item["title"] for item in page.store.child_folders("")]
        self.assertIn("工作 (2)", names)
        page._enter(group["id"])
        page._enter(nested["id"])
        self.assertEqual(page.path_text(), "根目录 / 工作 / 内层")
        page._go_up()
        self.assertEqual(page.path_text(), "根目录 / 工作")
        page._go_back()
        self.assertEqual(page.path_text(), "根目录 / 工作 / 内层")
        page._go_back()
        page._go_back()
        self.assertEqual(page.path_text(), "根目录")
        self.assertFalse(page.btn_back.isEnabled())

    def test_boot_sites_card_moves_to_marks(self):
        from pages.page_boot import PageBoot
        folder = tempfile.mkdtemp()
        page = PageMarks(store_path=os.path.join(folder, "marks.json"))
        page.apply_settings({})
        boot = PageBoot()
        boot.apply_settings({"sites": [{"id": "s1", "name": "示例", "url": "https://example.com/"}]})
        self.assertFalse(boot.card_sites["card"].isVisible())
        page.show()
        page.adopt_boot_sites(boot)
        QApplication.processEvents()
        card = boot.card_sites["card"]
        self.assertIs(card.parentWidget(), page.boot_sites_host)
        self.assertFalse(card.isHidden())
        tiles = card.findChildren(QFrame, "BootSiteCard")
        self.assertTrue(tiles)
        self.assertEqual(tiles[0].width(), 52)
        self.assertEqual(tiles[0].height(), 52)
        from pages.page_boot import _site_plate_rect
        plate = _site_plate_rect(tiles[0].width(), tiles[0].height())
        self.assertEqual(plate.width(), 52)
        self.assertEqual(plate.height(), 52)
        self.assertEqual(boot.card_sites["box"].horizontalSpacing(), 4)
        self.assertEqual(boot.card_sites["box"].verticalSpacing(), 4)
        glyphs = [
            lab for lab in tiles[0].findChildren(QLabel)
            if lab.width() == 40 and lab.height() == 40
        ]
        self.assertTrue(glyphs)
        self.assertEqual(glyphs[0].text(), "示")
        self.assertNotIn("示例", [lab.text() for lab in tiles[0].findChildren(QLabel)])
        self.assertIn("示例", tiles[0].toolTip())
        self.assertTrue(boot.card_sites["host"].property("bootFlow"))
        self.assertFalse([
            lab for lab in card.findChildren(QLabel)
            if lab.text() == "开机常用" and not lab.isHidden()
        ])
        names = ("添加", "打开选中")
        buttons = []
        for text in names:
            matches = [button for button in card.findChildren(QPushButton) if button.text() == text]
            self.assertEqual(len(matches), 1)
            buttons.append(matches[0])
        self.assertFalse([
            button for button in card.findChildren(QPushButton)
            if button.text() in ("改名", "删除", "打开本组")
        ])
        delete = card.findChild(QPushButton, "BootSiteDelete")
        self.assertIsNotNone(delete)
        self.assertEqual(delete.text(), "")
        self.assertEqual(delete.accessibleName(), "删除")
        self.assertFalse(delete.icon().isNull())
        self.assertEqual(delete.width(), 24)
        self.assertEqual(delete.height(), 24)
        self.assertFalse(delete.isEnabled())
        buttons.append(delete)
        tops = [button.mapTo(card, QPoint(0, 0)).y() for button in buttons]
        self.assertLessEqual(max(tops) - min(tops), 2)
        dirs_open = [
            button for button in boot.card_dirs["card"].findChildren(QPushButton)
            if button.text() == "打开本组"
        ]
        self.assertEqual(len(dirs_open), 1)
        self.assertIsNot(card.parentWidget(), boot)
        tile = tiles[0]
        tile.mousePressEvent(QMouseEvent(
            QEvent.MouseButtonPress, QPointF(8, 8), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
        ))
        self.assertEqual(boot._sel, [("sites", "s1")])
        self.assertTrue(boot.btn_site_delete.isEnabled())
        self.assertEqual(page.detail.item_kind, "boot")
        self.assertEqual(page.detail.ed_name.text(), "示例")
        self.assertEqual(page.detail.ed_url.text(), "https://example.com/")
        self.assertFalse(page.detail.row_note.isHidden())
        self.assertFalse(page.detail.row_url.isHidden())
        page.resize(720, 520)
        QApplication.processEvents()
        self.assertGreater(page.boot_sites_host.width(), 0)
        ratio = page.detail.width() / float(page.boot_sites_host.width())
        self.assertAlmostEqual(ratio, 7.0 / 3.0, delta=0.15)
        self.assertEqual(page.minimumSize().height(), 0)
        self.assertFalse(page.hasHeightForWidth())
        self.assertFalse(page.layout().hasHeightForWidth())
        boot._sel = [("sites", "s1")]
        blank = QMouseEvent(
            QEvent.MouseButtonPress, QPointF(4, 4), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
        )
        host = boot.card_sites["host"]
        boot.eventFilter(tiles[0], blank)
        self.assertEqual(boot._sel, [("sites", "s1")])
        boot.eventFilter(host, blank)
        self.assertEqual(boot._sel, [])
        self.assertEqual(page.detail.item_kind, "")
        self.assertIn("选中一个网站", page.detail.body.toPlainText())
        boot._pick("sites", boot._sites[0])
        page.detail.ed_name.setText("新站")
        page.detail.ed_url.setText("https://example.com/z")
        page._commit_detail()
        self.assertEqual(boot._sites[0]["name"], "新站")
        self.assertEqual(boot._sites[0]["url"], "https://example.com/z")
        self.assertFalse(page.store.can_undo())
        self.assertFalse(any(
            node.get("url") == "https://example.com/z" for node in page.store.nodes.values()
        ))
        page.detail.ed_url.setText("javascript:alert(1)")
        page._commit_detail()
        self.assertEqual(boot._sites[0]["url"], "https://example.com/z")
        self.assertEqual(page.detail.ed_url.text(), "javascript:alert(1)")

    def test_opening_marks_builds_boot_sites(self):
        from pages.page_boot import PageBoot

        class Host(QWidget):
            def __init__(self):
                super().__init__()
                self.page_boot = None

            def _ensure_page(self, key):
                if key != "boot":
                    return None
                if self.page_boot is None:
                    self.page_boot = PageBoot()
                    self.page_boot.setParent(self)
                    self.page_boot.apply_settings({
                        "sites": [{"id": "s1", "name": "示例", "url": "https://example.com/"}],
                    })
                return self.page_boot

        host = Host()
        page = PageMarks(store_path=os.path.join(tempfile.mkdtemp(), "marks.json"))
        page.apply_settings({})
        QVBoxLayout(host).addWidget(page)
        self.assertIsNone(host.page_boot)
        host.resize(800, 700)
        host.show()
        QApplication.processEvents()
        self.assertIsNotNone(host.page_boot)
        card = host.page_boot.card_sites["card"]
        self.assertIs(card.parentWidget(), page.boot_sites_host)
        self.assertFalse(card.isHidden())
        host.close()

    def test_selected_icon_plate_stops_under_title(self):
        folder = tempfile.mkdtemp()
        page = PageMarks(store_path=os.path.join(folder, "marks.json"))
        page.apply_settings({})
        mark = page.store.add_bookmark("", "示例", "https://example.com/a", "")
        page._refresh()
        page._add_selected(mark["id"])
        self.assertLessEqual(_ICON_H, 80)
        image = QImage(_ICON_W, _ICON_H, QImage.Format_ARGB32)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, _ICON_W, _ICON_H)
        option.widget = page.view
        page.view.itemDelegate().paint(painter, option, page.model.index(0, 0))
        painter.end()
        self.assertGreater(image.pixelColor(12, 24).alpha(), 200)
        self.assertEqual(image.pixelColor(_ICON_W // 2, _ICON_H - 2).alpha(), 0)

    def _mouse(self, view, kind, pos, button, buttons, mods=Qt.NoModifier):
        event = QMouseEvent(kind, QPointF(pos), button, buttons, mods)
        if kind == QEvent.MouseButtonPress:
            view.mousePressEvent(event)
        elif kind == QEvent.MouseMove:
            view.mouseMoveEvent(event)
        else:
            view.mouseReleaseEvent(event)

    def test_empty_drag_box_selects_icons(self):
        folder = tempfile.mkdtemp()
        page = PageMarks(store_path=os.path.join(folder, "marks.json"))
        page.apply_settings({})
        first = page.store.add_bookmark("", "甲", "https://example.com/a", "")
        second = page.store.add_bookmark("", "乙", "https://example.com/b", "")
        page._refresh()
        page.resize(720, 520)
        page.show()
        QApplication.processEvents()
        view = page.view
        rects = [view.visualRect(view.model().index(row, 0)) for row in range(2)]
        self.assertGreater(rects[0].width(), 0)
        self.assertGreater(rects[1].width(), 0)
        below = QPoint(8, max(rect.bottom() for rect in rects) + 6)
        self.assertFalse(view.indexAt(below).isValid())
        self._mouse(view, QEvent.MouseButtonPress, below, Qt.LeftButton, Qt.LeftButton)
        self._mouse(view, QEvent.MouseButtonRelease, below, Qt.LeftButton, Qt.NoButton)
        self.assertEqual(page._selected, [])
        cover = QPoint(rects[1].right() - 2, rects[0].top() + 4)
        self._mouse(view, QEvent.MouseButtonPress, below, Qt.LeftButton, Qt.LeftButton)
        self._mouse(view, QEvent.MouseMove, cover, Qt.NoButton, Qt.LeftButton)
        self._mouse(view, QEvent.MouseButtonRelease, cover, Qt.LeftButton, Qt.NoButton)
        self.assertEqual(page._selected, [])
        self._mouse(view, QEvent.MouseButtonPress, below, Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier)
        self._mouse(view, QEvent.MouseMove, cover, Qt.NoButton, Qt.LeftButton, Qt.ControlModifier)
        self.assertIsNotNone(view._band)
        self.assertFalse(view._band.isHidden())
        self._mouse(view, QEvent.MouseButtonRelease, cover, Qt.LeftButton, Qt.NoButton)
        self.assertEqual(page._selected, [first["id"], second["id"]])
        self.assertTrue(view._band.isHidden())
        page._select_ids([first["id"]])
        only_second = QPoint(rects[1].left() + 4, rects[1].bottom() + 6)
        self.assertFalse(view.indexAt(only_second).isValid())
        self._mouse(
            view, QEvent.MouseButtonPress, only_second, Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier,
        )
        self._mouse(
            view, QEvent.MouseMove, rects[1].center(), Qt.NoButton, Qt.LeftButton, Qt.ControlModifier,
        )
        self._mouse(
            view, QEvent.MouseButtonRelease, rects[1].center(), Qt.LeftButton, Qt.NoButton, Qt.ControlModifier,
        )
        self.assertEqual(page._selected, [first["id"], second["id"]])
        page._select_ids([])
        self._mouse(view, QEvent.MouseButtonPress, rects[0].center(), Qt.LeftButton, Qt.LeftButton)
        self.assertIsNone(view._band_origin)
        self._mouse(view, QEvent.MouseButtonRelease, rects[0].center(), Qt.LeftButton, Qt.NoButton)
        self.assertEqual(page._selected, [first["id"]])
        for i, mods, expected in ((1, Qt.NoModifier, [second["id"]]),
                                  (0, Qt.ControlModifier, [second["id"], first["id"]]),
                                  (1, Qt.ControlModifier, [first["id"]]),
                                  (1, Qt.ShiftModifier, [second["id"]])):
            self._mouse(view, QEvent.MouseButtonPress, rects[i].center(), Qt.LeftButton, Qt.LeftButton, mods)
            self._mouse(view, QEvent.MouseButtonRelease, rects[i].center(), Qt.LeftButton, Qt.NoButton, mods)
            self.assertEqual(page._selected, expected)
        page.hide()

    def test_page_height_does_not_follow_width(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "marks.json")
        page = PageMarks(store_path=path)
        page.apply_settings({})
        page.resize(420, 700)
        self.assertFalse(page.hasHeightForWidth())
        self.assertEqual(page.minimumSizeHint().height(), 0)
        self.assertLess(page.lbl_empty.sizeHint().height(), 80)
        self.assertLess(page.layout().minimumSize().height(), 480)
        self.assertEqual(int(page.layout().sizeConstraint()), int(QLayout.SetNoConstraint))
        page.show()
        QApplication.processEvents()
        self.assertEqual(page.minimumSize().height(), 0)
        self.assertFalse(page.layout().hasHeightForWidth())
        page.resize(80, 900)
        QApplication.processEvents()
        self.assertEqual(page.minimumSize().height(), 0)
        self.assertEqual(page.heightForWidth(80), page.sizeHint().height())
        host = QWidget()
        host.setMinimumSize(960, 776)
        lay = QVBoxLayout(host)
        lay.addWidget(page)
        host.resize(960, 1095)
        host.show()
        QApplication.processEvents()
        host.resize(960, 776)
        QApplication.processEvents()
        self.assertEqual(host.height(), 776)
        self.assertEqual(page.minimumSize().height(), 0)
        host.close()
        page.hide()

    def test_reload_missing_file_stays_missing(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "marks.json")
        page = PageMarks(store_path=path)
        page.apply_settings({})
        page.reload_from_disk({})
        page.export_settings()
        self.assertFalse(os.path.isfile(path))

    def test_detail_column_shows_selected_object(self):
        folder = tempfile.mkdtemp()
        page = PageMarks(store_path=os.path.join(folder, "marks.json"))
        page.apply_settings({})
        group = page.store.add_folder("", "工作")
        mark = page.store.add_bookmark(group["id"], "示例", "https://example.com/a", "一条备注")
        page._refresh()
        page._enter(group["id"])
        page._add_selected(mark["id"])
        self.assertIsInstance(page.detail.ed_note, QLineEdit)
        self.assertFalse(hasattr(page.detail, "heading"))
        self.assertFalse(hasattr(page.detail, "lbl_kind"))
        self.assertEqual(page.detail.lbl_name.text(), "名称")
        self.assertEqual(page.detail.lbl_url.text(), "网址")
        self.assertEqual(page.detail.ed_name.text(), "示例")
        self.assertIsInstance(page.detail.ed_url, QPlainTextEdit)
        self.assertEqual(page.detail.ed_url.text(), "https://example.com/a")
        self.assertEqual(page.detail.ed_url.lineWrapMode(), QPlainTextEdit.WidgetWidth)
        self.assertEqual(
            page.detail.ed_url.wordWrapMode(), QTextOption.WrapAtWordBoundaryOrAnywhere,
        )
        self.assertEqual(page.detail.ed_url.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
        option = page.detail.ed_url.document().defaultTextOption()
        self.assertEqual(int(option.alignment() & Qt.AlignHorizontal_Mask), int(Qt.AlignLeft))
        self.assertEqual(option.wrapMode(), QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.assertGreaterEqual(
            page.detail.ed_url.minimumHeight(),
            page.detail.ed_url.fontMetrics().lineSpacing() * 3,
        )
        self.assertFalse(page.detail.ed_url.hasHeightForWidth())
        self.assertEqual(int(page.detail.lbl_url.alignment() & Qt.AlignVertical_Mask), int(Qt.AlignTop))
        self.assertEqual(page.detail.ed_note.text(), "一条备注")
        self.assertFalse(page.detail.row_name.isHidden())
        self.assertFalse(page.detail.row_url.isHidden())
        self.assertFalse(page.detail.row_note.isHidden())
        self.assertIn("工作", page.detail.lbl_place.text())
        self.assertFalse(page.detail.ed_url.isHidden())
        page._go_up()
        page._add_selected(group["id"])
        self.assertEqual(page.detail.ed_name.text(), "工作")
        self.assertIn("1 个网址", page.detail.lbl_extra.text())
        self.assertTrue(page.detail.row_url.isHidden())
        self.assertTrue(page.detail.row_note.isHidden())
        self.assertFalse(page.detail.row_name.isHidden())
        page.resize(720, 520)
        page.show()
        QApplication.processEvents()
        marks_card = page.findChild(QFrame, "MarksList")
        self.assertIsNotNone(marks_card)
        detail_at = page.detail.mapTo(page, QPoint(0, 0))
        sites_at = page.boot_sites_host.mapTo(page, QPoint(0, 0))
        card_at = marks_card.mapTo(page, QPoint(0, marks_card.height()))
        self.assertGreaterEqual(detail_at.y(), card_at.y() - 1)
        self.assertLess(detail_at.x(), sites_at.x())
        self.assertLess(abs(detail_at.y() - sites_at.y()), 8)
        bottom = page.detail.parentWidget().layout()
        self.assertEqual(bottom.stretch(0), 7)
        self.assertEqual(bottom.stretch(1), 3)
        self.assertGreater(page.detail.maximumWidth(), 1000)
        for button in (
            page.btn_add, page.btn_folder, page.btn_rename, page.btn_delete,
            page.btn_open, page.btn_chrome, page.btn_import, page.btn_export,
        ):
            advance = QFontMetrics(button.font()).horizontalAdvance(button.text())
            # 与 PageMarks._fit_row_buttons 一致：左右各 10px 边距，带图标的按钮再加 20px。
            expected = advance + 20 + (20 if not button.icon().isNull() else 0)
            self.assertGreaterEqual(button.minimumWidth(), expected)

    def test_detail_edit_writes_one_undo_and_rejects_bad_input(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "marks.json")
        page = PageMarks(store_path=path)
        page.apply_settings({})
        self.assertFalse(os.path.isfile(path))
        group = page.store.add_folder("", "工作")
        mark = page.store.add_bookmark(group["id"], "示例", "https://example.com/a", "一条备注")
        page._refresh()
        page._enter(group["id"])
        page._add_selected(mark["id"])
        page.store._undo = None
        page.detail.ed_name.setText("   ")
        page.detail.ed_name.editingFinished.emit()
        self.assertEqual(page.store.get(mark["id"])["title"], "示例")
        self.assertEqual(page.detail.ed_name.text(), "   ")
        self.assertFalse(page.store.can_undo())
        page.detail.ed_name.setText("示例")
        page.detail.ed_url.setText("javascript:alert(1)")
        page.detail.ed_url.editingFinished.emit()
        self.assertEqual(page.detail.ed_url.text(), "javascript:alert(1)")
        self.assertEqual(page.store.get(mark["id"])["url"], "https://example.com/a")
        self.assertFalse(page.store.can_undo())
        page.detail.ed_name.setText("新名字")
        page.detail.ed_url.setText("https://example.com/b")
        page.detail.ed_note.setText("改过")
        page._commit_detail()
        node = page.store.get(mark["id"])
        self.assertEqual(node["title"], "新名字")
        self.assertEqual(node["url"], "https://example.com/b")
        self.assertEqual(node["note"], "改过")
        self.assertTrue(page.store.can_undo())
        self.assertTrue(page.store.undo())
        node = page.store.get(mark["id"])
        self.assertEqual(node["title"], "示例")
        self.assertEqual(node["url"], "https://example.com/a")
        self.assertEqual(node["note"], "一条备注")
        self.assertFalse(page.store.can_undo())
        page.detail.ed_url.setText("https://example.com/c\r\n")
        page._commit_detail()
        self.assertEqual(page.store.get(mark["id"])["url"], "https://example.com/c")
        self.assertNotIn("\n", page.detail.ed_url.toPlainText())
        page.detail.ed_url.setText("https://example.com/" + ("abcdef" * 80))
        page.resize(480, 640)
        page.show()
        QApplication.processEvents()
        self.assertGreaterEqual(page.detail.ed_url.document().firstBlock().layout().lineCount(), 3)
        QApplication.sendEvent(
            page.detail.ed_url, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier),
        )
        self.assertNotIn("\n", page.detail.ed_url.toPlainText())
        page.show()
        QApplication.processEvents()
        self.assertEqual(page.minimumSize().height(), 0)
        self.assertLess(page.layout().minimumSize().height(), 480)
        self.assertFalse(page.layout().hasHeightForWidth())

    def test_icon_ribbon_pixel_is_white(self):
        self.assertIn("marks", _DRAWERS)
        self.assertEqual(_NAV_COLORS["marks"], ("#3B82F6", "#1D4ED8"))
        image = _raster_nav("marks", 32).toImage()
        ribbon = image.pixelColor(16, 12)
        self.assertGreater(ribbon.red(), 200)
        self.assertGreater(ribbon.green(), 200)
        self.assertGreater(ribbon.blue(), 200)
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertNotEqual(QColor(_NAV_COLORS["marks"][0]).name().lower(), "#7c3aed")


if __name__ == "__main__":
    unittest.main()
