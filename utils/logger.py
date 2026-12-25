# utils/logger.py
# ---------------------------------------------------------------------------
# 全站日志：写到 log/app.log（滚动备份），方便用户反馈与本地排错。
# 用法：
#   from utils.logger import get_logger
#   log = get_logger(__name__)
#   log.info("启动")
#   log.exception("出错")   # 在 except 块内，会带堆栈
# ---------------------------------------------------------------------------

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
import atexit
import queue
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from typing import Optional

_LOG_RETENTION_HOURS = 24.0
_CRASH_KEEP_HOURS = 24.0 * 7  # 崩溃栈保留 7 天
_CRASH_KEEP_LAST = 20  # 且最多 20 个
_CRASH_NAME_LEN = len("crash_YYYYMMDD_HHMMSS.log")

_CONFIGURED = False
_FILE_LOGGING_SUSPENDED = False
_LOG_QUEUE = None
_LOG_LISTENER = None
_LOG_FILE_HANDLER = None
_ATEXIT_REGISTERED = False


class _NonBlockingQueueHandler(QueueHandler):
    """QueueHandler that never blocks the caller thread if the queue is full."""

    def enqueue(self, record):
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            pass
_LOG_DIR: Optional[str] = None


def _records_dir() -> str:
    """Log directory (log/). Name kept for call-site compatibility."""
    global _LOG_DIR
    if _LOG_DIR:
        return _LOG_DIR
    try:
        from utils.app_paths import log_dir
        d = log_dir()
    except Exception:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        d = os.path.join(root, "log")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            d = root
    _LOG_DIR = d
    return d


def _purge_old_logs(max_age_hours: float = _LOG_RETENTION_HOURS) -> None:
    """删除超过 max_age_hours 的滚动备份日志（app.log.1 / .2 / ...）。

    当前 app.log 正在写入，不动；备份按文件修改时间判断，超龄即删。
    这样 data/ 里最多只有最近一天的有效日志，不会越堆越多分不清。
    """
    try:
        d = _records_dir()
        cutoff = time.time() - float(max_age_hours or _LOG_RETENTION_HOURS) * 3600
        removed = 0
        for name in os.listdir(d):
            if not name.startswith("app.log."):
                continue
            p = os.path.join(d, name)
            try:
                if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                    os.remove(p)
                    removed += 1
            except Exception:
                continue
        if removed:
            root = logging.getLogger("deskassist")
            root.info("已清理 %s 小时前的滚动日志 %s 个", int(max_age_hours), removed)
    except Exception:
        pass


def _crash_log_stamp(name: str, path: str) -> float:
    """启动时刻优先取文件名里的时间戳；解析失败再退回 mtime。"""
    if (
        name.startswith("crash_")
        and name.endswith(".log")
        and len(name) == _CRASH_NAME_LEN
    ):
        try:
            return datetime.strptime(name[6:-4], "%Y%m%d_%H%M%S").timestamp()
        except ValueError:
            pass
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def purge_old_crash_logs(
    crash_dir: Optional[str] = None,
    keep_path: str = "",
    keep_hours: float = _CRASH_KEEP_HOURS,
    keep_last: int = _CRASH_KEEP_LAST,
) -> int:
    """启动时清理 crash_*.log。

    空文件 = 每次正常启动都会预建、但从未真正崩溃的占位，除本次正在
    写的 keep_path 之外一律删掉；有内容（真崩溃栈）的才保留：
    最近 keep_hours 小时内，且最多 keep_last 个（交集）。
    keep_path 是本次正在写入的文件，始终保留。返回删除个数。
    """
    try:
        d = crash_dir or _records_dir()
        names = [
            n for n in os.listdir(d)
            if n.startswith("crash_") and n.endswith(".log")
        ]
    except OSError:
        return 0

    now = time.time()
    cutoff = now - float(keep_hours or _CRASH_KEEP_HOURS) * 3600
    last_n = max(0, int(keep_last if keep_last is not None else _CRASH_KEEP_LAST))
    keep_abs = ""
    if keep_path:
        keep_abs = os.path.normcase(os.path.abspath(keep_path))

    items = []
    for name in names:
        p = os.path.join(d, name)
        if not os.path.isfile(p):
            continue
        items.append((_crash_log_stamp(name, p), p))
    items.sort(key=lambda x: x[0], reverse=True)

    keep = set()
    if keep_abs:
        keep.add(keep_abs)
    # 空占位文件除本次外全删；真崩溃栈才参与 7 天 / 最多 20 个 的保留
    real_cnt = 0
    for stamp, p in items:
        if os.path.normcase(os.path.abspath(p)) in keep:
            continue
        empty = True
        try:
            empty = os.path.getsize(p) <= 0
        except OSError:
            empty = True
        if empty:
            continue
        # 7 天内 且 最多 20 个（取交集）
        if real_cnt < last_n and stamp >= cutoff:
            keep.add(os.path.normcase(os.path.abspath(p)))
            real_cnt += 1

    removed = 0
    for _stamp, p in items:
        if os.path.normcase(os.path.abspath(p)) in keep:
            continue
        try:
            os.remove(p)
            removed += 1
        except Exception:
            continue
    return removed


