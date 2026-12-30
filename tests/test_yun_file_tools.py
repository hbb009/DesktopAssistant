"""文件箱工具栏及侧栏出厂顺序。离屏测试，不启动中转站服务。"""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication, QWidget
from pages.page_yun import PageYun
from utils.user_prefs import default_prefs


class FileToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_file_toolbar(self):
        page = PageYun.__new__(PageYun)
        QWidget.__init__(page)
        page._category = "all"
        page._closing = False
        page._sync = Mock()
        files = page._build_files()
        self.addCleanup(files.close)
        self.addCleanup(page.deleteLater)
        files.resize(850, 450)
        files.show()
        self.app.processEvents()
        for widget in (page.file_filters, page.search):
            self.assertEqual(widget.height(), page.btn_pick.height())
            self.assertEqual(widget.y(), page.btn_pick.y())
        default = page.upload_hint.text()
        result = {"where": "file", "message": "已删除“测试.txt”。", "refresh": True}
        page._on_result(("act", 0, False), result, "")
        self.assertEqual(page.upload_hint.text(), result["message"])
        self.assertTrue(page._download_status_host.isHidden())
        self.assertTrue(page._hint_timer.isActive())
        page._hint_timer.timeout.emit()
        self.assertEqual(page.upload_hint.text(), default)
        page._sync.assert_called_once_with(reset=True)

    def test_default_menu_order(self):
        self.assertEqual(default_prefs()["ui"]["side_order"], [
            "quick_input", "download", "fast", "shot", "region_rec",
            "@hdr:assistant", "boot", "paste", "img_proc", "media", "points", "ratio", "text_edit", "google_translate", "custom_keys",
            "@hdr:tool", "yun", "tz_fx", "prompt", "sub_usage",
        ])

class StationPortTests(unittest.TestCase):
    def test_denied_port_uses_bound_address(self):
        from utils import yun_host as host
        mod = Mock()
        local = Mock(server_port=50041)
        mod.Server.side_effect = [PermissionError(13, "denied"), local]
        srv = host._bind_server(mod, "127.0.0.1", host.PORT, admin=True)
        self.assertEqual(mod.Server.call_args.args[0], ("127.0.0.1", 0))
        self.assertEqual(srv.authority, "127.0.0.1:50041")
        self.assertTrue(srv.admin)
        with patch.dict(host._state, port=srv.server_port), patch.dict(host._remote, origin=""):
            self.assertEqual(host._target(), ("127.0.0.1", 50041, srv.origin, ""))
            self.assertEqual(host.thumbnail_request(8)[0], srv.origin + "/api/thumbnail/8")

    def test_lan_fallback_never_grants_admin(self):
        from utils import yun_host as host
        import errno
        mod = Mock()
        mod.Server.side_effect = [OSError(errno.EADDRINUSE, "busy"), Mock(server_port=50042)]
        srv = host._bind_server(mod, "192.0.2.1", host.PORT, admin=False)
        self.assertFalse(srv.admin)
        self.assertEqual(srv.origin, "http://192.0.2.1:50042")
