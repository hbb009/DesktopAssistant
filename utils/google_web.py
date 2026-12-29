"""Google 翻译网页。只使用本程序创建的临时浏览器，不连接用户的标签页。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

_LIMIT = 4400
_READ = r"""(() => {
  if (location.origin !== 'https://translate.google.com') return {host:location.hostname};
  const source = document.querySelector('textarea[aria-label="Source text"],textarea.er8xn,textarea');
  const visible = n => n.getClientRects().length && n.innerText.trim();
  const result = [...document.querySelectorAll('span.ryNqvb')].filter(visible);
  let output = '';
  if (result.length) {
    const box = result[0].closest('[jsname="W297wb"],.J0lOec');
    output = box && result.every(n=>box.contains(n)) ? box.innerText :
      result.map(n=>n.innerText).join(' ');
  } else {
    const box = [...document.querySelectorAll('[jsname="W297wb"],.J0lOec')].find(visible);
    if (box) output = box.innerText;
  }
  return {source:source?.value, output:output.trim(), host:location.hostname};
})()"""


def _browsers():
    for relative in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(var)
            if root and (Path(root) / relative).is_file():
                yield str(Path(root) / relative)


class _Browser:
    def __init__(self, cancelled):
        self.cancelled = cancelled
        self.seq = 0
        self.proc = self.ws = self.profile = None

    def _check(self):
        if self.cancelled():
            raise InterruptedError("已取消翻译")

    def _call(self, method, **params):
        self.seq += 1
        self.ws.send(json.dumps(dict(id=self.seq, method=method, params=params)))
        while True:
            self._check()
            if time.monotonic() >= self.deadline:
                raise TimeoutError
            try:
                message = json.loads(self.ws.recv(timeout=0.25))
            except TimeoutError:
                continue
            if message.get("id") == self.seq:
                if "error" in message:
                    raise RuntimeError("浏览器无法执行网页操作")
                return message["result"]

    def _start(self, exe):
        from websockets.sync.client import connect

        self.profile = tempfile.TemporaryDirectory(prefix="da_translate_", ignore_cleanup_errors=True)
        self.proc = subprocess.Popen([
            exe, "--headless=new", "--disable-gpu", "--no-first-run",
            "--no-default-browser-check", "--disable-background-networking",
            "--disable-extensions", "--remote-debugging-port=0",
            "--user-data-dir=" + self.profile.name, "about:blank",
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
           creationflags=subprocess.CREATE_NO_WINDOW)
        self.deadline = time.monotonic() + 6
        marker = Path(self.profile.name) / "DevToolsActivePort"
        local = build_opener(ProxyHandler({}))
        while time.monotonic() < self.deadline and self.proc.poll() is None:
            self._check()
            try:
                port = int(marker.read_text().splitlines()[0])
                with local.open(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
                    tabs = json.load(response)
                page = next(t for t in tabs if t.get("type") == "page" and t["url"] == "about:blank")
            except (OSError, ValueError, StopIteration, IndexError):
                time.sleep(.08)
                continue
            address = f"ws://127.0.0.1:{port}/devtools/page/{page['id']}"
            self.ws = connect(address, open_timeout=2, close_timeout=1)
            self._call("Runtime.evaluate", expression="document.readyState")
            return
        raise TimeoutError

    def open(self):
        for exe in _browsers():
            self._check()
            try:
                self._start(exe)
                return
            except InterruptedError:
                raise
            except ImportError:
                raise RuntimeError("缺少 websockets 依赖，请更新程序依赖。") from None
            except Exception:
                self.close()
        raise RuntimeError("后台浏览器启动失败，请检查 Chrome 或 Edge，或切换本地翻译。")

    def close(self):
        if self.ws is not None:
            try:
                self.ws.send('{"id":0,"method":"Browser.close"}')
                self.ws.close()
            except Exception:
                pass
            self.ws = None
        if self.proc:
            try:
                self.proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            self.proc = None
        if self.profile:
            self.profile.cleanup()
            self.profile = None

    def translate(self, source, direction):
        self._check()
        sl, tl = ("zh-CN", "en") if direction == "zh-en" else ("en", "zh-CN")
        query = urlencode(dict(sl=sl, tl=tl, hl="en", op="translate", text=source))
        self.deadline = time.monotonic() + 20
        status = self._call("Page.navigate", url="https://translate.google.com/?" + query)
        if status.get("errorText"):
            raise RuntimeError("无法连接 Google 翻译，请检查网络或切换本地翻译。")
        last = None
        while time.monotonic() < self.deadline:
            self._check()
            time.sleep(.2)
            data = self._call("Runtime.evaluate", expression=_READ, returnByValue=True)
            value = data.get("result", {}).get("value") or {}
            if value.get("host") in ("consent.google.com", "www.google.com", "accounts.google.com"):
                raise RuntimeError("Google 网页要求确认或验证，未写入译文，请切换本地翻译。")
            output = value.get("output", "")
            if value.get("source", "").strip() == source and output and output not in ("Translating...", "Translating…"):
                if output == last:
                    return output
                last = output
            else:
                last = None
        raise TimeoutError


def _chunks(text):
    # Google 网页限制按 UTF-16 单元保守计算。优先在句末切分。
    while len(text) > _LIMIT or len(text.encode("utf-16-le")) > _LIMIT * 2:
        end = _LIMIT
        if not text[:end].isascii():
            end = len(text[:end].encode("utf-16-le")[:_LIMIT * 2].decode("utf-16-le", "ignore"))
        boundary = max(text.rfind(ch, end // 2, end) for ch in "。！？.!?；; ")
        cut = boundary + 1 if boundary >= 0 else end
        yield text[:cut]
        text = text[cut:]
    if text:
        yield text


def translate_batch(texts, direction, cancelled=lambda: False):
    """保留空行和缩进。同批去重，网页合并行时逐条重译，禁止错位回填。"""
    parts, unique = [], {}
    for text in texts:
        row = []
        for line in re.split(r"([\r\n]+)", text):
            for part in _chunks(line):
                body = part.strip()
                if not body:
                    row.append((part, "", ""))
                    continue
                row.append((part[:len(part)-len(part.lstrip())], body, part[len(part.rstrip()):]))
                unique[body] = None
        parts.append(row)
    if not unique:
        return list(texts)

    browser = _Browser(cancelled)

    def run(group):
        translated = browser.translate("\n".join(group), direction).splitlines()
        if len(translated) != len(group) or not all(s.strip() for s in translated):
            if len(group) == 1:
                raise RuntimeError("Google 返回的段落格式异常，已保留原文。")
            for item in group:
                run([item])
            return
        for key, value in zip(group, translated):
            unique[key] = value.strip()

    try:
        browser.open()
        group, size = [], 0
        for source in unique:
            length = len(source.encode("utf-16-le")) // 2
            if group and size + length > _LIMIT:
                run(group)
                group, size = [], 0
            group.append(source)
            size += length + 1
        run(group)
    except TimeoutError:
        raise RuntimeError("Google 翻译网页超时，未替换原文。可重试或选用本地翻译。") from None
    except (RuntimeError, InterruptedError):
        raise
    except Exception:
        raise RuntimeError("Google 翻译网页不可用，已保留原文。") from None
    finally:
        browser.close()
    return ["".join(a + (unique[k] if k else "") + b for a, k, b in row) for row in parts]

