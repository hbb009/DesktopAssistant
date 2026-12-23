# -*- coding: utf-8 -*-
"""本机落盘：接收页面保存请求，原子更新同目录的 data.json。"""
import hashlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data.json"
INDEX = ROOT / "index.html"
HOST = "127.0.0.1"
PORT = 8791
MAX_BYTES = 2 * 1024 * 1024


DATA_LOCK = threading.Lock()


def etag(raw):
    return '"' + hashlib.sha256(raw).hexdigest() + '"'


def write_data(raw):
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("units"), list) or len(value["units"]) < 2:
        raise ValueError("invalid currency data")
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    tmp = DATA.with_suffix(".json.tmp")
    payload = text.encode("utf-8")
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, DATA)
    finally:
        tmp.unlink(missing_ok=True)
    return etag(payload)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def parse_request(self):
        if not super().parse_request():
            return False
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") or (
                self.headers.get("Origin") not in (None, "http://" + host)):
            self.send_error(403)
            return False
        return True

    def _send(self, status, body, mime, tag=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if tag:
            self.send_header("ETag", tag)
        if status >= 400:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        if data and self.command != "HEAD":
            self.wfile.write(data)

    def do_OPTIONS(self):
        self._send(204, b"", "text/plain; charset=utf-8")

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/mountains.webp":
            self._send(200, (ROOT / "mountains.webp").read_bytes(), "image/webp")
            return
        if path == "/data.json":
            if not DATA.is_file():
                self._send(404, b"", "application/json; charset=utf-8")
                return
            with DATA_LOCK:
                raw = DATA.read_bytes()
            self._send(200, raw, "application/json; charset=utf-8", etag(raw))
            return
        if path == "/health":
            self._send(200, b'{"ok":true,"app":"currency"}', "application/json; charset=utf-8")
            return
        self._send(404, b"", "text/plain; charset=utf-8")

    def do_PUT(self):
        path = urlsplit(self.path).path
        if path != "/data.json" or self.headers.get("X-Currency") != "1":
            self._send(403, b"", "text/plain; charset=utf-8")
            return
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) == 0 or int(length) > MAX_BYTES:
            self._send(413, b"", "text/plain; charset=utf-8")
            return
        raw = self.rfile.read(int(length))
        try:
            with DATA_LOCK:
                expected = self.headers.get("If-Match")
                if expected and (not DATA.exists() or etag(DATA.read_bytes()) != expected):
                    self._send(412, b"", "text/plain")
                    return
                if self.headers.get("If-None-Match") == "*" and DATA.exists():
                    self._send(412, b"", "text/plain")
                    return
                tag = write_data(raw)
        except (ValueError, RecursionError):
            self._send(400, b"", "text/plain; charset=utf-8")
            return
        except OSError:
            self._send(500, b"", "text/plain")
            return
        self._send(204, b"", "text/plain; charset=utf-8", tag)


def already_running():
    try:
        with urlopen("http://127.0.0.1:%s/health" % PORT, timeout=0.4) as res:
            return b'"app":"currency"' in res.read()
    except Exception:
        return False


def main():
    if already_running():
        return
    try:
        httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        if already_running():
            return
        sys.exit("127.0.0.1:8791 已被占用，数据写不进 data.json。")
    print("换算与物品  http://127.0.0.1:%s/" % PORT)
    print("数据文件  " + str(DATA))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
