"""Global toggle and local candidate lookup for the Windows text service."""
from utils import hotkey_map as hkmap
import ctypes
from ctypes import wintypes
import os
import time
from string import punctuation
from pathlib import Path
from uuid import uuid4
import winreg

from PyQt5.QtCore import QAbstractNativeEventFilter, QEvent, QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QIcon, QPainter, QPainterPath, QPixmap
from PyQt5.QtNetwork import QLocalServer
from PyQt5.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from utils.quick_input_hint import ActivationHint, foreground
from utils.quick_input_hook import KeyboardComposer
from utils.app_paths import resource_path
from utils.selection_capture import win_register_hotkey, win_unregister_hotkey

HOTKEY_ID = 0x3449
SETTINGS = r"Software\DesktopAssistant\QuickInput"


class ShortcutFilter(QAbstractNativeEventFilter):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x21 and self.owner.page and self.owner.page.external_target:
                widget = QApplication.widgetAt(QCursor.pos())
                panel = self.owner.page.candidate_panel
                if widget and (panel is widget or panel.isAncestorOf(widget)):
                    return True, 3  # MA_NOACTIVATE: leave the chat caret in place.
            if msg.message == 0x312 and msg.wParam == HOTKEY_ID:
                self.owner.shortcut.emit()
                return True, 0
        return False, 0


def check_result(result, operation):
    if result != 0:
        raise RuntimeError(f"{operation}失败（0x{result & 0xffffffff:08X}）")


def frontend():
    arch = "x64" if ctypes.sizeof(ctypes.c_void_p) == 8 else "x86"
    path = Path(resource_path("assets", "quick_input", "windows", arch, "quick_tip_v17.dll"))
    dll = ctypes.WinDLL(str(path))
    dll.Capture.argtypes = dll.SwitchProfile.argtypes = [ctypes.c_void_p]
    dll.RegisterTip.argtypes = []
    dll.QuickProfileActive.argtypes = []
    dll.QuickProfileEnabled.argtypes = dll.DisableQuickProfile.argtypes = []
    dll.SwitchWindowThread.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.ReleaseThreadHooks.argtypes = []
    return dll


class GUIThreadInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]


WinEventProc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)


