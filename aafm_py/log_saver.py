"""Low-level persistence of the in-app log.

All log / chat / server lines are buffered in memory and flushed to disk under
``logs/`` as ``<yyyy>_<mm>_<dd>_第N次.txt``:

- once whenever the calendar day rolls over while the app is running;
- once when the app closes.

``N`` is the sequence number for that date (第1次, 第2次, ...), derived from the
files already present so nothing is ever overwritten.

After the TXT file is written, a sibling ``<same name>.html`` is generated from
that TXT file (same naming rule) with three severity colours: error = red,
warning = yellow, info = gray.

This module is pure standard library and has no UI dependency; the controller
owns a single :class:`LogSaver` instance.
"""
from __future__ import annotations

import datetime
import html
import os
import re
import threading
from typing import List, Optional, Sequence, Tuple

DEFAULT_LOG_DIR = 'logs'

LEVEL_ERROR = 'error'
LEVEL_WARN = 'warn'
LEVEL_INFO = 'info'

_ERROR_RE = re.compile(
    r'(错误|失败|出错|异常|異常|无效|被踢出|断开|崩溃|无法|拒绝|致命|不存在|'
    r'Error|Exception|Failed|Failure|Invalid|Timeout|Timed out|Refused|Denied|'
    r'Cannot|Unable|Crash(?:ed)?|Traceback|ENOENT|ECONNREFUSED)',
    re.I,
)
_WARN_RE = re.compile(
    r'(警告|注意|提醒|小心|请提前|重启|重连|掉线|未找到|尚未|未能|跳过|取消|'
    r'冷却|等待|稍后|受限|失效|请先|请勿|请检查|'
    r'Warn(?:ing)?|Retry|Reconnect|Restart|Kicked?|Missing|Not found|Fallback)',
    re.I,
)


def normalize_level(level) -> str:
    """Collapse every caller tag into one of error / warn / info."""
    lv = str(level or '').strip().lower()
    if lv in ('error', 'err', 'critical', 'fatal', 'failed', 'failure'):
        return LEVEL_ERROR
    if lv in ('warn', 'warning', 'warnning'):
        return LEVEL_WARN
    return LEVEL_INFO


def classify_line(text, level=None) -> str:
    """Return error / warn / info for one log line.

    Explicit error/warn levels are trusted. For everything else (including
    server chat, action bar and plain info lines) fall back to keyword
    detection so server-side warnings/errors still get the right colour.
    """
    lv = normalize_level(level)
    if lv in (LEVEL_ERROR, LEVEL_WARN):
        return lv
    s = str(text or '')
    if _ERROR_RE.search(s):
        return LEVEL_ERROR
    if _WARN_RE.search(s):
        return LEVEL_WARN
    return LEVEL_INFO


