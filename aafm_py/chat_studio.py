# -*- coding: utf-8 -*-
"""``/chat/studio``：聊天记录管理页（上传审核）。

所有校验都在后端：登录态是 HttpOnly Cookie 里的 HMAC 签名（密钥来自 .env），
表单带服务端签发的 CSRF 令牌；页面本身不含任何校验逻辑的 JS，
即使有人改前端也越不过服务端。
"""
from __future__ import annotations

import hashlib
import hmac
import html
import time
from typing import Any, Dict, List, Optional

SESSION_COOKIE = 'aafm_studio'
SESSION_TTL = 12 * 3600


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ''), quote=True)


def studio_settings(env: Dict[str, str]) -> tuple:
    """从 .env 取 (用户名, 密码, 会话密钥)；没配密码就是未启用。"""
    env = env or {}
    user = str(env.get('STUDIO_USER') or '').strip() or 'admin'
    password = str(env.get('STUDIO_PASSWORD') or '')
    secret = str(env.get('STUDIO_SECRET') or '').strip()
    if not secret and password:
        secret = hashlib.sha256(('aafm-studio|' + password).encode('utf-8')).hexdigest()
    return user, password, secret


def check_login(supplied_user: str, supplied_password: str,
                user: str, password: str) -> bool:
    if not user or not password:
        return False
    ok_user = hmac.compare_digest(str(supplied_user or ''), user)
    ok_pass = hmac.compare_digest(str(supplied_password or ''), password)
    return ok_user and ok_pass


def session_token(user: str, secret: str, ttl: int = SESSION_TTL) -> str:
    exp = int(time.time()) + int(ttl)
    raw = '%s|%d' % (user, exp)
    sig = hmac.new(str(secret).encode('utf-8'), ('studio|' + raw).encode('utf-8'),
                   hashlib.sha256).hexdigest()
    return raw + '|' + sig


def session_valid(cookie: str, user: str, secret: str) -> bool:
    parts = str(cookie or '').split('|')
    if len(parts) != 3 or not user or not secret:
        return False
    name, exp, sig = parts
    if not hmac.compare_digest(name, str(user)):
        return False
    try:
        exp_i = int(exp)
    except (TypeError, ValueError):
        return False
    if exp_i < time.time():
        return False
    want = hmac.new(str(secret).encode('utf-8'), ('studio|' + name + '|' + exp).encode('utf-8'),
                    hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, want)


def csrf_token(cookie: str, secret: str) -> str:
    return hmac.new(str(secret).encode('utf-8'), ('csrf|' + str(cookie or '')).encode('utf-8'),
                    hashlib.sha256).hexdigest()[:32]


def csrf_ok(supplied: str, cookie: str, secret: str) -> bool:
    if not cookie or not secret:
        return False
    return hmac.compare_digest(str(supplied or ''), csrf_token(cookie, secret))


