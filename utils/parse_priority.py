"""Persistent download preferences and temporary per-platform parser health."""
import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic


class ParserPriority:
    def __init__(self, clock=monotonic, threshold=2, cooldown=300, storage=None):
        self.clock = clock
        self.threshold = threshold
        self.cooldown = cooldown
        self._lock = Lock()
        self._failures = {}
        self._storage = storage
        self._ranks = {}
        self._available = {}
        self._loaded = False

    def _load(self):
        if self._loaded or self._storage is None:
            return
        self._loaded = True
        try:
            if callable(self._storage):
                self._storage = self._storage()
            data = json.loads(Path(self._storage).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._ranks = {k: v for k, v in data.items()
                               if isinstance(v, list) and all(isinstance(n, str) for n in v)}
        except FileNotFoundError:
            pass
        except Exception:
            logging.getLogger(__name__).warning("读取下载线路顺序失败", exc_info=True)

    def _save(self):
        if self._storage is None:
            return
        tmp = None
        try:
            path = Path(self._storage)
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
                tmp = Path(f.name)
                json.dump(self._ranks, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception:
            logging.getLogger(__name__).warning("保存下载线路顺序失败", exc_info=True)
            if tmp:
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def promote(self, platform, name):
        # Swap in the learned order, independent of temporary cooldowns.
        with self._lock:
            self._load()
            rank = self._available.get(platform, [])
            if name not in rank:
                return
            self._failures.pop((platform, name), None)
            i = rank.index(name)
            if i:
                rank[i-1], rank[i] = rank[i], rank[i-1]
                self._ranks[platform] = rank.copy()
                self._save()

    def groups(self, platform, names):
        # Stable partition: a cooling provider is still a last resort.
        with self._lock:
            self._load()
            names = list(names)
            rank = [n for n in self._ranks.get(platform, []) if n in names]
            rank = list(dict.fromkeys(rank + names))
            self._available[platform] = rank
            now = self.clock()
            ready, delayed = [], []
            for name in rank:
                key = platform, name
                _, until = self._failures.get(key, (0, None))
                if until is not None and now < until:
                    delayed.append(name)
                else:
                    if until is not None:
                        del self._failures[key]
                    ready.append(name)
            return [group for group in (ready, delayed) if group]

    def order(self, platform, names):
        return [name for group in self.groups(platform, names) for name in group]

    def record(self, platform, name, success):
        key = platform, name
        with self._lock:
            if success:
                self._failures.pop(key, None)
                return
            count, until = self._failures.get(key, (0, None))
            now = self.clock()
            if until is not None:
                if now < until:
                    return
                count = 0
            count += 1
            self._failures[key] = (count, now + self.cooldown if count >= self.threshold else None)


def _ranking_file():
    from utils.app_paths import userdata_dir
    return Path(userdata_dir()) / "download_priority.json"


priority = ParserPriority(storage=_ranking_file)


def promote_downloads(routes):
    """Apply each winning route once per completed download task."""
    for route in dict.fromkeys(routes):
        if route:
            priority.promote(*route)


def run_parsers(platform, providers, log=None, error_type=RuntimeError, *, with_route=False):
    """Try each provider once. Each provider validates its result before returning."""
    errors = []
    for name in priority.order(platform, providers):
        if log:
            log(f"尝试{platform}解析线路「{name}」")
        try:
            result = providers[name]()
        except Exception as exc:
            priority.record(platform, name, False)
            errors.append(f"{name}：{exc}")
            if log:
                log(f"线路「{name}」失败：{str(exc)[:160]}")
            continue
        priority.record(platform, name, True)
        if log:
            log(f"采用解析线路「{name}」")
        route = (platform, name)
        if with_route:
            return result, route
        # Standard media parsers return (info, formats).
        if isinstance(result, tuple) and result and isinstance(result[0], dict):
            result[0]["_download_route"] = route
        return result
    raise error_type("；".join(errors))
