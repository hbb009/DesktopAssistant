"""Transaction boundary for the built-in shortcuts and user-defined rules."""

import ctypes
import logging
from utils import hotkey_map as keys

log = logging.getLogger(__name__)


class HotkeyManager:
    def __init__(self, host):
        self.host = host
        self.native = keys.NativeActions(host)

    def load(self, prefs):
        self.release()
        keys.load(prefs)
        # Older installations can have a custom F7 rule in place of silent copy.
        custom = prefs.get("custom_keys") or {}
        if custom.get("enabled", True):
            for rule in custom.get("rules", []):
                if not isinstance(rule, dict) or not rule.get("enabled", True):
                    continue
                if rule.get("vk") == 118 and not rule.get("mods") and keys.current["silent"] == "F7":
                    keys.current["silent"] = ""
        self.host._silent_copy_on = False
        if self.host._quick_system:
            self.host._quick_system.bind()
        self.native.bind()
        self.refresh_input()
        self.host.page_overview.hotkeys.invalidate()

    def release(self):
        h = self.host
        self.native.release()
        if h._quick_system:
            h._quick_system.unbind_shortcut()
        h._f7_hotkey.unbind(keep_filter=True)
        if getattr(h, "page_fast", None):
            h.page_fast._unregister_txt_hotkey()
            h.page_fast._unregister_mkdir_hotkey()
            h.page_fast._unregister_recording_hotkey()
        if getattr(h, "page_shot", None):
            h.page_shot._unbind_hotkey()
        if getattr(h, "page_paste", None):
            h.page_paste._unbind_hotkeys(keep_filter=True)
        if getattr(h, "page_custom_keys", None):
            h.page_custom_keys._unregister_all()

    def rebind(self):
        self.release()
        self.host.rehang_hotkeys_soft()
        self.refresh_input()
        rr = getattr(self.host, "page_region_rec", None)
        if rr:
            rr.refresh_shortcuts()

    def refresh_input(self):
        if self.host._quick_system:
            self.host._quick_system.tray.setToolTip("DA · 急速输入法已开启 · " + keys.label("quick"))
        page = getattr(self.host, "page_quick_input", None)
        if page:
            page.refresh_shortcut_hint()

    def rules(self):
        return {
            "rule:" + r["id"]: r
            for r in getattr(getattr(self.host, "page_custom_keys", None), "_rules", [])
        }

    def snapshot(self):
        result = {
            slot: keys.current.get(slot, "")
            for name in [*keys.DEFAULT, *self.rules()]
            for slot in keys.slots(name)
        }
        for name, rule in self.rules().items():
            bits = sum(v for m, v in keys.MOD.items() if m.lower() in rule["mods"])
            try:
                result[name] = keys.compose(bits, rule["vk"]) if rule["vk"] else ""
            except ValueError:
                result[name] = ""
        for slot, key in keys.chords.items():
            if slot in result and not result[slot]:
                result[slot] = key
        return result

    def status(self):
        h = self.host
        status = {k: False for k in self.native.failed}
        fast = getattr(h, "page_fast", None)
        if fast:
            status.update(
                text=bool(fast._hotkey_registered_key),
                record=fast._recording_hotkey_registered,
                seq=fast._mkdir_hotkey_registered,
                folder=fast._mkdir_direct_registered,
            )
        status["silent"] = h._f7_hotkey.ok if h.is_silent_copy_enabled() else None
        if h._quick_system:
            status["quick"] = h._quick_system.bound
        shot = getattr(h, "page_shot", None)
        if shot:
            status["shot"] = shot._hotkey_registered if shot.checkbox_enable.isChecked() else None
        paste = getattr(h, "page_paste", None)
        if paste:
            for op in range(1, 4):
                status["paste" + str(op)] = (
                    (0x101F + op in paste._hotkey_bound_ids) if paste._assist_watch else None
                )
        for name, r in self.rules().items():
            page = h.page_custom_keys
            status[name] = r["id"] in page._hk_ok if page._enabled and r["enabled"] else None
        for a in [*keys.DEFAULT, *self.rules()]:
            for slot in keys.slots(a)[1:]:
                status[slot] = None if status.get(a, True) is None else slot in self.native.ids.values()
        for slot in keys.chords:
            status[slot] = True if self.native.enabled(keys.owner(slot)) else None
        return status

    def prepare(self):
        for name in ("fast", "shot", "region_rec", "paste", "custom_keys"):
            if self.host._page_enabled(name):
                self.host._ensure_page(name)

    def install(self, data, silent):
        h = self.host
        old_chords = keys.chords.copy()
        keys.chords.clear()
        keys.chords.update({a: k for a, k in data.items() if keys.multi(k)})
        h._user_prefs.setdefault("ui", {})["hotkey_chords"] = dict(keys.chords)
        data = {a: "" if a in keys.chords else k for a, k in data.items()}
        keys.current.clear()
        keys.current.update(
            {a: k for a, k in data.items() if not a.startswith("rule:") or keys.owner(a) != a}
        )
        h._user_prefs.setdefault("ui", {})["hotkeys"] = dict(keys.current)
        h.set_silent_copy_enabled(silent, persist=False)
        for name, rule in self.rules().items():
            vk, bits = keys.decode(data[name])
            if old_chords.get(name) == keys.chords.get(name) and rule["vk"] == vk and set(rule["mods"]) == {
                m.lower() for m, v in keys.MOD.items() if bits & v
            }:
                continue
            rule["vk"] = vk
            rule["mods"] = [m.lower() for m, v in keys.MOD.items() if bits & v]
            page = h.page_custom_keys
            page._retitle(rule)
            if rule is page._current():
                page._sync_shortcut(rule)
        self.rebind()

    def apply(self, data, silent):
        h = self.host
        old = self.snapshot()
        before = self.status()
        was_on = h.is_silent_copy_enabled()
        if data.keys() != old.keys():
            raise ValueError("功能列表已有变化，请重新打开热键设置")
        changed = {a for a in data if data[a] != old[a]}
        if silent != was_on:
            changed.update(keys.slots("silent"))
        used = set()
        for action, key in data.items():
            if not key:
                continue
            keys.validate(key)
            for prev in used:
                p, q = set(prev.split("+")), set(key.split("+"))
                if (
                    (keys.multi(key) or keys.multi(prev))
                    and (p & keys.MOD.keys()) == (q & keys.MOD.keys())
                    and (p < q or q < p)
                ):
                    raise ValueError(f"{prev} 和 {key} 会同时触发，请更换其中一组")
            if key in used:
                raise ValueError(key + " 已重复分配，请先解绑或交换")
            used.add(key)
        fast = getattr(h, "page_fast", None)
        rr = getattr(h, "page_region_rec", None)
        if (
            fast
            and (fast._recording or fast._record_btn_frozen)
            or rr
            and (rr._recorder.is_recording or rr._adjusting)
        ):
            raise ValueError("请先结束记录、批处理或录屏再修改热键")
        self.release()
        try:
            for a in sorted(changed):
                if not data[a] or keys.multi(data[a]):
                    continue
                vk, mods = keys.decode(data[a])
                if not ctypes.windll.user32.RegisterHotKey(None, 0x58FF, mods, vk):
                    raise ValueError(data[a] + " 已被其他程序占用或被系统保留")
                ctypes.windll.user32.UnregisterHotKey(None, 0x58FF)
            self.install(data, silent)
            for a, ok in self.status().items():
                if ok is False and data.get(a) and (a in changed or before.get(a) is True):
                    raise ValueError(data[a] + " 注册失败，请换一个快捷键")
            if not h._save_user_prefs():
                raise RuntimeError("保存热键设置失败")
        except Exception as error:
            log.warning("热键变更回退：%s", error)
            self.release()
            self.install(old, was_on)
            raise RuntimeError(str(error) + "，已恢复原设置") from error
