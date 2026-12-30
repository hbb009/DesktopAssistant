# utils/yun_host.py
# 桌面助手里的「中转站」：程序在 pages/yun，收件数据在公共保存目录下的 yunData。
# 8765 上已经有中转站就直接用；没有才在本进程里拉起，关程序时只停自己拉起的那一份。

from __future__ import annotations

import errno
import http.client
import importlib.util
import json
import msvcrt
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from utils.logger import get_logger

log = get_logger(__name__)

YUN_DIR = Path(__file__).resolve().parents[1] / "pages" / "yun"
PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
MAX_FILE = 16 * 1024 ** 3


def data_dir() -> Path:
    """公共保存目录下的 yunData。跟随用户在系统总览里改过的公共保存路径。"""
    from utils.app_paths import public_save_base
    root = Path(public_save_base())
    d = root / "yunData"
    d.mkdir(parents=True, exist_ok=True)
    return d


_guard = threading.Lock()
_boot_lock = threading.Lock()
_remote_guard = threading.Lock()
_mod = None
_state = {
    "owned": False,
    "handle": None,
    "servers": [],
    "port": PORT,
    "station": None,
    "thread": None,
}
_remote = {"origin": "", "cookie": "", "host": "", "port": 0}
_warm_lock = threading.Lock()
_warm = {
    "me": None,
    "invite": None,
    "qr_matrix": None,
    "qr_url": "",
}


class YunError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _load():
    global _mod
    if _mod is not None:
        return _mod
    script = YUN_DIR / "yun.py"
    if not script.is_file():
        raise YunError("没有找到中转站程序文件。")
    sys.path.insert(0, str(YUN_DIR))
    try:
        spec = importlib.util.spec_from_file_location("desktop_assistant_yun", script)
        if spec is None or spec.loader is None:
            raise YunError("中转站程序无法加载。")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except YunError:
        raise
    except Exception as exc:
        log.exception("加载 Yun 失败")
        raise YunError(f"加载中转站失败：{exc}") from exc
    finally:
        try:
            sys.path.remove(str(YUN_DIR))
        except ValueError:
            pass
    _mod = mod
    return mod


def _local_target():
    port = _state.get("port", PORT)
    return ("127.0.0.1", port, f"http://127.0.0.1:{port}", "")


def _target(override=None):
    if override is not None:
        return override
    with _remote_guard:
        if _remote["origin"]:
            return (_remote["host"], int(_remote["port"]), _remote["origin"], _remote["cookie"])
    return _local_target()


def thumbnail_request(item_id):
    """固定本次缩略图请求的站点和配对凭据。"""
    _, _, origin, cookie = _target()
    return f"{origin}/api/thumbnail/{int(item_id)}", cookie


def remote_active() -> bool:
    with _remote_guard:
        return bool(_remote["origin"])


def remote_endpoint():
    """当前加入的对方主机 (host, port)。未加入时返回 ("", 0)。"""
    with _remote_guard:
        if not _remote["origin"]:
            return "", 0
        return str(_remote["host"] or ""), int(_remote["port"] or 0)


def clear_remote() -> None:
    with _remote_guard:
        _remote.update(origin="", cookie="", host="", port=0)
    cleanup_preview_files()


def owned() -> bool:
    with _guard:
        thread = _state.get("thread")
        return bool(_state.get("owned")) and thread is not None and thread.is_alive()


def parse_invite(text: str):
    """邀请地址 → (origin, ticket, host, port)。不访问网络。"""
    raw = (text or "").strip()
    if not raw:
        raise YunError("请先粘贴对方的邀请地址。")
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    if parts.scheme != "http":
        raise YunError("请粘贴 http 的邀请地址。")
    host = parts.hostname or ""
    if not host:
        raise YunError("邀请地址无效。")
    if host in ("127.0.0.1", "localhost"):
        raise YunError("这是本机控制台地址。请粘贴发给其它电脑的局域网邀请地址。")
    port = parts.port or PORT
    ticket = ""
    for bag in (parts.fragment, parts.query):
        if not bag or ticket:
            continue
        found = parse_qs(bag, keep_blank_values=False).get("join") or []
        if found and found[0].strip():
            ticket = found[0].strip()
    if not ticket:
        raise YunError("地址里没有配对码。在对方电脑上复制完整邀请地址。")
    origin = f"http://{host}:{port}"
    return origin, ticket, host, port


def _device_cookie(headers) -> str:
    for key, value in headers or ():
        if str(key).lower() != "set-cookie":
            continue
        piece = str(value).split(";", 1)[0].strip()
        if piece.lower().startswith("yun_device="):
            return piece.split("=", 1)[1].strip()
    return ""


