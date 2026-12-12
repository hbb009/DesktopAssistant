# utils/marks_store.py — 网站收藏夹的书签树。不导入 PyQt。
from __future__ import annotations

import json
import os
import re
import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit

from utils.logger import get_logger

log = get_logger(__name__)

SCHEMA = 1
MAX_BOOKMARKS = 8000
MAX_FOLDERS = 800
MAX_DEPTH = 30
IMPORT_MAX_BYTES = 32 * 1024 * 1024
NOTE_MAX = 4000
TITLE_FOLDER = 80
TITLE_BOOKMARK = 200
URL_MAX = 2048
MANY_HINT = 5000

_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*$")
_ID_RE = re.compile(r"^[0-9a-f]{8,32}$")
_PERSIST = ("id", "parent", "order", "kind", "title", "url", "note", "created", "updated")
_CHROME_ROOTS = ("bookmark_bar", "other", "synced", "mobile")
_CHROME_ROOT_TITLE = {
    "bookmark_bar": "书签栏",
    "other": "其他书签",
    "synced": "同步的书签",
    "mobile": "移动设备书签",
}


def marks_path() -> str:
    from utils.app_paths import userdata_dir
    return os.path.join(userdata_dir(), "marks.json")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def host_title(url: str) -> str:
    host = (url or "").split("://", 1)[-1].split("/")[0].split("?")[0]
    if host.lower().startswith("www."):
        host = host[4:]
    return host or url


def normalize_http_url(raw: str) -> str:
    """返回可保存的 http(s) 网址；不能用则返回空字符串。

    先认 scheme，再决定是否补 https://。javascript: 和 data: 没有 ://，
    若先补前缀就会变成看起来合法的 https 网址。
    """
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not text or len(text) > URL_MAX:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in text):
        return ""
    colon = text.find(":")
    if colon > 0 and _SCHEME_RE.match(text[:colon]):
        if text[:colon].lower() not in ("http", "https"):
            return ""
    else:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return ""
    if parts.username or parts.password or not host:
        return ""
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        return ""
    host = host.lower()
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = "%s:%s" % (host, port)
    else:
        netloc = host
    return urlunsplit((scheme, netloc, parts.path, parts.query, parts.fragment))


def url_key(url: str) -> str:
    """同一文件夹里用来认重复的键。丢掉 fragment 和默认端口。"""
    norm = normalize_http_url(url)
    if not norm:
        return ""
    try:
        parts = urlsplit(norm)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = "%s:%s" % (host, port)
    else:
        netloc = host
    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/")
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def _scheme_label(raw: str) -> str:
    text = (raw or "").strip()
    colon = text.find(":")
    if colon > 0 and _SCHEME_RE.match(text[:colon]):
        return text[:colon].lower()
    return "无协议"


def _fail_reason(raw: str) -> str:
    return "不是 http 网址（%s）" % _scheme_label(raw)


def _now() -> int:
    return int(time.time())


def _clip(text: str, limit: int) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return text[:limit]


def import_status_line(
    *,
    mode: str,
    wrapper: str,
    added: int,
    skipped: int,
    failed: int,
    folders_new: int,
    capped: bool,
    empty: bool,
) -> str:
    """导入结果的那一行。空文件只有这一句，不再另写一套。"""
    if empty:
        return "加入 0，跳过 0，失败 0。文件里没有收藏。"
    body = "加入 %d，跳过 %d，失败 %d" % (added, skipped, failed)
    if folders_new:
        body += "，新建文件夹 %d" % folders_new
    body += "。"
    if mode == "replace":
        body = "已替换全部：" + body
    elif mode == "new_folder" and wrapper:
        body = "已放入「%s」：" % wrapper + body
    if capped:
        body += "已到上限，后面的没有再读。"
    return body


@dataclass
class InNode:
    kind: str
    title: str
    url: str = ""
    note: str = ""
    created: int | None = None
    id: str = ""
    children: list = field(default_factory=list)


@dataclass
class ParseResult:
    ok: bool
    error: str = ""
    items: list = field(default_factory=list)
    skipped: int = 0
    failed: int = 0
    reasons: list = field(default_factory=list)
    capped: bool = False

    @property
    def has_nodes(self) -> bool:
        return bool(self.items)


@dataclass
class CommitResult:
    added: int = 0
    skipped: int = 0
    failed: int = 0
    folders_new: int = 0
    reasons: list = field(default_factory=list)
    capped: bool = False
    empty: bool = False
    wrapper: str = ""
    mode: str = "into_current"
    wrote: bool = False


class _FailBag:
    def __init__(self):
        self.failed = 0
        self.reasons = []
        self.capped = False

    def add(self, reason: str, n: int = 1):
        self.failed += n
        if reason and len(self.reasons) < 6:
            self.reasons.append(reason)


def _count_bookmarks(node: InNode) -> int:
    if node.kind == "bookmark":
        return 1
    return sum(_count_bookmarks(ch) for ch in node.children)


def _snap_bookmark_count(item: dict) -> int:
    if not isinstance(item, dict):
        return 0
    if item.get("kind") == "bookmark":
        return 1
    return sum(_snap_bookmark_count(child) for child in (item.get("children") or []))


def _drop_empty_folders(items: list) -> list:
    """没有网址的文件夹不保留。链接仍是链接，里面有网址的目录仍是目录。"""
    kept = []
    for item in items:
        if item.kind != "folder":
            kept.append(item)
            continue
        item.children = _drop_empty_folders(list(item.children))
        if item.children:
            kept.append(item)
    return kept


