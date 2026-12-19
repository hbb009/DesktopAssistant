"""预下载空闲收口：解析失败立刻结束，解析到下载之间的空档才续等。"""
import logging
import unittest

from utils.logger import log_user_error
from utils.pre_download import (
    note_parse_failed,
    pre_download_idle_action,
    remember_download,
)


class IdleActionTests(unittest.TestCase):
    def test_parse_failure_finishes_without_another_wait(self):
        action, rounds = pre_download_idle_action(
            saw_download=False, hard_fail=True, gap_rounds=0,
        )
        self.assertEqual(action, "finish_fail")
        self.assertEqual(rounds, 0)

    def test_download_that_already_started_finishes(self):
        action, rounds = pre_download_idle_action(
            saw_download=True, hard_fail=False, gap_rounds=2,
        )
        self.assertEqual(action, "finish_fail")
        self.assertEqual(rounds, 2)

    def test_gap_waits_three_times_then_fails(self):
        rounds = 0
        for expected in (1, 2, 3):
            action, rounds = pre_download_idle_action(
                saw_download=False, hard_fail=False, gap_rounds=rounds,
            )
            self.assertEqual(action, "wait_gap")
            self.assertEqual(rounds, expected)
        action, rounds = pre_download_idle_action(
            saw_download=False, hard_fail=False, gap_rounds=rounds,
        )
        self.assertEqual(action, "finish_fail")
        self.assertEqual(rounds, 4)


class ParseFlagTests(unittest.TestCase):
    def test_new_parse_clears_a_previous_failure(self):
        class Page:
            def window(self):
                return self

        page = Page()
        note_parse_failed(page)
        self.assertTrue(page._pre_dl_hard_fail)
        remember_download(page, "https://example.test/a")
        self.assertFalse(page._pre_dl_hard_fail)
        self.assertEqual(page._manual_download_text, "https://example.test/a")


class ParseLogTests(unittest.TestCase):
    def test_value_error_has_no_traceback(self):
        logger = logging.getLogger("deskassist.test_pre_download_idle")
        logger.handlers.clear()
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        lines = []
        handler = logging.Handler()
        handler.emit = lambda record: lines.append(record)
        logger.addHandler(handler)
        try:
            raise ValueError("itemId not exist")
        except ValueError as exc:
            log_user_error(logger, "其它视频解析失败", exc)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].levelno, logging.WARNING)
        self.assertIn("itemId not exist", lines[0].getMessage())
        self.assertIsNone(lines[0].exc_info)

    def test_unexpected_error_keeps_traceback(self):
        logger = logging.getLogger("deskassist.test_pre_download_idle.unexpected")
        logger.handlers.clear()
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        lines = []
        handler = logging.Handler()
        handler.emit = lambda record: lines.append(record)
        logger.addHandler(handler)
        try:
            raise RuntimeError("socket closed")
        except RuntimeError as exc:
            log_user_error(logger, "其它视频解析失败", exc)
        self.assertEqual(lines[0].levelno, logging.ERROR)
        self.assertIsNotNone(lines[0].exc_info)


if __name__ == "__main__":
    unittest.main()