def _open(method: str, path: str, body=None, headers=None, timeout=20, target=None):
    host, port, origin, cookie = _target(target)
    hdrs = dict(headers or {})
    if method == "POST":
        hdrs.setdefault("X-Yun", "1")
        hdrs.setdefault("Origin", origin)
    if cookie:
        hdrs["Cookie"] = "yun_device=" + cookie
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, raw, resp.getheaders()
    except OSError as exc:
        raise YunError("连接中断，请检查中转站是否在运行。") from exc
    finally:
        conn.close()


def _exchange(method: str, path: str, body=None, headers=None, timeout=20, target=None):
    status, raw, _headers = _open(
        method, path, body=body, headers=headers, timeout=timeout, target=target,
    )
    return status, raw


def _as_json(status: int, raw: bytes):
    if not raw:
        value = {}
    else:
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            value = {}
    if status >= 400:
        message = value.get("error") if isinstance(value, dict) else None
        raise YunError(message or "请求失败，请重试。")
    return value


def get_json(path: str, timeout=20):
    status, raw = _exchange("GET", path, timeout=timeout)
    return _as_json(status, raw)


def join_remote(text: str, name: str, password: str = "", avatar: str = "") -> dict:
    """用邀请地址加入对方的中转站。成功后，本模块的请求都发往对方。"""
    origin, ticket, host, port = parse_invite(text)
    label = (name or "").strip()[:40]
    if not label:
        raise YunError("请填写这台电脑的名称。")
    payload = {"ticket": ticket, "name": label, "password": password or ""}
    seed = (avatar or "").strip()
    if seed:
        payload["avatar"] = seed
    body = json.dumps(
        payload,
        ensure_ascii=False,
    ).encode("utf-8")
    status, raw, headers = _exchange_with_headers(
        "POST",
        "/api/join",
        body=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(body)),
        },
        target=(host, port, origin, ""),
    )
    _as_json(status, raw)
    cookie = _device_cookie(headers)
    if not cookie:
        raise YunError("对方没有收下这台电脑。")
    with _remote_guard:
        _remote.update(origin=origin, cookie=cookie, host=host, port=port)
    try:
        me = get_json("/api/me")
    except Exception:
        clear_remote()
        raise
    if not isinstance(me, dict) or me.get("admin") is True:
        clear_remote()
        raise YunError("这个地址是主机控制台，请粘贴发给其它电脑的局域网邀请地址。")
    return me


def _exchange_with_headers(method: str, path: str, body=None, headers=None, timeout=20, target=None):
    return _open(method, path, body=body, headers=headers, timeout=timeout, target=target)


def download_file(item_id: int, target_path) -> None:
    """把对方中转站上的文件保存到本机路径。"""
    host, port, _origin, cookie = _target()
    hdrs = {}
    if cookie:
        hdrs["Cookie"] = "yun_device=" + cookie
    conn = http.client.HTTPConnection(host, port, timeout=None)
    path = Path(target_path)
    try:
        conn.request("GET", f"/api/download/{int(item_id)}", headers=hdrs)
        resp = conn.getresponse()
        if resp.status >= 400:
            raw = resp.read(8192)
            _as_json(resp.status, raw)
            raise YunError("下载失败。")
        with path.open("wb") as handle:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
    except YunError:
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
        raise
    except OSError as exc:
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
        raise YunError("连接中断，请检查中转站是否在运行。") from exc
    finally:
        conn.close()


def get_json_optional(path: str, timeout=20):
    """对方是旧版程序、没有这个接口时返回 None，不当成错误。"""
    status, raw = _exchange("GET", path, timeout=timeout)
    if status in (403, 404, 405):
        return None
    return _as_json(status, raw)


_PREVIEW_MEMORY_MAX = 64 * 1024 * 1024
_preview_lock = threading.Lock()
_preview_files = []


def _preview_dir() -> Path:
    folder = Path(tempfile.gettempdir()) / "da_yun_preview"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _safe_part(text: str, limit: int) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(text or "")).strip(" .")
    return text[:limit] or "file"


