# pages/page_other_video.py
# 「视频下载」这一页的界面：即梦 / LibTV / XVideos / Pornhub / MissAV / x.com 共用一套解析→画质卡→下载流程。
# 抖音、B站、YouTube 的链接也从这里进入，交给原来的页面对象去跑。
# XVideos 默认勾选最高画质（HLS 优先）；HLS 逐片下载后 ffmpeg 无损封装 mp4。
# Pornhub 的 HLS 两种分片格式都遇到过（见 _fetch_hls）：.m4s 走 fMP4 直拼，
# .ts 走 ffmpeg 封装。
# 白名单在系统总览里是一条「其它视频」，本页按链接识别平台。

from __future__ import annotations

from utils import download_media as dm
import os
import subprocess
import time

from utils.pre_download import is_forced_retry, remember_download, report_download_failure
from utils.qt_safe import live
from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from pages.page_jimeng import (
    PageJimeng,
    DownloadWorker as _JimengDownloadWorker,
    extract_jimeng_url,
    looks_like_jimeng,
    UA_BROWSER,
    JIMENG_REFERER,
    load_jimeng_value,
    build_media_specs,
    _safe_filename_part,
    HAS_REQUESTS,
    req_lib,
)
from pages.page_liblib import (
    extract_liblib_url,
    looks_like_liblib,
    parse_liblib_detail,
    LIBLIB_REFERER,
)
from pages.page_douyin import (
    MediaItem,
    is_qishui_url,
    extract_url as extract_douyin_family_url,
    _ffmpeg_extract_audio,
)
from styles.style_all import (
    CARD_LEFT_GAP,
    CARD_RIGHT_GAP,
    MEDIUM_BUTTON_H,
    apply_mini_button,
    message_box_info,
    message_box_warn,
    tk,
)
from utils.logger import get_logger, log_user_error
from utils.cursor_toast import (
    in_batch_download, set_batch_progress_note, show_cursor_toast,
    batch_signal_gen, tag_batch_worker,
)
from utils.other_video_records import (
    PLAT_ORDER,
    active_names,
    name_aliases,
    add_records,
    classify_label,
    format_entries,
    hint_text,
    load_entries,
    merge_external,
    parse_entries,
    read_external,
    save_entries,
    scan_dir,
)
from utils.gallery_records import records_path as _gallery_records_path
from pages.record_list_dialog import RecordListDialog, classify_downloaded, title_from_sender
from utils.download_watchdog import StalledDownloadError, find_socket
from utils.xvideos import (
    looks_like_xvideos,
    parse_xvideos,
    pick_same_quality,
    is_hls_url,
    hls_segments,
    hls_is_fmp4,
)
from utils.pornhub import (
    looks_like_pornhub,
    parse_pornhub,
)
from utils.hls_http import get_playlist
from utils.missav import (
    looks_like_missav,
    parse_missav,
)
from utils.xcom import (
    looks_like_xcom,
    parse_xcom,
)

_log = get_logger(__name__)


def detect_other_platform(text: str) -> str:
    """识别其它视频平台。汽水已拆到音频下载，这里不再认。"""
    t = (text or "").strip()
    if not t:
        return ""
    if is_qishui_url(t):
        return ""
    try:
        u = extract_douyin_family_url(t)
        if u and is_qishui_url(u):
            return ""
    except Exception:
        pass
    if looks_like_xvideos(t):
        return "xvideos"
    if looks_like_pornhub(t):
        return "pornhub"
    if looks_like_missav(t):
        return "missav"
    if looks_like_xcom(t):
        return "xcom"
    if looks_like_jimeng(t) or extract_jimeng_url(t):
        return "jimeng"
    if looks_like_liblib(t) or extract_liblib_url(t):
        return "liblib"
    return ""


def _fetch_html(url: str, referer: str) -> str:
    headers = {
        "User-Agent": UA_BROWSER,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": referer,
    }
    if HAS_REQUESTS:
        r = req_lib.get(url, headers=headers, timeout=30)
        r.raise_for_status()
        r.encoding = r.apparent_encoding or r.encoding or "utf-8"
        return r.text or ""
    import urllib.request
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


class _HlsExpired(Exception):
    """清单或分片不可用，可尝试重新解析。"""


def _unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(f"{base}_{n}{ext}"):
        n += 1
    return f"{base}_{n}{ext}"


