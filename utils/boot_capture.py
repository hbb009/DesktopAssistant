# utils/boot_capture.py
# 开机员：枚举当前已打开的资源管理器目录（含 Win11 全部标签）。
from __future__ import annotations

import ctypes
import gc
import os
import re
from urllib.parse import unquote, urlparse

from utils.logger import get_logger

log = get_logger(__name__)

_S_OK = 0
_S_FALSE = 1
_ARCHIVE_IN_PATH = re.compile(r"\.(?:zip|cab|7z|rar)(?:\\|$)", re.I)


def _as_hresult(hr: int) -> int:
    hr = int(hr)
    if hr >= 0x80000000:
        hr -= 0x100000000
    return hr


def _coinitialize() -> bool:
    """在本线程初始化 COM。返回 True 表示由这次调用初始化，结束时要 CoUninitialize。"""
    hr = _as_hresult(ctypes.windll.ole32.CoInitialize(None))
    if hr == _S_OK:
        return True
    if hr == _S_FALSE:
        return False
    raise OSError("COM 初始化失败：0x%08X" % (hr & 0xFFFFFFFF))


def _couninitialize(owned: bool) -> None:
    if owned:
        ctypes.windll.ole32.CoUninitialize()


def _is_special_shell_path(path: str) -> bool:
    s = (path or "").strip()
    if not s:
        return True
    low = s.lower()
    if s.startswith("::") or "::{" in s:
        return True
    if low.startswith("shell:"):
        return True
    if low.startswith(("http://", "https://", "ftp://", "ms-")):
        return True
    return False


def _is_archive_virtual(path: str) -> bool:
    low = (path or "").replace("/", "\\").lower()
    return bool(_ARCHIVE_IN_PATH.search(low))


def _path_from_location_url(loc: str) -> str:
    loc = (loc or "").strip()
    if not loc.lower().startswith("file:"):
        return ""
    try:
        parsed = urlparse(loc)
    except Exception:
        return ""
    if parsed.scheme.lower() != "file":
        return ""
    if parsed.netloc:
        path = "\\\\" + parsed.netloc + unquote(parsed.path or "")
    else:
        path = unquote(parsed.path or "")
        if path.startswith("/") and len(path) >= 3 and path[2] == ":":
            path = path[1:]
    return path.replace("/", "\\")


def _window_folder_path(window) -> str:
    path = ""
    try:
        path = str(window.Document.Folder.Self.Path or "")
    except Exception:
        path = ""
    if path:
        return path.strip()
    try:
        loc = str(window.LocationURL or "")
    except Exception:
        loc = ""
    return _path_from_location_url(loc).strip()


def _is_explorer_window(window) -> bool:
    try:
        full = str(window.FullName or "")
    except Exception:
        return False
    return os.path.basename(full).lower() == "explorer.exe"


def list_open_explorer_folders() -> list:
    """返回当前资源管理器里已经打开的真实文件夹（含同一窗口的全部标签）。

    每项为 {"name": 显示名, "path": 绝对路径}。跳过非 explorer、CLSID/虚拟路径、
    压缩包内路径，以及 os.path.isdir 不成立的项。同路径按 normcase(abspath) 去重。
    可在任意线程调用；本函数自己处理 CoInitialize，已初始化的线程不会再拆掉 COM。
    """
    try:
        import win32com.client
    except ImportError as exc:
        raise OSError("缺少 pywin32，无法读取已打开的目录。") from exc

    owned = _coinitialize()
    try:
        # COM 对象全部在 _collect_open_folders 里创建；它返回后局部变量随之释放，
        # 再 gc 一次，确保所有接口在 CoUninitialize 之前释放（否则对象在 COM 关闭后
        # 才被回收，可能访问违规）。
        return _collect_open_folders(win32com.client)
    finally:
        gc.collect()
        _couninitialize(owned)


def _collect_open_folders(com_client) -> list:
    shell = com_client.Dispatch("Shell.Application")
    out = []
    seen = set()
    try:
        windows = list(shell.Windows())
    except Exception:
        log.exception("读取 Shell.Application 窗口列表失败")
        return out
    for window in windows:
        try:
            if not _is_explorer_window(window):
                continue
            path = _window_folder_path(window)
            if not path or _is_special_shell_path(path) or _is_archive_virtual(path):
                continue
            if not os.path.isdir(path):
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            real = os.path.abspath(path)
            name = os.path.basename(real.rstrip("\\/")) or real
            out.append({"name": name, "path": real})
        except Exception:
            log.exception("读取一个资源管理器窗口失败")
            continue
    window = None
    windows = None
    shell = None
    return out
