# pages/page_gallery.py
# 图集下载 —— 粘贴漫画/图站网址，解析页面内图片源并一键下载
# 优先支持：e-hentai / exhentai 图库；其它站点走通用 HTML 抽图

from styles.action_buttons import compact_folder_button, mark_action
import json
from utils import download_media as dm
import os
import queue
import re
import time
import html as html_lib
from functools import wraps
from collections import OrderedDict
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

from utils.pre_download import (
    is_forced_retry, note_parse_failed, remember_download, report_download_failure,
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QTimer, QSize, QRectF, QPointF
from PyQt5.QtGui import QTextCursor, QIcon, QPixmap, QPainter, QColor, QPen, QBrush
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QTextEdit, QFileDialog, QApplication,
    QCheckBox, QFrame, QScrollArea, QSizePolicy,
    QAbstractSpinBox, QDoubleSpinBox,
    QTabWidget, QTabBar, QDialog, QMessageBox,
)

from pages.page_douyin import DouyinProgressLine

from pages.download_log import DownloadLogBox
from styles.style_all import (
    ThemedTabPage,
    theme,
    fmt,
    tk,
    TAB_QSS,
    VIDEO_TAB_QSS,
    apply_transparent_surface,
    install_card_title,
    message_box_warn,
    message_box_info,
    restyle_card_title,
    restyle_card_frame,
    make_card,
    apply_folder_path_edit,
    restyle_folder_path_edit,
    apply_mini_button,
    apply_simple_record,
    CARD_TOP_GAP,
    CARD_LEFT_GAP,
    CARD_RIGHT_GAP,
    CARD_BOTTOM_GAP,
    MEDIUM_BUTTON_H,
    COMBO_H,
)
from utils.logger import get_logger
from utils.flow_layout import FlowLayout
from utils.cursor_toast import (
    show_cursor_toast, in_batch_download, show_batch_progress_toast,
    stop_batch_progress_toast, set_batch_progress_note,
    batch_signal_gen, tag_batch_worker,
)
from utils.gallery_records import (
    has_record, add_record, scan_dir_records, load_records,
    parse_record_text, save_records,
    is_record_sep, split_suspect_record_lines, format_records_with_suspects,
    read_record_file_lines, merge_record_lines,
    records_path as _gallery_records_path,
)
from pages.record_list_dialog import RecordListDialog, classify_gallery

try:
    import requests as req_lib
    HAS_REQUESTS = True
except ImportError:
    req_lib = None
    HAS_REQUESTS = False

log = get_logger(__name__)


class _ElideLabel(QLabel):
    """状态文字过长时省略，不把所在列的最小宽度顶爆。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__("", parent)
        self._full = text or ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._apply_elide()

    def setText(self, text):
        self.setFullText(text)

    def setFullText(self, text: str):
        self._full = text or ""
        self._apply_elide()

    def fullText(self) -> str:
        return self._full

    def _apply_elide(self):
        fm = self.fontMetrics()
        avail = max(0, self.width() - 2)
        super().setText(fm.elidedText(self._full, Qt.ElideRight, avail))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_elide()


class _RatioCol(QWidget):
    """双列 stretch 比例始终生效：忽略子控件横向 minimumSizeHint。

    普通 QHBoxLayout 的 stretch 只分配「满足 min 之后」的剩余空间；
    左列标题或长 placeholder 的 min 很大时，窄窗会变成 8:2。
    这里强制横向 min=0，由 70:30 stretch 决定列宽，列内控件再自行收缩/省略。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def minimumSizeHint(self):
        sh = super().minimumSizeHint()
        return QSize(0, sh.height())


# 下载间隔：界面「间隔 N.N 秒」，内部仍存 ms（prefs / 下载线程）
_DELAY_SEC_MIN = 0.0
_DELAY_SEC_MAX = 3.0
_DELAY_MS_MIN = 0
_DELAY_MS_MAX = int(_DELAY_SEC_MAX * 1000)
_DELAY_DEFAULT_SEC = 1.0
# 单张总时限。hath / CDN 卡死时到点就跳过，留给「补全」再试。
_IMAGE_DEADLINE_SEC = 50


def _clamp_delay_ms(ms: int) -> int:
    try:
        v = int(ms)
    except (TypeError, ValueError):
        v = int(round(_DELAY_DEFAULT_SEC * 1000))
    return max(_DELAY_MS_MIN, min(_DELAY_MS_MAX, v))


def _ms_to_sec(ms: int) -> float:
    ms = _clamp_delay_ms(ms)
    sec = round(ms / 1000.0, 1)
    return max(_DELAY_SEC_MIN, min(_DELAY_SEC_MAX, sec))


def _sec_to_ms(sec) -> int:
    try:
        v = float(sec)
    except (TypeError, ValueError):
        v = _DELAY_DEFAULT_SEC
    if v < 0:
        v = 0.0
    v = max(_DELAY_SEC_MIN, min(_DELAY_SEC_MAX, v))
    v = round(v, 1)
    return int(round(v * 1000))


def _style_delay_spin(spin: QDoubleSpinBox) -> None:
    if spin is None:
        return
    text = tk("text")
    accent = tk("accent")
    line = tk("border")
    try:
        spin.setFrame(False)
    except Exception:
        pass
    try:
        le = spin.lineEdit()
        if le is not None:
            le.setFrame(False)
            le.setAlignment(Qt.AlignCenter)
    except Exception:
        pass
    spin.setStyleSheet(
        f"QAbstractSpinBox#GalleryDelaySpin {{"
        f"  background: transparent;"
        f"  color: {text};"
        f"  border: none;"
        f"  border-radius: 0px;"
        f"  border-bottom: 1px solid {line};"
        f"  padding: 0px 2px;"
        f"  min-height: {int(COMBO_H)}px;"
        f"  font-size: 13px;"
        f"}}"
        f"QAbstractSpinBox#GalleryDelaySpin:focus {{"
        f"  border: none;"
        f"  border-bottom: 1px solid {accent};"
        f"}}"
        f"QAbstractSpinBox#GalleryDelaySpin QLineEdit {{"
        f"  background: transparent;"
        f"  border: none;"
        f"  color: {text};"
        f"  padding: 0px;"
        f"}}"
    )


# ── Hitomi.la 辅助────────────────────────────────────────────

# 路径形态：…/type/slug-标题-4091293.html  或  …/galleries/4091293.html
# 注意：slug 里常含 chapter-4 这类短数字，不能用「第一个 \d+」去抓 ID。
_HITOMI_ID_RE = re.compile(
    r"hitomi\.la/(?:galleries|reader|doujinshi|manga|artistcg|gamecg|imageset|anime)/"
    r"[^\s\"'<>]*?-(\d{4,10})(?:\.html)?(?:[#?]|$)",
    re.I,
)
_HITOMI_GALLERIES_ID_RE = re.compile(
    r"hitomi\.la/galleries/(\d{4,10})(?:\.html)?(?:[#?]|$)",
    re.I,
)
_HITOMI_ID_BARE_RE = re.compile(r"(?:^|[^\d])(\d{5,10})(?:\.html)?(?:$|[^\d#?])")
_HITOMI_LTN_HOSTS = (
    "ltn.gold-usergeneratedcontent.net",
    "ltn.hitomi.la",
)
_HITOMI_CDN_DOMAIN = "gold-usergeneratedcontent.net"
# gg.js 的 b 前缀与 m() 分支会随时间轮换；缓存过久会拼出错子域（404 / 错图）
# m(g) = (g 在 case 列表 ? case_m : default_m)；历史上 default/case 会整体翻转
_HITOMI_GG_CACHE = {
    "ts": 0.0,
    "cases": None,
    "default_m": 0,
    "case_m": 1,
    "b": "",
}
_HITOMI_GG_TTL = 60.0  # 秒


def extract_hitomi_id(text: str) -> int:
    """从文本中提取 hitomi.la 图库 ID。

    优先：…/slug-4091293.html 末尾连字符后的 ID（避免 chapter-4 误匹配）。
    其次：…/galleries/4091293.html；再退回纯数字 / 文本中最长的候选 ID。
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("空文本")
    # 1) /galleries/{id}.html
    m = _HITOMI_GALLERIES_ID_RE.search(text)
    if m:
        return int(m.group(1))
    # 2) /type/…-{id}.html  （标准阅读/详情页）
    m = _HITOMI_ID_RE.search(text)
    if m:
        return int(m.group(1))
    # 3) 纯数字
    if re.fullmatch(r"\d{4,10}", text):
        return int(text)
    # 4) 任意 hitomi URL：取 .html 前最后一个 4～10 位数字
    m2 = re.search(
        r"hitomi\.la/[^\s\"'<>]*?-(\d{4,10})(?:\.html)?(?:[#?\s]|$)",
        text,
        re.I,
    )
    if m2:
        return int(m2.group(1))
    # 5) 文本中所有候选，取最长（通常是真正的 gallery id）
    cands = re.findall(r"(\d{5,10})", text)
    if cands:
        return int(max(cands, key=len))
    raise ValueError("未找到 hitomi.la 图库 ID（请粘贴图库/阅读页链接）")


def _hitomi_fetch_text(session, path: str, log=None) -> str:
    """从 ltn 主机拉文本；多 host 轮换 + 重试。"""
    import time as _time
    last_err = None
    for attempt in range(3):
        for host in _HITOMI_LTN_HOSTS:
            url = f"https://{host}{path}"
            try:
                r = session.get(url, timeout=30, headers={"Referer": "https://hitomi.la/"})
                if r.status_code == 404:
                    last_err = RuntimeError(f"404 {url}")
                    continue
                r.raise_for_status()
                return r.text
            except Exception as e:
                last_err = e
                if log:
                    log(f"  ltn 主机失败 {host}：{e}", "warn")
        if attempt < 2:
            delay = (attempt + 1) * 2.0
            if log:
                log(f"  等待 {delay:.0f}s 后重试…", "info")
            _time.sleep(delay)
    raise RuntimeError(f"无法访问 Hitomi 元数据：{last_err}")


def _hitomi_load_gg(session, log=None, force: bool = False) -> tuple:
    """解析 gg.js → (cases:set, default_m:int, case_m:int, b:str)。

    对齐官网 common.js / download.js（gg.m 会周期性翻转 default/case）：
      gg.m(g) = (g 在 case 列表 ? case_m : default_m)
      例 A：var o=1; case: o=0  → default_m=1, case_m=0
      例 B：var o=0; case: o=1  → default_m=0, case_m=1  （当前）
      gg.s(h) = parseInt(末位+倒数2-3位, 16)
      full_path = gg.b + gg.s(h) + '/' + h
      webp 子域 = 'w' + (1 + gg.m(g))
    """
    now = time.time()
    cache = _HITOMI_GG_CACHE
    if (
        not force
        and cache.get("cases") is not None
        and (now - float(cache.get("ts") or 0)) < _HITOMI_GG_TTL
    ):
        return (
            cache["cases"],
            int(cache.get("default_m") or 0),
            int(cache.get("case_m") if cache.get("case_m") is not None else 1),
            cache["b"],
        )
    if log:
        log("拉取 gg.js（图床路由，与官网 Download 一致）…", "info")
    text = _hitomi_fetch_text(session, "/gg.js", log=log)
    cases = set(int(x) for x in re.findall(r"case\s+(\d+)\s*:", text))
    if not cases:
        raise RuntimeError("gg.js 解析失败：未找到 case 列表（算法可能已更新）")
    # m 函数：var o = D; switch … case: o = C; break; return o;
    mo = re.search(r"var\s+o\s*=\s*(\d+)\s*;", text)
    default_m = int(mo.group(1)) if mo else 0
    case_assigns = re.findall(r"o\s*=\s*(\d+)\s*;\s*break", text)
    if case_assigns:
        case_m = int(case_assigns[-1])
    else:
        # 兜底：与 default 相反
        case_m = 0 if default_m else 1
    mb = re.search(r"b:\s*'([^']+)'", text)
    if not mb:
        mb = re.search(r'b:\s*"([^"]+)"', text)
    b = mb.group(1) if mb else ""
    if not b:
        raise RuntimeError("gg.js 解析失败：未找到 b 路径前缀")
    if not b.endswith("/"):
        b = b + "/"
    cache["ts"] = now
    cache["cases"] = cases
    cache["default_m"] = default_m
    cache["case_m"] = case_m
    cache["b"] = b
    if log:
        log(
            f"gg.js 就绪 · cases={len(cases)} · m=({default_m}/{case_m}) · b={b}",
            "ok",
        )
    return cases, default_m, case_m, b


def _hitomi_gg_s(hash_: str) -> str:
    """官网 gg.s(h)：hash 末 3 位重排后的十进制字符串。"""
    h = (hash_ or "").strip()
    if len(h) < 3:
        raise ValueError(f"无效 hash：{hash_!r}")
    m = re.search(r"(..)(.)$", h)
    if not m:
        raise ValueError(f"无效 hash：{hash_!r}")
    return str(int(m.group(2) + m.group(1), 16))


def _hitomi_gg_m(code: int, cases: set, default_m: int = 0, case_m: int = 1) -> int:
    """官网 gg.m(g)：命中 case → case_m，否则 default_m。"""
    return int(case_m) if int(code) in cases else int(default_m)


def _hitomi_webp_url(
    hash_: str, cases: set, default_m: int, case_m: int, b: str
) -> str:
    """按官网 download.js：url_from_url_from_hash(..., 'webp') 拼直链。

    必须带 Referer: https://hitomi.la/ 才能 200，否则 CDN 常回 404 HTML。
    """
    h = (hash_ or "").strip()
    code_s = _hitomi_gg_s(h)
    code = int(code_s)
    # subdomain_from_url(dir=webp)：retval='w' + (1+gg.m(g))
    sub = "w" + str(1 + _hitomi_gg_m(code, cases, default_m, case_m))
    # full_path_from_hash：gg.b + gg.s(h) + '/' + h
    path = f"{b}{code_s}/{h}.webp"
    return f"https://{sub}.{_HITOMI_CDN_DOMAIN}/{path}"


def _hitomi_zip_entry_name(orig_name: str, index: int) -> str:
    """官网：image.name 扩展名改成 webp（如 01.png → 01.webp）。"""
    raw = (orig_name or "").strip() or f"{index:04d}.png"
    base = os.path.basename(raw.replace("\\", "/"))
    if "." in base:
        stem = base.rsplit(".", 1)[0]
    else:
        stem = base
    stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", stem).strip(" .") or f"{index:04d}"
    return f"{stem}.webp"


def debug_hitomi_gallery(url_or_id, *, sample: int = 8, log=None) -> dict:
    """Hitomi 调试：官网 Download 机制说明 + gg/webp 直链抽样。

    重要结论（与 tools/hitomi_zip_debug.py 一致）：
      官网「Download」= 浏览器内逐张拉 webp + JSZip 打包，**没有**服务端整包 .zip。
      主程序 HitomiZipDownloadWorker 即复刻该流程。

    完整取证/实测打包请运行：
      python tools/hitomi_zip_debug.py <链接或ID>
    """
    from datetime import datetime

    lines = []

    def _lg(msg, level="info"):
        lines.append(f"[{level}] {msg}")
        if log:
            try:
                log(msg, level)
            except Exception:
                pass

    report = {
        "ok": False,
        "gallery_id": None,
        "title": "",
        "zip_name": "",
        "gg": {},
        "sample": [],
        "ok_n": 0,
        "fail_n": 0,
        "report_path": "",
        "error": "",
        "mechanism": "client_jszip",  # 非 server_zip
        "server_zip": False,
    }
    try:
        gid = extract_hitomi_id(str(url_or_id))
    except Exception as e:
        report["error"] = str(e)
        _lg(str(e), "err")
        return report
    report["gallery_id"] = gid
    _lg(f"图库 ID：{gid}", "info")
    _lg(
        "官网 Download = 客户端 JSZip（download.js 逐张 webp），无服务端整包 zip",
        "info",
    )
    try:
        session = _make_session("")
        # 快速确认 download.js 仍是客户端打包
        try:
            dj = session.get(
                f"https://{_HITOMI_LTN_HOSTS[0]}/download.js",
                timeout=20,
                headers={"Referer": "https://hitomi.la/"},
            )
            if dj.status_code == 200 and "JSZip" in (dj.text or ""):
                report["mechanism"] = "client_jszip"
                report["server_zip"] = False
                _lg("download.js 含 JSZip · 确认客户端打包", "ok")
            else:
                _lg(f"download.js 异常 HTTP {dj.status_code}，仍按客户端流程测直链", "warn")
        except Exception as e:
            _lg(f"拉 download.js 跳过：{e}", "warn")

        cases, default_m, case_m, b = _hitomi_load_gg(
            session, log=_lg, force=True
        )
        report["gg"] = {
            "cases": len(cases),
            "default_m": default_m,
            "case_m": case_m,
            "b": b,
        }
        info = parse_hitomi_gallery(
            session, gid, log=_lg, cancel_flag=None
        )
        title = info.get("title") or f"hitomi_{gid}"
        zip_base = _safe_folder_name(title, "hitomi")
        report["title"] = title
        report["zip_name"] = f"{zip_base}.zip"
        _lg(f"标题：{title}", "ok")
        _lg(f"官网风格 zip 名：{report['zip_name']}", "ok")
        images = info.get("images") or []
        n = min(max(1, int(sample)), len(images))
        ok_n = fail_n = 0
        for it in images[:n]:
            url = it.get("url") or ""
            # 强制用最新 gg 重算
            h = (it.get("hash") or "").strip()
            if h:
                url = _hitomi_webp_url(h, cases, default_m, case_m, b)
            row = {
                "name": it.get("zip_name") or it.get("name"),
                "url": url,
                "status": 0,
                "bytes": 0,
                "content_type": "",
                "magic": "",
                "ok": False,
            }
            try:
                r = session.get(
                    url,
                    headers={
                        "Referer": "https://hitomi.la/",
                        "Accept": "image/webp,image/*,*/*;q=0.8",
                    },
                    timeout=(15, 60),
                )
                row["status"] = int(r.status_code)
                row["bytes"] = len(r.content or b"")
                row["content_type"] = (r.headers.get("Content-Type") or "")[:60]
                magic = (r.content or b"")[:12]
                row["magic"] = magic[:4].hex()
                is_webp = (
                    len(magic) >= 12
                    and magic[:4] == b"RIFF"
                    and magic[8:12] == b"WEBP"
                )
                row["ok"] = r.status_code == 200 and is_webp and row["bytes"] > 256
                if row["ok"]:
                    ok_n += 1
                    _lg(
                        f"  ✓ {row['name']} HTTP {row['status']} {row['bytes']}B webp",
                        "ok",
                    )
                else:
                    fail_n += 1
                    _lg(
                        f"  ✗ {row['name']} HTTP {row['status']} "
                        f"ct={row['content_type']} magic={row['magic']}",
                        "warn",
                    )
            except Exception as e:
                fail_n += 1
                row["error"] = str(e)
                _lg(f"  ✗ {row['name']}：{e}", "err")
            report["sample"].append(row)
        report["ok_n"] = ok_n
        report["fail_n"] = fail_n
        report["ok"] = fail_n == 0 and ok_n > 0
        _lg(
            f"抽样 {n} 张：成功 {ok_n} · 失败 {fail_n}"
            + (" · 路由正常" if report["ok"] else " · 请检查 gg.m / b"),
            "ok" if report["ok"] else "warn",
        )
        _lg(
            "完整取证/整包实测：python tools/hitomi_zip_debug.py <链接>",
            "info",
        )
    except Exception as e:
        report["error"] = str(e)
        _lg(f"调试失败：{e}", "err")

    # 落盘
    try:
        from utils.app_paths import records_file
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = records_file(f"hitomi_debug_{stamp}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("Hitomi 直链调试报告\n")
            f.write(f"time: {stamp}\n")
            f.write(f"input: {url_or_id}\n")
            f.write(f"gallery_id: {report.get('gallery_id')}\n")
            f.write(f"title: {report.get('title')}\n")
            f.write(f"zip_name: {report.get('zip_name')}\n")
            f.write(f"mechanism: {report.get('mechanism')} (server_zip={report.get('server_zip')})\n")
            f.write(f"gg: {report.get('gg')}\n")
            f.write(f"ok_n/fail_n: {report.get('ok_n')}/{report.get('fail_n')}\n")
            f.write(f"error: {report.get('error')}\n")
            f.write(
                "note: 官网 Download 为客户端 JSZip，无服务端整包；"
                "详见 tools/hitomi_zip_debug.py\n\n"
            )
            for row in report.get("sample") or []:
                f.write(
                    f"{'OK' if row.get('ok') else 'FAIL'} "
                    f"{row.get('name')} HTTP {row.get('status')} "
                    f"{row.get('bytes')}B {row.get('content_type')}\n"
                    f"  {row.get('url')}\n"
                )
            f.write("\n── log ──\n")
            f.write("\n".join(lines))
            f.write("\n")
        report["report_path"] = path
        _lg(f"报告已写入：{path}", "ok")
    except Exception as e:
        _lg(f"写报告失败：{e}", "warn")
    return report


def parse_hitomi_gallery(session, gallery_id, log=None, cancel_flag=None, title_callback=None) -> dict:
    """解析 hitomi.la 图库。

    与官网「Download」按钮同源：只取 webp 直链，下载阶段再打成 zip。
    """
    gid = int(gallery_id)
    if log:
        log(f"正在获取图库 {gid} …", "info")

    def _cancelled():
        return bool(cancel_flag and cancel_flag[0])

    if _cancelled():
        raise RuntimeError("用户取消")

    raw = _hitomi_fetch_text(session, f"/galleries/{gid}.js", log=log)
    if _cancelled():
        raise RuntimeError("用户取消")
    # var galleryinfo = {...};
    body = raw.strip()
    if "galleryinfo" in body[:80]:
        body = body.split("=", 1)[1].strip().rstrip(";").strip()
    try:
        data = json.loads(body)
    except Exception as e:
        raise RuntimeError(f"图库元数据 JSON 解析失败：{e}") from e

    # 官网 gallery.js：download_gallery(japanese_title || title)
    title = (
        data.get("japanese_title") or data.get("title") or f"hitomi_{gid}"
    ).strip()
    if callable(title_callback):
        try:
            if title_callback(title) is True:
                return {"record_hit": title}
        except Exception:
            pass
    files = data.get("files") or []
    if not files:
        raise RuntimeError("图库无图片列表")

    # 使用缓存的 gg.js（60s TTL，批处理时避免逐条刷取）
    cases, default_m, case_m, b = _hitomi_load_gg(session, log=log, force=False)
    if _cancelled():
        raise RuntimeError("用户取消")

    images = []
    referer = "https://hitomi.la/"
    source_url = f"https://hitomi.la/galleries/{gid}.html"
    for i, fi in enumerate(files):
        if _cancelled():
            raise RuntimeError("用户取消")
        if not isinstance(fi, dict):
            continue
        h = (fi.get("hash") or "").strip()
        if not h:
            continue
        # 官网 Download 固定 dir='webp'
        url = _hitomi_webp_url(h, cases, default_m, case_m, b)
        zip_name = _hitomi_zip_entry_name(fi.get("name") or "", i + 1)
        name = f"{i + 1:04d}"  # UI 卡序号
        images.append({
            "url": url,
            "url_alts": [],
            "referer": referer,
            "index": i + 1,
            "name": name,
            "zip_name": zip_name,
            "ext": ".webp",
            "hash": h,
        })

    if not images:
        raise RuntimeError("未能生成任何图片地址")

    if log:
        log(
            f"解析完成：{title[:60]} · {len(images)} 张 · 将打成单个 .zip"
            f"（官网 Download 同款：客户端打包，无服务端整包）",
            "ok",
        )

    return {
        "title": title,
        "site": "hitomi.la",
        "source_url": source_url,
        "gallery_id": gid,
        "images": images,
        "download_as_zip": True,
    }


_NHENTAI_GALLERY_RE = re.compile(
    r"nhentai\.net/g/(\d+)",
    re.I,
)
_NHENTAI_CDN = "https://i.nhentai.net/"
_NHENTAI_REFERER = "https://nhentai.net/"
_NHENTAI_PAGE_EXT = {".webp", ".jpg", ".jpeg", ".png", ".gif"}


def extract_nhentai_id(text: str) -> int:
    """从文本中提取 nhentai.net 图库 ID。只认 /g/数字/。"""
    m = _NHENTAI_GALLERY_RE.search(text or "")
    if not m:
        raise ValueError("未找到 nhentai.net 图库 ID（请粘贴 /g/数字/ 链接）")
    return int(m.group(1))


def parse_nhentai_gallery(session, gallery_id, log=None, cancel_flag=None, title_callback=None) -> dict:
    """解析 nhentai.net 图库。

    元数据走 /api/v2/galleries/{id}。图片地址是
    https://i.nhentai.net/ 加上 pages[].path，下载时要带 Referer。
    """
    gid = int(gallery_id)

    def _cancelled():
        return bool(cancel_flag and cancel_flag[0])

    if _cancelled():
        raise RuntimeError("用户取消")
    if log:
        log(f"正在获取图库 {gid} …", "info")
    api = f"https://nhentai.net/api/v2/galleries/{gid}"
    try:
        resp = session.get(
            api,
            headers={
                "Referer": f"https://nhentai.net/g/{gid}/",
                "Accept": "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise RuntimeError(f"图库元数据获取失败：{e}") from e
    if not isinstance(data, dict):
        raise RuntimeError("图库元数据不是 JSON 对象")
    if _cancelled():
        raise RuntimeError("用户取消")

    title_obj = data.get("title") if isinstance(data.get("title"), dict) else {}
    title = (
        title_obj.get("japanese")
        or title_obj.get("english")
        or title_obj.get("pretty")
        or f"nhentai_{gid}"
    )
    title = str(title).strip() or f"nhentai_{gid}"
    if callable(title_callback):
        try:
            if title_callback(title) is True:
                return {"record_hit": title}
        except Exception:
            pass

    pages = [p for p in (data.get("pages") or []) if isinstance(p, dict)]
    try:
        pages.sort(key=lambda p: int(p.get("number") or 0))
    except (TypeError, ValueError):
        pass
    if not pages:
        raise RuntimeError("图库无图片列表")

    images = []
    for i, page in enumerate(pages):
        if _cancelled():
            raise RuntimeError("用户取消")
        path = str(page.get("path") or "").strip().lstrip("/")
        if not path:
            continue
        ext = os.path.splitext(path)[1].lower()
        if ext not in _NHENTAI_PAGE_EXT:
            ext = ".webp"
        if path.lower().startswith("http://") or path.lower().startswith("https://"):
            url = path
        else:
            url = _NHENTAI_CDN + path
        name = f"{i + 1:04d}"
        images.append({
            "url": url,
            "url_alts": [],
            "referer": _NHENTAI_REFERER,
            "index": i + 1,
            "name": name,
            "zip_name": f"{name}{ext}",
            "ext": ext,
        })
    if not images:
        raise RuntimeError("未能生成任何图片地址")
    if log:
        log(f"解析完成：{title[:60]} · {len(images)} 张 · 将打成单个 .zip", "ok")
    return {
        "title": title,
        "site": "nhentai.net",
        "source_url": f"https://nhentai.net/g/{gid}/",
        "gallery_id": gid,
        "images": images,
        "download_as_zip": True,
    }


def parse_pixiv_page(session, url: str, log=None, cancel_flag=None) -> dict:
    """解析 pixiv.net/artworks/{id}，提取图片 URL 列表。"""
    m = _PIXIV_ARTWORK_RE.search(url)
    if not m:
        raise RuntimeError("不是有效的 pixiv 作品链接")
    illust_id = m.group(1)

    if log:
        log(f"正在获取作品 {illust_id} …", "info")

    # pixiv 严格检查 Referer + 浏览器头
    headers = {
        "Referer": "https://www.pixiv.net/",
        "Origin": "https://www.pixiv.net",
        "Accept": "application/json, text/plain, */*",
    }

    data = None
    # 优先使用 pixiv 内部 AJAX API（更可靠）
    api_url = f"https://www.pixiv.net/ajax/illust/{illust_id}"
    try:
        r = session.get(api_url, headers=headers, timeout=30)
        r.raise_for_status()
        data = r.json()
    except Exception:
        if log:
            log("AJAX 接口失败，尝试解析页面…", "warn")

    # 回退：从 HTML meta 标签提取
    if not data or not isinstance(data, dict):
        try:
            r = session.get(url, headers={"Referer": "https://www.pixiv.net/"}, timeout=30)
            r.raise_for_status()
            body = r.text
            preload_m = _PIXIV_PRELOAD_RE.search(body)
            if not preload_m:
                raise RuntimeError(
                    "无法从页面提取作品数据。公开作品可直接下载；需要登录的作品会失败。"
                )
            raw = html_lib.unescape(preload_m.group(1))
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError(
                "无法从页面提取作品数据。公开作品可直接下载；需要登录的作品会失败。"
            )

    if not data or not isinstance(data, dict):
        raise RuntimeError(
            "获取作品数据失败。公开作品可直接下载；需要登录的作品会失败。"
        )

    # 从 AJAX 响应中提取 illust 数据
    illust_data = None
    if "body" in data:
        illust_data = data["body"]
    elif "illust" in data:
        illust_data = (data.get("illust") or {}).get(illust_id)

    if not illust_data or not isinstance(illust_data, dict):
        raise RuntimeError(f"JSON 中未找到作品 {illust_id}，可能需要登录")

    title = illust_data.get("title") or illust_data.get("illustTitle") or f"pixiv_{illust_id}"
    page_count = int(illust_data.get("pageCount") or 1)
    urls = illust_data.get("urls") or {}
    original = urls.get("original") or ""

    if not original:
        raise RuntimeError("无法获取原始图片地址（可能需要登录）")

    # 注意：i.pximg.net 的防盗链校验只认「裸域名」Referer（https://www.pixiv.net/），
    # 用带 /artworks/xxxx 路径的完整页面地址当 Referer 会被判定不匹配而返回 403。
    # （pixiv.net 页面本身/AJAX 接口不做这个限制，所以解析阶段用完整 url 没问题，
    # 只有真正请求图片 CDN 时才需要这个裸域名。）
    img_referer = "https://www.pixiv.net/"

    images = []
    if page_count <= 1:
        images.append({
            "url": original,
            "referer": img_referer,
            "index": 0,
            "name": "0001",
        })
    else:
        # 多页作品：original 是 _p0，后续页替换 _p\d+ → _p{pi}
        base, ext = os.path.splitext(original)
        # 去掉末尾已有页码（如 _p0），稍后统一加 _p{pi}
        base_no_p = re.sub(r'_p\d+$', '', base)
        for pi in range(page_count):
            pn = f"{base_no_p}_p{pi}{ext}"
            images.append({
                "url": pn,
                "referer": img_referer,
                "index": pi,
                "name": f"{pi:04d}",
            })

    if log:
        log(f"解析完成：{title} · {len(images)} 张", "ok")

    return {
        "site": "pixiv.net",
        "title": _sanitize_title(title),
        "source_url": url,
        "images": images,
        "filecount": len(images),
    }


def _sanitize_title(title: str) -> str:
    t = (title or "").strip()
    t = re.sub(r'[\\/:*?"<>|]', "_", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:80] if t else "pixiv"


# ── 常量 / 正则 ──────────────────────────────────────────────────────────────

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_EH_GALLERY_RE = re.compile(
    r"https?://(?:e-hentai\.org|exhentai\.org)/g/(\d+)/([0-9a-fA-F]+)/?",
    re.I,
)
_EH_PAGE_RE = re.compile(
    r"https?://(?:e-hentai\.org|exhentai\.org)/s/([0-9a-fA-F]+)/(\d+)-(\d+)",
    re.I,
)
# 图库缩略图 → 阅读页（绝对 URL 或站内相对 /s/…）
_EH_SHOW_HREF_RE = re.compile(
    r'href=["\']((?:https?://(?:e-hentai\.org|exhentai\.org))?/s/[0-9a-fA-F]+/\d+-\d+)["\']',
    re.I,
)
_EH_IMG_ID_RE = re.compile(
    r'<img[^>]+id=["\']img["\'][^>]+src=["\']([^"\']+)["\']',
    re.I,
)
_EH_IMG_ID_RE2 = re.compile(
    r'<img[^>]+src=["\']([^"\']+)["\'][^>]+id=["\']img["\']',
    re.I,
)
_EH_TITLE_RE = re.compile(
    r'<h1[^>]*id=["\']gn["\'][^>]*>(.*?)</h1>',
    re.I | re.S,
)
_EH_FILECOUNT_RE = re.compile(
    r"(?:Length|页数|ファイル数)[:\s]*</td>\s*<td[^>]*>\s*(\d+)\s*(?:pages?|页|ページ)",
    re.I,
)
_EH_FILECOUNT_RE2 = re.compile(r"(\d+)\s+pages?", re.I)
_EH_NEXT_RE = re.compile(
    r'<a\s+id=["\']next["\'][^>]+href=["\']([^"\']+)["\']',
    re.I,
)
_EH_SKIP_HATH_RE = re.compile(
    r"You have exceeded your image viewing limits|This IP address has been|Your IP address has been temporarily banned",
    re.I,
)

_GENERIC_IMG_ATTRS = (
    r'src=["\']([^"\']+)["\']',
    r'data-src=["\']([^"\']+)["\']',
    r'data-original=["\']([^"\']+)["\']',
    r'data-lazy-src=["\']([^"\']+)["\']',
    r'data-url=["\']([^"\']+)["\']',
    r'data-full=["\']([^"\']+)["\']',
    r'content=["\'](https?://[^"\']+\.(?:jpe?g|png|webp|gif|bmp|avif)[^"\']*)["\']',
)
_SRCSET_RE = re.compile(r'srcset=["\']([^"\']+)["\']', re.I)
_IMG_EXT_RE = re.compile(
    r"\.(jpe?g|png|webp|gif|bmp|avif|jfif)(?:\?|#|$)",
    re.I,
)
_SKIP_URL_HINTS = (
    "logo", "avatar", "icon", "sprite", "emoji", "badge",
    "button", "pixel", "tracker", "ads.", "doubleclick",
    "favicon", "1x1", "blank.", "spacer",
)


def _append_project_name(text: str, project: str, max_len: int = 56) -> str:
    """状态行后缀：追加项目名（下载目录名），过长截断并避免重复拼接。"""
    name = (project or "").strip()
    if not name:
        return text or ""
    if len(name) > max_len:
        name = name[: max_len - 1].rstrip(" .") + "…"
    base = (text or "").rstrip()
    if not base:
        return name
    # 已含同名则不重复（解析成功行、已打包 zip 行等）
    if name in base or base.endswith(name):
        return base
    return f"{base} · {name}"


def _status_needs_project(text: str) -> bool:
    """下载过程/完成后的状态行需要带项目名。"""
    s = (text or "").strip()
    if not s:
        return False
    keys = (
        "已下 ", "已下", "完成：", "准备下载", "下载中",
        "% ·", "%·", "已打包", "失败", "仍缺",
    )
    return any(k in s for k in keys)


def _safe_folder_name(name: str, fallback: str = "gallery", max_len: int = 80) -> str:
    """生成可在 Windows 上安全落盘的目录名。

    注意：Windows 创建目录时会剥掉路径段末尾的空格/点，但 open() 仍用原字符串，
    若截断后留下尾随空格，会出现「makedirs 成功、写文件报 ENOENT」的坑。
    因此必须：html 反转义 → 替换非法字符 → 截断 → **再次** strip 尾部空格/点。
    """
    name = html_lib.unescape(name or "").strip()
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name)
    # 压缩连续空白 / 下划线，避免难读路径
    name = re.sub(r"[ \t]+", " ", name)
    name = re.sub(r"_+", "_", name)
    name = name.strip(" .") or fallback
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .") or fallback
    # Windows 保留设备名（CON/PRN/…）不能作目录名
    if re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", name):
        name = f"_{name}"
    return name


def _guess_ext(url: str, content_type: str = "") -> str:
    path = urlparse(url).path
    m = re.search(r"\.(jpe?g|png|webp|gif|bmp|avif|jfif)$", path, re.I)
    if m:
        ext = m.group(1).lower()
        return "jpg" if ext in ("jpeg", "jfif") else ext
    ct = (content_type or "").lower()
    if "jpeg" in ct or "jpg" in ct:
        return "jpg"
    if "png" in ct:
        return "png"
    if "webp" in ct:
        return "webp"
    if "gif" in ct:
        return "gif"
    if "avif" in ct:
        return "avif"
    return "jpg"


def _guess_ext_from_file(path: str) -> str:
    """从文件头魔数推测扩展名。"""
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except Exception:
        return ""
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"GIF8"):
        return "gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    if head[4:12] == b"ftypavif":
        return "avif"
    return ""


def _looks_like_image_url(url: str) -> bool:
    if not url or url.startswith("data:"):
        return False
    low = url.lower()
    if any(h in low for h in _SKIP_URL_HINTS):
        return False
    if _IMG_EXT_RE.search(low):
        return True
    # e-hentai / 常见 CDN 无扩展名直链
    if any(k in low for k in (
        "hath.network", "ehgt.org", "exhentai.org", "e-hentai.org",
        "i.nhentai", "cdn.", "/full/", "/original/", "img.",
    )):
        return True
    return False


def extract_url_from_text(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ValueError("空文本")
    m = re.search(r"(https?://[^\s<>\"']+)", text, re.I)
    if m:
        return m.group(1).rstrip(").,];'\"")
    if text.startswith("www."):
        return "https://" + text.split()[0].rstrip(").,];'\"")
    raise ValueError("未找到有效的 http(s) 链接")


def _batch_line_matches_url(line: str, url: str) -> bool:
    """记录文件行是否对应当前 URL（整行/包含/尾斜杠/分享文案）。"""
    a = (line or "").strip()
    b = (url or "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    a0, b0 = a.rstrip("/"), b.rstrip("/")
    if a0 and b0 and a0 == b0:
        return True
    if b in a or b0 in a or a in b or a0 in b0:
        return True
    try:
        m = re.search(r"(https?://[^\s<>\"']+)", a, re.I)
        if m:
            u = m.group(1).rstrip(").,];'\"")
            if u == b or u.rstrip("/") == b0:
                return True
    except Exception:
        pass
    return False


def _batch_remove_url_from_file(path: str, url: str) -> bool:
    """从批处理记录文件中删除匹配 url 的第一行。成功返回 True。"""
    path = (path or "").strip()
    url = (url or "").strip()
    if not path or not url or not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            lines = f.readlines()
    except Exception:
        return False
    new_lines = []
    found = False
    for line in lines:
        if not found and _batch_line_matches_url(line, url):
            found = True
            continue
        new_lines.append(line)
    if not found:
        return False
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except Exception:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False


def _find_unified_batch_engine(widget):
    """向上查找正在跑自动下载的 PageVideo（MainWindow.page_douyin）。"""
    w = widget
    while w is not None:
        if hasattr(w, "notify_batch_item_done") and getattr(w, "_batch_mode", False):
            return w
        pv = getattr(w, "page_douyin", None)
        if (
            pv is not None
            and hasattr(pv, "notify_batch_item_done")
            and getattr(pv, "_batch_mode", False)
        ):
            return pv
        try:
            w = w.parent()
        except Exception:
            break
    return None


def _make_session(cookie_path: str = "", *, trust_env: bool = False) -> "req_lib.Session":
    """图集请求会话。cookie 参数保留，避免旧调用要改签名。

    默认不走系统代理：坏代理会让 e-hentai / hitomi 整本失败。
    Pixiv 解析要传 trust_env=True，和后面 curl 下载用的系统代理一致。
    """
    del cookie_path
    if not HAS_REQUESTS:
        raise RuntimeError("未安装 requests，请 pip install requests")
    s = req_lib.Session()
    s.trust_env = bool(trust_env)
    s.headers.update({
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    return s


# ── 解析引擎 ─────────────────────────────────────────────────────────────────

def eh_api_metadata(session, gid: int, token: str) -> dict:
    """e-hentai 官方 API：标题 / 页数等。失败返回 {}。"""
    try:
        r = session.post(
            "https://api.e-hentai.org/api.php",
            json={"method": "gdata", "gidlist": [[gid, token]], "namespace": 1},
            timeout=20,
        )
        r.raise_for_status()
        data = r.json()
        meta = (data.get("gmetadata") or [None])[0] or {}
        if meta.get("error"):
            return {}
        return meta
    except Exception:
        return {}


def _eh_show_page_num(show_url: str) -> int:
    """阅读页 URL …/s/token/gid-页码 → 1-based 页码；失败返回 0。"""
    m = _EH_PAGE_RE.search(show_url or "")
    if not m:
        return 0
    try:
        return int(m.group(3))
    except (TypeError, ValueError):
        return 0


def _eh_normalize_only_indices(only_indices) -> set:
    """把 442 / '0442' / '0442.jpg' 等统一成 1-based 页码集合。"""
    out = set()
    for x in only_indices or []:
        if x is None:
            continue
        if isinstance(x, int):
            if x > 0:
                out.add(int(x))
            continue
        s = os.path.splitext(str(x).strip())[0]
        m = re.search(r"(\d+)$", s)
        if m:
            try:
                n = int(m.group(1))
            except ValueError:
                continue
            if n > 0:
                out.add(n)
    return out


def _eh_collect_show_links(html: str, host: str = "e-hentai.org"):
    """从图库缩略图 HTML 收集阅读链。

    返回 (ordered_urls, page_num→url)。相对路径 /s/… 会补成 https://{host}/s/…
    """
    ordered = []
    by_page = {}
    seen = set()
    host = (host or "e-hentai.org").strip() or "e-hentai.org"
    for hm in _EH_SHOW_HREF_RE.finditer(html or ""):
        u = (hm.group(1) or "").strip()
        if u.startswith("/s/"):
            u = f"https://{host}{u}"
        if u in seen:
            continue
        seen.add(u)
        ordered.append(u)
        pn = _eh_show_page_num(u)
        if pn > 0 and pn not in by_page:
            by_page[pn] = u
    return ordered, by_page


def parse_eh_gallery(
    session,
    url: str,
    log=None,
    cancel_flag=None,
    title_callback=None,
    only_indices=None,
    image_callback=None,
    meta_callback=None,
) -> dict:
    """解析 e-hentai / exhentai 图库，返回 {title, images:[{url,referer,index,name}], site}。

    title_callback 在首次取得标题时调用；返回 True 表示命中已下记录，立即结束解析。
    only_indices:
      若给出（1-based 页码或 '0442' 等），只解析这些页：
        · 缩略图只翻可能含目标的分页
        · 阅读页只打开目标页
      全本解析时保持 only_indices=None（原逻辑）。
    """
    m = _EH_GALLERY_RE.search(url)
    if not m:
        raise ValueError("不是 e-hentai / exhentai 图库链接（/g/数字/token/）")
    gid, token = int(m.group(1)), m.group(2)
    host = "exhentai.org" if "exhentai.org" in url.lower() else "e-hentai.org"
    base = f"https://{host}/g/{gid}/{token}/"
    only = _eh_normalize_only_indices(only_indices)
    selective = bool(only)

    if log:
        if selective:
            prev = "、".join(f"{n:04d}" for n in sorted(only)[:12])
            more = f" 等{len(only)}页" if len(only) > 12 else f" · 共{len(only)}页"
            log(f"识别为 {host} 图库 · gid={gid} · 定点补全 {prev}{more}", "info")
        else:
            log(f"识别为 {host} 图库 · gid={gid}", "info")

    meta = eh_api_metadata(session, gid, token)
    title = ""
    filecount = 0
    if meta:
        # API 偶发返回 HTML 实体（如 Foster&#039;s），必须反转义，否则目录名超长被截断后
        # 可能以空格结尾，触发 Windows「建得了目录、写不了文件」的 ENOENT
        title = html_lib.unescape(
            (meta.get("title_jpn") or meta.get("title") or "").strip()
        )
        try:
            filecount = int(meta.get("filecount") or 0)
        except (TypeError, ValueError):
            filecount = 0
        if log and title:
            log(f"API 标题：{title[:80]}", "ok")
        if log and filecount:
            log(f"API 页数：{filecount}", "info")

    def record_hit(name):
        if cancel_flag and cancel_flag[0]:
            raise RuntimeError("用户取消")
        if not callable(title_callback):
            return False
        try:
            return title_callback(name) is True
        except Exception:
            get_logger(__name__).debug("图库标题检查失败，继续解析", exc_info=True)
            return False

    api_title = title
    if api_title and record_hit(api_title):
        return {"record_hit": api_title}
    # API 没有标题才需要从 HTML 取名；已知重复的图库到此已经返回。
    r = session.get(base, timeout=30)
    r.raise_for_status()
    html = r.text
    if "exhentai.org" in host and ("sadpanda" in html.lower() or len(html) < 500):
        raise RuntimeError(
            "exhentai 需要登录才能查看（sad panda），公开解析无法下载。"
        )
    if "Content Warning" in html or "Offensive For Everyone" in html:
        # 跳过内容警告
        r = session.get(base + "?nw=session", timeout=30)
        r.raise_for_status()
        html = r.text

    if not title:
        tm = _EH_TITLE_RE.search(html)
        if tm:
            title = re.sub(r"<[^>]+>", "", tm.group(1)).strip()
            title = html_lib.unescape(title)
    if not filecount:
        fm = _EH_FILECOUNT_RE.search(html) or _EH_FILECOUNT_RE2.search(html)
        if fm:
            try:
                filecount = int(fm.group(1))
            except ValueError:
                pass

    title = title or f"eh_{gid}"
    if log:
        log(f"图库：{title[:100]}", "ok")
    if not api_title and record_hit(title):
        return {"record_hit": title}

    # 目录已齐时不再翻缩略图、不再打开每一张阅读页。
    # 那些请求每个都要等网络，界面会长时间停在「解析中」，预下载也进不了下载。
    # meta_callback 收到 probe=True 时返回 False 表示跳过。
    if not selective and filecount > 0 and callable(meta_callback):
        try:
            keep_images = meta_callback({
                "title": title,
                "filecount": int(filecount),
                "source_url": base,
                "probe": True,
            })
        except Exception:
            keep_images = None
        if keep_images is False:
            if log:
                log(f"目录已有 {filecount} 张，跳过阅读页", "ok")
            images = [
                {
                    "url": "",
                    "referer": base,
                    "index": n,
                    "name": f"{n:04d}",
                }
                for n in range(1, filecount + 1)
            ]
            return {
                "site": host,
                "title": title,
                "source_url": base,
                "images": images,
                "filecount": filecount,
                "local_complete": True,
            }

    # 过滤非法页码
    if selective and filecount:
        bad = sorted(n for n in only if n > filecount)
        only = {n for n in only if 1 <= n <= filecount}
        if bad and log:
            log(f"忽略超出总页数的序号：{bad[:8]}{'…' if len(bad) > 8 else ''}", "warn")
        if not only:
            raise RuntimeError("定点页码均无效（超出图库页数或为空）")

    show_by_page = {}  # 1-based page_num -> show_url
    visited_thumb = set()

    def _ingest_thumb_html(html_text: str, *, keep_all: bool) -> int:
        """吞入一页缩略图 HTML。返回本页阅读链条数（未过滤）。"""
        ordered, by_page = _eh_collect_show_links(html_text, host=host)
        if keep_all:
            for u in ordered:
                pn = _eh_show_page_num(u)
                if pn > 0:
                    show_by_page.setdefault(pn, u)
                else:
                    # 无页码时按出现顺序兜底（极少见）
                    pass
        else:
            for pn, u in by_page.items():
                if pn in only:
                    show_by_page.setdefault(pn, u)
        return len(ordered)

    # ── 收集阅读页链接 ─────────────────────────────────────────────
    if not selective:
        # 全量：逐翻缩略图分页
        page_i = 0
        while True:
            if cancel_flag and cancel_flag[0]:
                raise Exception("用户取消")
            page_url = base if page_i == 0 else f"{base}?p={page_i}"
            if page_i > 0:
                r = session.get(page_url, timeout=30)
                r.raise_for_status()
                html = r.text
            found = _ingest_thumb_html(html, keep_all=True)
            visited_thumb.add(page_i)
            if log:
                log(
                    f"  缩略图第 {page_i + 1} 页：+{found} 条阅读链（累计 {len(show_by_page)}）",
                    "inline:thumb",
                )
            if found == 0:
                break
            if filecount and len(show_by_page) >= filecount:
                break
            if f"?p={page_i + 1}" not in html and f"&p={page_i + 1}" not in html:
                if not re.search(rf'href=["\'][^"\']*[?&]p={page_i + 1}["\']', html):
                    break
            page_i += 1
            if page_i > 200:
                break
            time.sleep(0.35)
    else:
        # 定点：先吃首页，估每页缩略图数，再只翻可能含目标的缩略图页
        _ingest_thumb_html(html, keep_all=False)
        # 用未过滤计数估 thumbs_per_page
        ordered_first, _ = _eh_collect_show_links(html, host=host)
        thumbs_per_page = len(ordered_first) or 20
        visited_thumb.add(0)
        if log:
            log(
                f"  缩略图首页：每页约 {thumbs_per_page} 张 · "
                f"已命中 {len(show_by_page)}/{len(only)}",
                "info",
            )

        def _still_needed():
            return sorted(only - set(show_by_page.keys()))

        needed_left = _still_needed()
        # 按目标页码推算缩略图分页（0-based p=）
        guess_pages = sorted({(n - 1) // thumbs_per_page for n in needed_left})
        for tp in guess_pages:
            if cancel_flag and cancel_flag[0]:
                raise Exception("用户取消")
            if tp in visited_thumb:
                continue
            page_url = base if tp == 0 else f"{base}?p={tp}"
            r = session.get(page_url, timeout=30)
            r.raise_for_status()
            html = r.text
            got = _ingest_thumb_html(html, keep_all=False)
            visited_thumb.add(tp)
            # 若本页实际张数与估计不同，后面会走兜底扫描
            if log:
                log(
                    f"  缩略图 p={tp}：本页链 {got} · 命中 {len(show_by_page)}/{len(only)}",
                    "inline:thumb",
                )
            if not _still_needed():
                break
            time.sleep(0.25)

        # 兜底：估计偏差时顺序补翻，直到齐或没有下一页
        needed_left = _still_needed()
        if needed_left:
            if log:
                log(
                    f"  定点未齐 {len(needed_left)} 页，顺序扫描缩略图…",
                    "warn",
                )
            max_thumb = 200
            if filecount and thumbs_per_page:
                max_thumb = min(
                    200, (filecount + thumbs_per_page - 1) // thumbs_per_page + 2
                )
            page_i = 0
            empty_streak = 0
            while needed_left and page_i < max_thumb:
                if cancel_flag and cancel_flag[0]:
                    raise Exception("用户取消")
                if page_i not in visited_thumb:
                    page_url = base if page_i == 0 else f"{base}?p={page_i}"
                    r = session.get(page_url, timeout=30)
                    r.raise_for_status()
                    html = r.text
                    got = _ingest_thumb_html(html, keep_all=False)
                    visited_thumb.add(page_i)
                    if got == 0:
                        empty_streak += 1
                        if empty_streak >= 2:
                            break
                    else:
                        empty_streak = 0
                    if log:
                        log(
                            f"  扫描 p={page_i} · 命中 {len(show_by_page)}/{len(only)}",
                            "inline:thumb",
                        )
                    needed_left = _still_needed()
                    if not needed_left:
                        break
                    # 无下一页
                    if f"?p={page_i + 1}" not in html and f"&p={page_i + 1}" not in html:
                        if not re.search(
                            rf'href=["\'][^"\']*[?&]p={page_i + 1}["\']', html
                        ):
                            # 仍可能跳页，继续试几个
                            pass
                    time.sleep(0.25)
                page_i += 1

        still = _still_needed()
        if still and log:
            prev = "、".join(f"{n:04d}" for n in still[:10])
            more = f" 等{len(still)}个" if len(still) > 10 else ""
            log(f"  缩略图未找到阅读链：{prev}{more}", "warn")

    if callable(meta_callback):
        try:
            meta_callback({
                "title": title,
                "filecount": int(filecount or 0),
                "source_url": base,
            })
        except Exception:
            pass

    if not show_by_page:
        raise RuntimeError("图库页未找到阅读链接（可能被拦或需要登录）")

    # 输出顺序：定点按页码；全量按页码（与 0001… 一致）
    page_nums = sorted(show_by_page.keys())
    show_pairs = [(pn, show_by_page[pn]) for pn in page_nums]

    if log:
        if selective:
            log(
                f"定点：{len(show_pairs)} 个阅读页待提取"
                f"（目标 {len(only)} · 缩略图翻了 {len(visited_thumb)} 页）",
                "ok",
            )
        else:
            log(f"共 {len(show_pairs)} 个阅读页，开始提取原图地址…", "info")

    images = []
    delay = 0.55
    total_show = len(show_pairs)
    for j, (page_num, show_url) in enumerate(show_pairs):
        if cancel_flag and cancel_flag[0]:
            raise Exception("用户取消")
        try:
            rr = session.get(show_url, timeout=30, headers={"Referer": base})
            rr.raise_for_status()
            body = rr.text
            if _EH_SKIP_HATH_RE.search(body):
                raise RuntimeError(
                    "触发 e-hentai 浏览限额 / IP 限制。\n"
                    "请稍后再试，或换网络 / 登录账号提高限额。"
                )
            im = _EH_IMG_ID_RE.search(body) or _EH_IMG_ID_RE2.search(body)
            if not im:
                # 备用：最大的 hath 图
                cand = re.findall(
                    r'src=["\'](https?://[^"\']*hath\.network[^"\']+)["\']',
                    body, re.I,
                )
                img_url = cand[0] if cand else ""
            else:
                img_url = im.group(1)
            if img_url:
                img_url = html_lib.unescape(img_url)
                alts = [
                    html_lib.unescape(u)
                    for u in re.findall(
                        r'src=["\'](https?://[^"\']*hath\.network[^"\']+)["\']',
                        body, re.I,
                    )
                    if html_lib.unescape(u) != img_url
                ]
                images.append({
                    "url": img_url,
                    "url_alts": alts[:6],
                    "referer": show_url,
                    "index": page_num,
                    "name": f"{page_num:04d}",
                })
                if selective:
                    images[-1]["reload_url"] = _eh_nl_href_from_show_html(body, show_url)
                if callable(image_callback):
                    try:
                        image_callback(dict(images[-1]))
                    except Exception:
                        pass
                if log and (
                    j == 0
                    or j + 1 == total_show
                    or (j + 1) % (1 if total_show <= 30 else 5) == 0
                ):
                    log(
                        f"  已提取 {j + 1}/{total_show}（页 {page_num:04d}）",
                        "inline:extract",
                    )
            else:
                if log:
                    log(f"  第 {page_num} 页未找到原图", "warn")
        except Exception as e:
            if "浏览限额" in str(e) or "IP 限制" in str(e):
                raise
            if log:
                log(f"  第 {page_num} 页失败：{e}", "warn")
        time.sleep(delay)

    if not images:
        raise RuntimeError("未能提取到任何原图地址")

    return {
        "site": host,
        "title": title,
        "source_url": base,
        "images": images,
        "filecount": filecount or (max(show_by_page.keys()) if show_by_page else len(images)),
        "selective": selective,
    }


def parse_generic_page(session, url: str, log=None) -> dict:
    """通用 HTML：抽取 img / data-src / srcset 等图片地址。"""
    if log:
        log("使用通用解析（HTML 图片标签）…", "info")
    r = session.get(url, timeout=30)
    r.raise_for_status()
    # 编码
    r.encoding = r.apparent_encoding or r.encoding or "utf-8"
    html = r.text
    base = r.url

    title = ""
    tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if tm:
        title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", tm.group(1))).strip()
    title = title or urlparse(base).netloc or "page"

    found = []
    seen = set()

    def _add(raw: str):
        if not raw:
            return
        raw = html_lib.unescape(raw.strip())
        if raw.startswith("//"):
            raw = "https:" + raw
        full = urljoin(base, raw)
        if full in seen:
            return
        if not _looks_like_image_url(full):
            return
        # 过滤明显缩略图过小路径（仍保留，很多站 full 也带 thumb 字样）
        seen.add(full)
        found.append(full)

    for pat in _GENERIC_IMG_ATTRS:
        for m in re.finditer(pat, html, re.I):
            _add(m.group(1))

    for m in _SRCSET_RE.finditer(html):
        # 取 srcset 里最大的一档
        parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
        best = ""
        best_w = -1
        for p in parts:
            bits = p.split()
            if not bits:
                continue
            u = bits[0]
            w = 0
            if len(bits) > 1 and bits[1].endswith("w"):
                try:
                    w = int(bits[1][:-1])
                except ValueError:
                    w = 0
            if w >= best_w:
                best_w = w
                best = u
        if best:
            _add(best)

    # 简单排序：优先带 full/original 的
    def _score(u: str) -> tuple:
        low = u.lower()
        s = 0
        if any(k in low for k in ("original", "full", "large", "master", "big")):
            s += 10
        if "thumb" in low or "small" in low or "preview" in low:
            s -= 5
        if _IMG_EXT_RE.search(low):
            s += 2
        return (-s, u)

    found.sort(key=_score)
    images = [
        {"url": u, "referer": base, "index": i + 1, "name": f"{i + 1:04d}"}
        for i, u in enumerate(found)
    ]
    if log:
        log(f"通用解析找到 {len(images)} 条图片地址", "ok" if images else "warn")
    if not images:
        raise RuntimeError(
            "页面上没有识别到图片地址。\n"
            "可能是动态加载（需浏览器）或需要登录。"
        )
    return {
        "site": urlparse(base).netloc,
        "title": title,
        "source_url": base,
        "images": images,
        "filecount": len(images),
    }


def parse_gallery_url(
    session,
    url: str,
    log=None,
    cancel_flag=None,
    title_callback=None,
    only_indices=None,
    image_callback=None,
    meta_callback=None,
) -> dict:
    url = (url or "").strip()
    if _EH_GALLERY_RE.search(url):
        return parse_eh_gallery(
            session,
            url,
            log=log,
            cancel_flag=cancel_flag,
            title_callback=title_callback,
            only_indices=only_indices,
            image_callback=image_callback,
            meta_callback=meta_callback,
        )
    # 单页 e-h 阅读链：尝试反查图库较复杂，先当通用
    if _EH_PAGE_RE.search(url):
        if log:
            log("这是单页阅读链接，请粘贴图库页 /g/数字/token/ 以下载整本", "warn")
        # 仍尝试只下这一页原图
        r = session.get(url, timeout=30)
        r.raise_for_status()
        body = r.text
        im = _EH_IMG_ID_RE.search(body) or _EH_IMG_ID_RE2.search(body)
        if not im:
            raise RuntimeError("无法从该阅读页提取原图；请改用图库链接")
        return {
            "site": urlparse(url).netloc,
            "title": f"page_{_EH_PAGE_RE.search(url).group(2)}",
            "source_url": url,
            "images": [{
                "url": html_lib.unescape(im.group(1)),
                "referer": url,
                "index": 1,
                "name": "0001",
            }],
            "filecount": 1,
        }
    return parse_generic_page(session, url, log=log)


def gallery_folder_path(save_dir: str, title: str) -> str:
    return os.path.join(save_dir, _safe_folder_name(title, "gallery"))


def _next_pixiv_seq_leaf(save_dir: str, safe_leaf: str) -> str:
    """Pixiv 同名目录：原名已被占用时，改用「原名01」…「原名99」。

    原名未占用则返回原名；01–99 都占用返回空串。
    序号占 2 位，原名过长时先截到 78，避免再过 _safe_folder_name(max_len=80) 把序号截掉。
    """
    save_dir = (save_dir or "").strip()
    leaf = (safe_leaf or "").strip() or "pixiv"
    if not save_dir:
        return leaf
    if not os.path.exists(os.path.join(save_dir, leaf)):
        return leaf
    stem = leaf if len(leaf) <= 78 else (leaf[:78].rstrip(" .") or "pixiv")
    for i in range(1, 100):
        cand = _safe_folder_name(f"{stem}{i:02d}", "pixiv")
        if cand == leaf:
            continue
        if not os.path.exists(os.path.join(save_dir, cand)):
            return cand
    return ""


def _numeric_name_candidates(stem: str) -> list:
    """0003 / 003 / 3 等补零变体（去重保序）。"""
    stem = os.path.splitext(str(stem or "").strip())[0]
    if not stem:
        return []
    out = [stem]
    if stem.isdigit():
        n = int(stem)
        out.extend((f"{n:05d}", f"{n:04d}", f"{n:03d}", f"{n:02d}", str(n)))
    seen = set()
    uniq = []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


_SKIP_STEM_EXT = {
    ".txt", ".part", ".tmp", ".json", ".html", ".htm", ".url", ".log",
}


def folder_image_stems(folder: str) -> set:
    """一次列出目录里已有图片的文件名主干（含小写）。"""
    stems = set()
    if not folder:
        return stems
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                stem, ext = os.path.splitext(entry.name)
                if not stem or entry.name.startswith(".") or ext.lower() in _SKIP_STEM_EXT:
                    continue
                try:
                    if entry.is_file() and entry.stat().st_size > 256:
                        stems.update((stem, stem.lower()))
                except OSError:
                    continue
    except OSError:
        pass
    return stems


def _stem_hit(stems: set, name: str) -> bool:
    """序号是否已在 folder_image_stems 的结果里。"""
    if not stems:
        return False
    stem = os.path.splitext(str(name or "").strip())[0]
    if not stem:
        return False
    for cand in _numeric_name_candidates(stem):
        if cand in stems or cand.lower() in stems:
            return True
    return False


def _remember_stem(stems: set, name: str) -> None:
    stem = os.path.splitext(str(name or "").strip())[0]
    for cand in _numeric_name_candidates(stem):
        if cand:
            stems.add(cand)
            stems.add(cand.lower())


def _forget_stem(stems: set, name: str) -> None:
    stem = os.path.splitext(str(name or "").strip())[0]
    for cand in _numeric_name_candidates(stem):
        stems.discard(cand)
        stems.discard(cand.lower())


def image_file_exists(folder: str, name: str) -> bool:
    """目录下是否已有该序号的有效图片文件。

    兼容 0001 / 001 / 1 等不同补零写法，以及非标准扩展名。
    """
    if not folder or not name:
        return False
    stem = os.path.splitext(str(name).strip())[0]
    if not stem:
        return False
    candidates = _numeric_name_candidates(stem)
    cand_set = set(candidates)
    _IMG_EXTS = ("webp", "jpg", "jpeg", "png", "gif", "avif", "bmp", "jfif", "jpe")
    for base in candidates:
        for e in _IMG_EXTS:
            p = os.path.join(folder, f"{base}.{e}")
            try:
                if os.path.isfile(p) and os.path.getsize(p) > 256:
                    return True
            except Exception:
                log.debug("检查已存在文件失败 path=%s", p, exc_info=True)
    # 兜底：任意扩展名，只要 stem 对上且体积有效
    try:
        for fn in os.listdir(folder):
            fstem, _ext = os.path.splitext(fn)
            if fstem not in cand_set:
                continue
            p = os.path.join(folder, fn)
            try:
                if os.path.isfile(p) and os.path.getsize(p) > 256:
                    return True
            except Exception:
                log.debug("检查已存在文件失败 path=%s", p, exc_info=True)
    except Exception:
        pass
    return False


def scan_sequence_missing_names(
    folder: str,
    *,
    expected_total: int = 0,
    ignore_ext: bool = True,
) -> list:
    """与「序列文件检查」同一套规则，扫出当前仍缺的序号名。

    返回如 ['0003', '0007']；扫不到序列时返回空列表。
    """
    folder = (folder or "").strip()
    if not folder or not os.path.isdir(folder):
        return []
    try:
        all_files = os.listdir(folder)
    except Exception:
        return []
    files = [
        f for f in all_files
        if os.path.isfile(os.path.join(folder, f))
        and f != MISSING_REPORT_NAME
        and not f.endswith(".tmp")
        and not f.endswith(".part")
    ]
    groups = {}
    for f in files:
        # 与 image_file_exists 一致：过小/残文件不当成已下
        try:
            if os.path.getsize(os.path.join(folder, f)) <= 256:
                continue
        except Exception:
            continue
        name, ext = os.path.splitext(f)
        m = re.search(r"(\d+)$", name)
        if not m:
            continue
        prefix = name[: m.start()]
        num = int(m.group(1))
        digits = m.group(1)
        key = (prefix.lower(),) if ignore_ext else (prefix.lower(), ext.lower())
        groups.setdefault(key, []).append((num, digits, f))
    if not groups:
        return []
    try:
        expected_total = int(expected_total or 0)
    except (TypeError, ValueError):
        expected_total = 0
    missing_names = []
    for key, items in groups.items():
        items.sort(key=lambda x: x[0])
        nums = [it[0] for it in items]
        num_min, num_max = nums[0], nums[-1]
        zfill = max(len(it[1]) for it in items)
        prefix = key[0] if key else ""
        is_pure_num = (not prefix) or (str(prefix).strip() == "")
        if expected_total > 0 and is_pure_num:
            num_min = 1
            num_max = max(num_max, expected_total)
            zfill = max(zfill, len(str(num_max)), 4)
        for n in sorted(set(range(num_min, num_max + 1)) - set(nums)):
            missing_names.append(f"{prefix}{str(n).zfill(zfill)}")
    return missing_names


def list_missing_images(images: list, folder: str) -> list:
    """返回尚未成功落盘的条目（用于补全下载）。"""
    stems = folder_image_stems(folder)
    missing = []
    for it in images or []:
        name = it.get("name") or f"{int(it.get('index') or 0):04d}"
        if not _stem_hit(stems, name):
            missing.append(it)
    return missing


MISSING_REPORT_NAME = "_缺失文件清单.txt"


def write_missing_report(info: dict, folder: str, ok_n: int = 0) -> str:
    """下载未完成时，在目录中放一份统计文档，列出缺失文件及链接。

    返回写入的文件路径；若全部齐全则返回空字符串。"""
    images = (info or {}).get("images") or []
    missing = list_missing_images(images, folder)
    if not missing:
        return ""
    total = len(images)
    title = (info or {}).get("title") or "untitled"
    source = (info or {}).get("source_url") or ""
    lines = [
        "图集下载未完成报告",
        "",
        f"作品：{title}",
        f"链接：{source}",
        f"目录：{folder}",
        "",
        f"应下：{total} 张",
        f"已下：{ok_n} 张",
        "失败：0 张",
        f"缺失：{len(missing)} 张",
        "",
        "── 缺失文件 ──",
    ]
    for it in missing:
        nm = it.get("name") or f"{int(it.get('index') or 0):04d}"
        url = it.get("url") or ""
        lines.append(f"{nm}  {url}")
    lines += [
        "",
        "── 手动补下 ──",
        "重新粘贴上方链接到「图集下载」页 → 点「补全下载」即可只下缺失项",
        "也可将上方文件链接逐个输入浏览器 / 下载工具单独下载",
    ]
    text = "\n".join(lines)
    report_path = os.path.join(folder, MISSING_REPORT_NAME)
    tmp = report_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, report_path)
    if os.path.isfile(report_path):
        return report_path
    return ""


def find_missing_report(path: str) -> str:
    """在目录或直接文件路径中定位 _缺失文件清单.txt；找不到返回空串。"""
    p = (path or "").strip().strip('"')
    if not p:
        return ""
    try:
        if os.path.isfile(p):
            base = os.path.basename(p)
            if base == MISSING_REPORT_NAME or base.endswith(MISSING_REPORT_NAME):
                return os.path.abspath(p)
            # 任意 .txt：若内容像图集未完成报告，也认
            if base.lower().endswith(".txt"):
                try:
                    with open(p, "r", encoding="utf-8", errors="ignore") as f:
                        head = f.read(800)
                    if "图集下载未完成" in head or "e-hentai.org/g/" in head or "exhentai.org/g/" in head:
                        return os.path.abspath(p)
                except Exception:
                    pass
            return ""
        if os.path.isdir(p):
            cand = os.path.join(p, MISSING_REPORT_NAME)
            if os.path.isfile(cand):
                return os.path.abspath(cand)
            # 容错：目录里其它含「缺失」的 txt
            try:
                for name in os.listdir(p):
                    if not name.lower().endswith(".txt"):
                        continue
                    if "缺失" in name or "清单" in name:
                        full = os.path.join(p, name)
                        if os.path.isfile(full):
                            return os.path.abspath(full)
            except Exception:
                pass
    except Exception:
        return ""
    return ""


def extract_eh_gallery_url(text: str) -> str:
    """从任意文本中抽出 e-hentai / exhentai 图库页 URL（不要 hath 直链）。

    支持：
      · 完整 https://e-hentai.org/g/ID/token/
      · 半角/全角「链接：」行
      · 无协议的 e-hentai.org/g/...
    找不到返回空串。
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    # 1) 标准图库路径（优先于文中其它 http 链接）
    m = re.search(
        r"(https?://(?:e-hentai|exhentai)\.org/g/\d+/[0-9a-fA-F]+/?)",
        raw,
        re.I,
    )
    if m:
        return m.group(1).rstrip(").,];'\"")
    # 2) 无协议
    m = re.search(
        r"((?:e-hentai|exhentai)\.org/g/\d+/[0-9a-fA-F]+/?)",
        raw,
        re.I,
    )
    if m:
        return "https://" + m.group(1).rstrip(").,];'\"")
    # 3) 「链接：」后整段再提
    m = re.search(r"链接\s*[:：]\s*(\S+)", raw)
    if m:
        return extract_eh_gallery_url(m.group(1))
    # 4) 退回通用 http 抽取，但必须落在 eh 域
    try:
        u = extract_url_from_text(raw)
        low = u.lower()
        if "e-hentai.org" in low or "exhentai.org" in low:
            # 排除 hath.network 等（不应出现在 extract 的 eh 域分支）
            if "hath.network" in low:
                return ""
            return u
    except Exception:
        pass
    return ""


def parse_missing_report(path: str) -> dict:
    """解析图集生成的 _缺失文件清单.txt，提取作品名与源链接。

    返回 {path, title, source_url, folder, expected_count}；读失败或无效时字段可能为空。
    source_url 优先为 e-hentai 图库页（不用清单里的 hath 直链）。
    expected_count：清单「应下：N」总页数，用于序列检查识别尾部缺失。
    """
    out = {
        "path": "",
        "title": "",
        "source_url": "",
        "folder": "",
        "expected_count": 0,
    }
    p = find_missing_report(path) or (os.path.abspath(path) if path and os.path.isfile(path) else "")
    if not p or not os.path.isfile(p):
        return out
    out["path"] = p
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except Exception:
        try:
            with open(p, "r", encoding="utf-16", errors="ignore") as f:
                text = f.read()
        except Exception:
            return out
    for raw in (text or "").splitlines():
        line = (raw or "").strip()
        if line.startswith("作品：") or line.startswith("作品:"):
            out["title"] = re.split(r"[:：]", line, 1)[-1].strip()
        elif line.startswith("链接：") or line.startswith("链接:"):
            out["source_url"] = re.split(r"[:：]", line, 1)[-1].strip()
        elif line.startswith("目录：") or line.startswith("目录:"):
            out["folder"] = re.split(r"[:：]", line, 1)[-1].strip()
        elif line.startswith("应下：") or line.startswith("应下:"):
            m = re.search(r"(\d+)", line)
            if m:
                try:
                    out["expected_count"] = int(m.group(1))
                except ValueError:
                    pass
    # 全文再抽一次图库 URL（覆盖「链接」行损坏 / 半角冒号 / 多余字符）
    gallery = extract_eh_gallery_url(text or "")
    if gallery:
        out["source_url"] = gallery
    elif out.get("source_url"):
        gallery = extract_eh_gallery_url(out["source_url"])
        if gallery:
            out["source_url"] = gallery
    if not out.get("expected_count"):
        m = re.search(r"应下\s*[:：]\s*(\d+)", text or "")
        if m:
            try:
                out["expected_count"] = int(m.group(1))
            except ValueError:
                pass
    return out


def parse_missing_report_files(path: str) -> list:
    """从清单「── 缺失文件 ──」段抽出 [(name, url), ...]。"""
    out = []
    p = find_missing_report(path) or (
        os.path.abspath(path) if path and os.path.isfile(path) else ""
    )
    if not p or not os.path.isfile(p):
        return out
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except Exception:
        try:
            with open(p, "r", encoding="utf-16", errors="ignore") as f:
                text = f.read()
        except Exception:
            return out
    in_sec = False
    for raw in (text or "").splitlines():
        s = (raw or "").strip()
        if s.startswith("──") or s.startswith("--") or s.startswith("——"):
            if "缺失文件" in s:
                in_sec = True
                continue
            if in_sec:
                break
            continue
        if not in_sec or not s:
            continue
        parts = re.split(r"\s+", s, 1)
        nm = (parts[0] or "").strip()
        url = (parts[1] if len(parts) > 1 else "").strip()
        if nm:
            out.append((nm, url))
    # 无「缺失文件」段时：兜底抽「名字 + http 链接」行
    if not out:
        for raw in (text or "").splitlines():
            s = (raw or "").strip()
            if not s or s.startswith("#") or s.startswith("──") or s.startswith("--"):
                continue
            m = re.match(r"^(\S+)\s+(https?://\S+)", s, re.I)
            if not m:
                continue
            nm = (m.group(1) or "").strip()
            url = (m.group(2) or "").strip()
            if nm:
                out.append((nm, url))
    return out


def sync_missing_report(
    folder: str,
    still_items,
    *,
    report_path: str = "",
    title: str = "",
    source_url: str = "",
    expected_count: int = 0,
    ok_n: int = 0,
    fail_n: int = 0,
) -> str:
    """补全收口：已齐则删除 _缺失文件清单.txt；未齐则按仍缺名单重写。

    still_items：名字字符串，或 (name, url) / {name, url}。
    返回：删除后空串；更新成功为清单路径。
    """
    folder = (folder or "").strip()
    path = (report_path or "").strip()
    if not path and folder:
        path = os.path.join(folder, MISSING_REPORT_NAME)

    rows = []
    seen = set()
    for it in still_items or []:
        if isinstance(it, dict):
            nm = str(it.get("name") or "").strip()
            url = str(it.get("url") or "").strip()
        elif isinstance(it, (tuple, list)):
            nm = str(it[0] if it else "").strip()
            url = str(it[1] if len(it) > 1 else "").strip()
        else:
            nm = str(it or "").strip()
            url = ""
        if not nm:
            continue
        key = os.path.splitext(nm)[0].lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append((nm, url))

    if not rows:
        if path and os.path.isfile(path):
            os.remove(path)
        return ""

    meta = parse_missing_report(path) if path and os.path.isfile(path) else {}
    title = (title or "").strip() or meta.get("title") or "untitled"
    source = (source_url or "").strip() or meta.get("source_url") or ""
    expected = int(expected_count or 0) or int(meta.get("expected_count") or 0)
    if expected <= 0:
        expected = max(0, int(ok_n or 0)) + len(rows)
    if int(ok_n or 0) <= 0 and expected:
        ok_n = max(0, expected - len(rows))
    try:
        fail_n = int(fail_n or 0)
    except (TypeError, ValueError):
        fail_n = 0
    if fail_n <= 0:
        fail_n = len(rows)
    dest_folder = folder or meta.get("folder") or ""
    lines = [
        "图集下载未完成报告",
        "",
        f"作品：{title}",
        f"链接：{source}",
        f"目录：{dest_folder}",
        "",
        f"应下：{expected} 张",
        f"已下：{int(ok_n or 0)} 张",
        f"失败：{fail_n} 张",
        f"缺失：{len(rows)} 张",
        "",
        "── 缺失文件 ──",
    ]
    for nm, url in rows:
        lines.append(f"{nm}  {url}".rstrip())
    lines += [
        "",
        "── 手动补下 ──",
        "重新粘贴上方链接到「图集下载」页 → 点「补全下载」即可只下缺失项",
        "也可将上方文件链接逐个输入浏览器 / 下载工具单独下载",
    ]
    dest = path or os.path.join(dest_folder, MISSING_REPORT_NAME)
    text = "\n".join(lines)
    tmp = dest + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, dest)
    except Exception:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except Exception:
            pass
        # Windows 上目标文件被占用时 replace 会失败，退回直接覆盖
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
    return dest if os.path.isfile(dest) else ""


def collect_fill_still_rows(
    folder: str,
    planned_names,
    *,
    report_path: str = "",
    info: dict = None,
    last_failed=None,
    expected_count: int = 0,
) -> list:
    """按盘面统计补全后仍缺项，附带尽量找回的直链。返回 [(name, url), ...]。

    来源：本次计划名 + 旧清单 + 本次失败项 + 序列重扫（与「序列文件检查」一致）。
    已落盘的从名单里剔除，保证补全失败项会写回 _缺失文件清单.txt。
    """
    folder = (folder or "").strip()
    rows = []
    seen = set()

    def _add_cand(nm):
        nm = str(nm or "").strip()
        if not nm:
            return
        key = os.path.splitext(nm)[0].lower()
        if key in seen:
            return
        seen.add(key)
        rows.append(nm)

    for miss in planned_names or []:
        _add_cand(miss)
    rp = (report_path or "").strip()
    old_urls = {}
    if rp and os.path.isfile(rp):
        for nm, url in parse_missing_report_files(rp):
            _add_cand(nm)
            if url:
                old_urls[os.path.splitext(nm)[0].lower()] = url
                old_urls[nm] = url
    for it in last_failed or []:
        _add_cand((it or {}).get("name"))

    def _lookup_url(miss: str) -> str:
        stem = os.path.splitext(miss)[0]
        keys = {miss, stem}
        # 本次失败项 / 解析结果带的是刷新后的直链，优先于旧清单
        for src in (last_failed or [], (info or {}).get("images") or []):
            for it in src:
                iname = str((it or {}).get("name") or "")
                if fill_name_matches(iname, keys):
                    u = str((it or {}).get("url") or "")
                    if u:
                        return u
        return old_urls.get(stem.lower()) or old_urls.get(miss) or ""

    still = []
    still_keys = set()
    for miss in rows:
        stem = os.path.splitext(miss)[0]
        if folder and (
            image_file_exists(folder, stem) or image_file_exists(folder, miss)
        ):
            continue
        key = stem.lower()
        if key in still_keys:
            continue
        still_keys.add(key)
        still.append((miss, _lookup_url(miss)))

    # 序列重扫：补全后盘面上仍缺的序号必须进清单（与「指定文件夹」检查口径一致）
    if folder and os.path.isdir(folder):
        exp = int(expected_count or 0)
        if exp <= 0 and rp and os.path.isfile(rp):
            try:
                exp = int((parse_missing_report(rp) or {}).get("expected_count") or 0)
            except Exception:
                exp = 0
        for nm in scan_sequence_missing_names(folder, expected_total=exp):
            key = os.path.splitext(nm)[0].lower()
            if key in still_keys:
                continue
            still_keys.add(key)
            still.append((nm, _lookup_url(nm)))
    return still


def fill_name_matches(card_name: str, missing_names) -> bool:
    """序列检查缺失名 ↔ 图源卡 name 是否对应（精确或尾部编号）。"""
    n = (card_name or "").strip()
    if not n:
        return False
    names = {str(x).strip() for x in (missing_names or []) if str(x).strip()}
    if not names:
        return False
    if n in names:
        return True
    # 去扩展名再比
    n_stem = os.path.splitext(n)[0]
    if n_stem in names:
        return True
    m = re.search(r"(\d+)$", n_stem)
    if not m:
        return False
    num = int(m.group(1))
    for miss in names:
        ms = os.path.splitext(miss)[0]
        if ms == n_stem:
            return True
        mm = re.search(r"(\d+)$", ms)
        if mm and int(mm.group(1)) == num:
            return True
    return False


def _eh_extract_img_urls_from_show_html(body: str) -> list:
    """从阅读页 HTML 抽出原图直链（主图 + 其它 hath）。去重保序。"""
    out = []
    seen = set()

    def _add(u: str):
        u = html_lib.unescape((u or "").strip())
        if not u or u in seen:
            return
        if not u.startswith("http"):
            return
        seen.add(u)
        out.append(u)

    im = _EH_IMG_ID_RE.search(body or "") or _EH_IMG_ID_RE2.search(body or "")
    if im:
        _add(im.group(1))
    for u in re.findall(
        r'src=["\'](https?://[^"\']*hath\.network[^"\']+)["\']',
        body or "",
        re.I,
    ):
        _add(u)
    return out


class _EhReloadLinkParser(HTMLParser):
    def __init__(self, show_url):
        super().__init__()
        self.page = urlparse(show_url)
        self.reload_url = ""

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attrs = dict(attrs)
        href = attrs.get("href") or ""
        button = attrs.get("id") == "loadfail"
        if button:
            match = re.search(
                r"""\bnl\s*\(\s*(['"])([\w-]+)\1\s*\)""", attrs.get("onclick") or ""
            )
            if match:
                query = [
                    (k, v) for k, v in parse_qsl(self.page.query, keep_blank_values=True)
                    if k != "nl"
                ]
                query.append(("nl", match.group(2)))
                self.reload_url = self.page._replace(query=urlencode(query), fragment="").geturl()
                return
        if "nl=" in href and (button or not self.reload_url):
            target = urlparse(urljoin(self.page.geturl(), href))
            if target.netloc == self.page.netloc and dict(parse_qsl(target.query)).get("nl"):
                self.reload_url = target.geturl()


def _eh_nl_href_from_show_html(body: str, show_url: str = "") -> str:
    """兼容阅读页的 nl(token) 按钮和带 ?nl= 的旧式重载链接。"""
    parser = _EhReloadLinkParser(show_url or "https://e-hentai.org/")
    parser.feed(body or "")
    return parser.reload_url


def refresh_image_url(
    session, item: dict, gallery_url: str = "", *, rotate_nl: bool = False, deadline=None
) -> str:
    """从阅读页 referer 重新抓原图直链（hath keystamp 过期 / SSL 坏节点时必须）。

    rotate_nl=True 时优先走 loadfail?nl= 换一台 H@H（SSL 断连常见于坏节点）。
    同时把备选直链写入 item['url_alts']。
    """
    referer = (item or {}).get("referer") or ""
    if not referer:
        return (item or {}).get("url") or ""
    headers = {}
    if gallery_url:
        headers["Referer"] = gallery_url
    else:
        try:
            p = urlparse(referer)
            headers["Referer"] = f"{p.scheme}://{p.netloc}/"
        except Exception:
            pass

    def read_page(url):
        timeout = _budget_timeout(deadline, 6, 8) if deadline is not None else 30
        page_headers = {"Referer": referer} if url != referer else headers
        r = session.get(url, timeout=timeout, headers=page_headers)
        r.raise_for_status()
        body = r.text or ""
        if _EH_SKIP_HATH_RE.search(body):
            raise RuntimeError("触发 e-hentai 浏览限额 / IP 限制")
        item["reload_url"] = _eh_nl_href_from_show_html(body, url)
        return _eh_extract_img_urls_from_show_html(body)

    reload_url = item.pop("reload_url", "") if rotate_nl else ""
    if reload_url:
        urls = read_page(reload_url)
    else:
        urls = read_page(referer)
        if (rotate_nl or not urls) and item["reload_url"]:
            urls = read_page(item.pop("reload_url"))

    if not urls:
        return (item or {}).get("url") or ""

    old = (item or {}).get("url") or ""
    # 换节点后优先取阅读页 img 主图；其它图片不一定是目标页。
    primary = urls[0]
    if not rotate_nl and old and "hath.network" in old:
        try:
            old_host = urlparse(old).netloc
            for u in urls:
                if urlparse(u).netloc != old_host:
                    primary = u
                    break
        except Exception:
            pass

    alts = [u for u in urls if u != primary]
    if old and old not in alts and old != primary:
        alts.append(old)
    try:
        item["url"] = primary
        item["url_alts"] = alts
        # 若走了 nl 页，referer 仍用原阅读页（CDN 校验更稳）
        if item.get("referer"):
            pass
    except Exception:
        pass
    return primary


def _system_proxy_for_curl() -> str:
    """取得 requests/urllib 会自动使用的系统代理地址，供独立的 curl 子进程使用。

    requests 的 Session 默认 trust_env=True：会读取 HTTP_PROXY/HTTPS_PROXY 等
    环境变量，Windows 下在环境变量为空时还会进一步读取注册表里「Internet 选项」
    的系统代理（很多代理软件的「系统代理」模式就是写这里）。但用 subprocess
    单独拉起的 curl 进程不会自动读取这些，必须显式通过 -x 传入，否则在需要代理
    才能访问 pixiv 的网络下会出现「用 requests 解析成功、用 curl 下载却失败」。
    """
    try:
        import urllib.request
        proxies = urllib.request.getproxies() or {}
        return proxies.get("https") or proxies.get("http") or ""
    except Exception:
        return ""


def _budget_timeout(deadline, connect=15, read=40):
    """把单次请求的超时收进单张截止时间。截止已过则抛「单张超时」。"""
    if deadline is None:
        return (float(connect), float(read))
    left = float(deadline) - time.monotonic()
    if left <= 2:
        raise RuntimeError("单张超时")
    read_s = min(float(read), max(2.0, left - 1.0))
    conn_s = min(float(connect), read_s)
    return (conn_s, read_s)


def _curl_max_time(deadline, default=40) -> int:
    if deadline is None:
        return int(default)
    left = int(float(deadline) - time.monotonic()) - 1
    if left < 5:
        raise RuntimeError("单张超时")
    return max(5, min(int(default), left))


def download_one_image(
    session,
    url: str,
    dest_base: str,
    *,
    referer: str = "",
    cancel_flag=None,
    timeout=(20, 120),
    deadline=None,
    quick_node_attempt=False,
) -> str:
    """流式下载一张图。dest_base 为无扩展名路径前缀（…/0001）。返回最终文件路径。

    deadline 是 time.monotonic() 的截止点。到点不再重试。
    """
    # pixiv CDN (i.pximg.net)：requests 库 TLS 指纹会被拦截，用系统 curl
    if referer and "pximg.net" in url:
        parent = os.path.dirname(dest_base)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)

        # requests/urllib 默认会自动读取系统代理（环境变量，或 Windows 下
        # 「Internet 选项」里通过代理软件写入注册表的系统代理），所以解析阶段
        # （走 requests 请求 pixiv 的 AJAX 接口）在需要代理才能访问 pixiv 的网络
        # 环境下也能成功。但这里下载图片改用独立的 curl 子进程，curl **不会**
        # 自动继承这个系统代理，必须显式传入，否则会出现「能解析、但图片连不上」
        # 的现象（浏览器因为也用了系统代理所以链接能打开，程序却下载失败/超时）。
        proxy_url = _system_proxy_for_curl()

        # 先试直连（curl 原生 TLS 指纹，更接近浏览器）
        for attempt in range(2):  # 直连 → 镜像
            if cancel_flag and cancel_flag[0]:
                raise Exception("用户取消")
            target = url if attempt == 0 else url.replace("i.pximg.net", "i.pixiv.re", 1)
            with dm.staging(dest_base) as staged:
                try:
                    import subprocess
                    import shutil
                    curl_exe = shutil.which("curl") or shutil.which("curl.exe") or "curl"
                    max_time = _curl_max_time(deadline, 40)
                    # curl 参数：-L 跟随重定向 -o 输出文件 -H 自定义头 -sS 静默但显示错误
                    # -w 把最终 HTTP 状态码打印到 stdout，用来判断 403/404 等错误
                    # （curl 默认即使收到 403/404 也会把错误页正文写进 -o 的文件、
                    # 且退出码仍是 0，不加这个判断会把错误页当成图片保存下来）
                    tmp_path = staged
                    cmd = [curl_exe, "-L", "-o", tmp_path,
                           "-H", f"User-Agent: {_UA}",
                           "-H", f"Referer: {referer}",
                           "-H", "Accept: image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                           "--connect-timeout", "15", "--max-time", str(max_time),
                           "-w", "\n%{http_code}", "-sS"]
                    if proxy_url:
                        cmd += ["-x", proxy_url]
                    cmd.append(target)
                    proc = subprocess.run(
                        cmd, capture_output=True, text=True, timeout=max_time + 15,
                        creationflags=subprocess.CREATE_NO_WINDOW
                    )
                    http_code = ""
                    if proc.stdout:
                        lines = proc.stdout.strip().splitlines()
                        if lines:
                            http_code = lines[-1].strip()
                    if proc.returncode != 0 or not os.path.isfile(tmp_path):
                        stderr = (proc.stderr or "").strip()
                        hint = ""
                        if proc.returncode == 7:
                            hint = "（无法连接，若当前网络访问 pixiv 需要代理，请确认系统代理已开启）"
                        elif proc.returncode in (28, 35):
                            hint = "（连接超时，可能需要代理才能访问 pixiv）"
                        if stderr:
                            raise RuntimeError(f"curl 返回 {proc.returncode}: {stderr[:200]}{hint}")
                        raise RuntimeError(f"curl 返回 {proc.returncode}，文件未创建{hint}")
                    if http_code and http_code.isdigit() and int(http_code) >= 400:
                        if os.path.isfile(tmp_path):
                            os.remove(tmp_path)
                        if int(http_code) in (403, 404) and attempt == 0:
                            continue  # 被拦截/过期 → 试镜像
                        raise RuntimeError(f"服务器返回 HTTP {http_code}")
                    if os.path.getsize(tmp_path) < 64:
                        with open(tmp_path, "rb") as _f:
                            head = _f.read(200)
                        os.remove(tmp_path)
                        if b"cloudflare" in head.lower() or b"<html" in head.lower() or b"<!DOCTYPE" in head:
                            continue  # 被 Cloudflare/403 拦截 → 下一方案
                        raise RuntimeError("文件过小，可能不是图片")
                    if cancel_flag and cancel_flag[0]:
                        raise InterruptedError("用户取消")
                    real_ext = dm.check_media(tmp_path, "image")
                    dest = f"{dest_base}.{real_ext}"
                    os.replace(tmp_path, dest)
                    return dest
                except InterruptedError:
                    raise
                except Exception as e:
                    if attempt == 0:
                        continue  # 直连失败 → 试镜像
                    extra = "\n（提示：若当前网络访问 pixiv 需要代理/VPN，请确认代理软件已开启系统代理或设置了 HTTPS_PROXY 环境变量）" if not proxy_url else ""
                    raise RuntimeError(f"下载失败：{e}\nURL: {url}{extra}")

    # 通用下载（e-hentai / hath 等）
    headers = {"Referer": referer} if referer else {}
    # 父目录必须存在；否则 Windows 上 open(.part) 只会报含糊的 ENOENT
    parent = os.path.dirname(dest_base)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)

    def _save_stream(sess, target_url: str) -> str:
        with sess.get(
            target_url, headers=headers, stream=True, timeout=timeout
        ) as resp:
            resp.raise_for_status()
            with dm.staging(dest_base) as tmp:
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_content(256 * 1024):
                        if cancel_flag and cancel_flag[0]:
                            raise Exception("用户取消")
                        if deadline is not None and time.monotonic() >= deadline:
                            raise RuntimeError("单张超时")
                        if chunk:
                            f.write(chunk)
                if cancel_flag and cancel_flag[0]:
                    raise InterruptedError("用户取消")
                dm.check_response(resp.headers, os.path.getsize(tmp))
                real_ext = dm.check_media(tmp, "image")
                dest = f"{dest_base}.{real_ext}"
                os.replace(tmp, dest)
                return dest

    def _save_via_curl(target_url: str) -> str:
        """hath SSL 异常时用系统 curl 兜底（部分 Windows OpenSSL 与节点不对付）。"""
        import subprocess
        import shutil as _shutil

        curl_exe = _shutil.which("curl") or _shutil.which("curl.exe") or "curl"
        with dm.staging(dest_base) as tmp:
            max_time = _curl_max_time(deadline, 40)
            cmd = [
                curl_exe, "-L", "-o", tmp,
                "-H", f"User-Agent: {_UA}",
                "-H", f"Referer: {referer or 'https://e-hentai.org/'}",
                "-H", "Accept: image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "--connect-timeout", "15", "--max-time", str(max_time),
                "-w", "\n%{http_code}", "-sS",
                target_url,
            ]
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=max_time + 15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            http_code = ""
            if proc.stdout:
                lines = proc.stdout.strip().splitlines()
                if lines:
                    http_code = lines[-1].strip()
            if proc.returncode != 0 or not os.path.isfile(tmp):
                err = (proc.stderr or "").strip()[:200]
                raise RuntimeError(f"curl 失败 code={proc.returncode} {err}")
            if http_code.isdigit() and int(http_code) >= 400:
                try:
                    os.remove(tmp)
                except Exception:
                    pass
                raise RuntimeError(f"curl HTTP {http_code}")
            if os.path.getsize(tmp) < 64:
                try:
                    os.remove(tmp)
                except Exception:
                    pass
                raise RuntimeError("curl 文件过小")
            if cancel_flag and cancel_flag[0]:
                raise InterruptedError("用户取消")
            real_ext2 = dm.check_media(tmp, "image")
            dest2 = f"{dest_base}.{real_ext2}"
            os.replace(tmp, dest2)
            return dest2

    is_hath = "hath.network" in (url or "").lower()
    if is_hath and quick_node_attempt:
        # 首个节点卡住时尽早交回补全线程，让它用阅读页的重载按钮换源。
        timeout = _budget_timeout(deadline, 5, 8)
        return _save_stream(session, url)
    # 外层还有整张截止时间，这里最多再试一轮，避免和 curl 重试叠成几分钟
    attempts = 2 if is_hath else 1
    last_err = None
    for i in range(attempts):
        if cancel_flag and cancel_flag[0]:
            raise Exception("用户取消")
        try:
            timeout = _budget_timeout(deadline, 15, 35)
            return _save_stream(session, url)
        except Exception as e:
            last_err = e
            if "用户取消" in str(e) or "单张超时" in str(e):
                raise
            # SSL / 连接类错误才多轮；HTTP 4xx 直接失败
            msg = str(e).lower()
            retryable = any(
                k in msg
                for k in (
                    "ssl", "eof", "connection", "reset", "timed out", "timeout",
                    "broken pipe", "10054", "unexpected_eof",
                )
            )
            if not retryable or i + 1 >= attempts:
                break
            pause = 0.4 + 0.6 * i
            if deadline is not None:
                pause = min(pause, max(0.0, deadline - time.monotonic() - 1.0))
            if pause > 0:
                time.sleep(pause)

    hath_curl = is_hath and (
        deadline is None or (deadline - time.monotonic()) > 8
    )
    if hath_curl:
        try:
            return _save_via_curl(url)
        except Exception as ce:
            last_err = ce if last_err is None else last_err
            raise RuntimeError(f"{last_err}；curl 兜底亦失败：{ce}") from ce
    if last_err:
        raise last_err
    raise RuntimeError("下载失败")


# ── 后台线程 ─────────────────────────────────────────────────────────────────

class GalleryParseWorker(QThread):
    ok = pyqtSignal(dict)
    err = pyqtSignal(str)
    log = pyqtSignal(str, str)
    # 全本解析：标题和页数就绪 / 每抽出一页原图。用来边解析边下。
    meta_ready = pyqtSignal(dict)
    image_ready = pyqtSignal(dict)

    def __init__(
        self,
        url_text: str,
        cookie_path: str = "",
        cancel_flag=None,
        only_indices=None,
        stream_images: bool = False,
        local_complete_fn=None,
        record_key="",
        known_titles=None,
    ):
        super().__init__()
        self.url_text = url_text
        self.cookie_path = (cookie_path or "").strip()
        self._cancel = cancel_flag if cancel_flag is not None else [False]
        # 补全定点：只解析这些 1-based 页码（None=全本）
        self.only_indices = only_indices
        self.stream_images = bool(stream_images)
        # 在工作线程里调用，不能碰 Qt 控件。返回 True 表示目录已齐。
        self.local_complete_fn = local_complete_fn
        self.record_key = record_key
        self.known_titles = known_titles
        self.gallery_key = None
        self.duplicate_title = ""

    def run(self):
        if not HAS_REQUESTS:
            self.err.emit("未安装 requests\n\n请执行：pip install requests")
            return
        try:
            url = extract_url_from_text(self.url_text)
        except Exception as e:
            self.err.emit(str(e))
            return
        self.log.emit(f"链接：{url}", "info")
        only = _eh_normalize_only_indices(self.only_indices)
        if only:
            prev = "、".join(f"{n:04d}" for n in sorted(only)[:10])
            more = f" 等{len(only)}页" if len(only) > 10 else ""
            self.log.emit(f"定点解析：{prev}{more}（跳过已有页）", "ok")
        try:
            def _lg(msg, level="info"):
                self.log.emit(msg, level)

            def matches_record(title):
                return has_record(self.record_key, _safe_folder_name(title, "gallery"))

            match = _EH_GALLERY_RE.match(url)
            if self.record_key and match:
                self.gallery_key = (match.group(1), match.group(2).lower())
                known = (self.known_titles or {}).get(self.gallery_key)
                if known and matches_record(known):
                    self.duplicate_title = known
                    return

            def _on_meta(meta: dict):
                if isinstance(meta, dict) and meta.get("probe"):
                    fn = self.local_complete_fn
                    if not callable(fn):
                        return None
                    try:
                        return False if fn(meta) else None
                    except Exception:
                        log.debug("目录已齐探测失败", exc_info=True)
                        return None
                if self.stream_images and isinstance(meta, dict):
                    self.meta_ready.emit(dict(meta))

            def _on_image(item: dict):
                if self.stream_images and isinstance(item, dict):
                    self.image_ready.emit(dict(item))

            with _make_session("") as session:
                info = parse_gallery_url(
                    session, url, log=_lg, cancel_flag=self._cancel,
                    title_callback=matches_record if self.record_key else None,
                    only_indices=only or None,
                    image_callback=_on_image if self.stream_images else None,
                    meta_callback=_on_meta if self.stream_images else None,
                )
            if info.get("record_hit"):
                self.duplicate_title = info["record_hit"]
                return
            if self._cancel[0]:
                self.err.emit("已取消")
                return
            n = len(info.get("images") or [])
            if info.get("selective"):
                self.log.emit(
                    f"定点解析完成：{info.get('title', '')[:60]} · 提取 {n} 张",
                    "ok",
                )
            else:
                self.log.emit(
                    f"解析完成：{info.get('title', '')[:60]} · {n} 张",
                    "ok",
                )
            self.ok.emit(info)
        except Exception as e:
            if self._cancel[0] or "用户取消" in str(e):
                self.err.emit("已取消")
            else:
                self.err.emit(str(e).strip() or repr(e))


class PixivParseWorker(QThread):
    ok = pyqtSignal(dict)
    err = pyqtSignal(str)
    log = pyqtSignal(str, str)

    def __init__(self, url_text: str, cookie_path: str = "", cancel_flag=None):
        super().__init__()
        self.url_text = url_text
        self.cookie_path = (cookie_path or "").strip()
        self._cancel = cancel_flag if cancel_flag is not None else [False]

    def run(self):
        if not HAS_REQUESTS:
            self.err.emit("未安装 requests\n\n请执行：pip install requests")
            return
        try:
            url = extract_url_from_text(self.url_text)
        except Exception as e:
            self.err.emit(str(e))
            return
        self.log.emit(f"链接：{url}", "info")
        try:
            session = _make_session("", trust_env=True)

            info = parse_pixiv_page(
                session, url,
                log=lambda msg, level="info": self.log.emit(msg, level),
                cancel_flag=self._cancel,
            )
            if self._cancel[0]:
                self.err.emit("已取消")
                return
            n = len(info.get("images") or [])
            self.log.emit(
                f"解析完成：{info.get('title', '')[:60]} · {n} 张",
                "ok",
            )
            self.ok.emit(info)
        except Exception as e:
            if self._cancel[0] or "用户取消" in str(e):
                self.err.emit("已取消")
            else:
                self.err.emit(str(e).strip() or repr(e))


class HitomiParseWorker(QThread):
    ok = pyqtSignal(dict)
    err = pyqtSignal(str)
    log = pyqtSignal(str, str)

    def __init__(self, url_text: str, cancel_flag=None, *, check_records=False, known_titles=None):
        super().__init__()
        self.check_records = check_records
        self.known_titles = known_titles
        self.duplicate_title = ""
        self.gallery_id = None
        self.url_text = url_text
        self._cancel = cancel_flag if cancel_flag is not None else [False]

    def run(self):
        if not HAS_REQUESTS:
            self.err.emit("未安装 requests\n\n请执行：pip install requests")
            return
        try:
            gid = extract_hitomi_id(self.url_text)
        except Exception as e:
            self.err.emit(str(e))
            return
        self.log.emit(f"图库 ID：{gid}（官网 Download 同款 zip）", "info")
        try:
            def recorded(title):
                return has_record("gallery_hitomi", _safe_folder_name(title, "hitomi") + ".zip")

            self.gallery_id = gid
            known = (self.known_titles or {}).get(gid)
            if self.check_records and known and recorded(known):
                self.duplicate_title = known
                return
            with _make_session("") as session:
                info = parse_hitomi_gallery(
                    session, gid, log=lambda msg, level="info": self.log.emit(msg, level),
                    cancel_flag=self._cancel,
                    title_callback=recorded if self.check_records else None,
                )
            if info.get("record_hit"):
                self.duplicate_title = info["record_hit"]
                return
            if self._cancel[0]:
                self.err.emit("已取消")
                return
            n = len(info.get("images") or [])
            self.log.emit(
                f"解析完成：{info.get('title', '')[:60]} · {n} 张",
                "ok",
            )
            self.ok.emit(info)
        except Exception as e:
            if self._cancel[0] or "用户取消" in str(e):
                self.err.emit("已取消")
            else:
                self.err.emit(str(e).strip() or repr(e))


class NhentaiParseWorker(QThread):
    ok = pyqtSignal(dict)
    err = pyqtSignal(str)
    log = pyqtSignal(str, str)

    def __init__(self, url_text: str, cancel_flag=None, *, check_records=False, known_titles=None):
        super().__init__()
        self.check_records = check_records
        self.known_titles = known_titles
        self.duplicate_title = ""
        self.gallery_id = None
        self.url_text = url_text
        self._cancel = cancel_flag if cancel_flag is not None else [False]

    def run(self):
        if not HAS_REQUESTS:
            self.err.emit("未安装 requests\n\n请执行：pip install requests")
            return
        try:
            gid = extract_nhentai_id(self.url_text)
        except Exception as e:
            self.err.emit(str(e))
            return
        self.log.emit(f"图库 ID：{gid}", "info")
        try:
            def recorded(title):
                return has_record("gallery_nhentai", _safe_folder_name(title, "nhentai") + ".zip")

            self.gallery_id = gid
            known = (self.known_titles or {}).get(gid)
            if self.check_records and known and recorded(known):
                self.duplicate_title = known
                return
            with _make_session("") as session:
                info = parse_nhentai_gallery(
                    session, gid, log=lambda msg, level="info": self.log.emit(msg, level),
                    cancel_flag=self._cancel,
                    title_callback=recorded if self.check_records else None,
                )
            if info.get("record_hit"):
                self.duplicate_title = info["record_hit"]
                return
            if self._cancel[0]:
                self.err.emit("已取消")
                return
            n = len(info.get("images") or [])
            self.log.emit(f"解析完成：{info.get('title', '')[:60]} · {n} 张", "ok")
            self.ok.emit(info)
        except Exception as e:
            if self._cancel[0] or "用户取消" in str(e):
                self.err.emit("已取消")
            else:
                self.err.emit(str(e).strip() or repr(e))


class HitomiDebugWorker(QThread):
    """后台跑 debug_hitomi_gallery，避免卡 UI。"""
    done = pyqtSignal(object)

    def __init__(self, url_text: str, sample: int = 8, parent=None):
        super().__init__(parent)
        self._url = url_text
        self._sample = sample

    def run(self):
        try:
            rep = debug_hitomi_gallery(self._url, sample=self._sample)
            self.done.emit(rep)
        except Exception as ex:
            self.done.emit({"ok": False, "error": str(ex), "report_path": ""})


def _hitomi_part_dir(save_dir: str, title: str, tag: str = "hitomi") -> str:
    """未完成的单张暂存目录。下完并打成 zip 后删掉。"""
    tag = (tag or "hitomi").strip() or "hitomi"
    leaf = _safe_folder_name(title or tag, tag)
    return os.path.join(save_dir, "." + leaf + "." + tag + "-part")


def _hitomi_part_count(part_dir: str) -> int:
    if not part_dir or not os.path.isdir(part_dir):
        return 0
    count = 0
    try:
        names = os.listdir(part_dir)
    except Exception:
        return 0
    for fn in names:
        if fn.startswith("_"):
            continue
        path = os.path.join(part_dir, fn)
        try:
            if os.path.isfile(path) and os.path.getsize(path) > 256:
                count += 1
        except Exception:
            continue
    return count


def _hitomi_url_expired(err) -> bool:
    """直链失效才需要重拉 gg.js。超时和断线沿用当前地址再试。"""
    text = str(err or "").lower()
    return any(k in text for k in ("403", "404", "html", "过期", "forbidden"))


class HitomiZipDownloadWorker(QThread):
    """hitomi.la：对齐官网 Download 按钮 —— 逐张拉 webp 后打成一个 .zip。

    实测（tools/hitomi_zip_debug.py）：
      · 页面 #dl-button → download.js → JSZip + FileSaver
      · 串行 XHR webp（throttle≈1s）→ 浏览器本地生成 title.zip
      · /download/{id}.zip 等服务端整包 URL 全部 404
    因此「单一 ZIP」只能复刻客户端流程，不能一次 GET 拿整包。
    输出：{save_dir}/{title}.zip
    """

    progress = pyqtSignal(int, str)
    ok = pyqtSignal(str)  # zip 路径或所在目录
    err = pyqtSignal(str)
    log = pyqtSignal(str, str)
    done_detail = pyqtSignal(dict)
    item_done = pyqtSignal(str)
    finished_clean = pyqtSignal()

    def __init__(
        self,
        images: list,
        save_dir: str,
        title: str = "",
        delay_ms: int = 1000,
        skip_existing: bool = True,
        cancel_flag=None,
        *,
        retries: int = 3,
        mode: str = "download",
        refresh_gg: bool = True,
        part_tag: str = "hitomi",
        name_fallback: str = "hitomi",
    ):
        super().__init__()
        self.images = list(images or [])
        self.save_dir = save_dir
        self.title = title or "hitomi"
        self.delay_ms = max(0, int(delay_ms if delay_ms is not None else 1000))
        self.skip_existing = bool(skip_existing)
        self._cancel = cancel_flag if cancel_flag is not None else [False]
        self.retries = max(1, int(retries))
        self.mode = mode or "download"
        # 默认给 hitomi 重拉 gg.js。其它站点直链已经写好时关掉。
        self.refresh_gg = bool(refresh_gg)
        self.part_tag = (part_tag or "hitomi").strip() or "hitomi"
        self.name_fallback = (name_fallback or "hitomi").strip() or "hitomi"

    def _interruptible_sleep(self, ms: int) -> bool:
        if ms <= 0:
            return bool(self._cancel[0])
        waited = 0
        step = 50
        while waited < ms:
            if self._cancel[0]:
                return True
            time.sleep(step / 1000.0)
            waited += step
        return bool(self._cancel[0])

    @staticmethod
    def _is_webp(data: bytes) -> bool:
        # RIFF....WEBP
        return (
            isinstance(data, (bytes, bytearray))
            and len(data) >= 12
            and data[:4] == b"RIFF"
            and data[8:12] == b"WEBP"
        )

    def _fetch_webp(self, session, url: str, referer: str, deadline=None) -> bytes:
        headers = {
            "Referer": referer or "https://hitomi.la/",
            "Accept": "image/webp,image/apng,image/*,*/*;q=0.8",
        }
        timeout = _budget_timeout(deadline, 15, 35)
        r = session.get(url, headers=headers, timeout=timeout)
        r.raise_for_status()
        data = r.content or b""
        ct = (r.headers.get("Content-Type") or "").lower()
        if b"<html" in data[:200].lower() or "text/html" in ct:
            raise RuntimeError("CDN 返回 HTML（直链可能过期或缺少 Referer）")
        if len(data) < 64:
            raise RuntimeError("文件过小，可能不是图片")
        if not self._is_webp(data):
            # 偶发仍是 avif/jpeg；允许非 webp 但拒绝 HTML
            if data[:3] in (b"\xff\xd8\xff",) or data[:8] == b"\x89PNG\r\n\x1a\n":
                return bytes(data)
            if data[:6] in (b"GIF87a", b"GIF89a"):
                return bytes(data)
            if data[:4] == b"RIFF":
                return bytes(data)
            raise RuntimeError(f"非图片内容（content-type={ct or '?'}）")
        return bytes(data)

    def run(self):
        import zipfile

        if not HAS_REQUESTS:
            self.err.emit("未安装 requests")
            self.finished_clean.emit()
            return
        if not self.images:
            self.err.emit("没有可下载的图片")
            self.finished_clean.emit()
            return

        save_dir = (self.save_dir or "").strip() or os.path.join(
            os.path.expanduser("~/Downloads"), "hitomi.la"
        )
        try:
            os.makedirs(save_dir, exist_ok=True)
        except Exception as e:
            self.err.emit(f"无法创建目录：{e}")
            self.finished_clean.emit()
            return

        zip_base = _safe_folder_name(self.title, self.name_fallback)
        zip_path = os.path.join(save_dir, f"{zip_base}.zip")

        if self.skip_existing and os.path.isfile(zip_path) and os.path.getsize(zip_path) > 256:
            self.log.emit(f"已存在 zip，跳过：{zip_path}", "ok")
            for it in self.images:
                try:
                    self.item_done.emit(str(it.get("name") or ""))
                except Exception:
                    pass
            self.progress.emit(100, "已存在 ✓")
            self.done_detail.emit({
                "folder": save_dir,
                "zip_path": zip_path,
                "ok_n": len(self.images),
                "skip_n": len(self.images),
                "fail_n": 0,
                "failed": [],
                "mode": self.mode,
            })
            self.ok.emit(zip_path)
            self.finished_clean.emit()
            return

        session = _make_session("")
        if self.refresh_gg:
            self.log.emit(
                f"官网同款打包：共 {len(self.images)} 张 webp → {zip_path}",
                "info",
            )
            # 下载前再刷一次 gg，并按最新 b 重算直链（防止解析后 b 轮换）
            try:
                cases, default_m, case_m, b = _hitomi_load_gg(session, force=True)
                for it in self.images:
                    h = (it.get("hash") or "").strip()
                    if h:
                        it["url"] = _hitomi_webp_url(h, cases, default_m, case_m, b)
                self.log.emit(
                    f"直链已按最新 gg 刷新 · m=({default_m}/{case_m}) · b={b}",
                    "ok",
                )
            except Exception as e:
                self.log.emit(f"刷新 gg.js 失败（沿用解析时直链）：{e}", "warn")
        else:
            self.log.emit(
                f"打包：共 {len(self.images)} 张 → {zip_path}",
                "info",
            )

        total = len(self.images)
        ok_n = 0
        fail_n = 0
        failed = []
        # 先落单张，全部成功再打 zip。中断后同一标题可以接着下。
        part_dir = _hitomi_part_dir(save_dir, self.title, self.part_tag)
        manifest_path = os.path.join(part_dir, "_manifest.json")
        tmp_zip = zip_path + ".part"
        try:
            os.makedirs(part_dir, exist_ok=True)
        except Exception as e:
            self.err.emit(f"无法创建暂存目录：{e}")
            self.finished_clean.emit()
            return
        manifest = {}
        try:
            if os.path.isfile(manifest_path):
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    loaded = json.load(mf)
                if isinstance(loaded, dict):
                    manifest = loaded
        except Exception:
            manifest = {}

        def _save_manifest():
            try:
                with open(manifest_path, "w", encoding="utf-8") as mf:
                    json.dump(manifest, mf, ensure_ascii=False)
            except Exception:
                pass

        try:
            used_names = set()
            for i, item in enumerate(self.images):
                if self._cancel[0]:
                    self.err.emit("已取消")
                    self.finished_clean.emit()
                    return
                item = dict(item)
                name = item.get("name") or f"{i + 1:04d}"
                zip_name = (item.get("zip_name") or f"{name}.webp").replace("\\", "/")
                base_zn = zip_name
                n = 1
                while zip_name.lower() in used_names:
                    stem, ext = os.path.splitext(base_zn)
                    zip_name = f"{stem}_{n}{ext or '.webp'}"
                    n += 1
                used_names.add(zip_name.lower())

                pct = int(i * 100 / max(1, total))
                self.progress.emit(pct, f"打包 {i + 1}/{total}")
                part_path = os.path.join(part_dir, name + ".img")
                try:
                    reused = os.path.isfile(part_path) and os.path.getsize(part_path) > 256
                except Exception:
                    reused = False
                if reused:
                    manifest[name] = zip_name
                    ok_n += 1
                    try:
                        self.item_done.emit(name)
                    except Exception:
                        pass
                    if (i + 1) % 5 == 0 or i + 1 == total:
                        self.log.emit(f"  ✓ {i + 1}/{total}  沿用暂存 {name}", "ok")
                    continue

                url = item.get("url") or ""
                referer = item.get("referer") or "https://hitomi.la/"
                last_err = None
                data = None
                deadline = time.monotonic() + _IMAGE_DEADLINE_SEC
                for attempt in range(1, self.retries + 1):
                    if self._cancel[0]:
                        self.err.emit("已取消")
                        self.finished_clean.emit()
                        return
                    if time.monotonic() >= deadline:
                        last_err = RuntimeError(
                            f"单张超过 {_IMAGE_DEADLINE_SEC} 秒，先跳过"
                        )
                        break
                    try:
                        if attempt > 1:
                            self.log.emit(
                                f"  ↻ {name} 第 {attempt}/{self.retries} 次重试…",
                                "info",
                            )
                            expired = self.refresh_gg and _hitomi_url_expired(last_err)
                            if expired:
                                try:
                                    cases, default_m, case_m, b = _hitomi_load_gg(
                                        session, force=True
                                    )
                                    h = (item.get("hash") or "").strip()
                                    if h:
                                        url = _hitomi_webp_url(
                                            h, cases, default_m, case_m, b
                                        )
                                        item["url"] = url
                                    self.log.emit("  直链失效，已重拉 gg.js", "info")
                                except Exception:
                                    pass
                            left_ms = int((deadline - time.monotonic()) * 1000)
                            if left_ms < 2000:
                                last_err = RuntimeError(
                                    f"单张超过 {_IMAGE_DEADLINE_SEC} 秒，先跳过"
                                )
                                break
                            if self._interruptible_sleep(
                                min(2000, 500 * attempt, left_ms - 1000)
                            ):
                                self.err.emit("已取消")
                                self.finished_clean.emit()
                                return
                        if not url:
                            raise RuntimeError("无图片地址")
                        data = self._fetch_webp(session, url, referer, deadline=deadline)
                        last_err = None
                        break
                    except Exception as e:
                        last_err = e
                        data = None
                        if "用户取消" in str(e):
                            self.err.emit("已取消")
                            self.finished_clean.emit()
                            return

                if data is not None:
                    if self._is_webp(data) and not zip_name.lower().endswith(".webp"):
                        zip_name = os.path.splitext(zip_name)[0] + ".webp"
                    try:
                        with open(part_path, "wb") as pf:
                            pf.write(data)
                    except Exception as we:
                        last_err = we
                        data = None
                if data is not None:
                    manifest[name] = zip_name
                    _save_manifest()
                    ok_n += 1
                    try:
                        self.item_done.emit(name)
                    except Exception:
                        pass
                    if (i + 1) % 5 == 0 or i + 1 == total:
                        self.log.emit(
                            f"  ✓ {i + 1}/{total}  {zip_name}  ({len(data)} B)",
                            "ok",
                        )
                else:
                    fail_n += 1
                    failed.append(item)
                    self.log.emit(f"  ✗ {name}：{last_err}", "warn")

                if self.delay_ms and i + 1 < total:
                    if self._interruptible_sleep(self.delay_ms):
                        self.err.emit("已取消")
                        self.finished_clean.emit()
                        return

            if ok_n == 0:
                self.err.emit("全部下载失败，未生成 zip")
                self.finished_clean.emit()
                return

            if fail_n:
                self.progress.emit(100, "未完成")
                detail = {
                    "folder": save_dir,
                    "zip_path": "",
                    "ok_n": ok_n,
                    "skip_n": 0,
                    "fail_n": fail_n,
                    "failed": failed,
                    "mode": self.mode,
                }
                self.done_detail.emit(detail)
                self.log.emit(
                    f"未下完：成功 {ok_n} · 失败 {fail_n} · 已暂存，下次同一标题接着下",
                    "warn",
                )
                names = ", ".join((it.get("name") or "?") for it in failed[:12])
                more = f" 等 {len(failed)} 张" if len(failed) > 12 else ""
                self.log.emit(f"失败序号：{names}{more}", "warn")
                self.ok.emit(part_dir)
                return

            if os.path.isfile(tmp_zip):
                try:
                    os.remove(tmp_zip)
                except Exception:
                    pass
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as zf:
                for item in self.images:
                    name = item.get("name") or ""
                    zip_name = manifest.get(name) or ""
                    part_path = os.path.join(part_dir, name + ".img")
                    if not name or not zip_name or not os.path.isfile(part_path):
                        continue
                    zf.write(part_path, zip_name)
            try:
                if os.path.isfile(zip_path):
                    os.remove(zip_path)
            except Exception:
                pass
            os.replace(tmp_zip, zip_path)
            try:
                for fn in os.listdir(part_dir):
                    try:
                        os.remove(os.path.join(part_dir, fn))
                    except Exception:
                        pass
                os.rmdir(part_dir)
            except Exception:
                pass

            self.progress.emit(100, "完成 ✓")
            detail = {
                "folder": save_dir,
                "zip_path": zip_path,
                "ok_n": ok_n,
                "skip_n": 0,
                "fail_n": 0,
                "failed": [],
                "mode": self.mode,
            }
            self.done_detail.emit(detail)
            self.log.emit(f"打包完成：成功 {ok_n} · 失败 0 · {zip_path}", "ok")
            self.ok.emit(zip_path)
        except Exception as e:
            try:
                if os.path.isfile(tmp_zip):
                    os.remove(tmp_zip)
            except Exception:
                pass
            if self._cancel[0] or "用户取消" in str(e):
                self.err.emit("已取消")
            else:
                self.err.emit(str(e))
        finally:
            self.finished_clean.emit()


class GalleryDownloadWorker(QThread):
    progress = pyqtSignal(int, str)  # 0-100, status
    ok = pyqtSignal(str)             # 目录
    err = pyqtSignal(str)
    log = pyqtSignal(str, str)
    # {folder, ok_n, skip_n, fail_n, failed: [item,...], mode}
    done_detail = pyqtSignal(dict)
    # 单张成功落盘后通知 UI 把对应内容卡变灰（name 如 0001）
    item_done = pyqtSignal(str)
    finished_clean = pyqtSignal()

    def __init__(
        self,
        images: list,
        save_dir: str,
        title: str = "",
        cookie_path: str = "",
        delay_ms: int = 1200,
        skip_existing: bool = True,
        cancel_flag=None,
        *,
        retries: int = 3,
        refresh_url: bool = True,
        gallery_url: str = "",
        mode: str = "download",  # download | fill
        folder_override: str = "",
        feed=None,
        expected_total: int = 0,
    ):
        super().__init__()
        self.images = list(images or [])
        self.save_dir = save_dir
        self.title = title or "gallery"
        self.cookie_path = (cookie_path or "").strip()
        self.delay_ms = max(0, int(delay_ms))
        self.skip_existing = bool(skip_existing)
        self._cancel = cancel_flag if cancel_flag is not None else [False]
        self.retries = max(1, int(retries))
        self.refresh_url = bool(refresh_url)
        self.gallery_url = gallery_url or ""
        self.mode = mode or "download"
        # 序列补全：强制写入用户指定的已有作品目录（不经 title 再拼一层）
        self.folder_override = (folder_override or "").strip()
        # feed：解析线程边抽出边塞进来，None 表示解析结束。空则按下发列表下。
        self._feed = feed
        try:
            self.expected_total = max(0, int(expected_total or 0))
        except (TypeError, ValueError):
            self.expected_total = 0

    def _interruptible_sleep(self, ms: int) -> bool:
        """返回 True 表示被取消。"""
        if ms <= 0:
            return bool(self._cancel[0])
        waited = 0
        step = 50
        while waited < ms:
            if self._cancel[0]:
                return True
            time.sleep(step / 1000.0)
            waited += step
        return bool(self._cancel[0])

    def _iter_download_jobs(self):
        """按列表，或从 feed 里取出一张再下一张。产出 (序号, 条目, 总数)。"""
        feed = self._feed
        if feed is None:
            total = len(self.images)
            for i, item in enumerate(self.images):
                yield i, item, total
            return
        hint = int(self.expected_total or 0)
        index = 0
        while True:
            if self._cancel[0]:
                raise Exception("用户取消")
            try:
                item = feed.get(timeout=0.2)
            except queue.Empty:
                continue
            if self._cancel[0]:
                raise Exception("用户取消")
            if item is None:
                return
            if not isinstance(item, dict):
                continue
            index += 1
            total = hint if hint >= index else index
            yield index - 1, item, total

    def run(self):
        if not HAS_REQUESTS:
            self.err.emit("未安装 requests")
            self.finished_clean.emit()
            return
        if self._feed is None and not self.images:
            self.err.emit("没有可下载的图片")
            self.finished_clean.emit()
            return
        if self.folder_override:
            folder = os.path.abspath(self.folder_override)
        else:
            folder = gallery_folder_path(self.save_dir, self.title)
        try:
            os.makedirs(folder, exist_ok=True)
            # 兜底：Windows 可能剥掉路径段尾部空格/点，用真实目录名回写，避免后续 open ENOENT
            parent, leaf = os.path.dirname(folder), os.path.basename(folder)
            if parent and leaf and os.path.isdir(parent):
                try:
                    for ent in os.listdir(parent):
                        if ent.rstrip(" .") == leaf.rstrip(" .") and ent != leaf:
                            alt = os.path.join(parent, ent)
                            if os.path.isdir(alt):
                                folder = alt
                                break
                except Exception:
                    pass
            # 再确认可写（尽早暴露路径问题）
            if not os.path.isdir(folder):
                raise OSError(f"目录创建后不存在：{folder}")
            probe = os.path.join(folder, ".write_test")
            with open(probe, "wb") as _pf:
                _pf.write(b"ok")
            try:
                os.remove(probe)
            except Exception:
                pass
        except Exception as e:
            self.err.emit(f"无法创建目录：{e}")
            self.finished_clean.emit()
            return

        tag = "补全" if self.mode == "fill" else "下载"
        planned = int(self.expected_total or 0) or len(self.images)
        plan_txt = str(planned) if planned else "若干"
        self.log.emit(
            f"{tag}保存到：{folder} · 共 {plan_txt} 项 · 每张最多 {_IMAGE_DEADLINE_SEC} 秒",
            "info",
        )
        session = _make_session("")
        ok_n = 0
        skip_n = 0
        fail_n = 0
        failed = []
        stems = folder_image_stems(folder)

        try:
            for i, item, total in self._iter_download_jobs():
                if self._cancel[0]:
                    self.err.emit("已取消")
                    self.finished_clean.emit()
                    return

                # 拷贝一份，避免污染原列表时仍可回写 url
                item = dict(item)
                url = item.get("url") or ""
                referer = item.get("referer") or ""
                name = item.get("name") or f"{int(item.get('index') or i + 1):04d}"
                item["name"] = name
                pct = int(i * 100 / max(1, total))
                self.progress.emit(pct, f"{tag} {i + 1}/{total}")

                if self.skip_existing and _stem_hit(stems, name):
                    skip_n += 1
                    ok_n += 1
                    try:
                        self.item_done.emit(name)
                    except Exception:
                        pass
                    continue

                dest_base = os.path.join(folder, name)
                # 旧图保留到新文件通过校验并成功提交之后。
                old_images = []
                if not self.skip_existing and _stem_hit(stems, name):
                    old_images = [dest_base + "." + ext
                                  for ext in ("webp", "jpg", "jpeg", "png", "gif", "avif", "bmp")
                                  if os.path.isfile(dest_base + "." + ext)]
                last_err = None
                saved = ""
                # 补全模式多给几次机会（hath SSL 断连很常见），但整张仍受截止时间限制
                max_try = max(int(self.retries or 3), 5 if self.mode == "fill" else 3)
                deadline = time.monotonic() + _IMAGE_DEADLINE_SEC
                rotate_on_failure = (
                    self.mode == "fill" and self.refresh_url and bool(referer)
                    and (urlparse(url).hostname or "").endswith(".hath.network")
                )

                for attempt in range(1, max_try + 1):
                    if self._cancel[0]:
                        self.err.emit("已取消")
                        self.finished_clean.emit()
                        return
                    if time.monotonic() >= deadline:
                        last_err = RuntimeError(
                            f"单张超过 {_IMAGE_DEADLINE_SEC} 秒，先跳过"
                        )
                        break
                    try:
                        # 第 2 次起：刷新直链；第 3 次起走 nl 换 H@H 节点
                        if attempt > 1 and self.refresh_url and referer:
                            use_nl = rotate_on_failure or attempt >= 3 or (
                                last_err is not None
                                and any(
                                    k in str(last_err).lower()
                                    for k in ("ssl", "eof", "connection", "reset")
                                )
                            )
                            self.log.emit(
                                f"  ↻ {name} 第 {attempt}/{max_try} 次："
                                + ("尝试换 H@H 节点并" if use_nl else "")
                                + "重新拉取阅读页直链…",
                                "info",
                            )
                            try:
                                fresh = refresh_image_url(
                                    session,
                                    item,
                                    self.gallery_url,
                                    rotate_nl=use_nl,
                                    deadline=deadline if rotate_on_failure else None,
                                )
                                if fresh:
                                    if use_nl and urlparse(fresh).netloc != urlparse(url).netloc:
                                        self.log.emit(f"  {name} 已切换图片节点", "info")
                                    url = fresh
                                    item["url"] = fresh
                            except Exception as re_e:
                                self.log.emit(
                                    f"  刷新直链失败（仍用旧链）：{re_e}",
                                    "warn",
                                )
                            # SSL 后多等一会再打下一节点；不超过这张的截止时间
                            wait_ms = 1200 if use_nl else 800
                            wait_ms = min(4000, wait_ms + 400 * (attempt - 1))
                            left_ms = int((deadline - time.monotonic()) * 1000)
                            if left_ms < 2000:
                                last_err = RuntimeError(
                                    f"单张超过 {_IMAGE_DEADLINE_SEC} 秒，先跳过"
                                )
                                break
                            wait_ms = min(wait_ms, left_ms - 1000)
                            if self._interruptible_sleep(wait_ms):
                                self.err.emit("已取消")
                                self.finished_clean.emit()
                                return
                        elif attempt > 1:
                            self.log.emit(
                                f"  ↻ {name} 第 {attempt}/{max_try} 次重试…",
                                "info",
                            )
                            left_ms = int((deadline - time.monotonic()) * 1000)
                            if left_ms < 2000:
                                last_err = RuntimeError(
                                    f"单张超过 {_IMAGE_DEADLINE_SEC} 秒，先跳过"
                                )
                                break
                            if self._interruptible_sleep(min(2500, 600 * attempt, left_ms - 1000)):
                                self.err.emit("已取消")
                                self.finished_clean.emit()
                                return

                        if not url:
                            raise RuntimeError("无图片地址")

                        candidates = [url] + [
                            u for u in (item.get("url_alts") or [])
                            if u and u != url
                        ]
                        # 去重保序
                        seen_c = set()
                        uniq_c = []
                        for c in candidates:
                            if c and c not in seen_c:
                                seen_c.add(c)
                                uniq_c.append(c)
                        candidates = uniq_c

                        quick_node_attempt = rotate_on_failure and (
                            attempt == 1 or (attempt == 2 and bool(item.get("reload_url")))
                        )
                        if quick_node_attempt:
                            candidates = [url]
                        last_try_err = None
                        saved = ""
                        for cand in candidates:
                            try:
                                saved = download_one_image(
                                    session, cand, dest_base,
                                    referer=referer,
                                    cancel_flag=self._cancel,
                                    timeout=(15, 35),
                                    deadline=deadline,
                                    quick_node_attempt=quick_node_attempt,
                                )
                                if cand != url:
                                    item["url"] = cand
                                    url = cand
                                last_try_err = None
                                break
                            except Exception as ce:
                                last_try_err = ce
                                if "用户取消" in str(ce):
                                    raise
                                continue
                        if last_try_err is not None and not saved:
                            raise last_try_err
                        last_err = None
                        break
                    except Exception as e:
                        last_err = e
                        if "用户取消" in str(e):
                            self.err.emit("已取消")
                            self.finished_clean.emit()
                            return
                        if attempt >= max_try:
                            break
                        # 间歇性 SSL：换新 Session 避免坏连接复用
                        try:
                            err_l = str(e).lower()
                            if any(k in err_l for k in ("ssl", "eof", "connection")):
                                session = _make_session("")
                        except Exception:
                            pass

                if last_err is None and saved:
                    for old in old_images:
                        if os.path.normcase(old) != os.path.normcase(saved):
                            try:
                                os.remove(old)
                            except OSError:
                                pass
                    ok_n += 1
                    _remember_stem(stems, name)
                    try:
                        self.item_done.emit(name)
                    except Exception:
                        pass
                    if self.mode == "fill" or (i + 1) % 5 == 0 or i + 1 == total:
                        self.log.emit(
                            f"  ✓ {i + 1}/{total}  {os.path.basename(saved)}",
                            "ok",
                        )
                else:
                    fail_n += 1
                    failed.append(item)
                    self.log.emit(f"  ✗ {name}：{last_err}", "warn")

                if self.delay_ms and i + 1 < total:
                    if self._interruptible_sleep(self.delay_ms):
                        self.err.emit("已取消")
                        self.finished_clean.emit()
                        return

            self.progress.emit(100, "完成 ✓")
            detail = {
                "folder": folder,
                "ok_n": ok_n,
                "skip_n": skip_n,
                "fail_n": fail_n,
                "failed": failed,
                "mode": self.mode,
            }
            self.done_detail.emit(detail)
            self.log.emit(
                f"{tag}完成：成功 {ok_n}（含跳过 {skip_n}）· 失败 {fail_n} · 目录 {folder}",
                "ok" if fail_n == 0 else "warn",
            )
            if fail_n and failed:
                names = ", ".join(
                    (it.get("name") or "?") for it in failed[:12]
                )
                more = f" 等 {len(failed)} 张" if len(failed) > 12 else ""
                self.log.emit(
                    f"失败序号：{names}{more} → 可点「补全下载」再试",
                    "warn",
                )
            if ok_n == 0 and fail_n > 0:
                self.err.emit("全部下载失败")
            elif ok_n > 0:
                self.ok.emit(folder)
            elif skip_n == total:
                self.ok.emit(folder)
        except Exception as e:
            if self._cancel[0] or "用户取消" in str(e):
                self.err.emit("已取消")
            else:
                self.err.emit(str(e))
        finally:
            self.finished_clean.emit()


# ── UI ───────────────────────────────────────────────────────────────────────

class GalleryNameCard(QFrame):
    """图源内容卡：仅图名、无缩略图。

    交互约定（与「选中下载」队列一致）：
    · 未下载 / 失败：始终亮起，固定进队，点击无效（不能点灭）
    · 已下载：默认灰色；点击亮起=要重下，再点恢复灰色
    尺寸约视频 MediaCard 的 1/4 量级。
    """
    CARD_W = 55
    CARD_H = 34

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.item = dict(item or {})
        self._name = str(self.item.get("name") or self.item.get("index") or "?")
        self._downloaded = False
        self._failed = False
        # 选中=亮起，参与「选中下载」
        self._selected = True
        self.setObjectName("GalleryNameCard")
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self.setAttribute(Qt.WA_StyledBackground, True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        self.lbl = QLabel(self._name)
        self.lbl.setAlignment(Qt.AlignCenter)
        self.lbl.setWordWrap(False)
        lay.addWidget(self.lbl)
        self.refresh_theme()

    def is_selected(self) -> bool:
        return bool(self._selected)

    def set_selected(self, yes: bool):
        # 未下载（含失败）不可熄灭：始终亮起、始终可被「选中下载」
        if not self._downloaded:
            yes = True
        self._selected = bool(yes)
        self.refresh_theme()

    def set_downloaded(self, yes: bool, *, keep_selected: bool = False):
        """标记已下载。默认取消选中（变灰）；keep_selected 时保持当前选中。"""
        self._downloaded = bool(yes)
        if yes:
            self._failed = False
            if not keep_selected:
                self._selected = False
        else:
            # 未下载：强制亮起，保证进「选中下载」队列
            self._selected = True
        self.refresh_theme()

    def set_failed(self, yes: bool):
        self._failed = bool(yes)
        if yes:
            # 失败=未到手：保持亮起，点「选中下载」即可重试（不可点灭）
            self._downloaded = False
            self._selected = True
        self.refresh_theme()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            if not self._downloaded:
                self._open_gallery_folder()
            e.accept()
            return
        super().mousePressEvent(e)

    def _open_gallery_folder(self):
        w = self.parent()
        while w is not None:
            if hasattr(w, "_gallery_dir"):
                try:
                    folder = w._gallery_dir()
                    if folder and os.path.isdir(folder):
                        os.startfile(folder)
                except Exception:
                    pass
                return
            w = w.parent()

    def _notify_parent_selection(self):
        """灰卡点选后刷新页头「选中数」与「选中下载」按钮。"""
        w = self.parent()
        while w is not None:
            if hasattr(w, "_sync_card_selection_ui"):
                try:
                    w._sync_card_selection_ui()
                except Exception:
                    pass
                return
            w = w.parent()

    def refresh_theme(self, *_):
        # 优先级：选中亮起 > 失败提示 > 已下载灰色 > 未选中暗淡
        if self._selected:
            bg = tk("panel")
            fg = tk("text_strong")
            bd = tk("accent")
            weight = "700"
        elif self._failed:
            bg = tk("panel_2")
            fg = tk("warn")
            bd = tk("warn")
            weight = "600"
        elif self._downloaded:
            bg = tk("panel_3")
            fg = tk("text_faint")
            bd = tk("border_soft")
            weight = "400"
        else:
            bg = tk("panel_3")
            fg = tk("text_dim")
            bd = tk("border_soft")
            weight = "400"
        style = (bg, fg, bd, weight, self._downloaded)
        if getattr(self, "_card_style", None) == style:
            return
        self._card_style = style
        # 仅已下载灰卡可点切换；未下载用箭头光标，避免「能点」的错觉
        self.setCursor(Qt.PointingHandCursor if not self._downloaded else Qt.ArrowCursor)
        self.setStyleSheet(
            f"QFrame#GalleryNameCard{{"
            f"background:{bg}; border:1px solid {bd}; border-radius:6px;}}"
        )
        self.lbl.setStyleSheet(
            f"color:{fg}; font-size:11px; font-weight:{weight};"
            f" background:transparent; border:none;"
        )


# ── 图集「运行日志」跟底 ────────────────────────────────────────────────────
# 批处理（尤其 e-hentai 逐图打日志）时，QTextEdit 富文本 append 后滚动条
# maximum 往往晚一拍才更新。旧逻辑用「当前是否在底部」决定是否跟底：
# 一旦 setValue 钉到了过期的 maximum，下一行就会判成「用户上翻了」并永久停滚。
# 改为显式 stick 标志 + 写入时 guard，仅用户手动滚动才取消跟底。

def _gallery_log_bind(page, log_box: QTextEdit) -> None:
    """初始化跟底状态，并监听滚动条（用户手动上翻时取消 stick）。"""
    page._log_stick_bottom = True
    page._log_scroll_guard = False
    page._log_scroll_fix_timer = None
    try:
        log_box.verticalScrollBar().valueChanged.connect(
            lambda v, p=page: _gallery_log_on_scroll(p, v)
        )
    except Exception:
        pass


def _gallery_log_on_scroll(page, value: int) -> None:
    if getattr(page, "_log_scroll_guard", False):
        return
    box = getattr(page, "log_box", None)
    if box is None:
        return
    try:
        sb = box.verticalScrollBar()
        page._log_stick_bottom = int(value) >= max(0, sb.maximum() - 8)
    except Exception:
        pass


def _gallery_log_clear(page) -> None:
    box = getattr(page, "log_box", None)
    if box is not None:
        box.clear()
    page._inline_blocks = {}
    page._log_stick_bottom = True


def _gallery_log_should_follow(page) -> bool:
    if bool(getattr(page, "_log_stick_bottom", True)):
        return True
    box = getattr(page, "log_box", None)
    if box is None:
        return True
    try:
        sb = box.verticalScrollBar()
        if sb.value() >= max(0, sb.maximum() - 8):
            page._log_stick_bottom = True
            return True
    except Exception:
        pass
    return False


def _gallery_log_scroll_bottom(page) -> None:
    """立刻钉底 + 合并一次 0ms 延迟钉底（等文档布局刷新 maximum）。"""
    page._log_stick_bottom = True
    _gallery_log_scroll_bottom_now(page)
    t = getattr(page, "_log_scroll_fix_timer", None)
    if t is None:
        t = QTimer(page)
        t.setSingleShot(True)
        t.timeout.connect(lambda p=page: _gallery_log_scroll_bottom_now(p))
        page._log_scroll_fix_timer = t
    # 高频日志时反复 restart，只在本轮事件循环空闲后再钉一次
    t.start(0)


def _gallery_log_scroll_bottom_now(page) -> None:
    if not bool(getattr(page, "_log_stick_bottom", True)):
        return
    box = getattr(page, "log_box", None)
    if box is None:
        return
    page._log_scroll_guard = True
    try:
        cursor = box.textCursor()
        cursor.movePosition(QTextCursor.End)
        box.setTextCursor(cursor)
        box.ensureCursorVisible()
        sb = box.verticalScrollBar()
        sb.setValue(sb.maximum())
    except Exception:
        pass
    finally:
        page._log_scroll_guard = False


def _gallery_log_append(page, msg, level="info") -> None:
    """写入运行日志；默认跟底，用户上翻后不强拉。"""
    box = getattr(page, "log_box", None)
    if box is None:
        return

    inline_key = None
    if isinstance(level, str) and level.startswith("inline:"):
        inline_key = level[7:]
        level = "info"

    colors = {
        "ok": tk("ok"), "err": tk("err"),
        "warn": tk("warn"), "info": tk("text_mut"),
        "blue": tk("info"),
    }
    color = colors.get(level, tk("text_mut"))
    ts = time.strftime("%H:%M:%S")
    html = (
        f'<span style="color:{tk("text_faint")}">[{ts}]</span> '
        f'<span style="color:{color}">{msg}</span>'
    )

    should_follow = _gallery_log_should_follow(page)
    if not hasattr(page, "_inline_blocks") or page._inline_blocks is None:
        page._inline_blocks = {}

    page._log_scroll_guard = True
    try:
        if inline_key:
            if inline_key in page._inline_blocks:
                block_num = page._inline_blocks[inline_key]
                block = box.document().findBlockByNumber(block_num)
                if block.isValid():
                    cursor = QTextCursor(block)
                    cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
                    cursor.insertHtml(html)
                else:
                    box.append(html)
                    page._inline_blocks[inline_key] = box.document().lastBlock().blockNumber()
            else:
                box.append(html)
                page._inline_blocks[inline_key] = box.document().lastBlock().blockNumber()
        else:
            page._inline_blocks.clear()
            box.append(html)
    finally:
        page._log_scroll_guard = False

    if should_follow:
        _gallery_log_scroll_bottom(page)


_RECORD_SKIP_YELLOW = "#eab308"
_RECORD_SKIP_TIP = (
    "开：读取本页已下记录，命中则跳过重复下载\n"
    "关：不查记录，正常解析并下载；磁盘已有文件仍会提示覆盖/改名/中止"
)


def _record_skip_widgets(page) -> list:
    """页签「防」+ 页底滑动开关（同一状态）。"""
    out = []
    for attr in ("sw_record_skip", "sw_record_skip_bar"):
        w = getattr(page, attr, None)
        if w is not None:
            out.append(w)
    return out


def _record_skip_enabled(page) -> bool:
    """防重开关：开=按已下记录跳过；关=不查记录。无开关时默认开。"""
    for w in _record_skip_widgets(page):
        try:
            return bool(w.isChecked())
        except Exception:
            continue
    return True


def _gallery_set_record_skip(page, on: bool) -> None:
    on = bool(on)
    for w in _record_skip_widgets(page):
        try:
            if bool(w.isChecked()) != on:
                w.setChecked(on)
        except Exception:
            pass
    _gallery_apply_record_hint(page)


def _should_skip_by_record(page, name: str, *, note_continue: bool = True) -> bool:
    """命中 downloaded.txt 里的 e-hentai / hitomi 段且开关开启 → 跳过下载。

    关开关或序列补全（_bypass_record）时不跳过。
    关开关但记录命中时，note_continue=True 会打一条「继续」日志。
    """
    if getattr(page, "_bypass_record", False) or is_forced_retry(page):
        return False
    key = (getattr(page, "_record_key", "") or "").strip()
    label = (name or "").strip()
    if not key or not label:
        return False
    if not has_record(key, label):
        return False
    if not _record_skip_enabled(page):
        if note_continue:
            try:
                page._log(f"记录中已有「{label}」，防重已关，继续", "warn")
            except Exception:
                pass
        return False
    return True


def _gallery_on_record_skip_toggled(page, src=None):
    if src is not None:
        try:
            on = bool(src.isChecked())
        except Exception:
            on = _record_skip_enabled(page)
    else:
        on = _record_skip_enabled(page)
    _gallery_set_record_skip(page, on)
    try:
        page._log(
            "已下记录防重：" + ("开（命中则跳过）" if on else "关（不查记录，继续下载）"),
            "info",
        )
    except Exception:
        pass


def _gallery_normalize_added_names(added_names) -> list:
    if not added_names:
        return []
    if isinstance(added_names, str):
        added_names = [added_names]
    out = []
    for x in added_names:
        s = str(x or "").strip()
        if s:
            out.append(s)
    return out


def _gallery_record_hint_text(page, added_names=None) -> str:
    key = (getattr(page, "_record_key", "") or "").strip()
    n = 0
    if key:
        try:
            n = len(load_records(key))
        except Exception:
            n = 0
    head = f"已有 {n}条"
    names = _gallery_normalize_added_names(added_names)
    if not names:
        return head
    tail = "  ".join(f"添加 {name}" for name in names)
    return f"{head}  {tail}"


def _gallery_canonical_record_name(page) -> str:
    """只记解析标题本名：EH 目录名，hitomi 为 Title.zip。不加 _02 / (2)。"""
    key = (getattr(page, "_record_key", "") or "").strip()
    if not key:
        return ""
    info = getattr(page, "_info", None) or {}
    raw = (info.get("title") or "").strip()
    if not raw:
        return ""
    if key in ("gallery_hitomi", "gallery_nhentai"):
        fallback = "nhentai" if key == "gallery_nhentai" else "hitomi"
        leaf = _safe_folder_name(raw, fallback)
        return leaf if leaf.lower().endswith(".zip") else f"{leaf}.zip"
    return _safe_folder_name(raw, "gallery")


def _gallery_commit_download_record(page) -> list:
    """下载结束后只写入本名。已有则跳过。"""
    key = (getattr(page, "_record_key", "") or "").strip()
    if not key:
        return []
    name = _gallery_canonical_record_name(page)
    if not name:
        return []
    added = []
    if add_record(key, name):
        added.append(name)
        try:
            page._log(f"防重记录已更新：{name}", "ok")
        except Exception:
            pass
        try:
            page._refresh_record_count(added)
        except Exception:
            pass
    else:
        try:
            page._refresh_record_count()
        except Exception:
            pass
    return added


def _gallery_apply_record_hint(page, added_names=None):
    lbl = getattr(page, "lbl_record_hint", None) or getattr(page, "lbl_record_count", None)
    if lbl is None:
        return
    try:
        text = _gallery_record_hint_text(page, added_names)
        if hasattr(lbl, "setFullText"):
            lbl.setFullText(text)
        else:
            lbl.setText(text)
        lbl.setToolTip(text)
    except Exception:
        pass


def _gallery_reload_record_editor(page, editor):
    if editor is None:
        return
    key = (getattr(page, "_record_key", "") or "").strip()
    lines = load_records(key) if key else []
    text = "\n".join(lines)
    if text:
        text += "\n"
    editor.setPlainText(text)


_GALLERY_RECORD_TITLE = {
    "gallery_eh": "e-hentai.org",
    "gallery_hitomi": "hitomi.la",
    "gallery_nhentai": "nhentai.net",
}


def _open_gallery_records_dialog(page):
    """已下记录弹窗。e-hentai 与 hitomi 各看各的段，作品名一律编号。"""
    key = (getattr(page, "_record_key", "") or "").strip()
    if not key:
        return
    label = _GALLERY_RECORD_TITLE.get(key, "")
    title = f"记录文件 · {label}" if label else "记录文件"

    dlg = RecordListDialog(
        page,
        title,
        _gallery_records_path(key),
        default_size=(760, 660),
        minimum_size=(600, 400),
        size_key="gallery",
        classify=classify_gallery,
    )
    preview = dlg
    lbl_total = dlg
    _gallery_reload_record_editor(page, preview)

    def _editor_count() -> int:
        return sum(
            1
            for ln in parse_record_text(preview.toPlainText())
            if not is_record_sep(ln)
        )

    def _set_total_text():
        lbl_total.set_count_text(f"共 {_editor_count()} 条")

    def _on_editor_changed():
        _set_total_text()

    preview.textChanged.connect(_on_editor_changed)
    _set_total_text()

    def _make_btn(text, role="plain"):
        return dlg.make_button(text, role)

    def _write_editor_to_file():
        lines = parse_record_text(preview.toPlainText())
        if not save_records(key, lines):
            message_box_warn(dlg, "保存失败", "无法写入已下记录文件。")
            return False
        return True

    def _do_add_dir():
        if hasattr(page, "_on_update_list"):
            try:
                page._on_update_list()
            except Exception:
                log.exception("添加已经下目录失败")
                return
        _gallery_reload_record_editor(page, preview)
        _set_total_text()

    def _do_add_file():
        def _tell(text, *, warn=False):
            fn = message_box_warn if warn else message_box_info
            QTimer.singleShot(0, lambda t=text, w=warn, f=fn: f(dlg, "添加记录文件", t))

        try:
            start = os.path.join(os.path.expanduser("~"), "Desktop")
            if not os.path.isdir(start):
                start = os.path.expanduser("~")
            path, _ = QFileDialog.getOpenFileName(
                dlg, "选择记录文件", start,
                "文本文件 (*.txt);;所有文件 (*.*)",
            )
            path = (path or "").strip().strip('"')
            if not path:
                return
            log.info("添加记录文件 选中 %s", path)
            incoming = read_record_file_lines(path)
            if incoming is None:
                log.warning("添加记录文件 读取失败 path=%s", path)
                _tell(f"无法读取该文件：\n{path}", warn=True)
                return
            if not incoming:
                log.info("添加记录文件 无可用行 path=%s", path)
                _tell("文件里没有可用记录（需要每行一条名称）。", warn=True)
                return
            current = parse_record_text(preview.toPlainText())
            new_lines, added = merge_record_lines(current, incoming)
            skipped = len(incoming) - len(added)
            log.info(
                "添加记录文件 incoming=%s added=%s skipped=%s sample=%s",
                len(incoming), len(added), skipped, (added or incoming)[:3],
            )
            if added:
                new_text = "\n".join(new_lines)
                if new_text:
                    new_text += "\n"
                preview.blockSignals(True)
                try:
                    preview.setPlainText(new_text)
                finally:
                    preview.blockSignals(False)
                if not save_records(key, parse_record_text(new_text)):
                    _tell("已读入编辑框，但写入记录文件失败。", warn=True)
                    _set_total_text()
                    return
                if hasattr(page, "_refresh_record_count"):
                    page._refresh_record_count()
                else:
                    _gallery_apply_record_hint(page)
                try:
                    page._log(f"已下载：从文件新增 {len(added)} 条记录", "ok")
                except Exception:
                    pass
                preview.scroll_to_end()
            else:
                try:
                    page._log("已下载：文件中无新记录", "ok")
                except Exception:
                    pass
            _set_total_text()
            extra = f" · 本次新增 {len(added)} 条，跳过 {skipped} 条已有"
            lbl_total.set_count_text(f"共 {_editor_count()} 条{extra}")
            _tell(
                f"已读 {len(incoming)} 条\n"
                f"新增 {len(added)} 条\n"
                f"跳过 {skipped} 条（已有）"
            )
        except Exception as e:
            log.exception("添加记录文件失败")
            _tell(f"导入出错：{e}", warn=True)

    def _scroll_to_sep():
        preview.reveal("-----")

    def _do_dedupe():
        # 不自动删：只把 标题_02 / 标题 (2) 挪到 ----- 下，给人眼看
        lines = parse_record_text(preview.toPlainText())
        normal, suspects = split_suspect_record_lines(lines)
        new_text = format_records_with_suspects(normal, suspects)
        preview.blockSignals(True)
        try:
            preview.setPlainText(new_text)
        finally:
            preview.blockSignals(False)
        out_lines = parse_record_text(new_text)
        if not save_records(key, out_lines):
            message_box_warn(dlg, "保存失败", "无法写回记录文件。")
            _set_total_text()
            return
        if hasattr(page, "_refresh_record_count"):
            page._refresh_record_count()
        else:
            _gallery_apply_record_hint(page)
        _set_total_text()
        if suspects:
            QTimer.singleShot(0, _scroll_to_sep)

    def _do_save_close():
        if _write_editor_to_file():
            if hasattr(page, "_refresh_record_count"):
                page._refresh_record_count()
            dlg.accept()

    btn_add = _make_btn("添加已经下目录", "action")
    btn_add.clicked.connect(_do_add_dir)
    dlg.add_left(btn_add)

    btn_add_file = _make_btn("添加记录文件", "action")
    btn_add_file.setToolTip("从其它 .txt 合并记录（去重追加）")
    btn_add_file.clicked.connect(_do_add_file)
    dlg.add_left(btn_add_file)

    btn_dedupe = _make_btn("整理记录", "warn")
    btn_dedupe.clicked.connect(_do_dedupe)
    dlg.add_left(btn_dedupe)

    btn_save = _make_btn("保存并关闭", "primary")
    btn_save.clicked.connect(_do_save_close)
    dlg.add_right(btn_save)

    btn_close = _make_btn("关闭")
    btn_close.clicked.connect(dlg.reject)
    dlg.add_right(btn_close)

    dlg.exec_()


def _build_gallery_record_bar(page, *, visible: bool = True) -> QWidget:
    """页底一行：左提示（条数 / 加记录反馈）+ 右「已下记录」。"""
    bar = QWidget(page)
    bar.setObjectName("GalleryRecordBar")
    bar.setAttribute(Qt.WA_StyledBackground, True)
    bar.setStyleSheet("#GalleryRecordBar{background:transparent;border:none;}")
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(CARD_LEFT_GAP, 2, CARD_RIGHT_GAP, 2)
    lay.setSpacing(8)

    hint = _ElideLabel("已有 0条")
    hint.setFixedHeight(MEDIUM_BUTTON_H)
    hint.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    hint.setObjectName("GalleryRecordHint")
    hint.setStyleSheet(
        "QLabel#GalleryRecordHint{font-size:12px;color:#94a3b8;padding:0 4px;"
        "background:transparent;border:none;}"
    )
    hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    page.lbl_record_hint = hint
    page.lbl_record_count = hint  # 兼容旧刷新逻辑
    lay.addWidget(hint, 1)

    # 「已下记录」左侧滑动开关，与页签「防」同步
    try:
        from ui_main import SideToggleSwitch
        sw_bar = SideToggleSwitch(on_color=_RECORD_SKIP_YELLOW, parent=bar)
    except Exception:
        log.exception("创建已下记录防重开关失败")
        sw_bar = None
    if sw_bar is not None:
        sw_bar.setChecked(True)
        sw_bar.setToolTip(_RECORD_SKIP_TIP)
        sw_bar.clicked.connect(lambda: _gallery_on_record_skip_toggled(page, sw_bar))
        page.sw_record_skip_bar = sw_bar
        lay.addWidget(sw_bar, 0, Qt.AlignVCenter)
    else:
        page.sw_record_skip_bar = None

    btn = apply_mini_button(QPushButton("已下记录"))
    btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    btn.setMinimumWidth(max(72, btn.sizeHint().width()))
    btn.clicked.connect(page._on_view_file)
    page.btn_records = btn
    page.btn_view_file = btn
    lay.addWidget(btn, 0, Qt.AlignVCenter)

    page._record_bar = bar
    bar.setVisible(bool(visible))
    return bar


def _gallery_card_scroll(page):
    """图源卡真正画在哪个滚动区。

    pixiv / hitomi / nhentai 把布局借到可见页之后，隐藏页自己的滚动区宽度是 0。
    还按那个宽度去算，可见列表的高度会停在空白边距，卡片被裁没。
    """
    lay = getattr(page, "_card_layout", None)
    host = lay.parentWidget() if lay is not None else None
    own = getattr(page, "card_scroll", None)
    if host is not None and (own is None or own.widget() is not host):
        w = host.parent()
        while w is not None and not isinstance(w, QScrollArea):
            w = w.parent()
        if isinstance(w, QScrollArea):
            return w
    return own


def _gallery_relayout_cards(page):
    sc = _gallery_card_scroll(page)
    lay = getattr(page, "_card_layout", None)
    if sc is None or lay is None:
        return
    inner = sc.widget()
    if inner is None:
        return
    lay.invalidate()
    for _ in range(2):
        w = max(1, sc.viewport().width() or sc.width() or inner.width() or 1)
        need_h = max(0, int(lay.heightForWidth(w)))
        if inner.minimumHeight() != need_h:
            inner.setMinimumHeight(need_h)
        inner.updateGeometry()
    inner.update()
    try:
        sc.viewport().update()
    except Exception:
        pass


def _batch_card_layout(fn):
    """批量显示卡片时，避免 Qt 每显示一张都重排整个列表。"""
    @wraps(fn)
    def update(page, *args, **kwargs):
        layout = page._card_layout
        if not layout.isEnabled():
            return fn(page, *args, **kwargs)
        layout.setEnabled(False)
        try:
            return fn(page, *args, **kwargs)
        finally:
            layout.setEnabled(True)
            layout.invalidate()
            _schedule_card_layout(page)
    return update


def _schedule_card_layout(page):
    """同一轮连续到达的图片只排版一次，定时器随页面销毁。"""
    timer = getattr(page, "_card_layout_timer", None)
    if timer is None:
        timer = page._card_layout_timer = QTimer(page)
        timer.setSingleShot(True)
        timer.timeout.connect(page._relayout_name_cards)
    if not timer.isActive():
        timer.start(0)


def _gallery_push_pending_card(page, item: dict):
    """保留流式任务的全部图源，已完成项由复选框控制可见性。"""
    if not isinstance(item, dict):
        return
    name = str(item.get("name") or item.get("index") or "").strip()
    if not name:
        return
    done = _stem_hit(page._stream_stems, name)
    card = page._card_by_name.get(name)
    if card is not None:
        if done and not card._downloaded:
            _gallery_mark_done(page, name)
        return
    card = GalleryNameCard(item)
    if done:
        card.set_downloaded(True)
    page._name_cards.append(card)
    page._card_by_name[name] = card
    page._card_layout.addWidget(card)
    card.setVisible(not (done and page.chk_hide_done.isChecked()))
    _schedule_card_layout(page)


def _gallery_mark_done(page, name):
    card = page._card_by_name.get(str(name or "").strip())
    if card is None:
        return
    card.set_downloaded(True)
    if page.chk_hide_done.isChecked():
        card.hide()
        _schedule_card_layout(page)


class _GalleryEHentaiPage(QWidget):
    """网页图集：解析图源 + 一键下载。（原 PageGallery 主体，现作为「e-hentai.org」分页内容）"""

    # 侧栏「图集下载」下 2px 进度线：active, 0–100, 颜色(与本页进度条 chunk 一致)
    nav_progress = pyqtSignal(bool, int, str)
    # 本页批处理气泡前缀 ZZ（「e-hentai.org批处理 X/Y」）
    _BATCH_LABEL = "e-hentai.org"
    # 自动下载引擎内部 platform key
    _BATCH_ENGINE_KEY = "ehentai"

    def __init__(self):
        super().__init__()
        self._info = None
        self._parse_worker = None
        self._dl_worker = None
        self._cancel = [False]
        self._auto_dl = False
        self._stream_suppress = False
        self._stream_hold = True
        self._stream_active = False
        self._stream_settled = False
        self._stream_q = None
        self._stream_expected = 0
        self._stream_title = ""
        self._stream_source = ""
        self._last_failed = []            # 最近一次下载失败的条目
        self._last_download_ok = False   # 供自动下载引擎判断本次下载是否成功
        self._name_cards = []             # [GalleryNameCard, ...]
        self._card_by_name = {}           # name -> GalleryNameCard
        self._nav_busy = False            # 解析或下载中（侧栏进度线可见）
        self._tail_url_text = ""
        self._tail_expected_count = 0
        self._is_placeholder = False      # True：本实例已被冻结为「假页」（见 freeze_as_placeholder）
        self._inline_blocks = {}          # inline_key -> block_number，用于原地更新日志行
        # 序列文件检查 → 补全：只下指定缺失名，写回指定目录，完成后可删清单
        self._fill_only_names = None      # set[str] | None
        self._fill_report_path = ""
        self._gallery_dir_override = ""
        self._bypass_record = False
        self._fill_pending_url = ""
        self._fill_planned_n = 0
        self._fill_gallery_folder_snap = ""
        self._fill_actual_folder = ""
        self._fill_active_once = False
        self._fill_finishing = False
        self._fill_current_i = 0          # 气泡进度 当前项（1-based 进行中）
        self._fill_ok_n = 0
        self._fill_err_n = 0
        self._fill_skip_n = 0
        # 批处理状态
        self._batch_urls = []
        self._batch_index = 0
        self._batch_mode = False
        self._batch_ok = 0
        self._batch_err = 0
        self._batch_skip = 0
        self._batch_file_path = ""
        self._batch_stop_requested = False  # F6：当前条完成后中止
        self._batch_platform_label = self._BATCH_LABEL
        self._record_key = "gallery_eh"
        self._confirmed_titles = OrderedDict()
        self._batch_timer = QTimer(self)
        self._batch_timer.setSingleShot(True)
        self._batch_timer.timeout.connect(self._batch_next)

        theme.changed.connect(self.refresh_theme)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # ══ 解析与下载 ═══════════════════════════════════════════════════════
        gb = make_card("CardGalleryParse", borderless=True)
        gv = QVBoxLayout(gb)
        gv.setSpacing(0)
        gv.setContentsMargins(0, max(0, CARD_TOP_GAP - 6), 0, CARD_BOTTOM_GAP)
        self._theme_titles = []
        self._func_cards = [gb]

        body = QWidget()
        body.setObjectName("GalleryParseBody")
        body.setStyleSheet("#GalleryParseBody{background:transparent;border:none;}")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(7)
        gv.addWidget(body, 1)

        # 保存位置（页面不展示）
        self.save_edit = QLineEdit(
            os.path.join(os.path.expanduser("~"), "Downloads", "Galleries").replace("\\", "/")
        )
        self.save_edit.setMinimumWidth(0)
        self.save_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._sv_icon = apply_folder_path_edit(self.save_edit)
        self.save_edit.setVisible(False)

        # ── 第1行：链接输入 + 取消 ──
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        url_wrap = QWidget()
        url_wrap.setAttribute(Qt.WA_StyledBackground, True)
        url_wrap.setStyleSheet("background: transparent;")
        url_wrap_lay = QVBoxLayout(url_wrap)
        url_wrap_lay.setContentsMargins(0, 0, 0, 0)
        url_wrap_lay.setSpacing(0)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("粘贴 e-hentai 图库链接 → 回车自动解析下载")
        self.url_edit.setFixedHeight(MEDIUM_BUTTON_H)
        self._url_icon = apply_folder_path_edit(self.url_edit)
        self.url_edit.returnPressed.connect(lambda: self._start_flow(False))
        url_wrap_lay.addWidget(self.url_edit)
        self._dl_progress_line = DouyinProgressLine()
        url_wrap_lay.addWidget(self._dl_progress_line)
        row1.addWidget(url_wrap, 1)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("BtnCancel")
        self.btn_cancel.setFixedHeight(MEDIUM_BUTTON_H)
        self.btn_cancel.setFixedWidth(56)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(lambda: self._cancel.__setitem__(0, True))
        row1.addWidget(self.btn_cancel, 0, Qt.AlignTop)
        bl.addLayout(row1)

        # ── 第2行：提示 ──
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        self.lbl_hint = QLabel("粘贴链接 → 回车自动解析")
        self.lbl_hint.setFixedHeight(MEDIUM_BUTTON_H)
        self.lbl_hint.setAlignment(Qt.AlignVCenter)
        self._hint_row = row2
        row2.addWidget(self.lbl_hint, 1)
        bl.addLayout(row2)

        root.addWidget(gb, 0)

        # ══ 图源列表（小号内容卡 · 高度约占页面 30%）══════════════════════════
        media_head = QHBoxLayout()
        lbl_media = QLabel("图源列表")
        lbl_media.setObjectName("SecTitle")
        media_head.addWidget(lbl_media)
        media_head.addStretch(1)
        self.chk_hide_done = QCheckBox("隐藏完成")
        self.chk_hide_done.setStyleSheet("background:transparent; font-size:12px;")
        self.chk_hide_done.toggled.connect(self._toggle_hide_done)
        media_head.addWidget(self.chk_hide_done)
        self.btn_sel_dl = QPushButton("选中下载")
        self.btn_sel_dl.setObjectName("BtnSmall")
        self.btn_sel_dl.setMinimumWidth(84)
        self.btn_sel_dl.setEnabled(False)
        self.btn_sel_dl.setStyleSheet("QPushButton{padding:2px 10px;} QPushButton:disabled{color:#555555;background:transparent;border-color:#333333;}")
        mark_action(self.btn_sel_dl)
        self.btn_sel_dl.clicked.connect(self._download_selected)
        media_head.addWidget(self.btn_sel_dl)
        self.btn_open_dir = QPushButton("打开目录")
        self.btn_open_dir.setObjectName("BtnSmall")
        compact_folder_button(self.btn_open_dir)
        self.btn_open_dir.setEnabled(True)
        self.btn_open_dir.setStyleSheet("QPushButton{padding:2px 10px;} QPushButton:disabled{color:#555555;background:transparent;border-color:#333333;}")
        self.btn_open_dir.clicked.connect(self._open_save_dir)
        media_head.addWidget(self.btn_open_dir)
        root.addLayout(media_head)
        self.card_scroll = QScrollArea()
        self.card_scroll.setWidgetResizable(True)
        self.card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.card_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.card_scroll.setMinimumHeight(GalleryNameCard.CARD_H * 3 + 16)
        self.card_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.card_scroll.setFrameShape(QFrame.NoFrame)
        self.card_scroll.setObjectName("GalleryCardScroll")
        self.card_scroll.viewport().setAutoFillBackground(False)
        self.card_scroll.setStyleSheet(
            "QScrollArea#GalleryCardScroll{background:transparent;border:none;}"
            "QScrollArea#GalleryCardScroll > QWidget > QWidget{background:transparent;}"
        )
        card_inner = QWidget()
        card_inner.setObjectName("GalleryCardInner")
        card_inner.setAutoFillBackground(False)
        card_inner.setStyleSheet(
            "#GalleryCardInner{background:transparent;border:none;}"
        )
        self._card_layout = FlowLayout(card_inner, margin=4, h_spacing=6, v_spacing=6)
        self.card_scroll.setWidget(card_inner)
        # 高度在 resizeEvent 里按页面 30% 设定
        root.addWidget(self.card_scroll, 0)

        self._empty_hint = None
        self._show_empty_cards()

        # ══ 运行日志 ═════════════════════════════════════════════════════════
        card_log = make_card("CardGalleryLog", borderless=True)
        log_lay = QVBoxLayout(card_log)
        log_lay.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        log_lay.setSpacing(0)
        title_log = install_card_title(card_log, log_lay, "运行日志")
        self._theme_titles.append(title_log)
        self._func_cards.append(card_log)

        head = title_log.parentWidget()
        head_l = head.layout() if head else None
        if head_l is not None:
            head_l.removeWidget(title_log)
            title_row = QHBoxLayout()
            title_row.setContentsMargins(0, 0, 0, 0)
            title_row.setSpacing(6)
            title_row.addWidget(title_log, 0, Qt.AlignVCenter)
            title_row.addStretch(1)
            self.btn_clear_log = apply_mini_button(QPushButton("清除记录"))
            self.btn_clear_log.clicked.connect(lambda: _gallery_log_clear(self))
            title_row.addWidget(self.btn_clear_log, 0, Qt.AlignVCenter)
            head_l.addLayout(title_row)

        self.log_box = DownloadLogBox(self._scroll_log_bottom)
        self.log_box.setObjectName("GalleryLogBox")
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(72)
        self.log_box.setFrameShape(QFrame.NoFrame)
        apply_simple_record(self.log_box)
        _gallery_log_bind(self, self.log_box)
        log_lay.addWidget(self.log_box, 1)
        root.addWidget(card_log, 1)

        # 页底：防重复下载记录
        root.addWidget(_build_gallery_record_bar(self, visible=True), 0)
        self._refresh_record_count()

        if not HAS_REQUESTS:
            QTimer.singleShot(0, lambda: self._log(
                "未检测到 requests，请 pip install requests", "err"
            ))
        # 首帧后按 30% 高度定图源列表
        QTimer.singleShot(0, self._sync_card_strip_height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_card_strip_height()

    def _sync_card_strip_height(self):
        """图源列表区域高度 ≈ 页面高度的 30%。"""
        sc = getattr(self, "card_scroll", None)
        if sc is None:
            return
        h = self.height()
        if h <= 0:
            return
        # 至少 3 行小卡，最多不超过页面一半
        target = int(h * 0.30)
        lo = GalleryNameCard.CARD_H * 3 + 16
        hi = max(lo, int(h * 0.50))
        target = max(lo, min(hi, target))
        if sc.height() != target:
            sc.setFixedHeight(target)
        # 条带高度变化后视口变宽/变窄，需重算内容高度（否则大量卡被裁切）
        self._relayout_name_cards()

    def _relayout_name_cards(self):
        """批量增删内容卡后强制刷新滚动区内容高度。

        FlowLayout 的 minimumSize 只反映单卡，QScrollArea(widgetResizable)
        在仅 addWidget、窗口未 resize 时不会按 heightForWidth 撑开内容，
        结果：只能看到前 2～3 行、无纵向滚动条，表现为「内容卡显示不全」。
        两遍计算：滚动条出现后视口变窄，行数可能增加。
        """
        _gallery_relayout_cards(self)

    # ── 主题 / 日志 ──────────────────────────────────────────────────────────


    def refresh_theme(self, *_):
        restyle_folder_path_edit(self.save_edit, getattr(self, "_sv_icon", None))
        restyle_folder_path_edit(self.url_edit, getattr(self, "_url_icon", None))
        for lbl in self._theme_titles:
            restyle_card_title(lbl)
        for frame in self._func_cards:
            restyle_card_frame(frame)
        for c in getattr(self, "_name_cards", []):
            if hasattr(c, "refresh_theme"):
                c.refresh_theme()

    def _log(self, msg, level="info"):
        _gallery_log_append(self, msg, level)

    def _scroll_log_bottom(self):
        _gallery_log_scroll_bottom(self)

    def _project_dir_name(self) -> str:
        """当前作品下载目录名（与落盘文件夹一致，不含路径）。"""
        ov = getattr(self, "_folder_title_override", None)
        raw = str(ov or "").strip() or str((self._info or {}).get("title") or "").strip()
        if not raw:
            return ""
        return _safe_folder_name(raw, "gallery")

    def _with_project(self, text: str) -> str:
        return _append_project_name(text, self._project_dir_name())

    def _set_status(self, text, color=None):
        """状态提示行：下载相关必须醒目，有色时加粗。

        过程中/完成后自动追加项目名（下载目录名），如「已下 2/2 · 无题_17」。
        """
        if hasattr(self, "lbl_hint") and self.lbl_hint is not None:
            body = text or ""
            if _status_needs_project(body):
                body = self._with_project(body)
            if self._batch_mode and self._batch_urls:
                idx = self._batch_index
                total = len(self._batch_urls)
                display = f"进度 {idx}/{total}：" + body
            else:
                display = body
            self.lbl_hint.setText(display)
            col = color or tk("text_mut")
            weight = "700" if color else "600"
            self.lbl_hint.setStyleSheet(
                f"color:{col}; font-weight:{weight}; font-size:13px;"
            )

    @staticmethod
    def _progress_gradient_color(pct: int) -> str:
        pct = max(0, min(100, pct))
        red, yellow, green = (239, 68, 68), (234, 179, 8), (34, 197, 94)
        if pct <= 50:
            c0, c1, t = red, yellow, pct / 50
        else:
            c0, c1, t = yellow, green, (pct - 50) / 50
        r = round(c0[0] + (c1[0] - c0[0]) * t)
        g = round(c0[1] + (c1[1] - c0[1]) * t)
        b = round(c0[2] + (c1[2] - c0[2]) * t)
        return f"#{r:02x}{g:02x}{b:02x}"

    def _done_ratio_color(self, done_n: int, total: int) -> str:
        """已下/总数 统计色：全完成绿、未开始橙、进行中走进度渐变。"""
        total = max(0, int(total or 0))
        done_n = max(0, int(done_n or 0))
        if total <= 0:
            return tk("text_mut")
        if done_n >= total:
            return tk("ok")
        if done_n <= 0:
            return tk("warn")
        return self._progress_gradient_color(int(done_n * 100 / total))

    def _on_progress_value(self, value):
        # 空闲时不刷新线，避免任务结束后被残留进度值再次点亮
        if not getattr(self, "_nav_busy", False):
            return
        color = self._progress_gradient_color(value)
        try:
            self._dl_progress_line.set_progress(value, color)
        except Exception:
            pass
        if not (self._parse_worker and self._parse_worker.isRunning()):
            self._emit_nav_progress(True, int(value), mode="progress")

    def _emit_nav_progress(self, active: bool, pct: int = 0, mode: str = "progress"):
        """页内简易进度线 + 侧栏进度线统一入口。

        显示：busy=解析灰线 / progress=下载彩色。
        隐藏：必须 active=False（完成/失败/取消/已下载过/无任务）。
        """
        self._batch_emit_gen = batch_signal_gen(self)
        self._nav_busy = bool(active)
        if not active:
            try:
                self.nav_progress.emit(False, 0, "")
            except Exception:
                pass
            try:
                self._dl_progress_line.hide_line()
            except Exception:
                pass
            return
        if mode == "busy":
            # 灰色整线（亮/暗主题都清晰的 slate）
            try:
                self.nav_progress.emit(True, -1, "#94a3b8")
            except Exception:
                pass
            try:
                self._dl_progress_line.set_busy(True)
            except Exception:
                pass
            return
        pct = max(0, min(100, int(pct or 0)))
        color = self._progress_gradient_color(pct)
        try:
            self.nav_progress.emit(True, pct, color)
        except Exception:
            pass
        try:
            self._dl_progress_line.set_progress(pct, color)
        except Exception:
            pass

        self.save_edit.setVisible(False)

    # ── 下载间隔：由父级 PageGallery 统一管理 ──

    def _delay_ms(self) -> int:
        if hasattr(self, "_gallery_delay_fn") and self._gallery_delay_fn:
            return self._gallery_delay_fn()
        return _DELAY_DEFAULT_SEC * 1000

    # ── 用户习惯（records/user.txt · gallery 段）────────────────────────────
    def export_settings(self) -> dict:
        """导出图集页设置，供 user_prefs 落盘。"""
        return {
            "save_path": (self.save_edit.text() or "").strip(),
            "check_records": _record_skip_enabled(self),
        }

    def apply_settings(self, d: dict):
        """从 user.txt 恢复设置。未知/空字段保持现状。"""
        if not isinstance(d, dict):
            return

        path = (d.get("save_path") or "").strip()
        if path:
            self.save_edit.blockSignals(True)
            try:
                self.save_edit.setText(path.replace("\\", "/"))
            finally:
                self.save_edit.blockSignals(False)
            scan_dir_records("gallery_eh", path)

        if "check_records" in d:
            _gallery_set_record_skip(self, bool(d.get("check_records")))

        # 下载间隔在 PageGallery 统一控件上，子页通常无 _set_delay_ms
        if "delay_ms" in d:
            try:
                fn = getattr(self, "_set_delay_ms", None)
                if callable(fn):
                    fn(int(d.get("delay_ms")))
            except Exception:
                pass

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(
            self, "选择保存目录",
            self.save_edit.text().strip() or os.path.expanduser("~"),
        )
        if d:
            self.save_edit.setText(d.replace("\\", "/"))

    def _show_help(self):
        from styles.style_all import message_box_info
        message_box_info(
            self,
            "图集下载说明",
            "1. 粘贴 e-hentai / exhentai 图库链接，自动解析图片直链并下载\n\n"
            "2. 内容卡亮起 = 待下载，变灰 = 已下载，点击灰卡可重新亮起重下\n\n"
            "3. 请控制下载间隔，避免触发站点限制\n\n"
            "需要登录才能看的图库，公开解析会失败。",
        )

    def _find_page_video_engine(self):
        """查找主窗口上的 PageVideo（自动下载引擎）。"""
        w = self
        while w is not None:
            pv = getattr(w, "page_douyin", None)
            if pv is not None and hasattr(pv, "start_batch_from_file"):
                return pv, w
            try:
                w = w.parent()
            except Exception:
                break
        return None, None

    def _batch_choose_file(self):
        """图集「批处理」：选文件后统一走自动下载（支持混链）。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择批处理文件", os.path.expanduser("~"),
            "文本文件 (*.txt);;所有文件 (*)"
        )
        if not path:
            return
        pv, mw = self._find_page_video_engine()
        if pv is None:
            host = self.window()
            if host is not None and hasattr(host, "_ensure_page"):
                try:
                    host._ensure_page("video")
                except Exception:
                    log.exception("批处理创建视频页失败")
                pv = getattr(host, "page_douyin", None)
                mw = host
        if pv is None:
            self._log("未找到自动下载引擎，无法启动批处理", "err")
            self._set_status("自动下载引擎不可用", tk("err"))
            return
        try:
            from pages.page_download import open_download_section
            open_download_section(self, "video", auto=True)
        except Exception:
            log.exception("批处理切换到视频下载失败")
        self._log("批处理 → 自动下载（混链按平台分发）…", "ok")
        if not pv.start_batch_from_file(path):
            self._log("自动下载未能启动", "warn")
            self._set_status("自动下载未启动", tk("warn"))

    def request_batch_stop(self) -> bool:
        """F6：优先转自动下载引擎；否则立刻取消本页任务并收口（用户中止）。"""
        pv, _mw = self._find_page_video_engine()
        if pv is not None and getattr(pv, "_batch_mode", False):
            if hasattr(pv, "request_batch_stop"):
                return bool(pv.request_batch_stop())
            return False
        # 序列补全进行中：立刻置取消
        if getattr(self, "_fill_active_once", False) or getattr(
            self, "_fill_only_names", None
        ) is not None:
            try:
                self._cancel[0] = True
            except Exception:
                pass
            set_batch_progress_note("用户中止")
            try:
                self._fill_bubble(note="用户中止")
            except Exception:
                pass
            return True
        if not getattr(self, "_batch_mode", False):
            return False
        if getattr(self, "_batch_stop_requested", False):
            set_batch_progress_note("用户中止")
            return True
        self._batch_stop_requested = True
        set_batch_progress_note("用户中止")
        try:
            self._cancel[0] = True
        except Exception:
            pass
        try:
            self._batch_timer.stop()
        except Exception:
            pass
        QTimer.singleShot(0, self._batch_next)
        return True

    def _batch_current_record_url(self) -> str:
        """当前条写入记录文件时的原文（优先输入框，其次本页批处理列表）。"""
        text = ""
        try:
            text = (self.url_edit.text() or "").strip()
        except Exception:
            text = ""
        if text:
            return text
        if getattr(self, "_batch_mode", False):
            urls = getattr(self, "_batch_urls", None) or []
            idx = int(getattr(self, "_batch_index", 0) or 0) - 1
            if 0 <= idx < len(urls):
                return (urls[idx] or "").strip()
        return ""

    def _batch_remove_current_record_line(self) -> bool:
        """本页批处理：校验成功后从记录文件删当前行。"""
        path = (getattr(self, "_batch_file_path", None) or "").strip()
        url = self._batch_current_record_url()
        if not path or not url:
            return False
        ok = _batch_remove_url_from_file(path, url)
        if ok:
            self._log(f"✓ 已从记录删除：{url[:60]}…", "ok")
        else:
            self._log(f"⚠ 记录删行未匹配：{url[:60]}…", "warn")
        return ok

    def _report_unified_batch_result(self, ok: bool = None, note: str = ""):
        """把本条结果上报给 PageVideo 自动下载引擎（校验通过才删行）。"""
        if ok is None:
            ok = bool(getattr(self, "_last_download_ok", False))
        note = (note or getattr(self, "_last_batch_note", None) or "").strip()
        if not note:
            note = "成功" if ok else "失败"
        eng = _find_unified_batch_engine(self)
        if eng is None:
            return False
        try:
            eng.notify_batch_item_done(
                bool(ok),
                note=note,
                source=getattr(self, "_BATCH_ENGINE_KEY", "") or "",
                gen=batch_signal_gen(self),
            )
            return True
        except Exception:
            return False

    def _batch_schedule_next(self, delay_ms: int = 2000):
        """预约下一条；若已 F6 中止则立刻收口。"""
        if getattr(self, "_batch_stop_requested", False):
            try:
                self._batch_timer.stop()
            except Exception:
                pass
            QTimer.singleShot(0, self._batch_next)
            return
        self._batch_timer.start(int(delay_ms))

    def _batch_next(self):
        if getattr(self, "_batch_stop_requested", False) or (
            not self._batch_mode or not self._batch_urls
            or self._batch_index >= len(self._batch_urls)
        ):
            cnt = self._batch_index
            ok = self._batch_ok
            err = self._batch_err
            skip = self._batch_skip
            path = self._batch_file_path
            stopped = bool(getattr(self, "_batch_stop_requested", False))
            self._batch_urls = []
            self._batch_index = 0
            self._batch_mode = False
            self._batch_file_path = ""
            self._batch_ok = 0
            self._batch_err = 0
            self._batch_skip = 0
            self._batch_stop_requested = False
            if hasattr(self, "btn_batch"):
                self.btn_batch.setEnabled(True)
            try:
                stop_batch_progress_toast()
            except Exception:
                pass
            # 批处理收口：强制隐藏简易进度线，避免异常路径漏 hide
            try:
                self._emit_nav_progress(False)
            except Exception:
                pass
            # 完成摘要不再写本页状态/日志（统一由速存图文侧报告承接）
            if cnt > 0:
                show_cursor_toast(
                    "批处理",
                    "用户中止" if stopped else "完成",
                    current=cnt, total=cnt,
                    ok=ok, skip=skip, err=err,
                    accent="info" if stopped else "ok",
                )
            if cnt > 0 and not stopped and err == 0 and path and os.path.isfile(path):
                # 逐条已删行；文件空了则删文件
                try:
                    with open(path, "r", encoding="utf-8-sig") as f:
                        remaining = [
                            ln for ln in f
                            if ln.strip() and not ln.strip().startswith("#")
                        ]
                    if not remaining:
                        os.remove(path)
                except Exception:
                    pass
            return
        url = self._batch_urls[self._batch_index].strip()
        self._batch_index += 1
        pct = int(self._batch_index / len(self._batch_urls) * 100)
        self._set_status(f"{url[:50]}…", self._progress_gradient_color(pct))
        show_batch_progress_toast(
            getattr(self, "_batch_platform_label", None) or self._BATCH_LABEL,
            self._batch_index,
            len(self._batch_urls),
        )
        self.url_edit.setText(url)
        self._start_flow(False)

    # ── 主流程 ───────────────────────────────────────────────────────────────

    def _clipboard_text(self) -> str:
        cb = QApplication.clipboard()
        return (cb.text() or "").strip() if cb else ""

    def _start_flow(self, use_clipboard=True):
        if getattr(self, "_is_placeholder", False):
            return
        text = ""
        if use_clipboard:
            raw = self._clipboard_text()
            try:
                if raw:
                    extract_url_from_text(raw)
                    text = raw
                    self.url_edit.setText(text)
                    self._log("已从剪贴板读取链接", "ok")
            except Exception:
                text = ""
        if not text:
            text = self.url_edit.text().strip()
        if not text:
            self._log("剪贴板与输入框都没有链接", "warn")
            self._set_status("没有链接", tk("warn"))
            return
        low = text.lower()
        host = self._gallery_host()
        if "nhentai.net" in low and host is not None and hasattr(host, "handoff_to_nhentai"):
            self._log("检测到 nhentai.net 链接，开始下载…", "ok")
            host.handoff_to_nhentai(text, auto_start=True)
            return
        if "hitomi.la" in low and host is not None and hasattr(host, "handoff_to_hitomi"):
            self._log("检测到 hitomi.la 链接，开始下载…", "ok")
            host.handoff_to_hitomi(text, auto_start=True)
            return
        if "pixiv.net" in low and host is not None and hasattr(host, "handoff_to_pixiv"):
            self._log("检测到 pixiv 链接，开始下载…", "ok")
            host.handoff_to_pixiv(text, auto_start=True)
            return
        if host is not None and hasattr(host, "_use_engine"):
            host._use_engine("eh")
        self._auto_dl = True
        self._parse(text)

    def _gallery_host(self):
        w = self.parent()
        while w is not None:
            if w.__class__.__name__ == "PageGallery":
                return w
            w = w.parent()
        return None

    def _parse(self, url_text: str):
        if self._parse_worker and self._parse_worker.isRunning():
            if self._dl_worker and self._dl_worker.isRunning():
                self._log("正在下载中，请先等待或取消", "warn")
                return
            if self._release_hold_if_files_gone():
                self._log("目录里的文件已经不在，开始下载", "ok")
                log.info("图集文件已删除，取消按住并开始下载")
                self._flush_stream_buffer()
                return
            self._log("正在解析中…", "warn")
            return
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("正在下载中，请先等待或取消", "warn")
            return

        self._cancel[0] = False
        self._last_download_ok = False
        self._skip_parse_err = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._log("开始解析…")
        self._clear_name_cards()
        self._show_empty_cards()
        self._info = None
        self._last_failed = []
        self._set_status("解析中…", tk("warn"))
        # 侧栏：解析一开始就出灰色整线
        self._emit_nav_progress(True, mode="busy")

        # 序列补全：只解析真实缺失页码（不扫整本）
        only_indices = None
        fill_names = getattr(self, "_fill_only_names", None)
        if fill_names:
            only_indices = sorted(_eh_normalize_only_indices(fill_names))
            if only_indices:
                self._log(
                    f"补全定点解析：{len(only_indices)} 页"
                    f"（例 {only_indices[0]:04d}"
                    f"{'…' + f'{only_indices[-1]:04d}' if len(only_indices) > 1 else ''}）",
                    "ok",
                )
                self._fill_bubble(note="解析中", current=0, total=len(only_indices))
            else:
                only_indices = None

        self._reset_stream_state()
        stream = bool(self._auto_dl) and not fill_names
        save_dir = self._save_root()

        def _disk_complete(meta, _save=save_dir):
            # 工作线程调用。覆盖/改名后的第二次解析必须真正去拿原图地址。
            if getattr(self, "_refetch_complete", False):
                return False
            if getattr(self, "_fill_only_names", None):
                return False
            if not isinstance(meta, dict):
                return False
            try:
                filecount = int(meta.get("filecount") or 0)
            except (TypeError, ValueError):
                return False
            if filecount <= 0:
                return False
            title = (meta.get("title") or "").strip() or "gallery"
            folder = gallery_folder_path(_save, title)
            stems = folder_image_stems(folder)
            for n in range(1, filecount + 1):
                if not _stem_hit(stems, f"{n:04d}"):
                    return False
            return True

        self._parse_worker = GalleryParseWorker(
            url_text,
            "",
            self._cancel,
            only_indices=only_indices,
            stream_images=stream,
            local_complete_fn=_disk_complete if stream else None,
            record_key=self._record_key if (
                not fill_names and not self._bypass_record and not is_forced_retry(self)
                and not getattr(self, "_refetch_complete", False) and _record_skip_enabled(self)
            ) else "",
            known_titles=self._confirmed_titles,
        )
        tag_batch_worker(self, self._parse_worker)
        remember_download(self, url_text)
        self._parse_worker.ok.connect(self._on_parse_ok)
        self._parse_worker.err.connect(self._on_parse_err)
        self._parse_worker.log.connect(self._log)
        self._parse_worker.finished.connect(self._on_parse_finished)
        if stream:
            self._parse_worker.meta_ready.connect(self._on_stream_meta)
            self._parse_worker.image_ready.connect(self._on_stream_image)
        self._parse_worker.start()

    def _reset_stream_state(self):
        """新的一次解析。默认先按住，等页数出来再决定要不要边解析边下。"""
        self._stream_suppress = False
        self._stream_hold = True
        self._stream_active = False
        self._stream_settled = False
        self._stream_q = None
        self._stream_expected = 0
        self._stream_title = ""
        self._stream_source = ""
        self._stream_buffer = []
        self._stream_stems = None

    def _disk_has_all_pages(self, title: str, filecount: int) -> bool:
        """作品目录里 0001..filecount 是否都还有文件。删掉之后必须返回 False。"""
        try:
            filecount = int(filecount or 0)
        except (TypeError, ValueError):
            return False
        if filecount <= 0:
            return False
        folder = gallery_folder_path(self._save_root(), (title or "").strip() or "gallery")
        stems = folder_image_stems(folder)
        for n in range(1, filecount + 1):
            if not _stem_hit(stems, f"{n:04d}"):
                return False
        return True

    def _release_hold_if_files_gone(self) -> bool:
        """解析中途用户把文件删了：不要再按住，后面的页马上可以下。"""
        if not getattr(self, "_stream_hold", False):
            return False
        title = getattr(self, "_stream_title", "") or ""
        filecount = getattr(self, "_stream_expected", 0) or 0
        if self._disk_has_all_pages(title, filecount):
            return False
        self._stream_hold = False
        self._stream_suppress = False
        return True

    @_batch_card_layout
    def _flush_stream_buffer(self) -> None:
        items = list(getattr(self, "_stream_buffer", None) or [])
        self._stream_buffer = []
        if not items:
            return
        if not getattr(self, "_stream_active", False):
            if not self._open_stream_worker():
                self._stream_hold = True
                self._stream_buffer = items
                return
        q = getattr(self, "_stream_q", None)
        if q is None:
            self._stream_buffer = items
            return
        for it in items:
            try:
                q.put_nowait(dict(it))
            except Exception:
                pass
            else:
                _gallery_push_pending_card(self, it)

    def _close_stream_feed(self):
        q = getattr(self, "_stream_q", None)
        if q is None:
            return
        try:
            q.put_nowait(None)
        except Exception:
            pass

    def _on_stream_meta(self, meta: dict):
        if not isinstance(meta, dict):
            self._stream_hold = True
            return
        if getattr(self, "_fill_only_names", None) or not getattr(self, "_auto_dl", False):
            self._stream_hold = True
            return
        if getattr(self, "_stream_suppress", False) or self._cancel[0]:
            self._stream_hold = True
            return
        if getattr(self, "_refetch_complete", False):
            # 覆盖/改名要等原图地址齐了再按选择下，避免又写回旧目录。
            self._stream_hold = True
            return
        title = (meta.get("title") or "").strip()
        self._stream_title = title
        self._stream_source = (meta.get("source_url") or "").strip()
        try:
            filecount = int(meta.get("filecount") or 0)
        except (TypeError, ValueError):
            filecount = 0
        self._stream_expected = filecount
        if filecount <= 0:
            self._stream_hold = True
            return
        folder = gallery_folder_path(self._save_root(), title or "gallery")
        stems = folder_image_stems(folder)
        self._stream_stems = stems
        have = sum(1 for n in range(1, filecount + 1) if _stem_hit(stems, f"{n:04d}"))
        if have >= filecount:
            self._stream_hold = True
            self._log(
                f"目录里已有 {have}/{filecount} 张，解析完再决定要不要覆盖",
                "info",
            )
            return
        self._stream_hold = False
        if have:
            self._log(f"目录已有 {have}/{filecount} 张，解析到的缺页会先下", "ok")
        else:
            self._log("解析到一页就开始下，不等整本解析完", "ok")

    def _on_stream_image(self, item: dict):
        if getattr(self, "_stream_suppress", False) or self._cancel[0]:
            return
        if not getattr(self, "_auto_dl", False):
            return
        if getattr(self, "_fill_only_names", None):
            return
        if not isinstance(item, dict):
            return
        if getattr(self, "_stream_hold", False):
            buf = getattr(self, "_stream_buffer", None)
            if buf is None:
                self._stream_buffer = []
                buf = self._stream_buffer
            buf.append(dict(item))
            if self._release_hold_if_files_gone():
                self._log("目录里的文件已经不在，开始下载", "ok")
                log.info("图集文件已删除，解析中途改为下载 title=%s", self._stream_title)
                self._flush_stream_buffer()
            return
        if not getattr(self, "_stream_active", False):
            if not self._open_stream_worker():
                self._stream_hold = True
                return
        q = getattr(self, "_stream_q", None)
        if q is None:
            return
        try:
            q.put_nowait(dict(item))
        except Exception:
            return
        _gallery_push_pending_card(self, item)

    @_batch_card_layout
    def _sync_stream_cards(self, images: list):
        """解析结束时补齐卡片并同步磁盘状态。"""
        stems = folder_image_stems(self._gallery_dir())
        self._stream_stems = stems
        for it in images or []:
            if isinstance(it, dict):
                _gallery_push_pending_card(self, it)

    def _open_stream_worker(self) -> bool:
        if self._dl_worker and self._dl_worker.isRunning():
            return bool(getattr(self, "_stream_active", False))
        save_dir = self._save_root()
        if not (self.save_edit.text() or "").strip():
            self.save_edit.setText(save_dir.replace("\\", "/"))
        title = self._stream_title or "gallery"
        self._stream_q = queue.Queue()
        self._dl_summary_set = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._emit_nav_progress(True, 0, mode="progress")
        self._dl_worker = GalleryDownloadWorker(
            images=[],
            save_dir=save_dir,
            title=title,
            cookie_path="",
            delay_ms=self._delay_ms(),
            skip_existing=True,
            cancel_flag=self._cancel,
            retries=3,
            refresh_url=True,
            gallery_url=self._stream_source,
            mode="download",
            feed=self._stream_q,
            expected_total=int(self._stream_expected or 0),
        )
        tag_batch_worker(self, self._dl_worker)
        self._dl_worker.progress.connect(self._on_dl_progress)
        self._dl_worker.ok.connect(self._on_dl_ok)
        self._dl_worker.err.connect(self._on_dl_err)
        self._dl_worker.log.connect(self._log)
        self._dl_worker.done_detail.connect(self._on_dl_detail)
        self._dl_worker.item_done.connect(self._on_item_done)
        self._dl_worker.finished_clean.connect(self._on_dl_finished)
        self._stream_active = True
        self._dl_worker.start()
        return True

    def _batch_toast_already(self) -> bool:
        """批处理中：把「已下载过」写到常驻气泡第一行末尾。返回是否处于批处理。"""
        # 本页批处理
        if getattr(self, "_batch_mode", False) and getattr(self, "_batch_urls", None):
            total = len(self._batch_urls or [])
            if total > 0:
                show_batch_progress_toast(
                    getattr(self, "_batch_platform_label", None)
                    or getattr(self, "_BATCH_LABEL", "") or "",
                    int(getattr(self, "_batch_index", 0) or 0),
                    total,
                    note="已下载过",
                )
                return True
        # 自动下载：图集不在 PageVideo 父链上，直接改常驻气泡状态词
        if set_batch_progress_note("已下载过"):
            return True
        return False

    def _mark_already_downloaded(self, label: str) -> None:
        """命中防重复记录：日志/气泡 + 批处理跳过，自动下载记为成功以免当失败。"""
        self._log("━" * 36, "info")
        self._log(f"📋 已下载记录：{label}", "info")
        self._log("该图集已在下载记录中，跳过重复下载", "ok")
        self._log("━" * 36, "info")
        try:
            self.lbl_hint.setText(f"📋 已下过 · {str(label)[:40]}")
            self.lbl_hint.setStyleSheet(
                "color:%s; font-weight:600; font-size:12px;" % tk("ok")
            )
        except Exception:
            pass
        # 批处理：常驻气泡第一行追加「已下载过」；非批处理仍弹独立小提示
        if not self._batch_toast_already():
            show_cursor_toast("下载", "已下载过", accent="ok")
        # 自动下载（PageVideo）看 _last_download_ok / _last_batch_note
        self._last_download_ok = True
        self._last_batch_note = "已下载过"
        self._auto_dl = False
        if self._batch_mode:
            # 批处理：重复也算本条完成，删记录行后跳下一条
            self._batch_skip += 1
            self._batch_ok += 1
            self._batch_remove_current_record_line()
            self._batch_schedule_next(1000)
        else:
            self._emit_nav_progress(False)
            # 自动下载：显式上报，引擎校验成功后删记录行
            self._report_unified_batch_result(True, note="已下载过")

    def _on_parse_finished(self):
        worker = self.sender()
        if worker is not self._parse_worker:
            return
        if not (self._dl_worker and self._dl_worker.isRunning()):
            self.btn_cancel.setEnabled(False)
            self._update_action_buttons()

        title = worker.duplicate_title
        if not title:
            return
        if self._cancel[0]:
            self._on_parse_err("已取消")
            return
        name = _safe_folder_name(title, "gallery")
        # 在主线程确认仍允许跳过，避免解析期间改开关或移除记录导致误跳过。
        if not _should_skip_by_record(self, name, note_continue=False):
            self._parse(worker.url_text)
            return
        # 接口和网页都没有标题时解析器会生成 eh_<gid>，下次仍应尝试取真实标题。
        if worker.gallery_key is not None and title != f"eh_{worker.gallery_key[0]}":
            self._confirmed_titles[worker.gallery_key] = title
            self._confirmed_titles.move_to_end(worker.gallery_key)
            if len(self._confirmed_titles) > 512:
                self._confirmed_titles.popitem(last=False)
        # 线程已退出，再发空闲通知，预下载可当场结束这条记录。
        self._mark_already_downloaded(name)

    def _work_title(self, fallback: str = "gallery") -> str:
        """当前作品目录用的标题（含「改名」后的覆盖名）。"""
        ov = getattr(self, "_folder_title_override", None)
        if ov:
            return str(ov)
        return (self._info or {}).get("title") or fallback

    def _gallery_dir(self) -> str:
        ov = (getattr(self, "_gallery_dir_override", None) or "").strip()
        if ov:
            return ov
        save_dir = (self.save_edit.text() or "").strip()
        if not save_dir:
            save_dir = os.path.expanduser("~/Downloads/Galleries")
        return gallery_folder_path(save_dir, self._work_title("gallery"))

    def _clear_fill_state(self):
        self._fill_only_names = None
        self._fill_report_path = ""
        self._gallery_dir_override = ""
        self._bypass_record = False
        self._fill_pending_url = ""
        self._fill_planned_n = 0
        self._fill_gallery_folder_snap = ""
        self._fill_actual_folder = ""
        self._fill_current_i = 0
        self._fill_ok_n = 0
        self._fill_err_n = 0
        self._fill_skip_n = 0

    def _fill_record_name(self) -> str:
        """气泡上行名：补全目标文件夹名（补全会话必有目录）。"""
        folder = (
            (getattr(self, "_fill_gallery_folder_snap", None) or "").strip()
            or (getattr(self, "_gallery_dir_override", None) or "").strip()
        )
        return os.path.basename(folder.rstrip("\\/"))

    def _fill_bubble(self, note: str = "", *, current=None, total=None):
        """序列补全：批处理同款常驻气泡（跟随鼠标两行）。"""
        if not getattr(self, "_fill_active_once", False) and getattr(
            self, "_fill_only_names", None
        ) is None:
            return
        try:
            y = int(total if total is not None else (getattr(self, "_fill_planned_n", 0) or 0))
        except (TypeError, ValueError):
            y = 0
        if y <= 0:
            return
        try:
            x = int(
                current
                if current is not None
                else (getattr(self, "_fill_current_i", 0) or 0)
            )
        except (TypeError, ValueError):
            x = 0
        x = max(0, min(x, y))
        show_batch_progress_toast(
            "",
            x,
            y,
            note=note or "",
            ok=int(getattr(self, "_fill_ok_n", 0) or 0),
            err=int(getattr(self, "_fill_err_n", 0) or 0),
            skip=int(getattr(self, "_fill_skip_n", 0) or 0),
            record_name=self._fill_record_name(),
        )

    def _finish_sequence_fill(self, *, ok: bool, summary: str, detail: str = ""):
        """序列补全收口：结果提示 + 切回「速存图文」+ 刷新序列检查。

        内部会快照目录/计划数，再同步清单（已齐删除 / 未齐重写）并清理补全状态。
        """
        if getattr(self, "_fill_finishing", False):
            return
        # 仅补全会话可进（handoff 时置 _fill_active_once）
        if not getattr(self, "_fill_active_once", False) and getattr(
            self, "_fill_only_names", None
        ) is None:
            return
        self._fill_finishing = True
        # 气泡先写最终状态，再关掉（与批处理收口一致）
        try:
            note = "成功" if ok else "失败"
            if "未齐" in (summary or "") or "仍缺" in (summary or ""):
                note = "未齐"
            self._fill_bubble(note=note, current=getattr(self, "_fill_planned_n", 0) or 0)
        except Exception:
            pass
        try:
            stop_batch_progress_toast()
        except Exception:
            pass
        self._fill_active_once = False
        try:
            folder = (
                (getattr(self, "_gallery_dir_override", None) or "").strip()
                or (getattr(self, "_fill_gallery_folder_snap", None) or "").strip()
            )
            planned = int(getattr(self, "_fill_planned_n", 0) or 0)
            names = getattr(self, "_fill_only_names", None) or set()
            if not planned:
                planned = len(names)

            still_n = 0
            if names and folder:
                for miss in names:
                    stem = os.path.splitext(str(miss).strip())[0]
                    if not image_file_exists(folder, stem) and not image_file_exists(
                        folder, str(miss).strip()
                    ):
                        still_n += 1
            elif names and not folder:
                still_n = len(names)

            try:
                self._maybe_delete_fill_report()
            except Exception:
                pass
            # 以盘面为准：计划项都在盘上即成功（避免解析/统计口径不一致误报失败）
            if names and folder and still_n == 0:
                ok = True
            self._clear_fill_state()

            head = (summary or "").strip() or ("补全成功" if ok else "补全失败")
            if still_n > 0:
                ok = False
                if "仍缺" not in head:
                    head = f"补全未齐 · 仍缺 {still_n}" + (
                        f"/{planned}" if planned else ""
                    )
            elif ok:
                if planned and "成功" not in head and "完成" not in head:
                    head = f"补全成功 · {planned} 项"
                elif "失败" in head:
                    head = f"补全成功 · {planned} 项" if planned else "补全成功"

            lines = [head]
            if folder:
                lines.append(f"目录：{folder}")
            if (detail or "").strip():
                lines.append(detail.strip())
            if still_n > 0:
                lines.append("可再次勾选「补全」并指定文件夹重试")
            body = "\n".join(lines)

            # 切回速存图文 + 刷新序列区（进度气泡已关，结果用弹窗）
            mw = None
            try:
                w = self
                while w is not None:
                    if hasattr(w, "_switch") and (
                        getattr(w, "page_text_editor", None) is not None
                        or getattr(w, "page_fast", None) is not None
                    ):
                        mw = w
                        break
                    try:
                        w = w.parent()
                    except Exception:
                        break
            except Exception:
                mw = None
            if mw is not None:
                try:
                    if hasattr(mw, "_ensure_page"):
                        try:
                            mw._ensure_page("text_edit")
                        except Exception:
                            pass
                    pf = getattr(mw, "page_text_editor", None) or getattr(mw, "page_fast", None)
                    btn = getattr(mw, "btn_text_edit", None) or getattr(mw, "btn_fast", None)
                    if pf is not None and btn is not None and hasattr(mw, "stack"):
                        if hasattr(mw, "_auto_switch"):
                            mw._auto_switch(mw.stack.indexOf(pf), btn)
                        else:
                            mw._switch(mw.stack.indexOf(pf), btn)
                    if pf is not None and hasattr(pf, "on_sequence_fill_done"):
                        pf.on_sequence_fill_done(
                            ok=bool(ok),
                            summary=head,
                            folder=folder,
                            detail=detail or "",
                            still_n=still_n,
                            planned_n=planned,
                        )
                except Exception:
                    pass

            try:
                self._show_fill_result_dialog(ok=bool(ok), body=body)
            except Exception:
                pass
        finally:
            self._fill_finishing = False
            try:
                stop_batch_progress_toast()
            except Exception:
                pass

    def _show_fill_result_dialog(self, *, ok: bool, body: str):
        """序列补全结果弹窗：3 秒倒计时自动关闭。"""
        from PyQt5.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox

        parent = self.window() or self
        dlg = QDialog(parent)
        dlg.setWindowTitle("序列补全")
        dlg.setModal(True)
        dlg.setMinimumWidth(420)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)

        head = QLabel("补全成功" if ok else "补全未完成")
        head.setStyleSheet(
            "font-size:15px; font-weight:700; background:transparent; color:%s;"
            % ("#22c55e" if ok else "#ef4444")
        )
        lay.addWidget(head)

        msg = QLabel((body or "").replace("\n", "<br>"))
        msg.setWordWrap(True)
        msg.setTextFormat(Qt.RichText)
        msg.setStyleSheet("background:transparent; font-size:13px;")
        lay.addWidget(msg)

        countdown_sec = 3
        lbl_cd = QLabel(f"{countdown_sec} 秒后自动关闭…")
        lbl_cd.setStyleSheet("background:transparent; color:#94a3b8; font-size:12px;")
        lay.addWidget(lbl_cd)

        btn_box = QDialogButtonBox()
        btn_ok = btn_box.addButton("知道了", QDialogButtonBox.AcceptRole)
        btn_ok.setDefault(True)
        lay.addWidget(btn_box)

        state = {"left": countdown_sec, "done": False}

        def _tick():
            if state["done"]:
                return
            state["left"] -= 1
            if state["left"] <= 0:
                state["done"] = True
                timer.stop()
                dlg.accept()
                return
            lbl_cd.setText(f"{state['left']} 秒后自动关闭…")
            btn_ok.setText(f"知道了（{state['left']}）")

        timer = QTimer(dlg)
        timer.setInterval(1000)
        timer.timeout.connect(_tick)
        btn_ok.setText(f"知道了（{countdown_sec}）")

        def _accept():
            state["done"] = True
            timer.stop()
            dlg.accept()

        btn_box.accepted.connect(_accept)
        timer.start()
        dlg.exec_()
        timer.stop()

    def handoff_fill_missing(
        self,
        source_url: str,
        gallery_folder: str,
        missing_names,
        *,
        report_path: str = "",
    ) -> bool:
        """序列文件检查「补全」入口（仅本页 e-hentai.org）。

        流程（独立于剪贴板自动下载）：
          1) 规范化图库 URL（必须是 e-hentai.org/g/… 页，不是 hath 直链）
          2) 写入 url 框、锁定目标目录、绕过「已下载记录」
          3) 下一拍再解析（等切页/UI 就绪），解析成功后只下序列缺失项
        """
        # 规范化：杜绝「有 e-hentai 字样但无 http」或整段清单正文直接进解析
        url = extract_eh_gallery_url(source_url or "")
        if not url:
            try:
                url = extract_url_from_text(source_url or "")
            except Exception:
                url = ""
        if not url or (
            "e-hentai.org" not in url.lower() and "exhentai.org" not in url.lower()
        ):
            self._log(
                "补全失败：未识别到 e-hentai 图库链接"
                f"（原文前 120 字：{(source_url or '')[:120]!r}）",
                "err",
            )
            return False
        # 再挡一层：误把 hath 直链当图库
        if "hath.network" in url.lower() or "/h/" in url.lower() and "/g/" not in url.lower():
            self._log("补全失败：需要图库页链接（…/g/ID/token/），不是图片直链", "err")
            return False

        folder = os.path.abspath((gallery_folder or "").strip())
        if not folder or not os.path.isdir(folder):
            self._log(f"补全失败：目录无效 {folder}", "err")
            return False
        names = {str(x).strip() for x in (missing_names or []) if str(x).strip()}
        if not names:
            self._log("补全：序列检查无缺失项，已跳过", "ok")
            return False
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("补全失败：正在解析中", "warn")
            return False
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("补全失败：正在下载中", "warn")
            return False

        self._fill_only_names = names
        self._fill_planned_n = len(names)
        self._fill_gallery_folder_snap = folder
        self._fill_report_path = (report_path or "").strip() or os.path.join(
            folder, MISSING_REPORT_NAME
        )
        self._gallery_dir_override = folder
        self._bypass_record = True
        self._fill_active_once = True
        self._fill_current_i = 0
        self._fill_ok_n = 0
        self._fill_err_n = 0
        self._fill_skip_n = 0
        parent = os.path.dirname(folder)
        leaf = os.path.basename(folder.rstrip("\\/")) or "gallery"
        if parent:
            try:
                self.save_edit.setText(parent.replace("\\", "/"))
            except Exception:
                pass
        self._folder_title_override = leaf
        try:
            self.url_edit.setText(url)
        except Exception:
            pass
        self._auto_dl = True
        self._fill_pending_url = url
        # 批处理同款常驻气泡
        self._fill_bubble(note="准备中", current=0)
        self._log("━" * 36, "info")
        self._log(
            f"序列补全(e-hentai) · 待补 {len(names)} 项",
            "ok",
        )
        self._log(f"目标目录：{folder}", "info")
        self._log(f"图库链接：{url}", "ok")
        self._log("下一步：解析图库 → 只下载序列缺失序号", "info")
        self._log("━" * 36, "info")
        # 切页后再解析，避免和当前界面抢同一拍
        QTimer.singleShot(0, self._run_fill_parse)
        return True

    def _run_fill_parse(self):
        """补全专用解析：只用 handoff 里锁定的图库 URL，不读剪贴板。"""
        url = (getattr(self, "_fill_pending_url", None) or "").strip()
        if not url:
            url = extract_eh_gallery_url(self.url_edit.text() if hasattr(self, "url_edit") else "")
        if not url:
            self._log("补全解析中止：图库链接为空", "err")
            self._emit_nav_progress(False)
            self._finish_sequence_fill(
                ok=False,
                summary="补全失败 · 图库链接为空",
                detail="解析前丢失链接，请重新指定文件夹。",
            )
            return
        if not getattr(self, "_fill_only_names", None):
            self._log("补全解析中止：无缺失列表", "warn")
            self._emit_nav_progress(False)
            self._finish_sequence_fill(
                ok=False,
                summary="补全失败 · 无缺失列表",
            )
            return
        self._auto_dl = True
        self._fill_bubble(note="解析中", current=0)
        self._parse(url)

    def _apply_fill_card_selection(self) -> int:
        """只亮起「序列检查」报告的真实缺失名（与清单内缺失列表无关）。"""
        names = getattr(self, "_fill_only_names", None)
        if not names:
            return 0
        folder = self._gallery_dir()
        sel_n = 0
        matched = set()
        for card in getattr(self, "_name_cards", []) or []:
            cname = getattr(card, "_name", "") or ""
            if fill_name_matches(cname, names) and not image_file_exists(folder, cname):
                card.set_downloaded(False)
                card.set_selected(True)
                sel_n += 1
                matched.add(cname)
            else:
                # 非补全目标：已在盘则灰，否则也不选（避免误下清单外项）
                if image_file_exists(folder, cname):
                    card.set_downloaded(True, keep_selected=False)
                else:
                    card.set_downloaded(False)
                    card.set_selected(False)
        # 序列有号、解析却无对应卡
        unmatched = []
        for miss in names:
            hit = any(fill_name_matches(c, {miss}) for c in matched)
            if not hit:
                # 也可能 matched 用的是 card name，再扫全部卡
                any_card = any(
                    fill_name_matches(getattr(c, "_name", ""), {miss})
                    for c in (self._name_cards or [])
                )
                if not any_card:
                    unmatched.append(miss)
        if unmatched:
            preview = "、".join(unmatched[:8])
            more = f" 等{len(unmatched)}个" if len(unmatched) > 8 else ""
            self._log(
                f"补全：解析结果中无对应图源卡（序列名）：{preview}{more}",
                "warn",
            )
        self._update_action_buttons()
        return sel_n

    def _maybe_delete_fill_report(self):
        """补全收口：按盘面同步 _缺失文件清单.txt。

        · 计划项都已落盘 → 删除清单
        · 仍有缺失 / 本次失败 → 按仍缺名单重写清单（保留作品/链接/应下）
        """
        report = (getattr(self, "_fill_report_path", None) or "").strip()
        names = getattr(self, "_fill_only_names", None)
        folder = (
            (getattr(self, "_fill_actual_folder", None) or "").strip()
            or (getattr(self, "_gallery_dir_override", None) or "").strip()
            or (getattr(self, "_fill_gallery_folder_snap", None) or "").strip()
            or self._gallery_dir()
        )
        if not report and not names:
            return
        rp = report or (
            os.path.join(folder, MISSING_REPORT_NAME) if folder else ""
        )
        info = getattr(self, "_info", None) or {}
        meta = parse_missing_report(rp) if rp and os.path.isfile(rp) else {}
        expected = int(meta.get("expected_count") or 0) or len(
            info.get("images") or []
        )
        try:
            still_rows = collect_fill_still_rows(
                folder,
                names,
                report_path=rp,
                info=info,
                last_failed=getattr(self, "_last_failed", None),
                expected_count=expected,
            )
        except Exception as e:
            self._log(f"统计仍缺项失败：{e}", "warn")
            still_rows = []
        title = meta.get("title") or info.get("title") or ""
        source = meta.get("source_url") or info.get("source_url") or ""
        existed = bool(rp and os.path.isfile(rp))
        ok_n = int(getattr(self, "_fill_ok_n", 0) or 0) + int(
            getattr(self, "_fill_skip_n", 0) or 0
        )
        fail_n = int(getattr(self, "_fill_err_n", 0) or 0) or len(
            getattr(self, "_last_failed", None) or []
        )
        # 下载报了失败但盘面误判已齐：仍按失败项写回，避免把清单删光
        if not still_rows and fail_n > 0:
            for it in getattr(self, "_last_failed", None) or []:
                nm = str((it or {}).get("name") or "").strip()
                url = str((it or {}).get("url") or "").strip()
                if nm:
                    still_rows.append((nm, url))
        try:
            dest = sync_missing_report(
                folder,
                still_rows,
                report_path=rp,
                title=title,
                source_url=source,
                expected_count=expected,
                ok_n=ok_n,
                fail_n=fail_n,
            )
        except Exception as e:
            self._log(f"同步缺失清单失败：{e}", "warn")
            return
        if not still_rows:
            if existed:
                self._log(f"已删除 {os.path.basename(rp or MISSING_REPORT_NAME)}", "ok")
            return
        self._log(
            f"补全未齐，已更新清单（仍缺 {len(still_rows)} 项）",
            "warn",
        )
        if dest:
            self._log(f"📄 缺失清单已更新：{os.path.basename(dest)}", "warn")

    def _save_root(self) -> str:
        save_dir = (self.save_edit.text() or "").strip()
        if not save_dir:
            save_dir = os.path.expanduser("~/Downloads/Galleries")
        return save_dir

    def _resolve_same_name(
        self,
        images: list,
        *,
        dialog_title: str = "图集下载 · 发现同名文件",
        fallback_leaf: str = "gallery",
    ):
        """同名处理（两种情况）：

        1) 有同名但未下全 → 不弹窗，继续下载缺失项（skip_existing=True）
        2) 有同名且内容卡已全部在盘 → 弹窗：中止 / 改名 / 覆盖

        返回:
          None  — 中止（调用方应停止）
          dict  — {title, skip_existing}
                  skip_existing=None：无同名、沿用调用方
                  True：跳过已有（续下或改名新目录）
                  False：覆盖
        """
        images = list(images or [])
        save_dir = self._save_root()
        title = self._work_title(fallback_leaf)
        folder = gallery_folder_path(save_dir, title)

        total = len(images)
        if total <= 0:
            return {"title": title, "skip_existing": None}

        # 按「内容卡」统计磁盘上已有几张
        done_n = 0
        stems = folder_image_stems(folder)
        for it in images:
            name = str(it.get("name") or f"{int(it.get('index') or 0):04d}")
            if _stem_hit(stems, name):
                done_n += 1

        if done_n <= 0:
            # 目录里没有同名序号：正常下
            return {"title": title, "skip_existing": None}

        if done_n < total:
            # 情况1：有同名但没下全 → 静默续下
            self._log(
                f"目录已有 {done_n}/{total} 张，未下全 — 继续下载缺失项（不弹窗）",
                "ok",
            )
            return {"title": title, "skip_existing": True}

        # 情况2：内容卡已全部在盘 → 才弹窗
        try:
            from utils.download_confirm import (
                confirm_overwrite_or_abort,
                existing_files,
                next_numbered_dir_title,
                ACTION_ABORT,
                ACTION_OVERWRITE,
                ACTION_RENAME,
            )
        except Exception as e:
            self._log(f"同名确认模块加载失败：{e}", "warn")
            return {"title": title, "skip_existing": None}

        conflicts = existing_files(
            self._collect_gallery_conflicts(images, save_dir, title_override=title)
        )
        if not conflicts:
            # 理论不应发生（done_n==total）
            return {"title": title, "skip_existing": None}

        self._log(
            f"目录已齐 {done_n}/{total} 张（同名序号，内容未必相同）— 请选择处理方式",
            "warn",
        )
        action = confirm_overwrite_or_abort(
            self,
            conflicts,
            title=dialog_title,
            rename_hint="作品目录名后加序号（另建文件夹，不混入旧图）",
        )
        if action is ACTION_ABORT:
            self._log("已中止（目录已下全，用户选择中止）", "warn")
            self._set_status("已中止", tk("warn"))
            return None
        if action is ACTION_RENAME:
            old_leaf = _safe_folder_name(title, fallback_leaf)
            new_leaf = next_numbered_dir_title(save_dir, old_leaf)
            self._folder_title_override = new_leaf
            self._log(
                f"目录已下全：改用新目录「{new_leaf}」（原「{old_leaf}」保留）",
                "ok",
            )
            return {"title": new_leaf, "skip_existing": True}
        self._log("目录已下全：将覆盖已有同名文件", "warn")
        return {"title": title, "skip_existing": False}

    @_batch_card_layout
    def _mark_all_cards_for_redownload(self):
        """覆盖模式：全部亮起，当作未下载。"""
        for card in getattr(self, "_name_cards", []) or []:
            try:
                card.set_downloaded(False)
                card.show()
            except Exception:
                pass
        self._update_action_buttons()

    def _open_save_dir(self):
        """打开图集保存目录（有解析结果则进作品子目录，否则进根保存路径）。"""
        path = ""
        try:
            if getattr(self, "_info", None):
                path = (self._gallery_dir() or "").strip()
        except Exception:
            path = ""
        if not path:
            try:
                path = (self.save_edit.text() or "").strip()
            except Exception:
                path = ""
        if not path:
            path = os.path.expanduser("~/Downloads/Galleries")
        try:
            if not os.path.isdir(path):
                # 作品子目录尚未创建时退回保存根
                root = (self.save_edit.text() or "").strip() or os.path.expanduser("~/Downloads")
                if os.path.isdir(root):
                    path = root
                else:
                    os.makedirs(path, exist_ok=True)
        except Exception:
            pass
        try:
            if os.path.isdir(path):
                os.startfile(path)
            else:
                self._log(f"目录不存在：{path}", "warn")
        except Exception as e:
            try:
                self._log(f"打开目录失败：{e}", "err")
            except Exception:
                pass

    def _refresh_record_count(self, added_names=None):
        _gallery_apply_record_hint(self, added_names)

    def _on_view_file(self):
        _open_gallery_records_dialog(self)

    def _on_update_list(self):
        start = (self.save_edit.text() or "").strip()
        if not start:
            start = os.path.expanduser("~/Downloads/Galleries")
        folder = QFileDialog.getExistingDirectory(self, "选择要扫描的文件夹", start)
        if not folder:
            return
        added = scan_dir_records("gallery_eh", folder)
        names = sorted(added) if added else []
        if names:
            self._log(f"已下载：新增 {len(names)} 条记录", "ok")
        else:
            self._log("已下载：未发现新记录", "ok")
        self._refresh_record_count(names)

    def _missing_list(self) -> list:
        if not self._info:
            return []
        return list_missing_images(self._info.get("images") or [], self._gallery_dir())

    def _selected_images(self) -> list:
        """当前亮起（选中）的内容卡对应条目。"""
        out = []
        for card in getattr(self, "_name_cards", []) or []:
            if not card.is_selected():
                continue
            it = dict(card.item or {})
            it["name"] = card._name
            out.append(it)
        return out

    def _update_action_buttons(self):
        has = bool(self._info and self._info.get("images"))
        busy = bool(
            (self._dl_worker and self._dl_worker.isRunning())
            or (self._parse_worker and self._parse_worker.isRunning())
        )
        n_sel = len(self._selected_images()) if has else 0
        self.btn_sel_dl.setEnabled(has and not busy and n_sel > 0)

    def _mark_disk_complete_success(self, n: int) -> None:
        """目录里序号已经齐：不算失败，也不再逐页打开阅读页。"""
        self._auto_dl = False
        self._last_download_ok = True
        self._last_batch_note = "目录已齐"
        self._set_status(f"目录已齐 · {n} 张", tk("ok"))
        self._log(f"目录已齐 {n} 张，未重复下载", "ok")
        log.info("图集目录已齐，跳过阅读页 n=%s", n)
        try:
            show_cursor_toast("下载", "目录已齐", accent="ok")
        except Exception:
            pass
        self._emit_nav_progress(False)
        if self._batch_mode:
            self._batch_skip += 1
            self._batch_ok += 1
            self._batch_remove_current_record_line()
            self._batch_schedule_next(1000)
            return
        self._report_unified_batch_result(True, note="目录已齐")

    def _finish_local_complete(self, info: dict) -> None:
        """解析发现目录已齐。后台预下载直接成功；人在这一页时仍可选择覆盖或改名。"""
        imgs = list(info.get("images") or [])
        n = len(imgs) or int(info.get("filecount") or 0)
        self._log(f"目录已有 {n} 张，跳过逐页解析", "ok")
        visible = False
        try:
            visible = bool(self.isVisible())
        except Exception:
            visible = False
        title = (info.get("title") or "").strip()
        if not visible:
            if self._disk_has_all_pages(title, n):
                self._mark_disk_complete_success(n)
                return
            self._log("目录里的文件已经不在，改为下载", "ok")
            log.info("图集目录已空，改为下载 title=%s", title)
            self._parse_when_idle(False)
            return
        resolved = self._resolve_same_name(
            imgs,
            dialog_title="图集下载 · 发现同名文件",
            fallback_leaf="gallery",
        )
        if resolved is None or resolved.get("skip_existing") is None:
            # 中止，或盘面其实没齐到需要弹窗：已齐按成功收口，没齐则再去拿原图。
            if resolved is None:
                self._mark_disk_complete_success(n)
                return
        else:
            self._conflict_decision = dict(resolved)
            self._log("按选择重新解析原图地址…", "info")
            self._emit_nav_progress(True, mode="busy")
            self._parse_when_idle()
            return
        self._conflict_decision = None
        self._log("目录未齐，改为正常解析", "info")
        self._emit_nav_progress(True, mode="busy")
        self._parse_when_idle(False)

    def _parse_when_idle(self, refetch: bool = True) -> None:
        """等上一轮解析线程退出后再解析。弹窗的事件循环可能还没让线程结束。"""
        worker = getattr(self, "_parse_worker", None)
        try:
            running = bool(worker is not None and worker.isRunning())
        except Exception:
            running = False
        if running:
            QTimer.singleShot(50, lambda r=refetch: self._parse_when_idle(r))
            return
        self._refetch_complete = bool(refetch)
        self._auto_dl = True
        url = ""
        try:
            url = (self.url_edit.text() or "").strip()
        except Exception:
            url = ""
        if url:
            self._parse(url)

    def _on_parse_ok(self, info: dict):
        self._info = info
        self._last_failed = []
        # 序列补全保留目录覆盖；普通流程清掉改名覆盖。
        # 覆盖/改名触发的第二次解析要留着新目录名。
        if (
            not getattr(self, "_fill_only_names", None)
            and not getattr(self, "_refetch_complete", False)
        ):
            self._folder_title_override = None

        if getattr(self, "_refetch_complete", False):
            self._refetch_complete = False
            imgs = info.get("images") or []
            self._fill_name_cards(imgs)
            self._update_action_buttons()
            decision = getattr(self, "_conflict_decision", None) or {}
            if decision.get("skip_existing") is False:
                self._mark_all_cards_for_redownload()
            self._auto_dl = False
            self._log("自动开始下载亮起的图源…", "ok")
            QTimer.singleShot(0, self._download_selected)
            return

        # 标题早查未命中时再确认一次，兼容解析期间新增记录或打开防重。
        folder_title = _safe_folder_name(self._work_title("gallery"), "gallery")
        if _should_skip_by_record(self, folder_title):
            if getattr(self, "_stream_active", False):
                self._cancel[0] = True
                self._close_stream_feed()
                self._stream_active = False
            self._mark_already_downloaded(folder_title)
            return

        if info.get("local_complete") and not getattr(self, "_fill_only_names", None):
            self._finish_local_complete(info)
            return

        if getattr(self, "_stream_active", False) and not getattr(self, "_fill_only_names", None):
            self._sync_stream_cards(info.get("images") or [])
            self._update_action_buttons()
            self._auto_dl = False
            self._close_stream_feed()
            self._log("解析完成，缺页继续下", "ok")
            return

        imgs = info.get("images") or []
        title = info.get("title") or ""
        site = info.get("site") or ""
        self._fill_name_cards(imgs)
        self._update_action_buttons()
        self._set_status(f"√ {site} · {title[:40]}{'…' if len(title) > 40 else ''} · 共 {len(imgs)} 张", tk("ok"))

        # 序列补全：只选序列扫描缺失项，跳过同名弹窗与整本记录逻辑
        if getattr(self, "_fill_only_names", None):
            sel_n = self._apply_fill_card_selection()
            self._conflict_decision = {
                "title": self._work_title("gallery"),
                "skip_existing": True,
            }
            self._log(f"序列补全：将下载 {sel_n} 张真实缺失", "ok")
            if self._auto_dl:
                self._auto_dl = False
                if sel_n <= 0:
                    self._log("序列补全：无可下载项（可能已齐或未匹配到图源）", "warn")
                    self._last_download_ok = True
                    self._emit_nav_progress(False)
                    self._fill_bubble(note="已齐", current=self._fill_planned_n)
                    # 视为「无需再下 / 已齐」收口并切回速存
                    QTimer.singleShot(
                        0,
                        lambda: self._finish_sequence_fill(
                            ok=True,
                            summary="补全完成 · 无需下载",
                            detail="目标缺失在解析后已不存在（可能已齐或未匹配到图源卡）。",
                        ),
                    )
                    return
                self._fill_bubble(note="下载中", current=0, total=sel_n)
                # 下载阶段 total 以实际选中数为准
                self._fill_planned_n = sel_n
                QTimer.singleShot(0, self._download_selected)
            else:
                self._emit_nav_progress(False)
            return

        # 解析后：未下全静默续下；已下全才弹窗
        self._conflict_decision = None
        resolved = self._resolve_same_name(
            imgs,
            dialog_title="图集下载 · 发现同名文件",
            fallback_leaf="gallery",
        )
        if resolved is None:
            # 中止：取消自动下，保留当前磁盘显示；失败标记给自动下载引擎
            self._auto_dl = False
            self._last_download_ok = False
            self._last_batch_note = "失败"
            self._emit_nav_progress(False)
            if not self._batch_mode:
                self._report_unified_batch_result(False, note="失败")
            return
        if resolved.get("skip_existing") is not None:
            # 用户已决策，下载阶段勿再弹
            self._conflict_decision = dict(resolved)
        if resolved.get("skip_existing") is True and getattr(
            self, "_folder_title_override", None
        ):
            self._fill_name_cards(imgs)
            self._update_action_buttons()
        elif resolved.get("skip_existing") is False:
            self._mark_all_cards_for_redownload()

        if self._auto_dl:
            self._auto_dl = False
            self._log("自动开始下载亮起的图源…", "ok")
            # 灰线保持到下载开始，由 _download_selected 切彩色
            QTimer.singleShot(0, self._download_selected)
        else:
            self._emit_nav_progress(False)

    def _on_parse_err(self, msg: str):
        if getattr(self, "_skip_parse_err", False):
            self._skip_parse_err = False
            return
        self._auto_dl = False
        self._last_download_ok = False
        self._last_batch_note = "失败"
        self._last_failed = []
        self.btn_sel_dl.setEnabled(False)
        if not self._cancel[0]:
            report_download_failure(self)
        self._set_status("解析失败 ✗", tk("err"))
        self._log("━" * 36, "err")
        for line in (msg or "").split("\n"):
            if line.strip():
                self._log(f"  {line.strip()}", "err")
        streaming = bool(getattr(self, "_stream_active", False))
        if streaming:
            self._cancel[0] = True
            self._close_stream_feed()
            self._log("解析中断，已下的页会留下，下载停在当前张", "warn")
            self._log("━" * 36, "err")
            return
        note_parse_failed(self)
        self._emit_nav_progress(False)
        if getattr(self, "_fill_only_names", None) is not None or getattr(
            self, "_fill_active_once", False
        ):
            brief = (msg or "").strip().split("\n")[0][:120]
            QTimer.singleShot(
                0,
                lambda b=brief: self._finish_sequence_fill(
                    ok=False,
                    summary="补全失败 · 解析失败",
                    detail=b,
                ),
            )
        if not self._batch_mode:
            self._report_unified_batch_result(False, note="失败")
        self._log("━" * 36, "err")

    @_batch_card_layout
    def _toggle_hide_done(self):
        hide = self.chk_hide_done.isChecked()
        for c in (self._name_cards or []):
            c.setVisible(not (hide and c._downloaded))
        self._relayout_name_cards()

    def _sync_card_selection_ui(self):
        """灰卡点选后刷新「已下/选中」统计与「选中下载」可用性。"""
        cards = getattr(self, "_name_cards", None) or []
        if not cards:
            self._set_status("")
            self._update_action_buttons()
            return
        done_n = sum(1 for c in cards if getattr(c, "_downloaded", False))
        sel_n = sum(1 for c in cards if c.is_selected())
        self._set_status(
            f"已下 {done_n}/{len(cards)} · 选中 {sel_n}",
            self._done_ratio_color(done_n, len(cards)),
        )
        self._update_action_buttons()

    def _download_selected(self):
        """下载当前亮起的内容卡；已下载被点亮的会强制重下。"""
        if not self._info or not (self._info.get("images") or []):
            self._log("请先成功解析图集", "warn")
            self._last_download_ok = False
            self._emit_nav_progress(False)
            return
        jobs = self._selected_images()
        if not jobs:
            # 补全模式：无选中 → 直接按盘面收口，勿再弹同名窗
            if getattr(self, "_fill_only_names", None) is not None:
                self._log("补全：无待下卡片，按盘面结算", "warn")
                self._emit_nav_progress(False)
                QTimer.singleShot(
                    0,
                    lambda: self._finish_sequence_fill(
                        ok=True,
                        summary="补全完成 · 无需下载",
                        detail="没有亮起的图源卡（可能已齐）。",
                    ),
                )
                return
            # 全灰：可能是同名误判为已下 → 再弹一次同名确认
            all_imgs = list((self._info or {}).get("images") or [])
            resolved = self._resolve_same_name(
                all_imgs,
                dialog_title="图集下载 · 发现同名文件",
                fallback_leaf="gallery",
            )
            if resolved is None:
                self._last_download_ok = False
                self._emit_nav_progress(False)
                return
            if resolved.get("skip_existing") is None:
                # None 表示磁盘上没有这些序号。文件已删除时卡片仍可能全灰，必须重下。
                self._log("磁盘上没有这些图片，重新下载", "ok")
                log.info("图集磁盘无文件，取消「已下载」跳过并重新下载")
                self._mark_all_cards_for_redownload()
                jobs = self._selected_images() or all_imgs
                if not jobs:
                    report_download_failure(self)
                    self._log("没有可下载的项目", "warn")
                    self._last_download_ok = False
                    self._emit_nav_progress(False)
                    if not self._batch_mode:
                        self._report_unified_batch_result(False, note="失败")
                    return
                self._start_download(
                    images=jobs,
                    skip_existing=True,
                    mode="download",
                    retries=3,
                )
                return
            if resolved.get("skip_existing") is True:
                self._fill_name_cards(all_imgs)
            else:
                self._mark_all_cards_for_redownload()
            jobs = self._selected_images() or all_imgs
            if not jobs:
                report_download_failure(self)
                self._log("没有可下载的项目", "warn")
                self._last_download_ok = False
                self._emit_nav_progress(False)
                if getattr(self, "_fill_only_names", None) is not None:
                    QTimer.singleShot(
                        0,
                        lambda: self._finish_sequence_fill(
                            ok=False,
                            summary="补全失败 · 没有可下载项",
                        ),
                    )
                elif not self._batch_mode:
                    self._report_unified_batch_result(False, note="失败")
                return
            self._log(f"选中下载：{len(jobs)} 张（同名处理后）", "info")
            self._start_download(
                images=jobs,
                skip_existing=bool(resolved.get("skip_existing")),
                mode="download",
                retries=3,
            )
            return
        # 点亮的灰卡=要重下 → 整批不跳过并覆盖同名；纯新下则磁盘已有可跳过
        any_redown = any(
            getattr(c, "_downloaded", False) and c.is_selected()
            for c in (self._name_cards or [])
        )
        names = ", ".join((it.get("name") or "?") for it in jobs[:16])
        more = f" …共 {len(jobs)} 张" if len(jobs) > 16 else ""
        self._log(f"选中下载：{len(jobs)} 张（{names}{more}）", "info")
        self._start_download(
            images=jobs,
            skip_existing=not any_redown,
            mode="download",
            retries=3,
        )

    def _collect_gallery_conflicts(
        self, images: list, save_dir: str, *, title_override: str = None
    ) -> list:
        """即将下载的图序号，在图集目录里已有文件的路径列表。"""
        title = title_override or self._work_title("gallery")
        folder = gallery_folder_path(save_dir, title)
        if not os.path.isdir(folder):
            return []
        paths = []
        for it in images or []:
            name = str(it.get("name") or f"{int(it.get('index') or 0):04d}")
            for e in ("webp", "jpg", "jpeg", "png", "gif", "avif", "bmp"):
                p = os.path.join(folder, f"{name}.{e}")
                try:
                    if os.path.isfile(p) and os.path.getsize(p) > 256:
                        paths.append(p)
                except Exception:
                    log.debug("检查已存在文件失败 path=%s", p, exc_info=True)
        return paths

    def _start_download(
        self,
        images: list,
        *,
        skip_existing: bool = True,
        mode: str = "download",
        retries: int = 3,
    ):
        if self._dl_worker and self._dl_worker.isRunning():
            return
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("解析尚未结束", "warn")
            return
        if not images:
            report_download_failure(self)
            self._log("没有可下载的项目", "warn")
            return

        save_dir = self._save_root()
        if not (self.save_edit.text() or "").strip():
            self.save_edit.setText(save_dir.replace("\\", "/"))

        title = self._work_title("gallery")
        pending = getattr(self, "_conflict_decision", None)
        self._conflict_decision = None
        if isinstance(pending, dict) and pending.get("skip_existing") is not None:
            # 解析阶段已弹过窗
            title = pending.get("title") or title
            skip_existing = bool(pending.get("skip_existing"))
        else:
            check_imgs = list(images or [])
            for it in (self._info or {}).get("images") or []:
                if it not in check_imgs:
                    check_imgs.append(it)
            resolved = self._resolve_same_name(
                check_imgs,
                dialog_title="图集下载 · 发现同名文件",
                fallback_leaf="gallery",
            )
            if resolved is None:
                self._last_download_ok = False
                self._emit_nav_progress(False)
                return
            title = resolved.get("title") or title
            if resolved.get("skip_existing") is not None:
                skip_existing = bool(resolved["skip_existing"])
            if resolved.get("skip_existing") is False:
                self._mark_all_cards_for_redownload()
                images = self._selected_images() or list(
                    (self._info or {}).get("images") or images
                )
            elif resolved.get("skip_existing") is True and getattr(
                self, "_folder_title_override", None
            ):
                self._fill_name_cards((self._info or {}).get("images") or images)
                images = self._selected_images() or list(
                    (self._info or {}).get("images") or images
                )

        # 尾巴功能暂闭
        # self._tail_url_text = self.url_edit.text().strip()
        # self._tail_expected_count = len((self._info or {}).get("images") or images or [])

        self._cancel[0] = False
        self._dl_summary_set = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._set_status("准备下载…", self._progress_gradient_color(0))

        fill_mode = bool(getattr(self, "_fill_only_names", None))
        if fill_mode:
            mode = "fill"
            skip_existing = True
            n_jobs = len(images or [])
            if n_jobs > 0:
                self._fill_planned_n = n_jobs
            self._fill_current_i = 0
            self._fill_ok_n = 0
            self._fill_err_n = 0
            self._fill_skip_n = 0
            self._fill_bubble(note="下载中", current=0)
        folder_override = ""
        if fill_mode:
            folder_override = (getattr(self, "_gallery_dir_override", None) or "").strip()

        self._emit_nav_progress(True, 0, mode="progress")
        self._dl_worker = GalleryDownloadWorker(
            images=images,
            save_dir=save_dir,
            title=title,
            cookie_path="",
            delay_ms=self._delay_ms(),
            skip_existing=skip_existing,
            cancel_flag=self._cancel,
            retries=retries,
            refresh_url=True,
            gallery_url=(self._info or {}).get("source_url") or "",
            mode=mode,
            folder_override=folder_override,
        )
        tag_batch_worker(self, self._dl_worker)
        self._dl_worker.progress.connect(self._on_dl_progress)
        self._dl_worker.ok.connect(self._on_dl_ok)
        self._dl_worker.err.connect(self._on_dl_err)
        self._dl_worker.log.connect(self._log)
        self._dl_worker.done_detail.connect(self._on_dl_detail)
        self._dl_worker.item_done.connect(self._on_item_done)
        self._dl_worker.finished_clean.connect(self._on_dl_finished)
        self._dl_worker.start()

    def shutdown(self):
        """主窗口关窗时调用：打断解析/下载线程。"""
        from utils.qthread_util import stop_qthreads
        stop_qthreads(
            (getattr(self, "_parse_worker", None), getattr(self, "_dl_worker", None)),
            cancel_flag=getattr(self, "_cancel", None),
        )
        self._emit_nav_progress(False)

    def freeze_as_placeholder(self):
        """把本实例彻底冻结成不可交互的静态展示（用于「two」占位分页）。

        · 整个控件 setEnabled(False) → 任何点击/输入/粘贴都不会生效，
          不会解析、不会下载，也不会新建线程，与「e-hentai.org」页完全隔离。
        · 必须在构造完成后、加入 Tab 之前调用。
        """
        self._is_placeholder = True
        self._auto_dl = False
        self.setEnabled(False)

    # ── 图源内容卡 ───────────────────────────────────────────────────────────

    def _clear_name_cards(self):
        for c in list(getattr(self, "_name_cards", []) or []):
            try:
                self._card_layout.removeWidget(c)
                c.setParent(None)
                c.deleteLater()
            except Exception:
                pass
        self._name_cards = []
        self._card_by_name = {}
        if getattr(self, "_empty_hint", None) is not None:
            try:
                self._card_layout.removeWidget(self._empty_hint)
                self._empty_hint.setParent(None)
                self._empty_hint.deleteLater()
            except Exception:
                pass
            self._empty_hint = None
        self._relayout_name_cards()

    def _show_empty_cards(self):
        self._clear_name_cards()
        self._set_status("粘贴链接 → 回车自动解析")

    @_batch_card_layout
    def _fill_name_cards(self, images: list):
        self._clear_name_cards()
        folder = self._gallery_dir()
        stems = folder_image_stems(folder)
        done_n = 0
        sel_n = 0
        for it in images or []:
            card = GalleryNameCard(it)
            name = card._name
            if _stem_hit(stems, name):
                # 已在磁盘：灰色、不选中；需重下时用户再点亮
                card.set_downloaded(True, keep_selected=False)
                done_n += 1
            else:
                # 未下载：默认亮起选中
                card.set_downloaded(False)
                card.set_selected(True)
                sel_n += 1
            self._name_cards.append(card)
            self._card_by_name[name] = card
            self._card_layout.addWidget(card)
            card.show()
        total = len(self._name_cards)
        if total:
            self._set_status(
                f"已下 {done_n}/{total}",
                self._done_ratio_color(done_n, total),
            )
        else:
            self._set_status("")
        self._toggle_hide_done()  # 内部会 _relayout_name_cards

    def _refresh_card_states(self, failed_names=None):
        """按磁盘状态刷新。

        · 已在磁盘：灰卡；若用户已点亮则保留（准备重下）
        · 未在磁盘（含失败）：始终亮起，不可点灭
        """
        failed_names = set(failed_names or [])
        folder = self._gallery_dir()
        stems = folder_image_stems(folder)
        done_n = 0
        sel_n = 0
        for name, card in (self._card_by_name or {}).items():
            was_sel = card.is_selected()
            if _stem_hit(stems, name):
                # 已下载：若用户仍保持选中则继续亮（准备重下），否则变灰
                card.set_downloaded(True, keep_selected=was_sel)
                done_n += 1
            elif name in failed_names:
                card.set_failed(True)  # 内部会 selected=True、不可点灭
            else:
                # 未下载：强制亮起（取消「点灭后保持熄灭」的旧逻辑）
                card.set_downloaded(False)
            if card.is_selected():
                sel_n += 1
        self._toggle_hide_done()
        total = len(self._card_by_name)
        if total:
            self._set_status(
                f"已下 {done_n}/{total}",
                self._done_ratio_color(done_n, total),
            )

    def _on_item_done(self, name: str):
        _gallery_mark_done(self, name)
        # 序列补全气泡：单张成功/跳过累加
        if getattr(self, "_fill_only_names", None) is not None or getattr(
            self, "_fill_active_once", False
        ):
            self._fill_ok_n = int(getattr(self, "_fill_ok_n", 0) or 0) + 1
            planned = int(getattr(self, "_fill_planned_n", 0) or 0)
            cur = min(self._fill_ok_n + int(getattr(self, "_fill_err_n", 0) or 0), planned or self._fill_ok_n)
            self._fill_current_i = cur
            self._fill_bubble(note="下载中", current=cur)

    def _on_dl_progress(self, pct: int, text: str):
        try:
            pct = max(0, min(100, int(pct)))
        except (TypeError, ValueError):
            pct = 0
        self._on_progress_value(pct)
        body = (text or "下载中…").strip()
        if not str(body).startswith(f"{pct}%"):
            body = f"{pct}% · {body}"
        self._set_status(body, self._progress_gradient_color(pct))
        self._emit_nav_progress(True, pct, mode="progress")
        # 序列补全：从「补全 2/3」同步气泡进度
        if getattr(self, "_fill_only_names", None) is not None or getattr(
            self, "_fill_active_once", False
        ):
            m = re.search(r"(\d+)\s*/\s*(\d+)", text or "")
            if m:
                try:
                    cur = int(m.group(1))
                    tot = int(m.group(2))
                except ValueError:
                    cur, tot = 0, 0
                if tot > 0:
                    self._fill_current_i = cur
                    if tot != int(getattr(self, "_fill_planned_n", 0) or 0):
                        self._fill_planned_n = tot
                    self._fill_bubble(note="下载中", current=cur, total=tot)

    def _on_dl_ok(self, folder: str):
        # 校验以 _on_dl_detail 为准（detail 先于 ok）；此处仅兜底未出 detail 的情况
        if not getattr(self, "_dl_summary_set", False):
            self._last_download_ok = True
            self._last_batch_note = "成功"
        self._on_progress_value(100)
        # 状态行由 _on_dl_detail 写最终总结（ok 信号晚于 detail，勿覆盖）
        if not getattr(self, "_dl_summary_set", False):
            self._set_status("完成：已保存", tk("ok"))
        self._log(f"✓ 已保存到：{folder}", "ok")
        _gallery_commit_download_record(self)
        self._emit_nav_progress(True, 100, mode="progress")
        # 补全/批处理：走常驻气泡，不弹独立「完成下载」
        if getattr(self, "_fill_only_names", None) is not None or getattr(
            self, "_fill_active_once", False
        ):
            pass
        elif not in_batch_download(self):
            show_cursor_toast("下载", "完成", accent="ok")
        elif self._batch_mode:
            note = "成功" if getattr(self, "_last_download_ok", False) else "失败"
            total = len(self._batch_urls or [])
            if total:
                show_batch_progress_toast(
                    getattr(self, "_batch_platform_label", None) or self._BATCH_LABEL,
                    self._batch_index,
                    total,
                    note=note,
                )
        else:
            note = "成功" if getattr(self, "_last_download_ok", False) else "失败"
            set_batch_progress_note(note)

    def _on_dl_err(self, msg: str):
        self._last_download_ok = False
        self._last_batch_note = "失败"
        self._dl_summary_set = False
        self._set_status("失败 / 取消", tk("err"))
        self._log(f"✗ {msg}", "err")
        self._emit_nav_progress(False)
        if self._batch_mode:
            self._batch_err += 1
            self._batch_schedule_next(2000)
            total = len(self._batch_urls or [])
            if total:
                show_batch_progress_toast(
                    getattr(self, "_batch_platform_label", None) or self._BATCH_LABEL,
                    self._batch_index,
                    total,
                    note="失败",
                )
        else:
            # 自动下载：失败也要显式上报，保留记录行
            if not self._report_unified_batch_result(False, note="失败"):
                if in_batch_download(self):
                    set_batch_progress_note("失败")

    def _on_dl_detail(self, detail: dict):
        """记录失败项，并把刷新后的 url 写回 _info，方便下次补全。"""
        failed = list(detail.get("failed") or [])
        self._last_failed = failed
        # 把成功刷新过的 url 合并回主列表（worker 用的是拷贝，失败项带最新 url）
        if self._info and self._info.get("images"):
            by_name = {
                (it.get("name") or ""): it
                for it in self._info["images"]
            }
            for it in failed:
                nm = it.get("name") or ""
                if nm and nm in by_name and it.get("url"):
                    by_name[nm]["url"] = it["url"]
        failed_names = [
            (it.get("name") or "") for it in failed if it.get("name")
        ]
        self._refresh_card_states(failed_names=failed_names)
        miss = self._missing_list()
        ok_n = int(detail.get("ok_n") or 0)
        skip_n = int(detail.get("skip_n") or 0)
        fail_n = int(detail.get("fail_n") or 0)
        miss_n = len(miss)
        fill_mode = getattr(self, "_fill_only_names", None) is not None
        # 定点补全：按「本次计划序号是否已在盘」判定，避免误伤
        if fill_mode:
            folder = self._gallery_dir()
            still_fill = 0
            for miss_name in (self._fill_only_names or set()):
                stem = os.path.splitext(str(miss_name).strip())[0]
                if not image_file_exists(folder, stem) and not image_file_exists(
                    folder, str(miss_name).strip()
                ):
                    still_fill += 1
            miss_n = still_fill
            # 成功：无下载失败，且计划序号都已落盘；或至少成功了一些且无 fail
            validated = fail_n == 0 and still_fill == 0 and (ok_n + skip_n) > 0
            if not validated and fail_n == 0 and still_fill == 0 and (ok_n + skip_n) == 0:
                # 全是 skip 且盘上已齐
                validated = still_fill == 0
            self._last_download_ok = validated
            self._last_batch_note = "成功" if validated else (
                "失败" if fail_n else f"未齐·仍缺{still_fill}"
            )
            # 同步气泡成/跳/败（ok_n 含 skip）
            pure_ok = max(0, int(ok_n) - int(skip_n))
            self._fill_ok_n = pure_ok
            self._fill_skip_n = int(skip_n)
            self._fill_err_n = int(fail_n)
            planned = int(getattr(self, "_fill_planned_n", 0) or 0) or max(
                1, pure_ok + int(skip_n) + int(fail_n)
            )
            note = "成功" if validated else ("失败" if fail_n else "未齐")
            self._fill_bubble(note=note, current=planned, total=planned)
            if fail_n:
                summary = f"补全：成功 {ok_n} · 失败 {fail_n} · 仍缺 {still_fill}"
                color = tk("warn")
            elif still_fill:
                summary = f"补全：成功 {ok_n} · 仍缺 {still_fill} 张"
                color = tk("warn")
            else:
                summary = f"补全完成：{ok_n + skip_n} 张 · 已齐"
                color = tk("ok")
            self._set_status(summary, color)
            self._dl_summary_set = True
            actual = (detail.get("folder") or "").strip()
            if actual and os.path.isdir(actual):
                self._fill_actual_folder = actual
            # 立刻按盘面写回仍缺项（不拿本次子集 images 覆盖整本）
            try:
                self._maybe_delete_fill_report()
            except Exception:
                pass
        else:
            # 校验成功：无失败、无缺失，且至少有成功/跳过项 → 才允许删记录
            validated = (fail_n == 0 and miss_n == 0 and (ok_n + skip_n) > 0)
            self._last_download_ok = validated
            self._last_batch_note = "成功" if validated else "失败"
            if fail_n:
                summary = f"完成：成功 {ok_n} · 失败 {fail_n} · 仍缺 {miss_n} 张"
                color = tk("warn")
            elif miss_n:
                if skip_n:
                    summary = f"完成：成功 {ok_n}（跳过 {skip_n}）· 仍缺 {miss_n} 张"
                else:
                    summary = f"完成：成功 {ok_n} · 仍缺 {miss_n} 张"
                color = tk("warn")
            elif skip_n:
                summary = f"完成：成功 {ok_n} 张（跳过 {skip_n}）· 已齐全"
                color = tk("ok")
            else:
                summary = f"完成：成功 {ok_n} 张 · 已齐全"
                color = tk("ok")
            self._set_status(summary, color)
            self._dl_summary_set = True

            if miss and self._info:
                folder = self._gallery_dir()
                rp = write_missing_report(self._info, folder, ok_n=ok_n)
                if rp:
                    self._log(f"📄 缺失清单已保存：{os.path.basename(rp)}", "warn")
            else:
                # 全部齐全：清除旧报告
                old_rp = os.path.join(self._gallery_dir(), MISSING_REPORT_NAME)
                if os.path.isfile(old_rp):
                    try:
                        os.remove(old_rp)
                    except Exception:
                        pass

        if self._batch_mode:
            if validated:
                self._batch_ok += 1
                self._batch_remove_current_record_line()
            else:
                self._batch_err += 1
            self._batch_schedule_next(3000)

    def _on_dl_finished(self):
        if not self._last_download_ok and not self._cancel[0]:
            report_download_failure(self)
        self.btn_cancel.setEnabled(False)
        self._refresh_card_states(
            failed_names=[
                (it.get("name") or "") for it in (self._last_failed or [])
            ]
        )
        self._update_action_buttons()
        # 序列补全：下载线程结束后收口（提示 + 切回速存）
        fill_now = getattr(self, "_fill_only_names", None) is not None or getattr(
            self, "_fill_active_once", False
        )
        if fill_now:
            ok = bool(getattr(self, "_last_download_ok", False))
            note = (getattr(self, "_last_batch_note", None) or "").strip()
            fail_n = len(getattr(self, "_last_failed", None) or [])
            planned = int(getattr(self, "_fill_planned_n", 0) or 0) or len(
                getattr(self, "_fill_only_names", None) or []
            )
            if ok:
                summary = f"补全成功 · {planned} 项" if planned else "补全成功"
                detail = note if note and note not in ("成功",) else ""
            else:
                summary = "补全失败" if fail_n or note == "失败" else "补全未完成"
                if planned:
                    summary = f"{summary} · 计划 {planned} 项"
                detail = note if note and note not in ("失败",) else ""
                if fail_n:
                    detail = (detail + "\n" if detail else "") + f"失败 {fail_n} 张"
            # 延后一拍，避免与信号栈重入；内部会删清单并 clear
            QTimer.singleShot(
                0,
                lambda o=ok, s=summary, d=detail: self._finish_sequence_fill(
                    ok=o, summary=s, detail=d
                ),
            )
        # QTimer.singleShot(1000, self._clear_url_after_gallery_tail)  # 尾巴暂闭
        if getattr(self, "_stream_active", False):
            self._stream_settled = True
            self._stream_active = False
        # 下载线程结束再兜一次：ok 信号漏了或只写下了部分，也把防重名写上
        note = (getattr(self, "_last_batch_note", None) or "").strip()
        if getattr(self, "_last_download_ok", False) or note in ("成功", "已下载过"):
            _gallery_commit_download_record(self)
        # 任务结束：侧栏进度线消失 + 自动下载显式结算（校验通过才删行）
        self._emit_nav_progress(False)
        if not getattr(self, "_batch_mode", False):
            self._report_unified_batch_result()

    def _clear_url_after_gallery_tail(self):
        images = list((self._info or {}).get("images") or [])
        expected = int(getattr(self, "_tail_expected_count", 0) or len(images))
        if expected <= 0 or not images:
            return
        folder = self._gallery_dir()
        done_n = 0
        for it in images:
            name = str(it.get("name") or f"{int(it.get('index') or 0):04d}")
            if image_file_exists(folder, name):
                done_n += 1
        if done_n >= expected and self.url_edit.text().strip() == getattr(self, "_tail_url_text", ""):
            self.url_edit.clear()
            self._clear_name_cards()
            self._tail_url_text = ""
            self._tail_expected_count = 0
            self._log(
                f"下载尾巴：已确认目录图片齐全（{done_n}/{expected}），清空当前链接与图源列表，避免重复自动下载。",
                "ok",
            )


def _paint_eh_icon(size: int = 20, selected: bool = True, dark: bool = True) -> QIcon:
    """「e-hentai.org」分页徽章：简约地球/链接符号，呼应「网址图集」定位。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    s = float(size)
    m = s * 0.10
    body = QRectF(m, m, s - 2 * m, s - 2 * m)

    if selected:
        ring = QColor("#7C9CF2") if dark else QColor("#4C6EF5")
        fill = QColor(ring)
        fill.setAlpha(34 if dark else 44)
    else:
        ring = QColor("#6b7280") if dark else QColor("#9aa3af")
        ring.setAlpha(160)
        fill = QColor(ring)
        fill.setAlpha(18)

    p.setPen(QPen(ring, max(1.1, s * 0.07)))
    p.setBrush(QBrush(fill))
    p.drawEllipse(body)

    # 经线（竖直）+ 纬线（水平）+ 一条收窄竖椭圆，模拟地球经纬网
    cx, cy = body.center().x(), body.center().y()
    p.drawLine(QPointF(cx, body.top()), QPointF(cx, body.bottom()))
    p.drawLine(QPointF(body.left(), cy), QPointF(body.right(), cy))
    p.setBrush(Qt.NoBrush)
    lon = QRectF(body.left() + body.width() * 0.24, body.top(),
                 body.width() * 0.52, body.height())
    p.drawEllipse(lon)

    p.end()
    return QIcon(pm)


def _paint_gallery_two_icon(size: int = 20, selected: bool = True, dark: bool = True) -> QIcon:
    """「two」分页徽章：叠层复制符号，呼应「复制一份」的定位。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    s = float(size)

    if selected:
        back = QColor("#A78BFA") if dark else QColor("#8B6CF0")
        back.setAlpha(120)
        front_pen = QColor("#A78BFA") if dark else QColor("#7C5CF0")
        front_fill = QColor(front_pen)
        front_fill.setAlpha(34 if dark else 44)
    else:
        back = QColor("#6b7280")
        back.setAlpha(90)
        front_pen = QColor("#6b7280") if dark else QColor("#9aa3af")
        front_pen.setAlpha(170)
        front_fill = QColor(front_pen)
        front_fill.setAlpha(18)

    back_rect = QRectF(s * 0.32, s * 0.10, s * 0.56, s * 0.56)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(back))
    p.drawRoundedRect(back_rect, s * 0.12, s * 0.12)

    front_rect = QRectF(s * 0.12, s * 0.34, s * 0.56, s * 0.56)
    p.setPen(QPen(front_pen, max(1.1, s * 0.07)))
    p.setBrush(QBrush(front_fill))
    p.drawRoundedRect(front_rect, s * 0.12, s * 0.12)

    p.end()
    return QIcon(pm)


def _paint_pixiv_icon(size: int = 20, selected: bool = True, dark: bool = True) -> QIcon:
    """Pixiv 分页徽章：画笔斜线，呼应用户生成内容平台。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    s = float(size)
    if selected:
        pen_c = QColor("#3B82F6") if dark else QColor("#2563EB")
        fill_c = QColor(pen_c)
        fill_c.setAlpha(34 if dark else 44)
    else:
        pen_c = QColor("#6b7280") if dark else QColor("#9aa3af")
        pen_c.setAlpha(160)
        fill_c = QColor(pen_c)
        fill_c.setAlpha(18)

    pen = QPen(pen_c, max(1.2, s * 0.08))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(QBrush(fill_c))

    x1, y1 = s * 0.22, s * 0.75
    x2, y2 = s * 0.78, s * 0.25
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    p.drawEllipse(QPointF(x1, y1), s * 0.09, s * 0.09)
    p.drawEllipse(QPointF(x2, y2), s * 0.09, s * 0.09)

    p.setBrush(Qt.NoBrush)
    mid_x, mid_y = (x1 + x2) / 2, (y1 + y2) / 2
    p.drawEllipse(QPointF(mid_x, mid_y), s * 0.15, s * 0.15)

    p.end()
    return QIcon(pm)


def _apply_gallery_tab_bg(widget, object_name: str):
    """子页透出下载助手背景。"""
    widget.setObjectName(object_name)
    widget.setAttribute(Qt.WA_StyledBackground, True)
    widget.setAutoFillBackground(False)
    widget.setStyleSheet(
        f"#{object_name}{{background:transparent;border:none;}}"
    )


class _GalleryPixivPage(QWidget):
    """Pixiv 作品页：解析 + 下载（参考 e-hentai 流程）。"""

    nav_progress = pyqtSignal(bool, int, str)
    # 本页批处理气泡前缀 ZZ
    _BATCH_LABEL = "pixiv"
    _BATCH_ENGINE_KEY = "pixiv"

    def __init__(self):
        super().__init__()
        self._info = None
        self._parse_worker = None
        self._dl_worker = None
        self._cancel = [False]
        self._auto_dl = False
        self._last_failed = []
        self._name_cards = []
        self._card_by_name = {}
        self._nav_busy = False
        self._tail_url_text = ""
        self._tail_expected_count = 0
        self._is_placeholder = False
        self._inline_blocks = {}
        self._last_download_ok = False  # 供自动下载引擎判断本次下载是否成功
        # 序列文件检查 → 补全
        self._fill_only_names = None
        self._fill_report_path = ""
        self._gallery_dir_override = ""
        self._bypass_record = False
        # 批处理状态
        self._batch_urls = []
        self._batch_index = 0
        self._batch_mode = False
        self._batch_ok = 0
        self._batch_err = 0
        self._batch_skip = 0
        self._batch_file_path = ""
        self._batch_stop_requested = False  # F6：当前条完成后中止
        self._batch_platform_label = self._BATCH_LABEL
        # pixiv 无「已下载记录」；hitomi 子类会改 _record_key 并显示版块
        self._record_key = ""
        self._batch_timer = QTimer(self)
        self._batch_timer.setSingleShot(True)
        self._batch_timer.timeout.connect(self._batch_next)

        theme.changed.connect(self.refresh_theme)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # ══ 解析与下载 ═══════════════════════════════════════════════════════
        gb = make_card("CardGalleryParse", borderless=True)
        gv = QVBoxLayout(gb)
        gv.setSpacing(0)
        gv.setContentsMargins(0, max(0, CARD_TOP_GAP - 6), 0, CARD_BOTTOM_GAP)
        self._theme_titles = []
        self._func_cards = [gb]

        body = QWidget()
        body.setObjectName("GalleryParseBody")
        body.setStyleSheet("#GalleryParseBody{background:transparent;border:none;}")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(7)
        gv.addWidget(body, 1)

        # 保存位置（页面不展示）
        self.save_edit = QLineEdit(
            os.path.join(os.path.expanduser("~"), "Downloads").replace("\\", "/")
        )
        self.save_edit.setMinimumWidth(0)
        self.save_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._sv_icon = apply_folder_path_edit(self.save_edit)
        self.save_edit.setVisible(False)

        # ── 第1行：链接输入 + 取消 ──
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        url_wrap = QWidget()
        url_wrap.setAttribute(Qt.WA_StyledBackground, True)
        url_wrap.setStyleSheet("background: transparent;")
        url_wrap_lay = QVBoxLayout(url_wrap)
        url_wrap_lay.setContentsMargins(0, 0, 0, 0)
        url_wrap_lay.setSpacing(0)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("粘贴 pixiv 作品链接 → 回车自动解析下载")
        self.url_edit.setFixedHeight(MEDIUM_BUTTON_H)
        self._url_icon = apply_folder_path_edit(self.url_edit)
        self.url_edit.returnPressed.connect(lambda: self._start_flow(False))
        url_wrap_lay.addWidget(self.url_edit)
        self._dl_progress_line = DouyinProgressLine()
        url_wrap_lay.addWidget(self._dl_progress_line)
        row1.addWidget(url_wrap, 1)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("BtnCancel")
        self.btn_cancel.setFixedHeight(MEDIUM_BUTTON_H)
        self.btn_cancel.setFixedWidth(56)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(lambda: self._cancel.__setitem__(0, True))
        row1.addWidget(self.btn_cancel, 0, Qt.AlignTop)
        bl.addLayout(row1)

        # ── 第2行：提示（pixiv 无下载记录；hitomi 在页底显示）──
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        self.lbl_hint = QLabel("粘贴链接 → 回车自动解析")
        self.lbl_hint.setFixedHeight(MEDIUM_BUTTON_H)
        self.lbl_hint.setAlignment(Qt.AlignVCenter)
        row2.addWidget(self.lbl_hint, 1)
        bl.addLayout(row2)

        root.addWidget(gb, 0)

        # ══ 图源列表（小号内容卡 · 高度约占页面 30%）══════════════════════════
        media_head = QHBoxLayout()
        lbl_media = QLabel("图源列表")
        lbl_media.setObjectName("SecTitle")
        media_head.addWidget(lbl_media)
        media_head.addStretch(1)
        self.chk_hide_done = QCheckBox("隐藏完成")
        self.chk_hide_done.setStyleSheet("background:transparent; font-size:12px;")
        self.chk_hide_done.toggled.connect(self._toggle_hide_done)
        media_head.addWidget(self.chk_hide_done)
        self.btn_sel_dl = QPushButton("选中下载")
        self.btn_sel_dl.setObjectName("BtnSmall")
        self.btn_sel_dl.setMinimumWidth(84)
        self.btn_sel_dl.setEnabled(False)
        self.btn_sel_dl.setStyleSheet("QPushButton{padding:2px 10px;} QPushButton:disabled{color:#555555;background:transparent;border-color:#333333;}")
        mark_action(self.btn_sel_dl)
        self.btn_sel_dl.clicked.connect(self._download_selected)
        media_head.addWidget(self.btn_sel_dl)
        self.btn_open_dir = QPushButton("打开目录")
        self.btn_open_dir.setObjectName("BtnSmall")
        compact_folder_button(self.btn_open_dir)
        self.btn_open_dir.setEnabled(True)
        self.btn_open_dir.setStyleSheet("QPushButton{padding:2px 10px;} QPushButton:disabled{color:#555555;background:transparent;border-color:#333333;}")
        self.btn_open_dir.clicked.connect(self._open_save_dir)
        media_head.addWidget(self.btn_open_dir)
        root.addLayout(media_head)

        self.card_scroll = QScrollArea()
        self.card_scroll.setWidgetResizable(True)
        self.card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.card_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.card_scroll.setMinimumHeight(GalleryNameCard.CARD_H * 3 + 16)
        self.card_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.card_scroll.setFrameShape(QFrame.NoFrame)
        self.card_scroll.setObjectName("GalleryCardScroll")
        self.card_scroll.viewport().setAutoFillBackground(False)
        self.card_scroll.setStyleSheet(
            "QScrollArea#GalleryCardScroll{background:transparent;border:none;}"
            "QScrollArea#GalleryCardScroll > QWidget > QWidget{background:transparent;}"
        )
        card_inner = QWidget()
        card_inner.setObjectName("GalleryCardInner")
        card_inner.setAutoFillBackground(False)
        card_inner.setStyleSheet("#GalleryCardInner{background:transparent;border:none;}")
        self._card_layout = FlowLayout(card_inner, margin=4, h_spacing=6, v_spacing=6)
        self.card_scroll.setWidget(card_inner)
        # 高度在 resizeEvent 里按页面 30% 设定
        root.addWidget(self.card_scroll, 0)

        self._empty_hint = None
        self._show_empty_cards()

        # ══ 运行日志 ═══════════════════════════════════════════════════════
        card_log = make_card("CardGalleryLog", borderless=True)
        log_lay = QVBoxLayout(card_log)
        log_lay.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        log_lay.setSpacing(0)
        title_log = install_card_title(card_log, log_lay, "运行日志")
        self._theme_titles.append(title_log)
        self._func_cards.append(card_log)

        head = title_log.parentWidget()
        head_l = head.layout() if head else None
        if head_l is not None:
            head_l.removeWidget(title_log)
            title_row = QHBoxLayout()
            title_row.setContentsMargins(0, 0, 0, 0)
            title_row.setSpacing(6)
            title_row.addWidget(title_log, 0, Qt.AlignVCenter)
            title_row.addStretch(1)
            self.btn_clear_log = apply_mini_button(QPushButton("清除记录"))
            self.btn_clear_log.clicked.connect(lambda: _gallery_log_clear(self))
            title_row.addWidget(self.btn_clear_log, 0, Qt.AlignVCenter)
            head_l.addLayout(title_row)

        self.log_box = DownloadLogBox(self._scroll_log_bottom)
        self.log_box.setObjectName("GalleryLogBox")
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(72)
        self.log_box.setFrameShape(QFrame.NoFrame)
        apply_simple_record(self.log_box)
        _gallery_log_bind(self, self.log_box)
        log_lay.addWidget(self.log_box, 1)
        root.addWidget(card_log, 1)

        # 页底：防重复下载记录（pixiv 隐藏，hitomi 再打开）
        root.addWidget(_build_gallery_record_bar(self, visible=False), 0)

        if not HAS_REQUESTS:
            QTimer.singleShot(0, lambda: self._log(
                "未检测到 requests，请 pip install requests", "err"
            ))
        QTimer.singleShot(0, self._sync_card_strip_height)

        self._gallery_root = root

    # ── 尺寸 / 主题 / 日志 ──────────────────────────────────────────────────

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_card_strip_height()

    def _sync_card_strip_height(self):
        sc = getattr(self, "card_scroll", None)
        if sc is None:
            return
        h = self.height()
        if h <= 0:
            return
        target = int(h * 0.30)
        lo = GalleryNameCard.CARD_H * 3 + 16
        hi = max(lo, int(h * 0.50))
        target = max(lo, min(hi, target))
        if sc.height() != target:
            sc.setFixedHeight(target)
        self._relayout_name_cards()

    def _relayout_name_cards(self):
        """批量增删内容卡后强制刷新滚动区内容高度（与 EH 页同因）。"""
        _gallery_relayout_cards(self)

    def refresh_theme(self, *_):
        restyle_folder_path_edit(self.save_edit, getattr(self, "_sv_icon", None))
        restyle_folder_path_edit(self.url_edit, getattr(self, "_url_icon", None))
        for lbl in self._theme_titles:
            restyle_card_title(lbl)
        for frame in self._func_cards:
            restyle_card_frame(frame)
        for c in getattr(self, "_name_cards", []):
            if hasattr(c, "refresh_theme"):
                c.refresh_theme()

    def _log(self, msg, level="info"):
        _gallery_log_append(self, msg, level)

    def _scroll_log_bottom(self):
        _gallery_log_scroll_bottom(self)

    def _project_dir_name(self) -> str:
        """当前作品下载目录名（与落盘文件夹一致，不含路径）。"""
        ov = getattr(self, "_folder_title_override", None)
        raw = str(ov or "").strip() or str((self._info or {}).get("title") or "").strip()
        if not raw:
            return ""
        return _safe_folder_name(raw, "gallery")

    def _with_project(self, text: str) -> str:
        return _append_project_name(text, self._project_dir_name())

    def _set_status(self, text, color=None):
        """状态提示行：下载相关必须醒目，有色时加粗。

        过程中/完成后自动追加项目名（下载目录名），如「已下 2/2 · 无题_17」。
        """
        if hasattr(self, "lbl_hint") and self.lbl_hint is not None:
            body = text or ""
            if _status_needs_project(body):
                body = self._with_project(body)
            if self._batch_mode and self._batch_urls:
                idx = self._batch_index
                total = len(self._batch_urls)
                display = f"进度 {idx}/{total}：" + body
            else:
                display = body
            self.lbl_hint.setText(display)
            col = color or tk("text_mut")
            weight = "700" if color else "600"
            self.lbl_hint.setStyleSheet(
                f"color:{col}; font-weight:{weight}; font-size:13px;"
            )

    @staticmethod
    def _progress_gradient_color(pct: int) -> str:
        pct = max(0, min(100, pct))
        red, yellow, green = (239, 68, 68), (234, 179, 8), (34, 197, 94)
        if pct <= 50:
            c0, c1, t = red, yellow, pct / 50
        else:
            c0, c1, t = yellow, green, (pct - 50) / 50
        r = round(c0[0] + (c1[0] - c0[0]) * t)
        g = round(c0[1] + (c1[1] - c0[1]) * t)
        b = round(c0[2] + (c1[2] - c0[2]) * t)
        return f"#{r:02x}{g:02x}{b:02x}"

    def _done_ratio_color(self, done_n: int, total: int) -> str:
        """已下/总数 统计色：全完成绿、未开始橙、进行中走进度渐变。"""
        total = max(0, int(total or 0))
        done_n = max(0, int(done_n or 0))
        if total <= 0:
            return tk("text_mut")
        if done_n >= total:
            return tk("ok")
        if done_n <= 0:
            return tk("warn")
        return self._progress_gradient_color(int(done_n * 100 / total))

    def _on_progress_value(self, value):
        # 空闲时不刷新线，避免任务结束后被残留进度值再次点亮
        if not getattr(self, "_nav_busy", False):
            return
        color = self._progress_gradient_color(value)
        try:
            if hasattr(self, "_dl_progress_line") and self._dl_progress_line is not None:
                self._dl_progress_line.set_progress(value, color)
        except Exception:
            pass
        if not (self._parse_worker and self._parse_worker.isRunning()):
            self._emit_nav_progress(True, int(value), mode="progress")

    def _emit_nav_progress(self, active: bool, pct: int = 0, mode: str = "progress"):
        """页内简易进度线 + 侧栏进度线统一入口（pixiv / hitomi 共用）。

        显示：busy=解析灰线 / progress=下载彩色。
        隐藏：必须 active=False（完成/失败/取消/已下载过/无任务）。
        """
        self._batch_emit_gen = batch_signal_gen(self)
        self._nav_busy = bool(active)
        line = getattr(self, "_dl_progress_line", None)
        if not active:
            try:
                self.nav_progress.emit(False, 0, "")
            except Exception:
                pass
            try:
                if line is not None:
                    line.hide_line()
            except Exception:
                pass
            return
        if mode == "busy":
            try:
                self.nav_progress.emit(True, -1, "#94a3b8")
            except Exception:
                pass
            try:
                if line is not None:
                    line.set_busy(True)
            except Exception:
                pass
            return
        pct = max(0, min(100, int(pct or 0)))
        color = self._progress_gradient_color(pct)
        try:
            self.nav_progress.emit(True, pct, color)
        except Exception:
            pass
        try:
            if line is not None:
                line.set_progress(pct, color)
        except Exception:
            pass

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(
            self, "选择保存目录",
            self.save_edit.text().strip() or os.path.expanduser("~"),
        )
        if d:
            self.save_edit.setText(d.replace("\\", "/"))

    def _show_help(self):
        from styles.style_all import message_box_info
        message_box_info(
            self,
            "Pixiv 下载说明",
            "1. 粘贴 pixiv 作品链接（artworks/数字），自动解析图片并下载\n\n"
            "2. 内容卡亮起 = 待下载，变灰 = 已下载，点击灰卡可重新亮起重下\n\n"
            "3. 请控制下载频率，避免触发 pixiv 限制\n\n"
            "公开作品可直接下载。需要登录才能看的作品会失败。",
        )

    def _find_page_video_engine(self):
        """查找主窗口上的 PageVideo（自动下载引擎）。"""
        w = self
        while w is not None:
            pv = getattr(w, "page_douyin", None)
            if pv is not None and hasattr(pv, "start_batch_from_file"):
                return pv, w
            try:
                w = w.parent()
            except Exception:
                break
        return None, None

    def _batch_choose_file(self):
        """图集「批处理」：选文件后统一走自动下载（支持混链）。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择批处理文件", os.path.expanduser("~"),
            "文本文件 (*.txt);;所有文件 (*)"
        )
        if not path:
            return
        pv, mw = self._find_page_video_engine()
        if pv is None:
            host = self.window()
            if host is not None and hasattr(host, "_ensure_page"):
                try:
                    host._ensure_page("video")
                except Exception:
                    log.exception("批处理创建视频页失败")
                pv = getattr(host, "page_douyin", None)
                mw = host
        if pv is None:
            self._log("未找到自动下载引擎，无法启动批处理", "err")
            self._set_status("自动下载引擎不可用", tk("err"))
            return
        try:
            from pages.page_download import open_download_section
            open_download_section(self, "video", auto=True)
        except Exception:
            log.exception("批处理切换到视频下载失败")
        self._log("批处理 → 自动下载（混链按平台分发）…", "ok")
        if not pv.start_batch_from_file(path):
            self._log("自动下载未能启动", "warn")
            self._set_status("自动下载未启动", tk("warn"))

    def request_batch_stop(self) -> bool:
        """F6：优先转自动下载引擎；无则立刻取消本页批处理（用户中止）。"""
        pv, _mw = self._find_page_video_engine()
        if pv is not None and getattr(pv, "_batch_mode", False):
            if hasattr(pv, "request_batch_stop"):
                return bool(pv.request_batch_stop())
            return False
        if not getattr(self, "_batch_mode", False):
            return False
        if getattr(self, "_batch_stop_requested", False):
            set_batch_progress_note("用户中止")
            return True
        self._batch_stop_requested = True
        set_batch_progress_note("用户中止")
        try:
            self._cancel[0] = True
        except Exception:
            pass
        try:
            self._batch_timer.stop()
        except Exception:
            pass
        QTimer.singleShot(0, self._batch_next)
        return True

    def _batch_current_record_url(self) -> str:
        """当前条写入记录文件时的原文。"""
        text = ""
        try:
            text = (self.url_edit.text() or "").strip()
        except Exception:
            text = ""
        if text:
            return text
        if getattr(self, "_batch_mode", False):
            urls = getattr(self, "_batch_urls", None) or []
            idx = int(getattr(self, "_batch_index", 0) or 0) - 1
            if 0 <= idx < len(urls):
                return (urls[idx] or "").strip()
        return ""

    def _batch_remove_current_record_line(self) -> bool:
        """本页批处理：校验成功后从记录文件删当前行。"""
        path = (getattr(self, "_batch_file_path", None) or "").strip()
        url = self._batch_current_record_url()
        if not path or not url:
            return False
        ok = _batch_remove_url_from_file(path, url)
        if ok:
            self._log(f"✓ 已从记录删除：{url[:60]}…", "ok")
        else:
            self._log(f"⚠ 记录删行未匹配：{url[:60]}…", "warn")
        return ok

    def _report_unified_batch_result(self, ok: bool = None, note: str = ""):
        """把本条结果上报给 PageVideo 自动下载引擎（校验通过才删行）。"""
        if ok is None:
            ok = bool(getattr(self, "_last_download_ok", False))
        note = (note or getattr(self, "_last_batch_note", None) or "").strip()
        if not note:
            note = "成功" if ok else "失败"
        eng = _find_unified_batch_engine(self)
        if eng is None:
            return False
        try:
            eng.notify_batch_item_done(
                bool(ok),
                note=note,
                source=getattr(self, "_BATCH_ENGINE_KEY", "") or "",
                gen=batch_signal_gen(self),
            )
            return True
        except Exception:
            return False

    def _batch_schedule_next(self, delay_ms: int = 2000):
        """预约下一条；若已 F6 中止则立刻收口。"""
        if getattr(self, "_batch_stop_requested", False):
            try:
                self._batch_timer.stop()
            except Exception:
                pass
            QTimer.singleShot(0, self._batch_next)
            return
        self._batch_timer.start(int(delay_ms))

    def _batch_next(self):
        if getattr(self, "_batch_stop_requested", False) or (
            not self._batch_mode or not self._batch_urls
            or self._batch_index >= len(self._batch_urls)
        ):
            cnt = self._batch_index
            ok = self._batch_ok
            err = self._batch_err
            skip = self._batch_skip
            path = self._batch_file_path
            stopped = bool(getattr(self, "_batch_stop_requested", False))
            self._batch_urls = []
            self._batch_index = 0
            self._batch_mode = False
            self._batch_file_path = ""
            self._batch_ok = 0
            self._batch_err = 0
            self._batch_skip = 0
            self._batch_stop_requested = False
            if hasattr(self, "btn_batch"):
                self.btn_batch.setEnabled(True)
            try:
                stop_batch_progress_toast()
            except Exception:
                pass
            # 批处理收口：强制隐藏简易进度线
            try:
                self._emit_nav_progress(False)
            except Exception:
                pass
            # 完成摘要不再写本页状态/日志（统一由速存图文侧报告承接）
            if cnt > 0:
                show_cursor_toast(
                    "批处理",
                    "用户中止" if stopped else "完成",
                    current=cnt, total=cnt,
                    ok=ok, skip=skip, err=err,
                    accent="info" if stopped else "ok",
                )
            if cnt > 0 and not stopped and err == 0 and path and os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8-sig") as f:
                        remaining = [
                            ln for ln in f
                            if ln.strip() and not ln.strip().startswith("#")
                        ]
                    if not remaining:
                        os.remove(path)
                except Exception:
                    pass
            return
        url = self._batch_urls[self._batch_index].strip()
        self._batch_index += 1
        pct = int(self._batch_index / len(self._batch_urls) * 100)
        self._set_status(f"{url[:50]}…", self._progress_gradient_color(pct))
        show_batch_progress_toast(
            getattr(self, "_batch_platform_label", None) or self._BATCH_LABEL,
            self._batch_index,
            len(self._batch_urls),
        )
        self.url_edit.setText(url)
        self._start_flow(False)

    # ── 主流程 ───────────────────────────────────────────────────────────────

    def _delay_ms(self) -> int:
        if hasattr(self, "_gallery_delay_fn") and self._gallery_delay_fn:
            return self._gallery_delay_fn()
        return _DELAY_DEFAULT_SEC * 1000

    # ── 主流程 ────────────────────────────────────────────────────────────────

    def _start_flow(self, use_clipboard=True):
        if getattr(self, "_is_placeholder", False):
            return
        text = ""
        if use_clipboard:
            raw = self._clipboard_text()
            try:
                if raw:
                    extract_url_from_text(raw)
                    text = raw
                    self.url_edit.setText(text)
                    self._log("已从剪贴板读取链接", "ok")
            except Exception:
                text = ""
        if not text:
            text = self.url_edit.text().strip()
        if not text:
            self._log("剪贴板与输入框都没有链接", "warn")
            self._set_status("没有链接", tk("warn"))
            return
        self._auto_dl = True
        self._parse(text)

    def _parse(self, url_text: str):
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("正在解析中…", "warn")
            return
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("正在下载中，请先等待或取消", "warn")
            return
        self._cancel[0] = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._set_status("解析中…", tk("warn"))
        self._log("开始解析…")
        self._clear_name_cards()
        self._show_empty_cards()
        self._info = None
        self._last_failed = []
        self._emit_nav_progress(True, mode="busy")
        self._parse_worker = PixivParseWorker(
            url_text, "", self._cancel
        )
        tag_batch_worker(self, self._parse_worker)
        remember_download(self, url_text)
        self._parse_worker.ok.connect(self._on_parse_ok)
        self._parse_worker.err.connect(self._on_parse_err)
        self._parse_worker.log.connect(self._log)
        self._parse_worker.finished.connect(self._on_parse_finished)
        self._parse_worker.start()

    def _on_parse_finished(self):
        if not (self._dl_worker and self._dl_worker.isRunning()):
            self.btn_cancel.setEnabled(False)
            self._update_action_buttons()

    def _work_title(self, fallback: str = "pixiv") -> str:
        ov = getattr(self, "_folder_title_override", None)
        if ov:
            return str(ov)
        return (self._info or {}).get("title") or fallback

    def _gallery_dir(self) -> str:
        ov = (getattr(self, "_gallery_dir_override", None) or "").strip()
        if ov:
            return ov
        save_dir = (self.save_edit.text() or "").strip()
        if not save_dir:
            save_dir = os.path.expanduser("~/Downloads")
        return gallery_folder_path(save_dir, self._work_title("pixiv"))

    def _save_root(self) -> str:
        save_dir = (self.save_edit.text() or "").strip()
        if not save_dir:
            save_dir = os.path.expanduser("~/Downloads")
        return save_dir

    def _clear_fill_state(self):
        self._fill_only_names = None
        self._fill_report_path = ""
        self._gallery_dir_override = ""
        self._bypass_record = False
        self._fill_actual_folder = ""

    def handoff_fill_missing(
        self,
        source_url: str,
        gallery_folder: str,
        missing_names,
        *,
        report_path: str = "",
    ) -> bool:
        """序列文件检查「补全」入口（Pixiv）。"""
        url = (source_url or "").strip()
        folder = os.path.abspath((gallery_folder or "").strip())
        if not url:
            self._log("补全失败：无源链接", "err")
            return False
        if not folder or not os.path.isdir(folder):
            self._log(f"补全失败：目录无效 {folder}", "err")
            return False
        names = {str(x).strip() for x in (missing_names or []) if str(x).strip()}
        if not names:
            self._log("补全：序列检查无缺失项，已跳过", "ok")
            return False
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("补全失败：正在解析中", "warn")
            return False
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("补全失败：正在下载中", "warn")
            return False
        self._fill_only_names = names
        self._fill_report_path = (report_path or "").strip() or os.path.join(
            folder, MISSING_REPORT_NAME
        )
        self._gallery_dir_override = folder
        self._bypass_record = True
        parent = os.path.dirname(folder)
        leaf = os.path.basename(folder.rstrip("\\/")) or "pixiv"
        if parent:
            try:
                self.save_edit.setText(parent.replace("\\", "/"))
            except Exception:
                pass
        self._folder_title_override = leaf
        try:
            self.url_edit.setText(url)
        except Exception:
            pass
        self._auto_dl = True
        self._log(
            f"序列补全：目录 {folder} · 待补 {len(names)} 项 · 源 {url[:80]}",
            "ok",
        )
        self._parse(url)
        return True

    def _apply_fill_card_selection(self) -> int:
        names = getattr(self, "_fill_only_names", None)
        if not names:
            return 0
        folder = self._gallery_dir()
        sel_n = 0
        matched = set()
        for card in getattr(self, "_name_cards", []) or []:
            cname = getattr(card, "_name", "") or ""
            if fill_name_matches(cname, names) and not image_file_exists(folder, cname):
                card.set_downloaded(False)
                card.set_selected(True)
                sel_n += 1
                matched.add(cname)
            else:
                if image_file_exists(folder, cname):
                    card.set_downloaded(True, keep_selected=False)
                else:
                    card.set_downloaded(False)
                    card.set_selected(False)
        unmatched = []
        for miss in names:
            any_card = any(
                fill_name_matches(getattr(c, "_name", ""), {miss})
                for c in (self._name_cards or [])
            )
            if not any_card:
                unmatched.append(miss)
        if unmatched:
            preview = "、".join(unmatched[:8])
            more = f" 等{len(unmatched)}个" if len(unmatched) > 8 else ""
            self._log(
                f"补全：解析结果中无对应图源卡（序列名）：{preview}{more}",
                "warn",
            )
        self._update_action_buttons()
        return sel_n

    def _maybe_delete_fill_report(self):
        """补全收口：按盘面同步 _缺失文件清单.txt（已齐删除 / 未齐重写）。"""
        report = (getattr(self, "_fill_report_path", None) or "").strip()
        names = getattr(self, "_fill_only_names", None)
        folder = (
            (getattr(self, "_fill_actual_folder", None) or "").strip()
            or (getattr(self, "_gallery_dir_override", None) or "").strip()
            or self._gallery_dir()
        )
        if not report and not names:
            return
        rp = report or (
            os.path.join(folder, MISSING_REPORT_NAME) if folder else ""
        )
        info = getattr(self, "_info", None) or {}
        meta = parse_missing_report(rp) if rp and os.path.isfile(rp) else {}
        expected = int(meta.get("expected_count") or 0) or len(
            info.get("images") or []
        )
        try:
            still_rows = collect_fill_still_rows(
                folder,
                names,
                report_path=rp,
                info=info,
                last_failed=getattr(self, "_last_failed", None),
                expected_count=expected,
            )
        except Exception as e:
            self._log(f"统计仍缺项失败：{e}", "warn")
            still_rows = []
        title = meta.get("title") or info.get("title") or ""
        source = meta.get("source_url") or info.get("source_url") or ""
        existed = bool(rp and os.path.isfile(rp))
        fail_n = len(getattr(self, "_last_failed", None) or [])
        if not still_rows and fail_n > 0:
            for it in getattr(self, "_last_failed", None) or []:
                nm = str((it or {}).get("name") or "").strip()
                url = str((it or {}).get("url") or "").strip()
                if nm:
                    still_rows.append((nm, url))
        try:
            dest = sync_missing_report(
                folder,
                still_rows,
                report_path=rp,
                title=title,
                source_url=source,
                expected_count=expected,
                fail_n=fail_n,
            )
        except Exception as e:
            self._log(f"同步缺失清单失败：{e}", "warn")
            return
        if not still_rows:
            if existed:
                self._log(f"已删除 {os.path.basename(rp or MISSING_REPORT_NAME)}", "ok")
            return
        self._log(
            f"补全未齐，已更新清单（仍缺 {len(still_rows)} 项）",
            "warn",
        )
        if dest:
            self._log(f"📄 缺失清单已更新：{os.path.basename(dest)}", "warn")

    def _resolve_same_name(
        self,
        images: list,
        *,
        dialog_title: str = "Pixiv 下载 · 发现同名文件",
        fallback_leaf: str = "pixiv",
    ):
        """同名目录：只要保存根下已有同名文件夹，本次下载改用「原名01」…「原名99」。

        不同作品常撞同一标题；旧逻辑按文件名续下，会把新作品混进旧目录。
        序列补全必须写回原目录，不走这套。下完核对完整目录和文件内容，相同才删新目录。
        """
        images = list(images or [])
        save_dir = self._save_root()
        # 序号始终相对作品原标题，不叠在上次的 01/02 后面
        raw_title = (self._info or {}).get("title") or fallback_leaf
        old_leaf = _safe_folder_name(raw_title, fallback_leaf)
        folder = os.path.join(save_dir, old_leaf) if save_dir else old_leaf
        self._dup_compare_dir = ""

        if getattr(self, "_fill_only_names", None):
            title = self._work_title(fallback_leaf)
            return {"title": title, "skip_existing": True}

        if not images:
            return {"title": raw_title, "skip_existing": None}

        if not save_dir or not os.path.exists(folder):
            return {"title": raw_title, "skip_existing": None}

        new_leaf = _next_pixiv_seq_leaf(save_dir, old_leaf)
        if not new_leaf or new_leaf == old_leaf:
            self._log(
                f"目录「{old_leaf}」及 01–99 均已占用，无法为本次下载另建目录",
                "err",
            )
            self._set_status("同名目录过多，已中止", tk("err"))
            return None

        self._folder_title_override = new_leaf
        self._dup_compare_dir = folder
        self._log(
            f"目录「{old_leaf}」已存在：本次下载改为「{new_leaf}」，"
            "完成后比对图集内容，相同才去重",
            "blue",
        )
        return {"title": new_leaf, "skip_existing": True}

    @_batch_card_layout
    def _mark_all_cards_for_redownload(self):
        for card in getattr(self, "_name_cards", []) or []:
            try:
                card.set_downloaded(False)
                card.show()
            except Exception:
                pass
        self._update_action_buttons()

    def _open_save_dir(self):
        """打开图集保存目录（有解析结果则进作品子目录，否则进根保存路径）。"""
        path = ""
        try:
            if getattr(self, "_info", None):
                path = (self._gallery_dir() or "").strip()
        except Exception:
            path = ""
        if not path:
            try:
                path = (self.save_edit.text() or "").strip()
            except Exception:
                path = ""
        if not path:
            path = os.path.expanduser("~/Downloads")
        try:
            if not os.path.isdir(path):
                root = (self.save_edit.text() or "").strip() or os.path.expanduser("~/Downloads")
                if os.path.isdir(root):
                    path = root
                else:
                    os.makedirs(path, exist_ok=True)
        except Exception:
            pass
        try:
            if os.path.isdir(path):
                os.startfile(path)
            else:
                self._log(f"目录不存在：{path}", "warn")
        except Exception as e:
            try:
                self._log(f"打开目录失败：{e}", "err")
            except Exception:
                pass

    def _selected_images(self) -> list:
        out = []
        for card in getattr(self, "_name_cards", []) or []:
            if not card.is_selected():
                continue
            it = dict(card.item or {})
            it["name"] = card._name
            out.append(it)
        return out

    def _set_record_section_visible(self, visible: bool):
        """显示/隐藏页底「已下载记录」整行。"""
        bar = getattr(self, "_record_bar", None)
        if bar is not None:
            try:
                bar.setVisible(bool(visible))
                return
            except Exception:
                pass
        for attr in ("lbl_record_count", "btn_view_file", "btn_update_list"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.setVisible(bool(visible))
                except Exception:
                    pass

    def _refresh_record_count(self, added_names=None):
        _gallery_apply_record_hint(self, added_names)

    def _on_view_file(self):
        _open_gallery_records_dialog(self)

    def _on_update_list(self):
        # Pixiv 无下载记录；hitomi 子类覆盖为扫描 zip
        pass

    def _missing_list(self) -> list:
        if not self._info:
            return []
        return list_missing_images(self._info.get("images") or [], self._gallery_dir())

    def _update_action_buttons(self):
        has = bool(self._info and self._info.get("images"))
        busy = bool(
            (self._dl_worker and self._dl_worker.isRunning())
            or (self._parse_worker and self._parse_worker.isRunning())
        )
        n_sel = len(self._selected_images()) if has else 0
        self.btn_sel_dl.setEnabled(has and not busy and n_sel > 0)

    def _on_parse_ok(self, info: dict):
        self._info = info
        self._last_failed = []
        if not getattr(self, "_fill_only_names", None):
            self._folder_title_override = None
        self._conflict_decision = None
        imgs = info.get("images") or []
        title = info.get("title") or ""
        site = info.get("site") or ""
        self._fill_name_cards(imgs)
        self._update_action_buttons()
        self._set_status(f"√ {site} · {title[:40]}{'…' if len(title) > 40 else ''} · 共 {len(imgs)} 张", tk("ok"))

        if getattr(self, "_fill_only_names", None):
            sel_n = self._apply_fill_card_selection()
            self._conflict_decision = {
                "title": self._work_title("pixiv"),
                "skip_existing": True,
            }
            self._log(f"序列补全：将下载 {sel_n} 张真实缺失", "ok")
            if self._auto_dl:
                self._auto_dl = False
                if sel_n <= 0:
                    self._log("序列补全：无可下载项（可能已齐或未匹配到图源）", "warn")
                    self._emit_nav_progress(False)
                    self._maybe_delete_fill_report()
                    self._clear_fill_state()
                    return
                QTimer.singleShot(0, self._download_selected)
            else:
                self._emit_nav_progress(False)
            return

        # 解析后：保存根已有同名目录则改用 原名01…99，避免不同作品混进同一文件夹
        resolved = self._resolve_same_name(
            imgs,
            dialog_title="Pixiv 下载 · 发现同名文件",
            fallback_leaf="pixiv",
        )
        if resolved is None:
            self._auto_dl = False
            self._last_download_ok = False
            self._emit_nav_progress(False)
            return
        if resolved.get("skip_existing") is not None:
            self._conflict_decision = dict(resolved)
        if resolved.get("skip_existing") is True and getattr(
            self, "_folder_title_override", None
        ):
            self._fill_name_cards(imgs)
            self._update_action_buttons()
        elif resolved.get("skip_existing") is False:
            self._mark_all_cards_for_redownload()

        if self._auto_dl:
            self._auto_dl = False
            self._log("自动开始下载亮起的图源…", "ok")
            QTimer.singleShot(0, self._download_selected)
        else:
            self._emit_nav_progress(False)

    def _on_parse_err(self, msg: str):
        if getattr(self, "_skip_parse_err", False):
            self._skip_parse_err = False
            return
        self._auto_dl = False
        self._last_download_ok = False
        self._last_failed = []
        self.btn_sel_dl.setEnabled(False)
        if not self._cancel[0]:
            report_download_failure(self)
        self._set_status("解析失败 ✗", tk("err"))
        self._log("━" * 36, "err")
        for line in (msg or "").split("\n"):
            if line.strip():
                self._log(f"  {line.strip()}", "err")
        note_parse_failed(self)
        self._emit_nav_progress(False)
        if getattr(self, "_fill_only_names", None) is not None:
            self._clear_fill_state()
        self._log("━" * 36, "err")

    @_batch_card_layout
    def _toggle_hide_done(self):
        hide = self.chk_hide_done.isChecked()
        for c in (self._name_cards or []):
            c.setVisible(not (hide and c._downloaded))
        self._relayout_name_cards()

    def _sync_card_selection_ui(self):
        """灰卡点选后刷新「已下/选中」统计与「选中下载」可用性。"""
        cards = getattr(self, "_name_cards", None) or []
        if not cards:
            self._set_status("")
            self._update_action_buttons()
            return
        done_n = sum(1 for c in cards if getattr(c, "_downloaded", False))
        sel_n = sum(1 for c in cards if c.is_selected())
        self._set_status(
            f"已下 {done_n}/{len(cards)} · 选中 {sel_n}",
            self._done_ratio_color(done_n, len(cards)),
        )
        self._update_action_buttons()

    def _download_selected(self):
        if not self._info or not (self._info.get("images") or []):
            self._log("请先成功解析作品", "warn")
            self._last_download_ok = False
            self._emit_nav_progress(False)
            return
        jobs = self._selected_images()
        if not jobs:
            all_imgs = list((self._info or {}).get("images") or [])
            resolved = self._resolve_same_name(
                all_imgs,
                dialog_title="Pixiv 下载 · 发现同名文件",
                fallback_leaf="pixiv",
            )
            if resolved is None:
                self._last_download_ok = False
                self._emit_nav_progress(False)
                return
            if resolved.get("skip_existing") is None:
                self._log("磁盘上没有这些图片，重新下载", "ok")
                self._mark_all_cards_for_redownload()
                jobs = self._selected_images() or all_imgs
                if not jobs:
                    report_download_failure(self)
                    self._log("没有可下载的项目", "warn")
                    self._last_download_ok = False
                    self._emit_nav_progress(False)
                    if not self._batch_mode:
                        self._report_unified_batch_result(False, note="失败")
                    return
                self._conflict_decision = None
                self._start_download(
                    images=jobs,
                    skip_existing=True,
                    mode="download",
                    retries=3,
                )
                return
            if resolved.get("skip_existing") is True:
                self._fill_name_cards(all_imgs)
            else:
                self._mark_all_cards_for_redownload()
            jobs = self._selected_images() or all_imgs
            if not jobs:
                report_download_failure(self)
                self._log("没有可下载的项目", "warn")
                self._last_download_ok = False
                self._emit_nav_progress(False)
                if not self._batch_mode:
                    self._report_unified_batch_result(False, note="失败")
                return
            self._conflict_decision = dict(resolved)
            self._log(f"选中下载：{len(jobs)} 张（同名处理后）", "info")
            self._start_download(
                images=jobs,
                skip_existing=bool(resolved.get("skip_existing")),
                mode="download",
                retries=3,
            )
            return
        any_redown = any(
            getattr(c, "_downloaded", False) and c.is_selected()
            for c in (self._name_cards or [])
        )
        names = ", ".join((it.get("name") or "?") for it in jobs[:16])
        more = f" …共 {len(jobs)} 张" if len(jobs) > 16 else ""
        self._log(f"选中下载：{len(jobs)} 张（{names}{more}）", "info")
        self._start_download(
            images=jobs,
            skip_existing=not any_redown,
            mode="download",
            retries=3,
        )

    def _collect_gallery_conflicts(
        self, images: list, save_dir: str, *, title_override: str = None
    ) -> list:
        title = title_override or self._work_title("pixiv")
        folder = gallery_folder_path(save_dir, title)
        if not os.path.isdir(folder):
            return []
        paths = []
        for it in images or []:
            name = str(it.get("name") or f"{int(it.get('index') or 0):04d}")
            for e in ("webp", "jpg", "jpeg", "png", "gif", "avif", "bmp"):
                p = os.path.join(folder, f"{name}.{e}")
                try:
                    if os.path.isfile(p) and os.path.getsize(p) > 256:
                        paths.append(p)
                except Exception:
                    log.debug("检查已存在文件失败 path=%s", p, exc_info=True)
        return paths

    def _start_download(self, images: list, *, skip_existing: bool = True, mode: str = "download", retries: int = 3):
        if self._dl_worker and self._dl_worker.isRunning():
            return
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("解析尚未结束", "warn")
            return
        if not images:
            report_download_failure(self)
            self._log("没有可下载的项目", "warn")
            return
        save_dir = self._save_root()
        if not (self.save_edit.text() or "").strip():
            self.save_edit.setText(save_dir.replace("\\", "/"))
        title = self._work_title("pixiv")
        pending = getattr(self, "_conflict_decision", None)
        self._conflict_decision = None
        if isinstance(pending, dict) and pending.get("skip_existing") is not None:
            title = pending.get("title") or title
            skip_existing = bool(pending.get("skip_existing"))
        else:
            check_imgs = list(images or [])
            for it in (self._info or {}).get("images") or []:
                if it not in check_imgs:
                    check_imgs.append(it)
            resolved = self._resolve_same_name(
                check_imgs,
                dialog_title="Pixiv 下载 · 发现同名文件",
                fallback_leaf="pixiv",
            )
            if resolved is None:
                self._emit_nav_progress(False)
                return
            title = resolved.get("title") or title
            if resolved.get("skip_existing") is not None:
                skip_existing = bool(resolved["skip_existing"])
            if resolved.get("skip_existing") is False:
                self._mark_all_cards_for_redownload()
                images = self._selected_images() or list(
                    (self._info or {}).get("images") or images
                )
            elif resolved.get("skip_existing") is True and getattr(
                self, "_folder_title_override", None
            ):
                self._fill_name_cards((self._info or {}).get("images") or images)
                images = self._selected_images() or list(
                    (self._info or {}).get("images") or images
                )
        # 尾巴功能暂闭
        # self._tail_url_text = self.url_edit.text().strip()
        # self._tail_expected_count = len((self._info or {}).get("images") or images or [])
        self._cancel[0] = False
        self._dl_summary_set = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._set_status("准备下载…", self._progress_gradient_color(0))
        fill_mode = bool(getattr(self, "_fill_only_names", None))
        if fill_mode:
            mode = "fill"
            skip_existing = True
        folder_override = ""
        if fill_mode:
            folder_override = (getattr(self, "_gallery_dir_override", None) or "").strip()
        self._emit_nav_progress(True, 0, mode="progress")
        self._dl_worker = GalleryDownloadWorker(
            images=images,
            save_dir=save_dir,
            title=title,
            cookie_path="",
            delay_ms=self._delay_ms(),
            skip_existing=skip_existing,
            cancel_flag=self._cancel,
            retries=retries,
            refresh_url=True,
            gallery_url=(self._info or {}).get("source_url") or "",
            mode=mode,
            folder_override=folder_override,
        )
        tag_batch_worker(self, self._dl_worker)
        self._dl_worker.progress.connect(self._on_dl_progress)
        self._dl_worker.ok.connect(self._on_dl_ok)
        self._dl_worker.err.connect(self._on_dl_err)
        self._dl_worker.log.connect(self._log)
        self._dl_worker.done_detail.connect(self._on_dl_detail)
        self._dl_worker.item_done.connect(self._on_item_done)
        self._dl_worker.finished_clean.connect(self._on_dl_finished)
        self._dl_worker.start()

    def _on_dl_progress(self, pct: int, text: str):
        try:
            pct = max(0, min(100, int(pct)))
        except (TypeError, ValueError):
            pct = 0
        self._on_progress_value(pct)
        body = (text or "下载中…").strip()
        if not str(body).startswith(f"{pct}%"):
            body = f"{pct}% · {body}"
        self._set_status(body, self._progress_gradient_color(pct))
        self._emit_nav_progress(True, pct, mode="progress")

    def _maybe_dedupe_renamed_dir(self, folder: str) -> str:
        """另存目录下完后核对目录结构和每个文件的内容，相同才删新目录。"""
        can = getattr(self, "_dup_compare_dir", "") or ""
        self._dup_compare_dir = ""
        if not can or not folder or not os.path.isdir(folder):
            return folder
        try:
            from utils.download_confirm import dedupe_dir_by_size_after_rename
            kept = dedupe_dir_by_size_after_rename(can, folder, log_emit=self._log)
        except Exception:
            log.exception("Pixiv 同名目录比对失败")
            return folder
        try:
            same = os.path.normcase(os.path.abspath(kept or "")) == os.path.normcase(
                os.path.abspath(folder)
            )
        except Exception:
            same = kept == folder
        if not same:
            self._folder_title_override = os.path.basename(kept.rstrip("\\/"))
            self._last_download_ok = True
            self._last_batch_note = "已下载过"
        return kept

    def _on_dl_ok(self, folder: str):
        folder = self._maybe_dedupe_renamed_dir(folder)
        # 校验以 _on_dl_detail 为准；此处兜底（detail 未写结算标志时仍视为成功）
        if not getattr(self, "_dl_summary_set", False):
            self._last_download_ok = True
            self._last_batch_note = "成功"
        elif not (getattr(self, "_last_batch_note", None) or "").strip():
            # detail 只写了 UI、漏写 _last_batch_note 时，避免自动下载误记「败」
            self._last_download_ok = True
            self._last_batch_note = "成功"
        self._on_progress_value(100)
        # 状态行由 _on_dl_detail 写最终总结（ok 信号晚于 detail，勿覆盖）
        if not getattr(self, "_dl_summary_set", False):
            self._set_status("完成：已保存", tk("ok"))
        self._log(f"✓ 已保存到：{folder}", "ok")
        self._emit_nav_progress(True, 100, mode="progress")
        if not in_batch_download(self):
            show_cursor_toast("下载", "完成", accent="ok")
        elif self._batch_mode:
            note = "成功" if getattr(self, "_last_download_ok", False) else "失败"
            total = len(self._batch_urls or [])
            if total:
                show_batch_progress_toast(
                    getattr(self, "_batch_platform_label", None) or self._BATCH_LABEL,
                    self._batch_index,
                    total,
                    note=note,
                )
        else:
            note = (
                (getattr(self, "_last_batch_note", None) or "").strip()
                or ("成功" if getattr(self, "_last_download_ok", False) else "失败")
            )
            set_batch_progress_note(note)

    def _on_dl_err(self, msg: str):
        self._last_download_ok = False
        self._last_batch_note = "失败"
        self._dl_summary_set = False
        self._set_status("失败 / 取消", tk("err"))
        self._log(f"✗ {msg}", "err")
        self._emit_nav_progress(False)
        if self._batch_mode:
            self._batch_err += 1
            self._batch_schedule_next(2000)
            total = len(self._batch_urls or [])
            if total:
                show_batch_progress_toast(
                    getattr(self, "_batch_platform_label", None) or self._BATCH_LABEL,
                    self._batch_index,
                    total,
                    note="失败",
                )
        else:
            if not self._report_unified_batch_result(False, note="失败"):
                if in_batch_download(self):
                    set_batch_progress_note("失败")

    def _on_item_done(self, name: str):
        _gallery_mark_done(self, name)

    def _on_dl_detail(self, detail: dict):
        """记录失败项，并把刷新后的 url 写回 _info，方便下次补全。"""
        failed = list(detail.get("failed") or [])
        self._last_failed = failed
        if self._info and self._info.get("images"):
            by_name = {
                (it.get("name") or ""): it
                for it in self._info["images"]
            }
            for it in failed:
                nm = it.get("name") or ""
                if nm and nm in by_name and it.get("url"):
                    by_name[nm]["url"] = it["url"]
        failed_names = [
            (it.get("name") or "") for it in failed if it.get("name")
        ]
        self._refresh_card_states(failed_names=failed_names)
        miss = self._missing_list()
        ok_n = int(detail.get("ok_n") or 0)
        skip_n = int(detail.get("skip_n") or 0)
        fail_n = int(detail.get("fail_n") or 0)
        miss_n = len(miss)
        # zip 打包（hitomi）不落单图文件，不能用 miss_n 判定
        is_zip = bool(detail.get("zip_path")) or (
            getattr(self, "_BATCH_ENGINE_KEY", "") in ("hitomi", "nhentai")
        )
        if is_zip:
            validated = (fail_n == 0 and (ok_n + skip_n) > 0)
        else:
            validated = (fail_n == 0 and miss_n == 0 and (ok_n + skip_n) > 0)
        self._last_download_ok = validated
        self._last_batch_note = "成功" if validated else "失败"
        if fail_n:
            summary = f"完成：成功 {ok_n} · 失败 {fail_n} · 仍缺 {miss_n} 张"
            color = tk("warn")
        elif (not is_zip) and miss_n:
            if skip_n:
                summary = f"完成：成功 {ok_n}（跳过 {skip_n}）· 仍缺 {miss_n} 张"
            else:
                summary = f"完成：成功 {ok_n} · 仍缺 {miss_n} 张"
            color = tk("warn")
        elif skip_n:
            summary = f"完成：成功 {ok_n} 张（跳过 {skip_n}）· 已齐全"
            color = tk("ok")
        else:
            summary = f"完成：成功 {ok_n} 张 · 已齐全"
            color = tk("ok")
        self._set_status(summary, color)
        self._dl_summary_set = True

        fill_mode = getattr(self, "_fill_only_names", None) is not None
        # 定点补全：清单删/改交给 _maybe_delete_fill_report，避免用本次子集 images 覆盖整本
        if (not is_zip) and (not fill_mode) and miss and self._info:
            folder = self._gallery_dir()
            rp = write_missing_report(self._info, folder, ok_n=ok_n)
            if rp:
                self._log(f"📄 缺失清单已保存：{os.path.basename(rp)}", "warn")
        elif (not is_zip) and (not fill_mode):
            # 全部齐全：清除旧报告
            old_rp = os.path.join(self._gallery_dir(), MISSING_REPORT_NAME)
            if os.path.isfile(old_rp):
                try:
                    os.remove(old_rp)
                except Exception:
                    pass

        if self._batch_mode:
            if validated:
                self._batch_ok += 1
                self._batch_remove_current_record_line()
            else:
                self._batch_err += 1
            self._batch_schedule_next(3000)

    def _on_dl_finished(self):
        if not self._last_download_ok and not self._cancel[0]:
            report_download_failure(self)
        self.btn_cancel.setEnabled(False)
        self._refresh_card_states(
            failed_names=[
                (it.get("name") or "") for it in (self._last_failed or [])
            ]
        )
        self._update_action_buttons()
        if getattr(self, "_fill_only_names", None) is not None:
            try:
                self._maybe_delete_fill_report()
            except Exception:
                pass
            self._clear_fill_state()
        note = (getattr(self, "_last_batch_note", None) or "").strip()
        if getattr(self, "_last_download_ok", False) or note in ("成功", "已下载过"):
            _gallery_commit_download_record(self)
        self._emit_nav_progress(False)
        if not getattr(self, "_batch_mode", False):
            self._report_unified_batch_result()

    def _clear_url_after_download_tail(self):
        images = list((self._info or {}).get("images") or [])
        expected = int(getattr(self, "_tail_expected_count", 0) or len(images))
        if expected <= 0 or not images:
            return
        stems = folder_image_stems(self._gallery_dir())
        done_n = 0
        for it in images:
            name = str(it.get("name") or f"{int(it.get('index') or 0):04d}")
            if _stem_hit(stems, name):
                done_n += 1
        if done_n >= expected and self.url_edit.text().strip() == getattr(self, "_tail_url_text", ""):
            self.url_edit.clear()
            self._clear_name_cards()
            self._tail_url_text = ""
            self._tail_expected_count = 0
            self._log(
                f"下载尾巴：已确认目录图片齐全（{done_n}/{expected}），清空当前链接与图源列表，避免重复自动下载。",
                "ok",
            )

    # ── 内容卡 ────────────────────────────────────────────────────────────────

    def _clipboard_text(self) -> str:
        cb = QApplication.clipboard()
        if cb is None:
            return ""
        return (cb.text() or "").strip()

    def _show_empty_cards(self):
        self._clear_name_cards()
        self._set_status("粘贴链接 → 回车自动解析")

    def _clear_name_cards(self):
        for c in list(getattr(self, "_name_cards", []) or []):
            try:
                if getattr(self, "_card_layout", None) is not None:
                    self._card_layout.removeWidget(c)
                c.setParent(None)
                c.deleteLater()
            except Exception:
                pass
        self._name_cards = []
        self._card_by_name = {}
        self._relayout_name_cards()

    @_batch_card_layout
    def _fill_name_cards(self, images: list):
        self._clear_name_cards()
        stems = folder_image_stems(self._gallery_dir())
        done_n = 0
        sel_n = 0
        for it in images or []:
            card = GalleryNameCard(it)
            name = card._name
            if _stem_hit(stems, name):
                card.set_downloaded(True, keep_selected=False)
                done_n += 1
            else:
                card.set_downloaded(False)
                card.set_selected(True)
                sel_n += 1
            self._name_cards.append(card)
            self._card_by_name[name] = card
            self._card_layout.addWidget(card)
            card.show()
        total = len(self._name_cards)
        if total:
            self._set_status(
                f"已下 {done_n}/{total}",
                self._done_ratio_color(done_n, total),
            )
        else:
            self._set_status("")
        self._toggle_hide_done()  # 内部会 _relayout_name_cards

    def _refresh_card_states(self, failed_names=None):
        """按磁盘状态刷新。

        · 已在磁盘：灰卡；若用户已点亮则保留（准备重下）
        · 未在磁盘（含失败）：始终亮起，不可点灭
        """
        failed_names = set(failed_names or [])
        stems = folder_image_stems(self._gallery_dir())
        done_n = 0
        for name, card in (self._card_by_name or {}).items():
            was_sel = card.is_selected()
            if _stem_hit(stems, name):
                card.set_downloaded(True, keep_selected=was_sel)
                done_n += 1
            elif name in failed_names:
                card.set_failed(True)
            else:
                card.set_downloaded(False)
        self._toggle_hide_done()
        total = len(self._card_by_name)
        if total:
            self._set_status(
                f"已下 {done_n}/{total}",
                self._done_ratio_color(done_n, total),
            )

    def shutdown(self):
        from utils.qthread_util import stop_qthreads
        stop_qthreads(
            (getattr(self, "_parse_worker", None), getattr(self, "_dl_worker", None)),
            cancel_flag=getattr(self, "_cancel", None),
        )
        self._emit_nav_progress(False)

    def freeze_as_placeholder(self):
        self._is_placeholder = True
        self._auto_dl = False
        self.setEnabled(False)

    # ── 用户习惯 ──────────────────────────────────────────────────────────────

    def export_settings(self) -> dict:
        return {
            "save_path": (self.save_edit.text() or "").strip(),
        }

    def apply_settings(self, d: dict):
        if not isinstance(d, dict):
            return
        path = (d.get("save_path") or "").strip()
        if path:
            self.save_edit.blockSignals(True)
            try:
                self.save_edit.setText(path.replace("\\", "/"))
            finally:
                self.save_edit.blockSignals(False)


class _GalleryHitomiPage(_GalleryPixivPage):
    """hitomi.la：对齐官网 Download 按钮，下载为单个 .zip。"""

    _BATCH_LABEL = "hitomi.la"
    _BATCH_ENGINE_KEY = "hitomi"

    def __init__(self):
        super().__init__()
        self._batch_platform_label = self._BATCH_LABEL
        # hitomi 使用 zip 名防重复；恢复父类里对 pixiv 隐藏的记录版块
        self._record_key = "gallery_hitomi"
        self._confirmed_titles = OrderedDict()
        self._set_record_section_visible(True)
        self._refresh_record_count()
        self._debug_worker = None
        try:
            self.url_edit.setPlaceholderText(
                "粘贴 hitomi.la 图库链接 → 回车解析并打包 zip"
            )
            self._set_status("粘贴 hitomi.la 链接 → 解析并下载 zip")
        except Exception:
            pass
        # 「调试」按钮保留方法，界面隐藏
        self.btn_debug = None
        try:
            self.log_box.clear()
        except Exception:
            pass
        self._log(
            "hitomi.la：输出单个 .zip（官网 Download 同款：本地打包 webp）",
            "ok",
        )
        self._log(
            "说明：官网并无服务端整包 zip，点 Download 也是浏览器内逐张拉图再 JSZip。"
            "完整取证：python tools/hitomi_zip_debug.py <链接>",
            "info",
        )

    def _run_debug(self):
        """后台检测当前输入框 / 剪贴板链接的直链是否正确。"""
        if self._debug_worker and self._debug_worker.isRunning():
            self._log("调试进行中…", "warn")
            return
        text = (self.url_edit.text() or "").strip()
        if not text:
            try:
                text = self._clipboard_text()
            except Exception:
                text = ""
        if not text:
            self._log("请先粘贴 hitomi 链接再点调试", "warn")
            return
        try:
            extract_hitomi_id(text)
        except Exception as e:
            self._log(f"不是有效 hitomi 链接：{e}", "err")
            return
        self._log("开始调试 hitomi 直链…", "info")
        if self.btn_debug is not None:
            self.btn_debug.setEnabled(False)

        w = HitomiDebugWorker(text, sample=8, parent=self)

        def _done(rep):
            if self.btn_debug is not None:
                self.btn_debug.setEnabled(True)
            if not isinstance(rep, dict):
                self._log("调试无结果", "err")
                return
            if rep.get("error") and not rep.get("sample"):
                self._log(f"调试失败：{rep.get('error')}", "err")
            else:
                ok_n = rep.get("ok_n", 0)
                fail_n = rep.get("fail_n", 0)
                gg = rep.get("gg") or {}
                self._log(
                    f"调试结果：成功 {ok_n} · 失败 {fail_n} · "
                    f"m=({gg.get('default_m')}/{gg.get('case_m')}) · b={gg.get('b')}",
                    "ok" if rep.get("ok") else "warn",
                )
                if rep.get("zip_name"):
                    self._log(f"预期 zip 名：{rep.get('zip_name')}", "info")
                if rep.get("report_path"):
                    self._log(f"完整报告：{rep.get('report_path')}", "ok")
            w.deleteLater()
            self._debug_worker = None

        w.done.connect(_done)
        self._debug_worker = w
        w.start()

    def _hitomi_save_dir(self) -> str:
        save_dir = (self.save_edit.text() or "").strip()
        if not save_dir:
            save_dir = os.path.join(
                os.path.expanduser("~/Downloads"), "hitomi.la"
            ).replace("\\", "/")
            try:
                self.save_edit.setText(save_dir)
            except Exception:
                pass
        return save_dir.replace("\\", "/")

    def _gallery_dir(self) -> str:
        # zip 直接落在公共 hitomi.la 目录，不再套一层图集子文件夹
        return self._hitomi_save_dir()

    def _hitomi_zip_path(self) -> str:
        title = (self._info or {}).get("title") or "hitomi"
        return os.path.join(
            self._hitomi_save_dir(),
            f"{_safe_folder_name(title, 'hitomi')}.zip",
        ).replace("\\", "/")

    def _start_flow(self, use_clipboard=True):
        if getattr(self, "_is_placeholder", False):
            return
        text = ""
        if use_clipboard:
            raw = self._clipboard_text()
            try:
                if raw:
                    extract_hitomi_id(raw)
                    text = raw
                    self.url_edit.setText(text)
                    self._log("已从剪贴板读取链接", "ok")
            except Exception:
                text = ""
        if not text:
            text = self.url_edit.text().strip()
        if not text:
            self._log("剪贴板与输入框都没有链接", "warn")
            self._set_status("没有链接", tk("warn"))
            return
        self._auto_dl = True
        self._parse(text)

    def _parse(self, url_text: str):
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("正在解析中…", "warn")
            return
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("正在下载中，请先等待或取消", "warn")
            return
        self._cancel[0] = False
        self._last_download_ok = False
        self._skip_parse_err = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._set_status("解析中…", tk("warn"))
        self._log("开始解析 hitomi.la（官网 Download 同款）…")
        self._clear_name_cards()
        self._show_empty_cards()
        self._info = None
        self._last_failed = []
        self._emit_nav_progress(True, mode="busy")
        self._parse_worker = HitomiParseWorker(
            url_text, self._cancel, known_titles=self._confirmed_titles,
            check_records=not self._bypass_record and not is_forced_retry(self) and _record_skip_enabled(self),
        )
        tag_batch_worker(self, self._parse_worker)
        remember_download(self, url_text)
        self._parse_worker.ok.connect(self._on_parse_ok)
        self._parse_worker.err.connect(self._on_parse_err)
        self._parse_worker.log.connect(self._log)
        self._parse_worker.finished.connect(self._on_parse_finished)
        self._parse_worker.start()

    def _batch_toast_already(self) -> bool:
        """批处理中：把「已下载过」写到常驻气泡第一行末尾。"""
        if getattr(self, "_batch_mode", False) and getattr(self, "_batch_urls", None):
            total = len(self._batch_urls or [])
            if total > 0:
                show_batch_progress_toast(
                    getattr(self, "_batch_platform_label", None)
                    or getattr(self, "_BATCH_LABEL", "") or "",
                    int(getattr(self, "_batch_index", 0) or 0),
                    total,
                    note="已下载过",
                )
                return True
        # 自动下载：图集不在 PageVideo 父链上，直接改常驻气泡状态词
        if set_batch_progress_note("已下载过"):
            return True
        return False

    def _mark_already_downloaded(self, label: str) -> None:
        """命中防重复记录（hitomi：zip 名）。自动下载记成功，批处理计 skip。"""
        self._log("━" * 36, "info")
        self._log(f"📋 已下载记录：{label}", "info")
        self._log("该图集已在下载记录中，跳过重复下载", "ok")
        self._log("━" * 36, "info")
        try:
            self.lbl_hint.setText(f"📋 已下过 · {str(label)[:40]}")
            self.lbl_hint.setStyleSheet(
                "color:%s; font-weight:600; font-size:12px;" % tk("ok")
            )
        except Exception:
            pass
        if not self._batch_toast_already():
            show_cursor_toast("下载", "已下载过", accent="ok")
        self._last_download_ok = True
        self._last_batch_note = "已下载过"
        self._auto_dl = False
        self._set_status("已跳过 · 下载记录中已有", tk("ok"))
        if self._batch_mode:
            self._batch_skip += 1
            self._batch_ok += 1
            self._batch_remove_current_record_line()
            self._batch_schedule_next(1000)
        else:
            self._emit_nav_progress(False)
            self._report_unified_batch_result(True, note="已下载过")

    def _on_parse_finished(self):
        worker = self.sender()
        if worker is not self._parse_worker:
            return
        super()._on_parse_finished()
        title = worker.duplicate_title
        if not title:
            return
        if self._cancel[0]:
            self._on_parse_err("已取消")
            return
        name = _safe_folder_name(title, "hitomi") + ".zip"
        if not _should_skip_by_record(self, name, note_continue=False):
            self._parse(worker.url_text)
            return
        if title != f"hitomi_{worker.gallery_id}":
            self._confirmed_titles[worker.gallery_id] = title
            self._confirmed_titles.move_to_end(worker.gallery_id)
            if len(self._confirmed_titles) > 512:
                self._confirmed_titles.popitem(last=False)
        self._mark_already_downloaded(name)

    def _on_parse_ok(self, info: dict):
        """覆盖 Pixiv 父类：补 hitomi 记录二次校验，再走自动下载流程。"""
        self._info = info
        self._last_failed = []
        self._folder_title_override = None
        title = (info or {}).get("title") or "hitomi"
        zip_name = f"{_safe_folder_name(title, 'hitomi')}.zip"
        if _should_skip_by_record(self, zip_name):
            self._mark_already_downloaded(zip_name)
            return
        # 未命中记录：沿用父类解析成功后的卡片/自动下载逻辑
        super()._on_parse_ok(info)

    def _collect_gallery_conflicts(self, images: list, save_dir: str) -> list:
        """已存在同名 .zip 时提示覆盖。"""
        zip_path = self._hitomi_zip_path()
        try:
            if os.path.isfile(zip_path) and os.path.getsize(zip_path) > 256:
                return [zip_path]
        except Exception:
            pass
        return []

    def _on_dl_ok(self, folder: str):
        if not getattr(self, "_last_download_ok", False):
            self._log("打包未完成，单张已暂存，同一标题再下会接着来", "warn")
            return
        zip_path = folder if str(folder or "").lower().endswith(".zip") else ""
        if not zip_path:
            try:
                zip_path = getattr(self, "_last_zip_path", "") or ""
            except Exception:
                zip_path = ""
        can = getattr(self, "_dup_compare_zip", "") or ""
        self._dup_compare_zip = ""
        kept = zip_path
        if can and zip_path:
            try:
                from utils.download_confirm import dedupe_by_size_after_rename
                kept = dedupe_by_size_after_rename(can, zip_path, log_emit=self._log)
            except Exception:
                log.exception("hitomi 同名 zip 比对失败")
                kept = zip_path
            try:
                same = os.path.normcase(os.path.abspath(kept or "")) == os.path.normcase(
                    os.path.abspath(zip_path)
                )
            except Exception:
                same = kept == zip_path
            if not same:
                self._last_download_ok = True
                self._last_batch_note = "已下载过"
        super()._on_dl_ok(folder)
        _gallery_commit_download_record(self)

    def _on_update_list(self):
        start = self._hitomi_save_dir()
        folder = QFileDialog.getExistingDirectory(self, "选择要扫描的文件夹", start)
        if not folder:
            return
        added = scan_dir_records("gallery_hitomi", folder, mode="zip")
        names = sorted(added) if added else []
        if names:
            self._log(f"已下载：新增 {len(names)} 条记录", "ok")
        else:
            self._log("已下载：未发现新记录", "ok")
        self._refresh_record_count(names)

    def _zip_exists(self) -> bool:
        try:
            p = self._hitomi_zip_path()
            return bool(p and os.path.isfile(p) and os.path.getsize(p) > 256)
        except Exception:
            return False

    def _missing_list(self) -> list:
        # 整包 zip 模型：有 zip 即视为齐全
        if self._zip_exists():
            return []
        return list((self._info or {}).get("images") or [])

    def _refresh_card_states(self, failed_names=None):
        """zip 已存在或下载中 item_done 标记 → 灰卡。"""
        failed_names = set(failed_names or [])
        zip_ok = self._zip_exists()
        done_n = 0
        for name, card in (self._card_by_name or {}).items():
            was_sel = card.is_selected()
            if name in failed_names:
                card.set_failed(True)
            elif zip_ok or card._downloaded:
                card.set_downloaded(True, keep_selected=was_sel and not zip_ok)
                done_n += 1
            else:
                card.set_downloaded(False)
        self._toggle_hide_done()
        total = len(self._card_by_name or {})
        if total:
            if zip_ok:
                self._set_status(
                    f"已打包 zip · {os.path.basename(self._hitomi_zip_path())}",
                    self._done_ratio_color(done_n, total),
                )
            else:
                self._set_status(
                    f"已下 {done_n}/{total}",
                    self._done_ratio_color(done_n, total),
                )

    def _on_dl_detail(self, detail: dict):
        """zip 完成后的总结 + 自动下载结算标志。

        注意：worker 先 emit done_detail 再 emit ok；父类 _on_dl_ok 在
        _dl_summary_set 已 True 时不再改 _last_download_ok。
        此处必须写好成功/失败，否则 finished 结算会误记「败」。
        """
        failed = list(detail.get("failed") or [])
        self._last_failed = failed
        failed_names = [
            (it.get("name") or "") for it in failed if it.get("name")
        ]
        self._refresh_card_states(failed_names=failed_names)
        ok_n = int(detail.get("ok_n") or 0)
        fail_n = int(detail.get("fail_n") or 0)
        skip_n = int(detail.get("skip_n") or 0)
        raw_zip = (detail.get("zip_path") or "").strip()
        zip_path = raw_zip.replace("\\", "/")
        if not zip_path and fail_n == 0 and ok_n > 0:
            real = self._hitomi_zip_path()
            try:
                if real and os.path.isfile(real) and os.path.getsize(real) > 256:
                    zip_path = real.replace("\\", "/")
            except Exception:
                pass
        self._last_zip_path = zip_path
        # 校验：有 zip 且至少成功/跳过一项；有失败就留着记录，下次接着下
        pure_skip = (
            fail_n == 0
            and skip_n > 0
            and ok_n > 0
            and skip_n >= ok_n
            and bool(zip_path)
        )
        validated = fail_n == 0 and (ok_n + skip_n) > 0 and bool(zip_path)
        self._last_download_ok = bool(validated)
        if pure_skip:
            self._last_batch_note = "已下载过"
        else:
            self._last_batch_note = "成功" if validated else "失败"

        if fail_n and not zip_path:
            summary = f"未下完：成功 {ok_n} · 失败 {fail_n} · 已暂存，下次接着下"
            color = tk("warn")
        elif fail_n:
            summary = f"打包完成：成功 {ok_n} · 失败 {fail_n}"
            color = tk("warn")
        elif pure_skip:
            summary = f"已有 zip，已跳过 · {os.path.basename(zip_path)}"
            color = tk("ok")
        else:
            summary = f"打包完成：{ok_n} 张 → {os.path.basename(zip_path or '')}"
            color = tk("ok")
        self._dl_summary_set = True
        self._set_status(summary, color)
        self._log(summary, "ok" if fail_n == 0 else "warn")
        if zip_path:
            self._log(f"zip 路径：{zip_path}", "ok")

    def _start_download(
        self, images: list, *, skip_existing: bool = True, mode: str = "download", retries: int = 3
    ):
        if self._dl_worker and self._dl_worker.isRunning():
            return
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("解析尚未结束", "warn")
            return
        if not images:
            report_download_failure(self)
            self._log("没有可下载的项目", "warn")
            return
        # 整包 zip：始终用解析得到的完整列表（选中部分也打同一 zip，保证完整图集）
        full = list((self._info or {}).get("images") or images)
        if not full:
            full = list(images)
        save_dir = self._hitomi_save_dir()
        title = (self._info or {}).get("title") or "hitomi"
        zip_name = f"{_safe_folder_name(title, 'hitomi')}.zip"
        if _should_skip_by_record(self, zip_name):
            self._mark_already_downloaded(zip_name)
            return
        # 与抖音相同：不弹窗。同名 zip 先加序号打包，下完比对实际内容。
        # 有未完成暂存时不改名，否则接着下会写进另一个目录。
        skip_existing = False
        self._dup_compare_zip = ""
        part_n = _hitomi_part_count(_hitomi_part_dir(save_dir, title))
        if part_n > 0:
            self._log(f"上次没下完，已有 {part_n} 张，接着打包", "ok")
        else:
            try:
                from utils.download_confirm import next_numbered_file
                canonical = os.path.join(save_dir, zip_name)
                if os.path.isfile(canonical):
                    new_zip = next_numbered_file(canonical)
                    title = os.path.splitext(os.path.basename(new_zip))[0]
                    self._dup_compare_zip = canonical
                    self._log(
                        f"同名 zip 已存在 → 改存为 {os.path.basename(new_zip)}，"
                        "完成后比对文件内容，相同才去重",
                        "blue",
                    )
            except Exception as e:
                self._log(f"同名预检异常（已忽略）：{e}", "warn")
        self._cancel[0] = False
        self._dl_summary_set = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._set_status("准备打包 zip…", self._progress_gradient_color(0))
        self._emit_nav_progress(True, 0, mode="progress")
        # 官网 throttle 约 1s；页内间隔 0 时仍给 200ms 底限，避免打爆 CDN
        delay = self._delay_ms()
        if delay <= 0:
            delay = 200
        self._dl_worker = HitomiZipDownloadWorker(
            images=full,
            save_dir=save_dir,
            title=title,
            delay_ms=delay,
            skip_existing=skip_existing,
            cancel_flag=self._cancel,
            retries=retries,
            mode=mode,
        )
        tag_batch_worker(self, self._dl_worker)
        self._dl_worker.progress.connect(self._on_dl_progress)
        self._dl_worker.ok.connect(self._on_dl_ok)
        self._dl_worker.err.connect(self._on_dl_err)
        self._dl_worker.log.connect(self._log)
        self._dl_worker.done_detail.connect(self._on_dl_detail)
        self._dl_worker.item_done.connect(self._on_item_done)
        self._dl_worker.finished_clean.connect(self._on_dl_finished)
        self._dl_worker.start()

    def export_settings(self) -> dict:
        return {
            "save_path": (self.save_edit.text() or "").strip(),
            "check_records": _record_skip_enabled(self),
        }

    def apply_settings(self, d: dict):
        if not isinstance(d, dict):
            return
        path = (d.get("save_path") or "").strip()
        if path:
            self.save_edit.blockSignals(True)
            try:
                self.save_edit.setText(path.replace("\\", "/"))
            finally:
                self.save_edit.blockSignals(False)
            scan_dir_records("gallery_hitomi", path, mode="zip")
        if "check_records" in d:
            _gallery_set_record_skip(self, bool(d.get("check_records")))


class _GalleryNhentaiPage(_GalleryHitomiPage):
    """nhentai.net：解析 /g/数字/，逐张拉图后打成一个 .zip。"""

    _BATCH_LABEL = "nhentai.net"
    _BATCH_ENGINE_KEY = "nhentai"

    def __init__(self):
        super().__init__()
        self._batch_platform_label = self._BATCH_LABEL
        self._record_key = "gallery_nhentai"
        self._confirmed_titles = OrderedDict()
        self._set_record_section_visible(True)
        self._refresh_record_count()
        try:
            self.url_edit.setPlaceholderText(
                "粘贴 nhentai.net/g/数字/ 链接 → 回车解析并打包 zip"
            )
            self._set_status("粘贴 nhentai.net 链接 → 解析并下载 zip")
        except Exception:
            pass
        try:
            self.log_box.clear()
        except Exception:
            pass
        self._log("nhentai.net：输出单个 .zip", "ok")

    def _nhentai_save_dir(self) -> str:
        save_dir = (self.save_edit.text() or "").strip()
        if not save_dir:
            save_dir = os.path.join(
                os.path.expanduser("~/Downloads"), "nhentai.net"
            ).replace("\\", "/")
            try:
                self.save_edit.setText(save_dir)
            except Exception:
                pass
        return save_dir.replace("\\", "/")

    def _hitomi_save_dir(self) -> str:
        return self._nhentai_save_dir()

    def _gallery_dir(self) -> str:
        return self._nhentai_save_dir()

    def _hitomi_zip_path(self) -> str:
        title = (self._info or {}).get("title") or "nhentai"
        return os.path.join(
            self._nhentai_save_dir(),
            f"{_safe_folder_name(title, 'nhentai')}.zip",
        ).replace("\\", "/")

    def _start_flow(self, use_clipboard=True):
        if getattr(self, "_is_placeholder", False):
            return
        text = ""
        if use_clipboard:
            raw = self._clipboard_text()
            try:
                if raw:
                    extract_nhentai_id(raw)
                    text = raw
                    self.url_edit.setText(text)
                    self._log("已从剪贴板读取链接", "ok")
            except Exception:
                text = ""
        if not text:
            text = self.url_edit.text().strip()
        if not text:
            self._log("剪贴板与输入框都没有链接", "warn")
            self._set_status("没有链接", tk("warn"))
            return
        self._auto_dl = True
        self._parse(text)

    def _parse(self, url_text: str):
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("正在解析中…", "warn")
            return
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("正在下载中，请先等待或取消", "warn")
            return
        self._cancel[0] = False
        self._last_download_ok = False
        self._skip_parse_err = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._set_status("解析中…", tk("warn"))
        self._log("开始解析 nhentai.net …")
        self._clear_name_cards()
        self._show_empty_cards()
        self._info = None
        self._last_failed = []
        self._emit_nav_progress(True, mode="busy")
        self._parse_worker = NhentaiParseWorker(
            url_text, self._cancel, known_titles=self._confirmed_titles,
            check_records=not self._bypass_record and not is_forced_retry(self) and _record_skip_enabled(self),
        )
        tag_batch_worker(self, self._parse_worker)
        remember_download(self, url_text)
        self._parse_worker.ok.connect(self._on_parse_ok)
        self._parse_worker.err.connect(self._on_parse_err)
        self._parse_worker.log.connect(self._log)
        self._parse_worker.finished.connect(self._on_parse_finished)
        self._parse_worker.start()

    def _on_parse_finished(self):
        worker = self.sender()
        if worker is not self._parse_worker:
            return
        _GalleryPixivPage._on_parse_finished(self)
        title = worker.duplicate_title
        if not title:
            return
        if self._cancel[0]:
            self._on_parse_err("已取消")
            return
        name = _safe_folder_name(title, "nhentai") + ".zip"
        if not _should_skip_by_record(self, name, note_continue=False):
            self._parse(worker.url_text)
            return
        if title != f"nhentai_{worker.gallery_id}":
            self._confirmed_titles[worker.gallery_id] = title
            self._confirmed_titles.move_to_end(worker.gallery_id)
            if len(self._confirmed_titles) > 512:
                self._confirmed_titles.popitem(last=False)
        self._mark_already_downloaded(name)

    def _on_parse_ok(self, info: dict):
        self._info = info
        self._last_failed = []
        self._folder_title_override = None
        title = (info or {}).get("title") or "nhentai"
        zip_name = f"{_safe_folder_name(title, 'nhentai')}.zip"
        if _should_skip_by_record(self, zip_name):
            self._mark_already_downloaded(zip_name)
            return
        _GalleryPixivPage._on_parse_ok(self, info)

    def _on_update_list(self):
        start = self._nhentai_save_dir()
        folder = QFileDialog.getExistingDirectory(self, "选择要扫描的文件夹", start)
        if not folder:
            return
        added = scan_dir_records("gallery_nhentai", folder, mode="zip")
        names = sorted(added) if added else []
        if names:
            self._log(f"已下载：新增 {len(names)} 条记录", "ok")
        else:
            self._log("已下载：未发现新记录", "ok")
        self._refresh_record_count(names)

    def _start_download(
        self, images: list, *, skip_existing: bool = True, mode: str = "download", retries: int = 3
    ):
        if self._dl_worker and self._dl_worker.isRunning():
            return
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("解析尚未结束", "warn")
            return
        if not images:
            report_download_failure(self)
            self._log("没有可下载的项目", "warn")
            return
        full = list((self._info or {}).get("images") or images)
        if not full:
            full = list(images)
        save_dir = self._nhentai_save_dir()
        title = (self._info or {}).get("title") or "nhentai"
        zip_name = f"{_safe_folder_name(title, 'nhentai')}.zip"
        if _should_skip_by_record(self, zip_name):
            self._mark_already_downloaded(zip_name)
            return
        skip_existing = False
        self._dup_compare_zip = ""
        part_n = _hitomi_part_count(_hitomi_part_dir(save_dir, title, "nhentai"))
        if part_n > 0:
            self._log(f"上次没下完，已有 {part_n} 张，接着打包", "ok")
        else:
            try:
                from utils.download_confirm import next_numbered_file
                canonical = os.path.join(save_dir, zip_name)
                if os.path.isfile(canonical):
                    new_zip = next_numbered_file(canonical)
                    title = os.path.splitext(os.path.basename(new_zip))[0]
                    self._dup_compare_zip = canonical
                    self._log(
                        f"同名 zip 已存在 → 改存为 {os.path.basename(new_zip)}，"
                        "完成后比对文件内容，相同才去重",
                        "blue",
                    )
            except Exception as e:
                self._log(f"同名预检异常（已忽略）：{e}", "warn")
        self._cancel[0] = False
        self._dl_summary_set = False
        self.btn_sel_dl.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._set_status("准备打包 zip…", self._progress_gradient_color(0))
        self._emit_nav_progress(True, 0, mode="progress")
        delay = self._delay_ms()
        if delay <= 0:
            delay = 200
        self._dl_worker = HitomiZipDownloadWorker(
            images=full,
            save_dir=save_dir,
            title=title,
            delay_ms=delay,
            skip_existing=skip_existing,
            cancel_flag=self._cancel,
            retries=retries,
            mode=mode,
            refresh_gg=False,
            part_tag="nhentai",
            name_fallback="nhentai",
        )
        tag_batch_worker(self, self._dl_worker)
        self._dl_worker.progress.connect(self._on_dl_progress)
        self._dl_worker.ok.connect(self._on_dl_ok)
        self._dl_worker.err.connect(self._on_dl_err)
        self._dl_worker.log.connect(self._log)
        self._dl_worker.done_detail.connect(self._on_dl_detail)
        self._dl_worker.item_done.connect(self._on_item_done)
        self._dl_worker.finished_clean.connect(self._on_dl_finished)
        self._dl_worker.start()

    def export_settings(self) -> dict:
        return {
            "save_path": (self.save_edit.text() or "").strip(),
            "check_records": _record_skip_enabled(self),
        }

    def apply_settings(self, d: dict):
        if not isinstance(d, dict):
            return
        path = (d.get("save_path") or "").strip()
        if path:
            self.save_edit.blockSignals(True)
            try:
                self.save_edit.setText(path.replace("\\", "/"))
            finally:
                self.save_edit.blockSignals(False)
            scan_dir_records("gallery_nhentai", path, mode="zip")
        if "check_records" in d:
            _gallery_set_record_skip(self, bool(d.get("check_records")))


def _paint_hitomi_icon(size: int = 20, selected: bool = True, dark: bool = True) -> QIcon:
    """hitomi.la 分页徽章：心形简标，青绿系区分 EH/Pixiv。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    s = float(size)
    if selected:
        pen_c = QColor("#F472B6") if dark else QColor("#DB2777")
        fill_c = QColor(pen_c)
        fill_c.setAlpha(40 if dark else 50)
    else:
        pen_c = QColor("#6b7280") if dark else QColor("#9aa3af")
        pen_c.setAlpha(160)
        fill_c = QColor(pen_c)
        fill_c.setAlpha(18)
    p.setPen(QPen(pen_c, max(1.1, s * 0.07)))
    p.setBrush(QBrush(fill_c))
    # 简化心形：两圆 + 三角
    r = s * 0.22
    p.drawEllipse(QPointF(s * 0.35, s * 0.38), r, r)
    p.drawEllipse(QPointF(s * 0.65, s * 0.38), r, r)
    from PyQt5.QtGui import QPolygonF
    poly = QPolygonF([
        QPointF(s * 0.16, s * 0.42),
        QPointF(s * 0.84, s * 0.42),
        QPointF(s * 0.50, s * 0.88),
    ])
    p.drawPolygon(poly)
    p.end()
    return QIcon(pm)


# 藏起来的图集流程。可见页是 e-hentai，这几条只借用它的日志和卡片。
_GALLERY_MIRROR_KEYS = ("pixiv", "hitomi", "nhentai")


class PageGallery(ThemedTabPage):
    """图集下载：界面是原来的 e-hentai.org。

    pixiv、hitomi.la、nhentai.net 仍用各自的页面对象解析和下载，控件画在这一页上。
    """

    # 侧栏「图集下载」下 2px 进度线（汇总各子页）
    nav_progress = pyqtSignal(bool, int, str)

    # ===== 窗口高度 BUG 防护（与截图/速存/时区汇率页同一套路）=====
    # FlowLayout / wordWrap 会让整页 hasHeightForWidth()=True，Qt 拖窗口时抬高推荐高度。
    # 切断整页 HFW；内部滚动/换行照常。
    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        sh = super().sizeHint()
        if not sh.isValid() or sh.height() <= 0:
            return QSize(0, 0)
        cap = 700
        if int(sh.height()) > cap:
            return QSize(sh.width(), cap)
        return sh

    def __init__(self):
        super().__init__()
        apply_transparent_surface(self, "PageGallery")
        self.setStyleSheet(
            fmt(TAB_QSS + VIDEO_TAB_QSS)
            + "\n#PageGallery{background:transparent;border:none;}"
        )
        # 各子页最近一次进度；任一活跃则侧栏显示，都闲时隐藏
        self._nav_sources = {
            "eh": (False, 0, ""),
            "pixiv": (False, 0, ""),
            "hitomi": (False, 0, ""),
            "nhentai": (False, 0, ""),
        }

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # 页签没了。数字仍按这四个键收下，不画在这一页上。
        self.tabs = None
        self.page_eh = _GalleryEHentaiPage()
        _apply_gallery_tab_bg(self.page_eh, "TabGalleryEH")
        self.page_pixiv = _GalleryPixivPage()
        _apply_gallery_tab_bg(self.page_pixiv, "TabGalleryPixiv")
        self.page_hitomi = _GalleryHitomiPage()
        _apply_gallery_tab_bg(self.page_hitomi, "TabGalleryHitomi")
        self.page_nhentai = _GalleryNhentaiPage()
        _apply_gallery_tab_bg(self.page_nhentai, "TabGalleryNhentai")
        self.page_pixiv.setParent(self)
        self.page_pixiv.hide()
        self.page_hitomi.setParent(self)
        self.page_hitomi.hide()
        self.page_nhentai.setParent(self)
        self.page_nhentai.hide()
        try:
            self.page_eh.url_edit.setPlaceholderText(
                "粘贴 e-hentai.org / pixiv / hitomi.la / nhentai.net 链接 → 回车自动解析下载"
            )
        except Exception:
            pass
        root.addWidget(self.page_eh, 1)

        self._pre_dl_tab_specs = (
            ("ehentai", "e-hentai.org"),
            ("pixiv", "pixiv"),
            ("hitomi", "hitomi.la"),
            ("nhentai", "nhentai.net"),
        )
        self._pre_dl_counts = {k: 0 for k, _ in self._pre_dl_tab_specs}
        self._pre_dl_badge_host = None
        self._engine_key = "eh"

        # 下载间隔放在状态行右侧。原来画在页签角上。
        hint_row = getattr(self.page_eh, "_hint_row", None)
        lbl_delay = QLabel("间隔")
        lbl_delay.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.spin_delay = QDoubleSpinBox()
        self.spin_delay.setObjectName("GalleryDelaySpin")
        self.spin_delay.setDecimals(1)
        self.spin_delay.setRange(_DELAY_SEC_MIN, _DELAY_SEC_MAX)
        self.spin_delay.setSingleStep(0.1)
        self.spin_delay.setKeyboardTracking(False)
        self.spin_delay.setAlignment(Qt.AlignCenter)
        self.spin_delay.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.spin_delay.setCorrectionMode(QAbstractSpinBox.CorrectToNearestValue)
        self.spin_delay.setFixedHeight(int(COMBO_H))
        fm = self.spin_delay.fontMetrics()
        try:
            num_w = int(fm.horizontalAdvance("3.0"))
        except AttributeError:
            num_w = int(fm.width("3.0"))
        self.spin_delay.setFixedWidth(max(16, max(36, num_w + 8) - 20))
        self.spin_delay.setToolTip(
            "e-hentai 每张间隔（秒，0～3）。Pixiv 不等待。hitomi 和 nhentai 至少 0.2 秒，并沿用这个数。"
        )
        _style_delay_spin(self.spin_delay)
        self._set_delay_ms(_sec_to_ms(_DELAY_DEFAULT_SEC))
        lbl_sec = QLabel("秒")
        lbl_sec.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if hint_row is not None:
            hint_row.addWidget(lbl_delay, 0, Qt.AlignVCenter)
            hint_row.addWidget(self.spin_delay, 0, Qt.AlignVCenter)
            hint_row.addWidget(lbl_sec, 0, Qt.AlignVCenter)

        self.page_eh._gallery_delay_fn = self._delay_ms
        self.page_pixiv._gallery_delay_fn = lambda: 0
        self.page_hitomi._gallery_delay_fn = self._hitomi_delay_ms
        self.page_nhentai._gallery_delay_fn = self._hitomi_delay_ms
        self._attach_visible_mirror(self.page_pixiv, "pixiv")
        self._attach_visible_mirror(self.page_hitomi, "hitomi")
        self._attach_visible_mirror(self.page_nhentai, "nhentai")
        self._rewire_visible_actions()

        try:
            self.page_eh.nav_progress.connect(
                lambda a, p, c: self._on_child_nav_progress("eh", a, p, c)
            )
            self.page_pixiv.nav_progress.connect(
                lambda a, p, c: self._on_child_nav_progress("pixiv", a, p, c)
            )
            self.page_hitomi.nav_progress.connect(
                lambda a, p, c: self._on_child_nav_progress("hitomi", a, p, c)
            )
            self.page_nhentai.nav_progress.connect(
                lambda a, p, c: self._on_child_nav_progress("nhentai", a, p, c)
            )
        except Exception:
            pass


    def _attach_visible_mirror(self, page, key: str):
        """隐藏页的日志和状态抄到当前这一页。解析和下载仍在原来的页面对象里跑。"""
        if page is None or page is getattr(self, "page_eh", None):
            return
        if getattr(page, "_visible_mirror_on", False):
            return
        page._visible_mirror_on = True
        orig_log = page._log
        orig_status = page._set_status
        orig_relayout = page._relayout_name_cards

        def _log(msg, level="info", _orig=orig_log):
            try:
                _orig(msg, level)
            except Exception:
                pass
            vis = getattr(self, "page_eh", None)
            if vis is None:
                return
            try:
                vis._log(msg, level)
            except Exception:
                pass

        def _set_status(text, color=None, _orig=orig_status, _key=key):
            try:
                _orig(text, color)
            except Exception:
                pass
            if getattr(self, "_engine_key", "") != _key:
                return
            vis = getattr(self, "page_eh", None)
            if vis is None:
                return
            try:
                vis._set_status(text, color)
            except Exception:
                pass

        def _relayout(*args, _orig=orig_relayout, _key=key, **kwargs):
            try:
                _orig(*args, **kwargs)
            except Exception:
                pass
            if getattr(self, "_engine_key", "") != _key:
                return
            vis = getattr(self, "page_eh", None)
            if vis is None:
                return
            try:
                vis._relayout_name_cards()
            except Exception:
                pass

        page._log = _log
        page._set_status = _set_status
        page._relayout_name_cards = _relayout
        self._attach_visible_buttons(page, key)
        self._bind_visible_flow(page, key)

    def _attach_visible_buttons(self, page, key: str):
        """隐藏页去改「选中下载 / 取消」时，同步到当前这一页。"""
        if page is None or getattr(page, "_visible_buttons_on", False):
            return
        page._visible_buttons_on = True
        vis = getattr(self, "page_eh", None)
        if vis is None:
            return
        for attr in ("btn_sel_dl", "btn_cancel"):
            src = getattr(page, attr, None)
            dst = getattr(vis, attr, None)
            if src is None or dst is None:
                continue
            orig = src.setEnabled

            def _set(on, _orig=orig, _dst=dst, _key=key):
                _orig(bool(on))
                if getattr(self, "_engine_key", "") != _key:
                    return
                try:
                    _dst.setEnabled(bool(on))
                except Exception:
                    pass

            src.setEnabled = _set

    def _bind_visible_flow(self, page, key: str):
        """粘贴、批处理、预下载，只要这条流程开跑，这一页的上半部分就跟着它。"""
        if page is None or getattr(page, "_visible_flow_bound", False):
            return
        page._visible_flow_bound = True
        orig = page._start_flow

        def _start_flow(use_clipboard=True, _orig=orig, _key=key, _page=page):
            try:
                self._use_engine(_key)
            except Exception:
                log.exception("挂接图集页失败")
            try:
                return _orig(use_clipboard)
            finally:
                if getattr(self, "_engine_key", "") == _key:
                    self._mirror_engine_url(_page)

        page._start_flow = _start_flow

    def _mirror_engine_url(self, page):
        vis = getattr(self, "page_eh", None)
        if page is None or vis is None or page is vis:
            return
        try:
            box = getattr(page, "url_edit", None)
            text = (box.text() or "").strip() if box is not None else ""
            if text and hasattr(vis, "url_edit"):
                vis.url_edit.setText(text)
        except Exception:
            pass

    def _page_for_engine(self, key: str):
        if key == "pixiv":
            return getattr(self, "page_pixiv", None)
        if key == "hitomi":
            return getattr(self, "page_hitomi", None)
        if key == "nhentai":
            return getattr(self, "page_nhentai", None)
        return getattr(self, "page_eh", None)

    def _use_engine(self, key: str):
        """当前这条流程的图源卡画到可见的「图源列表」里。"""
        key = key or "eh"
        prev = getattr(self, "_engine_key", "") or "eh"
        if prev != key:
            self._wipe_visible_strip()
            self._release_visible_media(self._page_for_engine(prev))
        self._engine_key = key
        if key in _GALLERY_MIRROR_KEYS:
            page = self._page_for_engine(key)
            self._borrow_visible_media(page)
            self._sync_engine_buttons(page)
            self._sync_hide_done(page)

    def _borrow_visible_media(self, page):
        vis = getattr(self, "page_eh", None)
        if page is None or vis is None or page is vis:
            return
        lay = getattr(vis, "_card_layout", None)
        if lay is None:
            return
        if not hasattr(page, "_own_card_layout"):
            page._own_card_layout = page._card_layout
        page._card_layout = lay

    def _release_visible_media(self, page):
        if page is None or page is getattr(self, "page_eh", None):
            return
        own = getattr(page, "_own_card_layout", None)
        if own is not None:
            page._card_layout = own
        page._name_cards = []
        page._card_by_name = {}

    def _wipe_visible_strip(self):
        """换一条流程时清掉可见图源列表，避免上一套的卡片留在这一页。"""
        vis = getattr(self, "page_eh", None)
        lay = getattr(vis, "_card_layout", None) if vis is not None else None
        if lay is None:
            return
        while lay.count():
            item = lay.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is None:
                continue
            try:
                widget.setParent(None)
                widget.deleteLater()
            except Exception:
                pass
        vis._name_cards = []
        vis._card_by_name = {}
        vis._empty_hint = None
        try:
            vis._relayout_name_cards()
        except Exception:
            pass

    def _sync_engine_buttons(self, page):
        vis = getattr(self, "page_eh", None)
        if page is None or vis is None or page is vis:
            return
        if getattr(self, "_engine_key", "") not in _GALLERY_MIRROR_KEYS:
            return
        for attr in ("btn_sel_dl", "btn_cancel"):
            src = getattr(page, attr, None)
            dst = getattr(vis, attr, None)
            if src is None or dst is None:
                continue
            try:
                dst.setEnabled(src.isEnabled())
            except Exception:
                pass

    def _sync_hide_done(self, page):
        vis = getattr(self, "page_eh", None)
        if page is None or vis is None or page is vis:
            return
        src = getattr(vis, "chk_hide_done", None)
        dst = getattr(page, "chk_hide_done", None)
        if src is None or dst is None:
            return
        try:
            dst.blockSignals(True)
            dst.setChecked(src.isChecked())
        except Exception:
            pass
        finally:
            try:
                dst.blockSignals(False)
            except Exception:
                pass

    def _rewire_visible_actions(self):
        """这一页上的选中下载、打开目录、隐藏完成，交给正在跑的那条流程。"""
        vis = getattr(self, "page_eh", None)
        if vis is None:
            return
        for attr, name in (
            ("btn_sel_dl", "_download_selected"),
            ("btn_open_dir", "_open_save_dir"),
        ):
            btn = getattr(vis, attr, None)
            if btn is None:
                continue
            try:
                btn.clicked.disconnect()
            except Exception:
                pass
            btn.clicked.connect(lambda _=False, n=name: self._media_action(n))
        box = getattr(vis, "chk_hide_done", None)
        if box is not None:
            try:
                box.toggled.disconnect()
            except Exception:
                pass
            box.toggled.connect(self._on_hide_done)
        btn_cancel = getattr(vis, "btn_cancel", None)
        if btn_cancel is not None:
            btn_cancel.clicked.connect(self._cancel_visible_engine)

    def _media_action(self, name: str):
        page = self._page_for_engine(getattr(self, "_engine_key", "") or "eh")
        fn = getattr(page, name, None) if page is not None else None
        if not callable(fn):
            return
        try:
            fn()
        except Exception:
            log.exception("图集操作失败 action=%s", name)

    def _on_hide_done(self, on: bool):
        page = self._page_for_engine(getattr(self, "_engine_key", "") or "eh")
        if page is None:
            return
        if page is not getattr(self, "page_eh", None):
            box = getattr(page, "chk_hide_done", None)
            if box is not None:
                try:
                    box.blockSignals(True)
                    box.setChecked(bool(on))
                finally:
                    box.blockSignals(False)
        fn = getattr(page, "_toggle_hide_done", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                log.exception("切换隐藏完成失败")

    def _cancel_visible_engine(self, *_):
        """这一页的取消按钮，同时停掉正在跑的 pixiv / hitomi。"""
        key = getattr(self, "_engine_key", "") or ""
        if key not in _GALLERY_MIRROR_KEYS:
            return
        page = self._page_for_engine(key)
        if page is None:
            return
        flag = getattr(page, "_cancel", None)
        if isinstance(flag, list) and flag:
            flag[0] = True
        btn = getattr(page, "btn_cancel", None)
        if btn is not None:
            try:
                btn.clicked.emit(False)
            except Exception:
                pass

    def handoff_to_pixiv(self, link_text: str, auto_start: bool = True):
        """把链接交给 pixiv。页面藏着，日志和卡片写在当前这一页。"""
        self._arm_engine("pixiv", getattr(self, "page_pixiv", None), link_text, auto_start)

    def handoff_to_hitomi(self, link_text: str, auto_start: bool = True):
        """把链接交给 hitomi.la。页面藏着，日志和卡片写在当前这一页。"""
        self._arm_engine("hitomi", getattr(self, "page_hitomi", None), link_text, auto_start)

    def handoff_to_nhentai(self, link_text: str, auto_start: bool = True):
        """把链接交给 nhentai.net。页面藏着，日志和卡片写在当前这一页。"""
        self._arm_engine("nhentai", getattr(self, "page_nhentai", None), link_text, auto_start)

    def _arm_engine(self, key: str, page, link_text: str, auto_start: bool):
        if page is None:
            return
        if key in _GALLERY_MIRROR_KEYS:
            self._attach_visible_mirror(page, key)
        self._use_engine(key)
        text = (link_text or "").strip()
        if text and hasattr(page, "url_edit"):
            page.url_edit.setText(text)
        vis = getattr(self, "page_eh", None)
        if vis is not None and page is not vis and text and hasattr(vis, "url_edit"):
            try:
                vis.url_edit.setText(text)
            except Exception:
                pass
        if auto_start and text and hasattr(page, "_start_flow"):
            QTimer.singleShot(0, lambda p=page: p._start_flow(False))

    def _mirror_engine_line(self, source: str, active: bool, pct: int, color: str):
        """pixiv / hitomi 的细进度线画在当前可见的输入框下面。"""
        if source not in _GALLERY_MIRROR_KEYS:
            return
        if getattr(self, "_engine_key", "") != source:
            return
        vis = getattr(self, "page_eh", None)
        if vis is None:
            return
        line = getattr(vis, "_dl_progress_line", None)
        btn = getattr(vis, "btn_cancel", None)
        if not active:
            if line is not None:
                try:
                    line.hide_line()
                except Exception:
                    pass
            if btn is not None:
                try:
                    btn.setEnabled(False)
                except Exception:
                    pass
            return
        if btn is not None:
            try:
                btn.setEnabled(True)
            except Exception:
                pass
        if line is None:
            return
        try:
            if int(pct) < 0:
                line.set_busy(True)
            else:
                line.set_progress(int(pct), color or "")
        except Exception:
            pass

    def _install_record_skip_tab_slots(self):
        """e-hentai / hitomi 页签原图标位：正方形「防」开关（对齐侧栏「预」）。"""
        from ui_main import SidePreDlSlot

        bar = self.tabs.tabBar() if self.tabs is not None else None
        if bar is None:
            return
        for index, page in (
            (0, getattr(self, "page_eh", None)),
            (2, getattr(self, "page_hitomi", None)),
        ):
            if page is None:
                continue
            try:
                sw = SidePreDlSlot(
                    parent=bar, glyph="防", on_color=_RECORD_SKIP_YELLOW,
                )
                sw.setChecked(True)
                sw.setToolTip(_RECORD_SKIP_TIP)
                sw.clicked.connect(
                    lambda _=False, p=page, src=sw: _gallery_on_record_skip_toggled(p, src)
                )
                page.sw_record_skip = sw
                bar.setTabButton(index, QTabBar.LeftSide, sw)
                sw.bind_owner_tab(bar, index)
                bar_sw = getattr(page, "sw_record_skip_bar", None)
                if bar_sw is not None:
                    bar_sw.setChecked(True)
            except Exception:
                log.exception("安装图集页签防重开关失败 index=%s", index)
                page.sw_record_skip = None
        refresh = getattr(bar, "_refresh_tab_layout", None)
        if callable(refresh):
            QTimer.singleShot(0, refresh)
        else:
            place = getattr(bar, "_place_left_buttons", None)
            if callable(place):
                QTimer.singleShot(0, place)

    def _install_pre_dl_tab_badges(self):
        """页签右侧内边距叠数字角标（不占按钮位）。超过两位时该页签加数字宽。"""
        from ui_main import TabPreDlBadgeHost

        if getattr(self, "tabs", None) is None:
            return None
        return TabPreDlBadgeHost(
            self.tabs, getattr(self, "_pre_dl_tab_specs", ()), parent=self
        )

    def set_pre_dl_counts(self, counts: dict):
        """子页页签右侧显示预下载条数；0 条隐藏。到三位数起该页签加一格数字宽。"""
        counts = counts or {}
        for key, _base in getattr(self, "_pre_dl_tab_specs", ()):
            try:
                n = max(0, int(counts.get(key, 0) or 0))
            except (TypeError, ValueError):
                n = 0
            self._pre_dl_counts[key] = n
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None:
            host.set_counts(self._pre_dl_counts)

    def set_batch_counts(self, counts: dict):
        """子页页签显示批处理剩余「批N」；0 条隐藏。"""
        counts = counts or {}
        data = {}
        for key, _base in getattr(self, "_pre_dl_tab_specs", ()):
            try:
                n = max(0, int(counts.get(key, 0) or 0))
            except (TypeError, ValueError):
                n = 0
            data[key] = n
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None and hasattr(host, "set_batch_counts"):
            host.set_batch_counts(data)

    def _apply_pre_dl_tab_texts(self):
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None:
            host.set_counts(getattr(self, "_pre_dl_counts", {}))

    def _refresh_tab_deco(self):
        """内层页签已去掉。没有页签时不做装饰。"""
        if getattr(self, "tabs", None) is None:
            return
        dark = bool(theme.is_dark)
        idx = self.tabs.currentIndex()
        self.tabs.setTabIcon(1, _paint_pixiv_icon(20, selected=(idx == 1), dark=dark))

        first = "true" if idx == 0 else "false"
        self.tabs.setProperty("firstSelected", first)
        st = self.tabs.style()
        if st is not None:
            st.unpolish(self.tabs)
            st.polish(self.tabs)
        self.tabs.update()
        bar = self.tabs.tabBar()
        place = getattr(bar, "_place_left_buttons", None) if bar is not None else None
        if callable(place):
            place()
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None:
            host.reposition()

    def _on_child_nav_progress(self, source: str, active: bool, pct: int, color: str):
        """汇总各子页：当前有任务的子页驱动侧栏线；都空闲则隐藏。"""
        self._mirror_engine_line(
            source, bool(active), int(pct if pct is not None else 0), color or ""
        )
        self._nav_sources[source] = (bool(active), int(pct if pct is not None else 0), color or "")
        if active:
            try:
                self.nav_progress.emit(True, int(pct if pct is not None else 0), color or "")
            except Exception:
                pass
            return
        for key, (oa, op, oc) in self._nav_sources.items():
            if key == source:
                continue
            if oa:
                try:
                    self.nav_progress.emit(True, op, oc)
                except Exception:
                    pass
                return
        try:
            self.nav_progress.emit(False, 0, "")
        except Exception:
            pass

    def shutdown(self):
        """主窗口关窗：停各子页 worker。"""
        for p in (
            getattr(self, "page_eh", None),
            getattr(self, "page_pixiv", None),
            getattr(self, "page_hitomi", None),
            getattr(self, "page_nhentai", None),
        ):
            if p is not None and hasattr(p, "shutdown"):
                try:
                    p.shutdown()
                except Exception:
                    pass
        self.nav_progress.emit(False, 0, "")

    def refresh_theme(self, *_):
        self.setStyleSheet(
            fmt(TAB_QSS + VIDEO_TAB_QSS)
            + "\n#PageGallery{background:transparent;border:none;}"
        )
        if hasattr(self.page_eh, "refresh_theme"):
            self.page_eh.refresh_theme()
        if hasattr(self.page_pixiv, "refresh_theme"):
            self.page_pixiv.refresh_theme()
        if hasattr(self, "page_hitomi") and hasattr(self.page_hitomi, "refresh_theme"):
            self.page_hitomi.refresh_theme()
        if hasattr(self, "page_nhentai") and hasattr(self.page_nhentai, "refresh_theme"):
            self.page_nhentai.refresh_theme()
        _apply_gallery_tab_bg(self.page_eh, "TabGalleryEH")
        _apply_gallery_tab_bg(self.page_pixiv, "TabGalleryPixiv")
        if getattr(self, "page_hitomi", None) is not None:
            _apply_gallery_tab_bg(self.page_hitomi, "TabGalleryHitomi")
        if getattr(self, "page_nhentai", None) is not None:
            _apply_gallery_tab_bg(self.page_nhentai, "TabGalleryNhentai")
        self._refresh_tab_deco()
        host = getattr(self, "_pre_dl_badge_host", None)
        if host is not None:
            host.refresh_theme()
        _style_delay_spin(getattr(self, "spin_delay", None))

    # ── 下载间隔（由子页共享）───────────────────────────────────────────

    def _delay_ms(self) -> int:
        spin = getattr(self, "spin_delay", None)
        if spin is None:
            return _sec_to_ms(_DELAY_DEFAULT_SEC)
        return _sec_to_ms(spin.value())

    def _hitomi_delay_ms(self) -> int:
        # 官网大约 1 秒一张。间隔旋钮是给 e-hentai 的，这里只保住 0.2 秒底限。
        ms = self._delay_ms()
        return 200 if ms < 200 else ms

    def _set_delay_ms(self, ms: int):
        spin = getattr(self, "spin_delay", None)
        if spin is None:
            return
        spin.blockSignals(True)
        try:
            spin.setValue(_ms_to_sec(ms))
        finally:
            spin.blockSignals(False)

    def handoff_fill_missing(
        self,
        source_url: str,
        gallery_folder: str,
        missing_names,
        *,
        report_path: str = "",
    ) -> bool:
        """序列文件检查「补全」：仅 e-hentai.org / exhentai.org。

        其它站点下载形态不同（Pixiv 按张、hitomi 整包 zip 等），不接入此流程。
        """
        url = (source_url or "").strip()
        low = url.lower()
        if "e-hentai.org" not in low and "exhentai.org" not in low:
            try:
                show_cursor_toast("序列补全", "仅支持e站", accent="warn")
            except Exception:
                pass
            return False
        page = getattr(self, "page_eh", None)
        if page is None:
            return False
        tabs = getattr(self, "tabs", None)
        if tabs is not None:
            try:
                tabs.setCurrentWidget(page)
            except Exception:
                pass
        return bool(
            page.handoff_fill_missing(
                url, gallery_folder, missing_names, report_path=report_path
            )
        )

    # ── 设置导入导出：以第 1 页（e-hentai.org，当前唯一落地站点）为准 ──

    def export_settings(self) -> dict:
        d = self.page_eh.export_settings()
        # 保存位置只认公共根下的 e-hentai.org，避免页内旧路径写回配置。
        try:
            from utils.app_paths import gallery_eh_public_save_path
            fixed = gallery_eh_public_save_path()
            if fixed:
                d["save_path"] = fixed
        except Exception:
            log.exception("导出 e-hentai 公共保存目录失败")
        d["delay_ms"] = self._delay_ms()
        # 各子页保存路径：以 EH 为主；hitomi/pixiv 可独立
        try:
            d["pixiv"] = self.page_pixiv.export_settings()
        except Exception:
            pass
        try:
            d["hitomi"] = self.page_hitomi.export_settings()
        except Exception:
            pass
        try:
            d["nhentai"] = self.page_nhentai.export_settings()
        except Exception:
            pass
        return d

    def apply_settings(self, d: dict):
        if not isinstance(d, dict):
            d = {}
        try:
            from utils.app_paths import gallery_eh_public_save_path
            fixed = gallery_eh_public_save_path()
            if fixed:
                d["save_path"] = fixed
        except Exception:
            log.exception("解析 e-hentai 公共保存目录失败")
        self.page_eh.apply_settings(d)
        if "delay_ms" in d:
            try:
                self._set_delay_ms(int(d.get("delay_ms")))
            except (TypeError, ValueError):
                pass
        # 共用主 save_path 到 pixiv（若子段未单独配置；独立 prefs 见 gallery_pixiv）
        base_path = (d.get("save_path") or "").strip().replace("\\", "/")
        try:
            px = dict(d.get("pixiv") or {})
            if base_path and not (px.get("save_path") or "").strip():
                px["save_path"] = base_path
            self.page_pixiv.apply_settings(px)
        except Exception:
            pass
        # 直接保存、分类保存及自定义目录都允许多个来源共用路径。
        try:
            hm = dict(d.get("hitomi") or {})
            if not hm.get("save_path"):
                from utils.app_paths import public_save_path, _read_user_prefs_early
                hm["save_path"] = public_save_path(_read_user_prefs_early(), "gallery", "hitomi")
            self.page_hitomi.apply_settings(hm)
        except Exception:
            pass
        try:
            nm = dict(d.get("nhentai") or {})
            if not nm.get("save_path"):
                from utils.app_paths import public_save_path, _read_user_prefs_early
                nm["save_path"] = public_save_path(_read_user_prefs_early(), "gallery", "nhentai")
            self.page_nhentai.apply_settings(nm)
        except Exception:
            pass

    # ── 向后兼容：旧代码里 self.page_gallery.url_edit / ._start_flow 等
    #    直接访问的都是「e-hentai.org」分页（第 1 页，真正接了后台逻辑的那页）──

    def __getattr__(self, name):
        page_eh = self.__dict__.get("page_eh")
        if page_eh is not None and hasattr(page_eh, name):
            return getattr(page_eh, name)
        raise AttributeError(
            f"'{type(self).__name__}' object has no attribute '{name}'"
        )
