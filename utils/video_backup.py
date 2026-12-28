"""Adapt yt-dlp metadata to the single-stream MP4/HLS download worker."""
from urllib.parse import urlsplit

from utils.ytdlp_runtime import load_ytdlp


def ytdlp_video(platform, url):
    opts = dict(quiet=True, no_warnings=True, noplaylist=True, skip_download=True,
                socket_timeout=12, retries=1, extractor_retries=1)
    with load_ytdlp().YoutubeDL(opts) as ydl:
        data = ydl.extract_info(url, download=False)
    specs = []
    seen = set()
    for fmt in data.get("formats") or [data]:
        link = fmt.get("url") or ""
        if (not link.startswith(("https://", "http://")) or link in seen or fmt.get("has_drm")
                or fmt.get("acodec") == "none" or fmt.get("vcodec") == "none"):
            continue
        protocol = fmt.get("protocol") or "https"
        hls = urlsplit(link).path.lower().endswith(".m3u8")
        if hls:
            if protocol not in ("m3u8_native", "m3u8", "https", "http"):
                continue
        elif protocol not in ("https", "http") or fmt.get("ext") != "mp4" or fmt.get("fragments"):
            continue
        seen.add(link)
        h = int(fmt.get("height") or 0)
        label = (f"{h}p · " if h else "") + ("HLS" if hls else "直链")
        specs.append(dict(label=label, height=h, ext=".mp4", hls=hls, url=link))
    if not specs:
        raise ValueError("没有可直接使用的 MP4 或 HLS 音视频流")
    specs.sort(key=lambda item: item["height"], reverse=True)
    return dict(platform=platform, referer=url, page_url=url, id=data.get("id") or "",
                title=data.get("title") or platform, author=data.get("uploader") or platform,
                cover=data.get("thumbnail") or "", duration=data.get("duration") or 0), specs
