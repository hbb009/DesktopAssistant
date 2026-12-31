"""Primary action state, styling and mouse focus regressions. No external actions."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import (QApplication, QPlainTextEdit, QPushButton, QTableWidget,
                             QVBoxLayout, QWidget)
from styles.action_buttons import mark_action, stable_scroll_button
from styles.style_all import apply_medium_button, apply_primary_button


class ActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_folder_button(self):
        from styles.action_buttons import compact_folder_button
        button = compact_folder_button(apply_medium_button(QPushButton("打开保存目录")))
        self.assertEqual(button.text(), "打开")
        self.assertEqual(button.toolTip(), "打开保存目录")
        self.assertFalse(button.icon().isNull())
        self.assertLess(button.maximumWidth(), 90)

    def test_state_geometry_both_themes(self):
        root = QWidget()
        self.addCleanup(root.close)
        layout = QVBoxLayout(root)
        primary = apply_primary_button(QPushButton("生成"))
        action = mark_action(apply_medium_button(QPushButton("选中下载")))
        for button in (primary, action):
            layout.addWidget(button)
        root.show()
        for theme in ("app.qss", "app_light.qss"):
            root.setStyleSheet((Path(__file__).resolve().parents[1] / "assets" / theme).read_text(encoding="utf8"))
            self.app.processEvents()
            for button in (primary, action):
                original = button.geometry()
                for enabled, down in ((True, True), (False, False), (True, False)):
                    button.setEnabled(enabled)
                    button.setDown(down)
                    self.app.processEvents()
                    self.assertEqual(button.geometry(), original)
                    color = button.grab().toImage().pixelColor(8, 9)
                    self.assertEqual(color.red() - color.blue() > 100, enabled)

    def test_click_keeps_scroll_and_tab_navigation(self):
        table = QTableWidget(50, 1)
        self.addCleanup(table.close)
        button = QPushButton("保存")
        table.setCellWidget(32, 0, button)
        button.clicked.connect(lambda: button.setEnabled(False))
        table.show()
        stable_scroll_button(button)
        self.assertEqual(button.focusPolicy(), Qt.TabFocus)
        table.setCurrentCell(0, 0)
        table.setFocus()
        bar = table.verticalScrollBar()
        bar.setValue(30)
        QTest.qWait(20)
        self.assertEqual(bar.value(), 30)
        changes = []
        bar.valueChanged.connect(changes.append)
        QTest.mouseClick(button, Qt.LeftButton)
        QTest.qWait(20)
        self.assertFalse(button.isEnabled())
        self.assertEqual(changes, [])

    def test_text_scope_and_replacement(self):
        from pages.page_text_editor import PageTextEditor
        page = PageTextEditor()
        self.addCleanup(page.close)
        page.editor.clear()
        for button in (page.btn_tr_en, page.btn_copy, page.btn_quick_keep, page.btn_replace_text):
            self.assertFalse(button.isEnabled())
        page.editor.setPlainText("abc")
        page.inp_find_text.setText("ab")
        self.assertTrue(page.btn_replace_text.isEnabled())
        page.inp_replace_text.setText("ab")
        self.assertFalse(page.btn_replace_text.isEnabled())
        page.chk_tr_selection.setChecked(True)
        self.assertFalse(page.btn_tr_en.isEnabled())
        page.editor.selectAll()
        self.assertTrue(page.btn_tr_en.isEnabled())
        page._tr_busy = True
        page._sync_editor_actions()
        self.assertFalse(page.btn_tr_en.isEnabled())

    def test_station_independent_actions(self):
        from pages.page_yun import PageYun
        page = PageYun.__new__(PageYun)
        QWidget.__init__(page)
        self.addCleanup(page.deleteLater)
        page._posting_text = page._booting = page._joining = False
        page._online = True
        page.draft = QPlainTextEdit()
        page.btn_send_text, page.btn_paste = QPushButton(), QPushButton()
        with patch("pages.page_yun.QApplication.clipboard") as clipboard:
            clipboard.return_value.text.return_value = "example"
            page._sync_text_actions()
            self.assertTrue(page.btn_paste.isEnabled())
            self.assertFalse(page.btn_send_text.isEnabled())
            page.draft.setPlainText("message")
            clipboard.return_value.text.return_value = ""
            page._sync_text_actions()
            self.assertTrue(page.btn_send_text.isEnabled())
            self.assertFalse(page.btn_paste.isEnabled())
            page._posting_text = True
            page._sync_text_actions()
            self.assertFalse(page.btn_send_text.isEnabled())

    def test_media_selection(self):
        from pages.page_douyin import MediaItem
        from pages.page_video import PageVideo
        video = PageVideo()
        self.addCleanup(video.deleteLater)
        video.handoff_to_douyin("https://v.douyin.com/test1/", auto_start=False)
        page = video.page_douyin
        page._fill_cards([MediaItem("video", "测试", "", "mp4")])
        page._deselect_all()
        self.assertFalse(page.btn_dl_sel.isEnabled())
        page._select_all()
        self.assertTrue(page.btn_dl_sel.isEnabled())
        page._nav_busy = True
        page._deselect_all()
        page._select_all()
        self.assertFalse(page.btn_dl_sel.isEnabled())
