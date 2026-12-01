# utils/gameassist.py
# 游戏助手页面和知识库已移到 D:\Back\v9.19\other\游戏助手\。
# 这里只留下 Ollama「配置」页检测 API、拉取模型列表用的函数。
# 完整实现（知识库、检索、对话）在备份的 utils/gameassist.py。

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, List, Optional

_API_BASE_DEFAULT = "https://api.deepseek.com/v1"


def normalize_api_base(raw: str) -> str:
    """把用户填的地址规整成 OpenAI 兼容 base_url。"""
    h = (raw or "").strip()
    if not h:
        return _API_BASE_DEFAULT
    if not re.match(r"^https?://", h, re.I):
        h = "https://" + h
    h = re.sub(r"/chat/completions$", "", h, flags=re.I).rstrip("/")
    try:
        p = urllib.parse.urlparse(h)
        if not p.path.strip("/"):
            h = urllib.parse.urlunparse(
                (p.scheme or "https", p.netloc, "/v1", "", "", "")
            )
    except Exception:
        pass
    return h.rstrip("/")


def _bearer_headers(api_key: str) -> dict:
    key = (api_key or "").strip()
    if key:
        return {"Authorization": f"Bearer {key}"}
    return {}


def _api_http_error(code: int, body: str) -> str:
    msg = (body or "").strip()
    try:
        data = json.loads(msg)
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or msg)
            else:
                msg = str(err or data.get("message") or msg)
    except Exception:
        pass
    msg = re.sub(r"\s+", " ", msg).strip()
    if code == 401:
        return f"API 密钥无效或无权限（HTTP {code}）：{msg or '请检查密钥'}"
    if code == 404:
        return f"模型名或服务地址不对（HTTP {code}）：{msg or '请检查模型名与地址'}"
    if code == 429:
        return f"请求过快或额度不足（HTTP 429）：{msg or '请稍后再试'}"
    if code:
        return f"API 出错（HTTP {code}）：{msg or '未知错误'}"
    return msg or "API 出错"


def _http_json(
    url: str,
    payload: Optional[dict] = None,
    timeout: float = 30,
    headers: Optional[dict] = None,
) -> Any:
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    data = None
    method = "GET"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")[:1200]
        except Exception:
            pass
        raise RuntimeError(_api_http_error(e.code, body)) from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"连不上 API（{url}）：{getattr(e, 'reason', e)}") from e
    except TimeoutError as e:
        raise RuntimeError(f"连接 API 超时：{url}") from e
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except Exception as e:
        raise RuntimeError("API 返回的不是 JSON") from e


def list_api_models(base_url: str, api_key: str, *, timeout: float = 30) -> List[str]:
    """GET {base}/models，返回模型 id。Ollama 配置页的「检测」用这个。"""
    url = normalize_api_base(base_url) + "/models"
    data = _http_json(url, timeout=timeout, headers=_bearer_headers(api_key))
    ids: List[str] = []
    arr = (data or {}).get("data")
    if not isinstance(arr, list):
        return ids
    for item in arr:
        if not isinstance(item, dict):
            continue
        mid = str((item.get("id") or item.get("model") or "") or "").strip()
        if mid:
            ids.append(mid)
    return sorted(set(ids))
