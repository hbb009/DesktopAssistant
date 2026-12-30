import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QLabel, QWidget, QVBoxLayout

from pages.shared_log_panel import SharedLogPanel
from styles.tool_pages import install_tool_design


class TitleLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_log_title_keeps_height_after_decoration(self):
        for key, title in (("voice", "操作记录"), ("auk", "记录"),
                           ("video_proc", "操作记录"), ("text_edit", "操作记录")):
            with self.subTest(key=key):
                page = SharedLogPanel()
                page.title.setText(title)
                install_tool_design(page, key)
                page.show()
                self.app.processEvents()
                label = page.title
                self.assertEqual((label.minimumHeight(), label.height()), (30, 30))
                self.assertTrue(label.alignment() & Qt.AlignVCenter)
                icon = label.findChild(QLabel)
                self.assertEqual(icon.y() * 2 + icon.height(), label.height())
                page.close()

    def test_icon_preserves_existing_padding_and_minimum(self):
        page = QWidget()
        label = QLabel("编辑区")
        label.setProperty("role", "card-title")
        label.setContentsMargins(3, 2, 4, 6)
        label.setMinimumHeight(36)
        QVBoxLayout(page).addWidget(label)
        install_tool_design(page, "text_edit")
        page.show()
        self.app.processEvents()
        icon = label.findChild(QLabel)
        self.assertEqual(label.minimumHeight(), 36)
        self.assertEqual(label.getContentsMargins(), (3 + icon.width() + 6, 2, 4, 6))
        self.assertEqual(icon.x(), 3)
        self.assertLessEqual(abs(icon.geometry().center().y() - label.contentsRect().center().y()), 1)
        page.close()
