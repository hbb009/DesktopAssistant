"""Read X streams, DASH media, and complete files from the Windows Chrome blockfile cache."""
import hashlib
import json
import os
import re
import struct
import subprocess
import tempfile
import gzip
import zlib
import io
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urljoin, urlsplit
from pathlib import Path
from dataclasses import dataclass
from collections import Counter
from functools import cached_property


class CacheWatch:
    """缓存一直在写时，等它停一会儿再扫；一直不停就到点也扫。"""

    def __init__(self, quiet=1.2, cap=4.0):
        self.quiet = quiet
        self.cap = cap
        self.token = None
        self.pending = None
        self.since = None
        self.changed = None

    def due(self, token, now):
        if token is None or token == self.token:
            self.pending = self.since = self.changed = None
            return False
        if token != self.pending:
            self.pending = token
            self.changed = now
            if self.since is None:
                self.since = now
        return now - self.changed >= self.quiet or now - self.since >= self.cap

    def ack(self, token):
        self.token = token
        self.pending = self.since = self.changed = None


def shared(path, *, exclusive=False, unbuffered=False):
    buffering = 0 if unbuffered else -1
    if os.name != "nt":
        return open(path, "rb", buffering=buffering)
    import ctypes
    import msvcrt
    from ctypes import wintypes as w
    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    handle = create(str(path), 0x80000000, 0 if exclusive else 7, None, 3, 0, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb", buffering=buffering)


def read(root, addr, size):
    kind = addr >> 28
    if kind == 8:
        name, offset = f"f_{addr & 0xfffffff:06x}", 0
    elif kind in (10, 11, 12):
        block = (256, 1024, 4096)[kind - 10]
        name = f"data_{(addr >> 16) & 255}"
        offset = 8192 + block * (addr & 65535)
        if size > block * (1 + ((addr >> 24) & 3)):
            raise ValueError("缓存块长度异常")
    else:
        raise ValueError("未知缓存块")
    if not 0 < size <= 64 * 1024**2:
        raise ValueError("分片长度异常")
    with shared(root / name) as f:
        f.seek(offset)
        data = f.read(size)
    if len(data) != size:
        raise ValueError("分片已失效，请重新扫描")
    return data


@dataclass
class Part:
    root: Path
    offset: int
    key: bytes
    addr: int
    size: int
    stamp: float

    def payload(self, *, locked_raw=None):
        if locked_raw is not None:
            if locked_raw[self.offset:self.offset+len(self.key)] != self.key:
                raise ValueError("缓存已变化")
            return read(self.root, self.addr, self.size)
        with shared(self.root / "data_1", unbuffered=True) as f:
            # Ignore LRU and hit counters, which change during normal playback.
            def validate():
                f.seek(self.offset)
                current = f.read(len(self.key))
                if current[20:88] != self.key[20:88] or current[96:] != self.key[96:]:
                    raise ValueError("缓存已变化，请重新扫描")
            validate()
            data = read(self.root, self.addr, self.size)
            validate()
            return data


@dataclass
class Clip:
    media_id: str
    resolution: str
    seconds: float
    video: list
    audio: list
    status: str
    stamp: float
    size: int
    source: str = "X"
    extension: str = ""
    image: bytes = b""
    codec: str = "avc1"

    @cached_property
    def media_version(self):
        """每次扫描生成新的 Clip。忽略访问计数，区分同大小的分片替换和音轨变化。"""
        def version(track):
            digest = hashlib.sha256()
            for part in track:
                if part is None:
                    digest.update(b"-")
                    continue
                digest.update(struct.pack("<QII", part.offset, part.addr, part.size))
                digest.update(part.key[20:88])
                digest.update(part.key[96:])
            return digest.digest()
        return version(self.video), version(self.audio)


CHUNK = 1024 * 1024
_IMAGE_BRANDS = {b"avif", b"avis", b"heic", b"heix", b"mif1", b"msf1"}


def valid_chunk(info, size):
    """SparseControl stores a bit per written KiB plus a partial tail."""
    if len(info) != 192 or not 0 < size <= CHUNK:
        return False
    blocks, tail = divmod(size, 1024)
    mask = (1 << blocks) - 1
    return ((int.from_bytes(info[64:], "little") & mask) == mask and
            (not tail or struct.unpack_from("<ii", info, 16) == (blocks, tail)))


def cached_files(root, raw):
    # Match child keys to their exact parent, including query and cache partition.
    parents, groups = {}, {}
    for k in range(8192, len(raw) - 255, 256):
        state, stamp, length = struct.unpack_from("<iqI", raw, k + 20)
        if state or not 0 < length <= 928 or k + 96 + length > len(raw):
            continue
        key = raw[k+96:k+96+length]
        if b"http" not in key or b"\0" in key:
            continue
        # 独立视频不按网址、后缀或编码目录筛选。先核对容器和分块，再由 ffprobe 确认视频轨。
        ts = stamp / 1e6 - 11644473600
        if not 0 < ts < 4102444800:
            continue
        sizes = struct.unpack_from("<4I", raw, k+40)
        addrs = struct.unpack_from("<4I", raw, k+56)
        part = Part(root, k, raw[k:k+96+length], addrs[1], sizes[1], ts)
        if key.startswith(b"Range_"):
            fields = key[6:].rsplit(b":", 2)
            if len(fields) != 3 or not re.fullmatch(rb"[0-9a-fA-F]{1,8}", fields[2]):
                continue
            parent, signature, index = fields
            if sizes[2] != 192:
                continue
            try:
                info = read(root, addrs[2], sizes[2])
            except (OSError, ValueError):
                continue
            if valid_chunk(info, part.size):
                groups.setdefault((parent, signature), {})[int(index, 16)] = part
        elif sizes[0] and sizes[0] <= 65536:
            parents[key] = (part, addrs[0], sizes[0])
            if sizes[1] >= 4096 and addrs[1] >> 28 == 8:
                groups[key, b""] = {0: part}

    for (key, signature), chunks in groups.items():
        if key not in parents or 0 not in chunks:
            continue
        parent, addr, size = parents[key]
        try:
            magic = read(root, chunks[0].addr, min(16, chunks[0].size))
            header = read(root, addr, size)
        except (OSError, ValueError):
            continue
        if len(magic) >= 12 and magic[4:8] == b"ftyp":
            if magic[8:12] in _IMAGE_BRANDS:
                continue
            ext = ".mp4"
        elif magic.startswith(b"\x1aE\xdf\xa3"):
            ext = ".webm"
        else:
            continue
        length = re.search(rb"(?i)content-range:\s*bytes\s+\d+-\d+/(\d{1,14})", header)
        if not length and not signature and b" 206 " not in header:
            length = re.search(rb"(?i)content-length:\s*(\d{1,14})", header)
        if not length:
            continue
        total = int(length[1])
        count = (total + CHUNK - 1) // CHUNK if signature else 1
        if not total or len(chunks) != count or any(
                i >= count or part.size != (min(CHUNK, total-i*CHUNK) if signature else total)
                for i, part in chunks.items()):
            continue
        # 小型 fMP4 初始化段只有轨道信息，即使包含时长也不能单独播放。
        if ext == ".mp4" and total <= 256 * 1024:
            try:
                body = read(root, chunks[0].addr, total)
            except (OSError, ValueError):
                continue
            boxes = {name for name, *_ in _boxes(body, 0, total)}
            if b"moov" in boxes and b"mdat" not in boxes:
                continue
        source = re.search(rb"https?://([a-zA-Z0-9.-]+)", key)
        host = source[1].decode().removeprefix("www.") if source else "Web"
        if b"video.twimg.com/" in key:
            host = "X"
        ident = hashlib.sha256(key + signature).hexdigest()[:16]
        yield Clip(ident, "", 0, [chunks[i] for i in range(count)], [], "",
                   max(p.stamp for p in chunks.values()), total, host, ext)


def write_file(path, clip):
    with path.open("wb") as f:
        for part in clip.video:
            f.write(part.payload())
    if path.stat().st_size != clip.size:
        raise ValueError("缓存长度变化，请重新扫描")


def probe_file(path, clip):
    from utils.region_recorder import find_ffprobe
    probe = find_ffprobe()
    if not probe:
        return False
    fmt = "mov" if clip.extension == ".mp4" else "matroska"
    proc = subprocess.run([probe, "-v", "error", "-protocol_whitelist", "file", "-f", fmt,
                           "-select_streams", "V:0", "-show_entries",
                           "stream=width,height,duration:format=duration", "-of", "json", str(path)],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode:
        return False
    data = json.loads(proc.stdout)
    streams = data.get("streams")
    if not streams:
        return False
    stream = streams[0]
    seconds = float(data.get("format", {}).get("duration") or stream.get("duration") or 0)
    if not 0 < seconds < 1e7 or not stream.get("width") or not stream.get("height"):
        return False
    clip.resolution = f"{stream['width']}x{stream['height']}"
    clip.seconds = seconds
    return True


def _file_version(clip):
    """复用探测结果前核对分块和实际文件，不能只比较 URL。"""
    digest = hashlib.sha256()
    for part in clip.video:
        digest.update(part.key[20:88])
        if part.addr >> 28 == 8:
            path = external_file(part.root, part.addr)
        else:
            path = part.root / f"data_{(part.addr >> 16) & 255}"
        stat = path.stat()
        digest.update(struct.pack("<QQ", stat.st_mtime_ns, stat.st_size))
    return (clip.video[0].root, clip.media_id, digest.digest())


def scan_files(root, raw, *, cancelled=lambda: False, metadata=None):
    for clip in cached_files(root, raw):
        if cancelled():
            return
        try:
            if metadata is not None:
                version = _file_version(clip)
                if version in metadata:
                    clip.resolution, clip.seconds = metadata[version]
                    yield clip
                    continue
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / ("media" + clip.extension)
                write_file(path, clip)
                if cancelled():
                    return
                if not probe_file(path, clip):
                    continue
            if metadata is not None and version == _file_version(clip):
                if len(metadata) >= 256:
                    metadata.pop(next(iter(metadata)))
                metadata[version] = (clip.resolution, clip.seconds)
            yield clip
        except (OSError, ValueError, subprocess.SubprocessError):
            continue



def scan(root, *, cancelled=lambda: False, metadata=None):
    with shared(root / "data_1") as f:
        raw = f.read(128 * 1024**2)
    clips = stream_clips(root, raw)
    if not cancelled():
        clips.extend(dash_clips(root, raw, cancelled=cancelled))
    if not cancelled():
        clips.extend(scan_files(root, raw, cancelled=cancelled, metadata=metadata))
    return sorted(clips, key=lambda c: -c.stamp)


def _stream_parts(root, raw):
    # 分区前缀可能跨过首个 256 字节块，从条目起点读取完整键。
    prefix = b"https://video.twimg.com/"
    for k in range(8192, len(raw) - 255, 256):
        state, stamp, length = struct.unpack_from("<iqI", raw, k + 20)
        if state or not 0 < length <= 928 or k + 96 + length > len(raw):
            continue
        full = raw[k+96:k+96+length]
        if prefix not in full or full.startswith(b"Range_") or b"\0" in full:
            continue
        key = full.rsplit(None, 1)[-1].split(b"?", 1)[0]
        if not key.startswith(prefix):
            continue
        path = key[len(prefix)-1:].decode("ascii", "ignore")
        size = struct.unpack_from("<I", raw, k+44)[0]
        addr = struct.unpack_from("<I", raw, k+60)[0]
        ts = stamp / 1e6 - 11644473600
        if not 0 < ts < 4102444800 or not size:
            continue
        if addr >> 28 == 8:
            try:
                if external_file(root, addr).stat().st_size != size:
                    continue
            except OSError:
                continue
        yield path, Part(root, k, raw[k:k+96+length], addr, size, ts)


def _audio_rank(track, bitrate):
    media = track[1:]
    coverage = sum(p is not None for p in media) / max(1, len(media))
    return coverage, bool(track and track[0]), int(bitrate) if str(bitrate).isdigit() else 0


def stream_clips(root, raw, *, locked=False, entries=None):
    parts = {}
    for path, part in (_stream_parts(root, raw) if entries is None else entries):
        if path not in parts or part.stamp > parts[path].stamp:
            parts[path] = part

    groups = {}
    for path, part in parts.items():
        m = re.fullmatch(r"/\w+/(\d+)/(?:pu/)?pl/(avc1|hvc1|mp4a)/([\dx]+)/[^/]+\.m3u8", path)
        if not m:
            continue
        mid, codec, quality = m.groups()
        try:
            data = part.payload(locked_raw=raw if locked else None)
            if data.startswith(b"\x1f\x8b"):
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
                    data = f.read(1024**2)
            text = data.decode()
        except (OSError, ValueError, EOFError, zlib.error):
            continue
        if "#EXT-X-ENDLIST" not in text or "#EXT-X-KEY" in text:
            continue
        paths = re.findall(r'(/\w+/\d+/(?:pu/)?(?:vid|aud)/[\w./-]+\.(?:mp4|m4s))', text)
        times = re.findall(r"#EXTINF:(\d+(?:\.\d+)?)", text)
        if not times or len(paths) != len(times)+1 or not all(
                s.split("/")[2] == mid for s in paths):
            continue
        track = [parts.get(s) for s in paths]
        duration = sum(map(float, times))
        if not 0 < duration <= 86400 or len(times) > 20000:
            continue
        pair = groups.setdefault(mid, ([], []))
        pair[codec == "mp4a"].append((quality, duration, track, part.stamp, codec))

    clips = []
    for mid, (videos, audios) in groups.items():
        for quality, duration, video, stamp, codec in videos:
            if not any(video[1:]):
                continue  # 仅有初始化段或共用音轨，未缓存视频内容
            choices = [a for a in audios if abs(a[1] - duration) < 0.5]
            # 多条音轨都缺片时按正片覆盖率选择；码率按数值比较。
            audio = max(choices, key=lambda a: _audio_rank(a[2], a[0]))[2] if choices else []
            clips.append(_clip(mid, quality, duration, video, audio, stamp, codec))
    have = {(c.media_id, c.resolution, c.codec) for c in clips}
    clips.extend(segment_clips(parts, have))
    return clips


# /amplify_video/<id>/vid/avc1/<起毫秒>/<止毫秒>/<分辨率>/<文件>
_TIMED_SEG = re.compile(
    r"^/\w+/(\d+)/(?:pu/)?(vid|aud)/(avc1|hvc1|mp4a)/(\d+)/(\d+)/([\dx]+)/[^/]+\.(?:mp4|m4s)$")


def segment_clips(parts, have):
    """播放列表的 pl/ 目录经常不进磁盘缓存。分片仍在 vid/、aud/ 的时间目录下。"""
    groups = {}
    for path, part in parts.items():
        m = _TIMED_SEG.fullmatch(path)
        if not m:
            continue
        mid, track, codec, t0, t1, quality = m.groups()
        if track == "aud" and (codec != "mp4a" or not quality.isdigit()):
            continue
        if track == "vid" and (codec == "mp4a" or not re.fullmatch(r"\d+x\d+", quality)):
            continue
        groups.setdefault((mid, track, codec, quality), []).append((int(t0), int(t1), part))
    videos, audios = {}, {}
    for (mid, track, _codec, quality), items in groups.items():
        (videos if track == "vid" else audios).setdefault(mid, []).append((quality, items, _codec))

    clips = []
    for mid, tracks in videos.items():
        for quality, items, codec in tracks:
            if (mid, quality, codec) in have:
                continue
            timed = _timed_track(items)
            if not timed or not any(timed[1][1:]):
                continue
            duration, video, stamp = timed
            step = _segment_step(items)
            choices = []
            for aq, audio_items, _ in audios.get(mid, []):
                aligned, audio_stamp = _align_track(audio_items, duration, step)
                if any(aligned[1:]):
                    choices.append((int(aq), aligned, audio_stamp))
            if choices:
                _aq, audio, audio_stamp = max(
                    choices, key=lambda a: _audio_rank(a[1], a[0]))
                stamp = max(stamp, audio_stamp)
            else:
                audio = []
            clips.append(_clip(mid, quality, duration, video, audio, stamp, codec))
    return clips


def _segment_step(items):
    steps = [t1 - t0 for t0, t1, _part in items if t1 > t0]
    return Counter(steps).most_common(1)[0][0] if steps else 0


def _timed_track(items):
    step = _segment_step(items)
    ends = [t1 for _t0, t1, _part in items if t1 > 0]
    if not 100 <= step <= 60_000 or not ends:
        return None
    end = max(ends)
    if end > 24 * 3600 * 1000 or (end + step - 1) // step > 20000:
        return None
    track, stamp = _align_track(items, end / 1000, step)
    return end / 1000, track, stamp


def _align_track(items, duration, step):
    # 按实际区间衔接，音频和视频分片的时长可能不同，最后一片经常更短。
    init, media, stamp = None, {}, 0
    end = round(duration * 1000)
    for t0, t1, part in items:
        if t0 == t1 == 0:
            if init is None or part.stamp > init.stamp:
                init = part
        elif 0 <= t0 < t1 and t0 < end:
            old = media.get(t0)
            if old is None or part.stamp > old[1].stamp:
                media[t0] = (t1, part)
    track = [init]
    cursor = 0
    for start, (stop, part) in sorted(media.items()):
        if start < cursor:
            return [init, None], 0
        if start > cursor:
            track.extend([None] * max(1, round((start - cursor) / step)))
        track.append(part)
        cursor = stop
        stamp = max(stamp, part.stamp)
    if cursor < end:
        track.extend([None] * max(1, round((end - cursor) / step)))
    return track, stamp


def _media_ready(video, audio):
    """初始化段不在磁盘上时，正片分片本身仍能还原。"""
    return (bool(video[1:]) and bool(audio[1:]) and all(video[1:]) and all(audio[1:])
            and (video[0] is None or audio[0] is None))


def _clip(mid, quality, duration, video, audio, stamp, codec):
    present = [p for p in video + audio if p]
    if _media_ready(video, audio):
        status = ""
    else:
        missing = len(video + audio) - len(present)
        status = f"缺 {missing} 片" if missing else ""
        if not audio:
            status = status or "缺音轨"
    return Clip(mid, quality, duration, video, audio, status,
                max([stamp] + [p.stamp for p in present]),
                sum(p.size for p in present), codec=codec)


def _tag(value):
    return str(value).rsplit("}", 1)[-1]


def _kids(elem, name):
    return [child for child in list(elem) if _tag(child.tag) == name]


def _iso_seconds(value):
    match = re.fullmatch(
        r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?",
        (value or "").strip())
    if not match:
        return 0.0
    days, hours, minutes, seconds = match.groups()
    return (int(days or 0) * 86400 + int(hours or 0) * 3600
            + int(minutes or 0) * 60 + float(seconds or 0))


def _dash_fill(template, values):
    def repl(match):
        if match.group(0) == "$$":
            return "$"
        name, fmt = match.group(1), match.group(2)
        if name not in values:
            return match.group(0)
        if fmt:
            if int(fmt[1:-1] or 0) > 32:
                raise ValueError("Invalid DASH format width")
            return format(int(values[name]), fmt[1:])
        return str(values[name])

    return re.sub(r"\$\$|\$([A-Za-z]+)(%[0-9]*d)?\$", repl, template)


def _resource_url(key):
    found = re.findall(rb"https?://[^\s]+", key)
    if not found:
        return ""
    return found[-1].decode("ascii", "ignore").split("#", 1)[0].split("?", 1)[0]


def _frame_host(key):
    """缓存键里的第一个地址是打开页面的站点，后面才是 CDN 上的媒体。"""
    found = re.findall(rb"https?://[^\s]+", key)
    if not found:
        return "Web"
    host = (urlsplit(found[0].decode("ascii", "ignore")).hostname or "").lower()
    return host.removeprefix("www.") or "Web"


def _norm_url(url):
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    return host + unquote(parts.path)


def _http_parts(root, raw, cancelled):
    found = []
    for k in range(8192, len(raw) - 255, 256):
        if cancelled():
            return []
        state, stamp, length = struct.unpack_from("<iqI", raw, k + 20)
        if state or not 0 < length <= 928:
            continue
        key = raw[k+96:k+96+length]
        if key.startswith(b"Range_") or b"http" not in key or b"\0" in key:
            continue
        url = _resource_url(key)
        if not url or not url.lower().endswith((".mpd", ".m4s", ".mp4", ".m4a", ".cmfv", ".cmfa")):
            continue
        ts = stamp / 1e6 - 11644473600
        if not 0 < ts < 4102444800:
            continue
        size = struct.unpack_from("<I", raw, k+44)[0]
        addr = struct.unpack_from("<I", raw, k+60)[0]
        if not size:
            continue
        kind = addr >> 28
        if kind == 8:
            try:
                if external_file(root, addr).stat().st_size != size:
                    continue
            except OSError:
                continue
        elif kind not in (10, 11, 12):
            continue
        part = Part(root, k, raw[k:k+96+length], addr, size, ts)
        try:
            found.append((_norm_url(url), part, _frame_host(key), url))
        except ValueError:
            continue
    return found


def _segment_refs(template, period_s):
    if not template.get("media"):
        return None
    timescale = int(template.get("timescale") or "1")
    start = int(template.get("startNumber") or "1")
    if timescale <= 0:
        return None
    timeline = _kids(template, "SegmentTimeline")
    if timeline:
        clock, number, refs = 0, start, []
        for item in _kids(timeline[0], "S"):
            if item.get("t") is not None:
                clock = int(item.get("t"))
            step = int(item.get("d") or "0")
            if step <= 0:
                return None
            repeat = int(item.get("r") or "0")
            if repeat < 0:
                remain = int(round(period_s * timescale)) - clock
                repeat = max(0, (remain + step - 1) // step - 1)
            for _ in range(repeat + 1):
                refs.append((number, clock))
                number += 1
                clock += step
                if len(refs) > 20000:
                    return None
        return refs or None
    step = int(template.get("duration") or "0")
    if step <= 0 or period_s <= 0:
        return None
    end = template.get("endNumber")
    if end is not None:
        count = int(end) - start + 1
    else:
        count = (int(round(period_s * timescale)) + step - 1) // step
    if not 0 < count <= 20000:
        return None
    return [(start + i, None) for i in range(count)]


def _base_url(elem, parent):
    urls = [child.text.strip() for child in _kids(elem, "BaseURL")
            if child.text and child.text.strip()]
    return urljoin(parent, urls[0]) if urls else parent


def _media_kind(aset, rep):
    content = (aset.get("contentType") or "").lower()
    mime = (rep.get("mimeType") or aset.get("mimeType") or "").lower()
    if content == "image" or mime.startswith("image/"):
        return ""
    if content == "audio" or mime.startswith("audio/"):
        return "audio" if not mime or mime.startswith("audio/mp4") else ""
    if content == "video" or mime.startswith("video/"):
        return "video" if not mime or mime.startswith("video/mp4") else ""
    return ""


def _locate(newest, base, template, values):
    if not template:
        return None
    return _part_of(newest, urljoin(base, _dash_fill(template, values)))


def _part_of(newest, url):
    item = newest.get(_norm_url(url))
    return item[0] if item else None


def _mpd_clips(text, mpd_url, frame, newest):
    root = ET.fromstring(text)
    if _tag(root.tag) != "MPD":
        return []
    fallback = _iso_seconds(root.get("mediaPresentationDuration"))
    base = _base_url(root, mpd_url)
    clips = []
    for period in _kids(root, "Period"):
        seconds = _iso_seconds(period.get("duration")) or fallback
        if not 0 < seconds <= 86400:
            continue
        period_base = _base_url(period, base)
        media_id = hashlib.sha256(
            f"{_norm_url(mpd_url)}|{period.get('id') or '0'}".encode()).hexdigest()[:16]
        videos, audios = [], []
        for aset in _kids(period, "AdaptationSet"):
            aset_base = _base_url(aset, period_base)
            for rep in _kids(aset, "Representation"):
                if _kids(aset, "ContentProtection") or _kids(rep, "ContentProtection"):
                    continue
                kind = _media_kind(aset, rep)
                templates = _kids(rep, "SegmentTemplate") or _kids(aset, "SegmentTemplate")
                if not kind or not templates:
                    continue
                template = templates[0]
                refs = _segment_refs(template, seconds)
                if not refs:
                    continue
                rep_base = _base_url(rep, aset_base)
                common = {"RepresentationID": rep.get("id") or "",
                          "Bandwidth": rep.get("bandwidth") or "0"}
                init = _locate(newest, rep_base, template.get("initialization"),
                               dict(common, Number=refs[0][0], Time=0))
                media = [_locate(newest, rep_base, template.get("media"),
                                 dict(common, Number=number, **({} if clock is None else {"Time": clock})))
                         for number, clock in refs]
                if not any(media):
                    continue
                track = [init, *media]
                if kind == "audio":
                    audios.append((rep.get("bandwidth") or "0", track))
                    continue
                width, height = rep.get("width"), rep.get("height")
                if not width or not height:
                    continue
                codec = rep.get("codecs") or aset.get("codecs") or ""
                videos.append((f"{int(width)}x{int(height)}", track, codec))
        for quality, track, codec in videos:
            choices = audios
            audio = max(choices, key=lambda item: _audio_rank(item[1], item[0]))[1] if choices else []
            clip = _clip(media_id, quality, seconds, track, audio, 0, "hvc1" if codec.lower().startswith(("hvc1", "hev1")) else "avc1")
            clip.source = frame
            family = codec.lower()
            if (clip.status == "" and track[0] is None
                    and not any(tag in family for tag in ("avc1", "avc3", "hvc1", "hev1"))):
                clip.status = "缺初始化"
            clips.append(clip)
    return clips


def dash_clips(root, raw, *, locked=False, cancelled=lambda: False):
    """Steam 这类页面把正片放在 DASH 清单里。分片开头是 styp，不是整段 mp4。"""
    grouped = {}
    for norm, part, frame, url in _http_parts(root, raw, cancelled):
        grouped.setdefault(frame, {}).setdefault(norm, []).append((part, frame, url))
    clips = []
    for frame, resources in grouped.items():
        newest = {norm: max(items, key=lambda item: item[0].stamp)
                  for norm, items in resources.items()}
        for norm, (part, _, url) in newest.items():
            if cancelled():
                return []
            if not norm.lower().endswith(".mpd") or part.size > 2_000_000:
                continue
            try:
                data = part.payload(locked_raw=raw if locked else None)
                if data.startswith(b"\x1f\x8b"):
                    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                        data = stream.read(2_000_001)
                if b"<!DOCTYPE" in data or len(data) > 2_000_000 or b"<MPD" not in data[:4000]:
                    continue
                clips.extend(_mpd_clips(data.decode("utf-8", "replace"), url, frame, newest))
            except (OSError, ValueError, ET.ParseError, EOFError, zlib.error, OverflowError):
                continue
    return clips


def external_file(root, addr):
    if addr >> 28 != 8:
        raise ValueError("不能删除 Chrome 共用数据块")
    return root / f"f_{addr & 0xfffffff:06x}"


def delete_clip(root, clip, *, variants=None):
    """清除同一来源、同一视频 ID 的所有画质的独立媒体文件。永不修改索引或共用数据块。"""
    if os.name != "nt":
        raise RuntimeError("仅支持 Windows Chrome 缓存")
    root = Path(root)
    if root.name != "Cache_Data" or root.parent.name != "Cache":
        raise ValueError("缓存目录不正确")
    try:
        with shared(root / "index", exclusive=True) as index, shared(
                root / "data_1", exclusive=True) as entries:
            if index.read(4) != bytes.fromhex("c3ca03c1"):
                raise ValueError("不支持此 Chrome 缓存格式")
            raw = entries.read(128 * 1024**2 + 1)
            if len(raw) > 128 * 1024**2:
                raise ValueError("缓存索引过大，无法安全核对")
            return _delete_verified(root, raw, clip, variants)
    except PermissionError as exc:
        raise RuntimeError("缓存被占用或无权限，请完全退出 Chrome 后重试") from exc


def _other_references(raw, parts):
    """扫描所有有效条目的四个数据流，包括未识别为视频的缓存和不完整的分块。"""
    targets = {p.addr for p in parts.values() if p.addr >> 28 == 8}
    for offset in range(8192, len(raw) - 255, 256):
        state, _, length = struct.unpack_from("<iqI", raw, offset + 20)
        if state or not length:
            continue
        for slot, addr in enumerate(struct.unpack_from("<4I", raw, offset + 56)):
            if addr in targets and not (slot == 1 and offset in parts and parts[offset].addr == addr):
                yield addr


def _delete_verified(root, raw, clip, variants=None):
    # 一次加锁复核整组。逐个画质删除会让共用音轨失效，或让旧分片重新出现。
    entries = []
    if clip.extension:
        candidates = list(cached_files(root, raw))
    elif clip.source != "X":
        candidates = dash_clips(root, raw, locked=True)
    else:
        entries = list(_stream_parts(root, raw))
        candidates = stream_clips(root, raw, locked=True, entries=entries)
    key = (clip.source, clip.media_id)
    targets = [c for c in candidates if (c.source, c.media_id) == key]
    expected = list(variants) if variants is not None else [clip]
    if not expected or clip not in expected or (variants is not None and len(targets) != len(expected)):
        raise ValueError("缓存画质已变化，请重新扫描")
    unmatched = targets.copy()
    for old in expected:
        match = next((c for c in unmatched if (old.source, old.media_id) == key
                      and c.extension == old.extension and (clip.extension or c.resolution == old.resolution)
                      and c.video == old.video and c.audio == old.audio), None)
        if match is None:
            raise ValueError("缓存已变化，请重新扫描")
        unmatched.remove(match)

    used = {p.addr for c in candidates if (c.source, c.media_id) != key
            for p in c.video + c.audio if p}
    parts = {p.offset: p for c in targets for p in c.video + c.audio if p}
    # 同一路径可能有多个缓存副本，扫描只显示最新的。旧副本也必须一起处理。
    paths = {path for path, p in entries if p.offset in parts}
    for path, part in entries:
        if path in paths or (_TIMED_SEG.fullmatch(path) and path.split("/")[2] == clip.media_id):
            parts[part.offset] = part
        else:
            used.add(part.addr)
    used.update(_other_references(raw, parts))
    videos = [p for c in targets for p in (c.video if clip.extension else c.video[1:]) if p]
    if not videos or any(p.addr >> 28 != 8 or p.addr in used for p in videos):
        raise ValueError("部分画质含其他视频共用或内嵌的数据块，无法安全删除全部画质")
    files = {}
    for part in parts.values():
        if part.addr >> 28 != 8 or part.addr in used:
            continue
        path = external_file(root, part.addr)
        stat = path.lstat()
        if (getattr(stat, "st_file_attributes", 0) & 0x400 or not path.is_file()
                or stat.st_size != part.size or stat.st_nlink != 1):
            raise ValueError("缓存文件已变化，请重新扫描")
        files[path] = part.size
    removed = 0
    for path, size in files.items():
        try:
            path.unlink()
        except OSError as exc:
            raise RuntimeError(f"已清除 {removed} 字节，部分文件删除失败：{exc}") from exc
        removed += size
    return removed


def track_file(path, parts):
    with path.open("wb") as f:
        for i, part in enumerate(parts):
            data = part.payload()
            if data[4:8] not in ((b"ftyp",) if i == 0 else (b"styp", b"moof", b"sidx")):
                raise ValueError("无效媒体分片，请重新扫描")
            f.write(data)


def _boxes(data, start, end):
    off = start
    while off + 8 <= end:
        size = int.from_bytes(data[off:off + 4], "big")
        name = data[off + 4:off + 8]
        hdr = 8
        if size == 1 and off + 16 <= end:
            size = int.from_bytes(data[off + 8:off + 16], "big")
            hdr = 16
        if size < hdr or off + size > end:
            break
        yield name, off, size, hdr
        off += size


def _nested(data, want):
    def walk(start, end, depth=0):
        if depth > 8:
            raise ValueError("分片嵌套过深")
        for name, off, size, hdr in _boxes(data, start, end):
            if name == want:
                return data[off + hdr:off + size]
            if name in (b"moof", b"traf"):
                found = walk(off + hdr, off + size, depth + 1)
                if found is not None:
                    return found
        return None
    found = walk(0, len(data))
    if found is None:
        raise ValueError("无效媒体分片，请重新扫描")
    return found


def fragment_samples(data):
    """一个 fMP4 分片里的样本。初始化段缺失时，画面参数在这些样本里。"""
    body = _nested(data, b"tfhd")
    flags = int.from_bytes(body[:4], "big") & 0xFFFFFF
    p = 8
    default = None
    if flags & 0x1:
        p += 8
    if flags & 0x2:
        p += 4
    if flags & 0x8:
        p += 4
    if flags & 0x10:
        default = int.from_bytes(body[p:p + 4], "big")
    body = _nested(data, b"trun")
    flags = int.from_bytes(body[:4], "big") & 0xFFFFFF
    count = int.from_bytes(body[4:8], "big")
    p = 8
    if flags & 0x1:
        p += 4
    if flags & 0x4:
        p += 4
    fields = (flags & 0xF00).bit_count()
    if not 0 < count <= 200000 or p + count * fields * 4 > len(body):
        raise ValueError("分片样本表异常")
    sizes = []
    for _ in range(count):
        size = default
        if flags & 0x100:
            p += 4
        if flags & 0x200:
            size = int.from_bytes(body[p:p + 4], "big")
            p += 4
        if flags & 0x400:
            p += 4
        if flags & 0x800:
            p += 4
        if not size:
            raise ValueError("无效媒体分片，请重新扫描")
        sizes.append(size)
    media = _nested(data, b"mdat")
    if sum(sizes) != len(media):
        raise ValueError("无效媒体分片，请重新扫描")
    off, samples = 0, []
    for size in sizes:
        samples.append(media[off:off + size])
        off += size
    return samples


def annexb_sample(sample):
    out, off = bytearray(), 0
    while off + 4 <= len(sample):
        n = int.from_bytes(sample[off:off + 4], "big")
        if n < 1 or off + 4 + n > len(sample):
            raise ValueError("无效视频分片，请重新扫描")
        out += b"\x00\x00\x00\x01" + sample[off + 4:off + 4 + n]
        off += 4 + n
    if off != len(sample) or not out:
        raise ValueError("无效视频分片，请重新扫描")
    return bytes(out)


_AAC_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000)


def _aac_channels(sample):
    kind = sample[0] >> 5
    return 1 if kind == 0 else 2


def _adts(frame, rate, channels):
    index = _AAC_RATES.index(rate)
    n = len(frame) + 7
    if n > 8191:
        raise ValueError("音频帧长度异常")
    return bytes((
        0xFF, 0xF1,
        (1 << 6) | (index << 2) | ((channels >> 2) & 1),
        ((channels & 3) << 6) | ((n >> 11) & 3),
        (n >> 3) & 0xFF,
        ((n & 7) << 5) | 0x1F,
        0xFC,
    )) + frame


def _write_annexb(path, parts):
    frames = 0
    with path.open("wb") as f:
        for part in parts:
            for sample in fragment_samples(part.payload()):
                f.write(annexb_sample(sample))
                frames += 1
    if not frames:
        raise ValueError("无效视频分片，请重新扫描")
    return frames


def _write_adts(path, parts, seconds):
    # 先统计帧数，再逐段写出，避免整条音轨常驻内存。
    count = 0
    for part in parts:
        samples = fragment_samples(part.payload())
        if not count:
            channels = _aac_channels(samples[0])
        count += len(samples)
    if not count:
        raise ValueError("无效音频分片，请重新扫描")
    measured = 1024 * count / seconds if seconds else 48000
    rate = min(_AAC_RATES, key=lambda item: abs(item - measured))
    with path.open("wb") as f:
        for part in parts:
            for sample in fragment_samples(part.payload()):
                f.write(_adts(sample, rate, channels))


def run_ffmpeg(args, timeout):
    from utils.region_recorder import find_ffmpeg
    ff = find_ffmpeg()
    if not ff:
        raise ValueError("未找到 FFmpeg")
    result = subprocess.run([ff, "-nostdin", "-v", "error", "-xerror", *args],
                            capture_output=True, timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("FFmpeg 处理失败，请重新播放并扫描")
    return result.stdout


def _video_format(clip):
    return "hevc" if clip.codec == "hvc1" else "h264"


def thumbnail(clip):
    if clip.extension:
        if clip.image or not clip.video:
            return clip.image
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ("media" + clip.extension)
            write_file(path, clip)
            return make_image(path)
    if not clip.video:
        return b""
    with tempfile.TemporaryDirectory() as tmp:
        # 拖动播放进度或中途切换画质时，第一段可能没有写入磁盘。
        first = next((p for p in clip.video[1:] if p is not None), None)
        if first is None:
            return b""
        if clip.video[0] is None:
            raw = Path(tmp) / "v.h264"
            _write_annexb(raw, [first])
            return run_ffmpeg(["-f", _video_format(clip), "-r", "24", "-i", str(raw),
                               "-frames:v", "1", "-vf",
                               "scale=144:96:force_original_aspect_ratio=decrease",
                               "-f", "image2pipe", "-vcodec", "png", "pipe:1"], 10)
        v = Path(tmp) / "v.mp4"
        track_file(v, [clip.video[0], first])
        return make_image(v)


def make_image(v):
    return run_ffmpeg(["-protocol_whitelist", "file", "-i", str(v),
                       "-frames:v", "1", "-vf", "scale=144:96:force_original_aspect_ratio=decrease",
                       "-f", "image2pipe", "-vcodec", "png", "pipe:1"], 10)


def _stream_base(clip):
    if clip.source == "X":
        return f"X_{clip.media_id}_{clip.resolution}"
    label = re.sub(r"[^\w.-]+", "_", clip.source).strip("._") or "Web"
    return f"{label}_{clip.media_id}_{clip.resolution}"


def export_clip(clip, folder):
    if clip.status:
        raise ValueError(clip.status)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        v, a, out = [Path(tmp) / name for name in ("v.mp4", "a.mp4", "merged.mp4")]
        if clip.extension:
            out = Path(tmp) / ("media" + clip.extension)
            write_file(out, clip)
            fmt = "mov" if clip.extension == ".mp4" else "matroska"
            run_ffmpeg(["-protocol_whitelist", "file", "-f", fmt, "-i", str(out),
                        "-map", "0:V:0", "-map", "0:a?", "-c", "copy", "-f", "null", "-"], 300)
            base = f"Chrome_{clip.media_id}_{clip.resolution}"
        else:
            if not clip.video or not clip.audio or not all(clip.video[1:] + clip.audio[1:]):
                raise ValueError("缺少音视频分片，请重新扫描")
            # 逐轨处理，保留仍有初始化段的轨道及时间戳。
            if clip.video[0] is not None:
                track_file(v, clip.video)
                video_args = ["-protocol_whitelist", "file", "-i", str(v)]
            else:
                raw_v = Path(tmp) / ("v." + _video_format(clip))
                frames = _write_annexb(raw_v, clip.video[1:])
                rate = f"{frames / clip.seconds:.3f}" if clip.seconds else "24"
                video_args = ["-f", _video_format(clip), "-r", rate, "-i", str(raw_v)]
            if clip.audio[0] is not None:
                track_file(a, clip.audio)
                audio_args = ["-protocol_whitelist", "file", "-i", str(a)]
            else:
                raw_a = Path(tmp) / "a.aac"
                _write_adts(raw_a, clip.audio[1:], clip.seconds)
                audio_args = ["-f", "aac", "-i", str(raw_a)]
            run_ffmpeg([*video_args, *audio_args,
                        "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                        "-movflags", "+faststart", str(out)], 300)
            base = _stream_base(clip)
        for n in range(10000):
            dest = folder / (base + (f" ({n})" if n else "") + out.suffix)
            try:
                with dest.open("xb"):
                    pass
            except FileExistsError:
                continue
            try:
                out.replace(dest)
            except OSError:
                dest.unlink(missing_ok=True)
                raise
            return dest
        raise ValueError("同名文件过多")

