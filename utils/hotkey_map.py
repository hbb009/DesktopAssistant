"""Shared key vocabulary. All native registrations run on the Qt UI thread."""

import ctypes
from ctypes import wintypes
from PyQt5.QtCore import QAbstractNativeEventFilter, QCoreApplication, QTimer

# id -> (category, caption, default, owning page)
ACTIONS = {
    "text": ("速存与记录", "速存文本", "F4", "fast"),
    "record": ("速存与记录", "记录 / 中止批处理", "F6", "fast"),
    "silent": ("速存与记录", "静默复制", "F7", ""),
    "seq": ("文件管理", "顺序新建文件夹", "F8", "fast"),
    "folder": ("文件管理", "直接新建文件夹", "F9", "fast"),
    "shot": ("图像与录屏", "区域截图", "Alt+A", "shot"),
    "start": ("图像与录屏", "选区 / 开始录屏", "Alt+2", "region_rec"),
    "stop": ("图像与录屏", "停止并保存录屏", "Alt+3", "region_rec"),
    "paste1": ("粘贴助手", "选中加入复制", "Ctrl+Alt+1", "paste"),
    "paste2": ("粘贴助手", "从复制减去选中", "Ctrl+Alt+2", "paste"),
    "paste3": ("粘贴助手", "复制与选中互换", "Ctrl+Alt+3", "paste"),
    "quick": ("输入法", "切换急速输入法", "Alt+·", "quick_input"),
}
MOD = {"Ctrl": 2, "Alt": 1, "Shift": 4, "Win": 8}
VK = {
    **{f"F{i}": 111 + i for i in range(1, 13)},
    **{c: ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"},
    **{f"Num{i}": 96 + i for i in range(10)},
    "·": 192,
    "-": 189,
    "=": 187,
    "[": 219,
    "]": 221,
    "\\": 220,
    ";": 186,
    "'": 222,
    ",": 188,
    ".": 190,
    "/": 191,
    "Space": 32,
    "Enter": 13,
    "Tab": 9,
    "Back": 8,
    "Caps": 20,
}
KEYS = {v: k for k, v in VK.items()}
DEFAULT = {k: v[2] for k, v in ACTIONS.items()}
current = DEFAULT.copy()


def compose(bits, vk):
    k = KEYS.get(vk)
    if not k or not bits & 15 and not (112 <= vk <= 123):
        raise ValueError("单键请选择 F1–F12，字母或数字需搭配修饰键")
    if bits & 15 == 4 and not (112 <= vk <= 123 or 65 <= vk <= 90):
        raise ValueError("请另加 Ctrl 或 Alt，避免影响大写字母和符号输入")
    key = "+".join([m for m, b in MOD.items() if bits & b] + [k])
    if key in (
        "Alt+F4",
        "Alt+1",
        "Ctrl+C",
        "Ctrl+V",
        "Ctrl+X",
        "Alt+Tab",
        "Ctrl+Tab",
        "Ctrl+Esc",
        "Alt+Space",
        "Win+L",
    ):
        raise ValueError(key + " 已保留给系统、剪贴板或速存图片扩展")
    return key


def decode(key):
    if not key:
        return 0, 0
    parts = key.split("+")
    bits = 0
    for part in parts[:-1]:
        bits |= MOD[part]
    vk = VK[parts[-1]]
    if compose(bits, vk) != key:
        raise ValueError("无效快捷键")
    return vk, bits | 0x4000


def ordered(parts):
    """Canonical physical key order, independent of insertion order."""

    def rank(token):
        if token in MOD:
            return list(MOD).index(token)
        if token.isdigit() or token.startswith("Num"):
            return 6
        if len(token) == 1 and token.isalpha():
            return 5
        return 4

    return "+".join(sorted(dict.fromkeys(parts), key=rank))


def multi(key):
    return bool(key and sum(t not in MOD for t in key.split("+")) > 1)


def validate(key):
    if not key:
        return
    parts = key.split("+")
    if len(parts) > 3:
        raise ValueError("每组最多三个键")
    if ordered(parts) != key:
        raise ValueError("按键重复或顺序错误")
    if all(t in MOD for t in parts):
        raise ValueError("请补充主键")
    if not multi(key):
        decode(key)
        return
    normal = [t for t in parts if t not in MOD]
    if not any(t in MOD or t in VK and 112 <= VK[t] <= 123 for t in parts):
        raise ValueError("请加功能键或修饰键")
    if any(t not in VK for t in normal):
        raise ValueError("不支持的按键")
    groups = [
        (
            "number"
            if t.isdigit() or t.startswith("Num")
            else "letter"
            if len(t) == 1 and t.isalpha()
            else "function"
        )
        for t in normal
    ]
    if len(set(groups)) != len(groups):
        raise ValueError("同类主键只能选一个")
    bits = sum(MOD[t] for t in parts if t in MOD)
    if bits:
        for token in normal:
            compose(bits, VK[token])


def slots(action):
    return action, action + "#2", action + "#3"


def owner(slot):
    return slot[:-2] if slot.endswith(("#2", "#3")) else slot


def sync_extra(widget):
    manager = getattr(widget.window(), "hotkey_manager", None)
    if manager:
        manager.native.sync()


chords = {}


def load(prefs):
    chords.clear()
    saved = (prefs.get("ui") or {}).get("hotkey_chords", {})
    for slot, key in saved.items() if isinstance(saved, dict) else ():
        if owner(slot) not in DEFAULT and not slot.startswith("rule:"):
            continue
        if not isinstance(key, str) or not multi(key):
            continue
        try:
            validate(key)
        except (KeyError, ValueError):
            continue
        chords[slot] = key
    data = (prefs.get("ui") or {}).get("hotkeys")
    shot = prefs.get("screenshot") or {}
    current.clear()
    current.update(DEFAULT)
    if not isinstance(data, dict):
        data = {"shot": str(shot.get("hotkey_mod") or "Alt") + "+" + str(shot.get("hotkey_key") or "A")}
    for k, key in data.items():
        if (owner(k) in DEFAULT or (k.startswith("rule:") and owner(k) != k)) and isinstance(key, str):
            try:
                decode(key)
            except (KeyError, ValueError):
                continue
            current[k] = key


def shortcut(action):
    return next(
        (chords.get(k) or current.get(k) for k in slots(action) if current.get(k) or chords.get(k)), ""
    )


def label(action):
    return shortcut(action) or "未绑定"


def register(fn, hid, action):
    key = current.get(action)
    if not key:
        return False, 0
    return fn(hid, *decode(key))


class NativeActions(QAbstractNativeEventFilter):
    """Native shortcuts for screen tools and the two additional bindings per action."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.ids = {}
        self.failed = set()
        self.pressed = set()
        self.poll = QTimer(host)
        self.poll.setInterval(16)
        self.poll.timeout.connect(self.check_chords)
        app = QCoreApplication.instance()
        app.installNativeEventFilter(self)
        app.aboutToQuit.connect(self.release)

    def release(self):
        self.poll.stop()
        self.pressed.clear()
        for hid in self.ids:
            ctypes.windll.user32.UnregisterHotKey(None, hid)
        self.ids.clear()
        self.failed.clear()

    def bind(self):
        self.release()
        self.sync()

    def enabled(self, action):
        h = self.host
        if action.startswith("rule:"):
            page = getattr(h, "page_custom_keys", None)
            return bool(
                page
                and page._enabled
                and any(r["id"] == action[5:] and r["enabled"] for r in page._rules)
            )
        page = ACTIONS[action][3]
        if page and not h._page_enabled(page):
            return False
        if action == "shot":
            return bool(getattr(h, "page_shot", None) and h.page_shot.checkbox_enable.isChecked())
        if action.startswith("paste"):
            return bool(getattr(h, "page_paste", None) and h.page_paste._assist_watch)
        if action == "silent":
            return h.is_silent_copy_enabled()
        return True

    def sync(self):
        if chords and not self.poll.isActive():
            self.poll.start()
        if not chords:
            self.poll.stop()
        wanted = {
            s: k
            for s, k in current.items()
            if k and (s in ("start", "stop") or s != owner(s)) and self.enabled(owner(s))
        }
        for hid, slot in list(self.ids.items()):
            if slot not in wanted:
                ctypes.windll.user32.UnregisterHotKey(None, hid)
                del self.ids[hid]
        self.failed.clear()
        free = (i for i in range(0x5300, 0x5800) if i not in self.ids)
        for slot, key in wanted.items():
            if slot in self.ids.values():
                continue
            vk, mods = decode(key)
            hid = next(free, None)
            if hid and ctypes.windll.user32.RegisterHotKey(None, hid, mods, vk):
                self.ids[hid] = slot
            else:
                self.failed.add(slot)

    def check_chords(self):
        # Only sample explicitly bound keys. Never block the foreground application.
        down = lambda vk: bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
        mods = {
            m for m, v in (("Ctrl", 17), ("Alt", 18), ("Shift", 16), ("Win", 91), ("Win", 92)) if down(v)
        }
        held = set()
        for slot, key in chords.items():
            parts = key.split("+")
            if mods != {t for t in parts if t in MOD}:
                continue
            if not all(down(VK[t]) for t in parts if t not in MOD):
                continue
            held.add(slot)
            if slot not in self.pressed:
                self.fire(slot)
        self.pressed = held

    def nativeEventFilter(self, kind, message):
        if kind in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            action = self.ids.get(msg.wParam) if msg.message == 0x312 else None
            if action:
                QTimer.singleShot(0, lambda: self.fire(action))
                return True, 0
        return False, 0

    def fire(self, slot):
        action = owner(slot)
        h = self.host
        if (
            QCoreApplication.instance().activeModalWidget()
            or (slot not in self.ids.values() and slot not in chords)
            or not self.enabled(action)
        ):
            return
        if action in ("start", "stop"):
            page = h._ensure_page("region_rec")
            if page:
                (page._on_hotkey_start if action == "start" else page._on_hotkey_stop)()
        elif action == "silent":
            h._f7_hotkey.fired.emit()
        elif action == "quick":
            h._quick_system.shortcut.emit()
        elif action == "shot":
            h.page_shot._sig.trigger.emit()
        elif action.startswith("paste"):
            h.page_paste._on_clip_hotkey(int(action[-1]))
        elif action.startswith("rule:"):
            h.page_custom_keys._fire(action[5:])
        else:
            page = h._ensure_page("fast")
            if page:
                {
                    "text": page.manual_fast_save,
                    "record": page._toggle_record_mode,
                    "seq": page.mkdir_fast_create,
                    "folder": page.mkdir_direct_create,
                }[action]()
