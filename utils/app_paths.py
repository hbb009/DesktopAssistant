# utils/app_paths.py
# ---------------------------------------------------------------------------
# 路径中枢：开发态 = 项目根；打包态(onedir) = exe 所在目录（可写）
# 包内只读资源（assets/skills）走 resource_root()（_MEIPASS / _internal）
# ---------------------------------------------------------------------------

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import time


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False)) or hasattr(sys, "_MEIPASS")


def pip_python() -> str:
    """供 pip / 修复 bat 使用的 Python 可执行文件。

    打包后 sys.executable 是本程序 exe，不能 -m pip；改用 PATH 上的 python/py。
    """
    if not is_frozen():
        return sys.executable or "python"
    try:
        import shutil
        for name in ("python", "python3", "py"):
            p = shutil.which(name)
            if p:
                return p
    except Exception:
        pass
    return "python"


def pip_cmd_prefix() -> list:
    """返回可直接拼进 subprocess 的 [python, \"-m\", \"pip\", ...]。"""
    py = pip_python()
    # Windows 商店/启动器：py -3 更稳；which 到的 py.exe 需加 -3
    base = os.path.basename(py).lower()
    if base in ("py.exe", "py") and is_frozen():
        return [py, "-3", "-m", "pip"]
    return [py, "-m", "pip"]


