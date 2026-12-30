import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QObject, QEvent, Qt
from PyQt5.QtWidgets import (QApplication, QListWidget, QTableWidget, QTreeWidget,
                             QTreeWidgetItem, QScrollArea, QWidget, QPlainTextEdit,
                             QTextEdit, QTextBrowser, QHeaderView)
from utils.scroll_layout import reserve_vertical_scrollbar
from styles.style_all import VERTICAL_SCROLLBAR_QSS


class ShowFilter(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show:
            reserve_vertical_scrollbar(obj)
        return False


class ScrollLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.filter = ShowFilter()
        cls.app.installEventFilter(cls.filter)

    @classmethod
    def tearDownClass(cls):
        cls.app.removeEventFilter(cls.filter)

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def test_overflow_and_clear(self):
        for theme in ("app.qss", "app_light.qss"):
            css = (Path(__file__).resolve().parents[1] / "assets" / theme).read_text("utf8")
            for kind in (QScrollArea, QListWidget, QTreeWidget, QTableWidget,
                         QTextEdit, QTextBrowser, QPlainTextEdit):
                with self.subTest(theme=theme, widget=kind.__name__):
                    w = kind()
                    try:
                        w.setStyleSheet(css + "\n" + VERTICAL_SCROLLBAR_QSS)
                        w.resize(380, 180)
                        if kind is QScrollArea:
                            w.setWidget(QWidget())
                            w.widget().setMinimumHeight(20)
                            w.setWidgetResizable(True)
                        if kind is QTableWidget:
                            w.setColumnCount(2)
                            w.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
                            w.verticalHeader().hide()
                        w.show()
                        self.settle()
                        bar = w.verticalScrollBar()
                        self.assertEqual(bar.maximum(), 0)
                        self.assertEqual(bar.width(), 6)
                        before = w.viewport().geometry()
                        width = w.columnWidth(1) if kind is QTableWidget else None
                        for full in (True, False, True, False):
                            count = 80 if full else 0
                            if kind is QScrollArea:
                                w.widget().setMinimumHeight(2000 if full else 20)
                            elif kind is QTableWidget:
                                w.setRowCount(count)
                            elif kind is QListWidget:
                                w.clear()
                                w.addItems(["row"] * count)
                            elif kind is QTreeWidget:
                                w.clear()
                                w.addTopLevelItems([QTreeWidgetItem(["row"]) for _ in range(count)])
                            else:
                                w.setPlainText("text\n" * count)
                            self.settle()
                            self.assertEqual(bar.maximum() > 0, full)
                            self.assertEqual(w.viewport().geometry(), before)
                            if width is not None:
                                self.assertEqual(w.columnWidth(1), width)
                            if full:
                                bar.setValue(bar.maximum())
                                self.assertGreater(bar.value(), 0)
                    finally:
                        w.close()
                        w.deleteLater()

    def test_no_local_vertical_styles(self):
        root = Path(__file__).resolve().parents[1]
        sources = list(root.glob("*.py"))
        for folder in ("pages", "styles", "utils", "assets"):
            sources.extend((root / folder).rglob("*.qss"))
            if folder != "assets":
                sources.extend((root / folder).rglob("*.py"))
        overrides = re.compile(
            r"QScrollBar(?=[:#\[\s{])(?:[^\n{},]*:vertical\b|\s*\{|::[\w-]+\s*\{)"
            r"|verticalScrollBar\(\)\.set(?:FixedWidth|MaximumWidth|MinimumWidth|StyleSheet)\("
        )
        for path in sources:
            text = path.read_text("utf8")
            if path == root / "styles" / "style_all.py":
                self.assertEqual(text.count(VERTICAL_SCROLLBAR_QSS), 1)
                text = text.replace(VERTICAL_SCROLLBAR_QSS, "")
            self.assertNotRegex(text, overrides, str(path.relative_to(root)))

    def test_shared_handle_in_both_themes(self):
        root = Path(__file__).resolve().parents[1]
        host = QWidget()
        self.addCleanup(host.close)
        listing = QListWidget(host)
        listing.setGeometry(0, 0, 240, 160)
        listing.addItems(["row"] * 100)
        host.show()
        for theme in ("app.qss", "app_light.qss"):
            css = (root / "assets" / theme).read_text("utf8")
            host.setStyleSheet(css + "\n" + VERTICAL_SCROLLBAR_QSS)
            self.settle()
            bar = listing.verticalScrollBar()
            self.assertEqual(bar.width(), 6)
            image = bar.grab().toImage()
            scale = image.devicePixelRatio()
            color = image.pixelColor(int(3 * scale), int(10 * scale)).name()
            self.assertIn(color, ("#f0a542", "#f7bb64"))

    def test_explicit_policy_and_horizontal_scroll(self):
        for policy in (Qt.ScrollBarAlwaysOff, Qt.ScrollBarAlwaysOn):
            w = QScrollArea()
            w.setVerticalScrollBarPolicy(policy)
            w.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            w.show()
            self.settle()
            self.assertEqual(w.verticalScrollBarPolicy(), policy)
            self.assertEqual(w.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
            w.close()
            w.deleteLater()