class _NetscapeParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = [InNode("folder", "")]
        self.pending = None
        self.buf = []
        self.mode = ""
        self.href = ""
        self.add_date = None
        self.skip_depth = 0
        self.last_bm = None
        self.saw_dl = False
        self.saw_h3 = False
        self.saw_a = False
        self.saw_doctype = False
        self.skipped = 0
        self.bag = _FailBag()
        self._bookmarks = 0
        self._folders = 0
        self.broken = False

    def handle_decl(self, decl):
        if "netscape-bookmark-file-1" in (decl or "").lower():
            self.saw_doctype = True

    def handle_starttag(self, tag, attrs):
        if self.broken:
            return
        if tag in ("script", "style"):
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        attr = {k.lower(): v for k, v in attrs}
        if tag == "hr":
            self.skipped += 1
            return
        if tag == "dl":
            self.saw_dl = True
            if self.pending is not None:
                self.stack.append(self.pending)
                self.pending = None
            return
        if tag == "h3":
            self.mode = "h3"
            self.buf = []
            self.add_date = _int_or_none(attr.get("add_date"))
            return
        if tag == "a":
            self.mode = "a"
            self.buf = []
            self.href = attr.get("href") or ""
            self.add_date = _int_or_none(attr.get("add_date"))
            if self.href:
                self.saw_a = True
            return
        if tag == "dd":
            self.mode = "dd"
            self.buf = []

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth or self.broken:
            return
        if self.mode == "dd" and tag != "dd":
            self._close_dd()
            self.mode = ""
        if tag == "h3":
            self._close_h3()
        elif tag == "a":
            self._close_a()
        elif tag == "dd":
            self._close_dd()
        elif tag == "dl":
            if len(self.stack) > 1:
                self.stack.pop()
            self.pending = None
        self.mode = ""

    def handle_data(self, data):
        if self.skip_depth or self.broken or not self.mode:
            return
        self.buf.append(data)

    def close(self):
        if self.mode == "dd":
            self._close_dd()
            self.mode = ""
        super().close()

    def _close_h3(self):
        self.saw_h3 = True
        title = _clip("".join(self.buf), TITLE_FOLDER)
        self.pending = None
        if not title:
            return
        if len(self.stack) > MAX_DEPTH or self._folders >= MAX_FOLDERS:
            self.bag.capped = True
            self.bag.add("已到文件夹上限")
            return
        node = InNode("folder", title, created=self.add_date)
        self.stack[-1].children.append(node)
        self.pending = node
        self._folders += 1

    def _close_a(self):
        href = self.href
        title = _clip("".join(self.buf), TITLE_BOOKMARK)
        self.href = ""
        if not href:
            return
        if self._bookmarks >= MAX_BOOKMARKS:
            self.bag.capped = True
            self.bag.add("已到 8000 条上限")
            return
        url = normalize_http_url(href)
        if not url:
            self.bag.add(_fail_reason(href))
            return
        if not title:
            title = _clip(host_title(url), TITLE_BOOKMARK)
        node = InNode("bookmark", title, url=url, created=self.add_date)
        self.stack[-1].children.append(node)
        self.last_bm = node
        self._bookmarks += 1

    def _close_dd(self):
        if self.last_bm is None:
            return
        note = _clip("".join(self.buf), NOTE_MAX)
        if note:
            self.last_bm.note = note

    def recognized(self) -> bool:
        return self.saw_doctype or (self.saw_dl and (self.saw_h3 or self.saw_a))


def _int_or_none(raw):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    if value < 0 or value > 4_000_000_000:
        return None
    return value


