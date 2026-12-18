# -*- coding: utf-8 -*-
"""Litematica 投影文件（``.litematic``）解析（v0.4.3）。

只依赖标准库：自带一个最小 NBT 读取器（gzip + 大端 NBT 标签），按 Litematica 的
``BlockStates`` 位打包格式（LSB-first、连续、可跨 64 位长整边界）还原出方块清单，
并支持按 90° 步进旋转。

公开接口：
    parse_nbt(raw)                      -> dict   （NBT 根复合标签）
    load_litematic(path)                -> Schematic
    rotate_blocks(blocks, degrees)      -> List[dict]   顺时针旋转（0/90/180/270）
    absolute_blocks(schematic, origin, rotation) -> List[dict]  绝对坐标方块清单
"""
from __future__ import annotations

import gzip
import math
import os
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 最小 NBT 读取器
# ---------------------------------------------------------------------------
TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11
TAG_LONG_ARRAY = 12


class NbtError(ValueError):
    """NBT 数据不合法。"""


class _Buf:
    __slots__ = ('b', 'i')

    def __init__(self, data: bytes) -> None:
        self.b = data
        self.i = 0

    def take(self, n: int) -> bytes:
        if n < 0:
            raise NbtError('NBT 长度非法')
        end = self.i + n
        if end > len(self.b):
            raise NbtError('NBT 数据不完整')
        v = self.b[self.i:end]
        self.i = end
        return v

    def u8(self) -> int:
        return self.take(1)[0]

    def i8(self) -> int:
        return struct.unpack('>b', self.take(1))[0]

    def i16(self) -> int:
        return struct.unpack('>h', self.take(2))[0]

    def u16(self) -> int:
        return struct.unpack('>H', self.take(2))[0]

    def i32(self) -> int:
        return struct.unpack('>i', self.take(4))[0]

    def i64(self) -> int:
        return struct.unpack('>q', self.take(8))[0]

    def f32(self) -> float:
        return struct.unpack('>f', self.take(4))[0]

    def f64(self) -> float:
        return struct.unpack('>d', self.take(8))[0]

    def string(self) -> str:
        n = self.u16()
        return self.take(n).decode('utf-8', errors='replace')


def _read_payload(buf: _Buf, tag: int, depth: int = 0) -> Any:
    if depth > 256:
        raise NbtError('NBT 嵌套过深')
    if tag == TAG_BYTE:
        return buf.i8()
    if tag == TAG_SHORT:
        return buf.i16()
    if tag == TAG_INT:
        return buf.i32()
    if tag == TAG_LONG:
        return buf.i64()
    if tag == TAG_FLOAT:
        return buf.f32()
    if tag == TAG_DOUBLE:
        return buf.f64()
    if tag == TAG_BYTE_ARRAY:
        n = buf.i32()
        if n < 0:
            raise NbtError('NBT 字节数组长度非法')
        return list(buf.take(n))
    if tag == TAG_STRING:
        return buf.string()
    if tag == TAG_LIST:
        et = buf.u8()
        n = buf.i32()
        if n < 0:
            raise NbtError('NBT 列表长度非法')
        if et == TAG_END:
            return []
        return [_read_payload(buf, et, depth + 1) for _ in range(n)]
    if tag == TAG_COMPOUND:
        out: Dict[str, Any] = {}
        while True:
            t = buf.u8()
            if t == TAG_END:
                break
            name = buf.string()
            out[name] = _read_payload(buf, t, depth + 1)
        return out
    if tag == TAG_INT_ARRAY:
        n = buf.i32()
        if n < 0:
            raise NbtError('NBT 整型数组长度非法')
        raw = buf.take(4 * n)
        return list(struct.unpack('>%di' % n, raw)) if n else []
    if tag == TAG_LONG_ARRAY:
        n = buf.i32()
        if n < 0:
            raise NbtError('NBT 长整型数组长度非法')
        raw = buf.take(8 * n)
        # 统一按无符号 64 位读出：位运算不需要再做符号位归一化
        return list(struct.unpack('>%dQ' % n, raw)) if n else []
    raise NbtError('未知 NBT 标签类型: %r' % (tag,))


