# utils/yun_discover.py
# 电脑之间发现主机：点「创建」后才广播。不改 Yun 服务，不占用 8765。

from __future__ import annotations

import json
import secrets
import socket
import threading
import time

from utils.logger import get_logger

log = get_logger(__name__)

PORT = 18766
SELF = secrets.token_hex(4)
_PW_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def make_room_password(n: int = 6) -> str:
    """可口播的短密码。空字符串表示免密码。"""
    n = max(4, min(12, int(n or 6)))
    return "".join(secrets.choice(_PW_ALPHABET) for _ in range(n))


class HostAnnouncer:
    def __init__(self):
        self._running = False
        self._thread = None
        self._lock = threading.Lock()
        self._packet = b""

    def update(self, name: str, ip: str, port: int, url: str, need_pw: bool = False):
        data = json.dumps(
            {
                "k": "yun-host",
                "id": SELF,
                "name": name,
                "ip": ip,
                "port": int(port),
                "url": url,
                "need_pw": bool(need_pw),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        with self._lock:
            self._packet = data

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="yun-announce", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def _loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            while self._running:
                with self._lock:
                    data = self._packet
                if data:
                    for target in (("255.255.255.255", PORT), ("127.0.0.1", PORT)):
                        try:
                            sock.sendto(data, target)
                        except OSError:
                            pass
                for _ in range(20):
                    if not self._running:
                        break
                    time.sleep(0.1)
        finally:
            sock.close()


class HostBrowser:
    def __init__(self):
        self._running = False
        self._thread = None
        self._lock = threading.Lock()
        self._hosts = {}
        self._sock = None

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="yun-browse", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        sock = self._sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def snapshot(self) -> list:
        now = time.time()
        with self._lock:
            dead = [key for key, row in self._hosts.items() if now - row["seen"] > 6]
            for key in dead:
                self._hosts.pop(key, None)
            rows = [dict(row) for row in self._hosts.values()]
        rows.sort(key=lambda row: (row.get("name") or "", row.get("ip") or ""))
        for row in rows:
            row.pop("seen", None)
        return rows

    def _loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", PORT))
            sock.settimeout(1.0)
            self._sock = sock
            while self._running:
                try:
                    data, _addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                self._take(data)
        except OSError:
            log.exception("主机列表端口打不开")
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _take(self, data: bytes):
        try:
            msg = json.loads(data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError, TypeError):
            return
        if not isinstance(msg, dict) or msg.get("k") != "yun-host":
            return
        if str(msg.get("id") or "") == SELF:
            return
        url = str(msg.get("url") or "")
        ip = str(msg.get("ip") or "")
        if not url or ip in ("", "127.0.0.1", "localhost"):
            return
        try:
            port = int(msg.get("port") or 0)
        except (TypeError, ValueError):
            return
        if port <= 0:
            return
        key = str(msg.get("id") or f"{ip}:{port}")
        with self._lock:
            self._hosts[key] = {
                "id": key,
                "name": str(msg.get("name") or ip)[:40],
                "ip": ip,
                "port": port,
                "url": url,
                "need_pw": bool(msg.get("need_pw")),
                "seen": time.time(),
            }
