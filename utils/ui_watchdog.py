"""Observe Qt without accessing widgets from the monitor thread."""
import sys
import threading
import time
import traceback
from collections import Counter

from PyQt5.QtCore import QTimer, Qt
from utils.logger import get_logger

log = get_logger(__name__)


class UiWatchdog:
    def __init__(self, app):
        self.owner = threading.get_ident()
        self.page = "startup"
        self.stop = threading.Event()
        self.last = time.monotonic()
        self.samples = Counter()
        self.report = self.last + 300
        self.timer = QTimer(app)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.beat)
        self.timer.start(100)
        app.aboutToQuit.connect(self.close)
        self.thread = threading.Thread(target=self.watch, daemon=True, name="ui-watchdog")
        self.thread.start()

    def close(self):
        self.timer.stop()
        self.stop.set()

    def beat(self):
        now = time.monotonic()
        delay = now - self.last - .1
        self.last = now
        bucket = "normal" if delay < .1 else "100ms+" if delay < .3 else "300ms+"
        self.samples[bucket] += 1
        if delay >= .3:
            log.warning("UI timer delayed %.0fms page=%s (includes system pauses)", delay * 1000, self.page)
        if now >= self.report:
            log.info("UI timer intervals by excess latency page=%s counts=%s", self.page, dict(self.samples))
            self.samples.clear()
            self.report = now + 300

    def watch(self):
        previous = None
        level = 0
        while not self.stop.wait(.1):
            stamp = self.last
            if previous != stamp:
                previous, level = stamp, 0
            delay = time.monotonic() - stamp - .1
            target = 2 if delay >= 3 else 1 if delay >= 1 else 0
            if target <= level:
                continue
            level = target
            try:
                frames = sys._current_frames()
                if stamp != self.last:
                    continue
                lines = []
                for ident, frame in frames.items():
                    if ident == self.owner or level == 2:
                        lines.append("thread %s%s" % (ident, " UI" if ident == self.owner else ""))
                        for f in traceback.extract_stack(frame, limit=32):
                            lines.append("  %s:%s %s" % (f.filename, f.lineno, f.name))
                log.warning("UI stalled %.0fms page=%s\n%s", delay * 1000, self.page, "\n".join(lines))
            except Exception:
                log.exception("UI sampling failed")
            finally:
                frames = frame = None
