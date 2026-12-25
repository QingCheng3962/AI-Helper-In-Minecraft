"""本地 HTTP 服务：QQ 图片/视频 + QQ 消息 API（供网站接入）。

两类路径：

- ``/pic_http/<file>`` —— 只读图片/视频（保持原有行为，可被网站 ``<img>`` /
  ``<video>`` 直接引用）；
- ``/api/qq/messages``、``/api/qq/images``、``/api/qq/stream``、``/health``
  —— 给网站的 JSON / SSE 接口（可选 Token 鉴权）。

图片/视频保存在 ``<project>/pic_http/``，文件名由 :func:`save_image_bytes`
生成。消息只保存在内存环形缓冲（默认最近 500 条），重启后清空；媒体文件仍在
磁盘上。
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import random
import re
import threading
import time
import urllib.parse
import uuid
from collections import deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Deque, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHOTO_DIR = os.path.join(BASE_DIR, 'pic_http')
PHOTO_PREFIX = '/pic_http/'
_CHAT_DATE_RE = re.compile(r'\d{4}-\d{2}-\d{2}\Z')

try:  # 包内导入（正常情况）
    from . import chat_heads
    from . import chat_studio
    from .chat_review import ChatPendingStore
    from .envfile import load_env_file
except ImportError:  # 直接当脚本/单文件跑时
    import chat_heads  # type: ignore
    import chat_studio  # type: ignore
    from chat_review import ChatPendingStore  # type: ignore
    from envfile import load_env_file  # type: ignore


def valid_chat_date(value: str) -> bool:
    """``/chat`` 的 date 会进响应头文件名和磁盘路径，只放行 YYYY-MM-DD。"""
    return bool(_CHAT_DATE_RE.match(str(value or '').strip()))


# ----------------------------------------------------------------------
# 玩家上传日志：解析常见聊天日志格式
# ----------------------------------------------------------------------
_LINE_WITH_DATE = re.compile(
    r'^\s*\[(?P<date>\d{4}-\d{2}-\d{2})[ T](?P<time>\d{1,2}:\d{2}(?::\d{2})?)\]\s*(?P<rest>\S.*)$')
_LINE_WITH_TIME = re.compile(
    r'^\s*\[(?P<time>\d{1,2}:\d{2}:\d{2})\]\s*(?P<rest>\S.*)$')
_LINE_ANGLE = re.compile(r'^<(?P<name>[^<>]{1,24})>\s*(?P<text>.+)$')
# 冒号/» 形式只认「看起来像 Java 玩家 ID」的名字（3-16 位字母数字下划线），
# 否则「新题目: xxx」「余额: ¥1」这类系统提示会被误判成玩家发言。
_LINE_COLON = re.compile(r'^(?P<name>[A-Za-z0-9_]{3,16})\s*[:：»]\s*(?P<text>.+)$')
_LINE_TAG = re.compile(r'^\[(?P<tag>[^\]]{0,40})\]\s*:?\s*(?P<rest>.*)$')
_MC_COLOR_PATTERN = (
    r'(?:[&§]#[0-9a-fA-F]{6}'
    r'|[&§]x(?:[&§]?[0-9a-fA-F]){6}'
    r'|[&§][0-9a-fk-orA-FK-OR])'
)
_COLOR_RE = re.compile(_MC_COLOR_PATTERN)
_LEAD_COLOR_RE = re.compile(r'^(?:' + _MC_COLOR_PATTERN + r')+')
_INNER_PREFIX_RE = re.compile(
    r'^(?:' + _MC_COLOR_PATTERN + r')*\[\d{1,2}:\d{2}(?::\d{2})?\]\s*(?:' + _MC_COLOR_PATTERN + r')*')
_SERVER_NAMES = {'server', '服务器', '[server]', 'server thread'}
# 服务器公告的「命中词」：出现这些前缀/词的聊天行算服务器消息（玩家发言不需要命中）
DEFAULT_SERVER_HIT_WORDS = ('[权力宝石]', '[教育部]', '[Server]', '[+]', '[-]', 'joined')
CHAT_UPLOAD_MAX_LINES = 5000
CHAT_UPLOAD_LINE_MAX = 500


def _clean_chat_text(text: str) -> str:
    """剥掉客户端日志开头的装饰：[CHAT]、内嵌时间前缀（含其颜色码）、转义换行。

    正文里的颜色码（§a 之类）保留，页面能原样上色。
    """
    out = str(text or '').replace('\\n', ' ').strip()
    if '[CHAT]' in out:
        out = out.split('[CHAT]', 1)[1].strip()
    for _ in range(3):
        before = out
        out = _INNER_PREFIX_RE.sub('', out).strip()
        if out == before:
            break
    return out


def _chat_split_rest(rest: str, allow_colon: bool = True):
    """把「<名字> 内容」/「名字: 内容」/「[Server] 内容」拆成 (kind, name, text)。"""
    rest = str(rest or '').strip()
    # 常见日志前缀：[Server]、[Server thread/INFO]:、[CHAT] —— 先剥掉
    m = _LINE_TAG.match(rest)
    if m:
        tag = m.group('tag').strip()
        inner = m.group('rest').strip()
        low = tag.lower()
        if '/' in tag or low in ('chat', 'info', 'warn'):
            rest = inner            # 线程/级别标记，正文还在后面
        elif low.startswith('server') or low in ('服务器',):
            return 'server', '', inner
        else:
            rest = inner            # 其它前缀（[CHAT] 之类）也丢掉，别当名字
    rest = _LEAD_COLOR_RE.sub('', rest).strip().lstrip(':：').strip()
    if not rest:
        return '', '', ''
    m = _LINE_ANGLE.match(rest)
    name, text = (m.group('name').strip(), m.group('text').strip()) if m else ('', '')
    if not name and allow_colon:
        m = _LINE_COLON.match(rest)
        if m:
            name, text = m.group('name').strip(), m.group('text').strip()
    if not name:
        for prefix in ('[Server]', '[server]', 'Server:', 'SERVER:'):
            if rest.startswith(prefix):
                return 'server', '', rest[len(prefix):].strip()
        return '', '', ''
    kind = 'server' if name.strip().lower() in _SERVER_NAMES else 'player'
    return kind, ('' if kind == 'server' else name), text


def _has_chat_content(text: str) -> bool:
    plain = _COLOR_RE.sub('', str(text or ''))
    return len(re.findall(r'[0-9A-Za-z\u4e00-\u9fff]', plain)) >= 2


def hits_server_word(text: str, words=None) -> bool:
    """这条聊天是不是「服务器公告」：命中 [权力宝石]/[教育部]/[Server]/[+]/-/joined 之类。"""
    low = str(text or '').lower()
    for word in (DEFAULT_SERVER_HIT_WORDS if words is None else words):
        word = str(word or '').strip().lower()
        if word and word in low:
            return True
    return False


def parse_chat_log(text: str, date_hint: str = '', max_lines: int = CHAT_UPLOAD_MAX_LINES,
                   include_server: bool = False, server_words=None):
    """把玩家上传的日志拆成 [{kind,player,text,t}]。

    玩家发言：认得出名字就记，**不需要命中关键词**；
    服务器公告：正文命中 ``server_words``（[权力宝石]/[教育部]/[Server]/[+]/[-]/joined）
    才算，``include_server=True`` 时认不出名字的聊天行一律当广播。
    跨零点的时间会按「第二天」归到对应日期。
    """
    from datetime import datetime
    default_date = date_hint if valid_chat_date(date_hint) else datetime.now().strftime('%Y-%m-%d')
    items = []
    last_ts = None
    for raw in (text or '').splitlines():
        line = raw.strip('\ufeff\r\n')
        if not line:
            continue
        m = _LINE_WITH_DATE.match(line) or _LINE_WITH_TIME.match(line)
        if not m:
            continue
        day = m.groupdict().get('date') or default_date
        has_date = valid_chat_date(m.groupdict().get('date') or '')
        if not valid_chat_date(day):
            day = default_date
        clock = m.group('time')
        if clock.count(':') == 1:
            clock += ':00'
        raw_rest = m.group('rest')
        # 客户端日志的聊天行一定带 [CHAT]；带 [main/INFO] 这类线程/级别前缀又没 [CHAT]
        # 的是普通日志（模组列表、显卡信息…），不能按聊天解析，更不能用「名字:」兜底。
        is_chat_line = '[CHAT]' in raw_rest
        tag_m = _LINE_TAG.match(raw_rest.strip())
        thread_log = bool(tag_m) and '/' in tag_m.group('tag')
        strict = thread_log and not is_chat_line
        clean = _clean_chat_text(raw_rest)
        kind, name, body = _chat_split_rest(clean, allow_colon=not strict)
        if not body:
            if strict or not _has_chat_content(clean):
                continue
            if include_server or hits_server_word(clean, server_words):
                kind, name, body = 'server', '', clean
            else:
                continue
        body = body[:CHAT_UPLOAD_LINE_MAX]
        try:
            ts = time.mktime(datetime.strptime('%s %s' % (day, clock), '%Y-%m-%d %H:%M:%S').timetuple())
        except (TypeError, ValueError):
            continue
        # 跨午夜的日志：时间往回跳了一大截，说明进了第二天（当行自带日期的以它为准）
        if not has_date and last_ts is not None and ts < last_ts - 6 * 3600:
            ts += 86400
        last_ts = ts
        items.append({'kind': kind, 'player': name, 'text': body, 't': float(ts)})
        if len(items) >= max_lines:
            break
    return items


def parse_multipart(body: bytes, content_type: str) -> Dict[str, Any]:
    """极简 multipart/form-data 解析（不用已废弃的 cgi 模块）。"""
    out: Dict[str, Any] = {}
    m = re.search(r'boundary="?([^";]+)"?', content_type or '')
    if not m:
        return out
    delim = b'--' + m.group(1).encode('latin-1', 'replace')
    for part in body.split(delim):
        part = part.strip(b'\r\n')
        if not part or part == b'--':
            continue
        try:
            head, data = part.split(b'\r\n\r\n', 1)
        except ValueError:
            continue
        headers = head.decode('utf-8', 'replace')
        nm = re.search(r'name="([^"]*)"', headers)
        if not nm:
            continue
        fn = re.search(r'filename="([^"]*)"', headers)
        out[nm.group(1)] = {'filename': fn.group(1) if fn else '',
                            'data': data.rstrip(b'\r\n')}
    return out


def decode_chat_text(data: bytes) -> str:
    for enc in ('utf-8-sig', 'utf-8', 'gb18030'):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode('utf-8', 'replace')


def apply_chat_items(chat_store, items, tag: str = '上传'):
    """把解析出的聊天按「天」写进记录（跨天的消息自动落到各自日期）。

    返回 ``(added, skipped, days)``：``days`` 是 {日期: 新增条数}，页面用来提示。
    """
    added = skipped = 0
    days: Dict[str, int] = {}
    seen: Dict[str, set] = {}
    for item in items or []:
        try:
            day = time.strftime('%Y-%m-%d', time.localtime(float(item['t'])))
        except (KeyError, TypeError, ValueError, OSError):
            continue
        if day not in seen:
            seen[day] = chat_store.signatures_for_date(day)
        sig = (int(float(item.get('t') or 0)), str(item.get('kind') or ''),
               str(item.get('player') or ''), str(item.get('text') or ''))
        if sig in seen[day]:
            skipped += 1
            continue
        seen[day].add(sig)
        try:
            saved = chat_store.record(item.get('kind') or 'player', item.get('player') or '',
                                      item.get('text') or '', item['t'], tag=tag)
        except Exception:  # noqa: BLE001
            saved = None
        if saved:
            added += 1
            days[day] = days.get(day, 0) + 1
        else:
            skipped += 1
    return added, skipped, days


MAX_EVENTS = 500
MAX_IMAGES = 500
SSE_MAX_SECONDS = 30 * 60
CHAT_UPLOAD_MIN_INTERVAL = 15.0

_EXT_BY_MAGIC = (
    (b'\x89PNG\r\n\x1a\n', '.png'),
    (b'\xff\xd8\xff', '.jpg'),
    (b'GIF87a', '.gif'),
    (b'GIF89a', '.gif'),
)

_IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp')
_VIDEO_EXTS = ('.mp4', '.m4v', '.mov')
_MEDIA_EXTS = _IMAGE_EXTS + _VIDEO_EXTS


def guess_ext(data: bytes, hint: str = '') -> str:
    """Pick a file extension from magic bytes, falling back to the hint."""
    for magic, ext in _EXT_BY_MAGIC:
        if data.startswith(magic):
            return ext
    if len(data) > 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    clean_hint = str(hint or '').split('?', 1)[0].split('#', 1)[0]
    hint_ext = os.path.splitext(clean_hint)[1].lower()
    # MP4 / MOV share the ISO-BMFF ``ftyp`` header; prefer the hint's extension.
    if len(data) > 12 and data[4:8] == b'ftyp':
        if hint_ext in _VIDEO_EXTS:
            return hint_ext
        return '.mp4'
    if hint_ext and len(hint_ext) <= 6 and hint_ext[1:].isalnum():
        return hint_ext
    return '.jpg'


def _safe_stem(hint: str) -> str:
    """把 QQ 给的路径/URL 变成安全的文件名主干（不含扩展名）。"""
    raw = str(hint or '').strip()
    if not raw:
        return ''
    if '://' in raw:
        raw = urllib.parse.urlsplit(raw).path
    else:
        raw = raw.split('?', 1)[0]
    raw = urllib.parse.unquote(raw).replace('\\', '/')
    base = os.path.basename(raw)
    stem, ext = os.path.splitext(base)
    if ext.lower() not in _MEDIA_EXTS:
        return ''
    # 允许中文/英文/数字/._-，其余换成 _；去掉首尾的点/下划线，防止隐藏文件/穿越
    stem = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff._-]+', '_', stem)
    stem = stem.strip('._-')[:60]
    return stem


def _unique_name(stem: str, ext: str) -> str:
    """同名文件自动加 _2/_3…，不覆盖已有图片。"""
    name = stem + ext
    full = os.path.join(PHOTO_DIR, name)
    i = 1
    while os.path.exists(full):
        i += 1
        name = f'{stem}_{i}{ext}'
        full = os.path.join(PHOTO_DIR, name)
        if i > 500:
            name = f'{stem}_{random.randint(0, 0xffffff):06x}{ext}'
            full = os.path.join(PHOTO_DIR, name)
            break
    return name


def save_image_bytes(data: bytes, hint: str = '',
                     preserve_name: bool = False) -> str:
    """Save ``data`` under ``pic_http/`` and return the generated file name.

    ``data`` 可以是图片，也可以是 QQ 视频（.mp4 等）。``preserve_name=True``
    时尽量保留 QQ 原始文件名（只保留安全字符，重复自动加后缀），扩展名仍按
    真实媒体格式修正，避免 MIME 不一致。
    """
    os.makedirs(PHOTO_DIR, exist_ok=True)
    ext = guess_ext(data, hint)
    name = ''
    if preserve_name:
        stem = _safe_stem(hint)
        if stem:
            name = _unique_name(stem, ext)
    if not name:
        now = time.time()
        stamp = time.strftime('%Y%m%d_%H%M%S', time.localtime(now))
        ms = int((now - int(now)) * 1000)
        name = f'{stamp}_{ms:03d}_{random.randint(0, 0xffff):04x}{ext}'
    full = os.path.join(PHOTO_DIR, name)
    with open(full, 'wb') as f:
        f.write(data)
    return name


def parse_range(header: str, size: int):
    """Parse a single ``Range: bytes=...`` header.

    Returns ``(start, end)`` (inclusive), ``None`` when there is no usable
    Range header, or ``False`` when the range is unsatisfiable.
    """
    text = str(header or '').strip()
    if not text.lower().startswith('bytes='):
        return None
    spec = text[6:].strip()
    if not spec or ',' in spec:      # multi-range: serve the whole file
        return None
    if '-' not in spec:
        return False
    start_s, end_s = spec.split('-', 1)
    try:
        if not start_s:
            # Suffix range: the last N bytes.
            n = int(end_s)
            if n <= 0 or size <= 0:
                return False
            start = max(0, size - n)
            end = size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else size - 1
    except ValueError:
        return False
    if size <= 0 or start < 0 or start >= size or end < start:
        return False
    return start, min(end, size - 1)


def cleanup_media_dir(directory: str, keep_days: int = 7,
                      max_total_mb: int = 0,
                      now: Optional[float] = None) -> tuple:
    """Delete old media / stale temp files and enforce a total-size cap.

    ``keep_days <= 0`` disables age-based deletion; ``max_total_mb <= 0``
    disables the total-size cap. Returns ``(removed_count, freed_bytes)``.
    """
    now = time.time() if now is None else float(now)
    removed = 0
    freed = 0
    try:
        entries = []
        for name in os.listdir(directory):
            full = os.path.join(directory, name)
            if not os.path.isfile(full):
                continue
            try:
                st = os.stat(full)
            except OSError:
                continue
            entries.append([st.st_mtime, st.st_size, full, name.lower()])
    except OSError:
        return 0, 0

    def _drop(entry) -> None:
        nonlocal removed, freed
        try:
            os.unlink(entry[2])
            removed += 1
            freed += entry[1]
        except OSError:
            pass

    # Stale ``*.part`` from interrupted downloads (older than one hour).
    for entry in list(entries):
        if entry[3].endswith('.part') and now - entry[0] > 3600:
            _drop(entry)
            entries.remove(entry)

    cutoff = now - max(0, int(keep_days)) * 86400 if int(keep_days) > 0 else 0
    if cutoff:
        for entry in list(entries):
            if entry[3].endswith(_MEDIA_EXTS) and entry[0] < cutoff:
                _drop(entry)
                entries.remove(entry)

    limit = max(0, int(max_total_mb)) * 1024 * 1024
    if limit:
        media = [e for e in entries if e[3].endswith(_MEDIA_EXTS)]
        total = sum(e[1] for e in media)
        for entry in sorted(media):
            if total <= limit:
                break
            _drop(entry)
            total -= entry[1]
    return removed, freed


def _credential_equal(left: str, right: str) -> bool:
    try:
        return hmac.compare_digest(left.encode('utf-8'), right.encode('utf-8'))
    except UnicodeError:
        return False


class _PhotoHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, handler, photo: 'PhotoServer'):
        super().__init__(addr, handler)
        self.photo = photo



# ----------------------------------------------------------------------
# 网页：/chat（聊天记录）与 /pic（QQ 图片）
# ----------------------------------------------------------------------
_CHAT_CSS = """
:root{--page:#e2d8c8;--paper:#f1ece2;--paper-2:#eae3d5;--paper-hover:#e0d7c4;--row-line:#ddd4c3;--text:#2b241c;--muted:#655b4f;--link:#2d5d93;--border:#9d917e;--border-light:#c7bca8;--soft:#ece5d8;--soft-2:#ddd3c1;--mono:Consolas,"Cascadia Mono","Courier New",monospace}
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{min-height:100vh;background:var(--page);color:var(--text);font-family:"Segoe UI","Microsoft YaHei","Noto Sans SC",system-ui,-apple-system,sans-serif;font-size:14.5px;line-height:1.75}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
main{max-width:1000px;margin:0 auto;padding:0 20px 40px}
header{position:sticky;top:0;z-index:9;padding:16px 20px 12px;margin:0 -20px 14px;background:var(--page);border-bottom:1px solid var(--border-light)}
h1{margin:0;font-size:24px;font-weight:400;font-family:"Noto Serif SC","Songti SC",Georgia,"Times New Roman",serif}
.sub{margin-top:6px;font-size:12.5px;color:var(--muted)}
.tools{display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap}
.tools a{color:var(--link);background:var(--soft);text-decoration:none;font-size:12.5px;border:1px solid var(--border-light);padding:3px 10px;border-radius:2px}
.tools a:hover{background:var(--soft-2);border-color:var(--link)}
.tools .live{margin-left:auto;font-size:12px;color:#0f6e5a}
#list{display:flex;flex-direction:column;border:1px solid var(--border-light);border-radius:2px;background:var(--paper);padding:4px 0}
.msg{display:flex;gap:9px;align-items:baseline;padding:4px 12px;line-height:1.65;font-size:14px;word-break:break-word;border-bottom:1px solid var(--row-line)}
.msg:last-child{border-bottom:0}
.msg:nth-child(even){background:var(--paper-2)}
.msg:hover{background:var(--paper-hover)}
.time{font-family:var(--mono);font-size:11.5px;color:var(--muted);flex:0 0 auto}
.who{color:var(--link);font-weight:600;flex:0 0 auto;max-width:38%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.who::after{content:":";color:var(--muted);font-weight:400}
.kind-server .who{color:#0f6e5a}
.text{white-space:pre-wrap;color:var(--text);min-width:0;overflow-wrap:anywhere}
.foot{margin-top:18px;text-align:center;color:var(--muted);font-size:12.5px}
.scroll-btn{position:fixed;right:18px;bottom:18px;display:none;background:var(--link);color:#f6f2ea;border:0;border-radius:2px;padding:8px 14px;font-weight:600;cursor:pointer}
"""
_CHAT_JS = """
(function(){
  var last=0, nearBottom=true, loading=false;
  var list=document.getElementById('list');
  var btn=document.getElementById('toBottom');
  function fmt(t){
    var d=new Date(t*1000);
    function p(n){return (n<10?'0':'')+n}
    return d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes())+':'+p(d.getSeconds());
  }
  function mcEsc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
  function mcFit(c){
    var t=String(c||'');
    if(!/^#[0-9a-f]{6}$/i.test(t)) return t;
    var r=parseInt(t.slice(1,3),16),g=parseInt(t.slice(3,5),16),b=parseInt(t.slice(5,7),16);
    var l=0.299*r+0.587*g+0.114*b;
    if(l<=165) return t;
    var k=100/l;
    function h(x){var v=Math.round(x*k);return (v<16?'0':'')+v.toString(16);}
    return '#'+h(r)+h(g)+h(b);
  }
  function mcHtml(text){
    var colors={'0':'#000000','1':'#0000aa','2':'#00aa00','3':'#00aaaa','4':'#aa0000','5':'#aa00aa','6':'#ffaa00','7':'#aaaaaa','8':'#555555','9':'#5555ff','a':'#55ff55','b':'#55ffff','c':'#ff5555','d':'#ff55ff','e':'#ffff55','f':'#ffffff'};
    var color='',bold=false,italic=false,under=false,strike=false,out='',buf='';
    function style(){
      var s=[];
      if(color)s.push('color:'+mcFit(color));
      if(bold)s.push('font-weight:700');
      if(italic)s.push('font-style:italic');
      if(under)s.push('text-decoration:underline');
      if(strike)s.push('text-decoration:line-through');
      return s.join(';');
    }
    function flush(){
      if(!buf)return;
      var st=style();
      out+=st?'<span style="'+st+'">'+mcEsc(buf)+'</span>':mcEsc(buf);
      buf='';
    }
    var re=/[&\u00a7]#[0-9a-f]{6}|[&\u00a7]x(?:[&\u00a7]?[0-9a-f]){6}|[&\u00a7][0-9a-fk-or]/gi,m,last=0;
    while((m=re.exec(text))){
      buf+=text.slice(last,m.index);
      flush();
      var token=m[0], c=token.charAt(1).toLowerCase();
      if(token.charAt(1)==='#'){
        color='#'+token.slice(2).toLowerCase();bold=italic=under=strike=false;
      } else if(c==='x'){
        var hx=token.slice(2).replace(/[^0-9a-f]/gi,'');
        if(hx.length>=6){color='#'+hx.slice(0,6).toLowerCase();bold=italic=under=strike=false;}
      } else if(colors[c]){color=colors[c];bold=italic=under=strike=false;}
      else if(c==='l')bold=true;
      else if(c==='o')italic=true;
      else if(c==='n')under=true;
      else if(c==='m')strike=true;
      else if(c==='r'){color='';bold=italic=under=strike=false;}
      last=re.lastIndex;
    }
    buf+=text.slice(last);
    flush();
    return out;
  }
  function add(m){
    var el=document.createElement('div');
    el.className='msg kind-'+(m.kind||'player');
    var who=m.kind==='server'?'Server':(m.player||'未知');
    el.innerHTML='<span class="time"></span><span class="who"></span><span class="text"></span>';
    el.querySelector('.time').textContent=fmt(m.t);
    el.querySelector('.who').textContent=who;
    el.querySelector('.text').innerHTML=mcHtml(m.text);
    list.appendChild(el);
  }
  function isNearBottom(){return window.innerHeight+window.scrollY>=document.body.scrollHeight-90;}
  window.addEventListener('scroll',function(){nearBottom=isNearBottom();btn.style.display=nearBottom?'none':'block';});
  btn.addEventListener('click',function(){window.scrollTo({top:document.body.scrollHeight,behavior:'smooth'});nearBottom=true;});
  function poll(){
    if(loading) return;
    loading=true;
    fetch('/chat/data?since='+last+'&limit=300',{cache:'no-store'})
      .then(function(r){return r.json()})
      .then(function(d){
        if(d&&d.ok&&d.messages&&d.messages.length){
          var stick=isNearBottom();
          d.messages.forEach(function(m){add(m);last=m.id;});
          if(stick) window.scrollTo(0,document.body.scrollHeight);
        }
        if(d&&d.last_id) last=Math.max(last,d.last_id);
      }).catch(function(){}).then(function(){loading=false;setTimeout(poll,2000);});
  }
  poll();
})();
"""

def build_chat_html(title: str) -> bytes:
    title = str(title or '服务器聊天记录')
    import html as _html
    title_html = _html.escape(title)
    page = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title_html}</title><style>{_CHAT_CSS}</style></head>
<body><main>
<header><h1>{title_html}</h1>
<div class="sub">服务器消息与玩家消息合并显示 · 自动实时更新</div>
<div class="tools"><a href="/pic">QQ 图片</a><a href="/chat">刷新</a><a href="/chat/download" download>下载 HTML</a><span class="live">● 实时</span></div>
</header>
<div id="list"></div>
<div class="foot">AI Helper In Minecraft · /chat</div>
</main>
<button class="scroll-btn" id="toBottom">回到最新 ↓</button>
<script>{_CHAT_JS}</script>
</body></html>"""
    return page.encode('utf-8')


_PIC_CSS = """
:root{--page:#fff;--text:#202122;--muted:#54595d;--link:#3366cc;--border:#a2a9b1;--border-light:#c8ccd1;--soft:#f8f9fa;--mono:Consolas,"Cascadia Mono","Courier New",monospace}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--page);color:var(--text);font-family:"Segoe UI","Microsoft YaHei","Noto Sans SC",system-ui,-apple-system,sans-serif;font-size:14.5px;line-height:1.75}
a{color:var(--link);text-decoration:none}
a:hover{text-decoration:underline}
.topbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;max-width:1000px;margin:0 auto;padding:14px 20px 10px;border-bottom:1px solid var(--border-light)}
.topbar h1{margin:0;font-size:21px;font-weight:600;font-family:"Noto Serif SC","Songti SC",Georgia,"Times New Roman",serif}
.topnav{display:flex;gap:16px;flex-wrap:wrap;margin-left:auto;font-size:13.5px}
.topnav a{padding:2px 0}
.topnav a.on{color:var(--text);font-weight:600;border-bottom:2px solid var(--border)}
main{max-width:1000px;margin:0 auto;padding:16px 20px 64px;min-width:0}
header.page{padding:6px 0 12px;margin:0 0 12px;border-bottom:1px solid var(--border)}
header.page h1{margin:0 0 6px;font-size:25px;font-weight:400;line-height:1.35;font-family:"Noto Serif SC","Songti SC",Georgia,"Times New Roman",serif}
.sub{margin:0;font-size:13px;color:var(--muted)}
.tools{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.tools a{font-size:12.5px;color:var(--link);background:var(--soft);border:1px solid var(--border-light);padding:3px 10px;border-radius:2px}
.tools a:hover{background:#eaf3ff;border-color:var(--link);text-decoration:none}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px}
.card{background:#fff;border:1px solid var(--border-light);border-radius:2px;overflow:hidden}
.card:hover{border-color:var(--link)}
.card a{display:block;aspect-ratio:1/1;background:var(--soft)}
.card img{width:100%;height:100%;object-fit:cover;display:block}
.card .cap{padding:5px 8px;font-size:12px;color:var(--muted);display:flex;justify-content:space-between;gap:6px;border-top:1px solid #eef0f2}
.card .cap span:last-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.empty{color:var(--muted);padding:40px;text-align:center;border:1px dashed var(--border-light);border-radius:2px}
footer.foot{display:flex;flex-wrap:wrap;gap:6px 18px;justify-content:space-between;margin-top:26px;padding-top:12px;border-top:1px solid var(--border-light);font-size:12.5px;color:var(--muted)}
@media (max-width:640px){.topbar{padding:12px 14px 8px}.topnav{margin-left:0}main{padding:12px 14px 54px}header.page h1{font-size:21px}}
"""


# ----------------------------------------------------------------------
# 网页：/chat（按日期列表）与 /chat/<date>（参考页面格式）
# ----------------------------------------------------------------------
_CHAT_TEMPLATE = None


def _chat_template() -> str:
    global _CHAT_TEMPLATE
    if _CHAT_TEMPLATE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'chat_template.html')
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                _CHAT_TEMPLATE = fh.read()
        except OSError:
            _CHAT_TEMPLATE = ('<!DOCTYPE html><html><head><meta charset="utf-8">'
                              '<title>__TITLE__</title></head><body>'
                              '<h1>__TITLE__</h1><p>__SUBTITLE__</p><div class="stats">__STATS__</div>'
                              '<section class="chat">__MESSAGES__</section></body></html>')
    return _CHAT_TEMPLATE


def _chat_esc(value) -> str:
    import html as _html
    return _html.escape(str(value if value is not None else ''), quote=True)


# ----------------------------------------------------------------------
# 网页：/wiki（给玩家与服主看的使用百科，静态单页，改了文件自动生效）
# ----------------------------------------------------------------------
_WIKI_CACHE = {'mtime': None, 'body': b''}
_WIKI_FALLBACK = ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                  '<title>使用百科</title></head><body>'
                  '<h1>使用百科</h1><p>wiki.html 缺失，请确认 aafm_py/wiki.html 存在。</p>'
                  '</body></html>')


def wiki_page_bytes() -> bytes:
    """读取 aafm_py/wiki.html（按 mtime 缓存），供热加载与测试。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wiki.html')
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return _WIKI_FALLBACK.encode('utf-8')
    if _WIKI_CACHE['mtime'] != mtime:
        try:
            with open(path, 'rb') as fh:
                _WIKI_CACHE['body'] = fh.read()
            _WIKI_CACHE['mtime'] = mtime
        except OSError:
            return _WIKI_FALLBACK.encode('utf-8')
    return _WIKI_CACHE['body']


# ----------------------------------------------------------------------
# 网页：首页 /（入口页：使用百科 / 服务器聊天记录 / QQ 群图片）
# ----------------------------------------------------------------------
_HOME_CACHE = {'mtime': None, 'body': b''}
_HOME_FALLBACK = ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                  '<title>AI Helper In Minecraft</title></head><body>'
                  '<h1>AI Helper In Minecraft</h1>'
                  '<p>home.html 缺失，请确认 aafm_py/home.html 存在。</p>'
                  '<ul><li><a href="/wiki">使用百科</a></li>'
                  '<li><a href="/chat">服务器聊天记录</a></li>'
                  '<li><a href="/pic">QQ 群图片</a></li></ul>'
                  '</body></html>')


def home_page_bytes() -> bytes:
    """读取 aafm_py/home.html（按 mtime 缓存），供热加载与测试。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'home.html')
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return _HOME_FALLBACK.encode('utf-8')
    if _HOME_CACHE['mtime'] != mtime:
        try:
            with open(path, 'rb') as fh:
                _HOME_CACHE['body'] = fh.read()
            _HOME_CACHE['mtime'] = mtime
        except OSError:
            return _HOME_FALLBACK.encode('utf-8')
    return _HOME_CACHE['body']


_MC_COLORS = {
    '0': '#000000', '1': '#0000aa', '2': '#00aa00', '3': '#00aaaa',
    '4': '#aa0000', '5': '#aa00aa', '6': '#ffaa00', '7': '#aaaaaa',
    '8': '#555555', '9': '#5555ff', 'a': '#55ff55', 'b': '#55ffff',
    'c': '#ff5555', 'd': '#ff55ff', 'e': '#ffff55', 'f': '#ffffff',
}


def _mc_color_name(code: str) -> str:
    """颜色码（&#rrggbb / &x&r... / &a）→ CSS 颜色，格式码返回空串。"""
    token = str(code or '')
    if len(token) < 2:
        return ''
    if token[1] == '#':
        return '#' + token[2:8].lower()
    if token[1].lower() == 'x':
        digits = re.findall(r'[0-9a-fA-F]', token[2:])
        if len(digits) >= 6:
            return '#' + ''.join(digits[:6]).lower()
        return ''
    return _MC_COLORS.get(token[1].lower(), '')


def _mc_fit_color(color: str) -> str:
    """把过亮的 MC 颜色压暗，保证在浅灰褐纸色上看得清。

    服务器公告常用 &f（白）、&e（黄）、&a（亮绿）等颜色，直接画在白/浅色底上
    会"看不见"；这里按亮度统一压到可读范围，深色保持不变（与 Mod 的 Chat Heads
    一样只是把皮肤/文字按浅底重新适配，不改变颜色含义）。
    """
    c = str(color or '').lower()
    if len(c) != 7 or not c.startswith('#'):
        return c
    try:
        r = int(c[1:3], 16)
        g = int(c[3:5], 16)
        b = int(c[5:7], 16)
    except ValueError:
        return c
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    if luma <= 165:
        return c
    k = 100.0 / luma
    return '#%02x%02x%02x' % (int(round(r * k)), int(round(g * k)), int(round(b * k)))


def _mc_html(value) -> str:
    """把 Minecraft &/§ 颜色代码（含 &#rrggbb / &x&r...）还原成 HTML。"""
    import html as _html
    text = str(value if value is not None else '')
    out = []
    color = ''
    bold = italic = under = strike = False

    def emit(chunk):
        if not chunk:
            return
        styles = []
        if color:
            styles.append('color:' + _mc_fit_color(color))
        if bold:
            styles.append('font-weight:700')
        if italic:
            styles.append('font-style:italic')
        if under:
            styles.append('text-decoration:underline')
        if strike:
            styles.append('text-decoration:line-through')
        escaped = _html.escape(chunk)
        # 聊天记录里的 URL 自动转成可点击超链接（新窗口打开，样式继承当前颜色）
        parts = re.split(r'(https?://[^\s<>]+)', escaped)
        if len(parts) > 1:
            rendered = []
            for part in parts:
                if re.match(r'^https?://', part):
                    core = part.rstrip('.,;:!?)]}，。；：！？）】"')
                    tail = part[len(core):]
                    rendered.append(
                        '<a class="chat-link" href="%s" target="_blank" '
                        'rel="noopener noreferrer" style="color:inherit;text-decoration:underline">%s</a>%s'
                        % (core, core, tail))
                else:
                    rendered.append(part)
            html_text = ''.join(rendered)
        else:
            html_text = escaped
        if styles:
            out.append('<span style="%s">%s</span>' % (';'.join(styles), html_text))
        else:
            out.append(html_text)

    pos = 0
    for m in _COLOR_RE.finditer(text):
        if m.start() > pos:
            emit(text[pos:m.start()])
        token = m.group(0)
        code = token[1].lower()
        is_color = token[1] == '#' or code == 'x' or code in _MC_COLORS
        if is_color:
            color = _mc_color_name(token)
            bold = italic = under = strike = False
        elif code == 'l':
            bold = True
        elif code == 'o':
            italic = True
        elif code == 'n':
            under = True
        elif code == 'm':
            strike = True
        elif code == 'r':
            color = ''
            bold = italic = under = strike = False
        pos = m.end()
    if pos < len(text):
        emit(text[pos:])
    return ''.join(out)


_CHAT_AVATARS = {'enabled': False, 'template': '', 'skin_api': ''}


def configure_chat_avatars(enabled: bool = False, template: str = '',
                           skin_api: str = '') -> None:
    """聊天记录头像配置（扩展功能 → 聊天记录玩家头像）。

    ``template`` 为空 = 内置绘制（Chat Heads 方式：从玩家皮肤裁脸 + 叠外层，
    走 ``/chat/avatar/<玩家名>.png``）；填了地址模板（含 ``{player}``）才用外部图。
    ``skin_api`` 为空 = 默认皮肤站（LittleSkin）。
    """
    _CHAT_AVATARS['enabled'] = bool(enabled)
    _CHAT_AVATARS['template'] = str(template or '').strip()
    _CHAT_AVATARS['skin_api'] = str(skin_api or '').strip()
    try:
        chat_heads.configure(_CHAT_AVATARS['skin_api'])
    except Exception:  # noqa: BLE001
        pass


def chat_avatar_url(name: str) -> str:
    """按当前配置生成玩家头像 URL；未启用或名字不合法时返回空串。"""
    if not _CHAT_AVATARS.get('enabled'):
        return ''
    n = str(name or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_]{1,16}', n):
        return ''
    tmpl = str(_CHAT_AVATARS.get('template') or '').strip()
    if tmpl:
        try:
            return tmpl.replace('{player}', urllib.parse.quote(n)).replace('{size}', '24')
        except Exception:  # noqa: BLE001
            return ''
    # ?v=2：给头像 URL 带个版本号，避免浏览器/反代把旧渲染结果缓存住
    return '/chat/avatar/' + urllib.parse.quote(n) + '.png?v=2'


def _chat_msg_html(m) -> str:
    tag = str(m.get('tag') or '')
    kind = str(m.get('kind') or 'player')
    name = 'Server' if kind == 'server' else str(m.get('player') or '')
    try:
        from datetime import datetime
        when = datetime.fromtimestamp(float(m.get('t') or 0)).strftime('%H:%M:%S')
    except (TypeError, ValueError, OSError):
        when = '00:00:00'
    hue = 0
    for ch in (tag or name):
        hue = (hue * 31 + ord(ch)) & 0xFFFFFFFF
    parts = ['<div class="msg kind-%s" style="--h:%d">' % (_chat_esc(kind), hue % 360)]
    avatar = chat_avatar_url(name if kind != 'server' else '')
    if avatar:
        parts.append('<img class="avatar" src="%s" alt="" loading="lazy" '
                     'referrerpolicy="no-referrer" '
                     'onerror="this.style.visibility=\'hidden\'">'
                     % _chat_esc(avatar))
    parts.append('<span class="time">%s</span>' % _chat_esc(when))
    if tag:
        parts.append('<span class="tag">%s</span>' % _chat_esc(tag))
    parts.append('<span class="name">%s</span>' % _chat_esc(name))
    parts.append('<span class="text">%s</span>' % _mc_html(m.get('text') or ''))
    parts.append('</div>')
    return ''.join(parts)


def _chat_upload_button() -> str:
    return ('<button type="button" class="upload-btn" data-chat-upload>上传日志</button>')


def _chat_upload_dialog(date: str = '', max_kb: int = 2048) -> str:
    """上传弹窗 + 提交脚本；date 为空表示按日志里的日期。"""
    date_json = json.dumps(str(date or ''))
    size_txt = ('%d MB' % (max_kb // 1024)) if max_kb >= 1024 and max_kb % 1024 == 0 \
        else ('%.1f MB' % (max_kb / 1024.0))
    return ("""
<div class="up-mask" id="chatUpMask" hidden>
  <div class="up-box" role="dialog" aria-modal="true" aria-label="上传我的聊天日志">
    <h3>上传我的聊天日志</h3>
    <p class="up-tip">单个文件最大 <b>__UP_MAX__</b>，支持 .txt / .log（UTF-8 或 GBK）。
      只认带 <code>[时:分:秒]</code> 或 <code>[年-月-日 时:分:秒]</code> 的行，认不出的行会忽略；
      玩家发言全部导入，服务器公告按命中词识别；跨零点的消息自动归到第二天；重复消息不会重复导入。</p>
    <input type="file" id="chatUpFile" accept=".txt,.log,.jsonl,text/plain">
    <div class="up-row"><button type="button" class="upload-btn" id="chatUpSend">开始上传</button>
      <button type="button" class="up-cancel" id="chatUpCancel">取消</button></div>
    <p class="up-msg" id="chatUpMsg"></p>
  </div>
</div>
<style>
.up-mask{position:fixed;inset:0;z-index:50;background:rgba(43,36,28,.38);display:flex;
  align-items:center;justify-content:center;padding:20px}
.up-mask[hidden]{display:none}
.up-box{width:100%;max-width:520px;background:var(--paper);border:1px solid var(--border);
  border-radius:2px;padding:18px 20px;box-shadow:0 12px 32px rgba(43,36,28,.24);color:var(--text)}
.up-box h3{margin:0 0 8px;font-size:17px;font-weight:600}
.up-tip{margin:0 0 14px;font-size:12.5px;line-height:1.7;color:var(--muted)}
.up-tip code{background:var(--paper-2);border:1px solid var(--border-light);
  padding:0 4px;border-radius:2px;font-family:var(--mono);font-size:12px}
.up-box input[type=file]{width:100%;font-size:12.5px;color:var(--text);
  background:var(--paper-2);border:1px solid var(--border-light);border-radius:2px;padding:7px 9px}
.up-check{display:flex;gap:7px;align-items:flex-start;margin-top:11px;font-size:12.5px;
  color:var(--muted);line-height:1.5;cursor:pointer}
.up-check input{margin-top:3px;accent-color:#2d5d93}
.up-row{display:flex;gap:10px;margin-top:14px}
.up-cancel{background:var(--soft);border:1px solid var(--border-light);color:var(--text);
  border-radius:2px;padding:5px 14px;font-size:13px;cursor:pointer;font-family:inherit}
.up-cancel:hover{border-color:var(--border)}
.up-msg{margin:12px 0 0;font-size:12.5px;color:var(--muted);min-height:18px}
.up-msg.bad{color:#a01e1e}
.up-msg.good{color:#0f6e5a}
.upload-btn{background:var(--soft);border:1px solid var(--border-light);
  color:var(--link);border-radius:2px;padding:3px 10px;font-size:12px;cursor:pointer;
  font-family:inherit;line-height:1.5;text-decoration:none;display:inline-block}
.upload-btn:hover{background:var(--soft-2);border-color:var(--link);text-decoration:none}
#chatUpSend{font-size:13px;padding:6px 16px}
</style>
<script>(function(){
  var mask=document.getElementById('chatUpMask'),file=document.getElementById('chatUpFile'),
      send=document.getElementById('chatUpSend'),msg=document.getElementById('chatUpMsg');
  if(!mask) return;
  function show(t,cls){msg.textContent=t||'';msg.className='up-msg'+(cls?(' '+cls):'');}
  document.querySelectorAll('[data-chat-upload]').forEach(function(b){
    b.addEventListener('click',function(){mask.hidden=false;show('');});
  });
  document.getElementById('chatUpCancel').addEventListener('click',function(){mask.hidden=true;});
  mask.addEventListener('click',function(e){if(e.target===mask)mask.hidden=true;});
  send.addEventListener('click',function(){
    if(!file.files||!file.files[0]){show('先选一个日志文件','bad');return;}
    var fd=new FormData();fd.append('log',file.files[0]);fd.append('date',__UP_DATE__);
    send.disabled=true;show('上传中…');
    fetch('/chat/upload',{method:'POST',body:fd})
      .then(function(r){return r.json().catch(function(){return {ok:false,msg:'服务器返回异常'};});})
      .then(function(d){
        send.disabled=false;
        if(!d||!d.ok){show((d&&d.msg)||'上传失败','bad');return;}
        if(d.pending){show(d.msg||'已提交审核','good');return;}
        if(!d.added){show('没有解析到新消息（可能已经导入过了）','bad');return;}
        var extra='';
        if(d.skipped){extra+='，跳过重复 '+d.skipped+' 条';}
        if(d.days&&d.days.length>1){extra+='（跨天已分到各自日期）';}
        show('已导入 '+d.added+' 条'+extra,'good');
        setTimeout(function(){location.reload();},1200);
      })
      .catch(function(){send.disabled=false;show('网络错误，上传失败','bad');});
  });
})();</script>
""").replace('__UP_DATE__', date_json).replace('__UP_MAX__', size_txt)


def _render_chat_template(title, subtitle, stats, messages) -> bytes:
    page = _chat_template()
    page = page.replace('__TITLE__', _chat_esc(title))
    page = page.replace('__SUBTITLE__', subtitle)
    page = page.replace('__STATS__', stats)
    page = page.replace('__MESSAGES__', ''.join(messages))
    return page.encode('utf-8')


def build_chat_index_html(days, title='服务器聊天记录', upload: bool = False,
                          upload_max_kb: int = 2048) -> bytes:
    rows = []
    total = 0
    for day in days or []:
        date = str(day.get('date') or '')
        count = int(day.get('count') or 0)
        total += count
        rows.append('<a class="day" href="/chat/%s">'
                    '<span class="d">%s</span>'
                    '<span class="n">%d 条消息</span>'
                    '<span class="arrow">&rsaquo;</span></a>'
                    % (_chat_esc(date), _chat_esc(date), count))
    upload_btn = _chat_upload_button() if upload else ''
    if rows:
        body = ('<div class="download-all"><a href="/chat/download" download>下载全部 HTML</a>'
                + upload_btn + '</div>'
                '<div class="days">' + ''.join(rows) + '</div>'
                '<style>.download-all{margin:8px 0 12px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}'
                '.download-all a{color:var(--link);text-decoration:none;background:var(--soft);'
                'font-size:12.5px;border:1px solid var(--border-light);padding:3px 10px;border-radius:2px}'
                '.download-all a:hover{background:var(--soft-2);border-color:var(--link)}</style>'
                '<style>.days{display:flex;flex-direction:column;border:1px solid var(--border-light);'
                'border-radius:2px;margin-top:8px;background:var(--paper)}'
                '.day{display:flex;align-items:center;gap:14px;text-decoration:none;'
                'color:var(--text);padding:9px 14px;border-bottom:1px solid var(--row-line)}'
                '.day:last-child{border-bottom:0}'
                '.day:hover{background:var(--paper-hover);text-decoration:none}'
                '.day .d{font-size:15px;font-weight:600;color:var(--link);font-family:var(--mono)}'
                '.day .n{margin-left:auto;color:var(--muted);font-size:13px}'
                '.day .arrow{color:var(--muted);font-size:18px}'
                '.empty{color:var(--muted);text-align:center;padding:40px 12px;'
                'border:1px dashed var(--border-light);border-radius:2px}</style>')
    else:
        body = ('<div class="empty">还没有聊天记录</div>' + upload_btn
                + '<style>.empty{margin-bottom:12px}</style>')
    stats = ('<span class="stat"><b>%d</b> 天</span>'
             '<span class="stat"><b>%d</b> 条消息</span>' % (len(rows), total))
    parts = [body]
    if upload:
        parts.append(_chat_upload_dialog('', upload_max_kb))
    return _render_chat_template(title, '服务器消息与玩家消息归档 · 点击日期查看当天完整记录',
                                 stats, parts)


def build_chat_day_html(date, messages, title='服务器聊天记录', upload: bool = False,
                        upload_max_kb: int = 2048) -> bytes:
    msgs = list(messages or [])
    players = []
    for m in msgs:
        name = str(m.get('player') or '')
        if name and name not in players:
            players.append(name)
    try:
        from datetime import datetime
        t0 = datetime.fromtimestamp(float(msgs[0].get('t') or 0)).strftime('%H:%M:%S')
        t1 = datetime.fromtimestamp(float(msgs[-1].get('t') or 0)).strftime('%H:%M:%S')
        span = '<span class="stat">时间跨度 <b>%s - %s</b></span>' % (t0, t1)
    except (TypeError, ValueError, OSError, IndexError):
        span = ''
    stats = ('<span class="stat"><b>%d</b> 条消息</span>'
             '<span class="stat"><b>%d</b> 位玩家</span>%s'
             % (len(msgs), len(players), span))
    subtitle = '服务器消息与玩家消息合并显示 · ' + _chat_esc(date)
    bar = ('<div class="download-bar">'
           '<a href="/chat/download?date=%s" download>下载当天 HTML</a>'
           '%s'
           '<a href="/chat">返回日期列表</a></div>'
           '<style>.download-bar{display:flex;gap:8px;margin:2px 10px 8px;align-items:center;flex-wrap:wrap}'
           '.download-bar a{color:var(--link);text-decoration:none;font-size:12.5px;'
           'border:1px solid var(--border-light);background:var(--soft);padding:3px 10px;border-radius:2px}'
           '.download-bar a:hover{background:var(--soft-2);border-color:var(--link);text-decoration:none}'
           '.download-bar .upload-btn{color:var(--link);background:var(--soft)}</style>'
           % (_chat_esc(date), _chat_upload_button() if upload else ''))
    if msgs:
        body = [bar] + [_chat_msg_html(m) for m in msgs]
    else:
        body = [bar, '<div class="empty">当天没有消息</div>']
    if upload:
        body.append(_chat_upload_dialog(str(date), upload_max_kb))
    if msgs:
        import json as _json
        last_id = int(msgs[-1].get('id') or 0)
        extra = ('<script>window.__CHAT_DATE__=%s;window.__CHAT_LAST__=%d;window.__CHAT_AVATAR__=%s;</script>'
                 '<script>(function(){var last=%d,near=true,busy=false;'
                 'var list=document.querySelector("section.chat");'
                 'window.addEventListener("scroll",function(){'
                 'near=(window.innerHeight+window.scrollY)>=document.body.scrollHeight-90;});'
                 'function p(n){return (n<10?"0":"")+n}'
                 'function fmt(t){var d=new Date(t*1000);return p(d.getHours())+":"+p(d.getMinutes())+":"+p(d.getSeconds());}'
                 'function mcEsc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}'
                 'function mcHtml(text){var colors={"0":"#000000","1":"#0000aa","2":"#00aa00","3":"#00aaaa","4":"#aa0000","5":"#aa00aa","6":"#ffaa00","7":"#aaaaaa","8":"#555555","9":"#5555ff","a":"#55ff55","b":"#55ffff","c":"#ff5555","d":"#ff55ff","e":"#ffff55","f":"#ffffff"};'
                 'var color="",bold=false,italic=false,under=false,strike=false,out="",buf="";'
                 'function fit(c){var t=String(c||"");if(!/^#[0-9a-f]{6}$/i.test(t))return t;var r=parseInt(t.slice(1,3),16),g=parseInt(t.slice(3,5),16),b=parseInt(t.slice(5,7),16);var l=0.299*r+0.587*g+0.114*b;if(l<=165)return t;var k=100/l;function h(x){var v=Math.round(x*k);return (v<16?"0":"")+v.toString(16);}return "#"+h(r)+h(g)+h(b);}'
                 'function style(){var s=[];if(color)s.push("color:"+fit(color));if(bold)s.push("font-weight:700");if(italic)s.push("font-style:italic");if(under)s.push("text-decoration:underline");if(strike)s.push("text-decoration:line-through");return s.join(";");}'
                 'function flush(){if(!buf)return;var st=style();var q=String.fromCharCode(34);out+=st?("<span style="+q+st+q+">"+mcEsc(buf)+"</span>"):mcEsc(buf);buf="";}'
                 'var re=/[&\\u00a7]#[0-9a-f]{6}|[&\\u00a7]x(?:[&\\u00a7]?[0-9a-f]){6}|[&\\u00a7][0-9a-fk-or]/gi,m,last=0;while((m=re.exec(text))){buf+=text.slice(last,m.index);flush();var token=m[0],c=token.charAt(1).toLowerCase();if(token.charAt(1)==="#"){color="#"+token.slice(2).toLowerCase();bold=italic=under=strike=false;}else if(c==="x"){var hx=token.slice(2).replace(/[^0-9a-f]/gi,"");if(hx.length>=6){color="#"+hx.slice(0,6).toLowerCase();bold=italic=under=strike=false;}}else if(colors[c]){color=colors[c];bold=italic=under=strike=false;}else if(c==="l")bold=true;else if(c==="o")italic=true;else if(c==="n")under=true;else if(c==="m")strike=true;else if(c==="r"){color="";bold=italic=under=strike=false;}last=re.lastIndex;}buf+=text.slice(last);flush();return out;}'
                 'function linkifyChat(root){try{var w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,null,false),arr=[];while(w.nextNode())arr.push(w.currentNode);arr.forEach(function(n){var t=n.nodeValue||"";if(!/https?:\\/\\//i.test(t))return;var re=/https?:\\/\\/[^\\s<>]+/g,m,last=0,hit=false,frag=document.createDocumentFragment();while((m=re.exec(t))){hit=true;if(m.index>last)frag.appendChild(document.createTextNode(t.slice(last,m.index)));var u=m[0],tail="";var mm=u.match(/[.,;:!?)\\]]+$/);if(mm){tail=mm[0];u=u.slice(0,-tail.length);}var a=document.createElement("a");a.href=u;a.textContent=u;a.target="_blank";a.rel="noopener noreferrer";a.style.color="inherit";a.style.textDecoration="underline";frag.appendChild(a);if(tail)frag.appendChild(document.createTextNode(tail));last=m.index+m[0].length;}if(hit){if(last<t.length)frag.appendChild(document.createTextNode(t.slice(last)));n.parentNode.replaceChild(frag,n);}});}catch(e){}}'
                 'function add(m){var el=document.createElement("div");el.className="msg kind-"+(m.kind||"player");'
                 'var h=0,src=String(m.tag||m.player||"");for(var i=0;i<src.length;i++){h=(h*31+src.charCodeAt(i))>>>0;}'
                 'el.style.setProperty("--h",String(h%%360));'
                 'var av=window.__CHAT_AVATAR__;'
                 'if(av&&av.enabled&&m.kind!=="server"&&/^[A-Za-z0-9_]{1,16}$/.test(String(m.player||""))){'
                 'var im=document.createElement("img");im.className="avatar";im.alt="";im.loading="lazy";'
                 'im.setAttribute("referrerpolicy","no-referrer");'
                 'im.src=(av.template?String(av.template).replace("{player}",encodeURIComponent(m.player)).replace("{size}","24"):("/chat/avatar/"+encodeURIComponent(m.player)+".png?v=2"));'
                 'im.onerror=function(){this.style.visibility="hidden";};el.appendChild(im);}'
                 'var a=document.createElement("span");a.className="time";a.textContent=fmt(m.t);el.appendChild(a);'
                 'if(m.tag){var b=document.createElement("span");b.className="tag";b.textContent=m.tag;el.appendChild(b);}'
                 'var c=document.createElement("span");c.className="name";'
                 'c.textContent=(m.kind==="server"?"Server":(m.player||"未知"));el.appendChild(c);'
                 'var e=document.createElement("span");e.className="text";e.innerHTML=mcHtml(m.text||"");linkifyChat(e);el.appendChild(e);'
                 'list.appendChild(el);}'
                 'function poll(){if(busy)return;busy=true;'
                 'fetch("/chat/data?date="+encodeURIComponent(window.__CHAT_DATE__)+"&since="+last,{cache:"no-store"})'
                 '.then(function(r){return r.json()}).then(function(d){if(d&&d.ok&&d.messages&&d.messages.length){'
                 'var stick=near;d.messages.forEach(function(m){add(m);last=m.id;});'
                 'if(stick)window.scrollTo(0,document.body.scrollHeight);}})'
                 '.catch(function(){}).then(function(){busy=false;setTimeout(poll,3000);});}poll();})();</script>'
                 % (_json.dumps(date), last_id,
                    _json.dumps({'enabled': bool(_CHAT_AVATARS.get('enabled')),
                                 'template': str(_CHAT_AVATARS.get('template') or '')}),
                    last_id))
    else:
        extra = ''
    page = _render_chat_template(title, subtitle, stats, body)
    page = page.decode('utf-8').replace('</body>', extra + '</body>').encode('utf-8')
    return page


def build_chat_download_html(messages, title='服务器聊天记录', label='', stats=None) -> bytes:
    """生成不含脚本、可直接下载/归档的静态 HTML。"""
    msgs = list(messages or [])
    body = [_chat_msg_html(m) for m in msgs] or ['<div class="empty">没有消息</div>']
    stats_html = stats or ('<span class="stat"><b>%d</b> 条消息</span>' % len(msgs))
    subtitle = ('Minecraft 聊天记录归档 · ' + _chat_esc(label)) if label else 'Minecraft 聊天记录归档'
    page = _render_chat_template(title, subtitle, stats_html, body)
    return page


def build_pic_html(items) -> bytes:
    cards = []
    for it in items:
        url = '/pic/' + str(it.get('number')) + (it.get('ext') or '')
        cards.append(
            '<div class="card"><a href="' + url + '" target="_blank" rel="noopener">'
            '<img loading="lazy" src="' + url + '" alt="QQ 图片"></a>'
            '<div class="cap"><span>#' + str(it.get('number')) + '</span><span>'
            + str(it.get('name') or '') + '</span></div></div>')
    body = '\n'.join(cards) if cards else '<div class="empty">还没有 QQ 图片</div>'
    page = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>QQ 群图片 · AI Helper In Minecraft</title><style>{_PIC_CSS}</style></head>
<body>
<div class="topbar">
  <h1>AI Helper In Minecraft</h1>
  <nav class="topnav" aria-label="主导航">
    <a href="/">首页</a>
    <a href="/wiki">使用百科</a>
    <a href="/chat">聊天记录</a>
    <a class="on" href="/pic">QQ 群图片</a>
  </nav>
</div>
<main>
<header class="page"><h1>QQ 群图片</h1>
<div class="sub">QQ 群图片墙 · 按序号访问原图（/pic/序号.扩展名）</div>
<div class="tools"><a href="/pic">刷新</a><a href="/chat">聊天记录</a></div></header>
<div class="grid">{body}</div>
<footer class="foot">
  <span>AI Helper In Minecraft · QQ 群图片 · 由内置 Python HTTP 服务在 <code>/pic</code> 提供</span>
  <span><a href="/">首页</a> · <a href="/wiki">使用百科</a> · <a href="/chat">聊天记录</a></span>
</footer>
</main></body></html>"""
    return page.encode('utf-8')


class _PhotoHandler(BaseHTTPRequestHandler):
    server_version = 'aafm-photo/1.1'
    protocol_version = 'HTTP/1.0'

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @property
    def photo(self) -> 'PhotoServer':
        return self.server.photo  # type: ignore[attr-defined]

    def _path(self) -> str:
        return urllib.parse.urlsplit(self.path).path

    def _query(self) -> Dict[str, List[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

    def _cors(self) -> None:
        origin = self.photo.cors_origin or '*'
        self.send_header('Access-Control-Allow-Origin', origin)
        self.send_header('Access-Control-Allow-Methods', 'GET, HEAD, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers',
                         'Authorization, X-Token, X-Api-Token, Content-Type')
        self.send_header('Access-Control-Max-Age', '86400')

    def _json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _song_authorized(self) -> bool:
        token = str(self.photo.song_token or '')
        if not token:
            return self._authorized()
        supplied = (self.headers.get('X-Token')
                    or self.headers.get('X-Api-Token') or '')
        if not supplied:
            supplied = (self._query().get('token') or [''])[0]
        return _credential_equal(str(supplied), token)

    def _authorized(self) -> bool:
        token = str(self.photo.token or '')
        if not token:
            return True
        supplied = ''
        auth = self.headers.get('Authorization') or ''
        if auth.lower().startswith('bearer '):
            supplied = auth[7:].strip()
        if not supplied:
            supplied = (self.headers.get('X-Token')
                        or self.headers.get('X-Api-Token') or '')
        if not supplied:
            supplied = (self._query().get('token') or [''])[0]
        return _credential_equal(str(supplied), token)

    def _param(self, name: str, default: str = '') -> str:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        values = qs.get(name) or []
        return str(values[0]) if values else default

    def _int_param(self, name: str, default: int, lo: int, hi: int) -> int:
        try:
            value = int((self._query().get(name) or [default])[0])
        except (TypeError, ValueError):
            value = default
        return max(lo, min(hi, value))

    def _serve_file(self, head_only: bool = False) -> None:
        path = self._path()
        if not path.startswith(PHOTO_PREFIX):
            self.send_error(404, 'Not Found')
            return
        name = os.path.basename(urllib.parse.unquote(path[len(PHOTO_PREFIX):]))
        if not name or name in ('.', '..'):
            self.send_error(404, 'Not Found')
            return
        full = os.path.join(PHOTO_DIR, name)
        # Guard against path traversal (basename already strips separators).
        if os.path.dirname(os.path.abspath(full)) != os.path.abspath(PHOTO_DIR) \
                or not os.path.isfile(full):
            self.send_error(404, 'Not Found')
            return
        try:
            size = os.path.getsize(full)
            f = open(full, 'rb')
        except OSError:
            self.send_error(404, 'Not Found')
            return
        ctype = mimetypes.guess_type(full)[0] or 'application/octet-stream'
        rng = parse_range(self.headers.get('Range') or '', size)
        if rng is False:
            f.close()
            self.send_response(416)
            self.send_header('Content-Range', f'bytes */{size}')
            self.send_header('Content-Length', '0')
            self.send_header('Accept-Ranges', 'bytes')
            self._cors()
            self.end_headers()
            return
        if rng:
            start, end = rng
            length = end - start + 1
            try:
                f.seek(start)
            except OSError:
                f.close()
                self.send_error(416, 'Range Not Satisfiable')
                return
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        else:
            length = size
            self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(length))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Cache-Control', 'public, max-age=86400')
        self._cors()
        self.end_headers()
        if head_only:
            f.close()
            return
        try:
            remaining = length
            while remaining > 0:
                chunk = f.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            f.close()

    # ------------------------------------------------------------------
    # HTTP methods
    # ------------------------------------------------------------------
    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header('Content-Length', '0')
        self._cors()
        self.end_headers()

    def do_HEAD(self):  # noqa: N802
        path = self._path()
        if path.startswith(PHOTO_PREFIX):
            self._serve_file(head_only=True)
        elif path in ('/', '/home', '/home/', '/home.html', '/index.html'):
            body = home_page_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self._cors()
            self.end_headers()
        elif path in ('/wiki', '/wiki/', '/wiki.html'):
            body = wiki_page_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self._cors()
            self.end_headers()
        elif path.startswith('/chat/avatar/') and path.endswith('.png'):
            body = self._chat_avatar_body(path[len('/chat/avatar/'):-4])
            self.send_response(200 if body else 404)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self._cors()
            self.end_headers()
        else:
            self.send_error(404, 'Not Found')

    def do_POST(self):  # noqa: N802
        path = self._path()
        if path == '/chat/upload':
            self._handle_chat_upload()
            return
        if path == '/chat/studio/login':
            self._studio_login()
            return
        if path == '/chat/studio/logout':
            self._studio_logout()
            return
        if path in ('/chat/studio/approve', '/chat/studio/reject'):
            self._studio_action(path.rsplit('/', 1)[-1])
            return
        self.send_error(404, 'Not Found')

    def do_GET(self):  # noqa: N802
        path = self._path()
        if path.startswith(PHOTO_PREFIX):
            self._serve_file()
            return

        if path in ('/', '/home', '/home/', '/home.html', '/index.html'):
            self._send_bytes(home_page_bytes(), 'text/html; charset=utf-8')
            return
        if path in ('/chat', '/chat/'):
            self._serve_chat_page()
            return
        if path in ('/chat/studio', '/chat/studio/'):
            self._studio_get()
            return
        if path in ('/wiki', '/wiki/', '/wiki.html'):
            self._send_bytes(wiki_page_bytes(), 'text/html; charset=utf-8')
            return
        if path == '/chat/download':
            self._serve_chat_download('')
            return
        if path.startswith('/chat/download/'):
            self._serve_chat_download(path[len('/chat/download/'):])
            return
        if path == '/chat/data':
            self._serve_chat_data()
            return
        if path.startswith('/chat/avatar/') and path.endswith('.png'):
            self._serve_chat_avatar(path[len('/chat/avatar/'):-4])
            return
        if path.startswith('/chat/') and path.count('/') == 2:
            self._serve_chat_day(path[len('/chat/'):])
            return
        if path in ('/pic', '/pic/'):
            self._serve_pic_page()
            return
        if path.startswith('/pic/'):
            self._serve_pic_file(path[len('/pic/'):])
            return

        if path == '/health':
            self._json(200, {'ok': True, **self.photo.stats()})
            return

        if path not in ('/api/qq/messages', '/api/qq/images', '/api/qq/stream'):
            self.send_error(404, 'Not Found')
            return

        if not self._authorized():
            self._json(401, {'ok': False, 'msg': 'unauthorized'})
            return

        if path == '/api/qq/messages':
            since = self._int_param('since', 0, 0, 2 ** 62)
            limit = self._int_param('limit', 50, 1, 200)
            messages = self.photo.messages_since(since, limit)
            self._json(200, {
                'ok': True,
                'last_id': self.photo.last_id,
                'instance': self.photo.instance,
                'messages': messages,
            })
            return

        if path == '/api/qq/images':
            limit = self._int_param('limit', 50, 1, 200)
            images = self.photo.recent_images(limit)
            self._json(200, {'ok': True, 'images': images})
            return

        # Server-Sent Events: 网站可用 EventSource 实时接收新消息
        since = self._int_param('since', 0, 0, 2 ** 62)
        last_event = self.headers.get('Last-Event-ID') or ''
        if last_event.isdigit():
            since = max(since, int(last_event))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Accel-Buffering', 'no')
        self._cors()
        self.end_headers()
        deadline = time.time() + SSE_MAX_SECONDS
        last_ping = time.time()
        try:
            while time.time() < deadline:
                messages = self.photo.messages_since(since, 50)
                for msg in messages:
                    payload = json.dumps(msg, ensure_ascii=False)
                    self.wfile.write(
                        f'id: {msg["id"]}\nevent: message\ndata: {payload}\n\n'.encode('utf-8'))
                    since = msg['id']
                if time.time() - last_ping >= 15:
                    self.wfile.write(b': ping\n\n')
                    last_ping = time.time()
                self.wfile.flush()
                time.sleep(0.5)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    # -------------------------- 网页 --------------------------
    def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve_chat_page(self):
        title = str(getattr(self.photo, 'chat_title', '') or '服务器聊天记录')
        store = getattr(self.photo, 'chat_log', None)
        days = store.dates() if store is not None else []
        upload, max_bytes = self.photo.chat_upload_settings()
        self._send_bytes(build_chat_index_html(days, title, upload=upload,
                                               upload_max_kb=max_bytes // 1024),
                         'text/html; charset=utf-8')

    def _serve_chat_day(self, date):
        date = str(date or '').strip()
        if not valid_chat_date(date):
            self.send_error(404, 'Not Found')
            return
        store = getattr(self.photo, 'chat_log', None)
        messages = store.messages_for_date(date) if store is not None else []
        title = str(getattr(self.photo, 'chat_title', '') or '服务器聊天记录')
        upload, max_bytes = self.photo.chat_upload_settings()
        self._send_bytes(build_chat_day_html(date, messages, title, upload=upload,
                                             upload_max_kb=max_bytes // 1024),
                         'text/html; charset=utf-8')

    def _chat_avatar_body(self, raw_name: str) -> bytes:
        """玩家头像 PNG；名字不合法返回空（→ 404）。"""
        name = urllib.parse.unquote(str(raw_name or ''))
        if not re.fullmatch(r'[A-Za-z0-9_]{1,16}', name):
            return b''
        try:
            return chat_heads.avatar_bytes(name)
        except Exception:  # noqa: BLE001
            try:
                return chat_heads.default_head_png()
            except Exception:  # noqa: BLE001
                return b''

    def _serve_chat_avatar(self, raw_name: str):
        """聊天记录头像：像 Chat Heads 那样从玩家皮肤裁脸（查不到给默认头像）。"""
        body = self._chat_avatar_body(raw_name)
        if not body:
            self.send_error(404, 'Not Found')
            return
        self.send_response(200)
        self.send_header('Content-Type', 'image/png')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve_chat_download(self, date: str = ''):
        title = str(getattr(self.photo, 'chat_title', '') or '服务器聊天记录')
        store = getattr(self.photo, 'chat_log', None)
        date = str(date or self._param('date', '') or '').strip()
        if date and not valid_chat_date(date):
            self.send_error(400, 'Bad date')
            return
        messages = []
        if store is not None:
            try:
                if date:
                    messages = store.messages_for_date(date)
                else:
                    for day in reversed(store.dates()):
                        messages.extend(store.messages_for_date(str(day.get('date') or '')))
            except Exception:  # noqa: BLE001
                messages = []
        stats = '<span class="stat"><b>%d</b> 条消息</span>' % len(messages)
        body = build_chat_download_html(messages, title, date or '全部记录', stats)
        filename = ('chat-' + date + '.html') if date else 'chat-all.html'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Content-Disposition', 'attachment; filename="%s"' % filename)
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve_chat_data(self):
        store = getattr(self.photo, 'chat_log', None)
        if store is None:
            self._json(200, {'ok': True, 'last_id': 0, 'messages': []})
            return
        since = self._int_param('since', 0, 0, 2 ** 62)
        limit = self._int_param('limit', 300, 1, 1000)
        date = str(self._param('date', '') or '').strip()
        if date and not valid_chat_date(date):
            self._json(400, {'ok': False, 'msg': 'bad date'})
            return
        try:
            if date:
                messages = [m for m in store.messages_for_date(date)
                            if int(m.get('id') or 0) > since][:limit]
                last_id = int(messages[-1]['id']) if messages else since
            else:
                messages = store.since(since, limit)
                # 返回本批最后一条的 id，而不是 store.last_id：超过 limit 时
                # 客户端下一轮才能继续读到剩余消息，不会永久漏读。
                last_id = int(messages[-1]['id']) if messages else since
        except Exception:  # noqa: BLE001
            messages, last_id = [], 0
        self._json(200, {'ok': True, 'last_id': last_id, 'messages': messages})

    def _handle_chat_upload(self):
        """玩家上传日志补进聊天记录（POST /chat/upload，multipart 或裸文本）。"""
        photo = self.photo
        store = getattr(photo, 'chat_log', None)
        if store is None:
            self._json(503, {'ok': False, 'msg': '聊天记录未开启'})
            return
        enabled, max_bytes = photo.chat_upload_settings()
        if not enabled:
            self._json(403, {'ok': False, 'msg': '上传功能已关闭'})
            return
        ip = str(self.client_address[0]) if self.client_address else ''
        if not photo.chat_upload_allowed(ip):
            self._json(429, {'ok': False, 'msg': '上传太频繁，等一会儿再试'})
            return
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            self._json(400, {'ok': False, 'msg': '空请求'})
            return
        if length > max_bytes + 16384:
            self._json(413, {'ok': False, 'msg': '文件太大（上限 %d KB）' % (max_bytes // 1024)})
            return
        try:
            body = self.rfile.read(length)
        except OSError:
            return
        ctype = str(self.headers.get('Content-Type') or '')
        date_hint = str(self._param('date', '') or '').strip()
        include_server = False
        if 'multipart/form-data' in ctype:
            form = parse_multipart(body, ctype)
            raw = (form.get('log') or {}).get('data') or b''
            extra_date = decode_chat_text((form.get('date') or {}).get('data') or b'').strip()
            if extra_date:
                date_hint = extra_date
            flag = decode_chat_text((form.get('server') or {}).get('data') or b'').strip().lower()
            include_server = flag in ('1', 'true', 'on', 'yes')
        else:
            raw = body
        if not raw:
            self._json(400, {'ok': False, 'msg': '没有收到文件'})
            return
        if len(raw) > max_bytes:
            self._json(413, {'ok': False, 'msg': '文件太大（上限 %d KB）' % (max_bytes // 1024)})
            return
        items = parse_chat_log(decode_chat_text(raw), date_hint, include_server=include_server,
                               server_words=photo.chat_server_words())
        if not items:
            self._json(200, {'ok': True, 'added': 0, 'skipped': 0,
                             'msg': '没有识别到聊天行（要带 [时:分:秒] 或 [年-月-日 时:分:秒]）'})
            return
        if photo.chat_review_enabled():
            # 审核模式：先入待审队列，管理员在 /chat/studio 通过后才写进记录
            try:
                pending = photo.pending_store()
                record = pending.add(items, ip=ip,
                                     filename=str(((form.get('log') or {}).get('filename')
                                                   if 'multipart/form-data' in ctype else '') or ''),
                                     date_hint=date_hint, include_server=include_server)
            except Exception:  # noqa: BLE001
                self._json(500, {'ok': False, 'msg': '提交审核失败，请稍后再试'})
                return
            self._json(200, {'ok': True, 'pending': True, 'pending_id': record.get('id'),
                             'added': 0, 'skipped': 0,
                             'msg': '已提交审核（%d 条），管理员通过后才会出现在记录里' % len(items)})
            return
        added, skipped, days = apply_chat_items(store, items)
        self._json(200, {'ok': True, 'added': added, 'skipped': skipped,
                         'days': sorted(days.items())})

    def _serve_pic_page(self):
        try:
            items = self.photo.pic_items()
        except Exception:  # noqa: BLE001
            items = []
        self._send_bytes(build_pic_html(items), 'text/html; charset=utf-8')

    # -------------------------- /chat/studio（上传审核） --------------------------
    def _read_form(self) -> Dict[str, str]:
        """读 application/x-www-form-urlencoded 表单（带体积上限，防止被塞大包）。"""
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0 or length > 64 * 1024:
            return {}
        try:
            raw = self.rfile.read(length)
        except OSError:
            return {}
        out: Dict[str, str] = {}
        try:
            pairs = urllib.parse.parse_qs(decode_chat_text(raw), keep_blank_values=True)
        except Exception:  # noqa: BLE001
            return {}
        for key, values in pairs.items():
            out[str(key)] = values[0] if values else ''
        return out

    def _studio_cookie(self) -> str:
        raw = self.headers.get('Cookie') or ''
        if not raw:
            return ''
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:  # noqa: BLE001
            return ''
        morsel = jar.get(chat_studio.SESSION_COOKIE)
        return morsel.value if morsel else ''

    def _studio_auth(self):
        """服务端校验登录态；通过返回 (user, secret, cookie)，否则 None。"""
        user, password, secret = self.photo.studio_settings()
        if not (user and password and secret):
            return None
        cookie = self._studio_cookie()
        if not chat_studio.session_valid(cookie, user, secret):
            return None
        return user, secret, cookie

    def _redirect(self, location: str, cookie: Optional[str] = None) -> None:
        self.send_response(303)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        if cookie is not None:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()

    def _studio_flash(self, message: str, kind: str = 'good') -> None:
        self._redirect('/chat/studio?msg=%s&kind=%s'
                       % (urllib.parse.quote(str(message or '')), urllib.parse.quote(kind)))

    def _studio_get(self):
        photo = self.photo
        if not photo.studio_configured():
            self._send_bytes(chat_studio.disabled_page(), 'text/html; charset=utf-8', 503)
            return
        auth = self._studio_auth()
        if not auth:
            self._send_bytes(chat_studio.login_page(), 'text/html; charset=utf-8')
            return
        user, secret, cookie = auth
        try:
            pending = photo.pending_store().entries()
        except Exception:  # noqa: BLE001
            pending = []
        store = getattr(photo, 'chat_log', None)
        try:
            stats = store.stats() if store is not None else {}
        except Exception:  # noqa: BLE001
            stats = {}
        upload_on = photo.chat_upload_settings()[0]
        page = chat_studio.dashboard_page(
            pending, photo.chat_review_enabled(), upload_on,
            chat_studio.csrf_token(cookie, secret),
            self._param('msg', ''), self._param('kind', 'info'), stats)
        self._send_bytes(page, 'text/html; charset=utf-8')

    def _studio_login(self):
        photo = self.photo
        if not photo.studio_configured():
            self._send_bytes(chat_studio.disabled_page(), 'text/html; charset=utf-8', 503)
            return
        ip = str(self.client_address[0]) if self.client_address else ''
        if photo.studio_login_blocked(ip):
            self._send_bytes(chat_studio.login_page('失败次数太多，过一会儿再试'),
                             'text/html; charset=utf-8', 429)
            return
        form = self._read_form()
        user, password, secret = photo.studio_settings()
        if not chat_studio.check_login(form.get('user', ''), form.get('password', ''),
                                       user, password):
            photo.studio_login_failed(ip)
            self._send_bytes(chat_studio.login_page('用户名或密码不对'),
                             'text/html; charset=utf-8', 401)
            return
        photo.studio_login_reset(ip)
        token = chat_studio.session_token(user, secret)
        cookie = ('%s=%s; Path=/chat/studio; HttpOnly; SameSite=Lax; Max-Age=%d'
                  % (chat_studio.SESSION_COOKIE, token, chat_studio.SESSION_TTL))
        self._redirect('/chat/studio', cookie)

    def _studio_logout(self):
        auth = self._studio_auth()
        if auth:
            user, secret, cookie = auth
            form = self._read_form()
            if not chat_studio.csrf_ok(form.get('csrf', ''), cookie, secret):
                self._send_bytes(chat_studio.result_page('操作被拒绝', '表单令牌无效', ok=False),
                                 'text/html; charset=utf-8', 403)
                return
        self._redirect('/chat/studio',
                       '%s=; Path=/chat/studio; HttpOnly; SameSite=Lax; Max-Age=0'
                       % chat_studio.SESSION_COOKIE)

    def _studio_action(self, action: str):
        """approve=通过并入库，reject=拒绝并删除。校验全在后端。"""
        auth = self._studio_auth()
        if not auth:
            self._send_bytes(chat_studio.login_page('请先登录'), 'text/html; charset=utf-8', 401)
            return
        user, secret, cookie = auth
        form = self._read_form()
        if not chat_studio.csrf_ok(form.get('csrf', ''), cookie, secret):
            self._send_bytes(chat_studio.result_page('操作被拒绝', '表单令牌无效，请回管理页重试',
                                                     ok=False),
                             'text/html; charset=utf-8', 403)
            return
        try:
            pending = self.photo.pending_store()
        except Exception:  # noqa: BLE001
            self._send_bytes(chat_studio.result_page('操作失败', '待审队列不可用', ok=False),
                             'text/html; charset=utf-8', 500)
            return
        pending_id = form.get('id', '')
        record = pending.get(pending_id)
        if record is None:
            self._studio_flash('这条上传不存在或已处理', 'bad')
            return
        items = record.get('items') or []
        if action == 'reject':
            pending.delete(pending_id)
            self._studio_flash('已拒绝，%d 条消息未写入记录' % len(items))
            return
        store = getattr(self.photo, 'chat_log', None)
        if store is None:
            self._studio_flash('聊天记录未开启，无法入库', 'bad')
            return
        added, skipped, days = apply_chat_items(store, items)
        pending.delete(pending_id)
        msg = '已通过并入库 %d 条' % added
        if skipped:
            msg += '，跳过重复 %d 条' % skipped
        if days:
            msg += '（' + '，'.join('%s %d 条' % (d, c) for d, c in sorted(days.items())) + '）'
        self._studio_flash(msg)

    def _serve_pic_file(self, rest: str):
        name = self.photo.pic_name_by_number(rest)
        if not name:
            self.send_error(404, 'Not Found')
            return
        full = os.path.abspath(os.path.join(PHOTO_DIR, name))
        base = os.path.abspath(PHOTO_DIR)
        if not full.startswith(base + os.sep) or not os.path.isfile(full):
            self.send_error(404, 'Not Found')
            return
        ctype = mimetypes.guess_type(full)[0] or 'application/octet-stream'
        try:
            with open(full, 'rb') as fh:
                body = fh.read()
        except OSError:
            self.send_error(404, 'Not Found')
            return
        self._send_bytes(body, ctype)

    def log_message(self, *args):  # silence default logging
        pass


class PhotoServer:
    def __init__(self) -> None:
        self._httpd: Optional[_PhotoHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.host: str = ''
        self.port: int = 0
        self.token: str = ''
        self.public_base: str = ''
        self.cors_origin: str = '*'
        self._lock = threading.Lock()
        self._events: Deque[Dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self._images: Deque[Dict[str, Any]] = deque(maxlen=MAX_IMAGES)
        self._seq = 0
        # 每次启动都换一个实例 ID：中继靠它识别「上游重启、ID 从 1 重新计数」。
        self.instance = uuid.uuid4().hex
        #: 点歌 API 回调（由 Controller 注入；None = 未启用）
        self.song_request = None
        #: 聊天记录存储（由 Controller 注入；None = 不记录）
        self.chat_log = None
        self.chat_title = '服务器聊天记录'
        #: 玩家上传日志（默认开；Controller 用 chat_upload_policy 实时读取配置）
        self.chat_upload_enabled = True
        self.chat_upload_max_bytes = 2 * 1024 * 1024
        self.chat_upload_policy = None
        #: 上传审核（Controller 用 chat_review_policy 实时读配置；开启后进待审队列）
        self.chat_review_policy = None
        #: 服务器公告命中词（Controller 用 chat_server_words_policy 实时读配置）
        self.chat_server_words_policy = None
        #: 待审队列（首次用到时按 chat/pending 建）
        self._pending_store = None
        self._pending_lock = threading.Lock()
        #: .env（管理页账号密码）与登录失败限速
        self.env_path = os.path.join(BASE_DIR, '.env')
        self.studio_credentials_override = None
        self._env_cache = {'mtime': None, 'loaded': False, 'data': {}}
        self._studio_lock = threading.Lock()
        self._studio_fails: Dict[str, List[float]] = {}
        self._upload_lock = threading.Lock()
        self._upload_last: Dict[str, float] = {}
        #: 图片序号（/pic/picNumber.ext）
        self._pic_numbers: Dict[int, str] = {}
        self._pic_seq = 0
        self.song_join = None
        self.song_state = None
        self.song_listeners = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def chat_upload_settings(self):
        """返回 (是否允许上传, 单文件字节上限)；policy 由 Controller 绑定到配置，改开关即时生效。"""
        policy = self.chat_upload_policy
        if callable(policy):
            try:
                enabled, max_bytes = policy()
            except Exception:  # noqa: BLE001
                return False, int(self.chat_upload_max_bytes)
            try:
                limit = max(16 * 1024, int(max_bytes))
            except (TypeError, ValueError):
                limit = int(self.chat_upload_max_bytes)
            return bool(enabled), limit
        return bool(self.chat_upload_enabled), int(self.chat_upload_max_bytes)

    def chat_upload_allowed(self, ip: str) -> bool:
        """同一 IP 两次上传至少隔 CHAT_UPLOAD_MIN_INTERVAL 秒。"""
        now = time.time()
        with self._upload_lock:
            last = self._upload_last.get(ip, 0.0)
            if now - last < CHAT_UPLOAD_MIN_INTERVAL:
                return False
            self._upload_last[ip] = now
            if len(self._upload_last) > 2048:
                cutoff = now - 3600
                self._upload_last = {k: v for k, v in self._upload_last.items() if v >= cutoff}
            return True

    # ------------------------------------------------------------------
    # 上传审核 / /chat/studio
    # ------------------------------------------------------------------
    def chat_review_enabled(self) -> bool:
        """是否开启上传审核（policy 由 Controller 绑定到 config.chatlog.reviewUpload）。"""
        policy = self.chat_review_policy
        if callable(policy):
            try:
                return bool(policy())
            except Exception:  # noqa: BLE001
                return False
        return False

    def chat_server_words(self) -> List[str]:
        """服务器公告命中词（config.chatlog.serverKeywords），改配置即时生效。"""
        policy = self.chat_server_words_policy
        if callable(policy):
            try:
                words = [str(x).strip() for x in (policy() or []) if str(x).strip()]
            except Exception:  # noqa: BLE001
                words = []
            if words:
                return words
        return list(DEFAULT_SERVER_HIT_WORDS)

    def pending_store(self) -> 'ChatPendingStore':
        with self._pending_lock:
            if self._pending_store is None:
                self._pending_store = ChatPendingStore()
            return self._pending_store

    def _env(self) -> Dict[str, str]:
        """读 .env（按 mtime 缓存；文件删了就当空）。"""
        try:
            mtime = os.path.getmtime(self.env_path)
        except OSError:
            mtime = None
        cache = self._env_cache
        if not cache['loaded'] or cache['mtime'] != mtime:
            cache['data'] = load_env_file(self.env_path) if mtime is not None else {}
            cache['mtime'] = mtime
            cache['loaded'] = True
        return cache['data']

    def studio_settings(self):
        """返回 (用户名, 密码, 会话密钥)；都来自 .env，缺密码=未启用。"""
        override = self.studio_credentials_override
        if override:
            user, password = str(override[0] or ''), str(override[1] or '')
            secret = str(override[2] if len(override) > 2 else '') or ''
            if not secret and password:
                import hashlib
                secret = hashlib.sha256(('aafm-studio|' + password).encode('utf-8')).hexdigest()
            return user, password, secret
        return chat_studio.studio_settings(self._env())

    def studio_configured(self) -> bool:
        user, password, secret = self.studio_settings()
        return bool(user and password and secret)

    def studio_login_blocked(self, ip: str) -> bool:
        """同一 IP 10 分钟内失败 5 次就锁一会儿（防爆破）。"""
        now = time.time()
        with self._studio_lock:
            fails = [t for t in self._studio_fails.get(ip, []) if now - t < 600]
            self._studio_fails[ip] = fails
            return len(fails) >= 5

    def studio_login_failed(self, ip: str) -> None:
        with self._studio_lock:
            self._studio_fails.setdefault(ip, []).append(time.time())
            if len(self._studio_fails) > 1024:
                now = time.time()
                self._studio_fails = {k: [t for t in v if now - t < 600]
                                      for k, v in self._studio_fails.items()}
                self._studio_fails = {k: v for k, v in self._studio_fails.items() if v}

    def studio_login_reset(self, ip: str) -> None:
        with self._studio_lock:
            self._studio_fails.pop(ip, None)

    def start(self, host: str = '0.0.0.0', port: int = 8765,
              token: str = '', public_base: str = '',
              cors_origin: str = '*') -> None:
        token = str(token or '').strip()
        public_base = str(public_base or '').strip().rstrip('/')
        cors_origin = str(cors_origin or '*').strip() or '*'
        if self.running:
            if (self.host, self.port, self.token, self.public_base,
                    self.cors_origin) == (host, port, token, public_base, cors_origin):
                return
            self.stop()
        os.makedirs(PHOTO_DIR, exist_ok=True)
        self._index_existing_pics()
        self.token = token
        self.public_base = public_base
        self.cors_origin = cors_origin
        self._httpd = _PhotoHTTPServer((host, port), _PhotoHandler, self)
        self.host, self.port = host, port
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def _index_existing_pics(self) -> None:
        """把目录里已有的图片也编进 /pic 序号（按修改时间从旧到新）。"""
        try:
            files = [f for f in os.scandir(PHOTO_DIR)
                     if f.is_file() and f.name.lower().endswith(
                         ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'))]
            files.sort(key=lambda f: f.stat().st_mtime)
            with self._lock:
                for f in files:
                    if f.name not in self._pic_numbers.values():
                        self._pic_seq += 1
                        self._pic_numbers[self._pic_seq] = f.name
        except OSError:
            pass

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    # QQ message store (memory ring buffer, newest last)
    # ------------------------------------------------------------------
    # -------------------- /pic（QQ 图片）--------------------
    def pic_items(self) -> List[Dict[str, Any]]:
        with self._lock:
            items = []
            for num in sorted(self._pic_numbers, reverse=True):
                name = self._pic_numbers[num]
                ext = os.path.splitext(name)[1].lower()
                if not ext:
                    ext = '.png'
                items.append({'number': num, 'name': name, 'ext': ext})
            return items

    def pic_name_by_number(self, rest: str) -> str:
        stem = str(rest or '').split('?', 1)[0]
        number = re.match(r'^(\d+)', stem)
        if not number:
            return ''
        with self._lock:
            name = self._pic_numbers.get(int(number.group(1)))
        if not name:
            return ''
        suffix = os.path.splitext(name)[1].lower()
        if suffix and not stem.lower().endswith(suffix):
            return ''
        return name

    def _public_url(self, name: str) -> str:
        rel = PHOTO_PREFIX + name
        return (self.public_base + rel) if self.public_base else rel

    def _serialize(self, event: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(event)
        out['images'] = [
            {
                'name': name,
                'url': PHOTO_PREFIX + name,
                'abs_url': self._public_url(name),
            }
            for name in event.get('images') or []
        ]
        out['videos'] = [
            {
                'name': name,
                'url': PHOTO_PREFIX + name,
                'abs_url': self._public_url(name),
            }
            for name in event.get('videos') or []
        ]
        return out

    def record_qq_message(self, ev: Dict[str, Any],
                          images: Optional[List[str]] = None,
                          videos: Optional[List[str]] = None) -> Dict[str, Any]:
        """记录一条 QQ 群消息（供网站读取）。

        ``images`` / ``videos`` 都是文件名列表（视频一般为 .mp4）。
        """
        names = [str(n) for n in (images or []) if n]
        video_names = [str(n) for n in (videos or []) if n]
        now = time.time()
        with self._lock:
            self._seq += 1
            event = {
                'id': self._seq,
                'time': now,
                'group_id': str(ev.get('groupId') or ''),
                'group_name': str(ev.get('groupName') or ''),
                'sender': str(ev.get('sender') or ''),
                'text': str(ev.get('content') or ''),
                'images': names,
                'videos': video_names,
            }
            self._events.append(event)
            for name in names:
                if name not in self._pic_numbers.values():
                    self._pic_seq += 1
                    self._pic_numbers[self._pic_seq] = name
                self._images.append({
                    'name': name,
                    'event_id': self._seq,
                    'time': now,
                    'group_id': event['group_id'],
                    'group_name': event['group_name'],
                    'sender': event['sender'],
                })
            return self._serialize(event)

    def messages_since(self, since: int = 0, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [self._serialize(e) for e in self._events if e['id'] > since]
        return rows[:max(1, int(limit))]

    def recent_images(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = []
            for img in reversed(self._images):
                name = img['name']
                rows.append({
                    **img,
                    'url': PHOTO_PREFIX + name,
                    'abs_url': self._public_url(name),
                })
                if len(rows) >= max(1, int(limit)):
                    break
        return rows

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                'events': len(self._events),
                'images': len(self._images),
                'last_id': self._seq,
                'instance': self.instance,
                'base_url': self.public_base or '',
                'token_required': bool(self.token),
            }

    @property
    def last_id(self) -> int:
        with self._lock:
            return int(self._seq)
