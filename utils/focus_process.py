"""Persistent Windows accessibility helper. Only HWNDs and probe results cross the pipe."""
import json
import os
from multiprocessing import Pipe
from pathlib import Path
import subprocess
import sys
import time


def serve(handle):
    from multiprocessing.connection import PipeConnection
    from utils import quick_input_hook as hook
    import ctypes
    # Avoid leaving a crashed helper waiting for a Windows error dialog.
    ctypes.windll.kernel32.SetErrorMode(0x8001)
    with PipeConnection(handle) as conn:
        if hook.ole32.CoInitializeEx(None, 0) not in (0, 1):
            return 1
        try:
            conn.send_bytes(b"ready")
            while True:
                raw = conn.recv_bytes(64)
                if not raw:
                    return 0
                hwnd = int(raw)
                try:
                    result = hook.probe_caret(hwnd) if hwnd == hook.user32.GetForegroundWindow() else {}
                except Exception:
                    result = None
                conn.send_bytes(json.dumps(result).encode("ascii"))
        except (EOFError, OSError):
            return 0
        finally:
            hook._release(getattr(hook._uia, "ptr", None))
            hook.ole32.CoUninitialize()


class FocusProcess:
    def __init__(self):
        self.proc = self.conn = None
        self.failures = 0
        self.resume = 0

    def start(self):
        startup = subprocess.STARTUPINFO()
        self.conn, child = Pipe()
        with child:
            handle = child.fileno()
            os.set_handle_inheritable(handle, True)
            startup.lpAttributeList = {"handle_list": [handle]}
            args = [sys.executable]
            if getattr(sys, "frozen", False):
                args.append("--focus-probe")
            else:
                args.extend(["-m", "utils.focus_process"])
            self.proc = subprocess.Popen(
                args + [str(handle)], startupinfo=startup, close_fds=True,
                cwd=str(Path(sys.executable).parent if getattr(sys, "frozen", False)
                        else Path(__file__).resolve().parents[1]),
                creationflags=subprocess.CREATE_NO_WINDOW)
        if not self.conn.poll(4) or self.conn.recv_bytes(16) != b"ready":
            raise TimeoutError("focus helper startup")

    def probe(self, hwnd):
        if time.monotonic() < self.resume:
            return None
        try:
            if self.proc is None:
                self.start()
            self.conn.send_bytes(str(int(hwnd)).encode("ascii"))
            if not self.conn.poll(.65):
                raise TimeoutError("focus helper response")
            result = json.loads(self.conn.recv_bytes(4096))
            if result is None:
                raise OSError("focus detection failed")
            if result.get("rect"):
                result["rect"] = tuple(result["rect"])
            self.failures = 0
            return result
        except (OSError, EOFError, ValueError, subprocess.SubprocessError) as exc:
            self.close()
            self.failures += 1
            self.resume = time.monotonic() + min(10, .25 * 2 ** min(6, self.failures - 1))
            from utils.logger import get_logger
            get_logger(__name__).warning("Focus fallback: %s (count=%d)", exc, self.failures)
            return None

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        if self.proc is not None:
            try:
                self.proc.wait(timeout=.15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=1)
            finally:
                self.proc = None


if __name__ == "__main__":
    raise SystemExit(serve(int(sys.argv[1])))
