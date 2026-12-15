"""预下载队列格式，供运行时与启动阶段的数据迁移共用。"""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import List, Optional, Tuple


PLATFORMS = (
    "douyin",
    "qishui",
    "bilibili",
    "youtube",
    "jimeng",
    "liblib",
    "xvideos",
    "pornhub",
    "missav",
    "xcom",
    "ehentai",
    "pixiv",
    "hitomi",
    "nhentai",
)

FAILED_PLAT = "failed"


def parse_sectioned_txt(text: str) -> Tuple[List[Tuple[str, str]], List[str], float]:
    """Parse human-readable pre_download.txt (# section / one URL per line)."""
    items: List[Tuple[str, str]] = []
    failed: List[str] = []
    last_finish_ts = 0.0
    cur: Optional[str] = None
    seen_items = set()
    seen_failed = set()
    for raw in (text or "").splitlines():
        stripped = (raw or "").strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            body = stripped[1:].strip()
            low = body.lower()
            if low.startswith("last_finish_ts"):
                _, _, rest = body.partition("=")
                try:
                    last_finish_ts = float(rest.strip() or 0)
                except (TypeError, ValueError):
                    last_finish_ts = 0.0
                continue
            key = body.split()[0].lower() if body else ""
            if key == FAILED_PLAT or key in PLATFORMS:
                cur = key
            else:
                cur = None
            continue
        url = normalize_line(stripped)
        if not url or cur is None:
            continue
        if cur == FAILED_PLAT:
            if url not in seen_failed:
                seen_failed.add(url)
                failed.append(url)
        elif cur in PLATFORMS:
            key = (cur, url)
            if key not in seen_items:
                seen_items.add(key)
                items.append(key)
    return items, failed, last_finish_ts


def format_sectioned_txt(
    items: List[Tuple[str, str]],
    last_finish_ts: float,
) -> str:
    lines: List[str] = [f"# last_finish_ts={float(last_finish_ts or 0)}", ""]
    current = None
    written = set()
    for plat, url in items:
        if plat != current:
            if current is not None:
                lines.append("")
            lines.append(f"# {plat}")
            written.add(plat)
            current = plat
        lines.append(url)
    lines.append("")
    for plat in PLATFORMS:
        if plat not in written:
            lines.extend([f"# {plat}", ""])
    return "\n".join(lines)


def normalize_line(text: str) -> str:
    """与速存记录一致：压空白为单空格。"""
    return " ".join(((text or "").strip()).split())


def _parse_pairs(raw) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if not isinstance(raw, list):
        return out
    seen = set()
    for item in raw:
        plat, url = "", ""
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            plat, url = str(item[0] or ""), str(item[1] or "")
        elif isinstance(item, dict):
            plat = str(item.get("platform") or item.get("plat") or "")
            url = str(item.get("url") or item.get("text") or "")
        plat = plat.strip()
        url = normalize_line(url)
        if plat not in PLATFORMS or not url:
            continue
        key = (plat, url)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _parse_failed_urls(raw) -> List[str]:
    """兼容 ["url"] / [["plat","url"]] / [{"url":...}]。"""
    out: List[str] = []
    if not isinstance(raw, list):
        return out
    seen = set()
    for item in raw:
        url = ""
        if isinstance(item, str):
            url = normalize_line(item)
        elif isinstance(item, (list, tuple)) and item:
            url = normalize_line(str(item[-1] if len(item) >= 2 else item[0] or ""))
        elif isinstance(item, dict):
            url = normalize_line(str(item.get("url") or item.get("text") or ""))
        if not url or url in seen:
            continue
        seen.add(url)
        out.append(url)
    return out


def parse_legacy_queue(data):
    """Read both ordered items and older per-platform queues, including deferred retries."""
    items = _parse_pairs(data.get("items"))
    queues = data.get("queues")
    if not items and isinstance(queues, dict):
        items = _parse_pairs([
            (plat, url) for plat in PLATFORMS if isinstance(queues.get(plat), list)
            for url in queues[plat]
        ])
    deferred = _parse_pairs(data.get("deferred"))
    moved = set(deferred)
    items = [item for item in items if item not in moved] + deferred
    queued = {url for _, url in items}
    failed = [url for url in _parse_failed_urls(data.get("failed")) if url not in queued]
    try:
        timestamp = float(data.get("last_finish_ts") or 0)
    except (ValueError, TypeError):
        timestamp = 0.0
    return items, failed, timestamp

def failure_path(queue_path):
    return Path(queue_path).with_name("failed_downloads.txt")


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False,
                                encoding="utf-8", newline="\n", suffix=".tmp") as f:
            tmp = Path(f.name)
            f.write(text)
        os.replace(tmp, path)
    except UnicodeEncodeError as exc:
        raise OSError("记录无法保存为 UTF-8 文本") from exc
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def read_failures(path):
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return []
    except UnicodeError as exc:
        raise OSError("请将失败记录文件保存为 UTF-8 编码。") from exc
    return list(dict.fromkeys(normalize_line(line) for line in lines if line.strip()))


def write_failures(path, records):
    atomic_text(path, "".join(line + "\n" for line in records))


def migrate_failures(queue_path, legacy):
    """先合并并验证独立文件，再允许调用方移除旧分段。重复启动不会重复追加。"""
    path = failure_path(queue_path)
    existing = read_failures(path)
    merged = list(dict.fromkeys(existing + legacy))
    if merged != existing or not path.exists():
        write_failures(path, merged)
        if read_failures(path) != merged:
            raise OSError("无法处理记录校验失败")
    return merged
