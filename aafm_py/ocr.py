# -*- coding: utf-8 -*-
"""Windows 自带 OCR（Windows.Media.Ocr）封装。

用来识别 QQ 表情包图片里的文字（例如「睡觉」「晚安」）。
只在 Windows 上可用；失败时返回空字符串，绝不影响主流程。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from typing import Optional

_PS_SCRIPT = r'''param([Parameter(Mandatory=$true)][string]$Path)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1)
function Await($op, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
    $task.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = $null
try {
    $lang = [Windows.Globalization.Language]::new('zh-Hans-CN')
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
} catch { }
if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if (-not $engine) { exit 0 }
$res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$res.Text
'''

_script_lock = threading.Lock()
_script_path: Optional[str] = None
_ocr_lock = threading.Lock()


def _work_dir() -> str:
    base = os.path.join(tempfile.gettempdir(), 'ahim_ocr')
    os.makedirs(base, exist_ok=True)
    return base


def _ensure_script() -> str:
    global _script_path
    with _script_lock:
        if _script_path and os.path.isfile(_script_path):
            return _script_path
        path = os.path.join(_work_dir(), 'win_ocr.ps1')
        old = ''
        try:
            if os.path.isfile(path):
                with open(path, 'r', encoding='utf-8-sig') as f:
                    old = f.read()
        except OSError:
            old = ''
        if old != _PS_SCRIPT:
            with open(path, 'w', encoding='utf-8-sig') as f:
                f.write(_PS_SCRIPT)
        _script_path = path
        return path


def available() -> bool:
    return os.name == 'nt'


def ocr_bytes(data: bytes, timeout: float = 8.0) -> str:
    """识别图片（jpg/png/gif 首帧等）里的文字，返回一行文本；失败返回 ''。"""
    if not data or os.name != 'nt':
        return ''
    img_path = ''
    try:
        fd, img_path = tempfile.mkstemp(prefix='img_', suffix='.jpg', dir=_work_dir())
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        script = _ensure_script()
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        with _ocr_lock:
            proc = subprocess.run(
                ['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                 'Bypass', '-File', script, '-Path', img_path],
                capture_output=True, timeout=timeout, creationflags=flags)
        out = proc.stdout or b''
        for enc in ('utf-8', 'utf-16', 'gbk'):
            try:
                text = out.decode(enc)
            except UnicodeDecodeError:
                continue
            text = ' '.join(text.split())
            if text:
                return text
        return ''
    except Exception:  # noqa: BLE001
        return ''
    finally:
        if img_path:
            try:
                os.remove(img_path)
            except OSError:
                pass