class OtherParseWorker(QThread):
    ok = pyqtSignal(object, list)
    err = pyqtSignal(str)
    log = pyqtSignal(str, str)

    def __init__(self, url_text: str, cookie_path: str = ""):
        super().__init__()
        self.url_text = url_text or ""
        self.cookie_path = cookie_path or ""

    def _emit(self, msg: str, level: str = "info"):
        self.log.emit(msg, level)

    def _cookie_str(self) -> str:
        return ""

    def run(self):
        try:
            text = (self.url_text or "").strip()
            plat = detect_other_platform(text)
            if plat == "jimeng":
                url = extract_jimeng_url(text) or text
                self._emit(f"识别即梦链接：{url}")
                value = load_jimeng_value(url, log_cb=self._emit)
                info, items = build_media_specs(value)
                info["platform"] = "jimeng"
                info["page_url"] = url
                info["referer"] = JIMENG_REFERER
                self._emit(
                    f"解析成功：{info.get('author')} · {info.get('title')} · {len(items)} 档画质",
                    "ok",
                )
                self.ok.emit(info, items)
                return
            if plat == "liblib":
                url = extract_liblib_url(text) or text
                self._emit(f"识别 LibTV 链接：{url}")
                self._emit("拉取作品页 HTML…")
                body = _fetch_html(url, LIBLIB_REFERER)
                info, items = parse_liblib_detail(body)
                info["platform"] = "liblib"
                info["page_url"] = url
                info["referer"] = LIBLIB_REFERER
                self._emit(
                    f"解析成功：{info.get('author')} · {info.get('title')} · {len(items)} 项媒体",
                    "ok",
                )
                self.ok.emit(info, items)
                return
            if plat == "xvideos":
                self._emit("识别为 XVideos")
                info, specs = parse_xvideos(
                    text, log_cb=lambda m, lv="info": self._emit(m, lv),
                )
                cover = info.get("cover") or ""
                items = [
                    MediaItem(
                        "video", s["label"], s["url"], s.get("ext") or ".mp4",
                        cover, i, default_checked=(i == 0),  # 最高画质默认勾选
                    )
                    for i, s in enumerate(specs)
                ]
                dur = int(info.get("duration") or 0)
                dtxt = f" · {dur // 60}:{dur % 60:02d}" if dur else ""
                self._emit(
                    f"解析成功：{info.get('author')} · {str(info.get('title') or '')[:40]}"
                    f"{dtxt} · {len(items)} 档画质",
                    "ok",
                )
                self.ok.emit(info, items)
                return
            if plat == "pornhub":
                self._emit("识别为 Pornhub")
                info, specs = parse_pornhub(
                    text, log_cb=lambda m, lv="info": self._emit(m, lv),
                )
                cover = info.get("cover") or ""
                items = [
                    MediaItem(
                        "video", s["label"], s["url"], s.get("ext") or ".mp4",
                        cover, i, default_checked=(i == 0),  # 最高画质默认勾选
                    )
                    for i, s in enumerate(specs)
                ]
                dur = int(info.get("duration") or 0)
                dtxt = f" · {dur // 60}:{dur % 60:02d}" if dur else ""
                self._emit(
                    f"解析成功：{info.get('author')} · {str(info.get('title') or '')[:40]}"
                    f"{dtxt} · {len(items)} 档画质",
                    "ok",
                )
                self.ok.emit(info, items)
                return
            if plat == "missav":
                self._emit("识别为 MissAV")
                info, specs = parse_missav(
                    text, log_cb=lambda m, lv="info": self._emit(m, lv),
                )
                cover = info.get("cover") or ""
                items = [
                    MediaItem(
                        "video", s["label"], s["url"], s.get("ext") or ".mp4",
                        cover, i, default_checked=(i == 0),  # 最高画质默认勾选
                    )
                    for i, s in enumerate(specs)
                ]
                dur = int(info.get("duration") or 0)
                dtxt = f" · {dur // 60}:{dur % 60:02d}" if dur else ""
                self._emit(
                    f"解析成功：{info.get('author')} · {str(info.get('title') or '')[:40]}"
                    f"{dtxt} · {len(items)} 档画质",
                    "ok",
                )
                self.ok.emit(info, items)
                return
            if plat == "xcom":
                self._emit("识别为 x.com")
                info, specs = parse_xcom(
                    text, log_cb=lambda m, lv="info": self._emit(m, lv),
                )
                cover = info.get("cover") or ""
                items = [
                    MediaItem(
                        "video", s["label"], s["url"], s.get("ext") or ".mp4",
                        cover, i, default_checked=(i == 0),  # 最高画质默认勾选
                    )
                    for i, s in enumerate(specs)
                ]
                dur = int(info.get("duration") or 0)
                dtxt = f" · {dur // 60}:{dur % 60:02d}" if dur else ""
                self._emit(
                    f"解析成功：{info.get('author')} · {str(info.get('title') or '')[:40]}"
                    f"{dtxt} · {len(items)} 档画质",
                    "ok",
                )
                self.ok.emit(info, items)
                return
            raise ValueError(
                "不是即梦 / LibTV / XVideos / Pornhub / MissAV / x.com 链接。\n"
                "支持 jimeng.jianying.com、liblib.tv/detail/、xvideos.com/video…、"
                "pornhub.com/view_video.php?viewkey=…、missav.live/…/番号、"
                "x.com/用户/status/…\n"
                "汽水音乐请到「音频下载」。"
            )
        except Exception as e:
            log_user_error(_log, "其它视频解析失败", e)
            self.err.emit(str(e) or repr(e))