def fetch_preview(item_id: int, name: str = "", size: int = 0, created: int = 0) -> dict:
    """加入对方中转站后，从对方取预览。

    返回 {"kind": "text", "text", "truncated"} / {"kind": "bytes", "data"} / {"kind": "file", "path"}。
    文件存到临时目录，文件名带主机、端口、编号、时间和大小，不会和本机或别的主机撞名。
    """
    host, port, _origin, cookie = _target()
    hdrs = {}
    if cookie:
        hdrs["Cookie"] = "yun_device=" + cookie
    conn = http.client.HTTPConnection(host, port, timeout=30)
    part = None
    try:
        conn.request("GET", f"/api/preview/{int(item_id)}", headers=hdrs)
        resp = conn.getresponse()
        if resp.status >= 400:
            _as_json(resp.status, resp.read(8192))
            raise YunError("取预览失败。")
        ctype = (resp.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
        try:
            length = int(resp.getheader("Content-Length") or 0)
        except ValueError:
            length = 0
        if ctype == "application/json":
            try:
                value = json.loads(resp.read(512 * 1024).decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                raise YunError("对方返回的预览内容无法读取。")
            if not isinstance(value, dict):
                raise YunError("对方返回的预览内容无法读取。")
            return {
                "kind": "text",
                "text": str(value.get("text") or ""),
                "truncated": bool(value.get("truncated")),
            }
        if ctype.startswith("image/") and 0 < length <= _PREVIEW_MEMORY_MAX:
            data = resp.read(length)
            if len(data) != length:
                raise YunError("连接中断，请检查中转站是否在运行。")
            return {"kind": "bytes", "data": data}
        stem = Path(str(name or "file"))
        suffix = re.sub(r"[^0-9A-Za-z.]", "", stem.suffix)[:12]
        leaf = _safe_part(stem.stem, 60) + suffix
        dest = _preview_dir() / (
            f"{_safe_part(host, 40)}_{int(port)}_{int(item_id)}_{int(created or 0)}_{int(size or 0)}_{leaf}"
        )
        if dest.is_file() and length and dest.stat().st_size == length:
            _track_preview(dest)
            return {"kind": "file", "path": dest}
        part = dest.with_name(dest.name + ".part")
        got = 0
        with part.open("wb") as handle:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                got += len(chunk)
        if length and got != length:
            raise YunError("连接中断，请检查中转站是否在运行。")
        os.replace(part, dest)
        part = None
        _track_preview(dest)
        return {"kind": "file", "path": dest}
    except YunError:
        raise
    except (OSError, http.client.HTTPException) as exc:
        raise YunError("连接中断，请检查中转站是否在运行。") from exc
    finally:
        conn.close()
        if part is not None:
            try:
                part.unlink()
            except OSError:
                pass


def _track_preview(path: Path) -> None:
    with _preview_lock:
        if path not in _preview_files:
            _preview_files.append(path)


def cleanup_preview_files() -> None:
    """删掉本次从对方取来的临时预览文件。正被播放器占用的删不掉，留到下次。"""
    with _preview_lock:
        files = list(_preview_files)
        _preview_files.clear()
    keep = []
    for path in files:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            keep.append(path)
    if keep:
        with _preview_lock:
            _preview_files.extend(keep)
    else:
        try:
            _preview_dir().rmdir()
        except OSError:
            pass


def post_json(path: str, payload=None, timeout=20):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body))
    status, raw = _exchange("POST", path, body=body, headers=headers, timeout=timeout)
    return _as_json(status, raw)


def update_profile(name=None, avatar=None, timeout=20):
    """向当前主机更新自己的名称/头像。旧版没有此接口时返回 None，不报错。"""
    payload = {}
    if name is not None:
        payload["name"] = name
    if avatar is not None:
        payload["avatar"] = avatar
    if not payload:
        return None
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    status, raw = _exchange(
        "POST",
        "/api/profile",
        body=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(body)),
        },
        timeout=timeout,
    )
    if status in (403, 404, 405):
        return None
    return _as_json(status, raw)


def _alive(timeout=0.3) -> bool:
    """当前本机端口上是否已有中转站（始终查 127.0.0.1，不跟远程会话走）。"""
    try:
        status, raw, _headers = _open(
            "GET", "/api/me", timeout=timeout,
            target=_local_target(),
        )
        me = _as_json(status, raw)
    except YunError:
        return False
    return isinstance(me, dict) and me.get("admin") is True


def local_profile() -> dict:
    """本机收件箱里的站点头像。不访问远程主机，也不依赖 8765 是否在跑。"""
    db_path = data_dir() / "收件箱.sqlite3"
    avatar = ""
    if db_path.is_file():
        db = None
        try:
            db = sqlite3.connect(str(db_path), timeout=2)
            db.execute("PRAGMA query_only=ON")
            row = db.execute("SELECT avatar FROM station_profile WHERE id=1").fetchone()
            if row and row[0]:
                avatar = str(row[0])
        except sqlite3.Error:
            log.exception("读取本机头像失败")
        finally:
            if db is not None:
                db.close()
    return {"avatar": avatar}


