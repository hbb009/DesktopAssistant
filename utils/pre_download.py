# utils/pre_download.py
# ---------------------------------------------------------------------------
# 预下载记录：剪贴板命中白名单 → 按平台入队；空闲且冷却结束后自动开跑。
# 替代「侧栏自动下载开关 + F6 记录 + 批处理」链路。
# ---------------------------------------------------------------------------

from __future__ import annotations

import json
import os
import time
from collections import deque
from tempfile import NamedTemporaryFile
from typing import Callable, Dict, List, Optional, Tuple

from utils.pre_download_format import (
    FAILED_PLAT, PLATFORMS, format_sectioned_txt, normalize_line,
    parse_legacy_queue, parse_sectioned_txt,
)
from utils.logger import get_logger

log = get_logger(__name__)

FAILED_LABEL = "无法处理"

PLAT_LABEL = {
    "douyin": "抖音",
    "qishui": "汽水音乐",
    "bilibili": "B站",
    "youtube": "YouTube",
    "jimeng": "即梦",
    "liblib": "LibTV",
    "xvideos": "XVideos",
    "pornhub": "Pornhub",
    "missav": "MissAV",
    "xcom": "x.com",
    "ehentai": "e-hentai",
    "pixiv": "Pixiv",
    "hitomi": "hitomi.la",
    "nhentai": "nhentai.net",
    FAILED_PLAT: FAILED_LABEL,
}

# 预处理文件分段：六平台 + 无法处理
SECTION_KEYS = PLATFORMS + (FAILED_PLAT,)

# 平台 → 关于页 clipboard_auto.whitelist 键
PLAT_WHITELIST_KEY = {
    "douyin": "douyin",
    "qishui": "qishui",
    "bilibili": "bilibili",
    "youtube": "youtube",
    "jimeng": "other",
    "liblib": "other",
    "xvideos": "other",
    "pornhub": "other",
    "missav": "other",
    "xcom": "other",
    "ehentai": "gallery_eh",
    "pixiv": "gallery_pixiv",
    "hitomi": "gallery_hitomi",
    "nhentai": "gallery_nhentai",
}

# 预下载结束后 / 打开自动处理开关后，再次自动激活的间隔（秒）
COOLDOWN_SEC = 3.0


def _store_path() -> str:
    """Canonical path: userdata/pre_download.txt."""
    try:
        from utils.app_paths import records_file
        return records_file("pre_download.txt")
    except Exception:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        d = os.path.join(root, "userdata")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        return os.path.join(d, "pre_download.txt")


