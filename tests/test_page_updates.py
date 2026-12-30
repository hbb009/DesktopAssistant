"""Local regressions for preview, draft restore, prompt output and inbox expiry."""
import os
import sqlite3
from contextlib import closing
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QSize
from PyQt5.QtGui import QImage
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QWidget, QPushButton, QPlainTextEdit
from pages.page_image_proc import PageImageProc, OutputImageCard
from pages.page_text_editor import PageTextEditor
from pages.page_prompt_editor import _PromptSheet
from pages.yun.yun import Station


class PageUpdates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        redirect = patch("utils.app_paths.records_file", side_effect=lambda name: str(self.root / name))
        redirect.start()
        self.addCleanup(redirect.stop)

    def test_five_cards_at_minimum_width(self):
        from ui_main import _WIN_MIN_W
        # MainWindow.resizeEvent uses the compact sidebar below 1080 px.
        self.assertLess(_WIN_MIN_W, 1080)
        page = PageImageProc.__new__(PageImageProc)
        QWidget.__init__(page)
        page._theme_titles, page._theme_frames = [], []
        area = page._build_output_preview()
        self.addCleanup(area.close)
        area.resize(_WIN_MIN_W - 178 - 18 - 16, 235)
        cards = [OutputImageCard(f"{i}.jpg", preview=(QImage(), QSize(3840, 2160), 1234567))
                 for i in range(6)]
        page._out_cards = cards
        for card in cards:
            page._out_lay.addWidget(card)
        page._relayout_out_cards()
        area.show()
        QTest.qWait(25)
        self.assertEqual(len({c.y() for c in cards[:5]}), 1)
        self.assertGreater(cards[5].y(), cards[0].y())
        self.assertTrue(all(c.size() == QSize(133, 132) for c in cards))
        self.assertLess(cards[4].geometry().right(), page.out_scroll.viewport().width())

    def editor(self, previous="旧设置"):
        page = PageTextEditor()
        self.addCleanup(page.close)
        self.addCleanup(page.shutdown)
        page.apply_settings({"editor_text": previous})
        return page

    def test_editor_exit_and_empty_draft(self):
        page = self.editor()
        self.assertEqual(page.editor.toPlainText(), "旧设置")
        text = "正文🌲\n第二行  \n"
        page.editor.setPlainText(text)
        page.apply_settings({"editor_text": ""})
        self.assertEqual(page.editor.toPlainText(), text)
        page.shutdown()
        second = self.editor("")
        self.assertEqual(second.editor.toPlainText(), text)
        second.editor.clear()
        second.shutdown()
        self.assertEqual(self.editor().editor.toPlainText(), "")

    def test_editor_delayed_save(self):
        page = self.editor("")
        page.load_text("新内容")
        QTest.qWait(550)
        self.assertEqual(self.editor().editor.toPlainText(), "新内容")

    def test_single_prompt(self):
        page = _PromptSheet()
        self.addCleanup(page.close)
        self.assertEqual(len(page._full_wrap.findChildren(QPlainTextEdit)), 1)
        self.assertEqual(page._full_prompt_lab.text(), "提示词")
        self.assertEqual([b.text() for b in page._full_prompt_bar.findChildren(QPushButton)],
                         ["转中文", "转英文", "复制"])
        self.assertNotIn("跳转完整提示词", [b.text() for b in page.findChildren(QPushButton)])
        with patch.object(page, "_compose_parts", return_value=[]):
            page._refresh_full_prompt()
            self.assertFalse(page.btn_tr_en.isEnabled())
            self.assertFalse(page.btn_copy_prompt.isEnabled())

    def test_seven_day_retention_and_upgrade(self):
        with closing(sqlite3.connect(self.root / "收件箱.sqlite3")) as db, db:
            db.execute("CREATE TABLE inbox_settings(id INTEGER PRIMARY KEY, keep15 INTEGER NOT NULL)")
            db.execute("INSERT INTO inbox_settings VALUES (1,1)")
        station = Station(self.root, "local")
        self.assertFalse(station.keep7)
        now = 1800000000
        cutoff = now - 7 * 86400
        (station.files / "sample.txt").write_bytes(b"test")
        with station.db() as db:
            db.execute("UPDATE shared_doc SET body='保留'")
            db.executemany("INSERT INTO items(kind,name,path,size,sender,created) VALUES (?, 'test', ?,4,'test',?)",
                           [("file", "文件/sample.txt", cutoff-1), ("text", None, cutoff),
                            ("text", None, cutoff+1)])
        with patch("pages.yun.yun.time.time", return_value=now):
            station.expire_inbox()
            self.assertTrue((station.files / "sample.txt").exists())
            station.set_retention(True)
            station = Station(self.root, "local")
            station.expire_inbox()
            self.assertFalse((station.files / "sample.txt").exists())
            with station.db() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT created FROM items WHERE ready=1")], [cutoff+1])
                self.assertEqual(db.execute("SELECT body FROM shared_doc").fetchone()[0], "保留")
