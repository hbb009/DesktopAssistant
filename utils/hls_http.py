"""HLS 清单读取：仅在临时传输错误时重试，HTTP 状态交给平台处理。"""
import time
from urllib.parse import urlsplit


def get_playlist(client, url, *, headers, timeout, log_cb=None, cancelled=None):
    from requests import exceptions as err

    for attempt in range(3):
        if cancelled and cancelled():
            raise InterruptedError()
        try:
            return client.get(url, headers=headers, timeout=timeout)
        except (err.ConnectionError, err.Timeout, err.ChunkedEncodingError) as exc:
            msg = str(exc).upper()
            if isinstance(exc, err.SSLError) and "EOF" not in msg:
                raise
            if "CERTIFICATE_VERIFY_FAILED" in msg or attempt == 2:
                raise
            delay = 0.5 * (2 ** attempt)
            if log_cb:
                cause = "TLS 连接意外断开" if "EOF" in msg else type(exc).__name__
                log_cb(f"HLS 清单 {urlsplit(url).hostname} {cause}，"
                       f"{delay:g} 秒后重试（{attempt + 1}/2）", "warn")
            time.sleep(delay)
