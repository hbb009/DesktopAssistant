"""Explicit online translation requests only. No provider fallback."""
from typing import List


def make_translate_worker(parent=None):
    from PyQt5.QtCore import QThread, pyqtSignal

    class _Worker(QThread):
        finished_ok = pyqtSignal(list, str)  # texts, direction
        finished_err = pyqtSignal(str, str)  # message, direction

        def __init__(
            self, texts: List[str], direction: str, *, service: str, parent=None,
        ):
            super().__init__(parent)
            self._texts = list(texts)
            self._direction = direction
            from utils.translation_services import SERVICES
            if service not in SERVICES:
                raise ValueError("请选择在线翻译接口")
            self._service = service
            from PyQt5.QtCore import QCoreApplication
            app = QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self._stop_web)

        def _stop_web(self):
            if self.isRunning():
                self.requestInterruption()
                self.wait()

        def run(self):
            try:
                if self._service == "google-web":
                    from utils.google_web import translate_batch as web_translate
                    outs = web_translate(self._texts, self._direction, self.isInterruptionRequested)
                else:
                    from utils.translation_services import translate_batch as api_translate
                    outs = api_translate(self._texts, self._direction, self.isInterruptionRequested, self._service)
                self.finished_ok.emit(outs, self._direction)
            except Exception as e:
                self.finished_err.emit(str(e), self._direction)

    return _Worker