class QuickInputTray(QSystemTrayIcon):
    """仅跨应用输入已开启时显示，不占用系统语言指示器。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.setToolTip("DA · 急速输入法已开启\nAlt＋· 关闭跨应用输入")
        icon = QIcon()
        # 按 16px 网格绘制，避免小尺寸下系统字体把两个字母挤在一起。
        letters = QPainterPath()
        letters.moveTo(1, 3)
        letters.lineTo(4, 3)
        letters.cubicTo(9, 3, 9, 13, 4, 13)
        letters.lineTo(1, 13)
        letters.closeSubpath()
        letters.moveTo(3, 5)
        letters.lineTo(4, 5)
        letters.cubicTo(6.5, 5, 6.5, 11, 4, 11)
        letters.lineTo(3, 11)
        letters.closeSubpath()
        letters.moveTo(7.5, 13)
        for x, y in ((10, 3), (12.5, 3), (15, 13), (13, 13), (12.5, 11),
                     (10, 11), (9.5, 13)):
            letters.lineTo(x, y)
        letters.closeSubpath()
        letters.moveTo(10.4, 9)
        letters.lineTo(11.25, 5.3)
        letters.lineTo(12.1, 9)
        letters.closeSubpath()
        for size in (16, 20, 24, 28, 32, 40, 48, 64):
            pm = QPixmap(size, size)
            pm.fill(Qt.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.scale(size / 16, size / 16)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#1464dd"))
            painter.drawRoundedRect(0, 0, 16, 16, 3.5, 3.5)
            painter.fillPath(letters, QColor("#ffffff"))
            painter.end()
            icon.addPixmap(pm)
        self.setIcon(icon)


class QuickInputSystem(QObject):
    shortcut = pyqtSignal()
    active_changed = pyqtSignal(bool)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.saved = None
        self.was_enabled = True  # 开启前「英语(美国)急速输入法」是否已在系统列表里启用
        self.dll = None
        self.thread_windows = set()  # 已切到急速输入法的其它程序窗口（关闭时逐个恢复）
        self.foreground_hook = None
        self.foreground_proc = WinEventProc(self._foreground_changed)
        self.page = None
        self.composer = None
        self.busy = False
        self.bound = False
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self.endpoint = ""
        self.pending_choice = None
        self.panel_window = None
        QApplication.instance().installEventFilter(self)
        self.tray = QuickInputTray(self)
        self.active_changed.connect(self.tray.setVisible)
        self.activation_hint = ActivationHint(self)
        self.filter = ShortcutFilter(self)
        QApplication.instance().installNativeEventFilter(self.filter)
        self.shortcut.connect(self.toggle_shortcut, type=Qt.QueuedConnection)
        QApplication.instance().aboutToQuit.connect(self.release)
        self.bind()

    def unbind_shortcut(self):
        if self.bound:
            win_unregister_hotkey(HOTKEY_ID)
            self.bound = False

    def bind(self):
        if not self.bound:
            self.bound, _ = hkmap.register(win_register_hotkey, HOTKEY_ID, "quick")
        return self.bound

    def toggle_shortcut(self):
        self.toggle(hint_target=foreground())

    def toggle(self, checked=False, *, hint_target=None):
        if self.busy:
            return
        self.busy = True
        try:
            if self.saved is not None:
                self._stop()
                return
            # 直接模式：不再加载 TSF 输入法（quick_tip_*.dll），用全局键盘钩子在有光标的输入框里组字。
            if self.page is None:
                self.page = self.host._ensure_page("quick_input")
                if self.page:
                    self.page.external_choice.connect(self._choose_external)
            if self.page is None:
                raise RuntimeError("急速输入法页面未能加载")
            if self.composer is None:
                self.composer = KeyboardComposer(self.page, self)
            self.composer.start()
            self.saved = "hook"
            editor_page = self.host.stack.currentWidget()
            if editor_page is not None and editor_page in (
                    getattr(self.host, "page_text_editor", None),
                    getattr(self.host, "page_google_translate", None)):
                editor_page.focus_editor()
            self.page.set_system_mode(True)
            self.active_changed.emit(True)
        except (OSError, RuntimeError) as exc:
            if self.saved is None:
                self._close_server()
            self.active_changed.emit(self.saved is not None)
            QMessageBox.warning(self.host, "急速输入法", str(exc))
        finally:
            self.busy = False

    def _accept(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.setReadBufferSize(256)
            socket.disconnected.connect(socket.deleteLater)
            socket.readyRead.connect(lambda s=socket: self._reply(s))
            timer = QTimer(socket)
            timer.setSingleShot(True)
            timer.timeout.connect(socket.abort)
            timer.start(1500)
            if socket.bytesAvailable():
                self._reply(socket)

    def _watch_foreground(self, on):
        user = ctypes.windll.user32
        if on and not self.foreground_hook:
            user.SetWinEventHook.restype = wintypes.HANDLE
            user.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                             WinEventProc, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
            # EVENT_SYSTEM_FOREGROUND, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            self.foreground_hook = user.SetWinEventHook(3, 3, None, self.foreground_proc, 0, 0, 2)
        elif not on and self.foreground_hook:
            user.UnhookWinEvent.argtypes = [wintypes.HANDLE]
            user.UnhookWinEvent(self.foreground_hook)
            self.foreground_hook = None

    def _foreground_changed(self, hook, event, hwnd, obj, child, thread, stamp):
        if hwnd and self.saved is not None:
            QTimer.singleShot(60, lambda h=int(hwnd): self._switch_window(h))

    def _switch_window(self, hwnd):
        if self.saved is None or not hwnd or not self.dll:
            return
        user = ctypes.windll.user32
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return
        targets = [int(hwnd)]
        # 记事本等程序的输入框在另一个线程里，按 GetGUIThreadInfo 找到真正有焦点的窗口一起切。
        info = GUIThreadInfo(cbSize=ctypes.sizeof(GUIThreadInfo))
        thread = user.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
        if user.GetGUIThreadInfo(thread, ctypes.byref(info)):
            for extra in (info.hwndFocus, info.hwndActive):
                if extra and user.GetWindowThreadProcessId(wintypes.HWND(extra), None) != thread:
                    targets.append(int(extra))
                    break
        for target in targets:
            try:
                if self.dll.SwitchWindowThread(target, 1) == 0:
                    self.thread_windows.add(target)
            except OSError:
                pass

    def _restore_windows(self):
        user = ctypes.windll.user32
        for hwnd in self.thread_windows:
            if user.IsWindow(wintypes.HWND(hwnd)):
                try:
                    self.dll.SwitchWindowThread(hwnd, 0)
                except OSError:
                    pass
        self.thread_windows.clear()

    def _finish_restore(self, disable):
        if self.saved is not None or not self.dll:
            return  # 期间又被重新开启，钩子还要继续用。
        try:
            self.dll.ReleaseThreadHooks()
            if disable:
                # 开启时系统把它加进了输入法切换列表，关闭后撤销，避免多出一项。
                self.dll.DisableQuickProfile()
        except OSError:
            pass

    def _confirm_profile(self, saved, hint_target, attempt=0):
        if self.saved is not saved:
            return
        if self.dll.QuickProfileActive() == 0:
            self.page.set_system_mode(True)
            self.active_changed.emit(True)
            if hint_target:
                self.activation_hint.show_at_caret(hint_target)
        elif attempt < 12:
            QTimer.singleShot(70, lambda: self._confirm_profile(saved, hint_target, attempt+1))
        else:
            message = "Windows 未激活急速输入法。"
            try:
                self._stop()
            except (OSError, RuntimeError) as exc:
                message += str(exc)
            QMessageBox.warning(self.host, "急速输入法", message)

    def _reply(self, socket):
        if not socket.canReadLine():
            if socket.bytesAvailable() > 220:
                socket.abort()
            return
        code = bytes(socket.readLine(222)).rstrip(b"\n")
        target = None
        if code.startswith(b"@"):
            route, _, code = code[1:].partition(b" ")
            hwnd, _, serial = route.partition(b".")
            if hwnd.isdigit() and serial.isdigit() and len(hwnd)<=20 and len(serial)<=10:
                target = (int(hwnd), int(serial))
        answer = "-"
        if target and self.saved is not None and code == b":take":
            if self.pending_choice and self.pending_choice[0] == target and self.page.external_target == target:
                answer = "+" + self.pending_choice[1]
                self.pending_choice = None
        elif target and code == b":off":
            if self.page and self.page.external_target == target:
                self._release_panel_window()
                self.page.leave_external()
            answer = "+"
        elif target and self.saved is not None and code.startswith(b":symbol/") and len(code)==9:
            key = chr(code[-1])
            self.page.show_external(target, "", [], symbol=(key, self.page.symbol_output(key), 0, 0))
            answer = "+"
        elif self.saved is not None and code in (b":english?", b":english-on", b":english-off", b":english-toggle"):
            switch = self.page.english_mode
            if code == b":english-toggle":
                switch.toggle()
            elif code != b":english?":
                switch.setChecked(code == b":english-on")
            answer = "+" if switch.isChecked() else "-"
        elif self.saved is not None and code.startswith(b":count/"):
            delta = code[7:]
            if len(delta) <= 5 and delta.lstrip(b"-").isdigit() and delta.count(b"-") <= 1:
                self.page.external_commit(int(delta))
                answer = "+"
        elif self.saved is not None and code == b":width":
            self.page.width_toggle.toggle()
            answer = "+"
        elif self.saved is not None and len(code) == 2 and code.startswith(b":") and chr(code[1]) in punctuation:
            answer = "+" + self.page.symbol_output(chr(code[1]))
        elif self.saved is not None and code.startswith(b":next/"):
            suffix = code[6:].decode("utf-8", errors="replace")
            if len(suffix) == 1:
                words = self.page.engine.predictions(suffix)[:90]
                answer = "+" + "\t".join(words)
                if target:
                    self.page.show_external(target, "", words, prediction=True)
        elif self.saved is not None and code == b":palette":
            from styles.style_all import tk
            answer = " ".join(tk(key).lstrip("#") for key in
                              ("panel", "panel_2", "text", "border", "sel_bg", "sel_text"))
        elif self.saved is not None and 0 < len(code) <= 64 and code.isalpha() and code.islower():
            self.page.input_activity()
            words = self.page.engine.candidates(code.decode("ascii"), "混输", True)
            words = [w for w in words[:90] if w and len(w)<=32 and not any(c.isspace() for c in w)]
            answer = "+" + "\t".join(words)
            if target:
                self.page.show_external(target, code.decode("ascii"), words)
        if target and self.page and self.page.external_target == target and not self.panel_window:
            hwnd = wintypes.HWND(int(self.host.winId()))
            api = ctypes.windll.user32
            style = api.GetWindowLongW(hwnd, -20)
            if not style & 0x08000000:  # WS_EX_NOACTIVATE
                api.SetWindowLongW(hwnd, -20, style | 0x08000000)
                self.panel_window = hwnd
        socket.write((answer+"\n").encode("utf-8"))
        socket.disconnectFromServer()

    def _choose_external(self, word):
        target = self.page.external_target
        if not target or not word:
            return
        hwnd, serial = target
        user = ctypes.windll.user32
        window = wintypes.HWND(hwnd)
        name = ctypes.create_unicode_buffer(80)
        user.GetClassNameW(window, name, len(name))
        if name.value != "DesktopAssistant.Candidates.14":
            self.page.leave_external()
            return
        self.pending_choice = (target, word)
        if not user.PostMessageW(window, 0x8000+391, serial, 0):
            self.pending_choice = None
            self.page.leave_external()

    def _release_panel_window(self):
        if self.panel_window:
            api = ctypes.windll.user32
            style = api.GetWindowLongW(self.panel_window, -20)
            api.SetWindowLongW(self.panel_window, -20, style & ~0x08000000)
            self.panel_window = None

    def eventFilter(self, watched, event):
        if self.panel_window and event.type() == QEvent.MouseButtonPress:
            panel = self.page.candidate_panel
            if hasattr(watched, "window") and watched.window() is self.host and not (
                    watched is panel or panel.isAncestorOf(watched)):
                self._release_panel_window()
                self.page.leave_external()
                self.host.activateWindow()
        return False

    def _close_server(self):
        self._release_panel_window()
        self.pending_choice = None
        if self.page:
            self.page.leave_external()
        self.server.close()
        if self.endpoint:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SETTINGS, 0,
                                    winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
                    if winreg.QueryValueEx(key, "Endpoint")[0] == self.endpoint:
                        winreg.DeleteValue(key, "Endpoint")
            except FileNotFoundError:
                pass
            self.endpoint = ""

    def _stop(self, wait=False):
        self.activation_hint.cancel()
        if self.saved is not None:
            if self.composer:
                self.composer.stop()
            self.saved = None
            self.page.set_system_mode(False)
            self.active_changed.emit(False)
        self._close_server()

    def release(self):
        """卸掉全局钩子和热键。关窗时调用；aboutToQuit 会再调一次，第二次不再碰界面。"""
        composer = getattr(self, "composer", None)
        if composer is not None:
            try:
                composer.stop()
            except Exception:
                pass
        try:
            self.tray.hide()
        except Exception:
            pass
        if self.bound:
            try:
                win_unregister_hotkey(HOTKEY_ID)
            except Exception:
                pass
            self.bound = False
        try:
            self._stop(wait=True)
        except Exception:
            try:
                self._close_server()
            except Exception:
                pass
