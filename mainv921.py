# ---------------------------------------------------------------------------
# 本地临时目录：项目根下的 temp/
#   调试脚本、补丁备份等放这里；把程序转给别人或打包发布前，删除整个 temp 即可。
#   不影响运行。勿把临时文件堆在项目根目录。
# ---------------------------------------------------------------------------
import sys
import os
import json
import ctypes

# ── 打包后语音转写子进程：必须在 import PyQt5 之前退出 ──────────────
# Windows 上 QApplication/Qt DLL 与 ctranslate2 同进程会 access violation。
# 开发：python -m utils.whisper_job <meta.json>
# 打包：mainv921.exe --whisper-job <meta.json>
if sys.argv[1:2] == ["--focus-probe"]:
    from utils.focus_process import serve
    raise SystemExit(serve(int(sys.argv[2])))

if "--qwen-voice-job" in sys.argv:
    from utils.qwen_voice_job import main as _qwen_voice_main
    raise SystemExit(_qwen_voice_main(sys.argv[sys.argv.index("--qwen-voice-job") + 1]))

if "--whisper-job" in sys.argv:
    _wj_args = [a for a in sys.argv[1:] if a != "--whisper-job"]
    from utils.whisper_job import main as _whisper_job_main
    raise SystemExit(_whisper_job_main(_wj_args))

# ── 截图 OCR 子进程：同样必须在 import PyQt5 之前退出 ──────────────
# 主进程里的 Qt 会与 Paddle / OpenCV 抢 DLL，
# 常见表现是空 ImportError，「检测」和识字都失败。
# 开发：python -m utils.ocr_job <meta.json>
# 打包：mainv921.exe --ocr-job <meta.json>
if "--ocr-job" in sys.argv:
    _oj_args = [a for a in sys.argv[1:] if a != "--ocr-job"]
    from utils.ocr_job import main as _ocr_job_main
    raise SystemExit(_ocr_job_main(_oj_args))

# 常驻 OCR 服务（管线只加载一次，后续截图识别复用）：
# 打包：mainv921.exe --ocr-server
if "--ocr-server" in sys.argv:
    from utils.ocr_job import server_main as _ocr_server_main
    raise SystemExit(_ocr_server_main())

# ── 语音克隆子进程：同样必须在 import PyQt5 之前退出 ──────────────
# 主进程里的 Qt 会与 PyTorch / onnxruntime 抢 DLL。
# 开发：python -m utils.cosyvoice_job <meta.json>
# 打包：mainv921.exe --cosyvoice-job <meta.json>
if "--cosyvoice-job" in sys.argv:
    _cj_args = [a for a in sys.argv[1:] if a != "--cosyvoice-job"]
    from utils.cosyvoice_job import main as _cosyvoice_job_main
    raise SystemExit(_cosyvoice_job_main(_cj_args))

# 阅读器朗读：模型常驻，避免每点一次都重新加载。
# 开发：python -m utils.cosyvoice_job --serve
# 打包：mainv921.exe --cosyvoice-serve
if "--cosyvoice-serve" in sys.argv:
    from utils.cosyvoice_job import serve_main as _cosyvoice_serve_main
    raise SystemExit(_cosyvoice_serve_main())

# AuK 同样不能和 Qt 待在一个进程里。
# 加新功能不要动已经在用的语音克隆 / 听写 / 下载。为 AuK 升级全局
# transformers 曾让 CosyVoice 生成乱声，缺的包装在这个子进程里解决。
# 开发：python -m utils.auk_job --serve
# 打包：mainv921.exe --auk-job --serve
if "--auk-job" in sys.argv:
    _aj_args = [a for a in sys.argv[1:] if a != "--auk-job"]
    from utils.auk_job import main as _auk_job_main
    raise SystemExit(_auk_job_main(_aj_args))

# ── 抠图子进程：同样必须在 import PyQt5 之前退出 ──────────────
# 主进程里的 Qt 会与 onnxruntime 抢 DLL。
# 开发：python -m utils.matting_job <meta.json>
# 打包：mainv921.exe --matting-job <meta.json>
if "--matting-job" in sys.argv:
    _mj_args = [a for a in sys.argv[1:] if a != "--matting-job"]
    from utils.matting_job import main as _matting_job_main
    raise SystemExit(_matting_job_main(_mj_args))