def app_root() -> str:
    """可写根目录：exe 旁（打包）或项目根（开发）。

    运行数据一律放在此目录下的 data/。
    """
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    # utils/ 的上一级 = 项目根
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_root() -> str:
    """只读资源根：打包为 _MEIPASS，开发为项目根。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    return app_root()


def resource_path(*paths: str) -> str:
    return os.path.join(resource_root(), *paths)


_MIGRATED = False
_MIGRATED_GA = False
_MIGRATED_VC = False
_MIGRATED_VE = False
_MIGRATED_FLAT = False
_MIGRATED_USERDATA = False
_LAYOUT_ENSURED_ROOTS: dict[str, dict[str, str]] = {}


def reset_data_layout_cache() -> None:
    """Clear cached layout paths (for tests or after changing app_root)."""
    _LAYOUT_ENSURED_ROOTS.clear()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _rmdir_if_empty(path: str) -> None:
    try:
        if os.path.isdir(path) and not os.listdir(path):
            os.rmdir(path)
    except Exception:
        pass


def _move_entry(src: str, dst: str) -> None:
    """把 src 挪到 dst。目标已存在则合并目录 / 跳过同名文件。"""
    if not os.path.exists(src):
        return
    if _norm(src) == _norm(dst):
        return
    if not os.path.exists(dst):
        try:
            os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
            os.rename(src, dst)
            return
        except Exception:
            try:
                import shutil
                shutil.move(src, dst)
                return
            except Exception:
                return
    if os.path.isdir(src) and os.path.isdir(dst):
        try:
            for name in os.listdir(src):
                _move_entry(os.path.join(src, name), os.path.join(dst, name))
        except Exception:
            return
        _rmdir_if_empty(src)
        return
    # 同名目标已存在时保留源文件，便于找回不同版本。


def _migrate_legacy_data_once() -> None:
    """把根目录旧数据目录收进 data/。只跑一次。

    旧布局：records/  gallery/  cards/  prompts/  guides/
    新布局：data/（图集去重与偏好同目录；记录卡等文件平铺，带 card_ 等前缀）
    """
    global _MIGRATED
    if _MIGRATED:
        return
    _MIGRATED = True

    root = app_root()
    dest = os.path.join(root, "data")
    try:
        os.makedirs(dest, exist_ok=True)
    except Exception:
        return

    old_gallery = os.path.join(root, "gallery")
    if os.path.isdir(old_gallery) and _norm(old_gallery) != _norm(dest):
        try:
            for name in os.listdir(old_gallery):
                _move_entry(os.path.join(old_gallery, name), os.path.join(dest, name))
        except Exception:
            pass
        _rmdir_if_empty(old_gallery)

    old_cards = os.path.join(root, "cards")
    new_cards = os.path.join(dest, "cards")
    if os.path.isdir(old_cards) and _norm(old_cards) != _norm(new_cards):
        try:
            os.makedirs(new_cards, exist_ok=True)
            for name in os.listdir(old_cards):
                _move_entry(os.path.join(old_cards, name), os.path.join(new_cards, name))
        except Exception:
            pass
        _rmdir_if_empty(old_cards)

    old_prompts = os.path.join(root, "prompts")
    new_prompts = os.path.join(dest, "prompts")
    if os.path.isdir(old_prompts) and _norm(old_prompts) != _norm(new_prompts):
        try:
            os.makedirs(new_prompts, exist_ok=True)
            for name in os.listdir(old_prompts):
                _move_entry(os.path.join(old_prompts, name), os.path.join(new_prompts, name))
        except Exception:
            pass
        _rmdir_if_empty(old_prompts)

    # 根目录 guides/：已进 assets/guides 的同名图丢掉旧副本；其余当作用户图
    old_guides = os.path.join(root, "guides")
    if os.path.isdir(old_guides):
        bundled = os.path.join(root, "assets", "guides")
        user_guides = os.path.join(dest, "guides")
        try:
            for name in os.listdir(old_guides):
                src = os.path.join(old_guides, name)
                if os.path.isfile(os.path.join(bundled, name)):
                    try:
                        if os.path.isfile(src):
                            os.remove(src)
                    except Exception:
                        pass
                    continue
                try:
                    os.makedirs(user_guides, exist_ok=True)
                except Exception:
                    pass
                _move_entry(src, os.path.join(user_guides, name))
        except Exception:
            pass
        _rmdir_if_empty(old_guides)


def _relocate_index_paths(index_path: str, old_base: str, new_base: str) -> None:
    """index.json 里的托管路径从旧基址改写为新基址。"""
    if not os.path.isfile(index_path):
        return
    try:
        with open(index_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    old_l = os.path.normcase(os.path.normpath(old_base))

    def _walk(o):
        if isinstance(o, str):
            try:
                p = os.path.normcase(os.path.normpath(o))
            except Exception:
                return o
            if p.startswith(old_l):
                rel = os.path.relpath(o, old_base)
                return os.path.normpath(os.path.join(new_base, rel))
            return o
        if isinstance(o, list):
            return [_walk(x) for x in o]
        if isinstance(o, dict):
            return {k: _walk(v) for k, v in o.items()}
        return o

    try:
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump(_walk(data), f, ensure_ascii=False)
    except Exception:
        pass


_GA_DIRNAME = "gameassist"
_GA_LEGACY_DIRNAMES = ("game_assist",)
_GB_DIRNAME = "gamebrain"


def _relocate_user_gameassist_paths(old_base: str, new_base: str) -> None:
    """user.txt 里游戏助手段的托管路径从旧基址改写到新基址。"""
    try:
        p = os.path.join(_userdata_root_dir(), "user.txt")
        if not os.path.isfile(p):
            return
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        changed = False
        for key in ("gameassist", "game_assist"):
            if not isinstance(data.get(key), dict):
                continue
            relocated = _walk_relocate_prefix(data[key], old_base, new_base)
            if relocated != data[key]:
                data[key] = relocated
                changed = True
        if not changed:
            return
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
    except Exception:
        pass


def _migrate_gameassist_once() -> None:
    """把旧 data/game_assist、根目录 game_assist/ 挪到 gameassist/。"""
    global _MIGRATED_GA
    if _MIGRATED_GA:
        return
    _MIGRATED_GA = True
    root = app_root()
    new = os.path.join(root, _GA_DIRNAME)
    olds = []
    for name in _GA_LEGACY_DIRNAMES:
        olds.append(os.path.join(root, "data", name))
        olds.append(os.path.join(root, name))
    for old in olds:
        if not os.path.isdir(old) or _norm(old) == _norm(new):
            continue
        _move_entry(old, new)
        _relocate_index_paths(os.path.join(new, "index.json"), old, new)
        _relocate_user_gameassist_paths(old, new)


def _log_root_dir() -> str:
    """log/ absolute path (no ensure; avoid migrate recursion). Runtime logs only."""
    return os.path.join(app_root(), "log")


def _data_root_dir() -> str:
    """Legacy alias: old data/ path for one-time migrate into log/userdata."""
    return os.path.join(app_root(), "data")


def _records_root_dir() -> str:
    """Legacy alias: old records/ path for one-time migrate into userdata. Do not create."""
    return os.path.join(app_root(), "records")


def _read_user_prefs_early() -> dict:
    """Read userdata/user.txt early without user_prefs import."""
    try:
        p = os.path.join(_userdata_root_dir(), "user.txt")
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# 公共保存根下的业务子目录（系统总览「公共保存」派生）。
# (prefs 段, 子键或 None, 默认文件夹名, 弹窗里的显示名)
# 实际文件夹名可被 save_subdir_names 覆盖。
PUBLIC_SAVE_SUBDIRS = (
    ("fast_save", None, "WebImageSaver", "速存图文"),
    ("screenshot", None, "ScreenshotImageSaver", "截图工具"),
    ("region_record", None, "RegionRecord", "区域录屏"),
    ("image_proc", None, "ImageProc", "图片处理"),
    ("voice_clone", None, "VoiceClone", "语音克隆"),
    ("video", "douyin", "douyin", "抖音"),
    ("video", "bilibili", "bilibili", "B站"),
    ("video", "youtube", "YouTube", "YouTube"),
    ("video", "other", "Video", "其它视频"),
    ("audio", "qishui", "Audio", "音频下载"),
    ("gallery", None, "e-hentai.org", "e-hentai"),
    ("gallery", "hitomi", "hitomi.la", "hitomi"),
    ("gallery", "nhentai", "nhentai.net", "nhentai"),
    ("gallery_pixiv", None, "pixiv", "Pixiv"),
)

_SUBDIR_BAD_CHARS = '<>:"/\\|?*'

# Windows 下 Users 里这些名字不是「某个登录用户的主目录」
_SKIP_PROFILE_NAMES = frozenset({
    "public", "default", "default user", "all users",
    "defaultuser0", "wdagutilityaccount",
})


def current_save_host() -> dict:
    """本机 + 当前用户，用来判断 user.txt 里的公共保存路径是不是上一台电脑留下的。"""
    home = (os.environ.get("USERPROFILE") or os.path.expanduser("~") or "")
    home = home.replace("\\", "/").rstrip("/")
    user = (os.environ.get("USERNAME") or os.path.basename(home) or "").strip()
    computer = (
        os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or ""
    ).strip()
    return {"computer": computer, "user": user, "home": home}


def _path_key(path: str) -> str:
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(os.path.expanduser(path))))
    except Exception:
        return (path or "").replace("\\", "/").lower()


def _is_under_dir(path: str, parent: str) -> bool:
    if not path or not parent:
        return False
    try:
        p = _path_key(path)
        par = _path_key(parent)
    except Exception:
        return False
    return p == par or p.startswith(par + os.sep)


def _current_profile_names() -> set:
    names = set()
    user = (os.environ.get("USERNAME") or "").strip()
    if user:
        names.add(user.lower())
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~") or ""
    base = os.path.basename(str(home).rstrip("\\/"))
    if base:
        names.add(base.lower())
        if "." in base:
            names.add(base.split(".")[0].lower())
    return names


def _windows_users_owner(path: str) -> str:
    """若路径在 <盘符>\\Users\\<name>\\... 下，返回 name，否则空串。"""
    try:
        abs_p = os.path.abspath(os.path.expanduser(path))
    except Exception:
        return ""
    parts = abs_p.replace("/", "\\").split("\\")
    for i, part in enumerate(parts):
        if part.lower() == "users" and i + 1 < len(parts):
            return parts[i + 1]
    return ""


def is_other_user_profile_path(path: str) -> bool:
    """路径落在「别的 Windows 用户」主目录下（换电脑最常见的旧路径形态）。

    不把 Public / Default 算作他人；也不创建目录来做判断。
    """
    p = (path or "").strip()
    if not p:
        return False
    if os.name != "nt":
        home = os.path.expanduser("~")
        try:
            parent = os.path.dirname(os.path.abspath(home))
            if os.path.basename(parent).lower() not in ("home", "users"):
                return False
            rest = os.path.relpath(os.path.abspath(os.path.expanduser(p)), parent)
            owner = rest.split(os.sep)[0] if rest and not rest.startswith("..") else ""
        except Exception:
            return False
        if not owner or owner.lower() in _SKIP_PROFILE_NAMES:
            return False
        return owner.lower() not in _current_profile_names()
    owner = _windows_users_owner(p)
    if not owner or owner.lower() in _SKIP_PROFILE_NAMES:
        return False
    return owner.lower() not in _current_profile_names()


def is_usable_public_save_dir(path: str) -> bool:
    """本机已经存在、且不属于其他用户主目录的公共保存根。不创建目录。"""
    p = (path or "").strip()
    if not p:
        return False
    try:
        if not os.path.isdir(os.path.expanduser(p)):
            return False
    except Exception:
        return False
    if is_other_user_profile_path(p):
        return False
    return True


def _pref_save_path(prefs: dict, section: str, sub_key: str = None) -> str:
    sec = prefs.get(section)
    if not isinstance(sec, dict):
        return ""
    if sub_key:
        sub = sec.get(sub_key)
        if not isinstance(sub, dict):
            return ""
        return (sub.get("save_path") or "").strip()
    return (sec.get("save_path") or "").strip()


def _set_pref_save_path(prefs: dict, section: str, sub_key: str, path: str) -> None:
    sec = prefs.get(section)
    if not isinstance(sec, dict):
        sec = {}
        prefs[section] = sec
    if sub_key:
        sub = sec.get(sub_key)
        if not isinstance(sub, dict):
            sub = {}
            sec[sub_key] = sub
        sub["save_path"] = path
    else:
        sec["save_path"] = path


def subdir_storage_key(section: str, sub_key: str = None) -> str:
    """save_subdir_names 里的键。"""
    return f"{section}.{sub_key}" if sub_key else str(section)


def clean_subdir_name(raw: str) -> str:
    """合法的单层文件夹名。空串表示不合格。"""
    s = (raw or "").strip()
    if not s or s in (".", ".."):
        return ""
    if any(c in s for c in _SUBDIR_BAD_CHARS) or any(ord(c) < 32 for c in s):
        return ""
    if s.endswith(".") or s.endswith(" "):
        return ""
    return s


_SAVE_GROUPS = {
    "fast_save": "Image", "screenshot": "Image", "image_proc": "Image",
    "region_record": "Video", "video": "Video",
    "audio": "Audio", "voice_clone": "Audio",
    "gallery": "Gallery", "gallery_pixiv": "Gallery",
}


def save_group_name(prefs, group):
    names = prefs.get("save_group_names")
    name = clean_subdir_name(names.get(group)) if isinstance(names, dict) else ""
    return name or group


def public_save_path(prefs, section, sub_key=None, *, base=None):
    """按公共保存方式派生路径，直接保存时保留盘符根目录的斜杠。"""
    if base is None:
        base = public_save_base(prefs)
    if not base:
        return ""
    default = next(d for sec, sk, d, _ in PUBLIC_SAVE_SUBDIRS
                   if (sec, sk) == (section, sub_key))
    name = resolved_subdir_name(prefs, section, sub_key, default)
    return (os.path.join(base, name) if name else base).replace(chr(92), "/")


def resolved_subdir_name(prefs: dict, section: str, sub_key: str, default: str) -> str:
    """分类和旧版按功能保存各自记住目录名。"""
    mode = prefs.get("save_folder_mode") if isinstance(prefs, dict) else None
    if mode == "flat":
        return ""
    if mode == "grouped":
        return save_group_name(prefs, _SAVE_GROUPS[section])
    names = prefs.get("save_subdir_names") if isinstance(prefs, dict) else None
    if isinstance(names, dict):
        custom = clean_subdir_name(names.get(subdir_storage_key(section, sub_key)))
        if custom:
            return custom
    return default


def guess_public_save_base(prefs: dict) -> str:
    """从各业务 save_path 反推公共根（…/ScreenshotImageSaver 去掉尾巴）。不创建目录。"""
    if not isinstance(prefs, dict):
        return ""
    if prefs.get("save_folder_mode") == "flat":
        return (prefs.get("save_path_base") or "").strip()
    for row in PUBLIC_SAVE_SUBDIRS:
        section, sub_key, default = row[0], row[1], row[2]
        p = _pref_save_path(prefs, section, sub_key).replace("\\", "/")
        name = resolved_subdir_name(prefs, section, sub_key, default)
        tails = []
        for tail_name in (name, default, "Qishui" if section == "audio" else ""):
            if tail_name and tail_name not in tails:
                tails.append(tail_name)
        for tail_name in tails:
            tail = "/" + tail_name
            if p.endswith(tail):
                return p[: -len(tail)]
    return (prefs.get("save_path_base") or "").strip()


def _host_home_conflict(prefs: dict, base: str) -> bool:
    """user.txt 记录的旧主目录与当前用户不同，且公共根还挂在旧主目录下。"""
    host = prefs.get("save_path_host") if isinstance(prefs, dict) else None
    if not isinstance(host, dict):
        return False
    old_home = (host.get("home") or "").strip()
    cur_home = (current_save_host().get("home") or "").strip()
    if not old_home or not cur_home:
        return False
    if _path_key(old_home) == _path_key(cur_home):
        return False
    return _is_under_dir(base, old_home)


def apply_public_save_base(prefs: dict, base: str, *, mkdir: bool = False) -> dict:
    """把公共根和各业务子目录写入 prefs，并记下本机身份。

    mkdir=False：只改配置，不在磁盘上建目录（换电脑时必须如此，避免造出旧路径）。
    mkdir=True：用户在本机选定目录后，才派生子文件夹。
    """
    if not isinstance(prefs, dict):
        return prefs
    base = (base or "").strip().replace("\\", "/")
    prefs["save_path_base"] = base
    prefs["save_path_host"] = current_save_host()
    paths = set()
    for section, sub_key, _, _ in PUBLIC_SAVE_SUBDIRS:
        path = public_save_path(prefs, section, sub_key, base=base)
        _set_pref_save_path(prefs, section, sub_key, path)
        paths.add(path)
    if mkdir and base:
        for path in paths:
            os.makedirs(path, exist_ok=True)
    return prefs


def this_machine_downloads_dir() -> str:
    """当前用户的下载目录；不存在时仍返回候选路径，不创建。"""
    try:
        d = (user_downloads_dir() or "").strip()
        if d:
            return d
    except Exception:
        pass
    return os.path.expanduser("~/Downloads")


def needs_public_save_setup(prefs: dict) -> bool:
    """旧版会自动填入系统下载目录，不能把该路径当作用户已确认。"""
    confirmed = prefs.get("save_setup_host")
    if confirmed:
        return confirmed != current_save_host()
    base = (prefs.get("save_path_base") or "").strip()
    if prefs.get("save_subdir_names") or (base and _path_key(base) != _path_key(this_machine_downloads_dir())):
        return False
    return True


def public_save_is_stale(prefs: dict) -> bool:
    """配置里的公共保存根来自另一台电脑 / 另一个用户，或目录根本不存在。"""
    if not isinstance(prefs, dict):
        return False
    base = (prefs.get("save_path_base") or "").strip()
    if not base:
        base = guess_public_save_base(prefs)
    if base:
        if not is_usable_public_save_dir(base):
            return True
        if _host_home_conflict(prefs, base):
            return True
        return False
    for row in PUBLIC_SAVE_SUBDIRS:
        section, sub_key = row[0], row[1]
        p = _pref_save_path(prefs, section, sub_key)
        if p and not is_usable_public_save_dir(p):
            return True
    return False


def rebase_public_save_prefs(prefs: dict) -> bool:
    """换电脑后：丢掉不可用的旧公共保存路径，改成本机「下载」目录。

    不创建旧路径。返回是否改写了 prefs。
    """
    if not isinstance(prefs, dict):
        return False
    if not public_save_is_stale(prefs):
        host = prefs.get("save_path_host")
        if not (isinstance(host, dict) and (host.get("home") or host.get("computer"))):
            prefs["save_path_host"] = current_save_host()
        return False
    old = (prefs.get("save_path_base") or "").strip() or guess_public_save_base(prefs)
    new_base = this_machine_downloads_dir().replace("\\", "/")
    apply_public_save_base(prefs, new_base, mkdir=False)
    try:
        from utils.logger import get_logger
        get_logger(__name__).info(
            "公共保存目录已改用本机下载目录 old=%s new=%s", old, new_base
        )
    except Exception:
        pass
    return True


def migrate_video_other_subdir(prefs: dict) -> bool:
    """旧版即梦 / LibTV 各自建目录；统一并入公共根下 Video，删掉旧子键。

    其它视频（即梦 / LibTV / XVideos）现共用 video.other.save_path，
    由公共保存根派生 …/Video。返回是否改写了 prefs。
    """
    if not isinstance(prefs, dict):
        return False
    base = (prefs.get("save_path_base") or "").strip()
    if not base:
        base = guess_public_save_base(prefs)
    if not base:
        return False
    sec = prefs.get("video")
    if not isinstance(sec, dict):
        sec = {}
        prefs["video"] = sec
    changed = False
    target = public_save_path(prefs, "video", "other", base=base)
    sub = sec.get("other")
    if not isinstance(sub, dict):
        sub = {}
        sec["other"] = sub
    if (sub.get("save_path") or "").replace("\\", "/") != target:
        sub["save_path"] = target
        changed = True
    for key in ("jimeng", "liblib"):
        if key in sec:
            del sec[key]
            changed = True
    return changed


def _public_base_dir(prefs: dict = None) -> str:
    """用户配置的「公共保存目录」根。

    只认本机已经存在、且不属于其他用户主目录的路径；
    绝不 os.makedirs 去「补造」旧电脑上的目录。
    解析顺序：save_path_base → 各业务路径反推 → 系统「下载」→ ~/Downloads。
    """
    if prefs is None:
        prefs = _read_user_prefs_early()
    base = (prefs.get("save_path_base") or "").strip()
    if is_usable_public_save_dir(base) and not _host_home_conflict(prefs, base):
        return base
    guessed = guess_public_save_base(prefs)
    if (
        guessed
        and guessed != base
        and is_usable_public_save_dir(guessed)
        and not _host_home_conflict(prefs, guessed)
    ):
        return guessed
    return this_machine_downloads_dir()


def public_save_base(prefs: dict = None) -> str:
    """对外：解析当前机可用的公共保存根（不创建外机目录）。"""
    return _public_base_dir(prefs)


def gallery_eh_public_save_path(prefs: dict = None) -> str:
    """公共保存根下的 e-hentai 目录。尊重 save_subdir_names 里改过的文件夹名。"""
    if prefs is None:
        prefs = _read_user_prefs_early()
    if not isinstance(prefs, dict):
        prefs = {}
    return public_save_path(prefs, "gallery")


def sync_gallery_eh_save_path(prefs: dict) -> bool:
    """把 gallery.save_path 改到公共根下的 e-hentai.org。

    别的盘上的旧目录即使还在，也不再当作 e-hentai 的保存位置。
    不改 hitomi / pixiv。
    """
    if not isinstance(prefs, dict):
        return False
    target = gallery_eh_public_save_path(prefs)
    if not target:
        return False
    sec = prefs.get("gallery")
    if not isinstance(sec, dict):
        sec = {}
        prefs["gallery"] = sec
    cur = (sec.get("save_path") or "").strip().replace("\\", "/")
    if cur and _path_key(cur) == _path_key(target):
        if sec.get("save_path") != target:
            sec["save_path"] = target
            return True
        return False
    sec["save_path"] = target
    try:
        from utils.logger import get_logger
        get_logger(__name__).info(
            "e-hentai 保存目录改用公共目录 old=%s new=%s", cur, target
        )
    except Exception:
        pass
    return True


def _walk_relocate_prefix(obj, old_base: str, new_base: str):
    """把 obj 里以 old_base 开头的路径串改写为 new_base 下对应相对路径。"""
    old_l = os.path.normcase(os.path.normpath(old_base))
    if isinstance(obj, str):
        try:
            if os.path.normcase(os.path.normpath(obj)).startswith(old_l + os.sep):
                rel = os.path.relpath(obj, old_base)
                return os.path.normpath(os.path.join(new_base, rel))
        except Exception:
            pass
        return obj
    if isinstance(obj, list):
        return [_walk_relocate_prefix(x, old_base, new_base) for x in obj]
    if isinstance(obj, dict):
        return {
            k: _walk_relocate_prefix(v, old_base, new_base)
            for k, v in obj.items()
        }
    return obj


# 语音克隆迁到公共目录时只搬用户音频；history.jsonl 属程序记录（随后平铺到 data/ 根）。
_VC_AUDIO_EXTS = {
    ".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac", ".wma", ".opus", ".webm",
}


def _migrate_voice_clone_once() -> None:
    """把 data/voice_clone 里的用户音频迁到公共保存根 \\VoiceClone（v9.17+）。

    只搬音频文件；history.jsonl 等程序记录留在 data/voice_clone，
    由 _flatten_data_subdirs_once 随后上提到 data/ 根。
    同时把 user.txt 的 voice_clone 段里指向旧目录的路径改写为新目录。
    新装用户或已在目标目录时直接跳过。
    """
    global _MIGRATED_VC
    if _MIGRATED_VC:
        return
    _MIGRATED_VC = True
    old = os.path.join(_data_root_dir(), "voice_clone")
    if not os.path.isdir(old):
        return
    new = voice_clone_dir()
    if _norm(new) == _norm(old):
        return
    moved_any = False
    try:
        os.makedirs(new, exist_ok=True)
        for name in os.listdir(old):
            if os.path.splitext(name)[1].lower() not in _VC_AUDIO_EXTS:
                continue
            _move_entry(os.path.join(old, name), os.path.join(new, name))
            moved_any = True
    except Exception:
        return
    if not moved_any:
        return

    # user.txt 的 voice_clone 段改写路径
    try:
        p = os.path.join(_userdata_root_dir(), "user.txt")
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("voice_clone"), dict):
                vc = _walk_relocate_prefix(data["voice_clone"], old, new)
                if vc != data["voice_clone"]:
                    data["voice_clone"] = vc
                    tmp = p + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, p)
    except Exception:
        pass


def _relocate_subdir_files(sub: str, prefixer) -> None:
    """把 data/<sub> 下的文件上提到 data/ 根并按 prefixer 改名，再删空目录。"""
    d = _data_root_dir()
    sd = os.path.join(d, sub)
    if not os.path.isdir(sd):
        return
    try:
        for name in os.listdir(sd):
            src = os.path.join(sd, name)
            if os.path.isdir(src):
                continue
            new_name = prefixer(name)
            if not new_name:
                continue
            _move_entry(src, os.path.join(d, new_name))
    except Exception:
        pass
    _rmdir_if_empty(sd)


def _prompts_flat_name(name: str) -> str:
    """prompts 子目录文件 → records/data 根固定文件名。"""
    base = os.path.basename(name or "")
    low = base.lower()
    if low == "editor.json":
        return "prompts_editor.txt"
    if low == "history.jsonl":
        return "prompts_history.txt"
    if base.startswith("prompts_"):
        return base
    return "prompts_" + base


def _relocate_subdir_files_in(root: str, sub: str, prefixer) -> None:
    """把 root/<sub> 下的文件上提到 root 根并按 prefixer 改名，再删空目录。"""
    sd = os.path.join(root, sub)
    if not os.path.isdir(sd):
        return
    try:
        for name in os.listdir(sd):
            src = os.path.join(sd, name)
            if os.path.isdir(src):
                continue
            new_name = prefixer(name)
            if not new_name:
                continue
            _move_entry(src, os.path.join(root, new_name))
    except Exception:
        pass
    _rmdir_if_empty(sd)


def flatten_data_subdirs() -> None:
    """把 data/ 与 records/ 里遗留的业务子目录文件平铺到对应根。

    用户数据平铺进 records/：
      cards    → card_*
      guides   → guide_*
      prompts  → prompts_editor.txt / prompts_history.txt
      voice_clone → voice_clone_history.txt
    旧目录中的记录在平铺后统一迁入 userdata/。
    """
    for root in (_records_root_dir(), _data_root_dir(), _log_root_dir()):
        if not os.path.isdir(root):
            continue  # skip; do not create deprecated records/data
        try:
            os.makedirs(root, exist_ok=True)
        except Exception:
            pass
        _relocate_subdir_files_in(
            root, "cards",
            lambda n: n if n.startswith("card_") else "card_" + n,
        )
        _relocate_subdir_files_in(
            root, "guides",
            lambda n: n if n.startswith("guide_") else "guide_" + n,
        )
        _relocate_subdir_files_in(root, "prompts", _prompts_flat_name)
        src = os.path.join(root, "voice_clone", "history.jsonl")
        dst = os.path.join(root, "voice_clone_history.txt")
        if os.path.isfile(src) and not os.path.exists(dst):
            _move_entry(src, dst)
        old_flat = os.path.join(root, "voice_clone_history.jsonl")
        if os.path.isfile(old_flat) and not os.path.exists(dst):
            _move_entry(old_flat, dst)
        _rmdir_if_empty(os.path.join(root, "voice_clone"))


def _flatten_data_subdirs_once() -> None:
    """启动时的一次性平铺（后续运行时可用 flatten_data_subdirs() 再触发）。"""
    global _MIGRATED_FLAT
    if _MIGRATED_FLAT:
        return
    _MIGRATED_FLAT = True
    flatten_data_subdirs()



# data/ 根里属于「用户创造」的文件名规则 → 迁入 records/
_USER_RECORD_EXACT = {
    "paste_helper.txt",
    "points_calc.txt",
    "pre_download.json",
    "pre_download.txt",
    "failed_downloads.txt",
    "gallery_eh.txt",
    "gallery_hitomi.txt",
    "other_video.txt",
    "qishui.txt",
    "prompts_editor.json",
    "prompts_editor.txt",
    "prompts_history.jsonl",
    "prompts_history.txt",
    "voice_clone_history.jsonl",
    "voice_clone_history.txt",
    "world_clock_cities.txt",
}


def _is_user_record_filename(name: str) -> bool:
    """判断 data/ 根下某个文件名是否应归 records/（用户创造的数据）。"""
    if not name or not isinstance(name, str):
        return False
    if name in _USER_RECORD_EXACT:
        return True
    low = name.lower()
    if name.startswith("card_") and low.endswith(".txt"):
        return True
    if name.startswith("guide_"):
        return True
    if name.startswith("prompts_"):
        return True
    return False


_MIGRATED_DATA_TO_LOG = False
_TEMP_CLEANED = False

# temp/ retention (startup cleanup)
_TEMP_SCRATCH_MAX_AGE_DAYS = 7.0
_TEMP_BAK_MAX_AGE_DAYS = 30.0


def _migrate_data_to_log_once() -> None:
    """Move runtime logs from legacy data/ into log/; remove empty data/.

    Layout note:
      userdata/ = 用户数据（偏好、记录、队列）
      log/      = 运行日志（app.log / crash_*.log）
      temp/     = 草稿与补丁（定时清理）
      records/  = 已废弃（仅一次性迁出后删除，不再创建）
    """
    global _MIGRATED_DATA_TO_LOG
    if _MIGRATED_DATA_TO_LOG:
        return
    _MIGRATED_DATA_TO_LOG = True

    root = app_root()
    old = os.path.join(root, "data")
    new = _log_root_dir()
    try:
        os.makedirs(new, exist_ok=True)
    except Exception:
        return
    if not os.path.isdir(old):
        return
    try:
        for name in list(os.listdir(old)):
            src = os.path.join(old, name)
            if not os.path.isfile(src):
                # leave non-files; try rmtree empty auk-like dirs later
                continue
            low = name.lower()
            if not (low == "app.log" or low.startswith("app.log.") or (low.startswith("crash_") and low.endswith(".log"))):
                continue
            dst = os.path.join(new, name)
            if os.path.exists(dst):
                # keep newer / existing log; drop duplicate old
                try:
                    os.remove(src)
                except Exception:
                    pass
                continue
            try:
                shutil.move(src, dst)
            except Exception:
                try:
                    shutil.copy2(src, dst)
                    os.remove(src)
                except Exception:
                    pass
        # remove empty leftover dirs under data/
        for name in list(os.listdir(old)):
            p = os.path.join(old, name)
            if os.path.isdir(p):
                try:
                    os.rmdir(p)  # only if empty
                except Exception:
                    pass
        # remove data/ if empty
        try:
            if not os.listdir(old):
                os.rmdir(old)
        except Exception:
            pass
    except Exception:
        pass


def _remove_empty_records_dir() -> None:
    """records/ is deprecated; delete if empty (do not recreate)."""
    rec = _records_root_dir()
    if not os.path.isdir(rec):
        return
    try:
        if not os.listdir(rec):
            os.rmdir(rec)
    except Exception:
        pass


def cleanup_temp_dir(*, scratch_days: float | None = None, bak_days: float | None = None) -> int:
    """Delete aged scratch under temp/; keep recent bak_patches.

    Policy:
      - temp/* (except bak_patches/, README.txt): delete if mtime older than scratch_days (default 7)
      - temp/bak_patches/*: delete if mtime older than bak_days (default 30)
    Returns number of removed entries.
    """
    scratch_days = _TEMP_SCRATCH_MAX_AGE_DAYS if scratch_days is None else float(scratch_days)
    bak_days = _TEMP_BAK_MAX_AGE_DAYS if bak_days is None else float(bak_days)
    temp = os.path.join(app_root(), "temp")
    if not os.path.isdir(temp):
        return 0
    now = time.time()
    removed = 0

    def _aged(path: str, days: float) -> bool:
        try:
            return os.path.getmtime(path) < (now - days * 86400.0)
        except Exception:
            return False

    def _rm(path: str) -> None:
        nonlocal removed
        try:
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            elif os.path.isfile(path):
                os.remove(path)
            else:
                return
            removed += 1
        except Exception:
            pass

    try:
        for name in list(os.listdir(temp)):
            if name in ("README.txt", "README.md"):
                continue
            path = os.path.join(temp, name)
            if name == "bak_patches":
                if not os.path.isdir(path):
                    continue
                for bak_name in list(os.listdir(path)):
                    bp = os.path.join(path, bak_name)
                    if _aged(bp, bak_days):
                        _rm(bp)
                continue
            if _aged(path, scratch_days):
                _rm(path)
    except Exception:
        pass
    return removed


def cleanup_temp_once() -> None:
    """Run temp cleanup once per process (startup)."""
    global _TEMP_CLEANED
    if _TEMP_CLEANED:
        return
    _TEMP_CLEANED = True
    try:
        cleanup_temp_dir()
    except Exception:
        pass


def ensure_data_layout(*, force: bool = False) -> str:
    """One-shot migrates + ensure userdata/ / log/ / model/ exist.

    Directory roles（备注）:
      userdata/ = 用户数据（偏好、下载记录、预下载队列等）
      log/      = 运行日志（app.log / crash_*.log）
      temp/     = 草稿与补丁；启动时按 retention 清理
      records/  = 已废弃，迁出后删除，不再创建
      data/     = 已废弃（旧日志目录），迁入 log/ 后删除
    """
    root_key = _norm(app_root())
    if not force:
        cached = _LAYOUT_ENSURED_ROOTS.get(root_key)
        if cached is not None:
            return cached["log"]
    _migrate_legacy_data_once()
    _migrate_gameassist_once()
    _migrate_voice_clone_once()
    _migrate_voice_edit_once()
    _flatten_data_subdirs_once()
    _migrate_userdata_once()
    _migrate_data_to_log_once()
    _remove_empty_records_dir()
    cleanup_temp_once()
    d = _log_root_dir()
    user_d = _userdata_root_dir()
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    try:
        os.makedirs(user_d, exist_ok=True)
    except Exception:
        pass
    model_d = model_dir()
    voice_d = os.path.join(app_root(), "VoiceEdit")
    try:
        voice_d = voice_edit_dir()
    except Exception:
        pass
    try:
        from utils.downloaded_records import migrate_legacy_download_records
        migrate_legacy_download_records()
    except Exception:
        pass
    _LAYOUT_ENSURED_ROOTS[root_key] = {
        "log": d,
        "userdata": user_d,
        "model": model_d,
        "voice_edit": voice_d,
    }
    return d


def _userdata_root_dir() -> str:
    """userdata/ absolute path (no ensure; avoid recursion)."""
    return os.path.join(app_root(), "userdata")


def _convert_pre_download_json_to_txt(src: str, dst_txt: str) -> bool:
    """Convert legacy pre_download.json into sectioned pre_download.txt."""
    try:
        if os.path.exists(dst_txt):
            return False
        with open(src, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict):
            return False
        from utils.pre_download_format import format_sectioned_txt, parse_legacy_queue, migrate_failures
        items, failed, stamp = parse_legacy_queue(payload)
        migrate_failures(dst_txt, failed)
        text = format_sectioned_txt(items, stamp)
        parent = os.path.dirname(dst_txt)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = dst_txt + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, dst_txt)
        return True
    except Exception:
        return False


_LEGACY_USERDATA_RENAMES = {
    "prompts_editor.json": "prompts_editor.txt",
    "prompts_history.jsonl": "prompts_history.txt",
    "voice_clone_history.jsonl": "voice_clone_history.txt",
}


def legacy_userdata_entries(source):
    """Yield source file and canonical relative names for legacy user data."""
    from pathlib import Path

    source = Path(source)
    if not source.is_dir():
        return
    items = sorted(source.iterdir(), key=lambda item: item.name.casefold())
    for item in items:
        name = item.name.casefold()
        if item.is_file() and (
            name in ("user.txt", "downloaded.txt")
            or name in _LEGACY_USERDATA_RENAMES
            or _is_user_record_filename(name)
        ):
            if name == "pre_download.json":
                yield item, Path("pre_download.txt")
            else:
                yield item, Path(_LEGACY_USERDATA_RENAMES.get(name, name if name in _USER_RECORD_EXACT else item.name))

    for subdir, prefix in (("cards", "card_"), ("gallery", ""), ("guides", "guide_"),
                           ("prompts", "prompts_"), ("voice_clone", ""), ("auk", "")):
        folder = source / subdir
        if not folder.is_dir():
            continue
        for item in folder.iterdir():
            if not item.is_file():
                continue
            if subdir == "voice_clone":
                if item.name.casefold() == "history.jsonl":
                    yield item, Path("voice_clone_history.txt")
            elif subdir == "auk":
                yield item, Path("auk", item.name)
            elif subdir == "prompts":
                yield item, Path(_prompts_flat_name(item.name))
            elif subdir != "gallery" or item.name.casefold() in {
                "downloaded.txt", "gallery_eh.txt", "gallery_hitomi.txt", "other_video.txt", "qishui.txt"
            }:
                name = item.name if item.name.startswith(prefix) else prefix + item.name
                yield item, Path(name)


def copy_legacy_userdata_file(source, destination):
    """Copy a single legacy record atomically, converting the old queue if needed."""
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.name.casefold() == "pre_download.json":
        if not _convert_pre_download_json_to_txt(os.fspath(source), os.fspath(destination)):
            raise ValueError(f"无法转换旧预下载队列：{source}")
        return
    with NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as temp:
        staged = Path(temp.name)
    try:
        shutil.copy2(source, staged)
        os.replace(staged, destination)
    finally:
        staged.unlink(missing_ok=True)


def _migrate_userdata_once() -> None:
    """Recover user records from legacy startup layouts and older faulty imports."""
    from pathlib import Path

    global _MIGRATED_USERDATA
    if _MIGRATED_USERDATA:
        return
    target = Path(_userdata_root_dir())
    roots = (Path(_records_root_dir()), Path(_data_root_dir()), Path(_log_root_dir()))
    logger = logging.getLogger("deskassist.utils.app_paths")
    for root in roots:
        marker = root / ".userdata-migrated"
        if marker.exists():
            continue
        try:
            entries = [
                (source, relative) for source, relative in legacy_userdata_entries(root)
                if relative.name not in {"gallery_eh.txt", "gallery_hitomi.txt", "other_video.txt", "qishui.txt"}
            ]
            # Prefer an existing canonical-format source to an older variant.
            entries.sort(key=lambda entry: entry[0].name.casefold() != entry[1].name.casefold())
            for source, relative in entries:
                destination = target / relative
                if not destination.exists():
                    copy_legacy_userdata_file(source, destination)
            if entries:
                marker.touch()
        except (OSError, ValueError):
            logger.exception("迁移旧用户记录失败 path=%s", root)
            return
    _MIGRATED_USERDATA = True


def userdata_dir() -> str:
    """Unified user-data folder (prefs + records). Prefer this for backup."""
    root_key = _norm(app_root())
    cached = _LAYOUT_ENSURED_ROOTS.get(root_key)
    if cached is not None:
        return cached["userdata"]
    ensure_data_layout()
    cached = _LAYOUT_ENSURED_ROOTS.get(root_key)
    if cached is not None:
        return cached["userdata"]
    d = _userdata_root_dir()
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def log_dir() -> str:
    """Runtime logs directory: log/app.log, crash_*.log."""
    return ensure_data_layout()


def data_dir() -> str:
    """Deprecated alias of log_dir() (old name was data/)."""
    return log_dir()


def records_dir() -> str:
    """User business data directory (alias of userdata_dir)."""
    return userdata_dir()


def records_file(*names: str) -> str:
    return os.path.join(records_dir(), *names)


def gallery_dir() -> str:
    """已下记录总表 downloaded.txt 所在目录（userdata/）。"""
    return records_dir()


def cards_dir() -> str:
    """速存记录卡：平铺在 records/ 根，文件一律带 card_ 前缀。"""
    return records_dir()


def guides_user_dir() -> str:
    """用户放置功能说明图：平铺在 records/ 根，图片带 guide_ 前缀。"""
    return records_dir()


def guides_bundled_dir() -> str:
    """内置功能说明图：assets/guides/。"""
    return resource_path("assets", "guides")


def kb_data_roots() -> list:
    """知识库目录 [(zip 顶层名, 绝对路径)]：游戏助手 gameassist/、游戏大脑 gamebrain/。

    含托管副本、index.json、last_shot.png。导出 / 重置整目录处理；
    导入时 ZIP 里有才整目录替换，旧备份没有则保留本机知识库。
    """
    return [
        (_GA_DIRNAME, gameassist_dir()),
        (_GB_DIRNAME, gamebrain_dir()),
    ]


def local_data_roots() -> list:
    """Backup / restore roots.

    log/ = runtime logs; userdata/ = user data; kb = gameassist/gamebrain.
    """
    return [
        ("log", log_dir()),
        ("userdata", userdata_dir()),
    ] + kb_data_roots()


def tools_dir() -> str:
    """可执行辅助脚本目录（如 OCR 修复 bat），与运行数据分离。"""
    d = os.path.join(app_root(), "tools")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def tools_file(*names: str) -> str:
    return os.path.join(tools_dir(), *names)


def model_dir() -> str:
    """本地大模型目录：项目根 / exe 旁的 model/（权重、配置，不进 data/）。

    faster-whisper-*（语音转写）也放这里。
    不纳入 local_data_roots（体积大，导出/重置不管）。
    """
    cached = _LAYOUT_ENSURED_ROOTS.get(_norm(app_root()))
    if cached is not None:
        return cached["model"]
    d = os.path.join(app_root(), "model")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def model_file(*names: str) -> str:
    return os.path.join(model_dir(), *names)


def _migrate_voice_edit_once() -> None:
    """把误放到公共保存根 / 下载目录的 VoiceEdit 挪到程序根。"""
    global _MIGRATED_VE
    if _MIGRATED_VE:
        return
    _MIGRATED_VE = True
    new = os.path.join(app_root(), "VoiceEdit")
    olds = []
    try:
        olds.append(os.path.join(_public_base_dir(), "VoiceEdit"))
    except Exception:
        pass
    try:
        olds.append(os.path.join(os.path.expanduser("~/Downloads"), "VoiceEdit"))
    except Exception:
        pass
    seen = set()
    for old in olds:
        if not old or not os.path.isdir(old):
            continue
        key = _norm(old)
        if key in seen or key == _norm(new):
            continue
        seen.add(key)
        _move_entry(old, new)
        _rmdir_if_empty(old)


def voice_edit_dir() -> str:
    """语音录入工作目录：录音、上传副本、转写 txt、识别子进程临时文件。

    放程序根目录 VoiceEdit/（同 gameassist/、model/），随程序一起移动。
    """
    cached = _LAYOUT_ENSURED_ROOTS.get(_norm(app_root()))
    if cached is not None:
        return cached["voice_edit"]
    d = os.path.join(app_root(), "VoiceEdit")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def voice_clone_dir() -> str:
    """语音克隆用户音频目录：原声样本、裁剪、生成 wav、子进程临时文件。

    用户生成的音频属于「公共保存目录」范畴，不再收进程序私有 data/：
    默认在公共保存根下建 VoiceClone 子目录（与克隆成品同一文件夹）；
    若 user.txt 里 voice_clone.save_path 已指定（可能被用户改过），以它为准。
    """
    prefs = _read_user_prefs_early()
    try:
        saved = ((prefs.get("voice_clone") or {}).get("save_path") or "").strip()
    except Exception:
        saved = ""
    # 旧电脑路径即使写在 user.txt 里也不能 mkdir 造出来，否则会被当成「已存在」接着用
    if saved and is_usable_public_save_dir(saved):
        d = saved
    else:
        d = public_save_path(prefs, "voice_clone")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def voice_clone_history_path() -> str:
    """语音克隆历史记录：userdata/voice_clone_history.txt（用户创造的数据）。

    公共 VoiceClone 目录只放音频；历史记录进 records/。
    """
    return os.path.join(records_dir(), "voice_clone_history.txt")


def gameassist_dir() -> str:
    """游戏助手工作目录：知识库文件、索引、最近截图。

    直接放程序根目录（同 model/，不进 data/），便于整体查看；
    随数据管理「导出 / 导入 / 重置」一起走（见 kb_data_roots）。
    """
    d = os.path.join(app_root(), _GA_DIRNAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


game_assist_dir = gameassist_dir  # 旧名


def gamebrain_dir() -> str:
    """游戏大脑工作目录：知识库文件、索引、最近截图。

    与游戏助手分开，直接放程序根目录 gamebrain/（同 model/，不进 data/）；
    随数据管理「导出 / 导入 / 重置」一起走（见 kb_data_roots）。
    """
    d = os.path.join(app_root(), _GB_DIRNAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def digital_human_dir() -> str:
    """数字人工作目录（功能已暂存 BACK/digital_human，主程序不再调用）。"""
    d = os.path.join(userdata_dir(), "digital_human")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


# Windows Known Folder：Downloads / Documents（用户可能把它们挪到 D: 等）
_FOLDERID_DOWNLOADS = "374DE290-123F-4565-9164-39C4925E467B"
_FOLDERID_DOCUMENTS = "FDD39AD0-238F-46AF-ADB4-6C85480369C7"


def _win_known_folder(guid_str: str) -> str:
    """SHGetKnownFolderPath；非 Windows 或失败返回空串。"""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        from uuid import UUID

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_ulong),
                ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8),
            ]

            def __init__(self, uuidstr: str):
                super().__init__()
                u = UUID(uuidstr)
                self.Data1 = u.time_low
                self.Data2 = u.time_mid
                self.Data3 = u.time_hi_version
                for i, b in enumerate(u.bytes[8:16]):
                    self.Data4[i] = b

        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        fn = shell32.SHGetKnownFolderPath
        fn.argtypes = [
            ctypes.POINTER(GUID),
            ctypes.c_uint32,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        fn.restype = ctypes.HRESULT
        fid = GUID(guid_str)
        p = ctypes.c_wchar_p()
        hr = fn(ctypes.byref(fid), 0, None, ctypes.byref(p))
        if hr != 0 or not p.value:
            return ""
        path = p.value
        try:
            ole32.CoTaskMemFree(p)
        except Exception:
            pass
        return path
    except Exception:
        return ""


def _first_existing_dir(*candidates: str) -> str:
    seen = set()
    for raw in candidates:
        if not raw:
            continue
        p = os.path.normpath(os.path.expanduser(str(raw)))
        if not p:
            continue
        key = os.path.normcase(os.path.abspath(p))
        if key in seen:
            continue
        seen.add(key)
        if os.path.isdir(p):
            return p
    return ""


def user_downloads_dir() -> str:
    """当前用户的「下载」目录（Known Folder，其次 Downloads / 下载）。"""
    known = _win_known_folder(_FOLDERID_DOWNLOADS)
    if known and os.path.isdir(known):
        return known
    home = os.path.expanduser("~")
    up = os.environ.get("USERPROFILE") or os.environ.get("HOME") or home
    found = _first_existing_dir(
        os.path.join(up, "Downloads"),
        os.path.join(up, "下载"),
        os.path.join(home, "Downloads"),
        os.path.join(home, "下载"),
    )
    return found or (known or os.path.join(up or home, "Downloads"))


def user_documents_dir() -> str:
    """当前用户的「文档」目录（Known Folder，其次 Documents / 文档）。"""
    known = _win_known_folder(_FOLDERID_DOCUMENTS)
    if known and os.path.isdir(known):
        return known
    home = os.path.expanduser("~")
    up = os.environ.get("USERPROFILE") or os.environ.get("HOME") or home
    found = _first_existing_dir(
        os.path.join(up, "Documents"),
        os.path.join(up, "文档"),
        os.path.join(home, "Documents"),
        os.path.join(home, "文档"),
    )
    return found or (known or os.path.join(up or home, "Documents"))


def ocr_repair_bat_path() -> str:
    """OCR 一键修复脚本：tools/fix_ocr.bat。

    若仅存在旧路径 records/fix_ocr.bat 或迁入后的 data/fix_ocr.bat，首次访问时自动迁入。
    """
    new_path = tools_file("fix_ocr.bat")
    if os.path.isfile(new_path):
        return new_path
    candidates = [
        os.path.join(log_dir(), "fix_ocr.bat"),
        os.path.join(app_root(), "data", "fix_ocr.bat"),
        os.path.join(app_root(), "records", "fix_ocr.bat"),
    ]
    for old_path in candidates:
        if not os.path.isfile(old_path):
            continue
        try:
            import shutil
            shutil.move(old_path, new_path)
            return new_path
        except Exception:
            return old_path
    return new_path