_FH_HISTORY = "faulthandler_history.log"
_FH_HISTORY_MAX = 2 * 1024 * 1024


def archive_crash_logs(crash_dir: Optional[str] = None, keep_path: str = "") -> int:
    """把上次及更早、非空的 crash_*.log 追加进持久的 faulthandler_history.log。

    必须在 purge_old_crash_logs 之前调用。已归档过的文件（按文件名）不会重复追加；
    历史文件超过 2MB 时滚成 .1。返回本次归档个数。
    """
    try:
        d = crash_dir or _records_dir()
        hist = os.path.join(d, _FH_HISTORY)
        try:
            if os.path.isfile(hist) and os.path.getsize(hist) > _FH_HISTORY_MAX:
                os.replace(hist, hist + ".1")
        except OSError:
            pass
        done = set()
        for path in (hist, hist + ".1"):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if line.startswith("=== archived "):
                            done.add(line.split()[2])
            except OSError:
                pass
        keep_abs = os.path.normcase(os.path.abspath(keep_path)) if keep_path else ""
        n = 0
        for name in sorted(os.listdir(d)):
            if not (name.startswith("crash_") and name.endswith(".log")):
                continue
            p = os.path.join(d, name)
            if keep_abs and os.path.normcase(os.path.abspath(p)) == keep_abs:
                continue
            if name in done or not os.path.isfile(p) or os.path.getsize(p) <= 0:
                continue
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                body = f.read()
            note = ""
            if "code 0x8001010d" in body[:80]:
                note = "  (疑似良性：COM RPC_E_CANTCALLBACK_INCALL，进程通常继续运行)"
            with open(hist, "a", encoding="utf-8") as out:
                out.write("=== archived %s %s%s\n" % (
                    name, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), note))
                out.write(body.rstrip() + "\n\n")
            n += 1
        return n
    except Exception:
        return 0


def install_exception_hooks(logger: Optional[logging.Logger] = None) -> None:
    """未捕获异常写进 app.log。

    pythonw 没有 stderr；而且 PyQt5 在 sys.excepthook 仍是默认值时，槽函数里
    任何未捕获异常都会 qFatal() 直接终止进程。装上钩子后只记日志、不再中断。
    """
    import sys
    import threading
    import traceback

    log = logger or get_logger("excepthook")

    def _fmt(exc_type, exc, tb):
        return "".join(traceback.format_exception(exc_type, exc, tb))

    def _sys_hook(exc_type, exc, tb):
        if exc_type is not None and issubclass(exc_type, (KeyboardInterrupt,)):
            sys.__excepthook__(exc_type, exc, tb)
            return
        try:
            log.error("未捕获异常（主线程/Qt 槽）\n%s", _fmt(exc_type, exc, tb))
        except Exception:
            pass

    def _thread_hook(args):
        if args.exc_type is SystemExit:
            return
        try:
            name = getattr(args.thread, "name", "?")
            log.error("线程 %s 未捕获异常\n%s", name,
                      _fmt(args.exc_type, args.exc_value, args.exc_traceback))
        except Exception:
            pass

    def _unraisable(unraisable):
        try:
            log.error("不可抛出异常 %s: %r\n%s",
                      getattr(unraisable, "err_msg", "") or "",
                      getattr(unraisable, "object", None),
                      _fmt(unraisable.exc_type, unraisable.exc_value,
                           unraisable.exc_traceback))
        except Exception:
            pass

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook
    sys.unraisablehook = _unraisable


def flush_logging(timeout: float = 2.0) -> None:
    """等待后台日志队列写完并刷盘，避免退出或切文件时丢日志。"""
    q = _LOG_QUEUE
    if q is not None:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while not q.empty() and time.monotonic() < deadline:
            time.sleep(0.01)
    fh = _LOG_FILE_HANDLER
    if fh is not None:
        try:
            fh.flush()
        except Exception:
            pass


