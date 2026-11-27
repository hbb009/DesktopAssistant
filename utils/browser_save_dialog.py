"""Handle a new Chromium image Save As dialog without using the clipboard."""

import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import time

import win32gui as gui
import win32process
import psutil


def _belongs_to(dialog, browser):
    if not (gui.IsWindow(dialog) and gui.GetClassName(dialog) == "#32770" and gui.GetAncestor(dialog, 3) == browser):
        return False
    browser_pid = win32process.GetWindowThreadProcessId(browser)[1]
    dialog_pid = win32process.GetWindowThreadProcessId(dialog)[1]
    if dialog_pid == browser_pid:
        return True
    # Chromium also hosts the dialog in a dedicated child utility process.
    try:
        child = psutil.Process(dialog_pid)
        return child.ppid() == browser_pid and child.exe().casefold() == psutil.Process(browser_pid).exe().casefold()
    except psutil.Error:
        return False


def owned_save_dialogs(browser):
    dialogs = set()
    def collect(hwnd, _):
        try:
            if _belongs_to(hwnd, browser):
                dialogs.add(hwnd)
        except gui.error:
            pass  # Another top-level window closed during enumeration.
        return True
    gui.EnumWindows(collect, None)
    return dialogs


def wait_for_save_dialog(browser, previous, stop):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not stop.wait(0.04):
        hwnd = gui.GetForegroundWindow()
        try:
            if (hwnd and hwnd not in previous and _belongs_to(hwnd, browser)
                    and gui.GetWindowText(hwnd).strip().casefold() in {"save as", "另存为", "另存為", "另存新檔"}):
                edits = _filename_edits(hwnd)
                if len(edits) == 1 and _edit_text(edits[0]):
                    return hwnd
        except gui.error:
            continue  # The dialog can be destroyed while its controls initialize.
    return None


def _edit_text(edit, replacement=None):
    # GetWindowText cannot read another process's Edit control. These system
    # messages marshal the text across processes and have a bounded wait.
    send = ct.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
    send.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, ct.c_void_p, wt.UINT, wt.UINT, ct.POINTER(ct.c_size_t))
    send.restype = wt.LPARAM
    buf = ct.create_unicode_buffer(32768) if replacement is None else ct.create_unicode_buffer(replacement)
    result = ct.c_size_t()
    msg = 0x000D if replacement is None else 0x000C  # WM_GETTEXT / WM_SETTEXT
    if not send(edit, msg, len(buf) if replacement is None else 0, buf, 2, 500, ct.byref(result)):
        raise OSError("无法读取或填写浏览器的文件名。")
    return buf.value


def _filename_edits(dialog):
    edits = []
    def collect(hwnd, _):
        if gui.GetClassName(hwnd) == "Edit" and gui.IsWindowVisible(hwnd):
            combo = gui.GetParent(hwnd)
            if (gui.GetDlgCtrlID(hwnd) == 1001 and gui.GetClassName(combo) == "ComboBox"
                    and gui.GetClassName(gui.GetParent(combo)) == "FloatNotifySink"):
                edits.append(hwnd)
                return True
            parent = hwnd
            while parent and parent != dialog:
                if gui.GetDlgCtrlID(parent) in (0x047C, 0x0480):  # cmb13 / edt1 filename field
                    edits.append(hwnd)
                    break
                parent = gui.GetParent(parent)
        return True
    gui.EnumChildWindows(dialog, collect, None)
    return edits


def submit_save_dialog(browser, dialog, directory):
    def current():
        return gui.GetForegroundWindow() == dialog and _belongs_to(dialog, browser)

    if not current():
        raise ValueError("另存为窗口已切换，已停止自动填写。")
    edits = _filename_edits(dialog)
    button = gui.GetDlgItem(dialog, 1)
    if len(edits) != 1 or not button or gui.GetClassName(button) != "Button" or not gui.IsWindowEnabled(button):
        raise ValueError("未能确认文件名和保存按钮，请在浏览器中完成保存。")
    edit = edits[0]
    suggested = _edit_text(edit).strip()
    if not suggested or suggested != Path(suggested).name or not current():
        raise ValueError("未能确认浏览器建议的文件名，请在浏览器中完成保存。")
    suffix = Path(suggested).suffix
    safe_suffix = suffix if suffix[1:].isascii() and suffix[1:].isalnum() and len(suffix) <= 10 else ""
    target = str(directory / ("image" + safe_suffix))
    _edit_text(edit, target)
    if _edit_text(edit) != target or not current():
        if gui.IsWindow(edit) and _edit_text(edit) == target:
            _edit_text(edit, suggested)
        raise ValueError("另存为窗口已变化，已停止自动保存。")
    gui.PostMessage(button, 0x00F5, 0, 0)  # BM_CLICK to this dialog's verified Save button
    return suggested