def parse_nbt(raw: bytes) -> Any:
    """解析（可选的 gzip/zlib 压缩）NBT 数据，返回根标签的值。"""
    if not isinstance(raw, (bytes, bytearray)):
        raise NbtError('NBT 数据必须是 bytes')
    data = bytes(raw)
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    elif data[:1] == b'\x78':
        try:
            data = zlib.decompress(data)
        except Exception:  # noqa: BLE001
            pass
    buf = _Buf(data)
    tag = buf.u8()
    buf.string()  # 根标签名（通常为空串）
    if tag == TAG_END:
        return None
    return _read_payload(buf, tag)


# ---------------------------------------------------------------------------
# 投影数据模型
# ---------------------------------------------------------------------------
AIR_BLOCKS = frozenset(('air', 'cave_air', 'void_air', 'structure_void'))


@dataclass
class Schematic:
    name: str = ''
    size: Tuple[int, int, int] = (0, 0, 0)      # (sizeX, sizeY, sizeZ)
    blocks: List[Dict[str, Any]] = field(default_factory=list)
    total: int = 0
    region_count: int = 0
    version: int = 0


def _ceil_log2(n: int) -> int:
    if n <= 1:
        return 0
    return int(math.ceil(math.log2(n)))


def _unpack_states(longs: Sequence[int], palette_len: int, count: int) -> List[int]:
    """按 Litematica 的 ``BlockStates`` 位打包还原调色板索引。

    打包规则（Litematica 自己的 BitArray，不是原版 1.16+ 的 SimpleBitStorage）：
    连续位流、LSB-first、元素可以跨 64 位长整边界；每个元素占
    ``max(2, ceil(log2(palette_len)))`` 位（1 种方块也至少 2 位），
    索引顺序 ``index = (y * sizeZ + z) * sizeX + x``。
    为兼容个别老文件，若按默认位宽读出的索引越界，会再试 1 位/非跨界的读法。
    """
    if count <= 0 or not longs:
        return []
    n = len(longs)
    mask64 = (1 << 64) - 1

    def read_crossing(bits: int) -> Optional[List[int]]:
        mask = (1 << bits) - 1
        out: List[int] = []
        for i in range(count):
            start = i * bits
            li = start >> 6
            off = start & 63
            if li >= n:
                return None
            v = (int(longs[li]) & mask64) >> off
            if off + bits > 64:
                if li + 1 >= n:
                    return None
                v |= (int(longs[li + 1]) & mask64) << (64 - off)
            out.append(v & mask)
        return out

    def read_packed(bits: int) -> Optional[List[int]]:
        mask = (1 << bits) - 1
        per = 64 // bits
        out: List[int] = []
        for i in range(count):
            li = i // per
            if li >= n:
                return None
            out.append(((int(longs[li]) & mask64) >> ((i % per) * bits)) & mask)
        return out

    bits = max(2, _ceil_log2(palette_len))
    candidates = [(read_crossing, bits)]
    if bits > 1:
        candidates.append((read_crossing, bits - 1))
    candidates.append((read_packed, bits))

    fallback: Optional[List[int]] = None
    for fn, b in candidates:
        out = fn(b)
        if out is None:
            continue
        if fallback is None:
            fallback = out
        if all(0 <= v < palette_len for v in out):
            return out
    return fallback or [0] * count


def _palette_entries(reg: Dict[str, Any]) -> List[Tuple[str, Dict[str, str]]]:
    pal = reg.get('BlockStatePalette')
    if not isinstance(pal, list):
        return []
    out: List[Tuple[str, Dict[str, str]]] = []
    for entry in pal:
        if isinstance(entry, dict):
            raw_name = str(entry.get('Name') or '')
            if ':' in raw_name:
                raw_name = raw_name.split(':', 1)[1]
            props = entry.get('Properties')
            clean = {}
            if isinstance(props, dict):
                clean = {str(k): str(v) for k, v in props.items()}
            out.append((raw_name, clean))
        else:
            out.append(('', {}))
    return out


def load_litematic_file(path: str) -> Schematic:
    """从文件路径加载 ``.litematic``。"""
    with open(path, 'rb') as fh:
        raw = fh.read()
    return parse_litematic_bytes(raw, default_name=os.path.splitext(os.path.basename(path))[0])