def _stop_async_listener() -> None:
    global _LOG_QUEUE, _LOG_LISTENER, _LOG_FILE_HANDLER
    listener = _LOG_LISTENER
    _LOG_LISTENER = None
    if listener is not None:
        try:
            listener.stop()
        except Exception:
            pass
    fh = _LOG_FILE_HANDLER
    _LOG_FILE_HANDLER = None
    if fh is not None:
        try:
            fh.flush()
        except Exception:
            pass
        try:
            fh.close()
        except Exception:
            pass
    _LOG_QUEUE = None


def shutdown_logging() -> None:
    """进程退出前收尾后台日志线程并关闭文件句柄。"""
    _stop_async_listener()


def suspend_file_logging() -> None:
    """关掉 app.log 并拦住重新打开。导入 / 重置要替换或删除这个文件。

    程序开着时日志句柄占着 app.log，Windows 上无法改名或删除。
    挂一个空处理器，避免没处可写时把记录打到 stderr（pythonw 下会把进程打崩）。
    """
    global _CONFIGURED, _FILE_LOGGING_SUSPENDED
    _FILE_LOGGING_SUSPENDED = True
    root = logging.getLogger("deskassist")
    for handler in list(root.handlers):
        try:
            root.removeHandler(handler)
        except Exception:
            pass
        try:
            handler.flush()
        except Exception:
            pass
        try:
            handler.close()
        except Exception:
            pass
    _stop_async_listener()
    if not any(isinstance(handler, logging.NullHandler) for handler in root.handlers):
        root.addHandler(logging.NullHandler())
    _CONFIGURED = False


def resume_file_logging() -> None:
    """恢复写入 app.log。"""
    global _CONFIGURED, _FILE_LOGGING_SUSPENDED
    _FILE_LOGGING_SUSPENDED = False
    root = logging.getLogger("deskassist")
    for handler in list(root.handlers):
        if isinstance(handler, logging.NullHandler):
            try:
                root.removeHandler(handler)
            except Exception:
                pass
    _CONFIGURED = False
    _ensure_root_configured()


def _ensure_root_configured() -> None:
    global _CONFIGURED, _LOG_QUEUE, _LOG_LISTENER, _LOG_FILE_HANDLER, _ATEXIT_REGISTERED
    if _FILE_LOGGING_SUSPENDED:
        return
    if _CONFIGURED:
        return
    _CONFIGURED = True

    _purge_old_logs()

    root = logging.getLogger("deskassist")
    root.setLevel(logging.DEBUG)
    # 避免重复 handler（热重载 / 多次 import）
    if root.handlers:
        return

    log_path = os.path.join(_records_dir(), "app.log")
    try:
        fh = RotatingFileHandler(
            log_path,
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s:%(lineno)d — %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        q = queue.Queue(maxsize=8192)
        qh = _NonBlockingQueueHandler(q)
        qh.setLevel(logging.DEBUG)
        listener = QueueListener(q, fh, respect_handler_level=True)
        listener.start()
        _LOG_QUEUE = q
        _LOG_FILE_HANDLER = fh
        _LOG_LISTENER = listener
        if not _ATEXIT_REGISTERED:
            atexit.register(shutdown_logging)
            _ATEXIT_REGISTERED = True
        root.addHandler(qh)
    except Exception:
        # 写盘失败时至少不拖垮启动
        sh = logging.StreamHandler()
        sh.setLevel(logging.WARNING)
        sh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s — %(message)s"
        ))
        root.addHandler(sh)

    # 降噪第三方库
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)


def get_logger(name: str = "deskassist") -> logging.Logger:
    """返回命名 logger。name 建议传 __name__。"""
    _ensure_root_configured()
    if not name or name == "deskassist":
        return logging.getLogger("deskassist")
    # 统一挂到 deskassist 树下，便于过滤
    if name.startswith("deskassist"):
        return logging.getLogger(name)
    return logging.getLogger(f"deskassist.{name}")


def ignored(logger: logging.Logger, msg: str, *args) -> None:
    """except 里选择吞掉时调用：不改变容错，只把堆栈写到 debug。"""
    logger.debug(msg, *args, exc_info=True)


def log_user_error(logger: logging.Logger, message: str, exc: BaseException) -> None:
    """站点拒绝、链接无效这类预期失败只记原因。其它异常仍带堆栈。"""
    if isinstance(exc, ValueError):
        logger.warning("%s：%s", message, exc)
        return
    logger.exception("%s", message)


def log_path() -> str:
    """当前日志文件路径（供关于页/排错说明引用）。"""
    return os.path.join(_records_dir(), "app.log")
