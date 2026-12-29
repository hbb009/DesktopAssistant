"""急速输入法（直接模式）：全局低级键盘钩子 + 光标检测 + 候选窗，结果用 SendInput 直接打到当前程序。

开启后：前台程序有闪烁光标或可编辑输入框时，拦截字母组成拼音，弹出候选，
空格/数字选词，回车或 Esc 取消组字，退格修改；没有输入框时按键原样放行。
"""
import ctypes
import os
import logging
import queue
import threading
from time import monotonic
from ctypes import wintypes

from PyQt5.QtCore import QObject, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QApplication, QWidget
from utils.english_completion import EnglishPrefix

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
oleacc = ctypes.WinDLL("oleacc")
ole32 = ctypes.WinDLL("ole32")
oleaut32 = ctypes.WinDLL("oleaut32")

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
LLKHF_INJECTED = 0x10
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x2, 0x4
VK_BACK, VK_RETURN, VK_SHIFT, VK_CONTROL, VK_MENU, VK_ESCAPE, VK_SPACE = 8, 13, 0x10, 0x11, 0x12, 0x1B, 0x20
VK_PRIOR, VK_NEXT, VK_LWIN, VK_RWIN, VK_CAPITAL = 0x21, 0x22, 0x5B, 0x5C, 0x14
VK_TAB = 0x09
# 焦点还没确认时，开头的小写字母最多暂存这么久、这么多个。
BUFFER_MS = 220
BUFFER_MAX = 6
BUFFER_POLL_MS = 30
HOOK_CHECK_MS = 15000
# 自己补发的按键带这个标记，钩子看到后直接放行。
REPLAY_MARK = 0x5155494D
# 美式键盘上的标点键 -> (不按 Shift, 按 Shift)
PUNCT = {0xBA: (";", ":"), 0xBB: ("=", "+"), 0xBC: (",", "<"), 0xBD: ("-", "_"), 0xBE: (".", ">"),
         0xBF: ("/", "?"), 0xC0: ("`", "~"), 0xDB: ("[", "{"), 0xDC: ("\\", "|"), 0xDD: ("]", "}"),
         0xDE: ("'", '"')}
SHIFT_DIGITS = dict(zip("1234567890", "!@#$%^&*()"))
ULONG_PTR = ctypes.c_size_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("val", ctypes.c_longlong), ("val2", ctypes.c_longlong)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                  wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
WH_MOUSE_LL = 14
WM_MOUSE_DOWN = (0x0201, 0x0204, 0x0207, 0x020B)


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.FindWindowExW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(wintypes.HANDLE)]
user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
user32.GetKeyboardLayout.restype = wintypes.HANDLE
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.MonitorFromRect.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetKeyState.restype = ctypes.c_short
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
oleacc.AccessibleObjectFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p,
                                              ctypes.POINTER(ctypes.c_void_p)]
oleaut32.VariantClear.argtypes = [ctypes.POINTER(VARIANT)]
# {618736E0-3C3D-11CF-810C-00AA00389B71}
IID_IAccessible = (ctypes.c_byte * 16).from_buffer_copy(
    (0x618736E0).to_bytes(4, "little") + (0x3C3D).to_bytes(2, "little") + (0x11CF).to_bytes(2, "little")
    + bytes([0x81, 0x0C, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71]))
OBJID_CLIENT = 0xFFFFFFFC
VT_I4, VT_DISPATCH = 3, 9
ROLE_TEXT, ROLE_DOCUMENT, ROLE_COMBOBOX = 42, 15, 46
STATE_READONLY, STATE_PROTECTED, STATE_UNAVAILABLE = 0x40, 0x20000000, 0x1
CHILDID_SELF = VARIANT(VT_I4, 0, 0, 0, 0, 0)


def _method(ptr, index, *argtypes):
    vtbl = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtbl[index])


def _release(ptr):
    if ptr:
        vtbl = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])(ptr)


def _acc_int(acc, index, child):
    out = VARIANT()
    try:
        _method(acc, index, VARIANT, ctypes.POINTER(VARIANT))(acc, child, ctypes.byref(out))
    except OSError:
        oleaut32.VariantClear(ctypes.byref(out))
        raise
    value = out.val & 0xFFFFFFFF if out.vt == VT_I4 else None
    oleaut32.VariantClear(ctypes.byref(out))
    return value


def msaa_focus(hwnd):
    """MSAA 找焦点元素：返回 (可编辑?, 是否密码框, (left, top, w, h) 或 None)。"""
    acc = ctypes.c_void_p()
    if oleacc.AccessibleObjectFromWindow(hwnd, OBJID_CLIENT, ctypes.byref(IID_IAccessible),
                                         ctypes.byref(acc)) != 0 or not acc.value:
        return None
    current, child = acc.value, VARIANT(VT_I4, 0, 0, 0, 0, 0)
    owned = [current]
    try:
        for _ in range(12):  # 沿 accFocus 往下找到真正有焦点的元素
            out = VARIANT()
            try:
                _method(current, 18, ctypes.POINTER(VARIANT))(current, ctypes.byref(out))
            except OSError:
                oleaut32.VariantClear(ctypes.byref(out))
                raise
            if out.vt == VT_DISPATCH and out.val:
                nxt = ctypes.c_void_p()
                try:
                    _method(out.val, 0, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                        out.val, ctypes.byref(IID_IAccessible), ctypes.byref(nxt))
                except OSError:
                    oleaut32.VariantClear(ctypes.byref(out))
                    raise
                oleaut32.VariantClear(ctypes.byref(out))
                if not nxt.value or nxt.value == current:
                    _release(nxt.value)
                    break
                current = nxt.value
                owned.append(current)
                child = VARIANT(VT_I4, 0, 0, 0, 0, 0)
                continue
            if out.vt == VT_I4 and out.val:
                child = VARIANT(VT_I4, 0, 0, 0, out.val & 0xFFFFFFFF, 0)
            oleaut32.VariantClear(ctypes.byref(out))
            break
        role = _acc_int(current, 13, child)
        state = _acc_int(current, 14, child) or 0
        rect = None
        l, t, w, h = (ctypes.c_long() for _ in range(4))
        try:
            _method(current, 22, *(ctypes.POINTER(ctypes.c_long),) * 4, VARIANT)(
                current, ctypes.byref(l), ctypes.byref(t), ctypes.byref(w), ctypes.byref(h), child)
            if w.value > 0 and h.value > 0:
                rect = (l.value, t.value, w.value, h.value)
        except OSError:
            pass
        editable = role in (ROLE_TEXT, ROLE_DOCUMENT, ROLE_COMBOBOX) and not state & (STATE_READONLY | STATE_UNAVAILABLE)
        if role == ROLE_DOCUMENT and state & STATE_READONLY:
            editable = False
        return editable, bool(state & STATE_PROTECTED), rect, role, state
    finally:
        for ptr in owned:
            _release(ptr)



# ---- UI Automation（Chromium/Electron 程序：QQ、Codex、Grok Bot 等） --------------------
def _guid(text):
    import uuid
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


