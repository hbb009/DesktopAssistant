# utils/video_audio_extract.py
# 从视频抽出第一条音轨，存成旁边的一个音频文件。
# 只用本机 ffmpeg / ffprobe，不进语音克隆、听写、下载那几条路径。

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from typing import Callable, Optional

VIDEO_EXTS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v",
    ".ts", ".m2ts", ".mts", ".mpeg", ".mpg", ".3gp", ".rmvb", ".vob",
}

FORMATS = (
    ("copy", "原音轨"),
    ("mp3", "MP3"),
    ("wav", "WAV"),
    ("m4a", "M4A"),
)

_COPY_EXT = {
    "aac": ".m4a",
    "alac": ".m4a",
    "mp3": ".mp3",
    "mp2": ".mp2",
    "opus": ".opus",
    "vorbis": ".ogg",
    "flac": ".flac",
    "pcm_s16le": ".wav",
    "pcm_s16be": ".wav",
    "pcm_s24le": ".wav",
    "pcm_s32le": ".wav",
    "pcm_f32le": ".wav",
    "ac3": ".ac3",
    "eac3": ".eac3",
    "dts": ".dts",
    "truehd": ".thd",
    "wmav1": ".wma",
    "wmav2": ".wma",
}


class ExtractError(Exception):
    pass


class ExtractCancelled(ExtractError):
    pass


def is_video_file(path: str) -> bool:
    return bool(path) and os.path.isfile(path) and os.path.splitext(path)[1].lower() in VIDEO_EXTS


def _no_window_flags() -> int:
    if sys.platform.startswith("win"):
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def _hidden_proc_kwargs() -> dict:
    """不弹出黑色控制台。拖入视频后立刻调用 ffprobe / ffmpeg，窗口闪一下就是它。"""
    kw = {"creationflags": _no_window_flags()}
    if not sys.platform.startswith("win"):
        return kw
    try:
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        kw["startupinfo"] = info
    except Exception:
        pass
    return kw


def ffmpeg_bin() -> Optional[str]:
    from utils.region_recorder import find_ffmpeg
    return find_ffmpeg()


def ffprobe_bin() -> Optional[str]:
    from utils.region_recorder import find_ffprobe
    return find_ffprobe()


def _run(args, timeout: float):
    return subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        check=False,
        **_hidden_proc_kwargs(),
    )


def probe_first_audio(path: str) -> Optional[dict]:
    """第一条音轨。没有音轨返回 None。读失败抛 ExtractError。"""
    probe = ffprobe_bin()
    if not probe:
        raise ExtractError("没有找到 ffprobe。它和 ffmpeg 在同一目录。")
    args = [
        probe, "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,duration:format=duration",
        "-of", "json",
        path,
    ]
    try:
        proc = _run(args, timeout=30)
    except subprocess.TimeoutExpired:
        raise ExtractError("读取音轨超时。")
    raw = (proc.stdout or b"").decode("utf-8", "replace")
    if proc.returncode != 0 and not raw.strip():
        err = (proc.stderr or b"").decode("utf-8", "replace").strip()
        tail = err.splitlines()[-1] if err else "读不出这个视频。"
        raise ExtractError(tail)
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        raise ExtractError("读不出音轨信息。")
    streams = data.get("streams") or []
    if not streams:
        return None
    stream = streams[0] or {}
    codec = str(stream.get("codec_name") or "").lower()
    duration = 0.0
    for src in (stream.get("duration"), (data.get("format") or {}).get("duration")):
        try:
            if src:
                duration = float(src)
        except (TypeError, ValueError):
            continue
        if duration > 0:
            break
    return {"codec": codec, "duration": duration}


def ext_for(fmt: str, codec: str) -> str:
    kind = (fmt or "copy").lower()
    if kind == "mp3":
        return ".mp3"
    if kind == "wav":
        return ".wav"
    if kind == "m4a":
        return ".m4a"
    return _COPY_EXT.get((codec or "").lower(), ".mka")


def other_video_save_dir(prefs: Optional[dict] = None) -> str:
    """公共保存里的「其它视频」目录。跟视频下载那一页用同一个文件夹。"""
    from utils.app_paths import (
        is_other_user_profile_path,
        public_save_base,
        resolved_subdir_name,
    )
    if not isinstance(prefs, dict):
        from utils.user_prefs import load_user_prefs
        prefs, _created = load_user_prefs()
    video = prefs.get("video") if isinstance(prefs, dict) else None
    other = video.get("other") if isinstance(video, dict) else None
    current = ""
    if isinstance(other, dict):
        current = (other.get("save_path") or "").strip()
    if current and not is_other_user_profile_path(current):
        folder = current
    else:
        name = resolved_subdir_name(prefs or {}, "video", "other", "Video")
        folder = os.path.join(public_save_base(prefs if isinstance(prefs, dict) else None), name)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise ExtractError(f"建不了其它视频目录：{exc}")
    return folder