# ── 界面缩放：必须在创建 QApplication 之前写入 QT_SCALE_FACTOR ──────────
# 「关于」弹窗改倍数 → 写 user.txt → 重启；此处读偏好并设全局缩放。
# v9.13 重构时曾漏掉这段，导致选 1.5× 等后重启仍停在 1×；入口为 mainv921.py。
_UI_SCALE_OPTIONS = (0.75, 1.0, 1.25, 1.5)


def _app_root_early() -> str:
    if getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS"):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _peek_ui_scale() -> float:
    """不依赖 Qt / user_prefs，尽早读 user.txt 里的缩放倍数。"""
    root = _app_root_early()
    for rel in (("userdata", "user.txt"),):
        path = os.path.join(root, *rel)
        try:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                continue
            raw = (data.get("ui") or {}).get("scale", 1.0)
            s = float(raw)
        except Exception:
            continue
        s = max(0.5, min(3.0, s))
        best = min(_UI_SCALE_OPTIONS, key=lambda x: abs(x - s))
        if abs(best - s) < 0.05:
            s = float(best)
        return s
    return 1.0


def _apply_qt_scale_factor(scale: float) -> None:
    """写入环境变量；只能影响此后创建的 QApplication。"""
    try:
        s = float(scale)
    except (TypeError, ValueError):
        s = 1.0
    # 关掉系统 DPI 自动缩放，避免与 QT_SCALE_FACTOR 叠乘
    os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "0"
    if abs(s - 1.0) < 1e-6:
        os.environ["QT_SCALE_FACTOR"] = "1"
        return
    t = f"{s:.4f}".rstrip("0").rstrip(".")
    os.environ["QT_SCALE_FACTOR"] = t


_EARLY_UI_SCALE = _peek_ui_scale()
_apply_qt_scale_factor(_EARLY_UI_SCALE)
# ─────────────────────────────────────────────────────────────────

# 旧 records/gallery/cards 收进 data/，须在写日志之前完成
try:
    from utils.app_paths import ensure_data_layout
    ensure_data_layout()
except Exception:
    pass

# ── 硬崩溃兜底：Qt/原生访问违规时把 Python 栈写进 data/crash_*.log ──────────
# 语音克隆等子进程只吃 CPU/显存，主进程的“程序突然消失”大多是 Qt
# 卸载或线程竞争触发的原生崩溃，没有 Python traceback。这里注册 faulthandler，
# 一旦发生 access violation，把当时所有线程的 Python 栈落到 data/ 里。
# 启动时先把上次留下的非空 crash 日志归档进 log/faulthandler_history.log（追加，持久），
# 单个 crash 日志只保留 7 天内且最多 20 个。
_crash_purged = 0
try:
    import faulthandler
    from datetime import datetime as _dt
    from utils.app_paths import log_dir as _data_dir
    from utils.logger import purge_old_crash_logs, archive_crash_logs
    _crash_dir = _data_dir()
    os.makedirs(_crash_dir, exist_ok=True)
    _crash_log = open(
        os.path.join(_crash_dir, "crash_%s.log" % _dt.now().strftime("%Y%m%d_%H%M%S")),
        "w", encoding="utf-8",
    )
    faulthandler.enable(file=_crash_log, all_threads=True)
    archive_crash_logs(_crash_dir, keep_path=_crash_log.name)  # 先归档到 faulthandler_history.log
    _crash_purged = purge_old_crash_logs(_crash_dir, keep_path=_crash_log.name)
except Exception:
    pass

# 屏蔽 Qt Windows 剪贴板轮询刷屏
from PyQt5.QtCore import QLoggingCategory, QtMsgType, qInstallMessageHandler
QLoggingCategory.setFilterRules(
    "qt.qpa.mime.warning=false\n"
    "qt.qpa.fonts.warning=false"
)


