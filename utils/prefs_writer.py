"""One active write plus one replaceable UI snapshot. Explicit saves are barriers."""
from collections import deque
from copy import deepcopy
import threading
import time

from utils.logger import get_logger

log = get_logger(__name__)


class PrefsWriter:
    def __init__(self, write, background_write=None):
        self.write = write
        self.background_write = background_write or write
        self.idle = threading.Event()
        self.idle.set()
        self.lock = threading.Lock()
        self.queue = deque()
        self.running = False
        self.version = 0

    def submit(self, prefs, notify=None):
        # Explicit saves preserve the original API, including auto_fit writeback.
        done = threading.Event() if notify is None else None
        snapshot = prefs if done else deepcopy(prefs)
        result = []
        with self.lock:
            self.version += 1
            version = self.version
            if not done and self.queue and self.queue[-1][2] is None:
                self.queue.pop()
            self.queue.append((version, snapshot, done, notify, result))
            if not self.running:
                self.running = True
                self.idle.clear()
                try:
                    threading.Thread(target=self._drain, daemon=True, name="prefs-writer").start()
                except Exception:
                    self.running = False
                    self.queue.pop()
                    self.idle.set()
                    raise
        if done:
            done.wait()
            return result[0]
        return version

    def _drain(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.running = False
                    self.idle.set()
                    return
                version, snapshot, done, notify, result = self.queue.popleft()
            started = time.monotonic()
            ok = False
            try:
                write = self.write if done else self.background_write
                ok = write(snapshot)
                if not ok and not done:
                    time.sleep(.15)
                    with self.lock:
                        retry = version == self.version
                    if retry:
                        ok = write(snapshot)
                elapsed = time.monotonic() - started
                if elapsed >= .1:
                    log.warning("Preferences write %.0fms ok=%s", elapsed * 1000, ok)
            except Exception:
                log.exception("Preferences worker error")
            finally:
                if done:
                    result.append(ok)
                    done.set()
                elif ok:
                    try:
                        notify(version, snapshot)
                    except RuntimeError:
                        pass  # window already destroyed
                    except Exception:
                        log.exception("Preferences notification failed")