def unique_output(src: str, ext: str, folder: str = "") -> str:
    """存到 folder。同名已在则 _02 起。不覆盖视频本身。"""
    if folder:
        folder = os.path.abspath(folder)
    else:
        folder = os.path.dirname(os.path.abspath(src))
    stem = os.path.splitext(os.path.basename(src))[0] or "audio"
    src_key = os.path.normcase(os.path.abspath(src))

    def free(path: str) -> bool:
        return os.path.normcase(path) != src_key and not os.path.exists(path)

    first = os.path.join(folder, stem + ext)
    if free(first):
        return first
    if os.path.normcase(first) == src_key:
        alt = os.path.join(folder, f"{stem}_audio{ext}")
        if free(alt):
            return alt
        base = f"{stem}_audio"
    else:
        base = stem
    for n in range(2, 100):
        path = os.path.join(folder, f"{base}_{n:02d}{ext}")
        if free(path):
            return path
    raise ExtractError("旁边已经有太多同名音频。")


def _codec_args(fmt: str) -> list:
    kind = (fmt or "copy").lower()
    if kind == "mp3":
        return ["-c:a", "libmp3lame", "-q:a", "2"]
    if kind == "wav":
        return ["-c:a", "pcm_s16le"]
    if kind == "m4a":
        return ["-c:a", "aac", "-b:a", "192k"]
    return ["-c:a", "copy"]


def _parse_out_time(line: str) -> Optional[float]:
    if not line.startswith("out_time="):
        return None
    text = line.split("=", 1)[1].strip()
    if not text or text.upper() == "N/A":
        return None
    try:
        hour, minute, second = text.split(":")
        return int(hour) * 3600 + int(minute) * 60 + float(second)
    except ValueError:
        return None


def _stop_proc(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def extract_audio(
    src: str,
    fmt: str,
    dest: str,
    duration: float = 0.0,
    on_progress: Optional[Callable[[int], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> None:
    """抽出音轨写到 dest。失败或取消时删掉半成品。"""
    ff = ffmpeg_bin()
    if not ff:
        raise ExtractError("没有找到 ffmpeg。装好后再试。")
    args = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-i", src,
        "-vn", "-map", "0:a:0",
        *_codec_args(fmt),
        "-progress", "pipe:1", "-nostats",
        dest,
    ]
    written = False
    try:
        with tempfile.TemporaryFile() as err_file:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=err_file,
                stdin=subprocess.DEVNULL,
                **_hidden_proc_kwargs(),
            )
            lines: queue.Queue = queue.Queue()

            def _read() -> None:
                try:
                    if proc.stdout is None:
                        return
                    with proc.stdout as stream:
                        for raw in stream:
                            lines.put(raw)
                finally:
                    lines.put(None)

            threading.Thread(target=_read, name="video-audio-extract", daemon=True).start()
            last_pct = -1
            while True:
                if should_stop and should_stop():
                    _stop_proc(proc)
                    raise ExtractCancelled("已停下")
                try:
                    raw = lines.get(timeout=0.2)
                except queue.Empty:
                    if proc.poll() is not None:
                        break
                    continue
                if raw is None:
                    break
                text = raw.decode("utf-8", "replace").strip()
                seen = _parse_out_time(text)
                if seen is None or duration <= 0 or on_progress is None:
                    continue
                pct = max(0, min(99, int(seen / duration * 100)))
                if pct != last_pct:
                    last_pct = pct
                    on_progress(pct)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                _stop_proc(proc)
                raise ExtractError("ffmpeg 没有在结束时退出。")
            if should_stop and should_stop():
                raise ExtractCancelled("已停下")
            err_file.seek(0)
            err = err_file.read().decode("utf-8", "replace").strip()
            if proc.returncode != 0:
                tail = err.splitlines()[-1] if err else f"ffmpeg 退出码 {proc.returncode}"
                raise ExtractError(tail[:240])
            if not os.path.isfile(dest) or os.path.getsize(dest) <= 0:
                raise ExtractError(err.splitlines()[-1] if err else "没有写出音频文件。")
            written = True
    finally:
        if not written:
            try:
                if dest and os.path.isfile(dest):
                    os.remove(dest)
            except OSError:
                pass


def extract_to_file(
    src: str,
    fmt: str,
    on_progress: Optional[Callable[[int], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    dest_dir: str = "",
) -> tuple:
    """返回 (音频路径, 补充说明)。默认写到公共保存的「其它视频」。"""
    if should_stop and should_stop():
        raise ExtractCancelled("已停下")
    info = probe_first_audio(src)
    if should_stop and should_stop():
        raise ExtractCancelled("已停下")
    if not info:
        raise ExtractError("这个视频没有音轨")
    kind = (fmt or "copy").lower()
    if kind not in ("copy", "mp3", "wav", "m4a"):
        kind = "copy"
    folder = dest_dir or other_video_save_dir()
    dest = unique_output(src, ext_for(kind, info.get("codec") or ""), folder)
    try:
        extract_audio(
            src, kind, dest, float(info.get("duration") or 0),
            on_progress, should_stop,
        )
        return dest, ""
    except ExtractCancelled:
        raise
    except ExtractError:
        if kind != "copy":
            raise
        dest2 = unique_output(src, ".m4a", folder)
        extract_audio(
            src, "m4a", dest2, float(info.get("duration") or 0),
            on_progress, should_stop,
        )
        return dest2, "原音轨没能直接封装，已转成 M4A"
