"""Yun local file station. Windows, Python 3.11+, optional Pillow image thumbnails."""
import argparse
import codecs
from contextlib import contextmanager, ExitStack
from functools import lru_cache
from io import BytesIO
import hashlib
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit
import uuid
import webbrowser
if __package__:
    from .file_types import category, preview_type, CATEGORIES, extension
else:
    from file_types import category, preview_type, CATEGORIES, extension

WEB = Path(__file__).resolve().parent / "web"
BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ASSETS = {"app.js": "application/javascript", "qr.js": "application/javascript",
          "style.css": "text/css", "index.html": "text/html", "avatars.png": "image/png"}
MAX_FILE = 16 * 1024**3
PAIR_TIMEOUT = 15 * 60
AVATAR_COUNT = 80
HOST_LABEL = 'Windows 电脑'
AVATAR_RE = re.compile(r'^[0-9a-fA-F]{1,16}$')


_thumbnail_slots = threading.BoundedSemaphore(2)


@lru_cache(maxsize=192)
def thumbnail_bytes(path, modified_ns, size):
    from PIL import Image, ImageOps
    with _thumbnail_slots, Image.open(path) as picture:
        if picture.width * picture.height > 40_000_000:
            raise ValueError("图片尺寸过大")
        picture.thumbnail((200, 144))
        thumb = ImageOps.exif_transpose(picture).convert("RGBA")
        buffer = BytesIO()
        thumb.save(buffer, format="PNG")
        return buffer.getvalue()


def available_avatar(used):
    free = sorted(set(range(AVATAR_COUNT)) - used)
    slot = secrets.choice(free) if free else secrets.randbelow(AVATAR_COUNT)
    return f'{slot + AVATAR_COUNT * secrets.randbelow(2**32 // AVATAR_COUNT):08x}'