CLSID_CUIAutomation = _guid("{FF48DBA4-60EF-4201-AA87-54103EEF594E}")
IID_IUIAutomation = _guid("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")
ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                   ctypes.POINTER(ctypes.c_void_p)]
oleaut32.SafeArrayAccessData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
oleaut32.SafeArrayUnaccessData.argtypes = [ctypes.c_void_p]
_uia = threading.local()
UIA_EDIT, UIA_COMBOBOX, UIA_DOCUMENT, UIA_GROUP, UIA_CUSTOM, UIA_PANE = 50004, 50003, 50030, 50026, 50025, 50033


def _uia_client():
    if not hasattr(_uia, "ptr"):
        ptr = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(CLSID_CUIAutomation), None, 1,
                                    ctypes.byref(IID_IUIAutomation), ctypes.byref(ptr))
        _uia.ptr = ptr.value if hr == 0 and ptr.value else 0
    return _uia.ptr


def _uia_prop(element, prop):
    out = VARIANT()
    try:
        if _method(element, 10, ctypes.c_int, ctypes.POINTER(VARIANT))(element, prop, ctypes.byref(out)) != 0:
            return None
    except OSError:
        return None
    try:
        if out.vt == 3:  # VT_I4
            return ctypes.c_int32(out.val & 0xFFFFFFFF).value
        if out.vt == 11:  # VT_BOOL
            return (out.val & 0xFFFF) != 0
        if out.vt == 0x2005 and out.val:  # VT_ARRAY|VT_R8
            data = ctypes.c_void_p()
            if oleaut32.SafeArrayAccessData(ctypes.c_void_p(out.val), ctypes.byref(data)) == 0:
                values = list((ctypes.c_double * 4).from_address(data.value))
                oleaut32.SafeArrayUnaccessData(ctypes.c_void_p(out.val))
                return values
        return None
    finally:
        oleaut32.VariantClear(ctypes.byref(out))


def uia_focus(pid, focus_pid=None):
    """UIA 当前焦点元素：返回 (可编辑?, 密码框?, 屏幕矩形, 控件类型, 禁止输入?)；非目标进程返回 None。"""
    client = _uia_client()
    if not client:
        return None
    element = ctypes.c_void_p()
    try:
        if _method(client, 8, ctypes.POINTER(ctypes.c_void_p))(client, ctypes.byref(element)) != 0 or not element.value:
            return None
    except OSError:
        return None
    try:
        e = element.value
        # 宿主窗口与获得键盘焦点的子窗口可能属于两个进程。
        owner = _uia_prop(e, 30002)
        if not owner or owner not in (pid, focus_pid):
            return None
        kind = _uia_prop(e, 30003)
        focused = _uia_prop(e, 30008)
        password = bool(_uia_prop(e, 30019))
        has_value = _uia_prop(e, 30043)
        readonly = _uia_prop(e, 30046) if has_value else None
        # 常见 Edit 控件不必再跨进程查询 TextPattern。
        has_text = kind != UIA_EDIT and _uia_prop(e, 30040)
        enabled = _uia_prop(e, 30010) is not False
        if kind == UIA_EDIT:
            editable = not readonly
        elif kind == UIA_COMBOBOX:
            editable = bool(has_value) and readonly is False
        elif kind in (UIA_DOCUMENT, UIA_PANE, UIA_CUSTOM, UIA_GROUP):
            # 仅有 TextPattern 的网页正文也能被选中，不应据此当作可编辑框。
            writable = bool(has_value) and readonly is False
            text_edit = focused is True and readonly is not True and _uia_prop(e, 30149)
            editable = writable or bool(text_edit) or (
                kind in (UIA_GROUP, UIA_CUSTOM) and has_text and focused is True and readonly is not True)
        elif has_text:
            # contenteditable（QQ 的 ProseMirror 编辑器等）：有焦点 + 文本模式，且没被标成只读
            editable = bool(has_text) and focused is not False and readonly is not True and kind != UIA_PANE
        else:
            editable = False
        box = _uia_prop(e, 30001) if editable and enabled and not password else None
        rect = None
        if box and box[2] > 0 and box[3] > 0:
            rect = (int(box[0]), int(box[1]), int(box[0] + box[2]), int(box[1] + box[3]))
        # 明确的只读、禁用状态不交给旧式辅助接口再次猜测。
        if not enabled or readonly is True:
            return False, password, None, kind, True
        return bool(editable and not password), password, rect, kind, False
    finally:
        _release(element.value)

def probe_caret(hwnd=None, *, native_only=False):
    """检测前台程序是否有输入框：先看 Win32 闪烁光标，再看 MSAA/UIA 焦点元素。
    返回 dict(editable, password, rect(屏幕坐标 left,top,right,bottom), source)。"""
    hwnd = hwnd or user32.GetForegroundWindow()
    result = {"editable": False, "password": False, "rect": None, "source": "", "hwnd": hwnd}
    if not hwnd:
        return result
    # 前台窗口用 0（键盘焦点所在线程）：记事本等程序的输入框在另一个线程里。
    tid = 0 if hwnd == user32.GetForegroundWindow() else user32.GetWindowThreadProcessId(hwnd, None)
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    focus = hwnd
    if user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
        focus = info.hwndFocus or hwnd
        if info.hwndCaret:
            pt = wintypes.POINT(info.rcCaret.left, info.rcCaret.top)
            user32.ClientToScreen(info.hwndCaret, ctypes.byref(pt))
            height = max(info.rcCaret.bottom - info.rcCaret.top, 16)
            result.update(editable=True, rect=(pt.x, pt.y, pt.x + 2, pt.y + height), source="caret")
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    found = None
    if not info.hwndFocus:
        return result
    name = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(wintypes.HWND(focus), name, len(name))
    if name.value.lower() == "edit" or name.value.lower().startswith("richedit"):
        style = user32.GetWindowLongW(focus, -16)
        if style & (0x20 | 0x800 | 0x08000000):  # ES_PASSWORD / ES_READONLY / WS_DISABLED
            return {**result, "editable": False, "password": bool(style & 0x20)}
        if result["editable"] or style & 0x10000000:  # WS_VISIBLE
            # 原生可写 Edit 在光标尚未创建时也可以输入；保留密码、只读和禁用检查。
            result.update(editable=True, source=result["source"] or "edit")
            return result
    if native_only:
        return None  # 仍需 UIA/MSAA 确认的控件交给工作线程。
    caret_only = bool(result["editable"]) and result["source"] == "caret"
    if not result["editable"] or caret_only:
        try:
            focus_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(focus, ctypes.byref(focus_pid))
            found = uia_focus(pid.value, focus_pid.value)
        except Exception:
            found = None
        if found:
            editable, password, rect, kind, blocked = found
            result["password"] = password
            result["role"] = f"uia{kind}"
            if blocked or password:
                # 有系统光标也不能说明可以输入：密码框、只读、禁用一律不接管。
                result["editable"] = False
                result["rect"] = None
                return result
            if caret_only:
                # 光标位置已经可用；UIA 只用来排除密码、只读和禁用。
                found = None
            elif editable:
                result["editable"] = True
                result["source"] = "uia"
                if rect:
                    # 多行编辑框：候选放在框的下沿附近
                    result["rect"] = (rect[0], max(rect[1], rect[3] - 28), rect[2], rect[3])
            if editable or kind in (UIA_EDIT, UIA_COMBOBOX):
                return result
    # Chromium 的顶层窗口只给出 client；网页内容在 Chrome_RenderWidgetHostHWND 子窗口里。
    render = user32.FindWindowExW(focus, None, "Chrome_RenderWidgetHostHWND", None)
    if render and found is not None:
        return result  # Chromium 以 UIA 为准；MSAA 的 accFocus 在网页里会误报（焦点不在输入框也返回 text）
    if caret_only and found is not None:
        return result  # UIA 已确认不是密码、只读或禁用；不再用 MSAA 改写光标判断
    try:
        found = msaa_focus(render or focus)
    except OSError:
        # A disconnected target cannot establish password/read-only state.
        raise
    except Exception:
        found = None
    if found:
        editable, password, rect, role, state = found
        result["password"] = password
        if state & (STATE_READONLY | STATE_UNAVAILABLE):
            result["editable"] = False
        if caret_only:
            if password or state & (STATE_PROTECTED | STATE_READONLY | STATE_UNAVAILABLE):
                result["editable"] = False
                result["rect"] = None
            return result
        result["role"] = role
        if editable and not result["editable"]:
            result["editable"] = True
            result["source"] = "msaa"
            if rect:
                result["rect"] = (rect[0], rect[1] + rect[3] - min(rect[3], 28), rect[0] + rect[2], rect[1] + rect[3])
    if result["password"]:
        result["editable"] = False
    return result