_CSS = """
:root{--bg:#070a10;--panel:#0d1119;--brd:#1e2633;--txt:#e6edf3;--dim:#9aa4b2;--acc:#58a6ff}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(1200px 600px at 20% -10%,#14213a 0,var(--bg) 60%);
  color:var(--txt);font:14px/1.65 "Segoe UI","Microsoft YaHei",system-ui,sans-serif}
a{color:var(--acc);text-decoration:none}
a:hover{text-decoration:underline}
main{max-width:1040px;margin:0 auto;padding:24px 18px 60px}
header.top{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:6px}
header.top h1{font-size:19px;margin:0}
header.top .sp{margin-left:auto}
.badge{font-size:12px;border:1px solid var(--brd);border-radius:999px;padding:2px 10px;color:var(--dim)}
.badge.on{color:#7ee787;border-color:rgba(126,231,135,.35)}
.badge.off{color:#ffb86b;border-color:rgba(255,184,107,.35)}
.sub{color:var(--dim);font-size:12.5px;margin:4px 0 18px}
.panel{background:var(--panel);border:1px solid var(--brd);border-radius:14px;padding:16px 18px;margin-bottom:14px}
.panel h2{font-size:15px;margin:0 0 10px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:8px 8px;border-bottom:1px solid var(--brd);vertical-align:top}
th{color:var(--dim);font-weight:600;font-size:12px}
tr:last-child td{border-bottom:none}
.mono{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:var(--dim)}
.chip{display:inline-block;font-size:11.5px;border:1px solid var(--brd);border-radius:999px;
  padding:1px 8px;margin:2px 4px 2px 0;color:var(--dim)}
.chip.warn{color:#ffb86b;border-color:rgba(255,184,107,.35)}
.preview{margin:6px 0 0;padding:8px 10px;background:#0a0e15;border:1px solid var(--brd);
  border-radius:10px;font-size:12px;color:#c9d3e0;max-height:140px;overflow:auto;white-space:pre-wrap}
form{margin:0}
.field{display:flex;flex-direction:column;gap:6px;margin-bottom:12px}
.field label{font-size:12.5px;color:var(--dim)}
input[type=text],input[type=password]{background:#0a0e15;border:1px solid var(--brd);color:var(--txt);
  border-radius:9px;padding:9px 11px;font-size:14px;font-family:inherit}
input:focus{outline:2px solid rgba(88,166,255,.35);border-color:var(--acc)}
button{font-family:inherit;font-size:13px;cursor:pointer;border-radius:9px;padding:7px 14px;
  border:1px solid rgba(88,166,255,.35);background:rgba(88,166,255,.14);color:var(--acc)}
button:hover{background:rgba(88,166,255,.24)}
button.ghost{border-color:var(--brd);background:none;color:var(--dim)}
button.danger{border-color:rgba(255,125,125,.4);background:rgba(255,125,125,.12);color:#ff7d7d}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.msg{border-radius:10px;padding:9px 12px;font-size:13px;margin-bottom:12px}
.msg.bad{background:rgba(255,125,125,.1);border:1px solid rgba(255,125,125,.35);color:#ff9d9d}
.msg.good{background:rgba(126,231,135,.1);border:1px solid rgba(126,231,135,.3);color:#9be8a2}
.msg.info{background:rgba(88,166,255,.08);border:1px solid rgba(88,166,255,.25);color:#a9d3ff}
.empty{color:var(--dim);text-align:center;padding:28px 10px;border:1px dashed var(--brd);border-radius:12px}
.login{max-width:380px;margin:60px auto}
code{background:rgba(255,255,255,.07);padding:1px 5px;border-radius:5px;font-size:12px}
"""


def _page(title: str, body: str) -> bytes:
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s</title><style>%s</style></head><body><main>%s</main></body></html>'
            % (_esc(title), _CSS, body)).encode('utf-8')


def login_page(error: str = '', notice: str = '') -> bytes:
    msg = ''
    if error:
        msg = '<div class="msg bad">%s</div>' % _esc(error)
    elif notice:
        msg = '<div class="msg info">%s</div>' % _esc(notice)
    body = ('<div class="panel login"><h2>聊天记录管理登录</h2>'
            '<p class="sub">账号与密码在项目的 <code>.env</code> 里（STUDIO_USER / STUDIO_PASSWORD），'
            '所有校验都在服务端完成。</p>%s'
            '<form method="post" action="/chat/studio/login">'
            '<div class="field"><label for="u">用户名</label>'
            '<input type="text" id="u" name="user" autocomplete="username" required></div>'
            '<div class="field"><label for="p">密码</label>'
            '<input type="password" id="p" name="password" autocomplete="current-password" required></div>'
            '<div class="row"><button type="submit">登录</button>'
            '<a href="/chat">返回聊天记录</a></div></form></div>' % msg)
    return _page('聊天记录管理 · 登录', body)


def disabled_page() -> bytes:
    body = ('<div class="panel login"><h2>管理页未启用</h2>'
            '<p class="sub">项目根目录的 <code>.env</code> 里没有配置 <code>STUDIO_PASSWORD</code>。'
            '写一行 <code>STUDIO_PASSWORD=你的密码</code>（可加 <code>STUDIO_USER=用户名</code>）'
            '后刷新本页即可。</p><a href="/chat">返回聊天记录</a></div>')
    return _page('聊天记录管理 · 未启用', body)


def _items_preview(items: List[Dict[str, Any]], limit: int = 6) -> str:
    lines = []
    for item in (items or [])[:limit]:
        try:
            stamp = time.strftime('%m-%d %H:%M:%S', time.localtime(float(item.get('t') or 0)))
        except (TypeError, ValueError):
            stamp = '??'
        who = 'Server' if item.get('kind') == 'server' else (item.get('player') or '未知')
        lines.append('%s  %s: %s' % (stamp, who, str(item.get('text') or '')[:120]))
    if len(items or []) > limit:
        lines.append('… 还有 %d 条' % (len(items) - limit))
    return _esc('\n'.join(lines)) if lines else '（没有可识别的聊天行）'