def _record_qt_fatal(message):
    """pythonw 丢掉 stderr。Qt 致命信息先落盘，再让 qFatal 结束进程。"""
    import traceback
    parts = [message or ""]
    try:
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(limit + 50)
        try:
            last = getattr(sys, "last_traceback", None)
            if last is not None:
                parts.append("".join(traceback.format_exception(
                    sys.last_type, sys.last_value, last)))
        finally:
            sys.setrecursionlimit(limit)
    except Exception:
        pass
    blob = "\n".join(parts).rstrip() + "\n"
    targets = []
    try:
        targets.append(_crash_log.name)
    except Exception:
        pass
    try:
        from utils.app_paths import log_dir
        targets.append(os.path.join(log_dir(), "app.log"))
    except Exception:
        pass
    for target in targets:
        try:
            with open(target, "a", encoding="utf-8") as handle:
                handle.write(blob)
                handle.flush()
        except Exception:
            pass


def _qt_quiet_font_warnings(mode, context, message):
    """高 DPI 下 DirectWrite / 中文字体缺 OpenType 表会刷屏，不影响运行。"""
    msg = message or ""
    if mode != QtMsgType.QtFatalMsg and (
        "OpenType support missing" in msg
        or "CreateFontFaceFromHDC" in msg
        or msg.startswith("DirectWrite:")
    ):
        return
    if mode == QtMsgType.QtFatalMsg:
        _record_qt_fatal(msg)
    try:
        sys.stderr.write(msg + "\n")
    except Exception:
        pass


qInstallMessageHandler(_qt_quiet_font_warnings)

from utils.logger import get_logger

log = get_logger("main")

# 未捕获异常写进 app.log；同时避免 PyQt5 槽异常触发 qFatal 终止进程
try:
    from utils.logger import install_exception_hooks
    install_exception_hooks()
except Exception:
    pass

# 换机器或换 Python 后，注册表里看图 / 文件阅读器的命令可能仍指向旧
# pythonw。启动时自动改挂到本机可用的 Python；只重写已存在的 ProgID，
# 不会改变用户当前的默认打开方式选择。
try:
    from utils.photo_viewer_cfg import repair_all_commands
    repair_all_commands()
except Exception:
    log.exception("自动修复看图/阅读器 Python 路径失败")
if _crash_purged:
    log.info("已清理过期 crash 日志 %s 个", _crash_purged)


def _drop_empty_crash_file():
    """正常退出 / Python 异常退出时：本次 crash 文件仍为空就删掉。

    启动总会预建一个空文件给 faulthandler 兜底；真崩溃会有栈内容、
    非空保留，只有从没崩过的空占位会被清掉，避免空文件堆积。
    """
    try:
        p = _crash_log.name
    except Exception:
        return
    try:
        if os.path.getsize(p) <= 0:
            os.remove(p)
    except Exception:
        pass


def _is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        log.exception("检测管理员权限失败，按非管理员处理")
        return False


def _relaunch_as_admin():
    """用管理员权限重新启动当前脚本，然后退出当前进程。

    默认不再自动提权（减少 UAC 弹窗与杀软误报）。
    需要时：python mainv921.py --as-admin
    视频处理右列的目录映射也可单独勾选「以管理员权限执行」。
    """
    script = os.path.abspath(sys.argv[0])
    # 去掉 --as-admin，避免提权后再次递归
    rest = [a for a in sys.argv[1:] if a != "--as-admin"]
    params = " ".join(f'"{a}"' for a in rest)
    log.info("请求管理员权限重新启动: %s", script)
    ret = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable,
        f'"{script}" {params}',
        None, 1
    )
    if not ret or ret <= 32:
        log.error("ShellExecuteW runas 失败 ret=%s", ret)
    sys.exit(0)


# 仅在显式传入 --as-admin 时提权；默认普通用户启动
if "--as-admin" in sys.argv and not _is_admin():
    _relaunch_as_admin()

from PyQt5.QtCore import QAbstractNativeEventFilter, QEvent, QObject, QTimer
from PyQt5.QtWidgets import QApplication, QDialog, QMenu
from ui_main import MainWindow
from utils.scroll_layout import reserve_vertical_scrollbar
from styles.action_buttons import stable_scroll_button


class _ApplicationUiFilter(QObject):
    """吃掉悬停产生的 ToolTip 事件，全程序不再弹出悬停提示。

    点一下才调用的 QToolTip.showText（例如「已复制」）不走这条，仍然保留。
    """

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.ToolTip:
            return not bool(obj.property("showFullPath"))
        if kind == QEvent.Show:
            reserve_vertical_scrollbar(obj)
            stable_scroll_button(obj)
        if kind == QEvent.Show and isinstance(obj, (QDialog, QMenu)) and obj.parentWidget() is None:
            sheet = getattr(QApplication.instance(), "_assistant_sheet", "")
            if sheet and not getattr(obj, "_assistant_popup", False):
                obj._assistant_popup = True
                obj._assistant_local_css = obj.styleSheet()
                obj.setStyleSheet(sheet + obj._assistant_local_css)
        return False



