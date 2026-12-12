# utils/ben3_job.py
# ---------------------------------------------------------------------------
# BEN3 抠图 / 抠视频子进程（无 Qt）。主界面只拉起本进程，绝不 import torch。
#
# 开发：python mainv921.py --ben3-job <meta.json>
# 打包：mainv921.exe --ben3-job <meta.json>
#
# meta.json：
#   {
#     "mode": "image" | "video",
#     "inputs": ["输入文件", ...],
#     "out_dir": "输出目录",
#     "image_fmt": "png" | "webp" | "white_jpg" | "green_jpg",
#     "save_mask": false,              # 图片：同时保存遮罩 PNG
#     "video_fmt": "green" | "white" | "pngseq" | "webm" | "custom",
#     "rgb": [0, 255, 0],              # video_fmt=custom 时的底色
#     "audio": true,                   # 视频：保留原音
#     "batch": 4,                      # 视频批大小；显存不够自动减半
#     "model": "可选 ben3.pth 路径"
#   }
#
# stdout 每行一条：
#   STAGE <文字>    当前阶段
#   PCT <0-100>     进度
#   OUT <路径>      产出文件
#   INFO <文字>     统计（耗时 / 显存）
# 失败时 stderr 写 ERR <文字>，退出码非 0。取消 = 主进程直接结束本进程。
# ---------------------------------------------------------------------------

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback

_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
_COLORS = {"green": (0, 255, 0), "white": (255, 255, 255)}


def _emit(tag: str, text="") -> None:
    try:
        sys.stdout.write("%s %s\n" % (tag, text))
        sys.stdout.flush()
    except Exception:
        pass


def _pct(n) -> None:
    try:
        n = max(0, min(100, int(n)))
    except (TypeError, ValueError):
        n = 0
    _emit("PCT", n)


def _fail(msg: str, code: int = 2) -> int:
    try:
        sys.stderr.write("ERR %s\n" % msg.strip())
        sys.stderr.flush()
    except Exception:
        pass
    return code


def _prepare_env() -> None:
    os.environ["DESKASSIST_BEN3_JOB"] = "1"
    os.environ.pop("QT_PLUGIN_PATH", None)
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_ben3_checkpoint(explicit: str = "") -> str:
    """优先 meta 指定，其次 model/BEN3/ben3.pth（打包后在 exe 旁）。"""
    p = (explicit or "").strip()
    if p and os.path.isfile(p):
        return p
    cands = []
    try:
        from utils.app_paths import model_file
        cands.append(model_file("BEN3", "ben3.pth"))
    except Exception:
        pass
    cands.append(os.path.join(_project_root(), "model", "BEN3", "ben3.pth"))
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "model", "BEN3", "ben3.pth"))
    for c in cands:
        if c and os.path.isfile(c) and os.path.getsize(c) > 100_000_000:
            return c
    return ""


def find_ffmpeg(name: str = "ffmpeg") -> str:
    exe = name + (".exe" if os.name == "nt" else "")
    hit = shutil.which(name)
    if hit:
        return hit
    for d in (
        os.path.join(_project_root(), "runtime", "ffmpeg", "bin"),
        os.path.join(_project_root(), "runtime", "ffmpeg"),
        r"C:\ffmpeg\bin",
        r"D:\ffmpeg\bin",
    ):
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    return ""


def _unique(path: str) -> str:
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 2
    while os.path.exists("%s_%d%s" % (stem, i, ext)):
        i += 1
    return "%s_%d%s" % (stem, i, ext)


def _no_window_kw() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _has_audio(ffprobe: str, src: str) -> bool:
    if not ffprobe:
        return False
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=index", "-of", "csv=p=0", src],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
            **_no_window_kw(),
        )
        return bool((r.stdout or "").strip())
    except Exception:
        return False