def _html_page(title: str, rows: List[Tuple[str, str]]) -> str:
    counts = {LEVEL_ERROR: 0, LEVEL_WARN: 0, LEVEL_INFO: 0}
    body_parts: List[str] = []
    stamp_re = re.compile(r'^(\[\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\])\s?(.*)$')
    for line, cls in rows:
        counts[cls] = counts.get(cls, 0) + 1
        m = stamp_re.match(line)
        if m:
            stamp, rest = m.group(1), m.group(2)
            inner = (f'<span class="ts">{html.escape(stamp)}</span> '
                     f'{html.escape(rest)}')
        else:
            inner = html.escape(line)
        body_parts.append(f'<div class="line {cls}">{inner}</div>')
    generated = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{
    --bg: #f6f7f9;
    --panel: #ffffff;
    --text: #37474f;
    --muted: #90a4ae;
    --error: #c62828;
    --error-bg: #fdecea;
    --error-border: #e53935;
    --warn: #9a6700;
    --warn-bg: #fff8e1;
    --warn-border: #f9a825;
    --info: #546e7a;
    --info-bg: #f5f6f8;
    --info-border: #cfd8dc;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 24px clamp(12px, 3vw, 40px) 40px;
    background: var(--bg);
    color: var(--text);
    font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", system-ui, sans-serif;
  }}
  .shell {{ max-width: 1280px; margin: 0 auto; }}
  header {{
    position: sticky; top: 12px; z-index: 2;
    background: var(--panel);
    border: 1px solid #e3e8ec;
    border-radius: 10px;
    padding: 14px 18px;
    box-shadow: 0 4px 18px rgba(38, 50, 56, 0.06);
    margin-bottom: 14px;
  }}
  h1 {{ margin: 0 0 6px; font-size: 18px; font-weight: 600; letter-spacing: .2px; }}
  .meta {{ color: var(--muted); font-size: 12px; }}
  .legend {{ margin-top: 8px; display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--info); }}
  .dot {{ display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 5px; vertical-align: 0; }}
  .dot.error {{ background: var(--error); }}
  .dot.warn {{ background: var(--warn-border); }}
  .dot.info {{ background: #90a4ae; }}
  .log {{
    background: var(--panel);
    border: 1px solid #e3e8ec;
    border-radius: 10px;
    padding: 10px 0;
    box-shadow: 0 4px 18px rgba(38, 50, 56, 0.05);
    overflow-x: auto;
  }}
  .line {{
    font-family: Consolas, "Cascadia Mono", "SFMono-Regular", Menlo, monospace;
    font-size: 13px;
    line-height: 1.65;
    padding: 2px 16px 2px 13px;
    border-left: 3px solid transparent;
    white-space: pre-wrap;
    word-break: break-word;
  }}
  .line.error {{ color: var(--error); background: var(--error-bg); border-left-color: var(--error-border); }}
  .line.warn {{ color: var(--warn); background: var(--warn-bg); border-left-color: var(--warn-border); }}
  .line.info {{ color: var(--info); border-left-color: var(--info-border); }}
  .ts {{ color: var(--muted); }}
  .line.error .ts {{ color: #e57373; }}
  .line.warn .ts {{ color: #c49000; }}
  .empty {{ padding: 18px; color: var(--muted); font-size: 13px; }}
</style>
</head>
<body>
<div class="shell">
  <header>
    <h1>{html.escape(title)}</h1>
    <div class="meta">生成时间 {html.escape(generated)} · 共 {len(rows)} 行</div>
    <div class="legend">
      <span><i class="dot error"></i>错误 {counts[LEVEL_ERROR]}</span>
      <span><i class="dot warn"></i>警告 {counts[LEVEL_WARN]}</span>
      <span><i class="dot info"></i>信息 {counts[LEVEL_INFO]}</span>
    </div>
  </header>
  <div class="log">
    {''.join(body_parts) if body_parts else '<div class="empty">（无日志）</div>'}
  </div>
</div>
</body>
</html>
'''


def convert_txt_to_html(txt_path: str, levels: Optional[Sequence[str]] = None) -> str:
    """Convert a saved TXT log to a sibling HTML file (same base name).

    ``levels`` may carry the exact level for each TXT line; when omitted (or
    shorter than the file), levels are inferred from the line text so even old
    TXT logs can be converted later. Returns the HTML path.
    """
    with open(txt_path, 'r', encoding='utf-8', errors='replace') as f:
        lines = f.read().splitlines()
    rows: List[Tuple[str, str]] = []
    for i, line in enumerate(lines):
        lv = levels[i] if levels is not None and i < len(levels) else ''
        rows.append((line, classify_line(line, lv)))
    title = os.path.basename(txt_path)
    page = _html_page(title, rows)
    html_path = os.path.splitext(txt_path)[0] + '.html'
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(page)
    return html_path


class LogSaver:
    def __init__(self, base_dir: str, log_dir: str = DEFAULT_LOG_DIR,
                 enabled: bool = True):
        self.base_dir = base_dir
        self.enabled = bool(enabled)
        self.dir = log_dir if os.path.isabs(log_dir) else os.path.join(base_dir, log_dir)
        self._lock = threading.Lock()
        # Each buffered entry is (formatted_line, level).
        self._buffer: List[Tuple[str, str]] = []
        # Date the current buffer started on (i.e. which day these lines belong
        # to). ``None`` means the buffer is empty.
        self._buffer_date: Optional[datetime.date] = None

    # ------------------------------------------------------------------
    # Recording
    # ------------------------------------------------------------------
    def add(self, text, level: str = 'info') -> None:
        """Append one log line (with a timestamp) to the in-memory buffer."""
        if not self.enabled:
            return
        text = str(text if text is not None else '').rstrip('\n')
        if not text:
            return
        now = datetime.datetime.now()
        stamp = now.strftime('%Y-%m-%d %H:%M:%S')
        lv = str(level or LEVEL_INFO).strip().lower() or LEVEL_INFO
        with self._lock:
            if self._buffer_date is None:
                self._buffer_date = now.date()
            self._buffer.append((f'[{stamp}] {text}', lv))

    # ------------------------------------------------------------------
    # Saving
    # ------------------------------------------------------------------
    def maybe_roll(self) -> Optional[str]:
        """Flush the buffer if the calendar day changed. Returns the file path."""
        if not self.enabled:
            return None
        today = datetime.date.today()
        with self._lock:
            if self._buffer_date is None or self._buffer_date == today:
                return None
            date = self._buffer_date
        return self._save(date)

    def flush(self) -> Optional[str]:
        """Flush the current buffer (called on shutdown). Returns the file path."""
        if not self.enabled:
            return None
        with self._lock:
            date = self._buffer_date
        if date is None:
            return None
        return self._save(date)

    def _save(self, date: datetime.date) -> Optional[str]:
        try:
            os.makedirs(self.dir, exist_ok=True)
        except OSError:
            return None

        with self._lock:
            entries = self._buffer
            self._buffer = []
            self._buffer_date = None
        if not entries:
            return None

        prefix = date.strftime('%Y_%m_%d')
        index = self._next_index(prefix)
        txt_path = ''
        try:
            while True:
                path = os.path.join(self.dir, f'{prefix}_第{index}次.txt')
                try:
                    # Reserve the name atomically, including across instances.
                    with open(path, 'x', encoding='utf-8') as f:
                        f.write('\n'.join(line for line, _ in entries) + '\n')
                    txt_path = path
                    break
                except FileExistsError:
                    index += 1
        except OSError:
            # Writing failed: put the entries back so nothing is lost.
            with self._lock:
                self._buffer[:0] = entries
                if self._buffer_date is None:
                    self._buffer_date = date
            return None
        # TXT is safely on disk; now turn the same TXT into a coloured HTML copy.
        # Multi-line entries become several TXT lines: repeat their level to stay aligned.
        flat_levels: List[str] = []
        for line, lv in entries:
            flat_levels.extend([lv] * max(1, len(line.splitlines())))
        try:
            convert_txt_to_html(txt_path, flat_levels)
        except OSError:
            pass
        return txt_path

    def _next_index(self, prefix: str) -> int:
        pattern = re.compile(r'^' + re.escape(prefix) + r'_第(\d+)次\.txt$')
        highest = 0
        try:
            for name in os.listdir(self.dir):
                m = pattern.match(name)
                if m:
                    highest = max(highest, int(m.group(1)))
        except OSError:
            pass
        return highest + 1
