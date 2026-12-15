"""图源列表：下载中要有文件卡，完成卡可按需隐藏和恢复。"""
import os
import queue
import shutil
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PyQt5.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from pages.page_gallery import PageGallery  # noqa: E402


def _imgs(*nums):
    return [
        {"name": f"{n:04d}", "index": n, "url": "https://example.invalid/%d" % n}
        for n in nums
    ]


class GallerySourceCardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="gallery-cards-")
        self.host = PageGallery()
        self.host.resize(1000, 720)
        self.host.show()
        _APP.processEvents()
        self.eh = self.host.page_eh
        self.eh._gallery_dir_override = self._tmp
        self.eh.save_edit.setText(self._tmp)

    def tearDown(self):
        for page in (
            self.host.page_eh,
            self.host.page_pixiv,
            self.host.page_hitomi,
            self.host.page_nhentai,
        ):
            flag = getattr(page, "_cancel", None)
            if isinstance(flag, list) and flag:
                flag[0] = True
            for attr in ("_dl_worker", "_parse_worker"):
                worker = getattr(page, attr, None)
                try:
                    if worker is not None and worker.isRunning():
                        worker.wait(2000)
                except Exception:
                    pass
        self.host.close()
        _APP.processEvents()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _visible_names(self):
        lay = self.eh._card_layout
        names = []
        for i in range(lay.count()):
            widget = lay.itemAt(i).widget()
            if widget is None or widget.isHidden():
                continue
            names.append(getattr(widget, "_name", ""))
        return names

    def test_stream_done_follows_checkbox(self):
        eh = self.eh
        eh._clear_name_cards()
        eh._auto_dl = True
        eh._stream_hold = False
        eh._stream_active = True
        eh._stream_suppress = False
        eh._cancel[0] = False
        eh._fill_only_names = None
        eh._stream_stems = set()
        eh._stream_q = queue.Queue()

        eh._on_stream_image(_imgs(4)[0])
        _APP.processEvents()

        self.assertEqual(self._visible_names(), ["0004"])
        card = eh._card_by_name["0004"]
        self.assertTrue(card.isVisible())
        self.assertIs(card.parent(), eh.card_scroll.widget())
        self.assertGreaterEqual(eh.card_scroll.widget().minimumHeight(), 34)
        self.assertFalse(eh._stream_q.empty())

        eh._on_item_done("0004")
        _APP.processEvents()
        self.assertTrue(card._downloaded)
        self.assertFalse(card.is_selected())
        self.assertEqual(self._visible_names(), ["0004"])
        eh.chk_hide_done.setChecked(True)
        self.assertEqual(self._visible_names(), [])
        eh.chk_hide_done.setChecked(False)
        self.assertEqual(self._visible_names(), ["0004"])

    def test_existing_card_can_be_restored(self):
        eh = self.eh
        eh._clear_name_cards()
        eh._auto_dl = True
        eh._stream_hold = False
        eh._stream_active = True
        eh._stream_suppress = False
        eh._cancel[0] = False
        eh._fill_only_names = None
        eh.chk_hide_done.setChecked(True)
        eh._stream_stems = {"0001"}
        eh._stream_q = queue.Queue()

        eh._on_stream_image(_imgs(1)[0])
        eh._on_stream_image(_imgs(2)[0])
        _APP.processEvents()

        self.assertTrue(eh._card_by_name["0001"]._downloaded)
        self.assertIn("0002", eh._card_by_name)
        self.assertEqual(eh._stream_q.qsize(), 2)
        self.assertEqual(self._visible_names(), ["0002"])
        eh.chk_hide_done.setChecked(False)
        self.assertEqual(self._visible_names(), ["0001", "0002"])

    def test_parse_end_does_not_bring_finished_cards_back(self):
        eh = self.eh
        eh._clear_name_cards()
        eh._stream_stems = set()
        with open(os.path.join(self._tmp, "0001.webp"), "wb") as f:
            f.write(b"x" * 300)
        eh._sync_stream_cards(_imgs(1, 2))
        self.assertTrue(eh._card_by_name["0001"]._downloaded)
        self.assertIn("0002", eh._card_by_name)

        eh._on_item_done("0002")
        with open(os.path.join(self._tmp, "0002.webp"), "wb") as f:
            f.write(b"x" * 300)
        eh._sync_stream_cards(_imgs(1, 2, 3))
        _APP.processEvents()
        eh.chk_hide_done.setChecked(True)
        self.assertEqual(self._visible_names(), ["0003"])

    def test_hitomi_uses_visible_checkbox(self):
        self.host._use_engine("hitomi")
        hit = self.host.page_hitomi
        hit._gallery_dir_override = self._tmp
        hit._info = {"title": "probe-hitomi", "images": _imgs(1, 2, 3), "site": "hitomi"}
        hit._fill_name_cards(_imgs(1, 2, 3))
        _APP.processEvents()

        self.assertIs(hit._card_layout, self.eh._card_layout)
        self.assertEqual(self._visible_names(), ["0001", "0002", "0003"])
        inner = self.eh.card_scroll.widget()
        self.assertGreaterEqual(inner.minimumHeight(), 42)
        for i in range(3):
            widget = self.eh._card_layout.itemAt(i).widget()
            self.assertFalse(widget.isHidden())
            self.assertIs(widget.parent(), inner)

        self.eh.chk_hide_done.setChecked(True)
        hit._on_item_done("0002")
        _APP.processEvents()
        self.assertEqual(self._visible_names(), ["0001", "0003"])
        self.eh.chk_hide_done.setChecked(False)
        self.assertEqual(self._visible_names(), ["0001", "0002", "0003"])


if __name__ == "__main__":
    unittest.main()
