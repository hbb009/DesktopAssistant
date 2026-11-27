"""Reuse verified local media and deduplicate probes within one extraction."""

import json
import os
import sqlite3
import stat
from concurrent.futures import Future
from contextlib import closing
from threading import Lock

from utils.app_paths import records_file


class MediaProbes:
    """Concurrent extraction strategies may request the same URL and headers."""

    def __init__(self, probe):
        self.probe = probe
        self.pending = {}
        self.lock = Lock()

    def __call__(self, url, headers=None):
        key = (url, tuple(sorted((k.lower(), v) for k, v in (headers or {}).items())))
        with self.lock:
            result = self.pending.get(key)
            first = result is None
            if first:
                result = self.pending[key] = Future()
        if first:
            try:
                valid = self.probe(url, headers)
            except Exception as exc:
                result.set_exception(exc)
                valid = False
            else:
                result.set_result(valid)
            if not valid:
                # A later fallback may succeed after a transient network error.
                with self.lock:
                    self.pending.pop(key, None)
        return result.result()


def _key(folder, media):
    return json.dumps([os.path.normcase(os.path.abspath(folder)), *media], ensure_ascii=False)


def _signature(path):
    s = os.stat(path)
    if not stat.S_ISREG(s.st_mode):
        raise OSError("Expected a regular media file")
    return (s.st_size, s.st_mtime_ns, str(s.st_ino))


def completed_file(folder, media):
    if not media:
        return ""
    try:
        db = records_file("media_cache.sqlite3")
        if not os.path.isfile(db):
            return ""
        with closing(sqlite3.connect(db, timeout=0.2)) as conn:
            row = conn.execute("SELECT name, size, modified, inode FROM media WHERE key = ?",
                               (_key(folder, media),)).fetchone()
        if row and row[0] == os.path.basename(row[0]):
            path = os.path.join(folder, row[0])
            if row[1] > 0 and _signature(path) == row[1:]:
                return path
    except (OSError, sqlite3.Error):
        pass
    return ""


def remember_file(folder, media, path):
    if not media:
        return
    output_folder = os.path.dirname(os.path.abspath(path))
    if os.path.normcase(os.path.abspath(folder)) != os.path.normcase(output_folder):
        return
    try:
        size, modified, inode = _signature(path)
        if size <= 0:
            return
        with closing(sqlite3.connect(records_file("media_cache.sqlite3"), timeout=0.2)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS media (key TEXT PRIMARY KEY, name TEXT, "
                         "size INTEGER, modified INTEGER, inode TEXT)")
            conn.execute("INSERT OR REPLACE INTO media VALUES (?, ?, ?, ?, ?)",
                         (_key(folder, media), os.path.basename(path), size, modified, inode))
    except (OSError, sqlite3.Error):
        pass