def normalize_avatar(value):
    """合法头像种子（对应 80 个图集格）或 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not AVATAR_RE.fullmatch(text):
        return None
    try:
        int(text, 16) % AVATAR_COUNT
    except ValueError:
        return None
    return text.lower()


class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def filename(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', '_', name)
    name = name[:110].strip(' .') or '文件'
    if Path(name).is_reserved():
        name = '_' + name
    return name


def image_type(head):
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'
    return ''


class Station:
    def __init__(self, root, url):
        self.root, self.url = root, url
        self.files, self.temp = root / '文件', root / '传输中'
        for folder in (self.files, self.temp):
            folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.ticket = ''
        self.expires = 0
        self.room_password = ''
        self.stop = threading.Event()
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS devices (
                    id INTEGER PRIMARY KEY, token TEXT UNIQUE NOT NULL, label TEXT NOT NULL,
                    avatar TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS station_profile (
                    id INTEGER PRIMARY KEY CHECK(id=1), avatar TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '', path TEXT UNIQUE, size INTEGER NOT NULL,
                    mime TEXT NOT NULL DEFAULT '', sender TEXT NOT NULL, created INTEGER NOT NULL,
                    ready INTEGER NOT NULL DEFAULT 1);
                CREATE INDEX IF NOT EXISTS inbox_age ON items(created) WHERE ready=1;
                CREATE TABLE IF NOT EXISTS inbox_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), keep7 INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS shared_doc (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    body TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 0);
            """)
            db.execute("INSERT OR IGNORE INTO shared_doc(id, body, revision) VALUES (1, '', 0)")
            if 'avatar' not in {col['name'] for col in db.execute('PRAGMA table_info(devices)')}:
                db.execute("ALTER TABLE devices ADD COLUMN avatar TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE devices SET avatar=lower(hex(randomblob(4))) WHERE avatar=''")
            db.execute('INSERT OR IGNORE INTO station_profile VALUES (1,lower(hex(randomblob(4))))')
            # 旧版授权的是 15 天清理。缩短保留期前需重新开启，避免升级时误删已有内容。
            if 'keep7' not in {col['name'] for col in db.execute('PRAGMA table_info(inbox_settings)')}:
                db.execute('ALTER TABLE inbox_settings RENAME COLUMN keep15 TO keep7')
                db.execute('UPDATE inbox_settings SET keep7=0')
            setting = db.execute('SELECT keep7 FROM inbox_settings WHERE id=1').fetchone()
            self.keep7 = bool(setting and setting[0])
            self.avatar = db.execute('SELECT avatar FROM station_profile WHERE id=1').fetchone()[0]
            if 'last_seen' not in {col['name'] for col in db.execute('PRAGMA table_info(devices)')}:
                db.execute('ALTER TABLE devices ADD COLUMN last_seen REAL NOT NULL DEFAULT 0')
                db.execute('UPDATE devices SET last_seen=?', (time.time(),))
            if 'sender_avatar' not in {col['name'] for col in db.execute('PRAGMA table_info(items)')}:
                db.execute("ALTER TABLE items ADD COLUMN sender_avatar TEXT NOT NULL DEFAULT ''")
                used = {int(self.avatar,16) % AVATAR_COUNT}
                for row in db.execute('SELECT id,avatar FROM devices ORDER BY id').fetchall():
                    seed = row['avatar']
                    if int(seed,16) % AVATAR_COUNT in used:
                        seed = available_avatar(used)
                        db.execute('UPDATE devices SET avatar=? WHERE id=?',(seed,row['id']))
                    used.add(int(seed,16) % AVATAR_COUNT)
                # Old notes recorded only a name. Use a matching role only when unambiguous.
                db.execute("""WITH roles(label,avatar) AS (
                    SELECT label,avatar FROM devices UNION ALL SELECT ?,?
                ), unique_roles AS (
                    SELECT label, min(avatar) AS avatar FROM roles GROUP BY label HAVING count(*)=1
                ) UPDATE items SET sender_avatar=coalesce(
                    (SELECT avatar FROM unique_roles WHERE label=items.sender),'')
                    WHERE kind='text' AND ready=1""",(HOST_LABEL,self.avatar))
            db.execute('DELETE FROM devices WHERE last_seen<=?', (time.time()-PAIR_TIMEOUT,))
            for row in db.execute('SELECT id,path FROM items WHERE ready=0').fetchall():
                if (root / row['path']).is_file():
                    db.execute('UPDATE items SET ready=1 WHERE id=?', (row['id'],))
                else:
                    db.execute('DELETE FROM items WHERE id=?', (row['id'],))
        for part in self.temp.glob('*.part'):
            part.unlink(missing_ok=True)
        with self.db() as db:
            pending = db.execute('SELECT id FROM items WHERE ready=-1').fetchall()
        for row in pending:
            try:
                self.finish_delete(row['id'])
            except OSError:
                pass  # A locked file has been restored to the inbox for a later retry.

    def set_retention(self, enabled):
        with self.lock:
            with self.db() as db:
                db.execute('INSERT OR REPLACE INTO inbox_settings VALUES (1,?)', (enabled,))
            self.keep7 = enabled

    def expire_inbox(self):
        if not self.keep7:
            return
        cutoff = int(time.time()) - 7 * 86400
        with self.db() as db:
            rows = db.execute(
                "SELECT id FROM items WHERE ready=1 AND kind IN ('text','file') AND created<=?",
                (cutoff,)).fetchall()
        for row in rows:
            if self.stop.is_set() or not self.keep7:
                break
            try:
                self.delete(row['id'])
            except Problem:
                continue  # 被占用的文件留在箱内，下次重试。

    def stored_file(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.files.resolve()) or path == self.files.resolve():
            raise Problem(403, '文件路径无效。')
        return path

    def finish_delete(self, item_id):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT path FROM items WHERE id=? AND ready=-1', (item_id,)).fetchone()
            if not row:
                return
            if row['path']:
                path = self.stored_file(row['path'])
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    db.execute('UPDATE items SET ready=1 WHERE id=?', (item_id,))
                    db.commit()
                    raise
            # Reserve the ID so a stale card cannot delete a subsequent upload.
            db.execute("""UPDATE items SET ready=-2, path=NULL, name='', body='', mime='',
                          sender='', size=0 WHERE id=?""", (item_id,))

    def delete(self, item_id):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT ready FROM items WHERE id=?', (item_id,)).fetchone()
            if not row or row['ready']==0:
                raise Problem(404, '项目不存在。')
            db.execute('UPDATE items SET ready=-1 WHERE id=? AND ready=1', (item_id,))
        try:
            self.finish_delete(item_id)
        except OSError:
            raise Problem(409, '文件正在使用或无法删除，请关闭占用它的程序后再试。')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.root / '收件箱.sqlite3', timeout=20)
        db.row_factory = sqlite3.Row
        db.create_function('file_category', 3, category, deterministic=True)
        try:
            with db:
                yield db
        finally:
            db.close()

    def invite(self, renew=False):
        with self.lock:
            if renew or time.time() >= self.expires:
                self.ticket = secrets.token_urlsafe(24)
                self.expires = int(time.time()) + 180
            return {'url': self.url + '/#join=' + self.ticket, 'expires': self.expires}

    def shared_document(self):
        with self.lock:
            with self.db() as db:
                row = db.execute('SELECT body, revision FROM shared_doc WHERE id=1').fetchone()
        if not row:
            return {'text': '', 'revision': 0}
        return {'text': row['body'] or '', 'revision': int(row['revision'] or 0)}

    def set_shared_document(self, text):
        if not isinstance(text, str):
            raise Problem(400, '写字板格式有误。')
        if len(text) > 64000:
            raise Problem(400, '写字板最多 64000 个字符。')
        with self.lock:
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT body, revision FROM shared_doc WHERE id=1').fetchone()
                current = row['body'] if row else ''
                revision = int(row['revision'] or 0) if row else 0
                if current == text and row:
                    return {'text': text, 'revision': revision}
                revision += 1
                updated = db.execute(
                    'UPDATE shared_doc SET body=?, revision=? WHERE id=1',
                    (text, revision),
                ).rowcount
                if not updated:
                    db.execute(
                        'INSERT INTO shared_doc(id, body, revision) VALUES (1, ?, ?)',
                        (text, revision),
                    )
        return {'text': text, 'revision': revision}

    def set_room_password(self, password):
        password = '' if password is None else str(password).strip()[:32]
        with self.lock:
            self.room_password = password

    def _password_matches(self, supplied):
        """调用方已持有 self.lock。空密码表示免密码。"""
        expected = self.room_password
        if not expected:
            return True
        if not isinstance(supplied, str):
            return False
        try:
            left = supplied.encode('utf-8')
            right = expected.encode('utf-8')
        except Exception:
            return False
        if len(left) != len(right):
            return False
        return secrets.compare_digest(left, right)

    def pair(self, ticket, label, password='', avatar=''):
        with self.lock:
            if not self._password_matches(password):
                raise Problem(403, '房间密码不正确。')
            if time.time() >= self.expires or not secrets.compare_digest(digest(ticket), digest(self.ticket)):
                raise Problem(403, '配对码已失效，请重新扫描电脑上的二维码。')
            token = secrets.token_urlsafe(32)
            chosen = normalize_avatar(avatar)
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                if not chosen:
                    used = {int(self.avatar,16) % AVATAR_COUNT}
                    used.update(int(r[0],16) % AVATAR_COUNT for r in db.execute(
                        'SELECT avatar FROM devices WHERE last_seen>?', (time.time()-PAIR_TIMEOUT,)))
                    chosen = available_avatar(used)
                db.execute('INSERT INTO devices(token,label,avatar,last_seen) VALUES (?,?,?,?)',
                           (digest(token), label, chosen, time.time()))
            self.expires = 0
        return token

    def update_device(self, token_digest, name=None, avatar=None):
        """访客只能改自己这一条设备资料。"""
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT label,avatar FROM devices WHERE token=? AND last_seen>?',
                             (token_digest, time.time()-PAIR_TIMEOUT)).fetchone()
            if not row:
                raise Problem(401, '配对已失效，请重新扫描电脑上的二维码。')
            label = name if name is not None else row['label']
            seed = avatar if avatar is not None else row['avatar']
            db.execute('UPDATE devices SET label=?,avatar=?,last_seen=? WHERE token=?',
                       (label, seed, time.time(), token_digest))
        return label, seed

    def set_host_avatar(self, avatar):
        with self.db() as db:
            db.execute('UPDATE station_profile SET avatar=? WHERE id=1', (avatar,))
        self.avatar = avatar


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # 不调用 HTTPServer.server_bind：它会对局域网 IP 做反向域名解析 getfqdn，实测约 5 秒。
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


