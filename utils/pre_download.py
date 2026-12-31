# utils/pre_download.py
# ---------------------------------------------------------------------------
# 预下载记录：剪贴板命中白名单 → 按平台入队；空闲且冷却结束后自动开跑。
# 替代「侧栏自动下载开关 + F6 记录 + 批处理」链路。
# ---------------------------------------------------------------------------

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from typing import Dict, List, Optional, Tuple

from utils.pre_download_format import (
    PLATFORMS, format_sectioned_txt, normalize_line, atomic_text,
    failure_path, migrate_failures, read_failures, write_failures,
    parse_legacy_queue, parse_sectioned_txt,
)
from utils.logger import get_logger

log = get_logger(__name__)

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
}

SECTION_KEYS = PLATFORMS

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
        self._write_lock = threading.Lock()
        self._write_queue = deque()
        self._write_running = False
        self._write_idle = threading.Event()
        self._write_idle.set()
        self._load()

    @property
    def failed_path(self):
        return failure_path(_store_path())

    def _load(self) -> None:
        path = _store_path()
        self._load_error = None
        try:
            raw = ""
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8-sig") as f:
                    raw = f.read()
            legacy_json = raw.lstrip().startswith("{")
            if legacy_json:
                items, legacy, ts = parse_legacy_queue(json.loads(raw))
            else:
                items, legacy, ts = parse_sectioned_txt(raw)
            self.items = items
            self.last_finish_ts = float(ts or 0)
            self._rebuild_queues()
            self.failed = migrate_failures(path, legacy)
            if legacy_json or legacy or any(line.strip().lower() == "# failed" for line in raw.splitlines()):
                with open(path, "r", encoding="utf-8-sig") as f:
                    if f.read() != raw:
                        raise OSError("旧版预下载队列仍在变化，请关闭旧版后重新启动。")
                atomic_text(path, format_sectioned_txt(items, ts))
        except (OSError, ValueError) as exc:
            self._load_error = str(exc)
            log.exception("读取或迁移下载记录失败")

    def remove_failure(self, text):
        line = normalize_line(text)
        if line not in self.failed:
            return False
        self._commit(self.items, [u for u in self.failed if u != line])
        return True

    def clear_failures(self):
        self._commit(self.items, [])

    def _rebuild_queues(self) -> None:
        self.queues = {k: [] for k in PLATFORMS}
        for plat, url in self.items:
            if plat in self.queues:
                self.queues[plat].append(url)

    def flush(self, timeout: float = 3.0) -> bool:
        """等待后台队列写盘完成。"""
        return bool(self._write_idle.wait(timeout))

    def _submit_async_write(self, store_path: str, queue_text: str, failed_path: str, failed_snapshot) -> None:
        with self._write_lock:
            # 连续复制入队时，旧快照若不含失败列表变更可直接合并掉
            if failed_snapshot is None and self._write_queue and self._write_queue[-1][3] is None and self._write_queue[-1][0] == store_path:
                self._write_queue.pop()
            self._write_queue.append((store_path, queue_text, failed_path, failed_snapshot))
            if not self._write_running:
                self._write_running = True
                self._write_idle.clear()
                try:
                    threading.Thread(
                        target=self._drain_async_writes,
                        name="pre-dl-writer",
                        daemon=True,
                    ).start()
                except Exception:
                    self._write_running = False
                    self._write_queue.pop()
                    self._write_idle.set()
                    raise

    def _drain_async_writes(self) -> None:
        while True:
            with self._write_lock:
                if not self._write_queue:
                    self._write_running = False
                    self._write_idle.set()
                    return
                store_path, queue_text, failed_path, failed_snapshot = self._write_queue.popleft()
            try:
                atomic_text(store_path, queue_text)
                if failed_snapshot is not None:
                    write_failures(failed_path, failed_snapshot)
            except Exception:
                log.exception("后台保存预下载队列失败")

    def _commit(self, items, failed, *, finished_at=None, force=False):
        self.flush(timeout=3.0)
        if self._load_error:
            raise OSError(self._load_error)
        stamp = self.last_finish_ts if finished_at is None else finished_at
        queue_changed = force or items != self.items or stamp != self.last_finish_ts
        failed_changed = failed != self.failed
        if failed_changed and read_failures(self.failed_path) != self.failed:
            raise OSError("失败记录文件已在外部更改，请刷新后重试。")
        # 跨文件移动永远先写目标，避免任何一步失败时丢记录。
        add_failure = failed_changed and len(failed) > len(self.failed)
        if add_failure:
            write_failures(self.failed_path, failed)
        if queue_changed:
            try:
                atomic_text(_store_path(), format_sectioned_txt(items, stamp))
            except OSError:
                if add_failure:
                    write_failures(self.failed_path, self.failed)
                raise
        if failed_changed and not add_failure:
            try:
                write_failures(self.failed_path, failed)
            except OSError:
                if queue_changed:
                    atomic_text(_store_path(), format_sectioned_txt(self.items, self.last_finish_ts))
                raise
        self.items = items
        self.failed = failed
        self.last_finish_ts = stamp
        if queue_changed:
            self._rebuild_queues()

    def save(self) -> None:
        self._commit(self.items, self.failed, force=True)

    def list_platform(self, plat: str) -> List[str]:
        return list(self.queues.get(plat, ()))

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
        """整表替换各平台队列（预处理文件编辑落盘用）；规范化并去空行。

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
        self.replace_items(merged)

    def replace_items(self, merged):
        """写回已校验的跨平台队列，保留原有的队头优先规则。"""
        items = self._pin_priority_front(merged)
        in_queue = {u for _p, u in items}
        self._commit(items, self.failed)
        if self._priority_url not in in_queue:
            self._priority_url = ""

    def total_count(self) -> int:
        return len(self.items)

    def prioritize(self, index, item):
        """只移动选中的一条，不合并重复链接或改动失败记录。"""
        if not 0 <= index < len(self.items) or self.items[index] != item:
            return False
        if index:
            self._commit([item] + self.items[:index] + self.items[index + 1:], self.failed)
        self._priority_url = item[1]
        return True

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

    def enqueue_async(self, plat: str, text: str, *, allow_dup: bool = False) -> bool:
        """立即更新内存队列，后台线程顺序落盘（供全局剪贴板自动入队使用）。"""
        if self._load_error:
            raise OSError(self._load_error)
        plat = (plat or "").strip()
        line = normalize_line(text)
        if plat not in PLATFORMS or not line:
            return False
        if not allow_dup and any(p == plat and u == line for p, u in self.items):
            return False
        if line in self.failed:
            # 失败记录重新入队需同时修改两个文件，写入异常时由 _commit 回滚。
            return self.enqueue(plat, line, allow_dup=allow_dup)
        new_items = self.items + [(plat, line)]
        self.items = new_items
        self._rebuild_queues()
        queue_text = format_sectioned_txt(new_items, self.last_finish_ts)
        self._submit_async_write(_store_path(), queue_text, self.failed_path, None)
        return True

    def remove_at(self, plat: str, index: int) -> Optional[str]:
        plat = (plat or "").strip()
        if index < 0:
            return None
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

    def record_failure(self, text: str) -> bool:
        """手动或批处理失败时，写入独立文件，不改变自动调度冷却时间。"""
        line = normalize_line(text)
        if not line or line in self.failed:
            return False
        remaining = [(p, u) for p, u in self.items if u != line]
        self._commit(remaining, self.failed + [line])
        self._forget_priority(line)
        return True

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


def is_forced_retry(page) -> bool:
    """仅「无法处理」发起的当前任务跳过记录，保持开关和持久化设置不变。"""
    win = page.window()
    retry = getattr(win, "_failed_retry_url", "")
    return bool(
        retry and getattr(win, "_pre_dl_running", False)
        and retry == win._pre_dl_current_url
        and win._pre_dl_page_for(win._pre_dl_current_plat) is page
    )


def note_parse_failed(page) -> None:
    """解析已经失败，预下载不必再空等「也许马上会开始下载」。"""
    page._pre_dl_hard_fail = True


def pre_download_idle_action(*, saw_download, hard_fail, gap_rounds, max_gap=4):
    """页面已空闲、本条还没成功时，决定立刻失败还是再等一会儿。

    返回 (action, gap_rounds)。action 是 finish_fail 或 wait_gap。
    解析失败和已经真下过的失败都立刻收口；解析到下载之间的空档才续等。
    """
    rounds = int(gap_rounds or 0)
    if saw_download or hard_fail:
        return "finish_fail", rounds
    rounds += 1
    if rounds < int(max_gap):
        return "wait_gap", rounds
    return "finish_fail", rounds


def remember_download(page, text):
    """解析开始时固定原始输入，防止下载结束前用户修改输入框。"""
    page._pre_dl_hard_fail = False
    win = page.window()
    page._manual_download_text = ""
    if getattr(win, "_pre_dl_running", False) and win._pre_dl_page_for(win._pre_dl_current_plat) is page:
        return  # 自动任务由主窗口按原队列记录结算
    batch = getattr(win, "page_douyin", None)
    if getattr(batch, "_batch_active", False) and batch._batch_page(batch._batch_current_platform) is page:
        return  # 批处理按原行和任务世代号结算
    page._manual_download_text = text


def report_download_failure(page, *, batch_line=None):
    """所有写入都在界面线程进行，使用主窗口的同一个存储实例。"""
    win = page.window()
    store = getattr(win, "_pre_dl_store", None)
    text = batch_line if batch_line is not None else getattr(page, "_manual_download_text", "")
    if store is None or not text:
        return
    if batch_line is None and not win._detect_pre_download_platform(text):
        return
    if getattr(win, "_pre_dl_running", False) and normalize_line(text) == normalize_line(win._pre_dl_current_url):
        return
    try:
        if store.record_failure(text):
            win._refresh_pre_dl_panels()
    except OSError:
        log.exception("无法保存下载失败记录")
        win._show_pre_dl_switch_toast("失败记录未保存", hint="请检查磁盘空间和权限", err=1, accent="err")