class _FocusWorker:
    """在工作线程调度焦点检测子进程。同时只跑一个请求，不排队。

    同一个窗口查完后可以立刻再用，直到 invalidate。超时返回后，晚到的结果
    不会拿去回答另一个窗口。子进程不可用时，在本线程直接检测，不让结果空等。
    线程意外退出后，下次查询会重新启动它。
    """
    def __init__(self, helper=None):
        self.helper = helper
        self.jobs = queue.SimpleQueue()
        self.busy = threading.Lock()
        self.state = threading.Lock()
        self._token = 0
        self._cache = None
        self._stopped = False
        self._com_ready = False
        self.thread = None
        self._start_thread()

    def _start_thread(self):
        self.thread = threading.Thread(target=self._run, name="quick-input-focus", daemon=True)
        self.thread.start()

    def _ensure_thread(self):
        """线程意外退出时重建。旧线程若占着 busy，换一把新锁，避免之后永远查不到。"""
        with self.state:
            if self._stopped or (self.thread is not None and self.thread.is_alive()):
                return
            self.busy = threading.Lock()
            self.jobs = queue.SimpleQueue()
            self._start_thread()

    def _close_helper(self):
        if self.helper:
            try:
                self.helper.close()
            except Exception:
                pass

    def _local_probe(self, hwnd):
        """子进程失败或退避期间，在焦点检测线程里直接检测。不在界面线程或键盘钩子里调用。"""
        if not self._com_ready:
            try:
                self._com_ready = ole32.CoInitializeEx(None, 0) in (0, 1)
            except Exception:
                self._com_ready = False
        try:
            return probe_caret(hwnd)
        except Exception:
            return None

    def _run(self):
        try:
            if self.helper:
                try:
                    self.helper.start()
                except Exception:
                    self._close_helper()
                    logging.exception("焦点检测预热失败")
            while True:
                request = self.jobs.get()
                if request is None:
                    return
                hwnd, reply, ready, token = request
                try:
                    result = None
                    if self.helper:
                        try:
                            result = self.helper.probe(hwnd)
                        except Exception:
                            result = None
                    if result is None:
                        result = self._local_probe(hwnd)
                    with self.state:
                        if token == self._token and result:
                            self._cache = (hwnd, result)
                            reply.append(result)
                except Exception:
                    logging.exception("急速输入法焦点检测失败")
                finally:
                    try:
                        self.busy.release()
                    except RuntimeError:
                        pass
                    ready.set()
        except Exception:
            logging.exception("急速输入法焦点检测线程异常退出")
        finally:
            self._close_helper()

    def invalidate(self):
        """焦点换了，丢掉已经查到的结果。正在跑的那次结果也不会再被使用。"""
        with self.state:
            self._token += 1
            self._cache = None

    def query(self, hwnd, timeout):
        self._ensure_thread()
        with self.state:
            cached = self._cache
            token = self._token
        if cached and cached[0] == hwnd:
            return cached[1]
        if not self.busy.acquire(blocking=False):
            return None
        with self.state:
            cached = self._cache
            if cached and cached[0] == hwnd and token == self._token:
                self.busy.release()
                return cached[1]
            token = self._token
        reply, ready = [], threading.Event()
        self.jobs.put((hwnd, reply, ready, token))
        if not ready.wait(timeout):
            return None
        return reply[0] if reply else {}

    def stop(self):
        with self.state:
            self._stopped = True
        self.invalidate()
        self.jobs.put(None)


def send_keys(vks):
    """按原顺序补发被暂存的按键（按下+抬起）。返回是否全部送出。"""
    inputs = []
    for vk in vks:
        for flags in (0, KEYEVENTF_KEYUP):
            item = INPUT(type=INPUT_KEYBOARD)
            item.u.ki = KEYBDINPUT(vk, 0, flags, 0, REPLAY_MARK)
            inputs.append(item)
    if not inputs:
        return True
    array = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT)) == len(inputs)


def send_text(text):
    inputs = []
    data = text.encode("utf-16-le")
    for unit in (data[i:i + 2] for i in range(0, len(data), 2)):
        code = int.from_bytes(unit, "little")
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            item = INPUT(type=INPUT_KEYBOARD)
            item.u.ki = KEYBDINPUT(0, code, flags, 0, 0)
            inputs.append(item)
    if inputs:
        array = (INPUT * len(inputs))(*inputs)
        return user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT)) == len(inputs)
    return True


class EnglishLayout:
    """仅请求切换已加载的美式布局。按线程记录原布局，不修改系统配置。"""
    def __init__(self):
        self.us = None
        self.saved = {}
        self.pending = {}

    def start(self):
        layouts = (wintypes.HANDLE * 64)()
        count = user32.GetKeyboardLayoutList(len(layouts), layouts)
        self.us = next((v for v in layouts[:count] if v and v & 0xffffffff == 0x04090409), None)
        if not self.us:
            logging.info("未加载 ENG 美式键盘，急速输入法沿用当前布局")

    @staticmethod
    def target():
        fg = user32.GetForegroundWindow()
        if not fg:
            return None
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        hwnd = info.hwndFocus if user32.GetGUIThreadInfo(0, ctypes.byref(info)) else None
        hwnd = hwnd or fg
        pid = wintypes.DWORD()
        tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if tid and fg == user32.GetForegroundWindow():
            return (tid, pid.value), hwnd, user32.GetKeyboardLayout(tid)

    def ensure(self):
        if not self.us:
            return True
        target = self.target()
        if not target:
            return False
        key, hwnd, current = target
        if current == self.us:
            self.pending.pop(key, None)
            if key in self.saved:
                self.saved[key] = (hwnd, self.saved[key][1])
            return True
        # 每个线程只发一次异步请求。窗口拒绝或超时后沿用当前布局。
        if not current:
            return False
        if key in self.pending:
            return monotonic() >= self.pending[key]
        if not user32.PostMessageW(hwnd, 0x0050, 0, self.us):
            self.pending[key] = 0
            return True
        self.pending[key] = monotonic() + 0.5
        self.saved[key] = (hwnd, self.saved.get(key, (None, current))[1])
        return False

    def restore(self):
        for key, (hwnd, layout) in self.saved.items():
            pid = wintypes.DWORD()
            tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if key == (tid, pid.value) and user32.GetKeyboardLayout(tid) == self.us:
                user32.PostMessageW(hwnd, 0x0050, 0, layout)
        self.saved.clear()
        self.pending.clear()
        self.us = None


