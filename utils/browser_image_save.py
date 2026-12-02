"""Read the image under the cursor in Chrome and Edge when Alt+1 is pressed."""

import ctypes as ct
from ctypes import wintypes as wt
from queue import Empty, Queue
import re
import threading
import time
from uuid import UUID, uuid4


_BROWSERS = {"chrome.exe", "msedge.exe"}
_COPY_IMAGE_NAMES = {
    "copy image address", "copy image link", "copy image url",
    "复制图片地址", "复制图片链接", "复制图像地址", "复制图像链接",
    "複製圖片網址", "複製圖片連結", "複製影像網址", "複製影像連結", "複製圖像網址", "複製圖像連結",
}
_OBJECT_FOCUS = 0x8005
_SAVE_IMAGE_NAMES = {"save image as", "图片另存为", "图像另存为", "将图片另存为", "將圖片另存為", "另存圖片", "另存影像", "圖片另存新檔"}
_ROLE_MENU_ITEM = 0x0C
_ROLE_GRAPHIC = 0x28
_IMAGE_HOTKEY = ord("1")


def _menu_label(name):
    label = re.sub(r"\s*[（(]&?[A-Za-z][)）](?=\s*[.…]*\s*$)", "", name.split("\t", 1)[0])
    return label.replace("&", "").strip().rstrip(".…").strip().casefold()


def _image_src(attributes):
    for item in re.findall(r"(?:\\.|[^;\\])+", attributes):
        name, _, value = item.partition(":")
        if name == "src":
            return re.sub(r"\\(.)", r"\1", value)
    return ""


class _VariantValue(ct.Union):
    _fields_ = [("integer", wt.LONG), ("record", ct.c_void_p * 2)]


class _Variant(ct.Structure):
    _anonymous_ = ("value",)
    _fields_ = [("type", wt.WORD), ("reserved", wt.WORD * 3), ("value", _VariantValue)]


_GUID = ct.c_ubyte * 16
_IID_SERVICE_PROVIDER = _GUID.from_buffer_copy(UUID("6d5140c1-7436-11ce-8034-00aa006009fa").bytes_le)
_IID_ACCESSIBLE = _GUID.from_buffer_copy(UUID("618736e0-3c3d-11cf-810c-00aa00389b71").bytes_le)
_IID_ACCESSIBLE2 = _GUID.from_buffer_copy(UUID("e89f726e-c4f4-4c19-bb19-b647d7fa8478").bytes_le)
_OUT_POINTER = ct.POINTER(ct.c_void_p)


def _com_method(pointer, index, result, *args):
    vtable = ct.cast(pointer, ct.POINTER(_OUT_POINTER))[0]
    method = ct.WINFUNCTYPE(result, ct.c_void_p, *args)(vtable[index])
    return method


class _AccessibleImage:
    def __init__(self):
        self._from_point = ct.WinDLL("oleacc").AccessibleObjectFromPoint
        self._from_point.argtypes = (wt.POINT, _OUT_POINTER, ct.POINTER(_Variant))
        self._from_point.restype = wt.LONG
        ole = ct.WinDLL("oleaut32")
        self._clear = ole.VariantClear
        self._clear.argtypes = (ct.POINTER(_Variant),)
        self._free_string = ole.SysFreeString
        self._free_string.argtypes = (ct.c_void_p,)
        self._free_string.restype = None

    def src_at(self, point):
        accessible = ct.c_void_p()
        child_object = ct.c_void_p()
        provider = ct.c_void_p()
        ia2 = ct.c_void_p()
        attributes = ct.c_void_p()
        child, role = _Variant(), _Variant()
        name = ct.c_void_p()
        try:
            if self._from_point(point, ct.byref(accessible), ct.byref(child)) < 0 or not accessible:
                return ""
            get_role = _com_method(accessible, 13, wt.LONG, _Variant, ct.POINTER(_Variant))
            get_role(accessible, child, ct.byref(role))
            if role.type != 3 or role.integer != _ROLE_GRAPHIC:
                # Chrome can initially expose a placeholder while it builds the page accessibility tree.
                get_name = _com_method(accessible, 10, wt.LONG, _Variant, _OUT_POINTER)
                get_name(accessible, child, ct.byref(name))
            image = accessible
            if child.type == 3 and child.integer != 0:  # MSAA returned the image's parent.
                get_child = _com_method(accessible, 9, wt.LONG, _Variant, _OUT_POINTER)
                if get_child(accessible, child, ct.byref(child_object)) < 0 or not child_object:
                    return ""
                image = child_object
            query_interface = _com_method(image, 0, wt.LONG, ct.c_void_p, _OUT_POINTER)
            if query_interface(image, ct.byref(_IID_SERVICE_PROVIDER), ct.byref(provider)) < 0 or not provider:
                return ""
            query_service = _com_method(provider, 3, wt.LONG, ct.c_void_p, ct.c_void_p, _OUT_POINTER)
            if query_service(provider, ct.byref(_IID_ACCESSIBLE), ct.byref(_IID_ACCESSIBLE2), ct.byref(ia2)) < 0 or not ia2:
                return ""
            get_attributes = _com_method(ia2, 45, wt.LONG, _OUT_POINTER)  # IAccessible2::get_attributes
            if get_attributes(ia2, ct.byref(attributes)) >= 0 and attributes:
                return _image_src(ct.wstring_at(attributes.value))
            return ""
        finally:
            self._free_string(name)
            self._free_string(attributes)
            self._clear(ct.byref(role))
            self._clear(ct.byref(child))
            for pointer in (ia2, provider, child_object, accessible):
                if pointer:
                    _com_method(pointer, 2, wt.ULONG)(pointer)  # IUnknown::Release