def dashboard_page(pending: List[Dict[str, Any]], review_on: bool, upload_on: bool,
                   csrf: str, msg: str = '', msg_kind: str = 'info',
                   stats: Optional[Dict[str, Any]] = None) -> bytes:
    stats = stats or {}
    state = ('<span class="badge on">审核开启</span>' if review_on
             else '<span class="badge off">审核关闭（上传直接入档）</span>')
    upload_state = ('<span class="badge">玩家上传已开启</span>' if upload_on
                    else '<span class="badge off">玩家上传已关闭</span>')
    head = ('<header class="top"><h1>聊天记录管理</h1>%s%s'
            '<span class="sp"></span><a href="/chat">公开页</a>'
            '<form method="post" action="/chat/studio/logout">'
            '<input type="hidden" name="csrf" value="%s">'
            '<button class="ghost" type="submit">退出登录</button></form></header>'
            '<p class="sub">玩家上传的日志先进待审队列，这里通过后才写进 chat/data/；'
            '跨零点的消息会自动归到对应日期。已记录 <b>%s</b> 条，待审 <b>%d</b> 条。</p>'
            % (state, upload_state, _esc(csrf), _esc(stats.get('entries', 0)), len(pending)))
    flash = ''
    if msg:
        flash = '<div class="msg %s">%s</div>' % (_esc(msg_kind or 'info'), _esc(msg))
    if pending:
        rows = []
        for rec in pending:
            days = ''.join('<span class="chip">%s · %d 条</span>' % (_esc(d), c)
                           for d, c in (rec.get('days') or []))
            cross = ''
            if len(rec.get('days') or []) > 1:
                cross = '<span class="chip warn">跨天，自动分日期</span>'
            players = ''.join('<span class="chip">%s</span>' % _esc(p)
                              for p in (rec.get('players') or [])[:6])
            try:
                created = time.strftime('%Y-%m-%d %H:%M:%S',
                                        time.localtime(float(rec.get('created') or 0)))
            except (TypeError, ValueError):
                created = '??'
            rows.append(
                '<tr><td><div>%s</div><div class="mono">%s</div></td>'
                '<td>%s<div class="mono">%s 条 · %s</div>%s</td>'
                '<td><div class="preview">%s</div></td>'
                '<td><form method="post" action="/chat/studio/approve" class="row">'
                '<input type="hidden" name="csrf" value="%s">'
                '<input type="hidden" name="id" value="%s">'
                '<button type="submit">通过并入库</button></form>'
                '<form method="post" action="/chat/studio/reject" style="margin-top:8px">'
                '<input type="hidden" name="csrf" value="%s">'
                '<input type="hidden" name="id" value="%s">'
                '<button class="danger" type="submit">拒绝</button></form></td></tr>'
                % (_esc(created), _esc(rec.get('ip') or ''),
                   _esc(rec.get('filename') or '（未命名）'),
                   int(rec.get('count') or 0), _esc((rec.get('days') or [['?', 0]])[0][0]),
                   cross, _items_preview(rec.get('items') or []),
                   _esc(csrf), _esc(rec.get('id') or ''), _esc(csrf), _esc(rec.get('id') or '')))
        table = ('<div class="panel"><h2>待审上传</h2><table>'
                 '<tr><th style="width:150px">上传时间</th><th style="width:190px">来源</th>'
                 '<th>内容预览</th><th style="width:150px">操作</th></tr>'
                 + ''.join(rows) + '</table></div>')
    else:
        table = '<div class="panel"><h2>待审上传</h2><div class="empty">没有待审的上传</div></div>'
    tips = ('<div class="panel"><h2>说明</h2><p class="sub" style="margin:0">'
            '玩家发言不需要命中关键词就会记录；服务器公告按命中词识别'
            '（<code>[权力宝石]</code> <code>[教育部]</code> <code>[Server]</code> '
            '<code>[+]</code> <code>[-]</code> <code>joined</code>）。'
            '审核开关在客户端 GUI 的「聊天记录网页」里（开启上传审核），改完即时生效。</p></div>')
    return _page('聊天记录管理', head + flash + table + tips)


def result_page(title: str, message: str, ok: bool = True) -> bytes:
    body = ('<div class="panel"><h2>%s</h2><div class="msg %s">%s</div>'
            '<div class="row"><a href="/chat/studio">返回管理页</a>'
            '<a href="/chat">公开页</a></div></div>'
            % (_esc(title), 'good' if ok else 'bad', _esc(message)))
    return _page(title, body)