class _NativeCloseFilter(QAbstractNativeEventFilter):
    """记录发给主窗的 WM_CLOSE / 会话结束消息，不拦截。"""

    _WM_NAMES = {
        0x0010: "WM_CLOSE",
        0x0011: "WM_QUERYENDSESSION",
        0x0016: "WM_ENDSESSION",
    }
    _ENDSESSION_FLAGS = (
        (0x00000001, "ENDSESSION_CLOSEAPP"),
        (0x40000000, "ENDSESSION_CRITICAL"),
        (0x80000000, "ENDSESSION_LOGOFF"),
    )

    def __init__(self, win):
        super().__init__()
        self._win = win

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType not in ("windows_generic_MSG", "windows_dispatcher_MSG"):
                return False, 0
            try:
                from ctypes import wintypes
            except Exception:
                return False, 0
            msg = wintypes.MSG.from_address(int(message))
            mid = int(msg.message)
            name = self._WM_NAMES.get(mid)
            if not name:
                return False, 0
            try:
                main_hwnd = int(self._win.winId()) if self._win is not None else 0
            except Exception:
                main_hwnd = 0
            hwnd_raw = getattr(msg, "hWnd", None)
            if hwnd_raw is None:
                hwnd_raw = getattr(msg, "hwnd", None)
            hwnd = int(hwnd_raw or 0)
            if main_hwnd and hwnd and hwnd != main_hwnd:
                return False, 0
            wparam = int(msg.wParam or 0)
            lparam = int(msg.lParam or 0)
            flags = []
            if mid in (0x0011, 0x0016):
                for bit, label in self._ENDSESSION_FLAGS:
                    if lparam & bit:
                        flags.append(label)
            extra = ""
            if mid == 0x0016:
                extra = " ending=%s" % bool(wparam)
            if flags:
                extra += " flags=%s" % "|".join(flags)
            try:
                from ui_main import _foreground_window_info
                fg = _foreground_window_info()
            except Exception:
                fg = "?"
            log.info(
                "系统消息 %s hwnd=%s main_hwnd=%s wParam=%s lParam=%s%s fg=%s",
                name, hwnd, main_hwnd, wparam, lparam, extra, fg,
            )
        except Exception:
            pass
        return False, 0


