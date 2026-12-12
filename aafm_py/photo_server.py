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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Deque, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHOTO_DIR = os.path.join(BASE_DIR, 'pic_http')
PHOTO_PREFIX = '/pic_http/'
_CHAT_DATE_RE = re.compile(r'\d{4}-\d{2}-\d{2}\Z')


def valid_chat_date(value: str) -> bool:
    """``/chat`` 的 date 会进响应头文件名和磁盘路径，只放行 YYYY-MM-DD。"""
    return bool(_CHAT_DATE_RE.match(str(value or '').strip()))


MAX_EVENTS = 500
MAX_IMAGES = 500
SSE_MAX_SECONDS = 30 * 60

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
:root{--bg:#05060b;--panel:rgba(14,16,24,.72);--brd:rgba(255,255,255,.08);--txt:#e6e9f0;--dim:#8b93a7;--acc:#58a6ff;--ok:#7ee787}
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{min-height:100vh;background:radial-gradient(60vmax 60vmax at 12% 8%,rgba(70,40,150,.40),transparent 62%),radial-gradient(56vmax 56vmax at 88% 18%,rgba(10,110,125,.32),transparent 62%),radial-gradient(64vmax 64vmax at 62% 96%,rgba(120,25,90,.32),transparent 64%),var(--bg);color:var(--txt);font-family:"Segoe UI","Microsoft YaHei",system-ui,-apple-system,"Noto Sans SC",sans-serif}
main{max-width:1000px;margin:0 auto;padding:0 18px 40px}
header{position:sticky;top:0;z-index:9;padding:18px 20px 14px;margin:0 -18px 16px;background:rgba(7,9,16,.92);border-bottom:1px solid var(--brd);backdrop-filter:blur(6px)}
h1{margin:0;font-size:22px;letter-spacing:.5px}
.sub{margin-top:6px;font-size:12px;color:var(--dim)}
.tools{display:flex;gap:10px;align-items:center;margin-top:10px}
.tools a{color:var(--acc);text-decoration:none;font-size:13px;border:1px solid rgba(88,166,255,.35);padding:4px 10px;border-radius:8px}
.tools a:hover{background:rgba(88,166,255,.12)}
.tools .live{margin-left:auto;font-size:12px;color:var(--ok)}
#list{display:flex;flex-direction:column;gap:8px}
.boards{display:grid;grid-template-columns:1fr 1fr;gap:14px;align-items:start}
.board-title{display:flex;align-items:center;gap:8px;margin:0 0 8px;font-size:15px;color:#cfd6e6}
.board-title span{font-size:11px;color:var(--dim);font-weight:400}
.board-col{min-width:0}
@media (max-width:860px){.boards{grid-template-columns:1fr}}
.msg{background:var(--panel);border:1px solid var(--brd);border-radius:12px;padding:10px 12px;line-height:1.5;word-break:break-word;animation:in .18s ease-out}
@keyframes in{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.meta{font-size:12px;color:var(--dim);margin-bottom:3px;display:flex;gap:8px;align-items:center}
.who{color:var(--acc);font-weight:600}
.kind-server .who{color:var(--ok)}
.kind-server{background:rgba(126,231,135,.06)}
.text{white-space:pre-wrap}
.foot{margin-top:18px;text-align:center;color:var(--dim);font-size:12px}
.scroll-btn{position:fixed;right:18px;bottom:18px;display:none;background:rgba(88,166,255,.9);color:#06121f;border:0;border-radius:999px;padding:10px 16px;font-weight:600;cursor:pointer;box-shadow:0 8px 24px -8px #000}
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
  function mcHtml(text){
    var colors={'0':'#000000','1':'#0000aa','2':'#00aa00','3':'#00aaaa','4':'#aa0000','5':'#aa00aa','6':'#ffaa00','7':'#aaaaaa','8':'#555555','9':'#5555ff','a':'#55ff55','b':'#55ffff','c':'#ff5555','d':'#ff55ff','e':'#ffff55','f':'#ffffff'};
    var color='',bold=false,italic=false,under=false,strike=false,out='',buf='';
    function style(){
      var s=[];
      if(color)s.push('color:'+color);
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
    var re=/[&\u00a7]([0-9a-fk-or])/gi,m,last=0;
    while((m=re.exec(text))){
      buf+=text.slice(last,m.index);
      flush();
      var c=m[1].toLowerCase();
      if(colors[c]){color=colors[c];bold=italic=under=strike=false;}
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
    el.className='msg kind-'+m.kind;
    var who=m.kind==='server'?'服务器':m.player;
    el.innerHTML='<div class="meta"><span class="who"></span><span class="time"></span></div><div class="text"></div>';
    el.querySelector('.who').textContent=who||'未知';
    el.querySelector('.time').textContent=fmt(m.t);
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
:root{--bg:#05060b;--panel:rgba(14,16,24,.72);--brd:rgba(255,255,255,.08);--txt:#e6e9f0;--dim:#8b93a7;--acc:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(60vmax 60vmax at 15% 6%,rgba(70,40,150,.35),transparent 60%),radial-gradient(50vmax 50vmax at 90% 20%,rgba(10,110,125,.28),transparent 60%),var(--bg);color:var(--txt);font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:0 18px 40px}
header{position:sticky;top:0;z-index:5;padding:18px 20px 14px;margin:0 -18px 16px;background:rgba(7,9,16,.92);border-bottom:1px solid var(--brd)}
h1{margin:0;font-size:22px}.sub{margin-top:6px;font-size:12px;color:var(--dim)}
.tools a{color:var(--acc);text-decoration:none;font-size:13px;border:1px solid rgba(88,166,255,.35);padding:4px 10px;border-radius:8px;margin-right:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px}
.card{background:var(--panel);border:1px solid var(--brd);border-radius:12px;overflow:hidden}
.card a{display:block;aspect-ratio:1/1;background:#0b0f18}
.card img{width:100%;height:100%;object-fit:cover;display:block}
.card .cap{padding:6px 8px;font-size:12px;color:var(--dim);display:flex;justify-content:space-between}
.empty{color:var(--dim);padding:40px;text-align:center}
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


_MC_COLORS = {
    '0': '#000000', '1': '#0000aa', '2': '#00aa00', '3': '#00aaaa',
    '4': '#aa0000', '5': '#aa00aa', '6': '#ffaa00', '7': '#aaaaaa',
    '8': '#555555', '9': '#5555ff', 'a': '#55ff55', 'b': '#55ffff',
    'c': '#ff5555', 'd': '#ff55ff', 'e': '#ffff55', 'f': '#ffffff',
}


def _mc_html(value) -> str:
    """把 Minecraft &/§ 颜色代码还原成 HTML（先转义，再包 span）。"""
    import html as _html
    text = str(value if value is not None else '')
    parts = re.split(r'([&§][0-9a-fk-orA-FK-OR])', text)
    out = []
    color = ''
    bold = italic = under = strike = False
    for part in parts:
        if not part:
            continue
        if len(part) == 2 and part[0] in '&§':
            code = part[1].lower()
            if code in _MC_COLORS:
                color = _MC_COLORS[code]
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
            continue
        styles = []
        if color:
            styles.append('color:' + color)
        if bold:
            styles.append('font-weight:700')
        if italic:
            styles.append('font-style:italic')
        if under:
            styles.append('text-decoration:underline')
        if strike:
            styles.append('text-decoration:line-through')
        if styles:
            out.append('<span style="%s">%s</span>' % (';'.join(styles), _html.escape(part)))
        else:
            out.append(_html.escape(part))
    return ''.join(out)


def _chat_msg_html(m) -> str:
    tag = str(m.get('tag') or '')
    name = str(m.get('player') or '')
    try:
        from datetime import datetime
        when = datetime.fromtimestamp(float(m.get('t') or 0)).strftime('%H:%M:%S')
    except (TypeError, ValueError, OSError):
        when = '00:00:00'
    hue = 0
    for ch in (tag or name):
        hue = (hue * 31 + ord(ch)) & 0xFFFFFFFF
    parts = ['<div class="msg" style="--h:%d">' % (hue % 360)]
    parts.append('<span class="time">%s</span>' % _chat_esc(when))
    if tag:
        parts.append('<span class="tag">%s</span>' % _chat_esc(tag))
    parts.append('<span class="name">%s</span>' % _chat_esc(name))
    parts.append('<span class="sep">&raquo;</span>')
    parts.append('<span class="text">%s</span>' % _mc_html(m.get('text') or ''))
    parts.append('</div>')
    return ''.join(parts)


def _render_chat_template(title, subtitle, stats, messages) -> bytes:
    page = _chat_template()
    page = page.replace('__TITLE__', _chat_esc(title))
    page = page.replace('__SUBTITLE__', subtitle)
    page = page.replace('__STATS__', stats)
    page = page.replace('__MESSAGES__', ''.join(messages))
    return page.encode('utf-8')


def build_chat_index_html(days, title='服务器聊天记录') -> bytes:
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
    if rows:
        body = ('<div class="download-all"><a href="/chat/download" download>下载全部 HTML</a></div>'
                '<div class="days">' + ''.join(rows) + '</div>'
                '<style>.download-all{margin:8px 0}.download-all a{color:#58a6ff;text-decoration:none;'
                'font-size:12px;border:1px solid rgba(88,166,255,.35);padding:4px 10px;border-radius:8px}</style>'
                '<style>.days{display:flex;flex-direction:column;gap:10px;margin-top:8px}'
                '.day{display:flex;align-items:center;gap:14px;text-decoration:none;'
                'color:var(--txt);background:var(--panel);border:1px solid var(--panel-brd);'
                'border-radius:14px;padding:14px 18px}'
                '.day:hover{border-color:rgba(88,166,255,.45)}'
                '.day .d{font-size:18px;font-weight:600;color:#9ecbff}'
                '.day .n{margin-left:auto;color:var(--dim);font-size:13px}'
                '.day .arrow{color:#58a6ff;font-size:18px}'
                '.empty{color:var(--dim);text-align:center;padding:48px 12px;'
                'border:1px dashed var(--panel-brd);border-radius:14px}</style>')
    else:
        body = '<div class="empty">还没有聊天记录</div>'
    stats = ('<span class="stat"><b>%d</b> 天</span>'
             '<span class="stat"><b>%d</b> 条消息</span>' % (len(rows), total))
    return _render_chat_template(title, '服务器消息与玩家消息归档 · 点击日期查看当天完整记录',
                                 stats, [body])


def build_chat_day_html(date, messages, title='服务器聊天记录') -> bytes:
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
           '<a href="/chat">返回日期列表</a></div>'
           '<style>.download-bar{display:flex;gap:10px;margin:0 10px 8px}'
           '.download-bar a{color:#58a6ff;text-decoration:none;font-size:12px;'
           'border:1px solid rgba(88,166,255,.35);padding:4px 10px;border-radius:8px}</style>'
           % _chat_esc(date))
    if msgs:
        body = [bar] + [_chat_msg_html(m) for m in msgs]
    else:
        body = [bar, '<div class="empty">当天没有消息</div>']
    if msgs:
        import json as _json
        last_id = int(msgs[-1].get('id') or 0)
        extra = ('<script>window.__CHAT_DATE__=%s;window.__CHAT_LAST__=%d;</script>'
                 '<script>(function(){var last=%d,near=true,busy=false;'
                 'var list=document.querySelector("section.chat");'
                 'window.addEventListener("scroll",function(){'
                 'near=(window.innerHeight+window.scrollY)>=document.body.scrollHeight-90;});'
                 'function p(n){return (n<10?"0":"")+n}'
                 'function fmt(t){var d=new Date(t*1000);return p(d.getHours())+":"+p(d.getMinutes())+":"+p(d.getSeconds());}'
                 'function mcEsc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}'
                 'function mcHtml(text){var colors={"0":"#000000","1":"#0000aa","2":"#00aa00","3":"#00aaaa","4":"#aa0000","5":"#aa00aa","6":"#ffaa00","7":"#aaaaaa","8":"#555555","9":"#5555ff","a":"#55ff55","b":"#55ffff","c":"#ff5555","d":"#ff55ff","e":"#ffff55","f":"#ffffff"};'
                 'var color="",bold=false,italic=false,under=false,strike=false,out="",buf="";'
                 'function style(){var s=[];if(color)s.push("color:"+color);if(bold)s.push("font-weight:700");if(italic)s.push("font-style:italic");if(under)s.push("text-decoration:underline");if(strike)s.push("text-decoration:line-through");return s.join(";");}'
                 'function flush(){if(!buf)return;var st=style();var q=String.fromCharCode(34);out+=st?("<span style="+q+st+q+">"+mcEsc(buf)+"</span>"):mcEsc(buf);buf="";}'
                 'var re=/[&\\u00a7]([0-9a-fk-or])/gi,m,last=0;while((m=re.exec(text))){buf+=text.slice(last,m.index);flush();var c=m[1].toLowerCase();if(colors[c]){color=colors[c];bold=italic=under=strike=false;}else if(c==="l")bold=true;else if(c==="o")italic=true;else if(c==="n")under=true;else if(c==="m")strike=true;else if(c==="r"){color="";bold=italic=under=strike=false;}last=re.lastIndex;}buf+=text.slice(last);flush();return out;}'
                 'function add(m){var el=document.createElement("div");el.className="msg";'
                 'var h=0,src=String(m.tag||m.player||"");for(var i=0;i<src.length;i++){h=(h*31+src.charCodeAt(i))>>>0;}'
                 'el.style.setProperty("--h",String(h%%360));'
                 'var a=document.createElement("span");a.className="time";a.textContent=fmt(m.t);el.appendChild(a);'
                 'if(m.tag){var b=document.createElement("span");b.className="tag";b.textContent=m.tag;el.appendChild(b);}'
                 'var c=document.createElement("span");c.className="name";c.textContent=m.player||"";el.appendChild(c);'
                 'var d=document.createElement("span");d.className="sep";d.innerHTML="&raquo;";el.appendChild(d);'
                 'var e=document.createElement("span");e.className="text";e.innerHTML=mcHtml(m.text||"");el.appendChild(e);'
                 'list.appendChild(el);}'
                 'function poll(){if(busy)return;busy=true;'
                 'fetch("/chat/data?date="+encodeURIComponent(window.__CHAT_DATE__)+"&since="+last,{cache:"no-store"})'
                 '.then(function(r){return r.json()}).then(function(d){if(d&&d.ok&&d.messages&&d.messages.length){'
                 'var stick=near;d.messages.forEach(function(m){add(m);last=m.id;});'
                 'if(stick)window.scrollTo(0,document.body.scrollHeight);}})'
                 '.catch(function(){}).then(function(){busy=false;setTimeout(poll,3000);});}poll();})();</script>'
                 % (_json.dumps(date), last_id, last_id))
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
<title>QQ 图片 · AI Helper In Minecraft</title><style>{_PIC_CSS}</style></head>
<body><main>
<header><h1>QQ 图片</h1><div class="sub">图片路径 /pic/picNumber.ext · 按序号访问原图</div>
<div class="tools"><a href="/chat">聊天记录</a><a href="/pic">刷新</a></div></header>
<div class="grid">{body}</div>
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
        self.send_header('Access-Control-Allow-Methods', 'GET, HEAD, OPTIONS')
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
        if self._path().startswith(PHOTO_PREFIX):
            self._serve_file(head_only=True)
        else:
            self.send_error(404, 'Not Found')

    def do_GET(self):  # noqa: N802
        path = self._path()
        if path.startswith(PHOTO_PREFIX):
            self._serve_file()
            return

        if path in ('/chat', '/chat/'):
            self._serve_chat_page()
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
        self._send_bytes(build_chat_index_html(days, title), 'text/html; charset=utf-8')

    def _serve_chat_day(self, date):
        date = str(date or '').strip()
        if not valid_chat_date(date):
            self.send_error(404, 'Not Found')
            return
        store = getattr(self.photo, 'chat_log', None)
        messages = store.messages_for_date(date) if store is not None else []
        title = str(getattr(self.photo, 'chat_title', '') or '服务器聊天记录')
        self._send_bytes(build_chat_day_html(date, messages, title), 'text/html; charset=utf-8')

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
                            if int(m.get('id') or 0) > since]
                last_id = messages[-1]['id'] if messages else since
            else:
                messages = store.since(since, limit)
                last_id = store.last_id
        except Exception:  # noqa: BLE001
            messages, last_id = [], 0
        self._json(200, {'ok': True, 'last_id': last_id, 'messages': messages})

    def _serve_pic_page(self):
        try:
            items = self.photo.pic_items()
        except Exception:  # noqa: BLE001
            items = []
        self._send_bytes(build_pic_html(items), 'text/html; charset=utf-8')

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
        #: 图片序号（/pic/picNumber.ext）
        self._pic_numbers: Dict[int, str] = {}
        self._pic_seq = 0
        self.song_join = None
        self.song_state = None
        self.song_listeners = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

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
