"""下载页共用的运行日志框。"""
from PyQt5.QtWidgets import QTextEdit


class DownloadLogBox(QTextEdit):
    def __init__(self, scroll_bottom):
        super().__init__()
        self._scroll_bottom = scroll_bottom

    def showEvent(self, event):
        super().showEvent(event)
        # 切回页面时恢复跟底。沿用各页已有的延迟布局修正和图集跟底状态。
        if not event.spontaneous():
            self._scroll_bottom()
