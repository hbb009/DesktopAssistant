"""按资源计时。仅在最后一个使用者退出后计时，回收在后台执行。"""
import logging
import threading
import time
from contextlib import contextmanager

IDLE_SECONDS = 180
log = logging.getLogger("deskassist.idle_unload")


class IdleUnload:
    """release 只操作后台资源，不调用 UI，也不回调 use。"""

    def __init__(self, name, release, seconds=IDLE_SECONDS):
        self.name = name
        self.release = release
        self.seconds = seconds
        self._lock = threading.Lock()
        self._users = 0
        self._timer = None
        self._deadline = 0.0

    @contextmanager
    def use(self):
        with self._lock:
            self._users += 1
        try:
            yield
        finally:
            with self._lock:
                self._users -= 1
                if not self._users:
                    self._deadline = time.monotonic() + self.seconds
                    if self._timer is None:
                        self._schedule(self.seconds)

    def _schedule(self, delay):
        # 连续使用只更新截止时间，避免每次翻页都新建线程。
        timer = threading.Timer(delay, self._expire)
        timer.daemon = True
        timer.name = "idle-" + self.name
        timer.start()
        self._timer = timer

    def _expire(self):
        with self._lock:
            self._timer = None
            if self._users:
                return
            remaining = self._deadline - time.monotonic()
            if remaining > 0:
                self._schedule(remaining)
                return
            # 新请求必须等旧资源完全退出，再按原路径加载。
            try:
                if self.release() is not False:
                    log.info("空闲卸载 %s (%gs)", self.name, self.seconds)
            except Exception:
                log.exception("空闲卸载失败 %s", self.name)