def parse_litematic_bytes(raw: bytes, default_name: str = '') -> Schematic:
    """解析 ``.litematic`` 字节。"""
    root = parse_nbt(raw)
    if not isinstance(root, dict):
        raise NbtError('不是有效的 .litematic 文件（根标签不是复合标签）')
    regions = root.get('Regions')
    if not isinstance(regions, dict) or not regions:
        raise NbtError('投影文件里没有 Regions')
    meta = root.get('Metadata')
    meta = meta if isinstance(meta, dict) else {}
    name = str(meta.get('Name') or default_name or '')
    version = 0
    try:
        version = int(root.get('Version') or 0)
    except (TypeError, ValueError):
        version = 0

    blocks: List[Dict[str, Any]] = []
    min_x = min_y = min_z = None
    max_x = max_y = max_z = None
    region_count = 0
    for _rname, reg in regions.items():
        if not isinstance(reg, dict):
            continue
        pos = reg.get('Position') if isinstance(reg.get('Position'), dict) else {}
        size = reg.get('Size') if isinstance(reg.get('Size'), dict) else {}
        try:
            px, py, pz = int(pos.get('x', 0)), int(pos.get('y', 0)), int(pos.get('z', 0))
            sx, sy, sz = int(size.get('x', 0)), int(size.get('y', 0)), int(size.get('z', 0))
        except (TypeError, ValueError):
            continue
        if sx < 0:
            px += sx
            sx = -sx
        if sy < 0:
            py += sy
            sy = -sy
        if sz < 0:
            pz += sz
            sz = -sz
        if sx <= 0 or sy <= 0 or sz <= 0:
            continue
        entries = _palette_entries(reg)
        if not entries:
            continue
        states = reg.get('BlockStates')
        if not isinstance(states, list) or not states:
            continue
        count = sx * sy * sz
        indices = _unpack_states(states, len(entries), count)
        region_count += 1
        for y in range(sy):
            for z in range(sz):
                base = (y * sz + z) * sx
                for x in range(sx):
                    idx = indices[base + x] if base + x < len(indices) else 0
                    if idx < 0 or idx >= len(entries):
                        continue
                    bname, props = entries[idx]
                    if not bname or bname in AIR_BLOCKS:
                        continue
                    wx, wy, wz = px + x, py + y, pz + z
                    blocks.append({'x': wx, 'y': wy, 'z': wz, 'name': bname,
                                   'properties': props})
                    if min_x is None:
                        min_x = max_x = wx
                        min_y = max_y = wy
                        min_z = max_z = wz
                    else:
                        if wx < min_x:
                            min_x = wx
                        elif wx > max_x:
                            max_x = wx
                        if wy < min_y:
                            min_y = wy
                        elif wy > max_y:
                            max_y = wy
                        if wz < min_z:
                            min_z = wz
                        elif wz > max_z:
                            max_z = wz

    # 归一化：最小角移到 (0,0,0)，加载坐标就是这个最小角
    if blocks:
        for b in blocks:
            b['x'] -= min_x
            b['y'] -= min_y
            b['z'] -= min_z
        size_xyz = (int(max_x - min_x + 1), int(max_y - min_y + 1), int(max_z - min_z + 1))
    else:
        size_xyz = (0, 0, 0)
    blocks.sort(key=lambda b: (b['y'], b['z'], b['x']))
    return Schematic(name=name, size=size_xyz, blocks=blocks, total=len(blocks),
                     region_count=region_count, version=version)


load_litematic = load_litematic_file


# ---------------------------------------------------------------------------
# 旋转
# ---------------------------------------------------------------------------
_FACING_CW = {'north': 'east', 'east': 'south', 'south': 'west', 'west': 'north'}
_FACING_CCW = {v: k for k, v in _FACING_CW.items()}


def _rotate_facing(value: str, steps: int) -> str:
    v = str(value or '').lower()
    if v not in _FACING_CW:
        return v
    table = _FACING_CW if steps >= 0 else _FACING_CCW
    cur = v
    for _ in range(abs(int(steps)) % 4):
        cur = table.get(cur, cur)
    return cur


def _rotate_props(props: Dict[str, str], steps: int) -> Dict[str, str]:
    if not props or steps % 4 == 0:
        return dict(props or {})
    out = dict(props)
    if 'facing' in out:
        out['facing'] = _rotate_facing(out['facing'], steps % 4)
    if 'axis' in out and steps % 2 == 1:
        ax = str(out.get('axis') or 'y').lower()
        if ax == 'x':
            out['axis'] = 'z'
        elif ax == 'z':
            out['axis'] = 'x'
    return out