def set_local_avatar(avatar: str) -> str:
    """写入本机站点头像。若本程序拉起的中转站在跑，同时更新内存中的资料。"""
    seed = (avatar or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{1,16}", seed):
        raise YunError("头像无效。")
    db_path = data_dir() / "收件箱.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(db_path), timeout=5)
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS station_profile ("
            "id INTEGER PRIMARY KEY CHECK(id=1), avatar TEXT NOT NULL)"
        )
        db.execute("INSERT OR IGNORE INTO station_profile VALUES (1,?)", (seed,))
        db.execute("UPDATE station_profile SET avatar=? WHERE id=1", (seed,))
        db.commit()
    finally:
        db.close()
    with _guard:
        station = _state.get("station")
        if station is not None:
            station.avatar = seed
    return seed


def _watch(station, servers, handle, mod):
    try:
        while not station.stop.wait(10):
            try:
                station.expire_inbox()
            except Exception:
                log.exception("清理中转站过期内容失败")
            try:
                with station.db() as db:
                    db.execute(
                        "DELETE FROM devices WHERE last_seen<=?",
                        (time.time() - mod.PAIR_TIMEOUT,),
                    )
            except Exception:
                log.exception("清理过期配对失败")
    finally:
        for srv in servers:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                log.exception("停止中转站端口失败")
        try:
            handle.close()
        except Exception:
            log.exception("释放中转站锁失败")
        with _guard:
            if _state.get("thread") is threading.current_thread():
                _state["owned"] = False
                _state["handle"] = None
                _state["servers"] = []
                _state["port"] = PORT
                _state["station"] = None


def _release_failed(handle, servers, started=()):
    for srv in started:
        try:
            srv.shutdown()
        except Exception:
            pass
    for srv in servers:
        try:
            srv.server_close()
        except Exception:
            pass
    try:
        handle.close()
    except Exception:
        pass


def _bind_server(mod, host, port, *, admin):
    # 保留独占绑定。默认端口被占用或被 Windows 保留时，让系统直接分配可用端口。
    try:
        srv = mod.Server((host, port), mod.Handler)
    except OSError as exc:
        unavailable = (
            isinstance(exc, PermissionError)
            or getattr(exc, "winerror", None) in (10013, 10048)
            or exc.errno in (errno.EACCES, errno.EADDRINUSE)
        )
        if not unavailable:
            raise
        srv = mod.Server((host, 0), mod.Handler)
        log.warning("中转站 %s:%s 不可用，已改用端口 %s", host, port, srv.server_port)
    srv.admin = admin
    srv.origin = f"http://{host}:{srv.server_port}"
    srv.authority = urlsplit(srv.origin).netloc
    return srv


def _start_locked() -> dict:
    mod = _load()
    root = data_dir()
    handle = (root / "station.lock").open("a+b")
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        if _alive():
            return {"ok": True, "owned": False, "message": "已连接"}
        return {"ok": False, "owned": False, "message": "这个数据目录已有中转站，但本机控制台没有响应。"}
    ips = []
    try:
        ips = list(mod.lan_addresses())
    except Exception:
        log.exception("读取局域网地址失败")
    ip = str(ips[0]) if ips else ""
    servers = []
    started = []
    try:
        local = _bind_server(mod, "127.0.0.1", PORT, admin=True)
        servers.append(local)
        url = local.origin
        if ip:
            try:
                lan = _bind_server(mod, ip, local.server_port, admin=False)
            except OSError:
                log.exception("局域网监听失败，保留本机文件箱")
                ip = ""
            else:
                servers.append(lan)
                url = lan.origin
        station = mod.Station(root.resolve(), url)
        for srv in servers:
            srv.station = station
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            started.append(srv)
    except YunError:
        _release_failed(handle, servers, started)
        raise
    except OSError as exc:
        _release_failed(handle, servers, started)
        log.exception("启动中转站失败")
        if _alive():
            return {"ok": True, "owned": False, "message": "已连接"}
        return {"ok": False, "owned": False, "message": f"中转站启动失败：{exc}"}
    except Exception as exc:
        _release_failed(handle, servers, started)
        log.exception("启动中转站失败")
        return {"ok": False, "owned": False, "message": f"中转站没有启动：{exc}"}
    thread = threading.Thread(
        target=_watch, args=(station, servers, handle, mod), daemon=True, name="yun-station",
    )
    _state.update(owned=True, handle=handle, servers=servers, station=station,
                  thread=thread, port=local.server_port)
    thread.start()
    message = "已连接" if ip else "已连接。没有局域网地址，手机暂时扫不了码。"
    return {"ok": True, "owned": True, "message": message}


def clear_station_cache() -> None:
    with _warm_lock:
        _warm.update(me=None, invite=None, qr_matrix=None, qr_url="")


def station_cache() -> dict:
    """预热得到的本机信息和二维码。没有预热过则各字段为空。"""
    with _warm_lock:
        return dict(_warm)


def warm_station() -> None:
    """中转站已就绪后预取 /api/me、邀请地址，并在后台生成二维码。"""
    me = None
    invite = {}
    matrix = None
    url = ""
    try:
        me = get_json("/api/me")
        if isinstance(me, dict) and me.get("admin"):
            invite = get_json("/api/admin/invite") or {}
        if isinstance(invite, dict):
            url = str(invite.get("url") or "")
        if url:
            host = urlsplit(url).hostname or ""
            if host not in ("", "127.0.0.1", "localhost"):
                from utils.yun_qr import qr_matrix
                matrix = qr_matrix(url)
        with _warm_lock:
            _warm["me"] = me
            _warm["invite"] = invite if isinstance(invite, dict) else {}
            _warm["qr_matrix"] = matrix
            _warm["qr_url"] = url
    except Exception:
        log.exception("预热中转站信息失败")


def ensure() -> dict:
    """保证本机控制台能用。返回 ok / message / owned。"""
    with _boot_lock:
        return _ensure_locked()


def _ensure_locked() -> dict:
    thread = None
    with _guard:
        station = _state.get("station")
        thread = _state.get("thread")
        stopping = station is not None and station.stop.is_set()
    if thread is not None and stopping:
        thread.join(timeout=3)
    if _alive():
        owned = False
        with _guard:
            owned = bool(_state.get("owned")) and _state.get("thread") is not None and _state["thread"].is_alive()
        return {"ok": True, "owned": owned, "message": "已连接"}
    with _guard:
        if _alive(timeout=0.3):
            owned = bool(_state.get("owned"))
            return {"ok": True, "owned": owned, "message": "已连接"}
        try:
            return _start_locked()
        except YunError as exc:
            return {"ok": False, "owned": False, "message": exc.message}


def shutdown(timeout: float = 0.6) -> None:
    """只停本程序拉起的中转站。已经在跑的 Yun 不动。"""
    clear_station_cache()
    thread = None
    with _guard:
        station = _state.get("station")
        thread = _state.get("thread")
        if not _state.get("owned") or station is None:
            return
        station.stop.set()
    if thread is not None:
        thread.join(timeout=max(0.0, min(float(timeout), 1.0)))


def upload(path: Path, on_progress=None) -> dict:
    file_path = Path(path)
    size = file_path.stat().st_size
    if size > MAX_FILE:
        raise YunError("超过单次传输大小限制。")

    class _Reader:
        def __init__(self):
            self._file = file_path.open("rb")
            self.sent = 0
            self._last = 0.0

        def read(self, n):
            chunk = self._file.read(n)
            self.sent += len(chunk)
            now = time.monotonic()
            if on_progress and (self.sent == size or now - self._last >= 0.05):
                self._last = now
                on_progress(self.sent, size)
            return chunk

        def close(self):
            self._file.close()

    reader = _Reader()
    try:
        status, raw = _exchange(
            "POST",
            "/api/upload",
            body=reader,
            headers={
                "Content-Length": str(size),
                "Content-Type": "application/octet-stream",
                "X-Filename": quote(file_path.name, safe="-_.!~*'()"),
            },
            timeout=None,
        )
    finally:
        reader.close()
    return _as_json(status, raw)


def local_file(item_id: int):
    """收件箱里这份文件的本机路径。不在数据目录里的不返回。"""
    root = data_dir()
    db_path = root / "收件箱.sqlite3"
    if not db_path.is_file():
        return None
    try:
        db = sqlite3.connect(str(db_path), timeout=5)
        db.execute("PRAGMA query_only=ON")
    except sqlite3.Error:
        log.exception("读取收件箱失败")
        return None
    try:
        row = db.execute(
            "SELECT path FROM items WHERE id=? AND kind='file' AND ready=1",
            (int(item_id),),
        ).fetchone()
    except sqlite3.Error:
        log.exception("读取收件箱条目失败")
        return None
    finally:
        db.close()
    if not row or not row[0]:
        return None
    files = (root / "文件").resolve()
    target = (root / row[0]).resolve()
    if files != target and files not in target.parents:
        return None
    if not target.is_file():
        return None
    return target