def _bubble_anchor(hwnd, rect):
    """优先用实际插入点。网页可能只给出整段内容的边界，甚至是屏外坐标。"""
    bounds = wintypes.RECT()
    known = user32.GetWindowRect(hwnd, ctypes.byref(bounds)) and (
        bounds.left < bounds.right and bounds.top < bounds.bottom)

    def inside(x, y):
        return not known or (bounds.left <= x < bounds.right and bounds.top <= y < bounds.bottom)

    valid = rect and rect[3] > rect[1] and inside(rect[0], rect[3] - 1)
    if valid and rect[2] - rect[0] <= 16 and rect[3] - rect[1] <= 120:
        return wintypes.RECT(*rect)
    if valid:
        name = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(wintypes.HWND(hwnd), name, len(name))
        if not name.value.startswith("Chrome_"):
            return wintypes.RECT(*rect)
    point = wintypes.POINT()
    if user32.GetCursorPos(ctypes.byref(point)) and inside(point.x, point.y):
        x, y = point.x, point.y
    elif valid:
        return wintypes.RECT(*rect)
    else:
        x = (bounds.left + bounds.right) // 2
        y = (bounds.top + bounds.bottom) // 2
    return wintypes.RECT(x, y, x + 2, y + 18)


def _bubble_position(caret, work, width, height, gap):
    left, top, right, bottom = work
    x = max(left, min(caret.left, right - width))
    y = caret.bottom + gap
    if y + height > bottom:
        y = caret.top - height - gap
    return x, max(top, min(y, bottom - height))


class CandidateWindow(QWidget):
    """与原 TSF 输入法 candidate_bubble.h 同款的候选泡泡：圆角白底、每个候选一个圆角小框、
    「1 词」标签、超过 9 个时末尾有 − / + 翻页框；颜色取主题的 panel/panel_2/text/border/sel_bg/sel_text。
    第一行显示当前编码，第二行显示候选词。"""

    def __init__(self, choose=None, turn=None):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.choose, self.turn = choose, turn
        self.labels, self.boxes, self.count = [], [], 0
        self.hover = self.pressed = -1
        self.scale = 1.0
        self._anchor = None
        self.spelling = ""

    def hideEvent(self, event):
        self._anchor = None
        super().hideEvent(event)

    def colors(self):
        default = ["#ffffff", "#f8faf4", "#192c2c", "#d4dcd4", "#e6f2d1", "#34514b"]
        try:
            from styles.style_all import tk
            return [QColor(tk(k)) for k in ("panel", "panel_2", "text", "border", "sel_bg", "sel_text")]
        except Exception:
            return [QColor(c) for c in default]

    def px(self, n):
        return n * self.scale

    def present(self, code, words, offset, rect, *, numbered=True):
        fg = user32.GetForegroundWindow()
        dpi = user32.GetDpiForWindow(fg) or 96
        if not self.isVisible():
            self.show()
            hwnd = int(self.winId())
            style = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x80)  # NOACTIVATE | TOOLWINDOW
        ratio = self.devicePixelRatioF() or 1.0
        self.scale = dpi / 96 / ratio  # 原版按前台窗口 DPI 缩放；换成 Qt 逻辑像素
        self.font_ = QFont("Microsoft YaHei UI")
        self.font_.setPixelSize(max(1, round(self.px(14))))
        metrics = QFontMetrics(self.font_)
        self.labels = [f"{i + 1} {w}" if numbered else w
                       for i, w in enumerate(words[offset:offset + 9])]
        self.count = len(self.labels)
        if len(words) > 9:
            self.labels += ["−", "+"]
        self.spelling = code
        # 英文已经在输入框中显示，只保留一行候选。中文仍显示拼写。
        top = self.px(26 if code else 4)
        left = self.px(4)
        self.boxes = []
        for label in self.labels:
            width = min(metrics.horizontalAdvance(label) + self.px(14), self.px(160))
            self.boxes.append(QRectF(left, top, width, self.px(26)))
            left += width + self.px(3)
        if not self.labels:
            left += self.px(3)
        width = max(left + self.px(1), metrics.horizontalAdvance(code) + self.px(18))
        height = top + self.px(30) if self.labels else self.px(28)
        self.setFixedSize(QSize(max(1, round(width)), max(1, round(height))))
        self.hover = -1
        self.update()
        # 位置：光标下方 2px；放不下就放到上方（与原版一致），物理像素直接给 Win32
        # 组字和翻页期间固定位置，防止鼠标移向候选时泡泡跟着跑。
        if self._anchor is None:
            self._anchor = _bubble_anchor(fg, rect)
        self._position(dpi)

    def move_to_caret(self, rect):
        if not self.isVisible() or self.pressed >= 0 or self.underMouse():
            return
        self._anchor = rect
        self._position(user32.GetDpiForWindow(user32.GetForegroundWindow()) or 96)

    def _position(self, dpi):
        ratio = self.devicePixelRatioF() or 1.0
        pw, ph = round(self.width() * ratio), round(self.height() * ratio)
        caret = self._anchor
        info = (ctypes.c_long * 10)()
        info[0] = ctypes.sizeof(info)
        monitor = user32.MonitorFromRect(ctypes.byref(caret), 2)
        if monitor and user32.GetMonitorInfoW(monitor, info):
            x, y = _bubble_position(caret, info[5:9], pw, ph, round(2 * dpi / 96))
            if user32.SetWindowPos(int(self.winId()), wintypes.HWND(-1), x, y, 0, 0,
                                   0x0001 | 0x0010 | 0x0040):
                return
        # Win32 定位失败时改用 Qt 逻辑坐标，避免留在上次使用的屏幕。
        from PyQt5.QtGui import QCursor
        pos = QCursor.pos()
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        point = wintypes.RECT(pos.x(), pos.y(), pos.x() + 2, pos.y() + 18)
        self.move(*_bubble_position(point, (area.left(), area.top(), area.right() + 1, area.bottom() + 1),
                                    self.width(), self.height(), 2))
        self.raise_()

    def paintEvent(self, event):
        bg, panel2, text, border, sel_bg, sel_text = self.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(border, 1))
        p.setBrush(bg)
        p.drawRoundedRect(outer, self.px(8), self.px(8))
        p.setFont(self.font_)
        p.setPen(text)
        if self.spelling:
            p.drawText(QRectF(self.px(8), 0, self.width() - self.px(12), self.px(26)),
                       Qt.AlignLeft | Qt.AlignVCenter, self.spelling)
        for i, (box, label) in enumerate(zip(self.boxes, self.labels)):
            hot = i == self.hover
            p.setPen(QPen(border, 1))
            p.setBrush(sel_bg if hot else panel2)
            p.drawRoundedRect(box, self.px(4), self.px(4))
            p.setPen(sel_text if hot else text)
            inner = box.adjusted(self.px(4), 0, -self.px(4), 0)
            p.drawText(inner, Qt.AlignCenter, QFontMetrics(self.font_).elidedText(label, Qt.ElideRight, int(inner.width())))

    def _hit(self, pos):
        for i, box in enumerate(self.boxes):
            if box.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, event):
        i = self._hit(event.localPos())
        self.setCursor(Qt.PointingHandCursor if i >= 0 else Qt.ArrowCursor)
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, event):
        self.hover = -1
        self.update()

    def mousePressEvent(self, event):
        self.pressed = self._hit(event.localPos())

    def mouseReleaseEvent(self, event):
        i, down, self.pressed = self._hit(event.localPos()), self.pressed, -1
        if i >= 0 and i == down:
            if i < self.count and self.choose:
                self.choose(i)
            elif self.turn:
                self.turn(i > self.count)


