"""Public Bilibili video metadata for the existing direct-download worker."""
import json
import re
from functools import cached_property
from urllib.parse import urlsplit, urljoin, parse_qs

import requests


def _target(url):
    parts = urlsplit(url)
    if parts.hostname not in ("www.bilibili.com", "m.bilibili.com", "bilibili.com"):
        return None
    match = re.fullmatch(r"/video/(BV[0-9a-zA-Z]{10}|av[0-9]+)/?", parts.path, re.I)
    if not match:
        return None
    vid = match.group(1)
    page = parse_qs(parts.query).get("p", ["1"])[0]
    if not re.fullmatch("[1-9][0-9]{0,5}", page):
        return None
    return vid, int(page)


def _embedded(body, key):
    match = re.search(r"window\." + key + r"\s*=\s*", body)
    if not match:
        raise ValueError(f"页面缺少 {key}")
    return json.JSONDecoder().raw_decode(body, match.end())[0]


def _data(payload):
    if payload.get("code", 0) != 0 or not payload.get("data"):
        raise ValueError(payload.get("message") or "未返回播放数据")
    return payload["data"]


class BiliBackup:
    def __init__(self, url):
        self.url = url
        self.short = urlsplit(url).hostname in ("b23.tv", "www.b23.tv")
        self.supported = self.short or bool(_target(url))
        self.headers = {"Referer": "https://www.bilibili.com/", "User-Agent": "Mozilla/5.0"}

    def _get(self, url, **params):
        r = requests.get(url, params=params, headers=self.headers, timeout=10, allow_redirects=False)
        r.raise_for_status()
        return r

    @cached_property
    def target(self):
        url = self.url
        if self.short:
            url = urljoin(url, self._get(url).headers.get("Location", ""))
        target = _target(url)
        if not target:
            raise ValueError("短链未指向普通稿件")
        return target

    def _part(self, meta):
        vid, p = self.target
        key = "bvid" if vid.lower().startswith("bv") else "aid"
        expected = vid if key == "bvid" else vid[2:]
        if str(meta.get(key)) != expected:
            raise ValueError("稿件编号不匹配")
        pages = meta.get("pages") or [meta]
        if p > len(pages) or not pages[p-1].get("cid"):
            raise ValueError(f"没有第 {p} 分P")
        return pages[p-1]

    def api(self):
        vid, _ = self.target
        ids = {"bvid": vid} if vid.lower().startswith("bv") else {"aid": vid[2:]}
        api = "https://api.bilibili.com/x/"
        meta = _data(self._get(api+"web-interface/view", **ids).json())
        part = self._part(meta)
        play = _data(self._get(api+"player/playurl", avid=meta["aid"], cid=part["cid"],
                               qn=127, fnval=4048, fourk=1).json())
        return self._info(meta, part, play)

    def embedded(self):
        vid, p = self.target
        body = self._get("https://www.bilibili.com/video/"+vid+"/", p=p).content.decode("utf-8")
        state = _embedded(body, "__INITIAL_STATE__")
        meta = state["videoData"]
        part = self._part(meta)
        play = _data(_embedded(body, "__playinfo__"))
        cid = play.get("cid") or state.get("cid")
        if cid and str(cid) != str(part["cid"]):
            raise ValueError("网页分P不匹配")
        if p > 1 and not cid and str(state.get("p")) != str(p):
            raise ValueError("无法验证网页分P")
        return self._info(meta, part, play)

    def _info(self, meta, part, play):
        vid, p = self.target
        formats = []
        dash = play.get("dash") or {}
        headers = dict(self.headers, Referer=f"https://www.bilibili.com/video/{vid}/?p={p}")
        for kind in ("video", "audio"):
            for row in dash.get(kind) or []:
                link = row.get("baseUrl") or row.get("base_url") or ""
                if not link.startswith(("https://", "http://")):
                    continue
                video = kind == "video"
                formats.append(dict(format_id=f"{kind}{len(formats)}", url=link,
                    http_headers=headers, ext="mp4" if video else "m4a",
                    vcodec=(row.get("codecs") or "avc1") if video else "none",
                    acodec="none" if video else (row.get("codecs") or "mp4a"),
                    width=row.get("width"), height=row.get("height"),
                    tbr=(row.get("bandwidth") or 0)/1000))
        if not (any(f["vcodec"] != "none" for f in formats)
                and any(f["acodec"] != "none" for f in formats)):
            clips = play.get("durl") or []
            if (len(clips) != 1 or not clips[0].get("url", "").startswith(("https://", "http://"))
                    or "mp4" not in str(play.get("format", "")).lower()):
                raise ValueError("缺少完整音视频轨")
            formats = [dict(format_id="mp4", url=clips[0]["url"], ext="mp4",
                            http_headers=headers, vcodec="avc1", acodec="mp4a")]
        title = meta.get("title") or vid
        if len(meta.get("pages") or []) > 1:
            title += f" P{p} " + (part.get("part") or "")
        return dict(id=vid, title=title, uploader=(meta.get("owner") or {}).get("name"),
                    duration=part.get("duration") or meta.get("duration"), thumbnail=meta.get("pic"),
                    formats=formats, webpage_url=headers["Referer"])
