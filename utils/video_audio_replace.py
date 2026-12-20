"""Replace one soundtrack locally, copying video except for frame-accurate cuts."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

from utils.video_audio_extract import (
    ExtractCancelled, ExtractError, _hidden_proc_kwargs, _parse_out_time,
    ffmpeg_bin, ffprobe_bin,
)


def _check(stop):
    if stop():
        raise ExtractCancelled("已停下")


def _run(args, stop, progress=None, timeout=None):
    """Poll even while ffmpeg is silent. Redirect diagnostics so a full pipe cannot stall it."""
    _check(stop)
    with tempfile.TemporaryDirectory() as scratch:
        out = Path(scratch, "stdout")
        with out.open("wb") as writer, tempfile.TemporaryFile() as errors, out.open("rb") as reader:
            started = time.monotonic()
            with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=writer,
                                  stderr=errors, **_hidden_proc_kwargs()) as proc:
                try:
                    while proc.poll() is None:
                        _check(stop)
                        if timeout and time.monotonic() - started > timeout:
                            raise ExtractError("读取媒体超时，请检查文件")
                        if progress:
                            for raw in reader:
                                sec = _parse_out_time(raw.decode("ascii", "ignore"))
                                if sec is not None:
                                    progress(sec)
                        time.sleep(.08)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                _check(stop)
                if proc.returncode:
                    errors.seek(max(0, errors.tell() - 2048))
                    detail = errors.read().decode("utf8", "replace").strip()
                    raise ExtractError(detail[:320] or "无法处理此文件")
                return b"" if progress else reader.read()


def _seconds(value):
    try:
        parts = str(value).split(":")
        length = 0.0
        for part in parts:
            length = length * 60 + float(part)
        return length if math.isfinite(length) and length > 0 else 0
    except ValueError:
        return 0


def duration(path, video, stop=lambda: False):
    probe = ffprobe_bin()
    if not probe:
        raise ExtractError("找不到 ffprobe，请检查 FFmpeg")
    if not os.path.isfile(path):
        raise ExtractError("文件不存在：" + os.path.basename(path))
    args = [probe, "-v", "error", "-select_streams", "V:0" if video else "a:0",
            "-show_entries", "stream=duration:stream_tags=DURATION:format=duration",
            "-of", "json", "-i", str(path)]
    info = json.loads(_run(args, stop, timeout=15))
    streams = info.get("streams")
    if not streams:
        raise ExtractError("没有可用的" + ("视频画面" if video else "音轨"))
    stream = streams[0]
    seconds = (_seconds(stream.get("duration")) or _seconds(stream.get("tags", {}).get("DURATION"))
               or _seconds(info.get("format", {}).get("duration")))
    if not seconds:
        raise ExtractError("无法读取时长，请更换文件")
    return seconds


def _tempo(ratio):
    # Keep every stage within the high-quality range supported by older FFmpeg versions.
    while ratio < .5:
        yield "atempo=0.5"
        ratio *= 2
    while ratio > 2:
        yield "atempo=2"
        ratio /= 2
    yield f"atempo={ratio:.10g}"


def replace_sound(video, sound, folder, mode="keep", volume=100,
                  progress=lambda pct: None, stop=lambda: False):
    ffmpeg = ffmpeg_bin()
    if not ffmpeg:
        raise ExtractError("找不到 FFmpeg")
    if mode not in ("keep", "loop", "short", "fit") or not 0 <= volume <= 200:
        raise ExtractError("时长或音量设置无效")
    v = duration(video, True, stop)
    a = duration(sound, False, stop)
    target = min(v, a) if mode == "short" else v
    filters = ["asetpts=N/SR/TB"]
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats",
            "-progress", "pipe:1", "-i", str(video)]
    if mode == "loop" and a < v:
        args += ["-stream_loop", "-1"]
    if mode == "fit":
        filters.extend(_tempo(a / v))
    filters.extend([f"volume={volume / 100:.4f}", "apad", f"atrim=duration={target:.8f}"])
    # B-frame packets can extend past -t during stream copy. Only encode when cutting.
    video_args = (["-c:v", "libx264", "-crf", "16", "-preset", "veryfast", "-threads", "4"]
                  if target < v else ["-c:v", "copy"])
    args += ["-i", str(sound), "-map", "0:V:0", "-map", "1:a:0", "-map_chapters", "-1",
             *video_args, "-af", ",".join(filters), "-c:a", "aac", "-b:a", "192k",
             "-t", f"{target:.8f}"]
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = Path(video).stem + "_换音"
    progress(0)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".mix-") as work:
        for ext in (".mp4", ".mkv"):
            temp = Path(work, "out" + ext)
            try:
                _run(args + [str(temp)], stop, lambda t: progress(max(0, min(99, int(t * 100 / target)))))
                break
            except ExtractError as exc:
                if isinstance(exc, ExtractCancelled) or ext == ".mkv":
                    raise
                if not any(tag in str(exc).lower() for tag in
                           ("could not find tag", "not currently supported", "could not write header",
                            "not supported in container", "incompatible with output codec")):
                    raise
        _check(stop)
        if not temp.stat().st_size:
            raise ExtractError("输出为空")
        for i in range(10000):
            name = stem + (f"_{i:02d}" if i else "") + ext
            dest = folder / name
            try:
                # Rename on Windows refuses an existing destination even if another job won the race.
                if os.name == "nt":
                    temp.rename(dest)
                else:
                    os.link(temp, dest)
            except FileExistsError:
                continue
            progress(100)
            return str(dest)
        raise ExtractError("同名文件过多，请更换保存目录")