class PreDownloadStore:
    """持久化跨平台预下载队列 + 无法处理列表 + 冷却时间戳。

    items 是文件中保存的总下载顺序。取消一条就把它挪到 items 末尾
    并立刻 save；重开程序仍从队头继续。queues 由 items 派生，给分平台列表用。
    failed 是解析失败/无法下载的 URL，不参与自动处理。
    """

    def __init__(self):
        self.queues: Dict[str, List[str]] = {k: [] for k in PLATFORMS}
        self.items: List[Tuple[str, str]] = []
        self.failed: List[str] = []
        self.last_finish_ts: float = 0.0
        # 重新处理排到队头的链接。编辑器按分段重写队列时仍把它留在最前，
        # 直到这条离开队列。不写入文件。
        self._priority_url = ""
        self._load()

    def _load(self) -> None:
        path = _store_path()
        if not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = f.read()
            if raw.lstrip().startswith("{"):
                # tolerate JSON content in .txt once (e.g. older write)
                data = json.loads(raw)
                if not isinstance(data, dict):
                    return
                items, failed, ts = parse_legacy_queue(data)
            else:
                items, failed, ts = parse_sectioned_txt(raw)
            self.items = items
            self.failed = failed
            self.last_finish_ts = float(ts or 0)
            in_queue = {u for _p, u in self.items}
            self.failed = [u for u in self.failed if u not in in_queue]
            self._rebuild_queues()
        except Exception:
            log.exception("load pre_download failed path=%s", path)

    def _rebuild_queues(self) -> None:
        self.queues = {k: [] for k in PLATFORMS}
        for plat, url in self.items:
            if plat in self.queues:
                self.queues[plat].append(url)

    def _commit(self, items, failed, *, finished_at=None):
        """只在替换队列文件成功后发布内存状态；写入错误交给操作入口处理。"""
        path = _store_path()
        parent = os.path.dirname(path) or "."
        stamp = self.last_finish_ts if finished_at is None else finished_at
        text = format_sectioned_txt(items, failed, stamp)
        os.makedirs(parent, exist_ok=True)
        tmp = None
        try:
            with NamedTemporaryFile(mode="w", dir=parent, delete=False,
                                    encoding="utf-8", newline="\n", suffix=".tmp") as f:
                tmp = f.name
                f.write(text)
            os.replace(tmp, path)
        except UnicodeEncodeError as exc:
            raise OSError("队列内容无法保存为 UTF-8 文本") from exc
        finally:
            if tmp is not None and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    log.exception("清理预下载临时文件失败")
        self.items = items
        self.failed = failed
        self.last_finish_ts = stamp
        self._rebuild_queues()

    def save(self) -> None:
        self._commit(self.items, self.failed)

    def list_platform(self, plat: str) -> List[str]:
        if plat == FAILED_PLAT:
            return list(self.failed)
        return list(self.queues.get(plat) or [])

    def _forget_priority(self, url: str) -> None:
        line = normalize_line(url)
        if line and line == getattr(self, "_priority_url", ""):
            self._priority_url = ""

    def _pin_priority_front(self, items: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """编辑器按平台分段重排后，把重新处理的那条留在队头。"""
        priority = normalize_line(getattr(self, "_priority_url", "") or "")
        if not priority:
            return items
        idx = next((i for i, (_plat, url) in enumerate(items) if url == priority), -1)
        if idx <= 0:
            return items
        picked = items[idx]
        return [picked] + items[:idx] + items[idx + 1:]

    def replace_queues(self, queues: Dict[str, List[str]]) -> None:
        """整表替换六平台队列 + 无法处理（预处理文件编辑落盘用）；规范化并去空行。

        分段顺序仍是编辑结果。若刚用「重新处理」把某条放到队头，这里继续把它留在最前。
        """
        previous = set(self.items)
        groups = {plat: deque() for plat in PLATFORMS}
        trailing = []
        seen = set()
        for k in PLATFORMS:
            raw = (queues or {}).get(k) or []
            if not isinstance(raw, list):
                raw = []
            pending = []
            for x in raw:
                line = normalize_line(str(x))
                key = (k, line)
                if not line or key in seen:
                    continue
                seen.add(key)
                pending.append(key)
                if key in previous:
                    groups[k].append(pending)
                    pending = []
            trailing.extend(pending)
        # 旧记录仍占原平台的位置；插在旧记录前的新行与它一起写入。
        merged = []
        for old_item in self.items:
            plat, _ = old_item
            if old_item in seen and groups[plat]:
                merged.extend(groups[plat].popleft())
        merged.extend(trailing)
        items = self._pin_priority_front(merged)
        in_queue = {u for _p, u in items}
        failed: List[str] = []
        seen_f = set()
        raw_f = (queues or {}).get(FAILED_PLAT) or []
        if not isinstance(raw_f, list):
            raw_f = []
        for x in raw_f:
            line = normalize_line(str(x))
            if not line or line in seen_f or line in in_queue:
                continue
            seen_f.add(line)
            failed.append(line)
        self._commit(items, failed)
        if self._priority_url not in in_queue:
            self._priority_url = ""

    def total_count(self) -> int:
        return len(self.items)

    def requeue(self, plat: str, text: str) -> str:
        """把这条链接放回普通队列的队头，和复制入队是同一条记录。

        已经在队列里就挪到最前，不另建任务。在「无法处理」里就拿回来。
        当前有一条正在下时，它还在队列里，收口删掉它之后，下一条就是这一条。
        返回 "next"（已排到下一条）、"same"（本来就在队头）、""（平台或链接无效）。
        """
        items, failed, status = place_in_queue(self.items, self.failed, plat, text)
        if not status:
            return ""
        if status != "same":
            self._commit(items, failed)
        self._priority_url = normalize_line(text)
        return status

    def enqueue(self, plat: str, text: str, *, allow_dup: bool = False) -> bool:
        """入队；默认同平台去重。成功返回 True。"""
        plat = (plat or "").strip()
        line = normalize_line(text)
        if plat not in PLATFORMS or not line:
            return False
        if not allow_dup and any(p == plat and u == line for p, u in self.items):
            return False
        # 再次复制同一链接 = 准备重试，从「无法处理」拿回队列
        failed = [u for u in self.failed if u != line]
        self._commit(self.items + [(plat, line)], failed)
        return True

    def remove_at(self, plat: str, index: int) -> Optional[str]:
        plat = (plat or "").strip()
        if index < 0:
            return None
        if plat == FAILED_PLAT:
            if index >= len(self.failed):
                return None
            u = self.failed[index]
            self._commit(self.items, self.failed[:index] + self.failed[index + 1:])
            return u
        if plat not in PLATFORMS:
            return None
        n = 0
        for i, (p, u) in enumerate(self.items):
            if p != plat:
                continue
            if n == index:
                self._commit(self.items[:i] + self.items[i + 1:], self.failed)
                self._forget_priority(u)
                return u
            n += 1
        return None

    def clear_platform(self, plat: str) -> int:
        plat = (plat or "").strip()
        if plat == FAILED_PLAT:
            n = len(self.failed)
            if n:
                self._commit(self.items, [])
            return n
        items = [item for item in self.items if item[0] != plat]
        n = len(self.items) - len(items)
        if n:
            removed = self.queues.get(plat, [])
            self._commit(items, self.failed)
            if self._priority_url in removed:
                self._priority_url = ""
        return n

    def pop_next(self) -> Optional[Tuple[str, str]]:
        """FIFO 弹出队头（兼容旧调用；预下载开跑请用 peek_next + remove_match）。"""
        item = self.peek_next()
        if not item:
            return None
        plat, line = item
        self.remove_match(plat, line)
        return plat, line

    def peek_next(self) -> Optional[Tuple[str, str]]:
        """只看下一条约，不删；下载成功后再 remove_match。顺序以 items 为准。"""
        if self.items:
            return self.items[0]
        return None

    def remove_match(self, plat: str, text: str, *, finished_at=None) -> bool:
        """删除指定平台队列中第一条匹配行（规范化后比较）。成功返回 True。"""
        plat = (plat or "").strip()
        line = normalize_line(text)
        if plat not in PLATFORMS or not line:
            return False
        for i, (p, u) in enumerate(self.items):
            if p == plat and u == line:
                self._commit(self.items[:i] + self.items[i + 1:], self.failed, finished_at=finished_at)
                self._forget_priority(line)
                return True
        return False

    def rotate_front(self, plat: str) -> bool:
        """把当前队头挪到总队尾（兼容旧调用；失败请用 move_to_failed）。"""
        plat = (plat or "").strip()
        if len(self.items) < 2:
            return False
        if self.items[0][0] != plat:
            return False
        return self.move_to_end(*self.items[0])

    def move_to_failed(self, plat: str, text: str, *, finished_at=None) -> bool:
        """解析失败 / 无法下载：移出自动队列，写入「无法处理」。"""
        plat = (plat or "").strip()
        line = normalize_line(text)
        if not line:
            return False
        for index, (queued_plat, record) in enumerate(self.items):
            if queued_plat == plat and record == line:
                failed = self.failed if record in self.failed else self.failed + [record]
                self._commit(self.items[:index] + self.items[index + 1:], failed, finished_at=finished_at)
                self._forget_priority(line)
                return True
        return False

    def can_move_to_end(self) -> bool:
        """整表至少 2 条才能把当前条排到最后。"""
        return len(self.items) > 1

    def move_to_end(self, plat: str, text: str) -> bool:
        """用户取消：把该条挪到 items / 对应平台队列的最后一位，立刻落盘。"""
        plat = (plat or "").strip()
        line = normalize_line(text)
        if plat not in PLATFORMS or not line:
            return False
        if len(self.items) <= 1:
            return False
        idx = None
        for i, (p, u) in enumerate(self.items):
            if p == plat and u == line:
                idx = i
                break
        if idx is None:
            return False
        self._commit(self.items[:idx] + self.items[idx + 1:] + [self.items[idx]], self.failed)
        self._forget_priority(line)
        return True

    def mark_finished(self) -> None:
        self._commit(self.items, self.failed, finished_at=time.time())

    def cooldown_remaining(self) -> float:
        if self.last_finish_ts <= 0:
            return 0.0
        left = COOLDOWN_SEC - (time.time() - self.last_finish_ts)
        return max(0.0, left)

    def can_activate(self) -> bool:
        return self.cooldown_remaining() <= 0 and self.total_count() > 0


def place_in_queue(
    items: List[Tuple[str, str]],
    failed: List[str],
    plat: str,
    text: str,
) -> Tuple[List[Tuple[str, str]], List[str], str]:
    """把一条链接放到普通队列最前。不改传入的列表。

    同一链接在各平台和「无法处理」里只留这一份。已经在队头则返回 same。
    """
    plat = (plat or "").strip()
    line = normalize_line(text)
    old_items = [(str(p), normalize_line(str(u))) for p, u in (items or [])]
    old_failed = [normalize_line(str(u)) for u in (failed or []) if normalize_line(str(u))]
    if plat not in PLATFORMS or not line:
        return old_items, old_failed, ""
    kept = [(p, u) for p, u in old_items if u != line]
    new_failed = [u for u in old_failed if u != line]
    new_items = [(plat, line)] + kept
    if new_items == old_items and new_failed == old_failed:
        return new_items, new_failed, "same"
    return new_items, new_failed, "next"


def reclassify_failed(
    queues: Dict[str, List[str]],
    detect_platform: Callable[[str], str],
) -> Tuple[int, int]:
    """Re-detect FAILED_PLAT URLs with current whitelist; move hits into platform queues.

    Mutates queues in place. Returns (moved, still_failed).
    detect_platform matches ui_main._detect_pre_download_platform (plat key or "").
    """
    failed = list((queues or {}).get(FAILED_PLAT) or [])
    still: List[str] = []
    moved = 0
    for raw in failed:
        line = normalize_line(str(raw))
        if not line:
            continue
        plat = ""
        try:
            plat = (detect_platform(line) or "").strip()
        except Exception:
            log.exception("reclassify detect failed url=%s", line[:80])
            plat = ""
        if plat and plat in PLATFORMS:
            q = queues.setdefault(plat, [])
            if not isinstance(q, list):
                q = []
                queues[plat] = q
            if line not in q:
                q.append(line)
            moved += 1
        else:
            still.append(line)
    queues[FAILED_PLAT] = still
    return moved, len(still)
