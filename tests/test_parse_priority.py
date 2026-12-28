import unittest
from types import SimpleNamespace
from unittest.mock import patch

from utils.parse_priority import ParserPriority


class PriorityTests(unittest.TestCase):
    def test_isolation_reset_and_last_resort(self):
        state = ParserPriority()
        names = ["A", "B"]
        for ok in (False, True, False):
            state.record("one", "A", ok)
        self.assertEqual(state.order("one", names), names)
        state.record("one", "A", False)
        self.assertEqual(state.order("one", names), ["B", "A"])
        self.assertEqual(state.order("two", names), names)
        state.record("one", "B", False)
        state.record("one", "B", False)
        self.assertEqual(state.groups("one", names), [names])

    def test_youtube_quality_and_recovery(self):
        from pages import page_youtube as yt
        state = ParserPriority()
        first, second = [s["name"] for s in yt.EXTRACT_STRATEGIES]
        def extract(url, cookie, strat, log, probe):
            name = strat["name"]
            q = 2160 if name == second else 1080
            return dict(ok=True, score=q, max_q=q, n_ok=1, info={}, profile=dict(name=name))
        with patch.object(yt, "priority", state), patch.object(yt, "HAS_YTDLP", True), patch.object(
                yt, "_run_one_extract_strategy", side_effect=extract) as run:
            self.assertEqual(yt.extract_with_strategies("mock")[1]["name"], second)
            for _ in range(2):
                state.record("youtube", second, False)
            run.reset_mock()
            self.assertEqual(yt.extract_with_strategies("mock")[1]["name"], first)
            run.assert_called_once()
            run.side_effect = lambda *args: ({"ok": False} if args[2]["name"] == first else extract(*args))
            self.assertEqual(yt.extract_with_strategies("mock")[1]["name"], second)
            self.assertEqual(state.order("youtube", [second, first])[0], second)

    def test_douyin_empty_result_switches_and_demotes(self):
        from pages import page_douyin as dy
        with patch.object(dy, "priority", ParserPriority()), patch.object(
                dy, "line_b_share_page", return_value={}) as share, patch.object(
                dy, "line_s_web_detail", return_value={"video": True}) as web, patch.object(
                dy, "line_a_mobile") as mobile, patch.object(
                dy, "parse_media", side_effect=lambda item: [SimpleNamespace(kind="video")] if item else []):
            for _ in range(3):
                worker = dy.ParseWorker("https://www.douyin.com/video/1234567890123456789")
                result = []
                worker.ok.connect(lambda item, media: result.append(item["_parsed_via"]))
                worker.run()
                self.assertEqual(result, ["网页详情"])
            self.assertEqual(share.call_count, 2)
            self.assertEqual(web.call_count, 3)
            mobile.assert_not_called()
