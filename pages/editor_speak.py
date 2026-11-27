from __future__ import annotations

import os
import sys

from PyQt5.QtCore import QObject, Qt, QSize, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import QPushButton

from styles.style_all import STD_BUTTON_H, apply_std_button, tk
from utils.app_paths import app_root

SPEAK_BG = "#7DB9F0"
SPEAK_HOVER = "#96CCF5"
SPEAK_PRESS = "#5EA3E0"
SPEAK_FG = "#10233A"
_TIP = "有选区读选区，否则从光标读到文末"


def _ensure_reader_path():
    root = app_root()
    mv = os.path.join(root, "MarkdownViewer")
    if os.path.isdir(mv) and mv not in sys.path:
        sys.path.insert(0, mv)
    return root


def speakable_plain(src):
    """去掉 Markdown 标记，只留下朗读用的可见正文。失败则退回原文。"""
    raw = (src or "").replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        return ""
    try:
        _ensure_reader_path()
        from md_view import parse_document, visible_text
    except Exception:
        return raw.strip()
    try:
        blocks, meta = parse_document(raw)
        refs = (meta or {}).get("refs") or {}
    except Exception:
        try:
            return visible_text(raw).strip()
        except Exception:
            return raw.strip()

    parts = []

    def inline(text):
        try:
            return (visible_text(text or "", refs) or "").strip()
        except Exception:
            return (text or "").strip()

    def walk(items):
        for block in items or []:
            if not isinstance(block, dict):
                continue
            kind = block.get("t")
            if kind == "h":
                t = inline(block.get("text") or "")
                if t:
                    parts.append(t)
            elif kind == "p":
                t = inline(block.get("text") or "")
                if t:
                    parts.append(t)
            elif kind == "quote":
                walk(block.get("blocks") or [])
            elif kind == "callout":
                t = inline(block.get("title") or "")
                if t:
                    parts.append(t)
                walk(block.get("blocks") or [])
            elif kind in ("code", "math"):
                t = (block.get("text") or "").strip()
                if t:
                    parts.append(t)
            elif kind in ("ul", "ol"):
                for item in block.get("items") or []:
                    if isinstance(item, dict):
                        walk(item.get("blocks") or [])
            elif kind == "table":
                for row in block.get("rows") or []:
                    cells = [inline(c if isinstance(c, str) else str(c or "")) for c in (row or [])]
                    line = " ".join(c for c in cells if c)
                    if line:
                        parts.append(line)
            elif kind in ("fm", "hr"):
                continue

    walk(blocks)
    text = "\n".join(parts).strip()
    return text or raw.strip()


def make_speak_icon(kind, color, size=12):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.NoPen)
    if kind == "pause":
        bar = max(2, size // 5)
        gap = max(2, size // 5)
        x = (size - (bar * 2 + gap)) // 2
        painter.drawRoundedRect(x, 1, bar, size - 2, 1, 1)
        painter.drawRoundedRect(x + bar + gap, 1, bar, size - 2, 1, 1)
    else:
        path = QPainterPath()
        path.moveTo(size * 0.30, size * 0.14)
        path.lineTo(size * 0.30, size * 0.86)
        path.lineTo(size * 0.88, size * 0.50)
        path.closeSubpath()
        painter.drawPath(path)
    painter.end()
    return QIcon(pm)


def _speak_on_qss():
    inner = STD_BUTTON_H - 4
    return (
        'QPushButton[kind="std"] {'
        " background: %s; border: 1px solid %s; color: %s;"
        " padding: 1px 4px; min-height: %spx; max-height: %spx;"
        " min-width: 0px; font-size: 12px; font-weight: 600; border-radius: 7px;"
        "}"
        'QPushButton[kind="std"]:hover { background: %s; border-color: %s; color: %s; }'
        'QPushButton[kind="std"]:pressed { background: %s; border-color: %s; }'
    ) % (SPEAK_BG, SPEAK_PRESS, SPEAK_FG, inner, inner, SPEAK_HOVER, SPEAK_BG, SPEAK_FG, SPEAK_PRESS, SPEAK_PRESS)


def style_speak_button(btn, on, paused=False):
    apply_std_button(btn)
    if on:
        btn.setStyleSheet(_speak_on_qss())
        color = SPEAK_FG
    else:
        btn.setStyleSheet("")
        apply_std_button(btn)
        try:
            color = tk("text")
        except Exception:
            color = "#e8e8e8"
    icon = "play" if (not on or paused) else "pause"
    btn.setIcon(make_speak_icon(icon, color))
    btn.setIconSize(QSize(10, 10))
    btn.setProperty("speakOn", "true" if on else "false")
    st = btn.style()
    if st is not None:
        st.unpolish(btn)
        st.polish(btn)
    btn.update()


def make_speak_button(label):
    btn = apply_std_button(QPushButton(label))
    btn.setMinimumWidth(0)
    btn.setToolTip(_TIP)
    style_speak_button(btn, False)
    return btn


class EditorSpeak(QObject):
    """编辑器的异步 SAPI 朗读，所有 COM 调用都在同一个 Qt 线程上。"""

    changed = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.voice = "男"
        self.on = False
        self.paused = False
        self._speaker = None
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._check_done)

    def _check_done(self):
        try:
            done = self.on and not self.paused and self._speaker.WaitUntilDone(0)
        except Exception as exc:
            self.stop()
            self.failed.emit(str(exc))
            return
        if done:
            self._timer.stop()
            self.on = False
            self.changed.emit()

    def start(self, text, voice):
        text = speakable_plain(text)
        if not text:
            self.failed.emit("没有可朗读的文字")
            return False
        self.stop(silent=True)
        name = "Huihui" if voice == "女" else "Kangkang"
        try:
            from win32com.client import Dispatch

            if self._speaker is None:
                self._speaker = Dispatch("SAPI.SpVoice")
            token = Dispatch("SAPI.SpObjectToken")
            token.SetId(r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_zhCN_" + name + "M", "", False)
            self._speaker.Voice = token
            self._speaker.Speak(text, 1 | 16)  # SVSFlagsAsync | SVSFIsNotXML
        except Exception as exc:
            self.changed.emit()
            self.failed.emit(f"无法启用 Windows 中文声音 {name}：{exc}")
            return False
        self.voice = voice
        self.on = True
        self._timer.start()
        self.changed.emit()
        return True

    def toggle(self, voice, text):
        if not self.on or self.voice != voice:
            return self.start(text, voice)
        try:
            if self.paused:
                self._speaker.Resume()
            else:
                self._speaker.Pause()
            self.paused = not self.paused
            self.changed.emit()
            return True
        except Exception as exc:
            self.stop()
            self.failed.emit(str(exc))
            return False

    def stop(self, silent=False):
        self._timer.stop()
        if self.on:
            try:
                if self.paused:
                    self._speaker.Resume()
                self._speaker.Speak("", 1 | 2)  # SVSFlagsAsync | SVSFPurgeBeforeSpeak
            except Exception:
                self._speaker = None
        self.on = self.paused = False
        if not silent:
            self.changed.emit()

    def close(self):
        self.stop()
        self._speaker = None
