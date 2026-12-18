# -*- coding: utf-8 -*-
"""聊天记录玩家头像（参考 Chat Heads mod 的显示方式）。

Chat Heads（``chat_heads-1.3.0``）在客户端里做的事：拿到玩家的皮肤贴图，
裁出 8×8 的脸，再把帽子/外层贴图（hat layer）半透明叠上去，画在每条聊天
消息前面。

网页版没法读客户端手里的贴图，所以这里在机器人本机上按同一套规则画：

1. 用玩家名去皮肤站（LittleSkin / 任意 Yggdrasil 兼容 API）查这个玩家的
   ``textures``，拿到 SKIN 地址（和服务器给客户端发的皮肤是同一张）；
2. 下载 64×64 皮肤 PNG，裁脸（(8,8) 起 8×8）+ 叠外层帽子/头发（(40,8) 起 8×8），
   两张渲染层合成为一张，放大成 32×32 的头像（与 mod 一样脸在外层下面）；
3. 查不到皮肤（离线玩家 / 皮肤站没有）时给一张内置的默认头像，不再"消失"。

只依赖标准库：PNG 解码/编码用 zlib 手写（皮肤是小图，性能足够），
头像按玩家名缓存在内存里，失败短时间不重试。
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import zlib

DEFAULT_SKIN_API = 'https://littleskin.cn/api/yggdrasil'
_NAME_RE = re.compile(r'^[A-Za-z0-9_]{1,16}\Z')
_FAIL_TTL = 600.0          # 查不到皮肤后多久再重试（秒）
_HTTP_TIMEOUT = 6.0
_HEAD_SIZE = 32            # 输出头像边长（8 像素 ×4，最近邻放大）

_LOCK = threading.RLock()
_CFG = {'skin_api': DEFAULT_SKIN_API}
_CACHE: dict = {}          # player -> png bytes
_FAIL_UNTIL: dict = {}     # player -> timestamp

# 默认头像（Steve 风格 8×8 脸）：H=头发 S=皮肤 W=眼白 B=瞳孔 D=鼻子 M=嘴
_DEFAULT_FACE = (
    'HHHHHHHH',
    'HHHHHHHH',
    'SSSSSSSS',
    'SWBSSBWS',
    'SSSSSSSS',
    'SSSDDSSS',
    'SSMMMMSS',
    'SMMMMMMS',
)
_DEFAULT_PALETTE = {
    'H': (62, 44, 30),
    'S': (182, 131, 101),
    'W': (245, 245, 245),
    'B': (64, 70, 160),
    'D': (150, 104, 80),
    'M': (94, 58, 38),
}


# ----------------------------------------------------------------------
# 配置
# ----------------------------------------------------------------------
def configure(skin_api: str = '') -> None:
    """设置皮肤站 Yggdrasil API 根地址（空 = 用默认的 LittleSkin）。"""
    api = str(skin_api or '').strip().rstrip('/') or DEFAULT_SKIN_API
    with _LOCK:
        _CFG['skin_api'] = api


def skin_api() -> str:
    with _LOCK:
        return str(_CFG.get('skin_api') or DEFAULT_SKIN_API)


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
        _FAIL_UNTIL.clear()


# ----------------------------------------------------------------------
# PNG 编解码（纯标准库）
# ----------------------------------------------------------------------
def _decode_png(data: bytes):
    """把 PNG 解成 (w, h, rgba_bytes)。支持 8bit 非隔行的灰度/RGB/调色板/带 alpha。"""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('not a png')
    pos = 8
    width = height = depth = ctype = interlace = 0
    idat = bytearray()
    palette = b''
    trns = b''
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], 'big')
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b'IHDR':
            width = int.from_bytes(body[0:4], 'big')
            height = int.from_bytes(body[4:8], 'big')
            depth = body[8]
            ctype = body[9]
            interlace = body[12]
        elif kind == b'PLTE':
            palette = body
        elif kind == b'tRNS':
            trns = body
        elif kind == b'IDAT':
            idat += body
        elif kind == b'IEND':
            break
    if not width or not height or depth != 8 or interlace != 0:
        raise ValueError('unsupported png')
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None:
        raise ValueError('unsupported png color type')
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    if len(raw) < (stride + 1) * height:
        raise ValueError('truncated png')
    rows = []
    prev = bytearray(stride)
    p = 0
    for _y in range(height):
        ftype = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ftype == 1:      # Sub
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:    # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:    # Average
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:    # Paeth
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        elif ftype != 0:
            raise ValueError('bad png filter')
        rows.append(line)
        prev = line

    out = bytearray(width * height * 4)
    o = 0
    if ctype == 6:
        for line in rows:
            out[o:o + stride] = line
            o += stride
    elif ctype == 2:
        for line in rows:
            for i in range(0, stride, 3):
                out[o] = line[i]
                out[o + 1] = line[i + 1]
                out[o + 2] = line[i + 2]
                out[o + 3] = 255
                o += 4
    elif ctype == 0:
        for line in rows:
            for v in line:
                out[o] = out[o + 1] = out[o + 2] = v
                out[o + 3] = 255
                o += 4
    elif ctype == 4:
        for line in rows:
            for i in range(0, stride, 2):
                v = line[i]
                out[o] = out[o + 1] = out[o + 2] = v
                out[o + 3] = line[i + 1]
                o += 4
    else:  # ctype == 3 调色板
        for line in rows:
            for idx in line:
                if idx * 3 + 2 < len(palette):
                    out[o] = palette[idx * 3]
                    out[o + 1] = palette[idx * 3 + 1]
                    out[o + 2] = palette[idx * 3 + 2]
                out[o + 3] = trns[idx] if idx < len(trns) else 255
                o += 4
    return width, height, bytes(out)


def _encode_png(width: int, height: int, rgba: bytes) -> bytes:
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (len(body).to_bytes(4, 'big') + kind + body
                + (zlib.crc32(kind + body) & 0xFFFFFFFF).to_bytes(4, 'big'))

    ihdr = (width.to_bytes(4, 'big') + height.to_bytes(4, 'big')
            + bytes((8, 6, 0, 0, 0)))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr)
            + chunk(b'IDAT', zlib.compress(bytes(raw), 9)) + chunk(b'IEND', b''))


# ----------------------------------------------------------------------
# 画头（Chat Heads 规则：8×8 脸 + 外层叠加）
# ----------------------------------------------------------------------
def _scale_head(face, size: int = _HEAD_SIZE) -> bytes:
    """face: 64 个 (r, g, b, a) 的脸部像素（行优先）→ PNG。"""
    scale = max(1, int(size) // 8)
    out = bytearray()
    for y in range(8):
        row = bytearray()
        for x in range(8):
            r, g, b, a = face[y * 8 + x]
            row += bytes((r, g, b, a)) * scale
        out += bytes(row) * scale
    return _encode_png(8 * scale, 8 * scale, bytes(out))


def render_head(skin_png: bytes, size: int = _HEAD_SIZE) -> bytes:
    """从皮肤贴图裁出 8×8 的脸并叠加帽子外层（透明处露出脸）。"""
    w, h, px = _decode_png(skin_png)
    if w < 64 or h < 32:
        raise ValueError('skin too small')

    def pixel(x, y):
        i = (y * w + x) * 4
        return px[i], px[i + 1], px[i + 2], px[i + 3]

    # 头部外层（帽子/头发/饰品）的正面贴图：新版 64×64 与旧版 64×32 都在 (40,8)
    hat_y = 8
    face = []
    for y in range(8):
        for x in range(8):
            r, g, b, _a = pixel(8 + x, 8 + y)
            hr, hg, hb, ha = pixel(40 + x, hat_y + y)
            if ha:  # 外层贴图（帽子/头发/饰品）半透明叠加
                k = ha / 255.0
                r = int(round(hr * k + r * (1.0 - k)))
                g = int(round(hg * k + g * (1.0 - k)))
                b = int(round(hb * k + b * (1.0 - k)))
            face.append((r, g, b, 255))
    return _scale_head(face, size=size)


def default_head_png(size: int = _HEAD_SIZE) -> bytes:
    """内置默认头像（没查到皮肤时用，Steve 风格的 8×8 脸）。"""
    face = []
    for row in _DEFAULT_FACE:
        for ch in row:
            r, g, b = _DEFAULT_PALETTE.get(ch, _DEFAULT_PALETTE['S'])
            face.append((r, g, b, 255))
    return _scale_head(face, size=size)


# ----------------------------------------------------------------------
# 皮肤站查询
# ----------------------------------------------------------------------
def _http_fetch(url: str, data: bytes = None, headers: dict = None,
                timeout: float = _HTTP_TIMEOUT) -> bytes:
    req = urllib.request.Request(str(url), data=data, headers=headers or {})
    req.add_header('User-Agent', 'AIHelperChatHeads/1.0')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def resolve_skin_url(player: str, api_base: str = '',
                     timeout: float = _HTTP_TIMEOUT) -> str:
    """按玩家名查皮肤站：用户名 → UUID → profile.textures.SKIN.url。"""
    name = str(player or '').strip()
    if not _NAME_RE.match(name):
        return ''
    api = str(api_base or skin_api()).strip().rstrip('/')
    body = _http_fetch(
        api + '/api/profiles/minecraft',
        json.dumps([name]).encode('utf-8'),
        {'Content-Type': 'application/json'}, timeout)
    arr = json.loads(body.decode('utf-8', 'replace'))
    if not isinstance(arr, list) or not arr:
        return ''
    uid = str((arr[0] or {}).get('id') or '')
    if not re.fullmatch(r'[0-9a-fA-F]{32}', uid):
        return ''
    raw = _http_fetch(api + '/sessionserver/session/minecraft/profile/' + uid,
                      None, None, timeout)
    prof = json.loads(raw.decode('utf-8', 'replace'))
    for prop in (prof.get('properties') or []):
        if str((prop or {}).get('name')) != 'textures':
            continue
        value = str(prop.get('value') or '')
        try:
            data = json.loads(base64.b64decode(value + '=' * (-len(value) % 4))
                              .decode('utf-8', 'replace'))
        except Exception:  # noqa: BLE001
            continue
        skin = ((data.get('textures') or {}).get('SKIN') or {}).get('url') or ''
        if skin:
            return str(skin)
    return ''


def avatar_bytes(player: str) -> bytes:
    """玩家头像 PNG：皮肤站查到就按皮肤画，查不到给默认头像（有缓存）。"""
    name = str(player or '').strip()
    if not _NAME_RE.match(name):
        return default_head_png()
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(name)
        if hit:
            return hit
        if now < float(_FAIL_UNTIL.get(name) or 0):
            return default_head_png()
    try:
        skin_url = resolve_skin_url(name)
        if not skin_url:
            raise ValueError('no skin')
        skin = _http_fetch(skin_url, None, None, 8.0)
        png = render_head(skin)
    except Exception:  # noqa: BLE001 —— 网络/解析失败都回落到默认头像
        with _LOCK:
            _FAIL_UNTIL[name] = now + _FAIL_TTL
        return default_head_png()
    with _LOCK:
        _CACHE[name] = png
        _FAIL_UNTIL.pop(name, None)
    return png
