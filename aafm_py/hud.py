"""MiniHUD 类汇报（v0.4.3）：坐标 / 时间 / 史莱姆区块。

纯标准库实现，便于测试：
- ``is_slime_chunk`` 复刻 Minecraft 的 Java ``Random`` 判定（区块坐标哈希种子后 ``nextInt(10) == 0``）。
- ``format_coords`` / ``format_time`` / ``format_slime`` 按配置模板拼接回复文本。
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Dict, List, Optional, Tuple

_MULT = 0x5DEECE66D
_ADD = 0xB
_MASK = (1 << 48) - 1
_LONG_MASK = (1 << 64) - 1


def _to_signed64(v: int) -> int:
    v &= _LONG_MASK
    return v - (1 << 64) if v >= (1 << 63) else v


class JavaRandom:
    """最小 Java ``java.util.Random`` 复刻（48 位 LCG + 拒绝采样取模）。"""

    def __init__(self, seed: int):
        self.seed = (int(seed) ^ _MULT) & _MASK

    def next(self, bits: int) -> int:
        self.seed = (self.seed * _MULT + _ADD) & _MASK
        return self.seed >> (48 - bits)

    def next_int(self, n: int) -> int:
        n = int(n)
        if n <= 0:
            raise ValueError('n must be positive')
        if (n & (n - 1)) == 0:
            return (n * self.next(31)) >> 31
        while True:
            bits = self.next(31)
            val = bits % n
            if bits - val + (n - 1) >= 0:
                return val


def slime_seed(world_seed: int, chunk_x: int, chunk_z: int) -> int:
    """Minecraft ``WorldgenRandom`` 里用于史莱姆区块判定的种子（64 位有符号）。"""
    cx = int(chunk_x)
    cz = int(chunk_z)
    s = int(world_seed)
    s = _to_signed64(s + cx * cx * 4987142 + cx * 5947611 + cz * cz * 4392871 + cz * 389711)
    return _to_signed64(s ^ 987234911)


def is_slime_chunk(world_seed: int, chunk_x: int, chunk_z: int) -> bool:
    """给定世界种子与区块坐标，判断是否为史莱姆区块。"""
    rnd = JavaRandom(slime_seed(world_seed, chunk_x, chunk_z))
    return rnd.next_int(10) == 0


def slime_chunks_in_radius(world_seed: int, center_cx: int, center_cz: int,
                           radius: int = 10) -> List[Tuple[int, int]]:
    """以 (center_cx, center_cz) 为圆心、半径 radius 区块的圆形范围内所有史莱姆区块。"""
    r = max(1, int(radius))
    cx0, cz0 = int(center_cx), int(center_cz)
    out: List[Tuple[int, int]] = []
    r2 = r * r
    for dz in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dz * dz > r2:
                continue
            cx, cz = cx0 + dx, cz0 + dz
            if is_slime_chunk(world_seed, cx, cz):
                out.append((cx, cz))
    out.sort(key=lambda p: (abs(p[0] - cx0) + abs(p[1] - cz0), p[1], p[0]))
    return out


# ----------------------------------------------------------------------
# 格式化
# ----------------------------------------------------------------------
_DIM_LABELS = {
    'overworld': '主世界',
    'the_nether': '下界',
    'nether': '下界',
    'the_end': '末地',
    'end': '末地',
}


def dimension_label(dim: Any) -> str:
    """``minecraft:overworld`` → ``主世界``；未知维度原样返回（去掉命名空间）。"""
    raw = str(dim or '').strip()
    if not raw:
        return '未知维度'
    key = raw.split(':', 1)[-1].lower()
    if key in _DIM_LABELS:
        return _DIM_LABELS[key]
    return raw


def _fmt_num(v: Any) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(n - round(n)) < 1e-9:
        return str(int(round(n)))
    return f'{n:.1f}'


def _safe_format(template: str, values: Dict[str, Any]) -> str:
    """只替换已知占位符，模板里其它花括号保持原样（避免 str.format 抛 KeyError）。"""
    text = str(template or '')

    def repl(m: re.Match) -> str:
        key = m.group(1)
        if key in values:
            return str(values[key])
        return m.group(0)

    return re.sub(r'\{(\w+)\}', repl, text)


def format_coords(state: Dict[str, Any], template: str) -> str:
    st = state or {}
    block = st.get('block') or {}
    x, y, z = st.get('x', 0), st.get('y', 0), st.get('z', 0)
    bx = block.get('x')
    by = block.get('y')
    bz = block.get('z')
    if bx is None:
        bx = int(float(x or 0) // 1)
    if by is None:
        by = int(float(y or 0) // 1)
    if bz is None:
        bz = int(float(z or 0) // 1)
    vals = {
        'dimension': dimension_label(st.get('dimension')),
        'dimension_id': str(st.get('dimension') or ''),
        'x': _fmt_num(x), 'y': _fmt_num(y), 'z': _fmt_num(z),
        'bx': bx, 'by': by, 'bz': bz,
        'facing': st.get('facingZh') or st.get('facing') or '',
        'yaw': _fmt_num(st.get('yaw', 0)),
        'pitch': _fmt_num(st.get('pitch', 0)),
    }
    return _safe_format(template or '【坐标】{dimension}｜X {x} Y {y} Z {z}', vals)


def time_phase(time_of_day: Any) -> str:
    try:
        t = float(time_of_day) % 24000
    except (TypeError, ValueError):
        t = 0.0
    hour = (t / 1000.0 + 6.0) % 24.0
    h = int(hour)
    if h == 5:
        return '清晨'
    if 6 <= h <= 7:
        return '早晨'
    if 8 <= h <= 11:
        return '上午'
    if 12 <= h <= 13:
        return '中午'
    if 14 <= h <= 17:
        return '下午'
    if h == 18:
        return '黄昏'
    if 19 <= h <= 22:
        return '夜晚'
    return '深夜'


def game_clock(time_of_day: Any) -> str:
    """游戏内时钟（0 tick = 06:00）。"""
    try:
        t = float(time_of_day) % 24000
    except (TypeError, ValueError):
        t = 0.0
    hour = (t / 1000.0 + 6.0) % 24.0
    total_min = int(hour * 60)
    hh, mm = divmod(total_min, 60)
    return f'{hh:02d}:{mm:02d}'


def format_time(state: Dict[str, Any], template: str,
                now: Optional[_dt.datetime] = None) -> str:
    st = state or {}
    tod = st.get('timeOfDay', 0)
    try:
        tod_int = int(float(tod))
    except (TypeError, ValueError):
        tod_int = 0
    when = now or _dt.datetime.now()
    vals = {
        'daytime': tod_int,
        'clock': game_clock(tod),
        'day': st.get('day', 0),
        'phase': time_phase(tod),
        'dimension': dimension_label(st.get('dimension')),
        'now': when.strftime('%Y-%m-%d %H:%M:%S'),
        'date': when.strftime('%Y-%m-%d'),
        'time': when.strftime('%H:%M:%S'),
    }
    return _safe_format(
        template or '【时间】游戏时间 {daytime}（第 {day} 天，{phase}）｜现实时间 {now}', vals)


def format_slime(world_seed: int, state: Dict[str, Any], radius: int, template: str) -> str:
    st = state or {}
    block = st.get('block') or {}
    bx = block.get('x')
    bz = block.get('z')
    if bx is None:
        bx = int(float(st.get('x', 0) or 0) // 1)
    if bz is None:
        bz = int(float(st.get('z', 0) or 0) // 1)
    cx, cz = int(bx) // 16, int(bz) // 16
    r = max(1, int(radius or 10))
    chunks = slime_chunks_in_radius(int(world_seed), cx, cz, r)
    labels = ', '.join(f'({a},{b})' for a, b in chunks)
    vals = {
        'dimension': dimension_label(st.get('dimension')),
        'cx': cx, 'cz': cz, 'radius': r,
        'count': len(chunks),
        'chunks': labels or '无',
        'seed': world_seed,
    }
    return _safe_format(
        template or '【史莱姆区块】{dimension} 当前区块 ({cx},{cz}) 半径 {radius} 内共 {count} 个：{chunks}',
        vals)