class _AccessibleMenu:
    def __init__(self):
        oleacc = ct.WinDLL("oleacc")
        self._from_window = oleacc.AccessibleObjectFromWindow
        self._from_window.argtypes = (wt.HWND, wt.DWORD, ct.c_void_p, _OUT_POINTER)
        self._children = oleacc.AccessibleChildren
        self._children.argtypes = (ct.c_void_p, wt.LONG, wt.LONG, ct.POINTER(_Variant), ct.POINTER(wt.LONG))
        self._from_event = oleacc.AccessibleObjectFromEvent
        self._from_event.argtypes = (
            wt.HWND, wt.DWORD, wt.DWORD, ct.POINTER(ct.c_void_p), ct.POINTER(_Variant),
        )
        self._from_event.restype = wt.LONG
        ole = ct.WinDLL("oleaut32")
        self._clear = ole.VariantClear
        self._clear.argtypes = (ct.POINTER(_Variant),)
        self._free_string = ole.SysFreeString
        self._free_string.argtypes = (ct.c_void_p,)
        self._free_string.restype = None

    def activate(self, hwnd, names, still_current):
        """Invoke the verified native item without walking the menu with arrow keys."""
        root = ct.c_void_p()
        if self._from_window(hwnd, 0xfffffffc, ct.byref(_IID_ACCESSIBLE), ct.byref(root)) < 0 or not root:
            return False
        try:
            return self._find_item(root, _Variant(type=3), 0, names, still_current)
        finally:
            _com_method(root, 2, wt.ULONG)(root)

    def _find_item(self, node, child, depth, names, still_current):
        role, name = _Variant(), ct.c_void_p()
        try:
            get_role = _com_method(node, 13, wt.LONG, _Variant, ct.POINTER(_Variant))
            if get_role(node, child, ct.byref(role)) < 0 or role.type != 3:
                return False
            if role.integer == _ROLE_MENU_ITEM:
                get_name = _com_method(node, 10, wt.LONG, _Variant, _OUT_POINTER)
                if get_name(node, child, ct.byref(name)) >= 0 and name:
                    if _menu_label(ct.wstring_at(name.value)) in names and still_current():
                        return _com_method(node, 25, wt.LONG, _Variant)(node, child) == 0
                return False
            if depth >= 8 or child.integer:
                return False
            count = wt.LONG()
            if _com_method(node, 8, wt.LONG, ct.POINTER(wt.LONG))(node, ct.byref(count)) < 0 or not 0 < count.value <= 128:
                return False
            items = (_Variant * count.value)()
            fetched = wt.LONG()
            try:
                if self._children(node, 0, count, items, ct.byref(fetched)) < 0:
                    return False
                for item in items[:fetched.value]:
                    if item.type == 3 and item.integer and self._find_item(node, item, depth + 1, names, still_current):
                        return True
                    if item.type == 9:  # VT_DISPATCH, obtain an IAccessible reference.
                        dispatch = item.record[0]
                        obj = ct.c_void_p()
                        if dispatch and _com_method(dispatch, 0, wt.LONG, ct.c_void_p, _OUT_POINTER)(
                                dispatch, ct.byref(_IID_ACCESSIBLE), ct.byref(obj)) >= 0 and obj:
                            try:
                                if self._find_item(obj, _Variant(type=3), depth + 1, names, still_current):
                                    return True
                            finally:
                                _com_method(obj, 2, wt.ULONG)(obj)
            finally:
                for item in items:
                    self._clear(ct.byref(item))
            return False
        finally:
            self._free_string(name)
            self._clear(ct.byref(role))

    def event_item(self, hwnd, obj_id, child_id):
        accessible, child = ct.c_void_p(), _Variant()
        if self._from_event(hwnd, obj_id, child_id, ct.byref(accessible), ct.byref(child)) < 0 or not accessible:
            return None, ""
        vtable = ct.cast(accessible, ct.POINTER(ct.POINTER(ct.c_void_p)))[0]
        release = ct.WINFUNCTYPE(wt.ULONG, ct.c_void_p)(vtable[2])
        get_role = ct.WINFUNCTYPE(wt.LONG, ct.c_void_p, _Variant, ct.POINTER(_Variant))(vtable[13])
        get_name = ct.WINFUNCTYPE(wt.LONG, ct.c_void_p, _Variant, ct.POINTER(ct.c_void_p))(vtable[10])
        role, name = _Variant(), ct.c_void_p()
        try:
            if get_role(accessible, child, ct.byref(role)) < 0 or role.type != 3:  # VT_I4
                return None, ""
            if role.integer == _ROLE_MENU_ITEM and get_name(accessible, child, ct.byref(name)) >= 0 and name:
                return role.integer, ct.wstring_at(name.value)
            return role.integer, ""
        finally:
            self._free_string(name)
            self._clear(ct.byref(role))
            self._clear(ct.byref(child))
            release(accessible)