def _load_model(meta: dict):
    _emit("STAGE", "正在加载 BEN3 模型")
    _pct(1)
    ckpt = find_ben3_checkpoint(str(meta.get("model") or ""))
    if not ckpt:
        raise RuntimeError("缺少 BEN3 模型：请放到 model/BEN3/ben3.pth")
    t0 = time.perf_counter()
    import torch  # noqa: F401  只在子进程里导入
    from utils import ben3_model
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    if dev == "cpu":
        _emit("STAGE", "CUDA 不可用，改用 CPU（会很慢）")
    model = ben3_model.BEN3(ckpt, device=dev)
    if dev == "cuda":
        torch.cuda.reset_peak_memory_stats()
    _emit("INFO", "模型加载 %.1fs · 设备 %s" % (time.perf_counter() - t0, dev))
    _pct(5)
    return model, torch, dev, ben3_model


def _vram_info(torch, dev: str) -> None:
    if dev != "cuda":
        return
    try:
        peak = torch.cuda.max_memory_allocated() / 1024 / 1024
        resv = torch.cuda.max_memory_reserved() / 1024 / 1024
        _emit("INFO", "显存峰值 %.0f MB（保留 %.0f MB）" % (peak, resv))
    except Exception:
        pass


def _flatten(fg, rgb):
    """把 RGBA 前景铺到纯色底上，返回 RGB 图。"""
    from PIL import Image
    import numpy as np
    arr = np.asarray(fg.convert("RGBA"), dtype=np.float32)
    alpha = arr[:, :, 3:4] / 255.0
    bg = np.array(rgb, dtype=np.float32).reshape(1, 1, 3)
    out = (arr[:, :, :3] * alpha + bg * (1.0 - alpha)).round().clip(0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def _save_image(fg, dst: str, fmt: str) -> None:
    if fmt == "webp":
        fg.save(dst, "WEBP", lossless=True)
    elif fmt == "white_jpg":
        _flatten(fg, (255, 255, 255)).save(dst, "JPEG", quality=100, subsampling=0)
    elif fmt == "green_jpg":
        _flatten(fg, (0, 255, 0)).save(dst, "JPEG", quality=100, subsampling=0)
    else:
        fg.save(dst, "PNG")


def _run_images(meta: dict) -> int:
    inputs = [p for p in (meta.get("inputs") or []) if os.path.isfile(p)]
    if not inputs:
        return _fail("没有可处理的图片")
    out_dir = str(meta.get("out_dir") or "").strip() or os.path.dirname(inputs[0])
    os.makedirs(out_dir, exist_ok=True)
    save_mask = bool(meta.get("save_mask"))
    fmt = str(meta.get("image_fmt") or "png")
    if fmt not in ("png", "webp", "white_jpg", "green_jpg"):
        fmt = "png"
    ext = { "png": ".png", "webp": ".webp", "white_jpg": ".jpg", "green_jpg": ".jpg" }[fmt]
    tag = { "png": "", "webp": "", "white_jpg": "_白底", "green_jpg": "_绿底" }[fmt]
    model, torch, dev, _m = _load_model(meta)
    from PIL import Image
    t0 = time.perf_counter()
    n = len(inputs)
    ok = 0
    for i, src in enumerate(inputs):
        name = os.path.basename(src)
        _emit("STAGE", "抠图 %d/%d：%s" % (i + 1, n, name))
        try:
            with Image.open(src) as im:
                im.load()
                fg, mask = model.inference(im)
        except Exception as e:
            sys.stderr.write("ERR 处理失败 %s：%s\n" % (name, e))
            sys.stderr.flush()
            continue
        stem = os.path.splitext(name)[0]
        dst = _unique(os.path.join(out_dir, stem + "_BEN3" + tag + ext))
        try:
            _save_image(fg, dst, fmt)
        except Exception as e:
            sys.stderr.write("ERR 写出失败 %s：%s\n" % (name, e))
            sys.stderr.flush()
            continue
        _emit("OUT", dst)
        if save_mask:
            mdst = _unique(os.path.join(out_dir, stem + "_BEN3_遮罩.png"))
            mask.save(mdst)
            _emit("OUT", mdst)
        ok += 1
        _pct(5 + int(95 * (i + 1) / n))
    _emit("INFO", "抠图 %d 张 · 推理 %.1fs" % (ok, time.perf_counter() - t0))
    _vram_info(torch, dev)
    if ok == 0:
        return _fail("所有图片都处理失败")
    _pct(100)
    return 0


def _extract_audio(ffmpeg: str, src: str, dst: str) -> bool:
    if not ffmpeg:
        return False
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", src, "-vn", "-c:a", "aac", "-b:a", "192k", dst]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_no_window_kw())
    return r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0


def _run_png_sequence(meta: dict) -> int:
    """按源帧导出透明 PNG 序列，有音轨则另存 音轨.m4a。"""
    inputs = [p for p in (meta.get("inputs") or []) if os.path.isfile(p)]
    if not inputs:
        return _fail("没有可处理的视频")
    src = inputs[0]
    out_dir = str(meta.get("out_dir") or "").strip() or os.path.dirname(src)
    os.makedirs(out_dir, exist_ok=True)
    want_audio = bool(meta.get("audio", True))
    ffmpeg = find_ffmpeg("ffmpeg")
    ffprobe = find_ffmpeg("ffprobe")
    stem = os.path.splitext(os.path.basename(src))[0]
    final_folder = _unique(os.path.join(out_dir, stem + "_BEN3_PNG序列"))
    folder = final_folder + ".part"
    if os.path.exists(folder):
        shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, exist_ok=True)

    model, torch, dev, _m = _load_model(meta)
    import cv2
    import numpy as np
    from PIL import Image

    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        return _fail("打不开视频：%s" % src)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if width <= 0 or height <= 0:
        cap.release()
        return _fail("读不到视频尺寸")

    batch = max(1, int(meta.get("batch") or 4))
    t0 = time.perf_counter()
    preview_src = ""
    written = 0

    def process(batch_size: int) -> int:
        nonlocal preview_src
        frames = []
        written = 0
        read = 0
        while True:
            ret, bgr = cap.read()
            if not ret:
                break
            read += 1
            frames.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            if len(frames) >= batch_size:
                written = _flush_png_batch(model, frames, folder, written, height, width)
                frames = []
                _pct(5 + int(88 * (read / total if total > 0 else 0)))
                _emit("STAGE", "导出 PNG 序列 %d/%s 帧" % (read, total if total > 0 else "?"))
        if frames:
            written = _flush_png_batch(model, frames, folder, written, height, width)
        if written > 0:
            mid = os.path.join(folder, "%06d.png" % max(1, (written + 1) // 2))
            if os.path.isfile(mid):
                preview_src = mid
        return written

    def _rewind():
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

    try:
        while True:
            try:
                _emit("STAGE", "导出 PNG 序列（批大小 %d）" % batch)
                written = process(batch)
                break
            except torch.cuda.OutOfMemoryError:
                if batch <= 1:
                    raise
                batch = max(1, batch // 2)
                torch.cuda.empty_cache()
                _emit("STAGE", "显存不足，批大小降到 %d 重试" % batch)
                for name in os.listdir(folder):
                    try:
                        os.remove(os.path.join(folder, name))
                    except OSError:
                        pass
                _rewind()
    finally:
        cap.release()

    if written <= 0:
        shutil.rmtree(folder, ignore_errors=True)
        return _fail("没有写出任何帧")

    infer_s = time.perf_counter() - t0
    _pct(94)
    has_audio = False
    if want_audio and _has_audio(ffprobe, src):
        _emit("STAGE", "提取音轨")
        audio_path = os.path.join(folder, "音轨.m4a")
        if _extract_audio(ffmpeg, src, audio_path):
            has_audio = True
        else:
            _emit("INFO", "音轨提取失败，仅保留 PNG 序列")
    elif want_audio and not ffmpeg:
        _emit("INFO", "未找到 ffmpeg，未提取音轨")
    try:
        if os.path.exists(final_folder):
            shutil.rmtree(final_folder, ignore_errors=True)
        os.rename(folder, final_folder)
        folder = final_folder
        if preview_src:
            preview_src = os.path.join(folder, os.path.basename(preview_src))
    except OSError as e:
        return _fail("无法完成序列文件夹：%s" % e)
    _emit("OUT", folder)
    audio_final = os.path.join(folder, "音轨.m4a")
    if has_audio and os.path.isfile(audio_final):
        _emit("OUT", audio_final)

    preview_dir = str(meta.get("preview_dir") or "")
    if preview_src and preview_dir:
        try:
            os.makedirs(preview_dir, exist_ok=True)
            png = os.path.join(preview_dir, "preview_%d.png" % int(time.time() * 1000))
            shutil.copyfile(preview_src, png)
            _emit("PREVIEW", png)
        except Exception:
            pass

    _emit("INFO", "PNG 序列 %d 帧 · 推理 %.1fs · 批大小 %d · 音轨 %s" % (
        written, infer_s, batch, "已提取" if has_audio else "无"))
    _vram_info(torch, dev)
    _pct(100)
    return 0


def _flush_png_batch(model, frames, folder: str, written: int, height: int, width: int) -> int:
    from PIL import Image
    import numpy as np
    masks = model._predict_video_batch(frames, output_hw=(height, width))
    for rgb, alpha in zip(frames, masks):
        written += 1
        rgba = np.dstack((rgb, alpha))
        Image.fromarray(rgba, "RGBA").save(os.path.join(folder, "%06d.png" % written))
    return written



def _run_video(meta: dict) -> int:
    inputs = [p for p in (meta.get("inputs") or []) if os.path.isfile(p)]
    if not inputs:
        return _fail("没有可处理的视频")
    src = inputs[0]
    fmt = str(meta.get("video_fmt") or "green")
    if fmt == "pngseq":
        return _run_png_sequence(meta)
    webm = fmt == "webm"
    if fmt == "custom":
        try:
            rgb = tuple(max(0, min(255, int(v))) for v in (meta.get("rgb") or [0, 255, 0])[:3])
            if len(rgb) != 3:
                raise ValueError
        except Exception:
            rgb = (0, 255, 0)
    else:
        rgb = _COLORS.get(fmt, (0, 255, 0))
    want_audio = bool(meta.get("audio", True))
    out_dir = str(meta.get("out_dir") or "").strip() or os.path.dirname(src)
    os.makedirs(out_dir, exist_ok=True)

    ffmpeg = find_ffmpeg("ffmpeg")
    ffprobe = find_ffmpeg("ffprobe")
    if webm and not ffmpeg:
        return _fail("透明 WebM 需要 ffmpeg，未找到 ffmpeg")

    model, torch, dev, m = _load_model(meta)
    if ffmpeg:
        m.FFMPEG_BIN = ffmpeg
    if ffprobe:
        m.FFPROBE_BIN = ffprobe

    stem = os.path.splitext(os.path.basename(src))[0]
    tag = {"green": "绿幕", "white": "白底", "webm": "透明", "custom": "底色"}.get(fmt, "绿幕")
    ext = ".webm" if webm else ".mp4"
    final = _unique(os.path.join(out_dir, "%s_BEN3_%s%s" % (stem, tag, ext)))
    work = final + ".part"
    os.makedirs(work, exist_ok=True)
    raw = os.path.join(work, "video_only" + ext)

    def _cb(done, total):
        if total and total > 0:
            _pct(5 + int(88 * min(done, total) / total))
            _emit("STAGE", "抠视频 %d/%d 帧" % (done, total))

    batch = max(1, int(meta.get("batch") or 4))
    t0 = time.perf_counter()
    while True:
        try:
            _emit("STAGE", "抠视频（批大小 %d）" % batch)
            model.segment_video(
                src, raw, batch=batch, webm=webm, rgb_value=rgb,
                add_audio=False, print_frames_processed=False, progress_cb=_cb,
            )
            break
        except torch.cuda.OutOfMemoryError:
            if batch <= 1:
                raise
            batch = max(1, batch // 2)
            torch.cuda.empty_cache()
            _emit("STAGE", "显存不足，批大小降到 %d 重试" % batch)
            try:
                os.remove(raw)
            except OSError:
                pass
    infer_s = time.perf_counter() - t0

    _pct(94)
    has_audio = want_audio and _has_audio(ffprobe, src)
    if ffmpeg:
        _emit("STAGE", "封装输出" + ("（含原音）" if has_audio else ""))
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", raw]
        if has_audio:
            cmd += ["-i", src, "-map", "0:v:0", "-map", "1:a:0"]
        if webm:
            cmd += ["-c:v", "copy"]
            if has_audio:
                cmd += ["-c:a", "libopus"]
        else:
            # cv2 写的是 mp4v，转成 H.264，Windows 自带播放器也能放
            cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart"]
            if has_audio:
                cmd += ["-c:a", "aac", "-b:a", "192k"]
        if has_audio:
            cmd += ["-shortest"]
        cmd += [final]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_no_window_kw())
        if r.returncode != 0 or not os.path.isfile(final):
            tail = (r.stderr or b"").decode("utf-8", errors="replace").strip()[-300:]
            return _fail("封装失败：%s" % (tail or r.returncode))
    else:
        shutil.move(raw, final)
        if want_audio:
            _emit("INFO", "未找到 ffmpeg，输出不含原音")
    shutil.rmtree(work, ignore_errors=True)
    _emit("OUT", final)
    _video_preview(ffmpeg, final, webm, str(meta.get("preview_dir") or ""))
    _emit("INFO", "抠视频推理 %.1fs · 批大小 %d · 原音 %s" % (infer_s, batch, "保留" if has_audio else "无"))
    _vram_info(torch, dev)
    _pct(100)
    return 0


def _video_preview(ffmpeg: str, path: str, webm: bool, out_dir: str) -> None:
    """取结果视频中间一帧给页面预览（透明 WebM 保留 alpha）。失败就不给。"""
    if not ffmpeg or not out_dir:
        return
    try:
        os.makedirs(out_dir, exist_ok=True)
        png = os.path.join(out_dir, "preview_%d.png" % int(time.time() * 1000))
        cmd = [ffmpeg, "-y", "-loglevel", "error"]
        if webm:
            cmd += ["-c:v", "libvpx-vp9"]
        cmd += ["-ss", "0.5", "-i", path, "-frames:v", "1", png]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_no_window_kw())
        if r.returncode == 0 and os.path.isfile(png):
            _emit("PREVIEW", png)
    except Exception:
        pass


def run_job(meta: dict) -> int:
    mode = str(meta.get("mode") or "image")
    if mode == "video":
        return _run_video(meta)
    return _run_images(meta)


def main(argv=None) -> int:
    _prepare_env()
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        sys.stderr.write("usage: mainv921.py --ben3-job <meta.json>\n")
        return 2
    try:
        with open(args[0], "r", encoding="utf-8") as f:
            meta = json.load(f)
    except Exception as e:
        return _fail("无法读取任务文件：%s" % e)
    if not isinstance(meta, dict):
        return _fail("任务文件格式不对")
    root = _project_root()
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        return run_job(meta)
    except Exception as e:
        traceback.print_exc()
        name = type(e).__name__
        if "OutOfMemory" in name:
            return _fail("显存不足，请关闭其它占用显卡的程序后重试", 3)
        return _fail("%s: %s" % (name, e), 1)


if __name__ == "__main__":
    raise SystemExit(main())