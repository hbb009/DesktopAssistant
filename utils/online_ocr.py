"""OCR.Space 免费接口。只发送当前图片的像素，不传文件名和元数据。"""
import io
from pathlib import Path

from PIL import Image
import requests

_ENDPOINT = "https://api.ocr.space/parse/image"
SIGNUP = "https://ocr.space/ocrapi/freekey"
_TARGET = "DesktopAssistant/OCR.Space"
_MAX_BYTES = 990_000


def load_key():
    import win32cred
    try:
        entry = win32cred.CredRead(_TARGET, win32cred.CRED_TYPE_GENERIC)
    except Exception as exc:
        if getattr(exc, "winerror", None) == 1168:
            return ""
        raise RuntimeError("无法读取 Windows 凭据，请重新设置密钥。") from exc
    return entry["CredentialBlob"].decode("utf-16-le")


def save_key(key):
    import win32cred
    if not key:
        win32cred.CredDelete(_TARGET, win32cred.CRED_TYPE_GENERIC)
        return
    win32cred.CredWrite({
        "Type": win32cred.CRED_TYPE_GENERIC, "TargetName": _TARGET,
        "UserName": "OCR.Space", "CredentialBlob": key.encode("utf-16-le"),
        "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
    }, 0)


def _upload_image(path):
    with Image.open(Path(path)) as source:
        image = source.convert("RGBA")
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.getchannel("A"))
    buf = io.BytesIO()
    flat.save(buf, "PNG")
    if buf.tell() <= _MAX_BYTES:
        return "image.png", buf.getvalue(), "image/png"
    # 大图优先保留分辨率，再逐级缩小，仅处理上传副本。
    while True:
        for quality in (92, 80, 68):
            buf = io.BytesIO()
            flat.save(buf, "JPEG", quality=quality)
            if buf.tell() <= _MAX_BYTES:
                return "image.jpg", buf.getvalue(), "image/jpeg"
        if max(flat.size) <= 512:
            raise RuntimeError("图片过大，请裁剪后重试。")
        flat = flat.resize(tuple(max(1, n * 3 // 4) for n in flat.size), Image.Resampling.LANCZOS)


def _read_result(response):
    if response.status_code == 429:
        raise RuntimeError("在线 OCR 已限流，请稍后重试或使用「本地 OCR」。")
    if response.status_code in (401, 403):
        raise RuntimeError("密钥无效或额度已用完，请再次点击在线 OCR 重新输入密钥。")
    if response.status_code != 200:
        raise RuntimeError(f"在线 OCR 服务异常（{response.status_code}），请稍后重试。")
    try:
        data = response.json()
    except ValueError:
        raise RuntimeError("在线 OCR 返回格式异常。") from None
    if not isinstance(data, dict):
        raise RuntimeError("在线 OCR 返回格式异常。")
    if data.get("IsErroredOnProcessing") or str(data.get("OCRExitCode")) != "1":
        reason = str(data.get("ErrorMessage", "")).lower()
        if "key" in reason or "limit" in reason or "quota" in reason:
            raise RuntimeError("请检查免费额度，或再次点击在线 OCR 重新输入密钥。")
        raise RuntimeError("在线 OCR 未能识别，请换一张图片或使用「本地 OCR」。")
    lines = [r["ParsedText"].strip() for r in data.get("ParsedResults") or []
             if isinstance(r, dict) and isinstance(r.get("ParsedText"), str)]
    text = "\n".join(lines).replace("\r\n", "\n").strip()
    if not text:
        raise RuntimeError("未识别到文字，请尝试更清晰的图片。")
    return text


def recognize(path, key, cancelled=lambda: False):
    if not key:
        raise RuntimeError("请先设置免费 OCR 密钥。")
    image = _upload_image(path)
    if cancelled():
        return ""
    try:
        response = requests.post(
            _ENDPOINT, headers={"apikey": key}, files={"file": image},
            data={"OCREngine": "2", "language": "auto", "isOverlayRequired": "false"},
            timeout=(5, 20), allow_redirects=False,
        )
    except requests.exceptions.ProxyError:
        raise RuntimeError("无法连接系统代理，请检查代理设置或使用「本地 OCR」。") from None
    except requests.Timeout:
        raise RuntimeError("在线 OCR 超时，请重试或使用「本地 OCR」。") from None
    except requests.RequestException:
        raise RuntimeError("无法连接 OCR.Space，请检查网络。") from None
    return _read_result(response)