class _MainThreadCall:
    """把函数投递到 Qt 主线程执行，调用线程等待结果。

    剪贴板的 Open/Empty/SetClipboardData 以前在后台线程里和 Qt 主线程的剪贴板
    监听并发执行，曾引发堆损坏崩溃。这里让这些调用都在主线程做；
    调用线程不用阻塞主线程，超时（默认 3 秒）就放弃，并保证迟到的任务不再执行。
    必须在 Qt 主线程里创建。没有 QApplication 或不在主线程时退化为直接调用。
    """

    def __init__(self):
        self._inv = None
        self._main = None
        try:
            from PyQt5.QtCore import QCoreApplication, QObject, Qt, QThread, pyqtSignal

            app = QCoreApplication.instance()
            if app is None or QThread.currentThread() is not app.thread():
                return

            class _Invoker(QObject):
                request = pyqtSignal(object)

                def __init__(self):
                    super().__init__()
                    self.request.connect(self._run, Qt.QueuedConnection)

                def _run(self, job):
                    job()

            self._inv = _Invoker()
            self._main = app.thread()
            self._qthread = QThread
        except Exception:
            self._inv = None

    @classmethod
    def direct(cls):
        obj = cls.__new__(cls)
        obj._inv = None
        obj._main = None
        obj._qthread = None
        return obj

    def call(self, fn, timeout=3.0):
        if self._inv is None or self._qthread.currentThread() is self._main:
            return fn()
        box = {}
        done = threading.Event()
        state_lock = threading.Lock()

        def job():
            with state_lock:
                if box.get("cancel"):
                    return
                box["started"] = True
            try:
                box["result"] = fn()
            except BaseException as exc:  # noqa: BLE001 - 原样交回调用线程
                box["error"] = exc
            finally:
                done.set()

        self._inv.request.emit(job)
        if not done.wait(timeout):
            with state_lock:
                if not box.get("started"):
                    box["cancel"] = True
                    raise OSError("主线程繁忙，剪贴板操作超时。")
            done.wait(timeout)  # 已经开始执行，再等它跑完
        if "error" in box:
            raise box["error"]
        return box.get("result")



_TEXT_CLIPBOARD_FORMATS = frozenset({
    1,       # CF_TEXT
    7,       # CF_OEMTEXT
    13,      # CF_UNICODETEXT
    16,      # CF_LOCALE（Windows 随文字自动附带）
    0x0081,  # CF_DSPTEXT
})

_CF_STANDARD_NAMES = {
    1: "CF_TEXT",
    2: "CF_BITMAP",
    3: "CF_METAFILEPICT",
    4: "CF_SYLK",
    5: "CF_DIF",
    6: "CF_TIFF",
    7: "CF_OEMTEXT",
    8: "CF_DIB",
    9: "CF_PALETTE",
    10: "CF_PENDATA",
    11: "CF_RIFF",
    12: "CF_WAVE",
    13: "CF_UNICODETEXT",
    14: "CF_ENHMETAFILE",
    15: "CF_HDROP",
    16: "CF_LOCALE",
    17: "CF_DIBV5",
    0x0080: "CF_OWNERDISPLAY",
    0x0081: "CF_DSPTEXT",
    0x0082: "CF_DSPBITMAP",
    0x0083: "CF_DSPMETAFILEPICT",
    0x008E: "CF_DSPENHMETAFILE",
}

_kernel32 = ct.WinDLL("kernel32", use_last_error=True)
_GlobalSize = _kernel32.GlobalSize
_GlobalSize.argtypes = (ct.c_void_p,)
_GlobalSize.restype = ct.c_size_t