def _decode_bytes(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gb18030", errors="replace")


def _sniff(text: str) -> str:
    body = (text or "").lstrip("\ufeff").lstrip()
    if body.startswith("{"):
        return "json"
    if body.startswith("<"):
        return "html"
    return ""


def parse_html(text: str) -> ParseResult:
    parser = _NetscapeParser()
    try:
        step = 65536
        for i in range(0, len(text), step):
            parser.feed(text[i:i + step])
        parser.close()
    except Exception:
        log.warning("书签 HTML 后半段无法解析", exc_info=True)
        if not parser.stack[0].children and parser.pending is None:
            return ParseResult(False, "format")
        parser.bag.add("文件后半段无法解析")
        parser.broken = True
    if not parser.recognized():
        return ParseResult(False, "format")
    return ParseResult(
        True, "", _drop_empty_folders(list(parser.stack[0].children)), parser.skipped,
        parser.bag.failed, list(parser.bag.reasons), parser.bag.capped,
    )


def _flatten_folders(items):
    found = []
    for node in items:
        found.append(node)
        if node.children:
            found.extend(_flatten_folders(node.children))
    return found


def _native_tree(nodes: list) -> ParseResult:
    bag = _FailBag()
    raw = []
    for item in nodes:
        if not isinstance(item, dict):
            bag.add("条目不是对象")
            continue
        kind = item.get("kind")
        if kind not in ("folder", "bookmark"):
            bag.add("不认识的条目")
            continue
        title = _clip(str(item.get("title") or ""), TITLE_FOLDER if kind == "folder" else TITLE_BOOKMARK)
        note = ""
        url = ""
        if kind == "folder":
            if not title:
                bag.add("文件夹没有名称")
                continue
        else:
            url = normalize_http_url(str(item.get("url") or ""))
            if not url:
                bag.add(_fail_reason(str(item.get("url") or "")))
                continue
            if not title:
                title = _clip(host_title(url), TITLE_BOOKMARK)
            note = _clip(str(item.get("note") or ""), NOTE_MAX)
        ident = str(item.get("id") or "").strip().lower()
        if not _ID_RE.match(ident):
            ident = ""
        parent = str(item.get("parent") or "")
        raw.append({
            "id": ident,
            "parent": parent,
            "order": _int_or_none(item.get("order")) or 0,
            "kind": kind,
            "title": title,
            "url": url,
            "note": note,
            "created": _int_or_none(item.get("created")),
        })
    by_id = {}
    for row in raw:
        if row["id"] and row["id"] in by_id:
            row["id"] = ""
        if not row["id"]:
            row["id"] = new_id()
        by_id[row["id"]] = row
    roots = []
    child_map = {row["id"]: [] for row in raw}
    for row in raw:
        parent = row["parent"]
        owner = by_id.get(parent)
        if parent and owner and owner["kind"] == "folder" and parent != row["id"]:
            child_map[parent].append(row)
        else:
            roots.append(row)
    for kids in child_map.values():
        kids.sort(key=lambda r: (r["order"], r["id"]))
    roots.sort(key=lambda r: (r["order"], r["id"]))

    def build(row, depth, stack):
        if row["id"] in stack:
            bag.add("文件夹成环")
            return None
        node = InNode(row["kind"], row["title"], row["url"], row["note"], row["created"], row["id"])
        if row["kind"] != "folder":
            return node
        if depth > MAX_DEPTH:
            bag.capped = True
            bag.add("超过文件夹深度")
            return None
        for kid in child_map.get(row["id"], []):
            built = build(kid, depth + 1, stack | {row["id"]})
            if built is not None:
                node.children.append(built)
        return node

    items = []
    bookmarks = 0
    folders = 0
    for row in roots:
        built = build(row, 1, set())
        if built is None:
            continue
        extra_b = _count_bookmarks(built)
        extra_f = 1 if built.kind == "folder" else 0
        extra_f += sum(1 for n in _flatten_folders(built.children) if n.kind == "folder")
        if bookmarks + extra_b > MAX_BOOKMARKS or folders + extra_f > MAX_FOLDERS:
            bag.capped = True
            bag.add("已到上限")
            bag.failed += extra_b
            continue
        items.append(built)
        bookmarks += extra_b
        folders += extra_f
    return ParseResult(
        True, "", _drop_empty_folders(items), 0, bag.failed, list(bag.reasons), bag.capped,
    )


def _chrome_node(obj, bag: _FailBag, depth: int) -> InNode | None:
    if not isinstance(obj, dict):
        bag.add("条目不是对象")
        return None
    kind = obj.get("type")
    if kind == "folder":
        title = _clip(str(obj.get("name") or ""), TITLE_FOLDER)
        if not title:
            title = "未命名文件夹"
        if depth > MAX_DEPTH:
            bag.capped = True
            bag.add("超过文件夹深度")
            return None
        node = InNode("folder", title)
        children = obj.get("children")
        if isinstance(children, list):
            for child in children:
                built = _chrome_node(child, bag, depth + 1)
                if built is not None:
                    node.children.append(built)
        return node
    if kind == "url":
        url = normalize_http_url(str(obj.get("url") or ""))
        if not url:
            bag.add(_fail_reason(str(obj.get("url") or "")))
            return None
        title = _clip(str(obj.get("name") or ""), TITLE_BOOKMARK) or _clip(host_title(url), TITLE_BOOKMARK)
        return InNode("bookmark", title, url=url)
    bag.add("不认识的书签类型")
    return None


def _chrome_tree(obj: dict) -> ParseResult:
    bag = _FailBag()
    roots = obj.get("roots")
    if not isinstance(roots, dict):
        return ParseResult(False, "format")
    keys = [k for k in _CHROME_ROOTS if k in roots]
    keys.extend(k for k in roots if k not in keys)
    items = []
    for key in keys:
        root = roots.get(key)
        if not isinstance(root, dict):
            continue
        name = _clip(str(root.get("name") or ""), TITLE_FOLDER) or _CHROME_ROOT_TITLE.get(key, "书签")
        node = InNode("folder", name)
        children = root.get("children")
        if isinstance(children, list):
            for child in children:
                built = _chrome_node(child, bag, 2)
                if built is not None:
                    node.children.append(built)
        items.append(node)
    if not items and bag.failed == 0:
        return ParseResult(False, "format")
    return ParseResult(
        True, "", _drop_empty_folders(items), 0, bag.failed, list(bag.reasons), bag.capped,
    )


def parse_import_text(text: str) -> ParseResult:
    kind = _sniff(text)
    if kind == "html":
        return parse_html(text)
    if kind != "json":
        return ParseResult(False, "format")
    try:
        obj = json.loads(text.lstrip("\ufeff"))
    except json.JSONDecodeError:
        return ParseResult(False, "format")
    if not isinstance(obj, dict):
        return ParseResult(False, "format")
    schema = obj.get("schema")
    nodes = obj.get("nodes")
    if schema == SCHEMA and isinstance(nodes, list):
        return _native_tree(nodes)
    if isinstance(nodes, list) and "roots" not in obj and schema in (None, SCHEMA):
        return _native_tree(nodes)
    if isinstance(obj.get("roots"), dict):
        return _chrome_tree(obj)
    if isinstance(nodes, list):
        return _native_tree(nodes)
    return ParseResult(False, "format")


def read_import_file(path: str, max_bytes: int = IMPORT_MAX_BYTES) -> ParseResult:
    try:
        size = os.path.getsize(path)
    except OSError:
        log.exception("读取收藏文件失败")
        return ParseResult(False, "read")
    if size > max_bytes:
        return ParseResult(False, "too_big")
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        log.exception("读取收藏文件失败")
        return ParseResult(False, "read")
    return parse_import_text(_decode_bytes(data))


def _bookmark_keys(items, found: set) -> None:
    for node in items:
        if node.kind == "bookmark":
            found.add(url_key(node.url))
        else:
            _bookmark_keys(node.children, found)


def _folder_index(items, prefix: tuple, table: dict) -> None:
    for node in items:
        if node.kind != "folder":
            continue
        path = prefix + (node.title,)
        table[path] = node
        _folder_index(node.children, path, table)


def _ensure_folder(items, table: dict, path: tuple):
    if not path:
        return None
    found = table.get(path)
    if found is not None:
        return found
    parent = _ensure_folder(items, table, path[:-1]) if len(path) > 1 else None
    node = InNode("folder", path[-1])
    if parent is None:
        items.append(node)
    else:
        parent.children.append(node)
    table[path] = node
    return node


def _graft_missing(base_items, extra_items) -> None:
    """把另一份 Chrome 书签里还没有的网址按原目录补进来。"""
    known = set()
    _bookmark_keys(base_items, known)
    table = {}
    _folder_index(base_items, (), table)

    def absorb(nodes, prefix: tuple) -> None:
        for node in nodes:
            if node.kind == "folder":
                absorb(node.children, prefix + (node.title,))
                continue
            key = url_key(node.url)
            if not key or key in known:
                continue
            known.add(key)
            if prefix:
                parent = _ensure_folder(base_items, table, prefix)
                parent.children.append(node)
            else:
                base_items.append(node)

    absorb(extra_items, ())


def _merge_chrome_parses(parts: list) -> ParseResult:
    ranked = sorted(
        parts,
        key=lambda part: sum(_count_bookmarks(node) for node in part.items),
        reverse=True,
    )
    items = deepcopy(ranked[0].items)
    failed = 0
    reasons = []
    capped = False
    for part in ranked:
        failed += part.failed
        capped = capped or part.capped
        for reason in part.reasons:
            if reason not in reasons and len(reasons) < 6:
                reasons.append(reason)
    for part in ranked[1:]:
        _graft_missing(items, part.items)
    return ParseResult(True, "", _drop_empty_folders(items), 0, failed, reasons, capped)


_CHROME_STORE_NAMES = ("AccountBookmarks", "Bookmarks")


def read_chrome_profile(profile_dir: str) -> ParseResult:
    """读一个 Chrome 用户目录。登录后的全量在 AccountBookmarks，本机剩余的在 Bookmarks。"""
    if not profile_dir or not os.path.isdir(profile_dir):
        return ParseResult(False, "chrome_missing")
    parts = []
    found = False
    for filename in _CHROME_STORE_NAMES:
        path = os.path.join(profile_dir, filename)
        if not os.path.isfile(path):
            continue
        found = True
        parsed = read_import_file(path)
        if parsed.error == "too_big":
            return parsed
        if parsed.ok:
            parts.append(parsed)
    if not found:
        backup = os.path.join(profile_dir, "Bookmarks.bak")
        if os.path.isfile(backup):
            return read_import_file(backup)
        return ParseResult(False, "chrome_missing")
    usable = [part for part in parts if part.has_nodes or part.failed]
    if not usable:
        return parts[0] if parts else ParseResult(False, "format")
    if len(usable) == 1:
        return usable[0]
    return _merge_chrome_parses(usable)


def chrome_profile_dirs() -> list[str]:
    local = os.environ.get("LOCALAPPDATA") or ""
    root = os.path.join(local, "Google", "Chrome", "User Data")
    if not local or not os.path.isdir(root):
        return []
    names = []
    last = ""
    state_path = os.path.join(root, "Local State")
    if os.path.isfile(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as handle:
                state = json.load(handle)
            profile = state.get("profile") if isinstance(state, dict) else {}
            if not isinstance(profile, dict):
                profile = {}
            info = profile.get("info_cache") if isinstance(profile.get("info_cache"), dict) else {}
            names = [str(key) for key in info.keys()]
            last = str(profile.get("last_used") or "")
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            log.exception("读取 Chrome 配置失败")
            names = []
    if "Default" not in names and os.path.isdir(os.path.join(root, "Default")):
        names.insert(0, "Default")
    ordered = []
    if last and last in names:
        ordered.append(last)
    if "Default" in names and "Default" not in ordered:
        ordered.append("Default")
    for name in names:
        if name not in ordered:
            ordered.append(name)
    folders = []
    for name in ordered:
        folder = os.path.join(root, name)
        if os.path.isdir(folder):
            folders.append(folder)
    return folders


def read_installed_chrome() -> ParseResult:
    """读取本机正在用的 Chrome 书签。账号书签和本机书签合并，同一网址只留一份。"""
    folders = chrome_profile_dirs()
    if not folders:
        return ParseResult(False, "chrome_missing")
    last_error = "chrome_missing"
    for folder in folders:
        parsed = read_chrome_profile(folder)
        if parsed.error == "too_big":
            return parsed
        if parsed.ok and parsed.has_nodes:
            return parsed
        if parsed.error:
            last_error = parsed.error
    return ParseResult(False, last_error)


class MarksStore:
    def __init__(self, path: str | None = None):
        self.path = path or marks_path()
        self.nodes: dict[str, dict] = {}
        self.kids: dict[str, list] = {"": []}
        self.loaded = False
        self.on_disk = False
        self.dirty_note = False
        self._undo = None

    def load(self) -> None:
        self._read(quarantine=True)
        self.loaded = True

    def reload(self) -> None:
        """丢掉内存、撤销和脏备注，再读现在的文件。缺文件则空库，不创建。"""
        self._undo = None
        self.dirty_note = False
        self.nodes = {}
        self.kids = {"": []}
        self.on_disk = False
        self._read(quarantine=True)
        self.loaded = True

    def bookmark_count(self) -> int:
        return sum(1 for n in self.nodes.values() if n["kind"] == "bookmark")

    def folder_count(self) -> int:
        return sum(1 for n in self.nodes.values() if n["kind"] == "folder")

    def folder_ids(self) -> set:
        return {i for i, n in self.nodes.items() if n["kind"] == "folder"}

    def get(self, ident: str) -> dict | None:
        node = self.nodes.get(ident)
        return dict(node) if node else None

    def child_folders(self, parent: str) -> list[dict]:
        return [self.nodes[i] for i in self.kids.get(parent, []) if self.nodes[i]["kind"] == "folder"]

    def direct_bookmarks(self, parent: str) -> list[dict]:
        return [self._public(self.nodes[i]) for i in self.kids.get(parent, []) if self.nodes[i]["kind"] == "bookmark"]

    def search(self, query: str) -> list[dict]:
        needle = (query or "").strip().lower()
        if not needle:
            return []
        out = []
        for ident in self._bookmark_ids():
            node = self.nodes[ident]
            if needle not in node.get("_blob", ""):
                continue
            row = self._public(node)
            row["path"] = self.folder_path(node["parent"])
            out.append(row)
        return out

    def folder_path(self, folder_id: str) -> str:
        names = []
        seen = set()
        current = folder_id
        while current and current not in seen:
            seen.add(current)
            node = self.nodes.get(current)
            if not node or node["kind"] != "folder":
                break
            names.append(node["title"])
            current = node["parent"]
        names.reverse()
        return " / ".join(names)

    def subtree_counts(self, folder_id: str) -> tuple[int, int]:
        bookmarks = 0
        folders = 0
        stack = list(self.kids.get(folder_id, []))
        while stack:
            ident = stack.pop()
            node = self.nodes.get(ident)
            if not node:
                continue
            if node["kind"] == "folder":
                folders += 1
                stack.extend(self.kids.get(ident, []))
            else:
                bookmarks += 1
        return bookmarks, folders

    def can_undo(self) -> bool:
        return self._undo is not None

    def undo(self) -> bool:
        if self._undo is None:
            return False
        nodes, kids = self._undo
        self._undo = None
        self.nodes = nodes
        self.kids = kids
        self.dirty_note = False
        self._write()
        return True

    def add_bookmark(self, parent: str, title: str, url: str, note: str = "") -> dict:
        parent = self._folder_parent(parent)
        clean = normalize_http_url(url)
        if not clean:
            raise ValueError("只接受 http 和 https 网址。")
        if self._has_key(parent, url_key(clean)):
            raise ValueError("这个文件夹里已经有了。")
        if self.bookmark_count() >= MAX_BOOKMARKS:
            raise ValueError("已经到 8000 条上限。")
        self._push_undo()
        name = _clip(title, TITLE_BOOKMARK) or _clip(host_title(clean), TITLE_BOOKMARK)
        node = self._make("bookmark", parent, name, clean, _clip(note, NOTE_MAX))
        self._append(parent, node)
        self._write()
        return self._public(node)

    def add_folder(self, parent: str, title: str) -> dict:
        parent = self._folder_parent(parent)
        name = _clip(title, TITLE_FOLDER)
        if not name:
            raise ValueError("显示名称不能为空。")
        if self.folder_count() >= MAX_FOLDERS:
            raise ValueError("已经到 800 个文件夹上限。")
        if self._depth(parent) >= MAX_DEPTH:
            raise ValueError("文件夹层数已经到上限。")
        name = self._unique_title(parent, name)
        self._push_undo()
        node = self._make("folder", parent, name, "", "")
        self._append(parent, node)
        self._write()
        return self._public(node)

    def rename(self, ident: str, title: str) -> None:
        node = self.nodes.get(ident)
        if not node:
            raise ValueError("找不到这一项。")
        limit = TITLE_FOLDER if node["kind"] == "folder" else TITLE_BOOKMARK
        name = _clip(title, limit)
        if not name:
            raise ValueError("显示名称不能为空。")
        self._push_undo()
        node["title"] = name
        node["updated"] = _now()
        self._blob(node)
        self._write()

    def set_note(self, ident: str, note: str) -> None:
        node = self.nodes.get(ident)
        if not node or node["kind"] != "bookmark":
            return
        text = _clip(note, NOTE_MAX)
        if text == node.get("note", ""):
            return
        node["note"] = text
        node["updated"] = _now()
        self._blob(node)
        self.dirty_note = True

    def update_item(self, ident: str, title: str, url: str | None = None, note: str | None = None) -> bool:
        """改一项的名称，网址还可改地址和备注。一次调用只记一步撤销；没变化不写盘。"""
        node = self.nodes.get(ident)
        if not node:
            raise ValueError("找不到这一项。")
        if node["kind"] == "folder":
            name = _clip(title, TITLE_FOLDER)
            if not name:
                raise ValueError("显示名称不能为空。")
            if name == node["title"]:
                return False
            self._push_undo()
            node["title"] = name
            node["updated"] = _now()
            self._write()
            return True
        name = _clip(title, TITLE_BOOKMARK)
        if not name:
            raise ValueError("显示名称不能为空。")
        if url is None:
            clean = node.get("url") or ""
        else:
            clean = normalize_http_url(url)
            if not clean:
                raise ValueError("只接受 http 和 https 网址。")
        text = node.get("note") or "" if note is None else _clip(note, NOTE_MAX)
        old_url = node.get("url") or ""
        if url_key(clean) != url_key(old_url) and self._has_key(node.get("parent") or "", url_key(clean)):
            raise ValueError("这个文件夹里已经有了。")
        if name == node["title"] and clean == old_url and text == (node.get("note") or ""):
            return False
        self._push_undo()
        node["title"] = name
        node["url"] = clean
        node["note"] = text
        node["updated"] = _now()
        self._blob(node)
        self._write()
        return True

    def delete(self, ids: list[str]) -> None:
        targets = [i for i in ids if i in self.nodes]
        if not targets:
            return
        self._push_undo()
        for ident in targets:
            self._drop_tree(ident)
        self._write()

    def move(self, ids: list[str], parent: str, index: int | None = None) -> None:
        parent = self._folder_parent(parent)
        moving = [i for i in ids if i in self.nodes]
        if not moving:
            return
        for ident in moving:
            if self.nodes[ident]["kind"] == "folder" and not self._can_parent(ident, parent):
                raise ValueError("不能把文件夹放进自己里面。")
        self._push_undo()
        for ident in moving:
            self._detach(ident)
            node = self.nodes[ident]
            node["parent"] = parent
            node["updated"] = _now()
        kids = self.kids.setdefault(parent, [])
        at = len(kids) if index is None else max(0, min(index, len(kids)))
        for offset, ident in enumerate(moving):
            kids.insert(at + offset, ident)
        self._compact(parent)
        self._write()

    def paste_copies(self, parent: str, trees: list) -> tuple[int, int, int]:
        """把复制出来的目录和网址放进 parent。同一文件夹里的重复网址跳过。

        返回 (新增网址, 跳过, 新建文件夹)。没有变化时不写盘，也不占撤销。
        """
        parent = self._folder_parent(parent)
        before_nodes = deepcopy(self.nodes)
        before_kids = deepcopy(self.kids)
        added = 0
        skipped = 0
        folders_new = 0

        def place(items, folder: str) -> None:
            nonlocal added, skipped, folders_new
            for item in items or []:
                if not isinstance(item, dict):
                    skipped += 1
                    continue
                if item.get("kind") == "folder":
                    if self.folder_count() >= MAX_FOLDERS or self._depth(folder) >= MAX_DEPTH:
                        skipped += _snap_bookmark_count(item)
                        continue
                    title = self._unique_title(
                        folder, _clip(str(item.get("title") or ""), TITLE_FOLDER) or "未命名文件夹",
                    )
                    made = self._make("folder", folder, title, "", "")
                    self._append(folder, made)
                    folders_new += 1
                    place(item.get("children") or [], made["id"])
                    continue
                url = normalize_http_url(str(item.get("url") or ""))
                if not url or self._has_key(folder, url_key(url)) or self.bookmark_count() >= MAX_BOOKMARKS:
                    skipped += 1
                    continue
                title = _clip(str(item.get("title") or ""), TITLE_BOOKMARK) or _clip(host_title(url), TITLE_BOOKMARK)
                note = _clip(str(item.get("note") or ""), NOTE_MAX)
                self._append(folder, self._make("bookmark", folder, title, url, note))
                added += 1

        place(trees, parent)
        if self.nodes.keys() == before_nodes.keys():
            self.nodes = before_nodes
            self.kids = before_kids
            return 0, skipped, 0
        self._undo = (before_nodes, before_kids)
        self._write()
        return added, skipped, folders_new

    def reorder_bookmarks(self, parent: str, ordered_ids: list[str]) -> None:
        parent = parent if parent in self.nodes or parent == "" else ""
        current = [i for i in self.kids.get(parent, []) if self.nodes[i]["kind"] == "bookmark"]
        if ordered_ids == current:
            return
        if set(ordered_ids) != set(current):
            return
        self._push_undo()
        cursor = iter(ordered_ids)
        self.kids[parent] = [
            next(cursor) if self.nodes[i]["kind"] == "bookmark" else i
            for i in self.kids.get(parent, [])
        ]
        self._compact(parent)
        self._write()

    def import_boot_sites(self, sites, parent: str) -> CommitResult:
        items = []
        bag = _FailBag()
        for item in sites or []:
            if not isinstance(item, dict):
                bag.add("不是一条网站")
                continue
            url = normalize_http_url(str(item.get("url") or ""))
            if not url:
                bag.add(_fail_reason(str(item.get("url") or "")))
                continue
            title = _clip(str(item.get("name") or ""), TITLE_BOOKMARK) or _clip(host_title(url), TITLE_BOOKMARK)
            items.append(InNode("bookmark", title, url=url))
        if not items and bag.failed == 0:
            result = CommitResult(empty=True, mode="into_current")
            result.failed = 0
            return result
        parsed = ParseResult(True, "", items, 0, bag.failed, list(bag.reasons), bag.capped)
        return self.commit_import(parsed, "into_current", parent, "")

    def commit_import(self, parsed: ParseResult, mode: str, parent: str, wrapper: str) -> CommitResult:
        result = CommitResult(
            skipped=parsed.skipped,
            failed=parsed.failed,
            reasons=list(parsed.reasons),
            capped=parsed.capped,
            mode=mode if mode in ("into_current", "new_folder", "replace") else "into_current",
        )
        if not parsed.ok:
            result.empty = False
            result.wrote = False
            return result
        if not parsed.has_nodes:
            if parsed.failed == 0 and parsed.skipped == 0:
                result.empty = True
                result.added = result.skipped = result.failed = 0
                result.reasons = []
                result.capped = False
            return result
        snap_nodes, snap_kids = deepcopy(self.nodes), deepcopy(self.kids)
        if result.mode == "replace":
            self.nodes = {}
            self.kids = {"": []}
            target = ""
        else:
            target = self._folder_parent(parent)
        before_folders = self.folder_count()
        before_marks = self.bookmark_count()
        if result.mode == "new_folder":
            title = self._unique_title(target, _clip(wrapper, TITLE_FOLDER) or "导入")
            if self.folder_count() >= MAX_FOLDERS:
                self.nodes, self.kids = snap_nodes, snap_kids
                result.failed += _count_all(parsed.items)
                result.capped = True
                if len(result.reasons) < 6:
                    result.reasons.append("已经到 800 个文件夹上限。")
                return result
            folder = self._make("folder", target, title, "", "")
            self._append(target, folder)
            target = folder["id"]
            result.wrapper = title
        self._place_many(target, parsed.items, result)
        made = self.folder_count() - before_folders
        if result.wrapper:
            made -= 1
        result.folders_new = max(0, made)
        if result.mode == "replace":
            result.added = self.bookmark_count()
        else:
            result.added = max(0, self.bookmark_count() - before_marks)
        try:
            self._write()
        except OSError:
            log.exception("写入收藏库失败")
            self.nodes, self.kids = snap_nodes, snap_kids
            result.wrote = False
            return result
        self._undo = (snap_nodes, snap_kids)
        result.wrote = True
        return result

    def flush_if_dirty(self) -> None:
        """只有备注改过才写盘。重装之后脏标记为假，不会创建或覆盖文件。"""
        if not self.dirty_note:
            return
        if not self.nodes and not self.on_disk:
            self.dirty_note = False
            return
        self._write()
        self.dirty_note = False

    def export_document(self) -> dict:
        return {
            "schema": SCHEMA,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "nodes": self._persist_list(),
        }

    def export_html(self) -> str:
        lines = [
            "<!DOCTYPE NETSCAPE-Bookmark-file-1>",
            '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
            "<TITLE>网站集</TITLE>",
            "<H1>网站集</H1>",
            "<DL><p>",
        ]
        self._html_children("", lines, 1)
        lines.append("</DL><p>")
        return "\n".join(lines) + "\n"

    def _place_many(self, parent: str, items: list, result: CommitResult) -> None:
        for item in items:
            if item.kind == "folder":
                self._place_folder(parent, item, result, 1)
            else:
                self._place_bookmark(parent, item, result)

    def _place_folder(self, parent: str, item: InNode, result: CommitResult, depth: int) -> None:
        if depth > MAX_DEPTH or self.folder_count() >= MAX_FOLDERS:
            result.capped = True
            lost = _count_bookmarks(item)
            result.failed += lost
            if len(result.reasons) < 6:
                result.reasons.append("已到文件夹上限")
            return
        existing = self._folder_by_title(parent, item.title)
        if existing:
            fid = existing
        else:
            ident = item.id if _ID_RE.match(item.id or "") and item.id not in self.nodes else new_id()
            node = self._make("folder", parent, item.title, "", "")
            node["id"] = ident
            if item.created:
                node["created"] = item.created
                node["updated"] = item.created
            self.nodes[ident] = node
            self._append(parent, node)
            fid = ident
        for child in item.children:
            if child.kind == "folder":
                self._place_folder(fid, child, result, depth + 1)
            else:
                self._place_bookmark(fid, child, result)

    def _place_bookmark(self, parent: str, item: InNode, result: CommitResult) -> None:
        if self.bookmark_count() >= MAX_BOOKMARKS:
            result.capped = True
            result.failed += 1
            if len(result.reasons) < 6:
                result.reasons.append("已到 8000 条上限")
            return
        key = url_key(item.url)
        if self._has_key(parent, key):
            result.skipped += 1
            return
        ident = item.id if _ID_RE.match(item.id or "") and item.id not in self.nodes else new_id()
        node = self._make("bookmark", parent, item.title, item.url, item.note)
        node["id"] = ident
        if item.created:
            node["created"] = item.created
            node["updated"] = item.created
        self._blob(node)
        self.nodes[ident] = node
        self._append(parent, node)

    def _read(self, quarantine: bool) -> None:
        if not os.path.isfile(self.path):
            self.on_disk = False
            return
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            log.exception("收藏库无法读取")
            if quarantine:
                self._quarantine("json")
            return
        if not isinstance(data, dict):
            log.warning("收藏库不是对象，已隔离")
            if quarantine:
                self._quarantine("shape")
            return
        schema = data.get("schema", SCHEMA)
        if not isinstance(schema, int) or schema > SCHEMA:
            log.warning("收藏库 schema=%s 比这个程序新，已隔离且不另写空库", schema)
            if quarantine:
                self._quarantine("schema")
            return
        nodes = data.get("nodes")
        if not isinstance(nodes, list):
            log.warning("收藏库没有 nodes，已隔离")
            if quarantine:
                self._quarantine("shape")
            return
        self._accept(nodes)
        self.on_disk = True

    def _accept(self, rows: list) -> None:
        cleaned = []
        seen = set()
        moment = _now()
        for item in rows:
            if not isinstance(item, dict):
                continue
            kind = item.get("kind")
            if kind not in ("folder", "bookmark"):
                continue
            ident = str(item.get("id") or "").strip().lower()
            if not _ID_RE.match(ident) or ident in seen:
                ident = new_id()
            seen.add(ident)
            title = _clip(str(item.get("title") or ""), TITLE_FOLDER if kind == "folder" else TITLE_BOOKMARK)
            url = ""
            note = ""
            if kind == "bookmark":
                url = normalize_http_url(str(item.get("url") or ""))
                if not url:
                    continue
                if not title:
                    title = _clip(host_title(url), TITLE_BOOKMARK)
                note = _clip(str(item.get("note") or ""), NOTE_MAX)
            elif not title:
                continue
            created = _int_or_none(item.get("created")) or moment
            updated = _int_or_none(item.get("updated")) or created
            cleaned.append({
                "id": ident,
                "parent": str(item.get("parent") or ""),
                "order": _int_or_none(item.get("order")) or 0,
                "kind": kind,
                "title": title,
                "url": url,
                "note": note,
                "created": created,
                "updated": updated,
            })
        by_id = {row["id"]: row for row in cleaned}
        for row in cleaned:
            parent = row["parent"]
            seen_up = set()
            cursor = parent
            bad = False
            while cursor:
                if cursor in seen_up or cursor == row["id"]:
                    bad = True
                    break
                seen_up.add(cursor)
                owner = by_id.get(cursor)
                if not owner or owner["kind"] != "folder":
                    bad = True
                    break
                cursor = owner["parent"]
            if bad:
                log.warning("收藏节点挂到根上 id=%s", row["id"])
                row["parent"] = ""
        grouped = {}
        for row in cleaned:
            grouped.setdefault(row["parent"], []).append(row)
        self.nodes = {}
        self.kids = {"": []}
        for parent, group in grouped.items():
            group.sort(key=lambda r: (r["order"], r["id"]))
            self.kids.setdefault(parent, [])
            for index, row in enumerate(group):
                row["order"] = index
                self._blob(row)
                self.nodes[row["id"]] = row
                self.kids[parent].append(row["id"])
        for ident, node in self.nodes.items():
            self.kids.setdefault(ident if node["kind"] == "folder" else node["parent"], self.kids.get(
                ident if node["kind"] == "folder" else node["parent"], []))
        for ident, node in list(self.nodes.items()):
            if node["kind"] == "folder":
                self.kids.setdefault(ident, [])

    def _quarantine(self, reason: str) -> None:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        dest = os.path.join(os.path.dirname(self.path), "marks.invalid.%s.%s.json" % (reason, stamp))
        try:
            os.replace(self.path, dest)
        except OSError:
            log.exception("隔离收藏库失败")
            return
        self.nodes = {}
        self.kids = {"": []}
        self.on_disk = False
        log.warning("收藏库已隔离 reason=%s dest=%s", reason, dest)

    def _write(self) -> None:
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self.path + ".tmp"
        doc = {"schema": SCHEMA, "nodes": self._persist_list()}
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(doc, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, self.path)
        self.on_disk = True
        self.dirty_note = False

    def _persist_list(self) -> list:
        rows = []
        for node in self.nodes.values():
            rows.append({key: node[key] for key in _PERSIST})
        rows.sort(key=lambda r: (r["parent"], r["order"], r["id"]))
        return rows

    def _public(self, node: dict) -> dict:
        row = {key: node[key] for key in _PERSIST}
        row["url_key"] = url_key(node.get("url") or "") if node["kind"] == "bookmark" else ""
        return row

    def _make(self, kind: str, parent: str, title: str, url: str, note: str) -> dict:
        moment = _now()
        node = {
            "id": new_id(),
            "parent": parent,
            "order": 0,
            "kind": kind,
            "title": title,
            "url": url,
            "note": note,
            "created": moment,
            "updated": moment,
        }
        self._blob(node)
        return node

    def _blob(self, node: dict) -> None:
        if node["kind"] != "bookmark":
            node.pop("_blob", None)
            return
        node["_blob"] = "\n".join((node.get("title") or "", node.get("url") or "", node.get("note") or "")).lower()

    def _append(self, parent: str, node: dict) -> None:
        self.nodes[node["id"]] = node
        kids = self.kids.setdefault(parent, [])
        kids.append(node["id"])
        node["order"] = len(kids) - 1
        if node["kind"] == "folder":
            self.kids.setdefault(node["id"], [])

    def _push_undo(self) -> None:
        self._undo = (deepcopy(self.nodes), deepcopy(self.kids))

    def _folder_parent(self, parent: str) -> str:
        if not parent:
            return ""
        node = self.nodes.get(parent)
        if node and node["kind"] == "folder":
            return parent
        return ""

    def _has_key(self, parent: str, key: str) -> bool:
        if not key:
            return False
        for ident in self.kids.get(parent, []):
            node = self.nodes[ident]
            if node["kind"] == "bookmark" and url_key(node["url"]) == key:
                return True
        return False

    def _folder_by_title(self, parent: str, title: str) -> str:
        want = (title or "").strip()
        for ident in self.kids.get(parent, []):
            node = self.nodes[ident]
            if node["kind"] == "folder" and node["title"].strip() == want:
                return ident
        return ""

    def _unique_title(self, parent: str, title: str) -> str:
        taken = {
            self.nodes[i]["title"]
            for i in self.kids.get(parent, [])
            if self.nodes[i]["kind"] == "folder"
        }
        if title not in taken:
            return title
        n = 2
        while "%s (%d)" % (title, n) in taken:
            n += 1
        return "%s (%d)" % (title, n)

    def _depth(self, parent: str) -> int:
        depth = 0
        seen = set()
        current = parent
        while current and current not in seen:
            seen.add(current)
            node = self.nodes.get(current)
            if not node:
                break
            depth += 1
            current = node["parent"]
        return depth

    def _can_parent(self, folder_id: str, parent: str) -> bool:
        if parent == folder_id:
            return False
        seen = set()
        current = parent
        while current and current not in seen:
            if current == folder_id:
                return False
            seen.add(current)
            node = self.nodes.get(current)
            if not node:
                break
            current = node["parent"]
        return True

    def _detach(self, ident: str) -> None:
        node = self.nodes.get(ident)
        if not node:
            return
        kids = self.kids.get(node["parent"], [])
        if ident in kids:
            kids.remove(ident)
        self._compact(node["parent"])

    def _drop_tree(self, ident: str) -> None:
        node = self.nodes.get(ident)
        if not node:
            return
        for child in list(self.kids.get(ident, [])):
            self._drop_tree(child)
        self._detach(ident)
        self.kids.pop(ident, None)
        self.nodes.pop(ident, None)

    def _compact(self, parent: str) -> None:
        for index, ident in enumerate(self.kids.get(parent, [])):
            if ident in self.nodes:
                self.nodes[ident]["order"] = index

    def _bookmark_ids(self) -> list[str]:
        return [i for i, n in self.nodes.items() if n["kind"] == "bookmark"]

    def _html_children(self, parent: str, lines: list, depth: int) -> None:
        pad = "    " * depth
        for ident in self.kids.get(parent, []):
            node = self.nodes[ident]
            if node["kind"] == "folder":
                title = _escape(node["title"])
                lines.append('%s<DT><H3 ADD_DATE="%s">%s</H3>' % (pad, node["created"], title))
                lines.append("%s<DL><p>" % pad)
                self._html_children(ident, lines, depth + 1)
                lines.append("%s</DL><p>" % pad)
            else:
                href = _escape(node["url"])
                title = _escape(node["title"])
                lines.append('%s<DT><A HREF="%s" ADD_DATE="%s">%s</A>' % (pad, href, node["created"], title))
                if node.get("note"):
                    lines.append("%s<DD>%s" % (pad, _escape(node["note"])))

    def many(self) -> bool:
        return self.bookmark_count() >= MANY_HINT


def _escape(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _count_all(items: list) -> int:
    return sum(_count_bookmarks(item) for item in items)