class Handler(BaseHTTPRequestHandler):
    server_version = 'Yun/1'
    timeout = 60

    def log_message(self, *args):
        pass

    @property
    def st(self):
        return self.server.station

    def headers_for(self, status, mime, size, extra=None):
        self.send_response(status)
        for key, val in {
            'Content-Type': mime, 'Content-Length': str(size), 'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
            'X-Frame-Options': 'DENY', 'Cross-Origin-Resource-Policy': 'same-origin',
            'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'",
            **(extra or {})
        }.items():
            self.send_header(key, val)
        self.end_headers()

    def reply(self, value, status=200, extra=None):
        data = json.dumps(value, ensure_ascii=False).encode()
        self.headers_for(status, 'application/json; charset=utf-8', len(data), extra)
        self.wfile.write(data)

    def length(self, limit):
        raw = self.headers.get('Content-Length', '')
        if self.headers.get('Transfer-Encoding') or not re.fullmatch(r'[0-9]{1,16}', raw):
            raise Problem(411, '缺少有效的数据长度。')
        if int(raw) > limit:
            raise Problem(413, '超过单次传输大小限制。')
        return int(raw)

    def payload(self):
        try:
            data = json.loads(self.rfile.read(self.length(512 * 1024)))
        except (ValueError, UnicodeError):
            raise Problem(400, '数据格式有误。')
        if not isinstance(data, dict):
            raise Problem(400, '数据格式有误。')
        return data

    def device(self):
        self.device_token = None
        if self.server.admin:
            return HOST_LABEL, self.st.avatar
        cookies = SimpleCookie()
        cookies.load(self.headers.get('Cookie', ''))
        key = cookies.get('yun_device')
        if key:
            with self.st.db() as db:
                db.execute('BEGIN IMMEDIATE')
                now = time.time()
                token = digest(key.value)
                row = db.execute('SELECT label,avatar FROM devices WHERE token=? AND last_seen>?',
                                 (token,now-PAIR_TIMEOUT)).fetchone()
                if row:
                    db.execute('UPDATE devices SET last_seen=? WHERE token=?',(now,token))
            if row:
                self.next_stream_check = time.monotonic()+30
                self.device_token = token
                return row['label'], row['avatar']
            raise Problem(401, '配对已失效，请重新扫描电脑上的二维码。')
        raise Problem(401, '请用此设备扫描电脑上的配对二维码。')

    def stream_activity(self):
        if not self.server.admin and time.monotonic() >= self.next_stream_check:
            try:
                self.device()
            except Problem:
                raise ConnectionAbortedError('设备配对已失效')

    def dispatch(self):
        if self.headers.get('Host') != self.server.authority:
            raise Problem(403, '地址无效。')
        target = urlsplit(self.path)
        path = target.path
        post = self.command == 'POST'
        if post and (self.headers.get('X-Yun') != '1' or
                     self.headers.get('Origin', self.server.origin) != self.server.origin):
            raise Problem(403, '请求来源无效。')
        if not post and (path == '/' or path[1:] in ASSETS):
            asset = path[1:] or 'index.html'
            data = (WEB / asset).read_bytes()
            mime = ASSETS[asset]
            self.headers_for(200, mime if mime.startswith('image/') else mime + '; charset=utf-8', len(data))
            return self.wfile.write(data)
        if post and path == '/api/join' and not self.server.admin:
            data = self.payload()
            label = data.get('name')
            ticket = data.get('ticket')
            password = data.get('password', '')
            if not isinstance(label, str) or not isinstance(ticket, str) or not label.strip():
                raise Problem(400, '请输入设备名称。')
            if not isinstance(password, str):
                raise Problem(400, '房间密码不正确。')
            raw_avatar = data.get('avatar', '')
            if raw_avatar not in ('', None) and not isinstance(raw_avatar, str):
                raise Problem(400, '头像无效。')
            token = self.st.pair(ticket, label.strip()[:40], password, raw_avatar or '')
            cookie = f'yun_device={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000'
            if self.server.origin.startswith('https:'):
                cookie += '; Secure'
            return self.reply({}, extra={'Set-Cookie': cookie})
        sender, avatar = self.device()
        if path.startswith('/api/admin/') and not self.server.admin:
            raise Problem(403, '此操作需要在电脑上完成。')
        if path == '/api/me' and not post:
            info = {'admin': self.server.admin, 'name': sender, 'avatar': avatar, 'url': self.st.url}
            if self.server.admin:
                info['keep7'] = self.st.keep7
            return self.reply(info)
        if path == '/api/admin/retention' and post:
            enabled = self.payload().get('keep7')
            if type(enabled) is not bool:
                raise Problem(400, '保留设置无效。')
            self.st.set_retention(enabled)
            return self.reply({'keep7': enabled})
        if path == '/api/profile' and post:
            data = self.payload()
            new_name = data.get('name')
            new_avatar = data.get('avatar')
            if new_name is not None:
                if not isinstance(new_name, str) or not new_name.strip() or len(new_name.strip()) > 40:
                    raise Problem(400, '名称需为 1 至 40 个字符。')
                new_name = new_name.strip()[:40]
            if new_avatar is not None:
                norm = normalize_avatar(new_avatar)
                if not norm:
                    raise Problem(400, '头像无效。')
                new_avatar = norm
            if new_name is None and new_avatar is None:
                raise Problem(400, '没有要更新的资料。')
            # 访客只能改自己；主机改的是本站头像（名称仍为 Windows 电脑）。
            if self.server.admin:
                if new_avatar is not None:
                    self.st.set_host_avatar(new_avatar)
                return self.reply({'admin': True, 'name': HOST_LABEL, 'avatar': self.st.avatar})
            if not getattr(self, 'device_token', None):
                raise Problem(401, '请用此设备扫描电脑上的配对二维码。')
            label, seed = self.st.update_device(self.device_token, new_name, new_avatar)
            return self.reply({'admin': False, 'name': label, 'avatar': seed})
        if path == '/api/members' and not post:
            # 已配对的访客也能看：只给名字和头像，不含编号和令牌。
            with self.st.db() as db:
                rows = db.execute('SELECT label,avatar FROM devices WHERE last_seen>? ORDER BY id DESC',
                                  (time.time()-PAIR_TIMEOUT,)).fetchall()
            host = {'label':HOST_LABEL,'avatar':self.st.avatar,'host':True}
            return self.reply([host, *({'label':r['label'],'avatar':r['avatar']} for r in rows)])
        if path == '/api/invite':
            # 已配对的访客也能取当前配对码（GET），或换码（POST）；手机扫码后房间密码照样要输。
            return self.reply(self.st.invite(renew=post))
        if path == '/api/admin/invite':
            return self.reply(self.st.invite(renew=post))
        if path == '/api/admin/password' and post:
            raw = self.payload().get('password', '')
            if not isinstance(raw, str) or len(raw) > 32:
                raise Problem(400, '房间密码过长。')
            self.st.set_room_password(raw)
            return self.reply({'need_pw': bool(raw.strip())})
        if path == '/api/admin/devices' and not post:
            with self.st.db() as db:
                rows = db.execute('SELECT id,label,avatar FROM devices WHERE last_seen>? ORDER BY id DESC',
                                  (time.time()-PAIR_TIMEOUT,)).fetchall()
            host = {'id':0,'label':HOST_LABEL,'avatar':self.st.avatar,'host':True}
            return self.reply([host, *(dict(r) for r in rows)])
        if path == '/api/admin/revoke' and post:
            payload = self.payload()
            device_id = payload.get('id')
            if type(device_id) is not int or device_id <= 0:
                raise Problem(400, '设备编号无效。')
            with self.st.db() as db:
                db.execute('DELETE FROM devices WHERE id=? AND (? IS NULL OR avatar=?)',
                           (device_id,payload.get('avatar'),payload.get('avatar')))
            return self.reply({})
        if path == '/api/admin/folder' and post:
            os.startfile(self.st.files)
            return self.reply({})
        native = re.fullmatch(r'/api/admin/open/(\d{1,18})', path)
        if native and post:
            with self.st.db() as db:
                row = db.execute("SELECT path FROM items WHERE id=? AND kind='file' AND ready=1",
                                 (native[1],)).fetchone()
            if not row:
                raise Problem(404, '文件已删除。')
            file = self.st.stored_file(row['path'])
            if extension(file.name) not in {'docx','xlsx','pptx','odt','ods','odp'}:
                raise Problem(415, '请下载后选择合适的应用打开。')
            if not file.is_file():
                raise Problem(404, '原文件已移动或删除。')
            try:
                os.startfile(file)
            except OSError:
                raise Problem(409, '电脑未能打开文件，请下载后选择关联应用。')
            return self.reply({})
        if path == '/api/admin/stop' and post:
            self.reply({})
            self.st.stop.set()
            return
        if path == '/api/items' and not post:
            args = parse_qs(target.query)
            before = args.get('before', ['9223372036854775807'])[0]
            if not re.fullmatch(r'\d{1,19}', before) or int(before) > 2**63-1:
                raise Problem(400, '分页参数无效。')
            search = args.get('q', [''])[0][:200]
            kind = args.get('kind', ['all'])[0]
            if kind not in ('all', 'file', 'text'):
                raise Problem(400, '条目类型无效。')
            group = args.get('category', ['all'])[0]
            if group != 'all' and group not in CATEGORIES:
                raise Problem(400, '分类无效。')
            with self.st.db() as db:
                db.execute('BEGIN')
                rows = db.execute("""SELECT id,kind,name,substr(body,1,220) AS excerpt,size,mime,sender,sender_avatar,created
                    FROM items WHERE ready=1 AND id<? AND (?='all' OR file_category(kind,name,mime)=?)
                    AND (?='all' OR kind=?)
                    AND (instr(lower(name),lower(?)) OR
                    instr(lower(body),lower(?))) ORDER BY id DESC LIMIT 41""",
                    (int(before), group, group, kind, kind, search, search)).fetchall()
                # Entries are immutable. Polls can reuse the previous page when its IDs match.
                page_key = ','.join(str(row['id']) for row in rows)
                if args.get('known') == [page_key]:
                    return self.reply({'unchanged': True})
                notes = {}
                if kind == 'text' and rows:
                    ids = [row['id'] for row in rows[:40]]
                    marks = ','.join('?' for _ in ids)
                    notes = dict(db.execute(f'SELECT id,body FROM items WHERE ready=1 AND id IN ({marks})', ids))
            items = []
            for row in rows[:40]:
                fields = row['kind'], row['name'], row['mime']
                item = dict(row, category=category(*fields), preview=preview_type(*fields))
                if kind == 'text':
                    item['text'] = notes[row['id']]
                items.append(item)
            return self.reply({'items': items, 'more': len(rows)>40, 'pageKey': page_key})
        if path == '/api/doc' and not post:
            return self.reply(self.st.shared_document())
        if path == '/api/doc' and post:
            raw = self.payload().get('text', '')
            if not isinstance(raw, str):
                raise Problem(400, '写字板格式有误。')
            return self.reply(self.st.set_shared_document(raw))
        if path == '/api/text' and post:
            body = self.payload().get('text')
            if not isinstance(body, str) or not body.strip() or len(body)>64000:
                raise Problem(400, '请输入 1 至 64000 个字符。')
            with self.st.db() as db:
                db.execute("""INSERT INTO items(kind,name,body,size,sender,sender_avatar,created)
                    VALUES ('text','文字',?,?,?,?,?)""", (body,len(body.encode()),sender,avatar,int(time.time())))
            return self.reply({}, 201)
        if path == '/api/upload' and post:
            return self.upload(sender, avatar)
        match = re.fullmatch(r'/api/delete/(\d{1,18})', path)
        if match and post:
            self.st.delete(int(match[1]))
            return self.reply({})
        match = re.fullmatch(r'/api/(download|preview|thumbnail|text)/(\d{1,18})', path)
        if match and not post:
            return self.retrieve(*match.groups())
        raise Problem(404, '找不到此项目。')

    def upload(self, sender, avatar=''):
        size = self.length(MAX_FILE)
        name = filename(unquote(self.headers.get('X-Filename','')))
        if size + 32*1024**2 > shutil.disk_usage(self.st.root).free:
            raise Problem(507, '电脑磁盘可用空间不足。')
        uid = uuid.uuid4().hex
        temp = self.st.temp / (uid + '.part')
        dest = self.st.files / time.strftime('%Y-%m') / uid[:16] / name
        with ExitStack() as cleanup:
            cleanup.callback(temp.unlink, missing_ok=True)
            remaining = size
            with temp.open('xb') as out:
                while remaining:
                    chunk = self.rfile.read1(min(1024**2, remaining))
                    if not chunk:
                        raise Problem(400, '上传已中断。')
                    out.write(chunk)
                    self.stream_activity()
                    remaining -= len(chunk)
                out.flush()
                os.fsync(out.fileno())
            with temp.open('rb') as file:
                mime = image_type(file.read(16))
            dest.parent.mkdir(parents=True, exist_ok=False)
            with self.st.db() as db:
                item = db.execute("""INSERT INTO items(kind,name,path,size,mime,sender,sender_avatar,created,ready)
                    VALUES ('file',?,?,?,?,?,?,?,0)""", (name,str(dest.relative_to(self.st.root)),
                    size,mime,sender,avatar or '',int(time.time()))).lastrowid
            temp.replace(dest)
            with self.st.db() as db:
                db.execute('UPDATE items SET ready=1 WHERE id=?', (item,))
        self.reply({'id':item}, 201)

    def retrieve(self, action, item_id):
        with self.st.db() as db:
            row = db.execute('SELECT * FROM items WHERE id=? AND ready=1', (item_id,)).fetchone()
        if not row:
            raise Problem(404, '项目不存在。')
        if action=='text' and row['kind']=='text':
            return self.reply({'text': row['body']})
        attachment = "attachment; filename*=UTF-8''" + quote(row['name'])
        if action=='download' and row['kind']=='text':
            raw = row['body'].encode()
            self.headers_for(200, 'text/plain; charset=utf-8', len(raw),
                             {'Content-Disposition': attachment + '-' + item_id + '.txt'})
            return self.wfile.write(raw)
        mime = preview_type(row['kind'], row['name'], row['mime'])
        if row['kind']!='file' or (action=='preview' and not mime) or action=='text':
            raise Problem(404, '没有这种预览。')
        file = self.st.stored_file(row['path'])
        if not file.is_file():
            raise Problem(404, '原文件已移动或删除。')
        if action == 'thumbnail':
            if category(row['kind'], row['name'], row['mime']) != 'image':
                raise Problem(404, '没有缩略图。')
            try:
                stat = file.stat()
                raw = thumbnail_bytes(file, stat.st_mtime_ns, stat.st_size)
            except (ImportError, OSError, ValueError, SyntaxError) as exc:
                raise Problem(415, '此图片无法生成缩略图。') from exc
            self.headers_for(200, 'image/png', len(raw))
            return self.wfile.write(raw)
        with file.open('rb') as src:
            preview = action=='preview'
            if preview and mime=='plain':
                sample = src.read(65537)
                encoding = 'utf-16' if sample.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
                try:
                    body = codecs.getincrementaldecoder(encoding)().decode(sample[:65536], final=len(sample)<=65536)
                except UnicodeDecodeError:
                    body = sample[:65536].decode('gb18030' if encoding=='utf-8-sig' else encoding, errors='replace')
                return self.reply({'text':body, 'truncated':len(sample)>65536})
            if preview and mime=='application/pdf':
                if b'%PDF-' not in src.read(1024):
                    raise Problem(415, '文件内容无法作为 PDF 打开。')
                src.seek(0)
            size = os.fstat(src.fileno()).st_size
            headers = {'Content-Disposition': 'inline' if preview else attachment, 'Accept-Ranges':'bytes'}
            start, end = 0, size-1
            byte_range = self.headers.get('Range')
            if byte_range:
                match = re.fullmatch(r'bytes=(\d{0,19})-(\d{0,19})', byte_range)
                if match and any(match.groups()):
                    first, last = match.groups()
                    start = int(first) if first else max(0, size-int(last))
                    end = min(end, int(last)) if first and last else end
                else:
                    start = size
                if start > end:
                    self.headers_for(416, 'text/plain', 0, {'Content-Range':f'bytes */{size}'})
                    return
                headers['Content-Range'] = f'bytes {start}-{end}/{size}'
            remaining = end-start+1
            self.headers_for(206 if byte_range else 200, mime if preview else 'application/octet-stream',
                             remaining, headers)
            src.seek(start)
            while remaining:
                chunk = src.read(min(256*1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.stream_activity()
                remaining -= len(chunk)

    def run_request(self):
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError):
            pass
        except Problem as exc:
            self.reply({'error':exc.message}, exc.status)
        except (OSError, sqlite3.Error) as exc:
            print(f'存储或连接异常：{exc}', flush=True)
            self.reply({'error':'操作未完成，请检查磁盘空间和文件夹权限。'}, 500)

    do_GET = do_POST = run_request


def lan_addresses():
    addresses = {v[4][0] for v in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET)}
    networks = [ipaddress.ip_network(v) for v in ('192.168.0.0/16','10.0.0.0/8','172.16.0.0/12')]
    return sorted((a for a in addresses if any(ipaddress.ip_address(a) in n for n in networks)),
                  key=lambda a: next(i for i,n in enumerate(networks) if ipaddress.ip_address(a) in n))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, default=BASE / '数据')
    parser.add_argument('--ip', help='局域网 IPv4 地址')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--cert', type=Path)
    parser.add_argument('--key', type=Path)
    args = parser.parse_args()
    if bool(args.cert) != bool(args.key):
        parser.error('HTTPS 需要同时指定 --cert 和 --key')
    ips = [args.ip] if args.ip else lan_addresses()
    if not ips:
        raise RuntimeError('未检测到局域网地址。连接家庭路由器后再启动。')
    ip = str(ipaddress.IPv4Address(ips[0]))
    ctx = None
    if args.cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(args.cert, args.key)
    url = f'{"https" if ctx else "http"}://{ip}:{args.port}'
    local = f'http://127.0.0.1:{args.port}'
    root = args.data.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        handle = stack.enter_context((root / 'station.lock').open('a+b'))
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print('此数据目录已有中转站运行。')
            if not args.no_browser:
                webbrowser.open(local)
            return
        servers = []
        for host, admin, origin in [('127.0.0.1',True,local),(ip,False,url)]:
            srv = stack.enter_context(Server((host,args.port), Handler))
            srv.admin, srv.origin, srv.authority = admin, origin, urlsplit(origin).netloc
            if not admin and ctx:
                srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            servers.append(srv)
        station = Station(root, url)
        for srv in servers:
            srv.station = station
            threading.Thread(target=srv.serve_forever,daemon=True).start()
        print(f'Yun 中转站\n电脑控制台  {local}\n局域网地址  {url}\n数据目录    {root}\n关闭窗口或按 Ctrl+C 停止服务。',flush=True)
        if not args.no_browser:
            webbrowser.open(local)
        try:
            while not station.stop.wait(10):
                try:
                    station.expire_inbox()
                except sqlite3.Error as exc:
                    print(f'中转站清理失败：{exc}', file=sys.stderr)
                with station.db() as db:
                    db.execute('DELETE FROM devices WHERE last_seen<=?',(time.time()-PAIR_TIMEOUT,))
        except KeyboardInterrupt:
            pass
        for srv in servers:
            srv.shutdown()


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f'启动失败：{exc}\n请确认网络可用、端口空闲，数据目录可写。')
        if sys.stdin.isatty():
            input('按回车退出。')
        sys.exit(1)
