import unittest
from unittest.mock import patch

from utils import xcom


class XComTests(unittest.TestCase):
    url = "https://x.com/example/status/123/video/1"
    media = "https://video.twimg.com/amplify_video/456/vid/avc1/1080x1080/file.mp4?tag=1"

    def setUp(self):
        def mock(name):
            p = patch(name)
            self.addCleanup(p.stop)
            return p.start()
        self.ydl = mock("utils.xcom._ytdlp_entries")
        self.ydl.side_effect = xcom.XComError("No video could be found")
        self.syndication = mock("utils.xcom.fetch_tweet")
        self.syndication.side_effect = xcom.XComError("HTTP 403")
        self.get = mock("requests.get")
        self.get.return_value.status_code = 200
        self.item = {"type": "video", "url": self.media, "duration_millis": 58866}
        self.data = {"tweetID": "123", "media_extended": [{"type": "image"}, self.item]}
        self.get.return_value.json.return_value = self.data

    def test_public_fallback_after_403(self):
        info, formats = xcom.parse_xcom(self.url + "?s=123")
        self.assertEqual((info["id"], info["duration"]), ("123", 59))
        self.assertEqual((formats[0]["height"], formats[0]["url"]), (1080, self.media))
        self.assertEqual(self.get.call_args.args[0], "https://api.vxtwitter.com/example/status/123")
        self.assertFalse(self.get.call_args.kwargs["allow_redirects"])

    def test_video_index_and_wrong_host(self):
        self.data["media_extended"].insert(0, {"type": "video", "url": "https://video.twimg.com.example/a.mp4"})
        with self.assertRaises(xcom.XComError):
            xcom.parse_xcom(self.url)
        self.assertEqual(xcom.parse_xcom(self.url[:-1] + "2")[1][0]["url"], self.media)
        with self.assertRaises(xcom.XComError):
            xcom.parse_xcom(self.url[:-1] + "3")

    def test_mismatched_post(self):
        self.data["tweetID"] = "321"
        with self.assertRaises(xcom.XComError):
            xcom.parse_xcom(self.url)

    def test_primary_success_never_contacts_fallback(self):
        self.ydl.side_effect = None
        self.ydl.return_value = [{"formats": [{"url": self.media, "ext": "mp4", "protocol": "https"}]}]
        self.assertEqual(xcom.parse_xcom(self.url)[1][0]["url"], self.media)
        self.get.assert_not_called()
        self.syndication.assert_not_called()

    def test_syndication_success_never_contacts_vx(self):
        self.syndication.side_effect = None
        self.syndication.return_value = {"video": {"variants": [{"src": self.media}]}}
        self.assertEqual(xcom.parse_xcom(self.url)[1][0]["url"], self.media)
        self.get.assert_not_called()