def _clipboard_format_name(clipboard, kind):
    name = _CF_STANDARD_NAMES.get(kind)
    if name:
        return name
    try:
        registered = clipboard.GetClipboardFormatName(kind)
    except Exception:
        registered = ""
    return registered or ("CF_%s" % kind)


# These standard formats are GDI objects, not HGLOBAL blocks. GlobalSize() on
# them can corrupt the heap, so the log only records the type name.
_GDI_CLIPBOARD_FORMATS = frozenset({
    2,       # CF_BITMAP
    3,       # CF_METAFILEPICT
    9,       # CF_PALETTE
    14,      # CF_ENHMETAFILE
    0x0080,  # CF_OWNERDISPLAY
    0x0082,  # CF_DSPBITMAP
    0x0083,  # CF_DSPMETAFILEPICT
    0x008E,  # CF_DSPENHMETAFILE
})


def _clipboard_format_probe(clipboard, kind):
    """返回 (类型名, 长度)，不取出、不记录剪贴板内容。"""
    if kind in _GDI_CLIPBOARD_FORMATS:
        return "gdi", -1
    try:
        handle = int(clipboard.GetClipboardDataHandle(kind) or 0)
    except Exception:
        handle = 0
    if not handle:
        return "empty", 0
    try:
        size = int(_GlobalSize(ct.c_void_p(handle)))
    except Exception:
        size = -1
    return "handle", size


def _clipboard_formats_log(clipboard, formats):
    if not formats:
        return "(empty)"
    parts = []
    for kind in formats:
        typ, length = _clipboard_format_probe(clipboard, kind)
        parts.append("%s/%s type=%s len=%s" % (
            kind, _clipboard_format_name(clipboard, kind), typ, length))
    return ", ".join(parts)


def _is_text_only_clipboard(formats):
    return all(kind in _TEXT_CLIPBOARD_FORMATS for kind in formats)


def _iter_clipboard_formats(clipboard):
    formats = []
    kind = clipboard.EnumClipboardFormats(0)
    while kind:
        formats.append(kind)
        kind = clipboard.EnumClipboardFormats(kind)
    return formats


def snapshot_clipboard_text(clipboard, log):
    """在已打开的剪贴板里检查格式。

    仅有文字（及 CF_LOCALE 等附属格式）时返回 (sequence, text)，
    text 只含 CF_UNICODETEXT；否则返回 None，表示应走浏览器另存为。
    只往日志写格式编号、名称、类型和长度，不写内容。
    """
    formats = _iter_clipboard_formats(clipboard)
    desc = _clipboard_formats_log(clipboard, formats)
    edp = clipboard.RegisterClipboardFormat("EnterpriseDataProtectionId")
    if edp in formats:
        log.info("速存图片：剪贴板格式 [%s] route=save-as reason=EnterpriseDataProtectionId", desc)
        log.info("速存图片：剪贴板带 EnterpriseDataProtectionId，使用浏览器另存为")
        return None
    if not _is_text_only_clipboard(formats):
        log.info("速存图片：剪贴板格式 [%s] route=save-as", desc)
        return None
    text = ""
    if clipboard.IsClipboardFormatAvailable(clipboard.CF_UNICODETEXT):
        try:
            data = clipboard.GetClipboardData(clipboard.CF_UNICODETEXT)
        except clipboard.error as exc:
            if getattr(exc, "funcname", "") != "GetClipboardData" or exc.winerror != 0:
                raise
            log.info("速存图片：剪贴板格式 [%s] route=save-as reason=text-unreadable", desc)
            return None
        if data is None:
            text = ""
        elif not isinstance(data, str):
            log.info(
                "速存图片：剪贴板格式 [%s] route=save-as reason=text-type=%s",
                desc, type(data).__name__)
            return None
        else:
            text = data
    log.info(
        "速存图片：剪贴板格式 [%s] route=text type=str text_len=%d",
        desc, len(text))
    return clipboard.GetClipboardSequenceNumber(), text


def restore_clipboard_text(clipboard, text, log):
    """在已打开的剪贴板里清空，并只写回 CF_UNICODETEXT。

    记录还原开始和结果。失败只记日志并返回 False，不向外抛出。
    """
    if text is None:
        text = ""
    text_len = len(text) if isinstance(text, str) else -1
    log.info("速存图片：开始还原剪贴板 route=text text_len=%s", text_len)
    try:
        if not isinstance(text, str):
            raise TypeError("clipboard restore expects str, got %s" % type(text).__name__)
        clipboard.EmptyClipboard()
        if text:
            clipboard.SetClipboardData(clipboard.CF_UNICODETEXT, text)
        log.info("速存图片：还原剪贴板完成 ok=True route=text text_len=%d", len(text))
        return True
    except Exception:
        log.exception("速存图片：还原剪贴板失败 route=text text_len=%s", text_len)
        return False