class OtherDownloadWorker(_JimengDownloadWorker):
    """即梦下载器 + 每条独立 Referer + 汽水音频抽取 + XVideos HLS 分片下载。"""

    def run(self):
        from utils.download_watchdog import DownloadWatchdog

        wd = self._wd = DownloadWatchdog()
        try:
            self._run_jobs(wd)
        except Exception as exc:
            self._emit(f"下载任务失败：{exc}", "err")
            self.done.emit(self._save_dir, 0)
        finally:
            wd.stop()

    def _run_jobs(self, wd):
        stall_msg = f"{int(wd.stall_seconds)} 秒无响应，已视为无法下载"
        self._saved_records = []
        os.makedirs(self._save_dir, exist_ok=True)
        total = len(self._jobs)
        ok_n = 0
        if total <= 0:
            self.done.emit(self._save_dir, 0)
            return

        for i, job in enumerate(self._jobs):
            if self._cancel and self._cancel[0]:
                self.cancelled.emit()
                return
            label = job.get("label") or f"视频{i+1}"
            url = job.get("url") or ""
            filename = job.get("filename") or f"video_{i+1}.mp4"
            referer = job.get("referer") or JIMENG_REFERER
            extract_audio = bool(job.get("extract_audio"))
            headers = {
                "User-Agent": UA_BROWSER,
                "Referer": referer,
                "Accept": "*/*",
            }
            path = os.path.join(self._save_dir, filename)
            if os.path.exists(path):
                base, ext = os.path.splitext(filename)
                n = 1
                while True:
                    cand = f"{base}_{n}{ext}"
                    path2 = os.path.join(self._save_dir, cand)
                    if not os.path.exists(path2):
                        path = path2
                        filename = cand
                        break
                    n += 1

            self._emit(f"下载 {label} → {filename}")
            key = f"other-{i}"
            try:
                dl_path = path
                dl_name = filename
                if extract_audio:
                    base, _ext = os.path.splitext(path)
                    dl_path = _unique_path(base + ".mp4")
                    dl_name = os.path.basename(dl_path)
                final_path = dl_path
                if is_hls_url(url) and not extract_audio:
                    size, final_path = self._fetch_hls(
                        job, url, dl_path, key, headers, wd, stall_msg,
                        job_index=i, job_total=total,
                    )
                else:
                    size = self._fetch_direct(
                        job, url, dl_path, key, headers, wd, stall_msg,
                        job_index=i, job_total=total,
                    )
                if size and size > 0:
                    if extract_audio:
                        try:
                            conv, outp = _ffmpeg_extract_audio(
                                dl_path, os.path.splitext(path)[1] or ".mp3", path, self._cancel)
                        finally:
                            try:
                                os.remove(dl_path)
                            except FileNotFoundError:
                                pass
                        if not conv:
                            self._emit(f"✗ {label} · {outp}", "err")
                        else:
                            ok_n += 1
                            self._remember_record(job)
                            self._emit(f"✓ {label} · {os.path.basename(outp)}", "ok")
                    else:
                        ok_n += 1
                        self._remember_record(job)
                        self._emit(f"✓ {label} · {os.path.basename(final_path)}", "ok")
                else:
                    self._emit(f"✗ {label} · 空文件", "err")
                    try:
                        if os.path.isfile(dl_path) and os.path.getsize(dl_path) == 0:
                            os.remove(dl_path)
                    except Exception:
                        pass
            except InterruptedError:
                self.cancelled.emit()
                return
            except StalledDownloadError as e:
                self._emit(f"✗ {label} · {e}", "err")
            except Exception as e:
                self._emit(f"✗ {label} · {e}", "err")
            pct = int(round((i + 1) * 100.0 / total))
            self.progress.emit(pct)

        self.done.emit(self._save_dir, ok_n)

    def _remember_record(self, job):
        """这一档下成了：记下分类后的正式文件名，供页面写入已下记录。"""
        rec = job.get("record") if isinstance(job, dict) else None
        if not isinstance(rec, dict):
            return
        name = (rec.get("name") or "").strip()
        if not name:
            return
        self._saved_records.append(dict(rec))

    # ── 令牌过期重解析 / 直链 / HLS ─────────────────────────────
    # XVideos 和 Pornhub 的直链都带时效令牌（Pornhub 约 2 小时），
    # 403/404/410 时回视频页重新解析，拿同一档画质的新地址。
    def _refresh_url(self, job) -> str:
        """地址过期（403/404/410）：重新解析视频页，取同一档画质的新地址。"""
        page_url = (job.get("page_url") or "").strip()
        if not page_url:
            raise RuntimeError("地址已失效（HTTP 403/404/410），无法重新解析")
        plat = (job.get("platform") or "").strip()
        self._emit("正在重新解析视频页…", "warn")
        if plat in ("jimeng", "liblib"):
            if plat == "jimeng":
                _, items = build_media_specs(load_jimeng_value(page_url))
            else:
                _, items = parse_liblib_detail(_fetch_html(page_url, LIBLIB_REFERER))
            quality = (job.get("label") or "").split("·")[0].strip()
            matches = [it for it in items if it.label.split("·")[0].strip() == quality]
            if len(matches) != 1:
                raise RuntimeError("重新解析后找不到原画质")
            job["url"] = matches[0].url
            job["_xv_refreshed"] = True
            return job["url"]
        if plat == "pornhub" or looks_like_pornhub(page_url):
            _info, specs = parse_pornhub(page_url)
        elif plat == "missav" or looks_like_missav(page_url):
            _info, specs = parse_missav(page_url, log_cb=self._emit)
        elif plat == "xcom" or looks_like_xcom(page_url):
            _info, specs = parse_xcom(page_url)
        elif looks_like_xvideos(page_url):
            _info, specs = parse_xvideos(page_url)
        else:
            raise RuntimeError("地址已失效（HTTP 403/404/410），无法重新解析")
        spec = pick_same_quality(specs, job.get("label") or "")
        if not spec or not spec.get("url"):
            raise RuntimeError("重新解析后找不到同一档画质")
        job["url"] = spec["url"]
        job["_xv_refreshed"] = True
        return spec["url"]

    def _can_refresh(self, job) -> bool:
        pu = (job.get("page_url") or "").strip()
        if (self._cancel and self._cancel[0]) or not pu or job.get("_xv_refreshed"):
            return False
        return (
            job.get("platform") in ("jimeng", "liblib")
            or looks_like_xvideos(pu) or looks_like_pornhub(pu)
            or looks_like_missav(pu) or looks_like_xcom(pu)
        )

    def _fetch_direct(self, job, url, path, key, headers, wd, stall_msg,
                      job_index: int = 0, job_total: int = 1) -> int:
        urls = list(dict.fromkeys([url] + list(job.get("url_alts") or [])))
        for i, candidate in enumerate(urls):
            if self._cancel and self._cancel[0]:
                raise InterruptedError()
            try:
                return self._fetch(candidate, path, key, headers, wd, stall_msg,
                                   job_index=job_index, job_total=job_total)
            except (InterruptedError, StalledDownloadError):
                raise
            except Exception as exc:
                if self._cancel and self._cancel[0]:
                    raise InterruptedError() from exc
                code = getattr(getattr(exc, "response", None), "status_code", None)
                code = code or getattr(exc, "code", None)
                if code and code not in (403, 404, 408, 410, 500, 502, 503, 504):
                    raise
                if isinstance(exc, (PermissionError, FileExistsError, FileNotFoundError)):
                    raise
                if i + 1 < len(urls):
                    self._emit("直链下载失败，尝试备用地址", "warn")
                    continue
                if not self._can_refresh(job):
                    raise
                fresh = self._refresh_url(job)
                if fresh in urls:
                    raise
                urls.append(fresh)

    def _hls_playlist(self, url, headers, client):
        """→ (分片绝对地址, 是否 fMP4)。fMP4 的分片表首项是 EXT-X-MAP 初始化段。"""
        def read(link):
            return get_playlist(client, link, headers=headers, timeout=30,
                                log_cb=self._emit, cancelled=lambda: self._cancel and self._cancel[0])

        r = read(url)
        if r.status_code == 400 and "/master.m3u8" in (url or ""):
            # 旧解析结果仍指向 master.m3u8。phncdn 对这条返回 400。
            from utils.pornhub import ph_media_playlist
            url = ph_media_playlist(url)
            r = read(url)
        if r.status_code in (403, 404, 410):
            raise _HlsExpired(f"HTTP {r.status_code}")
        r.raise_for_status()
        text = r.text or ""
        if not text.lstrip("\ufeff \t\r\n").startswith("#EXTM3U"):
            raise _HlsExpired(f"HTTP {r.status_code}，响应不是 HLS 清单")
        return hls_segments(text, r.url or url), hls_is_fmp4(text)

    def _hls_get_segment(self, url, headers, key, wd, stall_msg, client, *, ts_index=None) -> bytes:
        """单个分片读入内存；网络错误最多试 3 次。403/404/410 交给上层重解析。"""
        last = None
        for attempt in range(3):
            if self._cancel and self._cancel[0]:
                raise InterruptedError()
            if wd.is_dead(key):
                raise StalledDownloadError(stall_msg)
            try:
                r = client.get(url, headers=headers, stream=True, timeout=(15, 30))
                with r:
                    if r.status_code in (403, 404, 410):
                        raise _HlsExpired(f"HTTP {r.status_code}")
                    r.raise_for_status()
                    wd.attach_socket(key, find_socket(r))
                    buf = bytearray()
                    for chunk in r.iter_content(65536):
                        if self._cancel and self._cancel[0]:
                            raise InterruptedError()
                        if wd.is_dead(key):
                            raise StalledDownloadError(stall_msg)
                        if chunk:
                            buf += chunk
                            wd.touch(key)
                    if not buf:
                        raise RuntimeError("空分片")
                    dm.check_response(r.headers, len(buf))
                    # 部分源文件在 TS 包中间截断，HTTP 长度仍正确。只保留完整包，
                    # 要求每个包（包括残包）都有同步字节，避免把错误页当作视频。
                    tail = len(buf) % 188
                    if (ts_index is not None and tail and len(buf) >= 188 * 5
                            and buf[0] == 0x47 and all(b == 0x47 for b in buf[::188])):
                        del buf[-tail:]
                        self._emit(
                            f"HLS 分片 {ts_index} 末尾有 {tail} 字节不完整 TS 包，"
                            "已保留完整包继续下载，此处可能有画面或声音缺失", "warn"
                        )
                        return bytes(buf)
                    if not (buf[4:8] in (b"ftyp", b"styp", b"moof", b"sidx", b"emsg",
                                         b"moov", b"mdat", b"free", b"prft")
                            or (buf[:1] == b"G" and len(buf) >= 188 and len(buf) % 188 == 0)
                            or buf.startswith(b"ID3")):
                        raise dm.InvalidMedia("分片不是有效的 MP4 或 TS 数据")
                    return bytes(buf)
            except dm.InvalidMedia as exc:
                if attempt == 2:
                    raise _HlsExpired(f"HTTP {r.status_code}，{exc}") from exc
                self._emit(f"分片校验失败：{exc}，重试 {attempt + 1}/2", "warn")
                time.sleep(0.5 * (2 ** attempt))
            except (InterruptedError, StalledDownloadError, _HlsExpired):
                raise
            except Exception as e:
                last = e
                if wd.is_dead(key):
                    raise StalledDownloadError(stall_msg)
                time.sleep(1.0 + attempt)
        raise RuntimeError(f"分片下载失败（已重试 3 次）：{last}")

    def _fetch_hls(self, job, url, out_path, key, headers, wd, stall_msg,
                   job_index: int = 0, job_total: int = 1):
        """HLS：逐片下载再拼成整段。返回 (字节数, 最终路径)。

        分两种分片格式（Pornhub 的 CDN 两种都发过）：
          · fMP4（.m4s + EXT-X-MAP 初始化段）→ init 在前直接顺序拼接，
            结果本身就是合法 mp4，不需要 ffmpeg。
          · MPEG-TS（.ts）→ 拼成 .ts，再 ffmpeg -c copy 封装成 mp4。
        """
        if not HAS_REQUESTS:
            raise RuntimeError("缺少 requests 库，无法下载 HLS 视频")
        tmp = None
        # 同一任务的清单与分片复用连接，避免每个分片都经代理重新握手。
        wd.begin(key)
        client = req_lib
        try:
            if job.get("platform") == "missav" or looks_like_missav(job.get("page_url") or ""):
                client = req_lib.Session()
            try:
                segs, is_fmp4 = self._hls_playlist(url, headers, client)
            except _HlsExpired as exc:
                if not self._can_refresh(job):
                    raise RuntimeError(f"HLS 清单不可用：{exc}") from exc
                self._emit(f"HLS 清单不可用：{exc}", "warn")
                url = self._refresh_url(job)
                try:
                    segs, is_fmp4 = self._hls_playlist(url, headers, client)
                except _HlsExpired as exc:
                    raise RuntimeError(f"重新解析后清单不可用：{exc}") from exc
            import tempfile
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(out_path),
                                       suffix=".part.mp4" if is_fmp4 else ".part.ts")
            os.close(fd)
            n = len(segs)
            self._emit(
                f"HLS 共 {n} 个分片（{'fMP4' if is_fmp4 else 'MPEG-TS'}）"
            )
            written = 0
            k = 0
            refreshes = 0
            with open(tmp, "wb") as f:
                while k < n:
                    if self._cancel and self._cancel[0]:
                        raise InterruptedError()
                    if wd.is_dead(key):
                        raise StalledDownloadError(stall_msg)
                    try:
                        data = self._hls_get_segment(
                            segs[k], headers, key, wd, stall_msg, client,
                            ts_index=None if is_fmp4 else k + 1,
                        )
                    except _HlsExpired as exc:
                        reason = f"HLS 分片 {k + 1}/{n} 不可用：{exc}"
                        if not self._can_refresh(job) or refreshes >= 3:
                            raise RuntimeError(reason) from exc
                        self._emit(reason, "warn")
                        refreshes += 1
                        url = self._refresh_url(job)
                        try:
                            new_segs, new_fmp4 = self._hls_playlist(url, headers, client)
                        except _HlsExpired as err:
                            raise RuntimeError(f"重新解析后清单不可用：{err}") from err
                        if new_fmp4 != is_fmp4:
                            # 同一档画质换了分片格式，继续拼会得到坏文件。
                            # 地址已刷新，重下即可拿到正确格式。
                            raise RuntimeError(
                                "重新解析后分片格式变了（fMP4↔MPEG-TS），"
                                "已中止本次下载，请重新下载该画质"
                            )
                        if len(new_segs) != n:
                            self._emit("分片数量有变化，从头重新下载", "warn")
                            f.seek(0)
                            f.truncate()
                            written = 0
                            k = 0
                            n = len(new_segs)
                        segs = new_segs
                        continue
                    f.write(data)
                    # 成功推进后才允许下一个分片再次刷新，整段最多刷新三次。
                    job.pop("_xv_refreshed", None)
                    written += len(data)
                    k += 1
                    wd.touch(key)
                    self._emit_job_progress(job_index, job_total, k, n)
            if self._cancel and self._cancel[0]:
                raise InterruptedError()
            if written <= 0:
                raise dm.InvalidMedia("分片为空")
            if is_fmp4:
                final = _unique_path(os.path.splitext(out_path)[0] + ".mp4")
                dm.check_media(tmp, "video")
                return written, dm.publish(tmp, final)
            return written, self._hls_finalize(tmp, out_path)
        finally:
            wd.end(key)
            if client is not req_lib:
                client.close()
            try:
                if tmp and os.path.isfile(tmp):
                    os.remove(tmp)
            except Exception:
                pass

    def _hls_finalize(self, tmp, out_path) -> str:
        """.ts → .mp4（-c copy）；没有 ffmpeg 或封装失败则保留 .ts。"""
        ff = None
        try:
            from utils.region_recorder import find_ffmpeg
            ff = find_ffmpeg()
        except Exception:
            ff = None
        mp4 = os.path.splitext(out_path)[0] + ".mp4"
        if ff:
            kw = {}
            if os.name == "nt":
                kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            try:
                with dm.staging(mp4, ".mp4") as staged:
                    p = subprocess.run(
                        [ff, "-y", "-loglevel", "error", "-i", tmp,
                         "-c", "copy", "-bsf:a", "aac_adtstoasc", staged],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=1800, **kw,
                    )
                    if self._cancel and self._cancel[0]:
                        raise InterruptedError()
                    if p.returncode == 0:
                        dm.check_media(staged, "video")
                        return dm.publish(staged, mp4)
                    self._emit("ffmpeg 封装失败，保留 .ts", "warn")
            except InterruptedError:
                raise
            except Exception as e:
                self._emit(f"ffmpeg 封装失败，保留 .ts：{e}", "warn")
        else:
            self._emit("未检测到 ffmpeg，保留为 .ts（播放器可直接播放）", "warn")
        ts = _unique_path(os.path.splitext(out_path)[0] + ".ts")
        return dm.publish(tmp, ts)