def _process_rss_mb():
    try:
        class _PMC(ctypes.Structure):
            _fields_ = (
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            )

        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        if psapi.GetProcessMemoryInfo(
            k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb
        ):
            return int(pmc.WorkingSetSize // (1024 * 1024))
    except Exception:
        pass
    return None


def _log_heartbeat():
    try:
        rss = _process_rss_mb()
        log.info("心跳 pid=%s rss_mb=%s", os.getpid(), rss)
    except Exception:
        pass


def _on_about_to_quit():
    try:
        from utils.user_prefs import prefs_writer
        if not prefs_writer.idle.wait(5):
            log.warning("退出时仍有配置写入未完成")
        log.info("即将退出 aboutToQuit")
    except Exception:
        pass


def _install_close_trace(app, win):
    """安装关窗/会话消息过滤、即将退出日志和 5 分钟心跳。失败不影响运行。"""
    try:
        app.aboutToQuit.connect(_on_about_to_quit)
    except Exception:
        pass
    try:
        flt = _NativeCloseFilter(win)
        app.installNativeEventFilter(flt)
        app._da_close_filter = flt
    except Exception:
        pass
    try:
        timer = QTimer(app)
        timer.setInterval(5 * 60 * 1000)
        timer.timeout.connect(_log_heartbeat)
        timer.start()
        app._da_heartbeat_timer = timer
    except Exception:
        pass


def _patch_windows_fonts(app):
    """挡住 DirectWrite 加载 Fixedsys 等位图字体。

    高 DPI（如 144）下 Qt 会拿 Fixedsys 当回退，CreateFontFaceFromHDC 失败，
    控制台刷「指示输入文件中的错误」。程序仍能开，但每次启动都吓人。
    """
    from PyQt5.QtGui import QFont

    prefer = ["Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑", "Segoe UI"]
    for bad in (
        "Fixedsys", "System", "Terminal", "Modern", "Roman", "Script",
        "Small Fonts", "MS Sans Serif", "MS Serif",
        "Courier", "Courier New",
    ):
        try:
            QFont.insertSubstitutions(bad, prefer)
        except Exception:
            try:
                QFont.insertSubstitution(bad, prefer[0])
            except Exception:
                pass
    f = QFont()
    try:
        f.setFamilies(prefer)
    except Exception:
        f = QFont(prefer[0])
    f.setStyleHint(QFont.SansSerif)
    try:
        f.setStyleStrategy(QFont.PreferOutline | QFont.PreferQuality)
    except Exception:
        pass
    f.setPointSize(13)
    app.setFont(f)


def _final_teardown(app, win, code):
    """事件循环结束后的收尾，最后用 os._exit 直接结束进程。

    窗口已关、各页 shutdown 已在 closeEvent 里做过。这里再兜底停掉仍在跑的后台线程
    （全局键盘监听、速存图片浏览器监控、中转站），然后跳过 Python 解释器收尾——
    收尾阶段 sip/Qt 对象与仍在运行的线程竞争，曾在退出时触发 sip 访问违规。
    """
    steps = (
        ("速存图片浏览器监控", lambda: win.page_fast._browser_image_save.configure(False)),
        ("中转站", lambda: __import__("utils.yun_host", fromlist=["shutdown"]).shutdown()),
        ("键盘监听", lambda: __import__("keyboard").unhook_all()),
        ("事件队列", lambda: app.processEvents()),
    )
    for name, fn in steps:
        try:
            fn()
        except Exception:
            pass
    try:
        faulthandler.disable()
    except Exception:
        pass
    try:
        _crash_log.close()
    except Exception:
        pass
    _drop_empty_crash_file()
    if getattr(sys, "frozen", False):
        sys.exit(code)  # PyInstaller onefile 需要正常收尾以清理临时目录
    try:
        import atexit
        atexit._run_exitfuncs()  # 含 logging.shutdown 与 OCR 守护进程清理
    except Exception:
        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    os._exit(int(code) if isinstance(code, int) else 0)


if __name__ == "__main__":
    log.info(
        "启动桌面助手 v9.21 admin=%s frozen=%s argv=%s "
        "ui_scale=%s QT_SCALE_FACTOR=%s",
        _is_admin(),
        getattr(sys, "frozen", False),
        sys.argv[1:],
        _EARLY_UI_SCALE,
        os.environ.get("QT_SCALE_FACTOR", ""),
    )
    # 替换表尽量赶在 QApplication 建库之前，减少启动瞬间就去加载 Fixedsys
    try:
        from PyQt5.QtGui import QFont as _QFontEarly
        for _bad in (
            "Fixedsys", "System", "Terminal", "Modern", "Roman", "Script",
            "Small Fonts", "MS Sans Serif", "MS Serif",
        ):
            try:
                _QFontEarly.insertSubstitutions(
                    _bad,
                    ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"],
                )
            except Exception:
                pass
    except Exception:
        pass
    app = QApplication(sys.argv)
    # 父对象挂在 app 上，避免过滤器被回收后悬停提示又冒出来。
    app.installEventFilter(_ApplicationUiFilter(app))
    _patch_windows_fonts(app)
    try:
        try:
            from utils.ui_watchdog import UiWatchdog
            app._ui_watchdog = UiWatchdog(app)
        except Exception:
            log.exception("UI watchdog unavailable")
        win = MainWindow()
        if hasattr(app, "_ui_watchdog"):
            app._ui_watchdog.page = type(win.stack.currentWidget()).__name__
        win.show()
        try:
            _install_close_trace(app, win)
        except Exception:
            try:
                log.exception("安装退出追踪失败")
            except Exception:
                pass
        code = app.exec_()
    except Exception:
        log.exception("主程序异常退出")
        _drop_empty_crash_file()
        raise
    log.info("进程退出 code=%s", code)
    _final_teardown(app, win, code)
    sys.exit(code)