def rotate_blocks(blocks: Sequence[Dict[str, Any]], degrees: int = 0) -> List[Dict[str, Any]]:
    """把方块绕 Y 轴顺时针旋转 ``degrees``（0/90/180/270），并把最小角重新归一到 0。

    ``(x, z)`` 旋转规则（与 Minecraft 里玩家面向 / 朝北为 -Z 的坐标一致）：
    顺时针 90° → ``(x, z) -> (-z, x)``；180° → ``(-x, -z)``；270° → ``(z, -x)``。
    """
    try:
        deg = int(float(str(degrees).strip()))
    except (TypeError, ValueError):
        deg = 0
    deg = deg % 360
    if deg not in (0, 90, 180, 270):
        deg = 0
    steps = deg // 90
    out: List[Dict[str, Any]] = []
    min_x = min_y = min_z = None
    max_x = max_y = max_z = None
    for b in blocks or []:
        try:
            x, y, z = int(b['x']), int(b['y']), int(b['z'])
        except (KeyError, TypeError, ValueError):
            continue
        if steps == 1:
            nx, nz = -z, x
        elif steps == 2:
            nx, nz = -x, -z
        elif steps == 3:
            nx, nz = z, -x
        else:
            nx, nz = x, z
        item = {'x': nx, 'y': y, 'z': nz, 'name': str(b.get('name') or ''),
                'properties': _rotate_props(b.get('properties') or {}, steps)}
        out.append(item)
        if min_x is None:
            min_x = max_x = nx
            min_y = max_y = y
            min_z = max_z = nz
        else:
            min_x = min(min_x, nx)
            max_x = max(max_x, nx)
            min_y = min(min_y, y)
            max_y = max(max_y, y)
            min_z = min(min_z, nz)
            max_z = max(max_z, nz)
    if out and min_x is not None:
        for item in out:
            item['x'] -= min_x
            item['y'] -= min_y
            item['z'] -= min_z
    out.sort(key=lambda b: (b['y'], b['z'], b['x']))
    return out


def rotate_size(size: Tuple[int, int, int], degrees: int) -> Tuple[int, int, int]:
    """旋转后的投影尺寸 (sizeX, sizeY, sizeZ)。"""
    try:
        deg = int(float(str(degrees).strip())) % 360
    except (TypeError, ValueError):
        deg = 0
    sx, sy, sz = (int(size[0]), int(size[1]), int(size[2])) if size else (0, 0, 0)
    if deg in (90, 270):
        return (sz, sy, sx)
    return (sx, sy, sz)


# 机器人打印时关心的 block state（朝向、上下半、轴向等）
_ORIENTATION_PROPS = frozenset((
    'facing', 'half', 'type', 'axis', 'hinge', 'part', 'face', 'open',
    'rotation', 'attachment', 'hanging',
))


def absolute_blocks(schematic: Schematic, origin: Sequence[float] = (0, 0, 0),
                    rotation: int = 0) -> List[Dict[str, Any]]:
    """把投影按加载坐标 ``origin=(x,y,z)`` 与旋转角换算成绝对坐标方块清单。"""
    try:
        ox, oy, oz = int(round(float(origin[0]))), int(round(float(origin[1]))), int(round(float(origin[2])))
    except (TypeError, ValueError, IndexError):
        ox = oy = oz = 0
    rotated = rotate_blocks(schematic.blocks, rotation)
    out: List[Dict[str, Any]] = []
    for b in rotated:
        item: Dict[str, Any] = {
            'x': ox + int(b['x']),
            'y': oy + int(b['y']),
            'z': oz + int(b['z']),
            'name': str(b.get('name') or ''),
        }
        # 朝向 / 半砖 / 轴向等 block state 一并带上，机器人放置时按状态选参照面
        raw_props = b.get('properties')
        if isinstance(raw_props, dict):
            clean = {str(k): str(v) for k, v in raw_props.items()
                     if str(k) in _ORIENTATION_PROPS and v is not None and str(v) != ''}
            if clean:
                item['properties'] = clean
        out.append(item)
    out.sort(key=lambda b: (b['y'], b['z'], b['x']))
    return out