_RECORD_SKIP_YELLOW = "#eab308"
_RECORD_SKIP_TIP = (
    "开：按平台、类型、画质查已下记录，命中的那一档跳过\n"
    "关：不查记录，照常下载；磁盘上的同名文件仍会自动改名"
)
class PageOtherVideo(PageJimeng):
    """视频下载页上的这一套界面。即梦 / LibTV / XVideos / Pornhub / MissAV / x.com 在这里解析。

    抖音、B站、YouTube 认出来后交给原来的流程。已下记录仍按平台分段，只跳过命中的那一档。
    """

    def __init__(self):
        super().__init__()
        self._current_platform = ""
        try:
            self.url_edit.setPlaceholderText(
                "粘贴 douyin / bilibili.com / YouTube / 即梦 / LibTV / XVideos / Pornhub / MissAV / x.com 链接 → 回车自动解析下载"
            )
        except Exception:
            pass
        try:
            self.lbl_batch_hint.setText("粘贴链接后按回车开始解析")
        except Exception:
            pass
        lay = self.layout()
        if lay is not None:
            lay.addWidget(self._build_record_bar())
        self._refresh_record_hint()

    def _make_empty_card(self):
        card = super()._make_empty_card()
        from PyQt5.QtWidgets import QLabel
        for w in card.findChildren(QLabel):
            w.setText(
                "粘贴 douyin / bilibili.com / YouTube /\n"
                "即梦 / LibTV / XVideos / Pornhub /\n"
                "MissAV / x.com 链接 → 回车"
            )
            break
        return card

    def _clipboard_url(self) -> str:
        text = self._clipboard_raw()
        if not text or is_qishui_url(text):
            return ""
        if (
            detect_other_platform(text)
            or self._looks_like_douyin(text)
            or self._looks_like_bilibili(text)
            or self._looks_like_youtube(text)
        ):
            return text
        return ""

    @staticmethod
    def _looks_like_douyin(text: str) -> bool:
        t = (text or "").lower()
        if is_qishui_url(t):
            return False
        return ("douyin.com" in t) or ("tiktok.com" in t) or ("iesdouyin.com" in t)

    def _start_flow(self, use_clipboard=True):
        text = ""
        raw_clip = self._clipboard_raw() if use_clipboard else ""
        if use_clipboard:
            text = self._clipboard_url()
            if text:
                self.url_edit.setText(text)
                self._log("已从剪贴板读取链接", "ok")
        if not text:
            text = self.url_edit.text().strip()

        probe = text or raw_clip
        if probe and (is_qishui_url(probe) or is_qishui_url(text or "")):
            self._log("检测到汽水音乐链接，已切换到「音频下载」…", "ok")
            try:
                from pages.page_audio import open_qishui_page
                if not open_qishui_page(self, text or raw_clip, auto_start=True):
                    self._log("请从侧栏打开「音频下载」后再粘贴解析", "warn")
            except Exception:
                _log.exception("从其它视频切换到音频下载失败")
                self._log("请从侧栏打开「音频下载」后再粘贴解析", "warn")
            return
        plat = detect_other_platform(probe)
        link = (text or raw_clip or "").strip()
        pv = self._find_page_video()

        if probe and self._looks_like_douyin(probe) and not plat:
            self._log("检测到抖音链接，开始下载…", "ok")
            if pv is not None and hasattr(pv, "handoff_to_douyin"):
                pv.handoff_to_douyin(link, auto_start=True)
            return
        if probe and self._looks_like_bilibili(probe) and not plat:
            self._log("检测到 B站 链接，开始下载…", "ok")
            if pv is not None and hasattr(pv, "handoff_to_bilibili"):
                pv.handoff_to_bilibili(link, auto_start=True)
            return
        if probe and self._looks_like_youtube(probe) and not plat:
            self._log("检测到 YouTube 链接，开始下载…", "ok")
            if pv is not None and hasattr(pv, "handoff_to_youtube"):
                pv.handoff_to_youtube(link, auto_start=True)
            return

        if not text:
            self._log("剪贴板里没有视频链接，输入框也是空的", "warn")
            self._set_status("没有链接", "#f97316")
            return

        if pv is not None and hasattr(pv, "_use_engine"):
            pv._use_engine("other")
        elif pv is not None:
            pv._engine_key = "other"
        self._current_platform = plat or detect_other_platform(text) or ""
        self._auto_dl = True
        self._parse(text)

    def _parse(self, url_text=None):
        if self._parse_worker and self._parse_worker.isRunning():
            self._log("正在解析中，请稍候…", "warn")
            return
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("正在下载中，请先等待或取消", "warn")
            return
        if not isinstance(url_text, str) or not url_text.strip():
            url_text = self.url_edit.text()
        url_text = (url_text or "").strip()
        if not url_text:
            self._log("请先粘贴视频链接", "warn")
            return

        self.btn_dl_sel.setEnabled(False)
        self.progress.setValue(0)
        self._set_status("解析中…", "#f97316")
        self._log("开始解析…")
        self._clear_cards()
        self._emit_nav_progress(True, mode="busy")
        self._parse_worker = OtherParseWorker(url_text, "")
        tag_batch_worker(self, self._parse_worker)
        remember_download(self, url_text)
        self._parse_worker.ok.connect(self._on_parse_ok)
        self._parse_worker.err.connect(self._on_parse_err)
        self._parse_worker.log.connect(self._log)
        self._parse_worker.start()

    def _on_parse_ok(self, info: dict, items: list):
        self._info = info or {}
        self._current_platform = str((self._info or {}).get("platform") or self._current_platform or "")
        super()._on_parse_ok(info, items)

    def _make_filename(self, item) -> str:
        info = self._info or {}
        plat = str(info.get("platform") or self._current_platform or "video")
        author = _safe_filename_part(info.get("author") or "", 24)
        title = _safe_filename_part(info.get("title") or "", 36)
        label = getattr(item, "label", None) or (item if isinstance(item, str) else "video")
        qual = _safe_filename_part(str(label).split("·")[0].strip() or "video", 12)
        ext = getattr(item, "ext", None) or ".mp4"
        if not str(ext).startswith("."):
            ext = "." + str(ext)
        tag = {"jimeng": "即梦", "liblib": "LibTV", "qishui": "汽水",
              "xvideos": "XVideos", "pornhub": "Pornhub", "missav": "MissAV",
              "xcom": "x.com"}.get(plat, plat)
        return f"[桌面助手][{tag}]{author}_{title}_{qual}{ext}"

    def _download_selected(self):
        jobs = []
        referer = (self._info or {}).get("referer") or ""
        page_url = (self._info or {}).get("page_url") or ""
        plat = str((self._info or {}).get("platform") or self._current_platform or "")
        cards = live(self._cards)
        self._cards = cards
        for c in cards:
            if not c.is_checked():
                continue
            it = c.item
            filename = self._make_filename(it)
            label = it.label or "视频"
            tag, kind, qual = classify_label(plat, label)
            if getattr(it, "extract_audio", False):
                kind = "音频"
            jobs.append({
                "label": label,
                "url": it.url,
                "url_alts": list(getattr(it, "url_alts", []) or []),
                "filename": filename,
                "referer": referer,
                "extract_audio": bool(getattr(it, "extract_audio", False)),
                "page_url": page_url,
                # 令牌过期重解析时要按平台走各自的解析器
                "platform": plat,
                "record": {
                    "platform": tag,
                    "kind": kind,
                    "quality": qual,
                    "name": filename,
                    "suspect": False,
                },
            })
        if not jobs:
            if not self._cards:
                report_download_failure(self)
            self._log("请先勾选至少一项", "warn")
            self._set_status("未勾选媒体", "#f97316")
            if self._auto_dl:
                self._auto_dl = False
            if in_batch_download(self):
                self._last_download_ok = False
                self._last_batch_note = "失败"
                self._emit_nav_progress(False)
                self._report_batch_item_done()
            return
        kept, skipped = self._partition_recorded(jobs)
        if skipped and not kept:
            self._mark_already_downloaded(skipped)
            return
        if skipped:
            self._log(
                "记录中已有，跳过 %d 档：%s"
                % (len(skipped), "、".join(self._record_brief(j) for j in skipped)),
                "ok",
            )
        if kept:
            known_names = getattr(self, "_record_known", set()) or set()
            known = []
            for j in kept:
                rec = j.get("record") or {}
                name = (rec.get("name") or "").strip()
                if not name or not (name_aliases(name) & known_names):
                    continue
                if self._platform_skip_enabled(rec.get("platform") or ""):
                    continue
                known.append(j)
            if known:
                self._log(
                    "记录中已有 %d 档，防重已关，继续：%s"
                    % (len(known), "、".join(self._record_brief(j) for j in known)),
                    "warn",
                )
        self._start_download(kept)

    def _start_download(self, jobs: list):
        if self._dl_worker and self._dl_worker.isRunning():
            self._log("正在下载中，请稍候…", "warn")
            return
        save_dir = (self.save_edit.text() or "").strip() or os.path.expanduser("~/Downloads")
        try:
            os.makedirs(save_dir, exist_ok=True)
        except Exception as e:
            report_download_failure(self)
            self._log(f"无法创建保存目录：{e}", "err")
            self._last_download_ok = False
            self._last_batch_note = "失败"
            self._report_batch_item_done()
            return

        self._cancel_flag[0] = False
        self._dl_total = len(jobs)
        self._last_download_ok = False
        self._last_batch_note = ""
        self.btn_dl_sel.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setValue(0)
        self._set_status(f"准备下载 {len(jobs)} 项…", "#f97316")
        self._emit_nav_progress(True, 0, mode="progress")

        self._dl_worker = OtherDownloadWorker(jobs, save_dir, self._cancel_flag)
        tag_batch_worker(self, self._dl_worker)
        self._dl_worker.progress.connect(self._on_dl_progress)
        self._dl_worker.log.connect(self._log)
        self._dl_worker.done.connect(self._on_dl_done)
        self._dl_worker.cancelled.connect(self._on_dl_cancel)
        self._dl_worker.start()

    def _report_batch_item_done(self):
        w = self
        src = (self._current_platform or "jimeng").strip()
        try:
            while w is not None:
                if hasattr(w, "notify_batch_item_done") and getattr(w, "_batch_mode", False):
                    w.notify_batch_item_done(
                        bool(getattr(self, "_last_download_ok", False)),
                        note=(getattr(self, "_last_batch_note", None) or ""),
                        source=src,
                        gen=batch_signal_gen(self),
                    )
                    return
                w = w.parent()
        except Exception:
            pass

    def _record_skip_widgets(self):
        out = []
        for attr in ("sw_record_skip", "sw_record_skip_bar"):
            w = getattr(self, attr, None)
            if w is not None:
                out.append(w)
        for w in getattr(self, "_info_skip_switches", ()) or ():
            if w is not None and w not in out:
                out.append(w)
        return out

    def _record_skip_enabled(self) -> bool:
        for w in self._record_skip_widgets():
            try:
                return bool(w.isChecked())
            except Exception:
                continue
        return True

    def _set_record_skip(self, on: bool) -> None:
        on = bool(on)
        for w in self._record_skip_widgets():
            try:
                if bool(w.isChecked()) != on:
                    w.setChecked(on)
            except Exception:
                pass
        self._refresh_record_hint()

    def _on_record_skip_toggled(self, src=None):
        if src is not None:
            try:
                on = bool(src.isChecked())
            except Exception:
                on = self._record_skip_enabled()
        else:
            on = self._record_skip_enabled()
        self._set_record_skip(on)
        self._log(
            "已下记录防重：" + ("开（命中的画质跳过）" if on else "关（不查记录，继续下载）"),
            "info",
        )
        self._schedule_prefs_save()

    def _platform_skip_enabled(self, plat: str) -> bool:
        """信息区里这一平台的「防」。没有单独开关时，沿用整页开关。"""
        switches = getattr(self, "_info_plat_switches", None) or {}
        sw = switches.get(plat or "")
        if sw is not None:
            try:
                return bool(sw.isChecked())
            except Exception:
                pass
        saved = getattr(self, "_plat_skip_saved", None) or {}
        if plat and plat in saved:
            return bool(saved[plat])
        return self._record_skip_enabled()

    def _on_plat_skip_toggled(self, plat, src=None):
        """只改这一平台，不带动其它平台，也不改页签上的「防」。"""
        on = True
        if src is not None:
            try:
                on = bool(src.isChecked())
            except Exception:
                on = True
        saved = getattr(self, "_plat_skip_saved", None)
        if not isinstance(saved, dict):
            saved = {}
            self._plat_skip_saved = saved
        saved[str(plat)] = bool(on)
        self._log(
            "已下记录防重 · %s：" % plat
            + ("开（命中的画质跳过）" if on else "关（不查记录，继续下载）"),
            "info",
        )
        self._schedule_prefs_save()

    def _apply_info_plat_skip(self, plats: dict) -> None:
        saved = {}
        for key, val in (plats or {}).items():
            name = str(key or "").strip()
            if name:
                saved[name] = bool(val)
        self._plat_skip_saved = saved
        switches = getattr(self, "_info_plat_switches", None) or {}
        for name, on in saved.items():
            sw = switches.get(name)
            if sw is None:
                continue
            try:
                if bool(sw.isChecked()) != on:
                    sw.setChecked(on)
            except Exception:
                pass
        host = self._info_download_host()
        if host is not None:
            try:
                host._restyle_page_rows(self)
            except Exception:
                pass

    def _info_download_host(self):
        w = self.parent()
        while w is not None:
            if hasattr(w, "_restyle_page_rows") and hasattr(w, "_info_rows"):
                return w
            w = w.parent()
        return None

    def _schedule_prefs_save(self):
        w = self
        while w is not None:
            fn = getattr(w, "_schedule_save_user_prefs", None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass
                return
            w = w.parent()

    def _refresh_record_hint(self, added_names=None):
        lbl = getattr(self, "lbl_record_hint", None)
        if lbl is None:
            return
        try:
            text = hint_text(
                added_names=added_names,
                skip_on=self._record_skip_enabled(),
            )
        except Exception:
            _log.exception("刷新其它视频已下记录条数失败")
            return
        if hasattr(lbl, "setFullText"):
            lbl.setFullText(text)
        else:
            lbl.setText(text)
        try:
            lbl.setToolTip(text)
        except Exception:
            pass

    def _build_record_bar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName("OtherVideoRecordBar")
        bar.setAttribute(Qt.WA_StyledBackground, True)
        bar.setStyleSheet("#OtherVideoRecordBar{background:transparent;border:none;}")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(CARD_LEFT_GAP, 2, CARD_RIGHT_GAP, 2)
        lay.setSpacing(8)

        from pages.page_douyin import _ElideLabel
        hint = _ElideLabel("已有 0条")
        hint.setFixedHeight(MEDIUM_BUTTON_H)
        hint.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hint.setObjectName("OtherVideoRecordHint")
        hint.setStyleSheet(
            "QLabel#OtherVideoRecordHint{font-size:12px;color:#94a3b8;padding:0 4px;"
            "background:transparent;border:none;}"
        )
        self.lbl_record_hint = hint
        lay.addWidget(hint, 1)

        sw_bar = None
        try:
            from ui_main import SideToggleSwitch
            sw_bar = SideToggleSwitch(on_color=_RECORD_SKIP_YELLOW, parent=bar)
        except Exception:
            _log.exception("创建其它视频防重开关失败")
        if sw_bar is not None:
            sw_bar.setChecked(True)
            sw_bar.setToolTip(_RECORD_SKIP_TIP)
            sw_bar.clicked.connect(lambda: self._on_record_skip_toggled(sw_bar))
            self.sw_record_skip_bar = sw_bar
            lay.addWidget(sw_bar, 0, Qt.AlignVCenter)
        else:
            self.sw_record_skip_bar = None

        btn = apply_mini_button(QPushButton("已下记录"))
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        btn.setMinimumWidth(max(72, btn.sizeHint().width()))
        btn.setToolTip("按即梦、LibTV、XVideos、Pornhub 查看和编辑已下载记录")
        btn.clicked.connect(self._open_records_dialog)
        self.btn_records = btn
        lay.addWidget(btn, 0, Qt.AlignVCenter)
        self._record_bar = bar
        return bar

    def _record_brief(self, job) -> str:
        rec = job.get("record") or {}
        plat = rec.get("platform") or ""
        kind = rec.get("kind") or ""
        qual = rec.get("quality") or ""
        name = rec.get("name") or job.get("filename") or ""
        head = " · ".join(x for x in (plat, kind, qual) if x)
        if head and name:
            return f"{head}（{name}）"
        return name or head or "这一档"

    def _partition_recorded(self, jobs):
        """这一平台的防开着，且记录里已有该档时拆出去。返回 (要下的, 跳过的)。"""
        if is_forced_retry(self):
            self._record_known = set()
            return list(jobs), []
        try:
            known = active_names()
        except Exception:
            _log.exception("读取其它视频已下记录失败")
            known = set()
        self._record_known = known
        kept, skipped = [], []
        for job in jobs:
            rec = job.get("record") or {}
            name = (rec.get("name") or "").strip()
            plat = rec.get("platform") or ""
            hit = bool(name and (name_aliases(name) & known))
            if hit and self._platform_skip_enabled(plat):
                skipped.append(job)
            else:
                kept.append(job)
        return kept, skipped

    def _mark_already_downloaded(self, skipped):
        """勾选的每一档都已在记录里：整条按「已下载过」收口。"""
        briefs = [self._record_brief(j) for j in (skipped or [])]
        self._log("━" * 36, "info")
        self._log("📋 已下载记录：%s" % "、".join(briefs), "info")
        self._log("这些画质已在下载记录中，跳过重复下载", "ok")
        self._log("━" * 36, "info")
        self._set_status("已跳过 · 下载记录中已有", "#22c55e")
        self._last_download_ok = True
        self._last_batch_note = "已下载过"
        self._auto_dl = False
        if not set_batch_progress_note("已下载过"):
            show_cursor_toast("下载", "已下载过", accent="ok")
        self._reset_btns()
        self._report_batch_item_done()

    def _commit_saved_records(self) -> list:
        worker = getattr(self, "_dl_worker", None)
        recs = list(getattr(worker, "_saved_records", []) or []) if worker is not None else []
        if worker is not None:
            worker._saved_records = []
        if not recs:
            return []
        try:
            added = add_records(recs)
        except Exception:
            _log.exception("写入其它视频已下记录失败")
            return []
        if added:
            self._log("防重记录已更新 %d 条" % len(added), "ok")
            self._refresh_record_hint(added)
        return added

    def _on_dl_done(self, save_dir, success_count=0):
        self._commit_saved_records()
        super()._on_dl_done(save_dir, success_count)

    def _on_dl_cancel(self):
        self._commit_saved_records()
        super()._on_dl_cancel()

    def _scan_save_dir(self, folder: str, *, log_result: bool = False) -> list:
        try:
            added = scan_dir(folder)
        except Exception:
            _log.exception("扫描其它视频保存目录失败")
            added = []
        suspects = list(getattr(scan_dir, "last_suspects", []) or [])
        self._refresh_record_hint(added if added else None)
        if log_result:
            if added or suspects:
                bits = []
                if added:
                    bits.append("新增 %d 条" % len(added))
                if suspects:
                    bits.append("待核 %d 条" % len(suspects))
                self._log("已下载：" + "，".join(bits), "ok")
            else:
                self._log("已下载：未发现新记录", "ok")
        return added

    def _open_records_dialog(self, platform: str = ""):
        if not isinstance(platform, str):
            platform = ""
        _open_other_video_records_dialog(self, platform)

    def export_settings(self) -> dict:
        data = super().export_settings()
        data["check_records"] = self._record_skip_enabled()
        plats = {}
        switches = getattr(self, "_info_plat_switches", None) or {}
        saved = getattr(self, "_plat_skip_saved", None) or {}
        for plat in set(saved) | set(switches):
            sw = switches.get(plat)
            if sw is not None:
                try:
                    plats[plat] = bool(sw.isChecked())
                    continue
                except Exception:
                    pass
            if plat in saved:
                plats[plat] = bool(saved[plat])
        if plats:
            data["check_records_plats"] = plats
        return data

    def apply_settings(self, d: dict):
        super().apply_settings(d if isinstance(d, dict) else {})
        if isinstance(d, dict) and "check_records" in d:
            self._set_record_skip(bool(d.get("check_records")))
        if isinstance(d, dict) and isinstance(d.get("check_records_plats"), dict):
            self._apply_info_plat_skip(d.get("check_records_plats") or {})
        path = ""
        try:
            path = (self.save_edit.text() or "").strip()
        except Exception:
            path = ""
        if path:
            self._scan_save_dir(path, log_result=False)


def _open_other_video_records_dialog(page, platform: str = ""):
    """已下记录弹窗。点哪个平台的按钮，就只列出那一段。"""
    platform = (platform or "").strip()
    if platform not in PLAT_ORDER:
        platform = ""
    title = f"记录文件 · {platform}" if platform else title_from_sender(page, "记录文件")
    dlg = RecordListDialog(
        page,
        title,
        _gallery_records_path("other_video"),
        default_size=(820, 740),
        minimum_size=(660, 420),
        size_key="other_video",
        classify=classify_downloaded,
    )
    preview = dlg
    lbl_total = dlg

    def _show_text(entries):
        if platform:
            return format_entries(entries, platforms=(platform,))
        return format_entries(entries)

    def _merge_saved(editor_rows):
        """编辑区只有当前平台。写回时换掉这一段，其它平台保持文件里的原样。"""
        if not platform:
            return list(editor_rows or [])
        kept = [
            e for e in load_entries()
            if (e.get("platform") or "") != platform
        ]
        mine = [
            e for e in (editor_rows or [])
            if (e.get("platform") or "") == platform
        ]
        return kept + mine

    preview.setPlainText(_show_text(load_entries()))

    def _editor_entries():
        return parse_entries(preview.toPlainText())

    def _set_total_text(extra: str = ""):
        rows = _editor_entries()
        n = sum(1 for e in rows if not e.get("suspect"))
        suspects = sum(1 for e in rows if e.get("suspect"))
        text = f"共 {n} 条"
        if suspects:
            text += f" · 待核 {suspects}"
        if not platform:
            counts = {}
            for e in rows:
                if e.get("suspect"):
                    continue
                plat = e.get("platform") or ""
                if plat in PLAT_ORDER:
                    counts[plat] = counts.get(plat, 0) + 1
            bits = [f"{plat} {counts[plat]}" for plat in PLAT_ORDER if counts.get(plat)]
            if bits:
                text += " · " + " · ".join(bits)
        lbl_total.set_count_text(text + (extra or ""))

    preview.textChanged.connect(lambda: _set_total_text())
    _set_total_text()

    def _reload():
        preview.blockSignals(True)
        try:
            preview.setPlainText(_show_text(load_entries()))
        finally:
            preview.blockSignals(False)
        _set_total_text()

    def _make_btn(text, role="plain"):
        return dlg.make_button(text, role)

    def _write_editor():
        rows = _merge_saved(_editor_entries())
        if not save_entries(rows):
            message_box_warn(dlg, "保存失败", "无法写入已下记录文件。")
            return False
        if hasattr(page, "_refresh_record_hint"):
            page._refresh_record_hint()
        return True

    def _do_add_dir():
        start = ""
        try:
            start = (page.save_edit.text() or "").strip()
        except Exception:
            start = ""
        if not start:
            start = os.path.expanduser("~/Downloads")
        folder = QFileDialog.getExistingDirectory(dlg, "选择要扫描的文件夹", start)
        if not folder:
            return
        if hasattr(page, "_scan_save_dir"):
            page._scan_save_dir(folder, log_result=True)
        _reload()

    def _do_add_file():
        def _tell(text, *, warn=False):
            fn = message_box_warn if warn else message_box_info
            QTimer.singleShot(0, lambda t=text, f=fn: f(dlg, "添加记录文件", t))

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
            incoming = read_external(path)
            if incoming is None:
                _tell(f"无法读取该文件：\n{path}", warn=True)
                return
            if not incoming:
                _tell("文件里没有可用记录（需要每行一条文件名，或按 # 即梦 / # LibTV / # XVideos / # Pornhub 分段）。", warn=True)
                return
            current = _merge_saved(_editor_entries())
            merged, added, _changed = merge_external(current, incoming)
            if platform:
                added_names = {e.get("name") for e in merged if e.get("platform") == platform}
                added_here = [name for name in added if name in added_names]
            else:
                added_here = list(added)
            preview.blockSignals(True)
            try:
                preview.setPlainText(_show_text(merged))
            finally:
                preview.blockSignals(False)
            if not save_entries(merged):
                _tell("已读入编辑框，但写入记录文件失败。", warn=True)
                _set_total_text()
                return
            if hasattr(page, "_refresh_record_hint"):
                page._refresh_record_hint(added)
            try:
                if added:
                    page._log("已下载：从文件新增 %d 条记录" % len(added), "ok")
                else:
                    page._log("已下载：文件中无新记录", "ok")
            except Exception:
                pass
            skipped = max(0, len(incoming) - len(added))
            shown = len(added_here)
            extra = f" · 本次新增 {shown} 条"
            if platform and shown != len(added):
                extra += f"（文件里另有 {len(added) - shown} 条归到其它分类）"
            extra += f"，跳过 {skipped} 条已有"
            _set_total_text(extra)
            tell = f"已读 {len(incoming)} 条\n本类新增 {shown} 条"
            if platform and shown != len(added):
                tell += f"\n其它分类新增 {len(added) - shown} 条"
            tell += f"\n跳过 {skipped} 条（已有）"
            _tell(tell)
        except Exception as e:
            _log.exception("添加其它视频记录文件失败")
            _tell(f"导入出错：{e}", warn=True)

    def _scroll_to_sep():
        preview.reveal("-----")

    def _do_organize():
        rows = _merge_saved(_editor_entries())
        preview.blockSignals(True)
        try:
            preview.setPlainText(_show_text(rows))
        finally:
            preview.blockSignals(False)
        if not save_entries(rows):
            message_box_warn(dlg, "保存失败", "无法写回记录文件。")
            _set_total_text()
            return
        if hasattr(page, "_refresh_record_hint"):
            page._refresh_record_hint()
        _set_total_text()
        if any(e.get("suspect") for e in _editor_entries()):
            QTimer.singleShot(0, _scroll_to_sep)

    def _do_save_close():
        if _write_editor():
            dlg.accept()

    btn_add = _make_btn("添加已经下目录", "action")
    btn_add.setToolTip(
        "扫描文件夹里的视频。只记即梦、LibTV、XVideos、Pornhub、MissAV、x.com。"
        "新文件按 [桌面助手][平台] 归类，旧的「_原片 / _成片」按文件名末尾归类。"
        + (f"这个窗口只显示「{platform}」。" if platform else "")
    )
    btn_add.clicked.connect(_do_add_dir)
    dlg.add_left(btn_add)

    btn_add_file = _make_btn("添加记录文件", "action")
    btn_add_file.setToolTip("从其它 .txt 合并记录。可按 # 平台名 分段，也可以一行一个文件名")
    btn_add_file.clicked.connect(_do_add_file)
    dlg.add_left(btn_add_file)

    btn_org = _make_btn("整理记录", "warn")
    if platform:
        btn_org.setToolTip(
            f"只整理「{platform}」。按类型和画质分开，"
            "并把 _2、(2) 另存名挪到分隔线下面（不删除）"
        )
    else:
        btn_org.setToolTip(
            "按即梦 / LibTV / XVideos / Pornhub / MissAV / x.com 重新分组，每组再按类型和画质分开，"
            "并把 _2、(2) 另存名挪到分隔线下面（不删除）"
        )
    btn_org.clicked.connect(_do_organize)
    dlg.add_left(btn_org)

    btn_save = _make_btn("保存并关闭", "primary")
    btn_save.clicked.connect(_do_save_close)
    dlg.add_right(btn_save)

    btn_close = _make_btn("关闭")
    btn_close.clicked.connect(dlg.reject)
    dlg.add_right(btn_close)

    dlg.exec_()