class KeyboardComposer(QObject):
    """低级键盘钩子；engine 复用急速输入法页面的 InputEngine。"""

    _caret_ready = pyqtSignal(object, object)

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.hook = None
        self.events = []
        self.proc = HOOKPROC(self._on_key)
        self.event_proc = WINEVENTPROC(self._on_event)
        self.code = ""
        self.words = []
        self.offset = 0
        self.swallowed = set()
        self.rect = self.anchor = None
        self._paint_pending = False
        self._caret_ready.connect(self._apply_caret, Qt.QueuedConnection)
        self._caret_request = None
        self._caret_wait = QTimer(self, singleShot=True, interval=40)
        self._caret_wait.timeout.connect(self._show_bubble)
        self._caret_busy = False
        self._focus_worker = None
        self._warm_timer = QTimer(self, singleShot=True)
        self._warm_timer.timeout.connect(self._warm_focus)
        self._warm_target = None
        self._focus_timeout = False
        self._pending_commit = None
        self._retry_timer = QTimer(self, singleShot=True, interval=65)
        self._retry_timer.timeout.connect(self._retry_commit)
        self._learning = []
        self._learn_timer = QTimer(self, singleShot=True, interval=0)
        self._learn_timer.timeout.connect(self._flush_learning)
        self.window = CandidateWindow(self._click_choose, self._click_turn)
        self.mouse_hook = None
        self.mouse_proc = HOOKPROC(self._on_mouse)
        self.layout = EnglishLayout()
        self.layout_timer = QTimer(self, interval=180, timeout=self._check_layout)
        self.right_tap = False
        self.english_at = None
        self.english_prefix = EnglishPrefix()
        page.english_mode.toggled.connect(self._language_changed)
        page.digit_width.toggled.connect(self._clear_english)
        # 焦点未确认时暂存的开头字母：(vk, 按下时是否按着 Shift)
        self._buffered = []
        self._buffer_anchor = None
        self._buffer_started = 0.0
        self._buffer_timer = QTimer(self, singleShot=True, interval=BUFFER_POLL_MS)
        self._buffer_timer.timeout.connect(self._check_buffer)
        self._hook_timer = QTimer(self, interval=HOOK_CHECK_MS, timeout=self._keep_hooks)
        self._deferred_logs = []
        self._log_timer = QTimer(self, singleShot=True, interval=0)
        self._log_timer.timeout.connect(self._flush_logs)

    def _defer_log(self, message, exc=None):
        """钩子回调里不写日志文件，交给事件循环稍后写。"""
        self._deferred_logs.append((message, exc))
        if not self._log_timer.isActive():
            self._log_timer.start()

    def _flush_logs(self):
        pending, self._deferred_logs = self._deferred_logs, []
        for message, exc in pending:
            if exc is not None:
                logging.error(message, exc_info=exc)
            else:
                logging.warning(message)

    def _check_layout(self):
        if self.active and (not self.layout.ensure() or (self.code and not self._same_place())):
            self._cancel()
        if self.english_prefix.text:
            place = self._place()
            if not place or self.english_at != place[:2]:
                self._clear_english()

    # -- 开关 ---------------------------------------------------------------
    def start(self):
        if self.hook:
            return True
        self.layout.start()
        self.hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self.proc, kernel32.GetModuleHandleW(None), 0)
        if not self.hook:
            raise OSError(ctypes.get_last_error(), "无法安装键盘钩子")
        # 前台切换 / 焦点变化时重新检测输入框（WINEVENT_OUTOFCONTEXT|SKIPOWNPROCESS）
        for event in ((3, 3), (0x8005, 0x8005)):
            handle = user32.SetWinEventHook(event[0], event[1], None, self.event_proc, 0, 0, 2)
            if handle:
                self.events.append(handle)
        self.mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self.mouse_proc, kernel32.GetModuleHandleW(None), 0)
        if not self.mouse_hook or len(self.events) != 2:
            self.stop()
            raise RuntimeError("无法监听鼠标或焦点变化，急速输入法已关闭。")
        from utils.focus_process import FocusProcess
        self._focus_worker = _FocusWorker(FocusProcess())
        self.layout_timer.start()
        self._hook_timer.start()
        self._check_layout()
        return True

    def stop(self):
        if self.mouse_hook:
            user32.UnhookWindowsHookEx(self.mouse_hook)
            self.mouse_hook = None
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
        for handle in self.events:
            user32.UnhookWinEvent(handle)
        self.events.clear()
        self._drop_buffer()
        self._cancel()
        self.layout_timer.stop()
        self._hook_timer.stop()
        self._warm_timer.stop()
        self._warm_target = None
        if self._focus_worker is not None:
            self._focus_worker.stop()
            self._focus_worker = None
        self._flush_learning()
        self.layout.restore()
        self.swallowed.clear()
        self.english_at = None
        self.right_tap = False

    @property
    def active(self):
        return bool(self.hook)

    # -- 输入框检测 -----------------------------------------------------------
    def _on_event(self, hook, event, hwnd, obj, child, thread, stamp):
        if not self.active:
            return
        if self._buffered:
            self._flush_buffer(replay_if_unknown=True)
        self._cancel()
        self.english_at = None
        self.right_tap = False
        self._check_layout()
        self._prefetch_focus()

    def _prefetch_focus(self, *, after_click=False):
        """焦点一变就在后台查输入框。按键回调里不再等待这次查询。"""
        worker = getattr(self, "_focus_worker", None)
        if worker is None:
            return
        fg = user32.GetForegroundWindow()
        if not fg:
            return
        worker.invalidate()
        self._warm_timer.stop()
        self._warm_target = int(fg)
        self._warm_attempt = 0
        if after_click:
            # 鼠标钩子先于网页处理点击，等焦点落定后再查。正常焦点通知可提前触发。
            self._warm_timer.start(40)
        else:
            self._warm_focus()

    def _warm_focus(self):
        """焦点刚切换时旧查询可能还在运行。只重试当前窗口，不缓存按键。"""
        worker = self._focus_worker
        target = self._warm_target
        if not worker or not target or user32.GetForegroundWindow() != target:
            return
        delays = (25, 50, 100, 200, 400, 600, 800)
        if worker.query(target, 0) is None and self._warm_attempt < len(delays):
            self._warm_timer.start(delays[self._warm_attempt])
            self._warm_attempt += 1

    def _place(self):
        fg = user32.GetForegroundWindow()
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if not fg or not user32.GetGUIThreadInfo(0, ctypes.byref(info)) or not info.hwndFocus:
            return None
        # 仅两页的正文编辑器接收页内输入，不接管其他 Qt 输入框。
        host = self.page.window()
        editor = QApplication.focusWidget()
        if (editor is not None and editor in (
                getattr(getattr(host, "page_text_editor", None), "editor", None),
                getattr(getattr(host, "page_google_translate", None), "editor", None))
                and editor.isVisible() and editor.isEnabled() and not editor.isReadOnly()
                and fg == int(host.winId())):
            cursor = editor.textCursor()
            return fg, info.hwndFocus, (cursor.position(), cursor.anchor()), editor
        caret = None
        if info.hwndCaret:
            caret = (info.hwndCaret, info.rcCaret.left, info.rcCaret.top)
        return fg, info.hwndFocus, caret

    def _same_place(self):
        return self.anchor is not None and self._place() == self.anchor

    def _on_mouse(self, code, wparam, lparam):
        try:
            if code == 0 and wparam in WM_MOUSE_DOWN:
                self.right_tap = False
                candidate_click = False
                if (self.code or self.english_prefix.words) and self.window.isVisible():
                    pt = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents.pt
                    candidate_click = int(user32.WindowFromPoint(pt) or 0) == int(self.window.winId())
                if not candidate_click:
                    self.english_at = None
                    self._clear_english()
                    if self._buffered:
                        # 点击发生前按下的字母属于点击前的焦点，先按顺序补发。
                        self._replay_buffer()
                    if self.code:
                        self._cancel()
                    # Chromium 在同一 HWND 内切换编辑区域时不一定发出焦点通知。
                    self._prefetch_focus(after_click=True)
        except Exception:
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _editable(self):
        self._focus_timeout = False
        place = self._place()
        if not place or not self.layout.ensure():
            return False
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(place[1], ctypes.byref(pid))
        if pid.value == os.getpid() and len(place) == 4:
            editor = place[3]
            rect = editor.cursorRect()
            point = editor.viewport().mapToGlobal(rect.topLeft())
            origin = editor.screen().geometry().topLeft()
            scale = editor.devicePixelRatioF()
            x = origin.x() + round((point.x() - origin.x()) * scale)
            y = origin.y() + round((point.y() - origin.y()) * scale)
            self.rect = (x, y, x + 2, y + round(rect.height() * scale))
            return place
        if not pid.value or pid.value == os.getpid():
            return False
        if self._focus_worker is None:
            return False
        # 未确认焦点时不接管这一键。查询在后台做，键盘钩子里不能等。
        result = probe_caret(place[0], native_only=True)
        if result is None:
            result = self._focus_worker.query(place[0], 0)
        if result is None:
            self._focus_timeout = True
            return False
        if not result.get("editable") or result["password"] or place != self._place():
            return False
        self.rect = result["rect"]
        return place

    # -- 焦点未确认时暂存开头字母 -------------------------------------------
    def _drop_buffer(self):
        self._buffer_timer.stop()
        self._buffered = []
        self._buffer_anchor = None

    def _replay_buffer(self):
        """把暂存的字母按原顺序补发给当前程序。补发的按键带标记，不会再次被拦截。"""
        keys, self._buffered = self._buffered, []
        self._buffer_timer.stop()
        self._buffer_anchor = None
        if not keys:
            return
        try:
            if not send_keys([vk for vk, _shift in keys]):
                self._defer_log("急速输入法未能补发暂存的字母")
        except Exception as exc:
            self._defer_log("急速输入法补发暂存字母失败", exc)

    def _apply_buffer(self, place):
        keys, self._buffered = self._buffered, []
        self._buffer_timer.stop()
        self._buffer_anchor = None
        self.anchor = place
        for vk, shift in keys:
            if shift:
                # Shift+字母：先把之前的字母原样上屏，再进入临时英文（与直接按下时一致）。
                if self.code:
                    self._commit(self.code)
                self.english_at = place[:2]
                if not send_keys([vk]):
                    self._defer_log("急速输入法未能补发暂存的字母")
                continue
            if self.english_at:
                if self.english_at == place[:2]:
                    send_keys([vk])
                    continue
                self.english_at = None
            if len(self.code) >= 40:
                break
            self.code += chr(vk).lower()
        if self.code:
            self._show()

    def _resolve_buffer(self):
        """检查暂存字母的去向：'wait' 继续等，'edit' 可输入，'pass' 不可输入或已超时。"""
        if not self._buffered:
            return "pass"
        place = self._place()
        if not place or place != self._buffer_anchor:
            return "moved"
        editable = self._editable()
        if editable and editable == place:
            return "edit"
        if self._focus_timeout and (monotonic() - self._buffer_started) * 1000 < BUFFER_MS:
            return "wait"
        return "pass"

    def _flush_buffer(self, replay_if_unknown=False):
        """结束暂存：可输入则进入组字，否则按顺序补发。返回是否已进入组字。"""
        if not self._buffered:
            return False
        state = self._resolve_buffer()
        if state == "edit":
            self._apply_buffer(self._buffer_anchor)
            return True
        if state == "moved" and not replay_if_unknown:
            self._drop_buffer()
            return False
        if state == "moved":
            # 焦点已经换了，补发会打到别的位置，直接丢弃。
            self._drop_buffer()
            return False
        self._replay_buffer()
        return False

    def _check_buffer(self):
        if not self._buffered or not self.active:
            self._drop_buffer()
            return
        try:
            state = self._resolve_buffer()
            if state == "wait":
                self._buffer_timer.start(BUFFER_POLL_MS)
                return
            if state == "edit":
                self._apply_buffer(self._buffer_anchor)
            elif state == "moved":
                self._drop_buffer()
            else:
                self._replay_buffer()
        except Exception as exc:
            self._drop_buffer()
            self._defer_log("急速输入法检查暂存字母失败", exc)

    def _buffer_letter(self, vk, shift):
        """焦点检测尚未完成时暂存小写字母。返回 True 表示已吞掉这一键。"""
        place = self._place()
        if not place:
            return False
        if self._buffered and place != self._buffer_anchor:
            self._drop_buffer()
        if not self._buffered:
            self._buffer_anchor = place
            self._buffer_started = monotonic()
        if len(self._buffered) >= BUFFER_MAX:
            return False
        self._buffered.append((vk, shift))
        self.swallowed.add(vk)
        if not self._buffer_timer.isActive():
            self._buffer_timer.start(BUFFER_POLL_MS)
        worker = self._focus_worker
        if worker is not None and not self._warm_timer.isActive():
            self._warm_target = place[0]
            self._warm_attempt = 0
            self._warm_timer.start(25)
        return True

    def _keep_hooks(self):
        """定期在没有组字时重装钩子，避免界面卡顿后系统悄悄卸掉钩子。"""
        if not self.active or self.code or self._buffered:
            return
        try:
            # 先装新钩子，成功后再卸旧钩子，中间不会出现没有钩子的空档，也不会重复收到按键。
            module = kernel32.GetModuleHandleW(None)
            keyboard = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self.proc, module, 0)
            if not keyboard:
                return
            mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, self.mouse_proc, module, 0)
            if not mouse:
                user32.UnhookWindowsHookEx(keyboard)
                return
            old_keyboard, old_mouse = self.hook, self.mouse_hook
            self.hook, self.mouse_hook = keyboard, mouse
            if old_keyboard:
                user32.UnhookWindowsHookEx(old_keyboard)
            if old_mouse:
                user32.UnhookWindowsHookEx(old_mouse)
        except Exception as exc:
            self._defer_log("急速输入法重装钩子失败", exc)

    # -- 组字 ---------------------------------------------------------------
    def _candidates(self):
        engine = self.page.engine
        words = engine.candidates(self.code, "混输", True) if self.code else []
        return [w for w in words[:90] if w and len(w) <= 32 and not any(c.isspace() for c in w)]

    def _show(self):
        self.words = self._candidates()
        self.offset = 0
        self._render()

    def _render(self):
        # 浮窗和主页面共用同一份候选，连续输入只绘制最后一次状态。
        if not self._paint_pending:
            self._paint_pending = True
            QTimer.singleShot(0, self._present_candidates)

    def _present_candidates(self):
        self._paint_pending = False
        if self.english_prefix.words:
            place = self._editable()
            if not place or place[:2] != self.english_at:
                self._clear_english()
                return
            self.window.present("", self.english_prefix.words, 0, self.rect,
                                numbered=True)
            return
        if self.code:
            self._request_caret()
            if not self._caret_wait.isActive():
                self._show_bubble()
            self.page.preview_composition(self.code, self.words, self.offset)
        elif self.page.direct_preview is not None:
            self.page.preview_composition()

    def _show_bubble(self):
        if self.code and self._same_place():
            self.window.present(self.code, self.words, self.offset, self.rect)

    def _request_caret(self):
        # 焦点缓存用来判断能否输入，同一输入框内移动光标不会使它失效。
        # 每轮组字只定位一次，不在按键钩子或界面线程内等待辅助功能接口。
        if (self._caret_busy or self._caret_request is not None or not self.code
                or not self.anchor or len(self.anchor) == 4 or not self.active):
            return
        target = self.anchor[0]
        # 有 Win32 插入点时立即画；网页只给出输入框边界时先等一帧，避免从鼠标处跳过来。
        if not self.anchor[2] and not self.window.isVisible():
            self._caret_wait.start()
        token = self._caret_request = object()
        self._caret_busy = True

        def locate():
            rect = None
            try:
                from utils.quick_input_hint import locate_caret
                found = locate_caret(target)
                if found:
                    rect = found[0]
            finally:
                try:
                    self._caret_ready.emit(token, rect)
                except RuntimeError:
                    pass  # 程序退出时 Qt 对象可能已销毁。

        threading.Thread(target=locate, name="quick-input-caret", daemon=True).start()

    def _apply_caret(self, token, rect):
        self._caret_busy = False
        if token is not self._caret_request:
            # 旧查询结束时可能已经在输入下一个词。
            self._request_caret()
            return
        self._caret_wait.stop()
        if not self.code or not self._same_place():
            return
        if rect is not None and 0 < rect.bottom - rect.top <= 160 and 0 <= rect.right - rect.left <= 32:
            # 统一为插入点宽度，避免把宽字符误判为整个编辑框。
            self.rect = (rect.left, rect.top, rect.left + 2, rect.bottom)
            if self.window.isVisible():
                self.window.move_to_caret(rect)
                return
        if not self.window.isVisible():
            self._show_bubble()

    def _drop_retry(self):
        self._retry_timer.stop()
        self._pending_commit = None

    def _retry_commit(self):
        pending = self._pending_commit
        self._drop_retry()
        if pending is None:
            return
        code, anchor, text, word, tail = pending
        if code == self.code and anchor == self.anchor:
            try:
                self._commit(text, word, tail, retry=False)
            except Exception:
                self._cancel()
                logging.exception("急速输入法重新检查焦点失败")

    def _cancel(self):
        self._clear_english()
        self._caret_request = None
        self._caret_wait.stop()
        self._drop_retry()
        if self.code:
            self.window.hide()
            self._render()
        self.code, self.words, self.offset = "", [], 0
        self.anchor = None

    def _commit(self, text, learn_word=None, tail="", *, retry=True):
        self._drop_retry()
        code, anchor = self.code, self.anchor
        if not self._same_place():
            self._cancel()
            return
        if self._editable() != anchor or self.anchor != anchor:
            if retry and self._focus_timeout and code and self._same_place():
                # 不复用晚到的检测结果。新按键、鼠标、焦点变更或停用都会取消这次复查。
                self._pending_commit = (code, anchor, text, learn_word, tail)
                self._retry_timer.start()
                return
            self._cancel()
            return
        self._cancel()
        if not anchor or anchor != self._place():
            return
        if len(anchor) == 4:
            anchor[3].insertPlainText(text + tail)
        elif not send_text(text + tail):
            logging.warning("急速输入法未能完整发送文字")
            QApplication.beep()
            return
        try:
            if learn_word and code:
                # 不在 Windows 按键回调内提交 SQLite 事务。仍由连接所属的 Qt 线程写入。
                self._learning.append((code, learn_word))
                if not self._learn_timer.isActive():
                    self._learn_timer.start()
            self.page.external_commit(len(text + tail))
        except Exception:
            logging.exception("急速输入法更新统计失败")
        return True

    def _flush_learning(self):
        self._learn_timer.stop()
        pending, self._learning = self._learning, []
        engine = self.page.engine
        learn_fn = engine.learn_async if hasattr(type(engine), "learn_async") else engine.learn
        for code, word in pending:
            try:
                if code is None:
                    engine.english.learn(word)
                else:
                    learn_fn(code, word, "混输", True)
            except Exception:
                logging.exception("急速输入法保存学习记录失败")

    def _choose(self, slot):
        index = self.offset + slot
        if 0 <= slot < 9 and index < len(self.words):
            self._commit(self.words[index], self.words[index])
            return True
        return False

    def _click_choose(self, slot):
        if self.english_prefix.words:
            self._complete_english(slot)
        else:
            self._choose(slot)

    def _clear_english(self, *_):
        if self.english_prefix.text:
            self.english_prefix.reset()
            self.window.hide()

    def _language_changed(self, enabled):
        self.right_tap = False
        self.english_at = None
        self._cancel()

    def _english_letter(self, place, vk, shift, caps):
        self.english_at = place[:2]
        char = chr(vk) if shift != caps else chr(vk).lower()
        prefix = self.english_prefix.text + char
        full = self.page.digit_width.isChecked() is True
        if full:
            self.anchor = place
            if not self._commit(self.page.typed_text(char), retry=False):
                return False
            self.swallowed.add(vk)
        self._english_update(prefix)
        return full

    def _english_update(self, prefix):
        place = self._editable()
        if not prefix or not place or place[:2] != self.english_at:
            self._clear_english()
            return
        self.english_prefix.update(self.page.engine.english, prefix)
        if self.english_prefix.words:
            self._render()
        else:
            self.window.hide()

    def _complete_english(self, slot):
        choice = self.english_prefix.choice(slot)
        if not choice:
            return False
        place = self._editable()
        if not place or place[:2] != self.english_at:
            self._clear_english()
            return False
        word, suffix = choice
        self.anchor = place
        if self.page.digit_width.isChecked() is True:
            suffix = self.page.typed_text(suffix)
        if not self._commit(suffix, retry=False):
            return False
        self._learning.append((None, word))
        self._learn_timer.start()
        return True

    def _click_turn(self, forward):
        self._drop_retry()
        if forward and self.offset + 9 < len(self.words):
            self.offset += 9
        elif not forward:
            self.offset = max(0, self.offset - 9)
        self._render()

    def _symbol(self, char):
        try:
            return self.page.symbol_output(char)
        except Exception:
            return char

    def _on_key(self, code, wparam, lparam):
        try:
            if code == 0 and self._handle(wparam, ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents):
                return 1
        except Exception as exc:
            self._drop_buffer()
            self._cancel()
            self._defer_log("急速输入法处理按键失败", exc)
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _handle(self, message, key):
        vk = key.vkCode
        if key.flags & LLKHF_INJECTED:
            return False
        if message in (WM_KEYUP, WM_SYSKEYUP):
            if vk == 0xA1 and self.right_tap:
                if self._buffered:
                    self._flush_buffer()
                self.right_tap = False
                # 已在外部程序使用英文时，焦点检测暂时无结果也允许切回中文。
                # 本程序的输入框由 Qt 自行处理右 Shift，避免重复切换。
                switch = self.page.english_mode
                if self._editable():
                    switch.toggle()
                elif switch.isChecked() is True:
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
                    if pid.value and pid.value != os.getpid():
                        switch.setChecked(False)
            if vk in self.swallowed:
                self.swallowed.discard(vk)
                return True
            return False
        self._drop_retry()
        self.right_tap = False
        down = lambda v: user32.GetAsyncKeyState(v) & 0x8000
        if message != WM_KEYDOWN or any(down(v) for v in (VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)):
            if self._buffered:
                self._flush_buffer()
            self._cancel()
            self.english_at = None
            return False
        if self._buffered and not (0x41 <= vk <= 0x5A):
            # 非字母键：先把暂存字母处理完，再按原逻辑处理这一键，保证顺序。
            self._flush_buffer()
        if vk in (VK_ESCAPE, VK_RETURN) and (self.code or vk in self.swallowed):
            # 候选存在时先取消；同时吃掉长按产生的重复回车，避免误发送消息。
            self._cancel()
            self.english_at = None
            self.swallowed.add(vk)
            return True
        if vk in (VK_SHIFT, 0xA0, 0xA1):
            self.right_tap = vk == 0xA1 and not down(0xA0)
            return False
        shift = bool(down(VK_SHIFT))
        caps = bool(user32.GetKeyState(VK_CAPITAL) & 1)
        letter = 0x41 <= vk <= 0x5A
        if self.english_at and self.english_prefix.text:
            if vk == VK_BACK and (self.english_prefix.words or self.page.english_mode.isChecked() is True):
                self._english_update(self.english_prefix.text[:-1])
                return False
            if self.english_prefix.words and not shift:
                if vk == VK_SPACE and self._complete_english(0):
                    self.english_at = None
                    self.swallowed.add(vk)
                    return True
                if vk == VK_ESCAPE:
                    self._clear_english()
                    self.swallowed.add(vk)
                    return True
                if 0x31 <= vk <= 0x39:
                    if self._complete_english(vk - 0x31):
                        self.swallowed.add(vk)
                        return True
        if vk == VK_TAB:
            # 同一窗口内用 Tab 切换控件时不一定有焦点通知，丢掉旧的焦点判断。
            worker = self._focus_worker
            if worker is not None:
                worker.invalidate()
        if self.code and not self._same_place():
            self._cancel()
            return False
        # 临时英文只连续放行同一输入框的 A-Z。分隔键退出后走普通按键逻辑。
        if self.english_at:
            if letter:
                place = self._place()
                if place and self.english_at == place[:2]:
                    return self._english_letter(place, vk, shift, caps)
            self._clear_english()
            self.english_at = None
        if letter and self.page.english_mode.isChecked() is True:
            place = self._editable()
            return self._english_letter(place, vk, shift, caps) if place else False
        # 数字不是候选序号时也要提前准备焦点，否则下一次标点才启动查询。
        # 数字键不等后台结果，也不把未确认输入框的按键延后重放。
        if not self.code and not shift and (0x30 <= vk <= 0x39 or 0x60 <= vk <= 0x69):
            raw = str(vk - (0x60 if vk >= 0x60 else 0x30))
            place = self._editable()
            if not place:
                if self._focus_timeout and not self._warm_timer.isActive():
                    self._warm_target = user32.GetForegroundWindow()
                    self._warm_attempt = 0
                    self._warm_timer.start(25)
                return False
            output = self.page.typed_text(raw)
            if not output or output == raw:
                return False
            self.anchor = place
            self._commit(output)
            self.swallowed.add(vk)
            return True
        # 焦点还没确认时，先暂存开头的小写字母，不立刻漏成英文。
        if letter and not self.code and not self._buffered and not (shift and not caps) and not self.english_at:
            probe = self._editable()
            if not probe and self._focus_timeout:
                if self._buffer_letter(vk, False):
                    return True
            elif probe:
                self.anchor = probe
                self.code += chr(vk).lower()
                self._show()
                self.swallowed.add(vk)
                return True
            else:
                return False
        if self._buffered and letter:
            state = self._resolve_buffer()
            if state == "wait" and len(self._buffered) < BUFFER_MAX and not (shift and not caps):
                self._buffered.append((vk, False))
                self.swallowed.add(vk)
                return True
            if state == "edit":
                self._apply_buffer(self._buffer_anchor)
            elif state == "moved":
                self._drop_buffer()
            else:
                # 仍未确认且已满或超时，或确认不可输入：按顺序补发已暂存字母，这一键也放行。
                self._replay_buffer()
                if not (shift and not caps):
                    return False

        # Caps Lock 本身不启动英文。只有 Shift 实际打出大写字母时才进入。
        if letter and shift and not caps:
            place = self._editable()
            if self.code:
                self._commit(self.code)
            return self._english_letter(place, vk, shift, caps) if place else False

        # 主键盘 -、=、Shift+= 和小键盘减、加。没有可见候选时交给系统。
        if vk in (0xBB, 0x6B, 0x6D) or (vk == 0xBD and not shift):
            if self.words and (self.window.isVisible() or self._caret_wait.isActive()):
                self._click_turn(vk in (0xBB, 0x6B))
                self.swallowed.add(vk)
                return True
            if self.code:
                self._commit(self.code)
            return False

        punctuation = vk in PUNCT or (shift and 0x30 <= vk <= 0x39)
        if not self.code:
            if not (letter or punctuation):
                return False
            self.anchor = self._editable()
            if not self.anchor:
                return False
        if letter:
            if len(self.code) >= 40:
                self._commit(self.code)
                return False
            self.code += chr(vk).lower()
            self._show()
        elif vk == VK_SPACE:
            if not self._choose(0):
                self._commit(self.code)
        elif 0x31 <= vk <= 0x39 and not shift:
            self._choose(vk - 0x31)
        elif vk == VK_BACK:
            if len(self.code) == 1:
                self._cancel()
            else:
                self.code = self.code[:-1]
                self._show()
        elif vk in (VK_PRIOR, VK_NEXT) and not shift:
            self._click_turn(vk == VK_NEXT)
        elif punctuation:
            char = SHIFT_DIGITS[chr(vk)] if 0x30 <= vk <= 0x39 else PUNCT[vk][shift]
            symbol = self._symbol(char)
            if not self.code and symbol == char:
                self._cancel()
                return False
            word = self.words[self.offset] if self.offset < len(self.words) else None
            self._commit(word or self.code, word, symbol)
        else:
            self._cancel()
            return False
        self.swallowed.add(vk)
        return True
