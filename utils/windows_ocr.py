"""图片处理页的本机 Windows OCR。使用系统自带的 Windows PowerShell 调用 WinRT。"""
import json
import os
from pathlib import Path
import re
import subprocess
import time


# 脚本固定不拼入路径和识别内容。每行输出一组文字及其像素位置。
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1
function Wait-OcrResult($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    return $task.GetAwaiter().GetResult()
}
$lang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -like 'zh*' } | Select-Object -First 1
if ($lang) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
} else {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (!$engine) { throw 'No OCR language installed' }
$file = Wait-OcrResult ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:DESK_OCR_IMAGE)) ([Windows.Storage.StorageFile])
$stream = Wait-OcrResult ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = Wait-OcrResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-OcrResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $result = Wait-OcrResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        function Write-OcrLines($result, $source) {
            foreach ($line in $result.Lines) {
                $words = @(foreach ($word in $line.Words) {
                    $r = $word.BoundingRect
                    ,@($word.Text, $r.X, $r.Y, $r.Width, $r.Height)
                })
                [Console]::WriteLine((ConvertTo-Json -InputObject @{lang=$source; words=@($words)} -Compress -Depth 4))
            }
        }
        Write-OcrLines $result 'main'
        $english = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -like 'en*' } | Select-Object -First 1
        if ($lang -and $english) {
            try {
                $second = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($english)
                $latin = Wait-OcrResult ($second.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
                Write-OcrLines $latin 'en'
            } catch { Write-Verbose 'English OCR unavailable' }
        }
    } finally { $bitmap.Dispose() }
} finally { $stream.Dispose() }
"""

_CJK = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]")


def _line_text(words):
    parts = []
    previous = None
    for word in words:
        text, x, _, _, height = word
        if previous:
            gap = x - previous[1] - previous[3]
            # 中文引擎按单字切分。保留明显的词间空白和英文单词间隔。
            if (gap > max(height, previous[4]) * .29 or
                    not _CJK.search(previous[0][-1:] + text[:1])):
                parts.append(" ")
        parts.append(text)
        previous = word
    return "".join(parts)


def _parse_lines(output):
    main, english = [], []
    for raw in output.splitlines():
        if not raw.strip():
            continue
        row = json.loads(raw)
        words = row["words"]
        if not words:
            continue
        x = min(w[1] for w in words)
        y = min(w[2] for w in words)
        right = max(w[1] + w[3] for w in words)
        bottom = max(w[2] + w[4] for w in words)
        target = english if row["lang"] == "en" else main
        target.append((_line_text(words), x, y, right, bottom))

    lines = []
    for text, x, y, right, bottom in main or english:
        # 只替换位置、范围都吻合的纯 ASCII 行，避免覆盖中文或串列。
        if text.isascii() and main:
            tolerance = max(3, (bottom - y) * .45)
            matches = [t for t, a, b, c, d in english
                       if max(abs(x-a), abs(y-b), abs(right-c), abs(bottom-d)) <= tolerance]
            if len(matches) == 1:
                text = matches[0]
        lines.append(text)
    return "\n".join(lines).strip()


def recognize(path, cancelled=lambda: False):
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not exe.is_file():
        raise RuntimeError("无法启动 Windows OCR，请使用在线 OCR。")
    with subprocess.Popen(
        [str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
        env=dict(os.environ, DESK_OCR_IMAGE=os.path.abspath(path)),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as proc:
        deadline = time.monotonic() + 30
        try:
            while not cancelled():
                try:
                    output, _ = proc.communicate(timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Windows OCR 超时，请使用在线 OCR。")
            else:
                return ""
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    if proc.returncode:
        raise RuntimeError("Windows OCR 不可用，请检查系统识别语言包，或使用在线 OCR。")
    return _parse_lines(output.decode("utf-8"))
