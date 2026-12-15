"""复现跨平台切换后 Qt 延迟销毁媒体卡片的情况。无网络请求。"""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent
from PyQt5.QtWidgets import QApplication
from pages.page_douyin import MediaItem
from pages.page_video import PageVideo


class MediaCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.video = PageVideo()
        self.addCleanup(self.video.deleteLater)

    @staticmethod
    def flush_deletes():
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_return_to_douyin_after_bilibili_replaced_cards(self):
        video = self.video
        video.handoff_to_douyin("分享 https://v.douyin.com/test1/", auto_start=False)
        dy = video.page_douyin
        dy._fill_cards([MediaItem("video", "旧视频", "", "mp4")])
        previous = dy._cards[0]
        video.handoff_to_bilibili("https://www.bilibili.com/video/BVtest", auto_start=False)
        video.page_bilibili._apply_quality_cards([("高清", "best", False)])
        self.flush_deletes()
        self.assertTrue(sip.isdeleted(previous))
        video.handoff_to_douyin("分享 https://v.douyin.com/test2/", auto_start=False)
        dy._clear_cards()
        fresh = MediaItem("video", "新视频", "", "mp4")
        dy._auto_dl = True
        with patch.object(dy, "_start_download") as start, patch("pages.page_douyin.report_download_failure") as fail:
            dy._on_parse_ok({}, [fresh])
            start.assert_called_once_with([fresh])
            fail.assert_not_called()

    def test_shared_text_reaches_parser_after_engine_switch(self):
        from ui_main import MainWindow
        video = self.video
        video.handoff_to_douyin("https://v.douyin.com/test1/", auto_start=False)
        video.page_douyin._fill_cards([MediaItem("video", "上一条", "", "mp4")])
        video.handoff_to_youtube("https://youtu.be/sample", auto_start=False)
        video.page_youtube._apply_quality_cards([("高清", "best", False)])
        self.flush_deletes()
        host = SimpleNamespace(
            _pre_dl_page_for=video.platform_page, _pre_dl_idle_timer=Mock(),
            _pre_dl_finish_current=Mock(), _pre_dl_check_started=Mock())
        text = "复制打开抖音，看看这条视频 https://v.douyin.com/test2/ 分享"
        with patch("pages.page_douyin.ParseWorker") as worker:
            MainWindow._pre_dl_start(host, "douyin", text)
            self.app.processEvents()
            host._pre_dl_job = None
            host._pre_dl_finish_current.assert_not_called()
            worker.assert_called_once_with(text, "")
            worker.return_value.start.assert_called_once()

    def test_quality_cards_and_selection_after_switch(self):
        video = self.video
        for platform in ("youtube", "bilibili"):
            with self.subTest(platform=platform):
                handoff = getattr(video, "handoff_to_" + platform)
                handoff("https://example.invalid/video", auto_start=False)
                page = getattr(video, "page_" + platform)
                page._fill_cards([dict(kind="video", label="预览")])
                old = page._cards[0]
                page._apply_quality_cards([("高清", "best", False), ("音频", "audio", True)])
                self.flush_deletes()
                self.assertTrue(sip.isdeleted(old))
                page._select_all()
                page._deselect_all()
                page._on_quality_card_clicked(1)
                self.assertTrue(page._quality_cards[1].chk.isChecked())
                video.handoff_to_other("", auto_start=False)
                video.page_other._show_empty_card()
                self.flush_deletes()
                handoff("https://example.invalid/next", auto_start=False)
                self.assertEqual(page._quality_cards, [])
                page._clear_cards()


if __name__ == "__main__":
    unittest.main()