class _CopyImageMenu:
    def __init__(self, user32, gui, process, pythoncom, log, main_call=None):
        import win32api
        import win32clipboard

        self._user32 = user32
        self._gui = gui
        self._process = process
        self._input = win32api
        self._clipboard = win32clipboard
        self._log = log
        self._main_call = main_call or _MainThreadCall.direct()
        self._pump = pythoncom.PumpWaitingMessages
        self._menu = _AccessibleMenu()
        self._callback_type = ct.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
        event_api = ct.WinDLL("user32", use_last_error=True)
        self._hook = event_api.SetWinEventHook
        self._hook.argtypes = (wt.DWORD, wt.DWORD, wt.HMODULE, self._callback_type, wt.DWORD, wt.DWORD, wt.DWORD)
        self._hook.restype = wt.HANDLE
        self._unhook = event_api.UnhookWinEvent
        self._unhook.argtypes = (wt.HANDLE,)
        self._unhook.restype = wt.BOOL

    def _popups(self, browser):
        windows = []

        def collect(hwnd, _):
            try:
                if hwnd != browser and self._gui.IsWindowVisible(hwnd) and self._gui.GetAncestor(hwnd, 3) == browser:
                    if self._gui.GetClassName(hwnd).startswith("Chrome_WidgetWin_"):
                        windows.append(hwnd)
            except self._gui.error as exc:
                if exc.winerror != 1400 and self._gui.IsWindow(hwnd):
                    raise
                # A window enumerated by Windows can disappear before inspection.
            return True

        self._gui.EnumWindows(collect, None)
        return windows

    def _press(self, key):
        self._input.keybd_event(key, 0, 0, 0)
        self._input.keybd_event(key, 0, 2, 0)

    def _clipboard_snapshot(self):
        """备份剪贴板中的纯文字。实际读取在 Qt 主线程执行；被占用时在本线程里重试。

        只有文字时返回 (序号, 文本)；含图片、文件或其他格式时返回 None，改走另存为。
        """
        deadline = time.monotonic() + 0.4
        while True:
            try:
                return self._main_call.call(self._clipboard_snapshot_once)
            except self._clipboard.error as exc:
                if (getattr(exc, "funcname", "") != "OpenClipboard" or exc.winerror != 5
                        or time.monotonic() >= deadline):
                    raise
                time.sleep(0.02)

    def _clipboard_snapshot_once(self):
        clipboard = self._clipboard
        clipboard.OpenClipboard()
        try:
            return snapshot_clipboard_text(clipboard, self._log)
        finally:
            clipboard.CloseClipboard()

    def _read_and_restore(self, browser_pid, sequence, saved, owner):
        """读取浏览器放进剪贴板的地址并还原原文字。读写都在 Qt 主线程执行。"""
        return self._main_call.call(
            lambda: self._read_and_restore_once(browser_pid, sequence, saved, owner))

    def _read_and_restore_once(self, browser_pid, sequence, saved, owner):
        clipboard = self._clipboard
        if clipboard.GetClipboardSequenceNumber() == sequence:
            return None
        clipboard.OpenClipboard(owner)
        try:
            source = clipboard.GetClipboardOwner()
            if not source or self._process.GetWindowThreadProcessId(source)[1] != browser_pid:
                return ""
            if not clipboard.IsClipboardFormatAvailable(clipboard.CF_UNICODETEXT):
                return None
            address = clipboard.GetClipboardData(clipboard.CF_UNICODETEXT).strip()
            restore_clipboard_text(clipboard, saved if isinstance(saved, str) else "", self._log)
            return address if address.lower().startswith(("http://", "https://")) else ""
        finally:
            clipboard.CloseClipboard()

    def capture(self, browser, point, stop):
        gui = self._gui
        clipboard = self._clipboard
        owner = None
        window = None
        hook = None
        focused_item = None
        stage = "检查浏览器窗口"

        @self._callback_type
        def on_focus(_hook, _event, hwnd, obj, child, _thread, _time):
            nonlocal focused_item
            if hwnd == window and obj == -4 and child:
                try:
                    role, name = self._menu.event_item(hwnd, obj, child)
                    focused_item = (child, _menu_label(name)) if role == _ROLE_MENU_ITEM else None
                except (OSError, gui.error):
                    focused_item = None

        try:
            cursor = wt.POINT()
            if not self._user32.GetPhysicalCursorPos(ct.byref(cursor)):
                return "", "无法确认鼠标位置。"
            if gui.GetForegroundWindow() != browser or (cursor.x, cursor.y) != (point.x, point.y):
                return "", "识别后鼠标已移动，未继续取址。"
            # The request is posted on key-down. A normal tap still has Alt down here.
            deadline = time.monotonic() + 1.0
            while self._user32.GetAsyncKeyState(0x12) & 0x8000:
                if stop.wait(0.01) or time.monotonic() >= deadline:
                    return "", "请松开 Alt 后重试。"
            if any(self._user32.GetAsyncKeyState(key) & 0x8000 for key in (0x01, 0x02)):
                return "", "请松开鼠标后重试。"
            stage = "备份剪贴板"
            snapshot = self._clipboard_snapshot()
            native = snapshot is None
            if native:
                from utils.browser_save_dialog import owned_save_dialogs
                previous_dialogs = owned_save_dialogs(browser)
                names, item_text = _SAVE_IMAGE_NAMES, "图片另存为"
            else:
                sequence, saved = snapshot
                names, item_text = _COPY_IMAGE_NAMES, "复制图片地址"
            stage = "定位浏览器菜单"
            if not native:
                owner = gui.CreateWindow("Static", "", 0, 0, 0, 0, 0, 0, 0, self._input.GetModuleHandle(None), None)
            before = set(self._popups(browser))
            if (
                stop.is_set() or (not native and clipboard.GetClipboardSequenceNumber() != sequence)
                or gui.GetForegroundWindow() != browser or not self._user32.GetPhysicalCursorPos(ct.byref(cursor))
                or (cursor.x, cursor.y) != (point.x, point.y)
            ):
                return "", "浏览器状态已变化，未继续取址。"
            hook = self._hook(_OBJECT_FOCUS, _OBJECT_FOCUS, None, on_focus, 0, 0, 2)
            if not hook:
                return "", "无法读取浏览器图片菜单。"
            self._input.mouse_event(0x0008, 0, 0, 0, 0)  # MOUSEEVENTF_RIGHTDOWN
            self._input.mouse_event(0x0010, 0, 0, 0, 0)  # MOUSEEVENTF_RIGHTUP
            for _ in range(50):
                if stop.wait(0.01):
                    return "", "浏览器状态已变化，未继续取址。"
                foreground = gui.GetForegroundWindow()
                if not foreground or gui.GetAncestor(foreground, 3) != browser:
                    return "", "浏览器状态已变化，未继续取址。"
                window = next((hwnd for hwnd in self._popups(browser) if hwnd not in before), None)
                if window:
                    break
            if not window:
                return "", "浏览器没有显示图片菜单。"
            visited = set()
            deadline = time.monotonic() + 2.5
            def still_current():
                foreground = gui.GetForegroundWindow()
                return (not stop.is_set() and gui.IsWindowVisible(window)
                        and foreground and gui.GetAncestor(foreground, 3) == browser
                        and (native or clipboard.GetClipboardSequenceNumber() == sequence))

            stage = "选择" + item_text
            activated = self._menu.activate(window, names, still_current)
            while not activated:
                if time.monotonic() >= deadline:
                    return "", f"浏览器没有提供「{item_text}」菜单项。"
                if not still_current():
                    return "", "浏览器图片菜单已关闭。"
                self._pump()
                if focused_item is not None:
                    child, label = focused_item
                    if label in names:
                        if not native and clipboard.GetClipboardSequenceNumber() != sequence:
                            return "", "剪贴板已改变，取消浏览器取址。"
                        self._press(0x0D)  # Enter, while the verified menu item is focused.
                        break
                    if child in visited:
                        return "", f"浏览器没有提供「{item_text}」菜单项。"
                    visited.add(child)
                    focused_item = None
                self._press(0x28)  # Wait for this item's focus event before advancing again.
                until = time.monotonic() + 0.15
                while focused_item is None and time.monotonic() < until and not stop.wait(0.005):
                    self._pump()
            if native:
                from utils.browser_save_dialog import wait_for_save_dialog
                dialog = wait_for_save_dialog(browser, previous_dialogs, stop)
                if not dialog:
                    return "", "未识别到浏览器新打开的另存为窗口。"
                return dialog, "浏览器图片另存为"
            stage = "读取图片地址并恢复剪贴板"
            pid = self._process.GetWindowThreadProcessId(browser)[1]
            for attempt in range(18):
                try:
                    address = self._read_and_restore(pid, sequence, saved, owner)
                except clipboard.error as exc:
                    if exc.funcname not in ("OpenClipboard", "GetClipboardData") or attempt == 17:
                        raise
                    address = None
                if address is not None:
                    return address, "浏览器菜单取址。" if address else "浏览器未返回可下载的图片地址。"
                time.sleep(0.025)
            return "", "浏览器没有返回图片地址。"
        except (OSError, gui.error) as exc:
            self._log.exception("速存图片取址失败：%s", stage)
            code = getattr(exc, "winerror", None)
            if getattr(exc, "funcname", "") == "OpenClipboard" and code == 5:
                return "", "剪贴板正被占用，请稍后再按 Alt+1。"
            detail = getattr(exc, "funcname", None) or type(exc).__name__
            if code is not None:
                detail += f"，错误码 {code}"
            return "", f"{stage}失败（{detail}）。"
        finally:
            if hook:
                self._unhook(hook)
            try:
                foreground = gui.GetForegroundWindow() if window else None
                if window and foreground in (browser, window) and gui.IsWindowVisible(window):
                    self._press(0x1B)
            except (OSError, gui.error):
                self._log.debug("速存图片：关闭浏览器菜单失败", exc_info=True)
            if owner:
                try:
                    gui.DestroyWindow(owner)
                except (OSError, gui.error):
                    self._log.debug("速存图片：释放剪贴板窗口失败", exc_info=True)


