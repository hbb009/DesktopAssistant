"""Manual translation providers. Never retry with a different provider."""
import re
from html import unescape

import requests

SERVICES = {
    "google-web": ("Google 网页", "通过后台浏览器访问 Google 翻译。"),
    "google-direct": ("Google 直连", "Google 非官方接口，可能限流或停用。"),
    "mymemory": ("MyMemory", "第三方翻译服务，有免费额度限制，请勿提交敏感文字。"),
    "local": ("本地 Hy-MT2", "使用已安装的本地翻译模型，原文不发送到网络。"),
}


def _chunks(text, limit):
    while text:
        piece = text[:limit].encode("utf8")[:limit].decode("utf8", "ignore")
        if len(piece) < len(text):
            cut = max(piece.rfind(ch, len(piece)//2) for ch in "。！？.!?；; ")
            if cut >= 0:
                piece = piece[:cut+1]
        yield piece
        text = text[len(piece):]


def _request(session, service, source, sl, tl):
    if service == "mymemory":
        url = "https://api.mymemory.translated.net/get"
        params = dict(q=source, langpair=f"{sl}|{tl}")
    else:
        url = "https://translate.googleapis.com/translate_a/single"
        params = dict(client="gtx", sl=sl, tl=tl, dt="t", q=source)
    try:
        response = session.get(url, params=params, timeout=(4, 12), allow_redirects=False)
        if response.status_code in (403, 429):
            raise RuntimeError("接口访问受限或额度已用完，请稍后重试或切换接口。")
        if response.status_code != 200:
            raise RuntimeError(f"接口返回 HTTP {response.status_code}，请切换接口或稍后重试。")
        data = response.json()
        if service == "mymemory":
            if str(data["responseStatus"]) == "429" or data.get("quotaFinished"):
                raise RuntimeError("MyMemory 额度已用完，请切换接口。")
            if str(data["responseStatus"]) != "200":
                raise ValueError
            result = unescape(data["responseData"]["translatedText"])
        else:
            if not isinstance(data, list) or not isinstance(data[0], list) or not all(
                    isinstance(segment, list) for segment in data[0]):
                raise ValueError
            result = "".join(segment[0] for segment in data[0])
        if not isinstance(result, str) or not result.strip():
            raise ValueError
        return result.strip()
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise RuntimeError("接口未返回有效译文，已保留原文。") from None
    except requests.RequestException:
        raise RuntimeError("连接翻译接口失败，请检查网络或切换接口。") from None


def translate_batch(texts, direction, cancelled, service):
    if service not in ("google-direct", "mymemory"):
        raise ValueError("未知翻译接口")
    sl, tl = ("zh-CN", "en") if direction == "zh-en" else ("en", "zh-CN")
    limit = 500 if service == "mymemory" else 1500
    cache, results = {}, []
    with requests.Session() as session:
        for text in texts:
            parts = []
            for line in re.split(r"([\r\n]+)", text):
                for piece in _chunks(line, limit):
                    if cancelled():
                        raise InterruptedError("已取消翻译")
                    source = piece.strip()
                    if not source:
                        parts.append(piece)
                        continue
                    if source not in cache:
                        cache[source] = _request(session, service, source, sl, tl)
                    parts.extend((piece[:len(piece)-len(piece.lstrip())], cache[source],
                                  piece[len(piece.rstrip()):]))
            results.append("".join(parts))
    return results