class BrowserImageSave:
    def __init__(self, log, on_link, on_hover=None, on_trigger=None, on_save_dialog=None):
        self._on_link = on_link
        self._on_hover = on_hover
        self._on_trigger = on_trigger
        self._on_save_dialog = on_save_dialog
        self._log = log
        self._lock = threading.Lock()
        self._run = None
        self._main_call = _MainThreadCall()  # 在主线程创建，供取址线程投递剪贴板操作

    @property
    def running(self):
        with self._lock:
            return self._run is not None

    def configure(self, enabled):
        with self._lock:
            if not enabled and self._run is not None:
                self._run.set()
                self._run = None
            elif enabled and self._run is None:
                stop = self._run = threading.Event()
                threading.Thread(target=self._watch, args=(stop,), name="browser-image-save", daemon=True).start()

    def _watch(self, stop):
        try:
            import pythoncom
            import win32gui
            import win32process
            import psutil

            pythoncom.CoInitialize()
            try:
                self._watch_windows(stop, pythoncom, win32gui, win32process, psutil)
            finally:
                pythoncom.CoUninitialize()
        except Exception:
            self._log.exception("速存图片的浏览器窗口监控退出")
        finally:
            stop.set()
            with self._lock:
                if self._run is stop:
                    self._run = None

    def _capture_hover_links(self, stop, requests, capturing, user32, pythoncom, gui, process, supported_browser):
        # Keep COM hit testing off the keyboard-hook thread, since the browser may respond slowly.
        window_at_point = user32.WindowFromPhysicalPoint
        window_at_point.argtypes = (wt.POINT,)
        window_at_point.restype = wt.HWND
        cursor_pos = user32.GetPhysicalCursorPos

        def link_at(hwnd, point):
            try:
                hit = window_at_point(point)
                if gui.GetForegroundWindow() == hwnd and hit and gui.GetAncestor(hit, 2) == hwnd:  # GA_ROOT
                    return accessibility.src_at(point)
            except (OSError, gui.error):
                pass
            return ""

        pythoncom.CoInitialize()
        operation_id = ""
        try:
            accessibility = _AccessibleImage()
            menu = None
            last_window = None
            last_point = None
            browser_is_foreground = False
            hover_ready = False
            hover_check_at = 0.0
            while not stop.is_set():
                try:
                    operation_id, hwnd, x, y, pressed_at = requests.get(timeout=0.15)
                except Empty:
                    if self._on_hover is None:
                        continue
                    hwnd = gui.GetForegroundWindow()
                    if hwnd != last_window:
                        browser_is_foreground = bool(supported_browser(hwnd))
                        last_window = hwnd
                    point = wt.POINT()
                    where = (hwnd, point.x, point.y) if browser_is_foreground and cursor_pos(ct.byref(point)) else None
                    now = time.monotonic()
                    if where != last_point:
                        last_point = where
                        hover_check_at = now + 0.15
                        ready = False
                    elif where is None or now < hover_check_at:
                        continue
                    else:
                        hover_check_at = now + 0.6
                        ready = link_at(hwnd, point).lower().startswith(("http://", "https://"))
                    if ready != hover_ready and not stop.is_set():
                        hover_ready = ready
                        self._on_hover(ready)
                    continue
                point = wt.POINT(x, y)
                # A carousel may retain the previous slide's IA2 src, and srcset may
                # display a different URL from src. Only the renderer context menu
                # identifies the resource actually hit by this click.
                hit = window_at_point(point)
                link, reason = "", "光标未命中当前浏览器窗口。"
                if time.monotonic() - pressed_at > 0.5:
                    reason = "浏览器响应超时，请在目标图片上重试。"
                elif hit and gui.GetAncestor(hit, 2) == hwnd and gui.GetForegroundWindow() == hwnd:
                    if menu is None:
                        menu = _CopyImageMenu(user32, gui, process, pythoncom, self._log, self._main_call)
                    link, reason = menu.capture(hwnd, point, stop)
                if not stop.is_set():
                    if isinstance(link, int):
                        if self._on_save_dialog:
                            self._on_save_dialog(operation_id, hwnd, link)
                        elif self._on_link:
                            self._on_link(operation_id, "", "请在浏览器中确认保存。")
                    elif self._on_link is not None:
                        self._on_link(operation_id, link, reason)
                operation_id = ""
                capturing.clear()
        except Exception:
            self._log.exception("读取光标下图片地址失败")
            stop.set()
            if self._on_link is not None:
                if operation_id:
                    self._on_link(operation_id, "", "浏览器辅助功能读取失败。")
                while not requests.empty():
                    pending_id, *_ = requests.get_nowait()
                    self._on_link(pending_id, "", "浏览器辅助功能读取失败。")
        finally:
            pythoncom.CoUninitialize()

    def _watch_windows(self, stop, pythoncom, gui, process, psutil):
        import win32event

        user32 = ct.WinDLL("user32", use_last_error=True)
        key_callback_type = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, ct.c_size_t, ct.c_ssize_t)
        hook_keyboard = user32.SetWindowsHookExW
        hook_keyboard.argtypes = (ct.c_int, key_callback_type, wt.HINSTANCE, wt.DWORD)
        hook_keyboard.restype = wt.HANDLE
        unhook_keyboard = user32.UnhookWindowsHookEx
        unhook_keyboard.argtypes = (wt.HANDLE,)
        unhook_keyboard.restype = wt.BOOL
        next_keyboard = user32.CallNextHookEx
        next_keyboard.argtypes = (wt.HANDLE, ct.c_int, ct.c_size_t, ct.c_ssize_t)
        next_keyboard.restype = ct.c_ssize_t
        cursor_pos = user32.GetPhysicalCursorPos
        cursor_pos.argtypes = (ct.POINTER(wt.POINT),)
        cursor_pos.restype = wt.BOOL
        requests = Queue(maxsize=1)
        capturing = threading.Event()
        hotkey_down = False

        def browser_for(hwnd):
            _, pid = process.GetWindowThreadProcessId(hwnd)
            return psutil.Process(pid).name().lower()

        def supported_browser(hwnd):
            try:
                if hwnd and gui.GetClassName(hwnd).startswith("Chrome_WidgetWin_"):
                    name = browser_for(hwnd)
                    if name in _BROWSERS:
                        return name
            except (OSError, psutil.Error, gui.error):
                pass
            return ""

        @key_callback_type
        def on_key(code, message, data):
            nonlocal hotkey_down
            if code == 0 and not stop.is_set():
                key, _, flags = ct.cast(data, ct.POINTER(wt.DWORD * 3)).contents
                if key == _IMAGE_HOTKEY and hotkey_down:
                    if flags & 0x80:  # LLKHF_UP
                        hotkey_down = False
                    return 1
                if key == _IMAGE_HOTKEY and message in (0x0100, 0x0104) and flags & 0x20 and not any(
                    user32.GetAsyncKeyState(modifier) & 0x8000 for modifier in (0x10, 0x11, 0x5B, 0x5C)
                ):
                    hwnd = gui.GetForegroundWindow()
                    browser = supported_browser(hwnd)
                    if browser:
                        hotkey_down = True
                        operation_id = uuid4().hex
                        if self._on_trigger is not None:
                            self._on_trigger(operation_id, browser)
                        point = wt.POINT()
                        if capturing.is_set():
                            self._on_link(operation_id, "", "正在识别前一张图片，请稍后重试。")
                        elif cursor_pos(ct.byref(point)):
                            capturing.set()
                            requests.put_nowait((operation_id, hwnd, point.x, point.y, time.monotonic()))
                        else:
                            self._on_link(operation_id, "", "无法读取鼠标位置。")
                        return 1
            return next_keyboard(None, code, message, data)

        keyboard = hook_keyboard(13, on_key, None, 0)  # WH_KEYBOARD_LL
        if not keyboard:
            raise ct.WinError(ct.get_last_error())
        try:
            threading.Thread(
                target=self._capture_hover_links, args=(stop, requests, capturing, user32, pythoncom, gui, process, supported_browser),
                name="browser-image-hit-test", daemon=True,
            ).start()
            while not stop.is_set():
                win32event.MsgWaitForMultipleObjects((), False, 100, win32event.QS_ALLINPUT)
                if pythoncom.PumpWaitingMessages():
                    break
        finally:
            unhook_keyboard(keyboard)
