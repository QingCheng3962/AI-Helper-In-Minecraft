"""v0.4.3 扩展功能回归：功能注册表 / 配置往返 / 投影解析与旋转 /
MiniHUD 汇报（史莱姆区块算法与 Java Random 对齐）/ 聊天头像 / [Bot] 命令。"""
import gzip
import os
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from aafm_py import hud, litematic, photo_server
from aafm_py.config import AppConfig
from aafm_py.controller import Controller
from aafm_py.features import (FEATURES, FeaturesConfig, feature_by_id,
                              feature_ids, groups)


# ----------------------------------------------------------------------
# 最小 NBT / .litematic 写入器（仅供测试构造投影）
# ----------------------------------------------------------------------
def _nbt_str(s: str) -> bytes:
    b = s.encode('utf-8')
    return struct.pack('>H', len(b)) + b


def _tag(tid: int, name: str, payload: bytes) -> bytes:
    return bytes([tid]) + _nbt_str(name) + payload


def _compound(items) -> bytes:
    return b''.join(_tag(t, n, p) for t, n, p in items) + b'\x00'


def _list(elem_tid: int, payloads) -> bytes:
    return bytes([elem_tid]) + struct.pack('>i', len(payloads)) + b''.join(payloads)


def _int_compound(x, y, z) -> bytes:
    return _compound([(3, 'x', struct.pack('>i', x)),
                      (3, 'y', struct.pack('>i', y)),
                      (3, 'z', struct.pack('>i', z))])


def _pack_long_array(values, width: int):
    """LSB-first 连续位流，跨 64 位边界（与 Litematica BitArray 一致）。"""
    total_bits = len(values) * width
    n_longs = max(1, (total_bits + 63) // 64)
    out = [0] * n_longs
    for i, v in enumerate(values):
        bit = i * width
        for b in range(width):
            if (v >> b) & 1:
                pos = bit + b
                out[pos // 64] |= 1 << (pos % 64)
    return [x - (1 << 64) if x >= (1 << 63) else x for x in out]


def _make_litematic(size, palette, index_fn, name='测试投影') -> bytes:
    sx, sy, sz = size
    width = max(2, (len(palette) - 1).bit_length())
    values = [index_fn(x, y, z) for y in range(sy) for z in range(sz) for x in range(sx)]
    longs = _pack_long_array(values, width)
    pal_payloads = []
    for entry in palette:
        pal_payloads.append(entry)
    reg = _compound([
        (10, 'Position', _int_compound(0, 0, 0)),
        (10, 'Size', _int_compound(sx, sy, sz)),
        (9, 'BlockStatePalette', _list(10, pal_payloads)),
        (12, 'BlockStates', struct.pack('>i', len(longs))
         + b''.join(struct.pack('>q', v) for v in longs)),
    ])
    regions = _compound([(10, 'main', reg)])
    meta = _compound([(8, 'Name', _nbt_str(name))])
    root = _tag(10, '', _compound([
        (10, 'Metadata', meta),
        (10, 'Regions', regions),
        (3, 'Version', struct.pack('>i', 6)),
    ]))
    return gzip.compress(root)


def _pal_entry(name: str, props=None) -> bytes:
    items = [(8, 'Name', _nbt_str(name))]
    if props:
        prop_items = [(8, k, _nbt_str(v)) for k, v in props.items()]
        items.append((10, 'Properties', _compound(prop_items)))
    return _compound(items)


class FeaturesRegistryTests(unittest.TestCase):
    def test_ids_unique_and_groups_cover_all(self):
        ids = feature_ids()
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), len(FEATURES))
        grouped = [f.id for _g, defs in groups() for f in defs]
        self.assertEqual(sorted(grouped), sorted(ids))

    def test_required_features_and_params(self):
        for fid in ('autofish', 'printer', 'container_area', 'hud_coords',
                    'hud_slime', 'hud_time', 'chat_heads',
                    'fast_attack', 'auto_tool_switch', 'auto_respawn'):
            self.assertIsNotNone(feature_by_id(fid), fid)
        printer = feature_by_id('printer')
        keys = {p.key for p in printer.params}
        for k in ('file', 'x', 'y', 'z', 'rotation', 'mode', 'fillBlock',
                  'iteration', 'creativeMode', 'scaffold', 'fetchFromContainers',
                  'askOnError', 'footFill', 'footBlock', 'footCoord'):
            self.assertIn(k, keys)
        area = feature_by_id('container_area')
        keys = {p.key for p in area.params}
        for k in ('x1', 'y1', 'z1', 'x2', 'y2', 'z2', 'containerType',
                  'takeItems', 'putItems', 'intervalSeconds', 'closeAfter'):
            self.assertIn(k, keys)
        autofish = feature_by_id('autofish')
        self.assertIn('开始自动钓鱼', autofish.chat or '')
        self.assertIn('坐标', feature_by_id('hud_coords').chat or '')

    def test_config_coercion_and_roundtrip(self):
        feats = FeaturesConfig()
        self.assertFalse(feats.enabled('autofish'))
        feats.set_enabled('autofish', True)
        feats.update('autofish', {'reelDelayMs': '250', 'autoEquipRod': 'false'})
        feats.update('printer', {'mode': 'fill', 'rotation': '180',
                                 'scaffold': False, 'intervalMs': '99999'})
        feats.update('container_area', {'containerType': 'barrel',
                                        'takeItems': 'diamond, iron_ingot'})
        feats.validate()
        self.assertTrue(feats.enabled('autofish'))
        self.assertEqual(feats.param('autofish', 'reelDelayMs'), 250)
        self.assertIs(feats.param('autofish', 'autoEquipRod'), False)
        self.assertEqual(feats.param('printer', 'mode'), 'fill')
        self.assertEqual(feats.param('printer', 'rotation'), '180')
        self.assertIs(feats.param('printer', 'scaffold'), False)
        self.assertLessEqual(feats.param('printer', 'intervalMs'), 60000)
        self.assertEqual(feats.param('container_area', 'containerType'), 'barrel')
        # 未保存的功能不写进 values（config.json 保持精简）
        self.assertNotIn('hud_time', feats.values)
        # 非法选项回退默认值
        feats.update('printer', {'mode': 'bogus', 'containerType': 'x'})
        self.assertEqual(feats.param('printer', 'mode'), 'print')
        # 往返
        again = FeaturesConfig.from_dict(feats.to_dict())
        self.assertEqual(again.get('printer')['mode'], 'print')
        self.assertTrue(again.enabled('autofish'))
        # engine 快照包含全部功能且不改动 values
        before_keys = set(feats.values)
        snap = feats.to_engine()
        self.assertIn('hud_coords', snap)
        self.assertEqual(set(feats.values), before_keys)

    def test_appconfig_roundtrip_keeps_features_sparse(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'config.json')
            cfg = AppConfig()
            cfg.features.set_enabled('chat_heads', True)
            cfg.features.update('chat_heads', {'url_template': 'https://x/{player}'})
            self.assertTrue(cfg.save(path))
            loaded = AppConfig.load(path)
            self.assertTrue(loaded.features.enabled('chat_heads'))
            self.assertEqual(loaded.features.param('chat_heads', 'url_template'),
                             'https://x/{player}')
            self.assertNotIn('printer', loaded.features.values)


class LitematicTests(unittest.TestCase):
    def test_parse_cross_boundary_packing_and_rotation(self):
        palette = [
            _pal_entry('minecraft:air'),
            _pal_entry('minecraft:stone'),
            _pal_entry('minecraft:oak_planks'),
            _pal_entry('minecraft:oak_stairs',
                       {'facing': 'north', 'half': 'bottom'}),
            _pal_entry('minecraft:glass'),
        ]
        size = (8, 2, 2)  # 32 格 * 3 bit = 96 bit → 2 个 long，必然跨界
        def idx(x, y, z):
            return 1 + ((x + y * 3 + z * 5) % 4)
        raw = _make_litematic(size, palette, idx)
        sch = litematic.parse_litematic_bytes(raw)
        self.assertEqual(sch.name, '测试投影')
        self.assertEqual(sch.size, size)
        self.assertEqual(sch.total, 32)
        names = {'stone', 'oak_planks', 'oak_stairs', 'glass'}
        for b in sch.blocks:
            expect_idx = idx(b['x'], b['y'], b['z'])
            expect_name = ['', 'stone', 'oak_planks', 'oak_stairs', 'glass'][expect_idx]
            self.assertEqual(b['name'], expect_name)
            if expect_name in names and expect_name == 'oak_stairs':
                self.assertEqual(b['properties'].get('facing'), 'north')
        # 旋转 90°：facing north → east；尺寸互换
        rot = litematic.rotate_blocks(sch.blocks, 90)
        self.assertTrue(any(b['properties'].get('facing') == 'east'
                            for b in rot if b['name'] == 'oak_stairs'))
        self.assertEqual(litematic.rotate_size(size, 90), (2, 2, 8))
        # 绝对坐标：原点平移，且保留方块状态（朝向/上下半/轴向）
        absb = litematic.absolute_blocks(sch, (100, 64, -20), 0)
        self.assertEqual(len(absb), 32)
        xs = {b['x'] for b in absb}
        self.assertEqual(min(xs), 100)
        self.assertEqual(max(xs), 107)
        stairs = [b for b in absb if b['name'] == 'oak_stairs']
        self.assertTrue(stairs)
        self.assertEqual(stairs[0]['properties'].get('facing'), 'north')
        self.assertEqual(stairs[0]['properties'].get('half'), 'bottom')

    def test_invalid_file_raises(self):
        with self.assertRaises(Exception):
            litematic.parse_litematic_bytes(b'not a litematic')


class HudTests(unittest.TestCase):
    STATE = {
        'x': 123.4, 'y': 64.0, 'z': -55.6,
        'block': {'x': 123, 'y': 64, 'z': -56},
        'yaw': 0.0, 'pitch': 0.0, 'facing': 'south', 'facingZh': '南',
        'dimension': 'minecraft:overworld', 'timeOfDay': 6000, 'day': 12,
        'isDay': True,
    }

    def test_slime_chunk_matches_java_random(self):
        # 期望值由 JDK 25 java.util.Random 按原版公式算出
        expected_seed = [(x, z) for x in range(-5, 6) for z in range(-5, 6)
                         if (x, z) in {(-5, -1), (-3, -2), (0, 1), (2, 0), (5, -4)}]
        got_seed = [(x, z) for x in range(-5, 6) for z in range(-5, 6)
                    if hud.is_slime_chunk(123456789, x, z)]
        self.assertEqual(sorted(got_seed), sorted(expected_seed))
        neg_seed = -4172144997902289642
        expected_neg = {(-5, 2), (-5, 3), (-4, -4), (-3, -4), (-2, -5), (-2, 3),
                        (-1, -5), (1, 0), (1, 1), (2, -5), (3, 0), (4, -4),
                        (4, -2), (4, 3), (5, -5)}
        got_neg = {(x, z) for x in range(-5, 6) for z in range(-5, 6)
                   if hud.is_slime_chunk(neg_seed, x, z)}
        self.assertEqual(got_neg, expected_neg)

    def test_slime_radius_list(self):
        chunks = hud.slime_chunks_in_radius(123456789, 0, 0, 10)
        self.assertTrue(chunks)
        self.assertIn((0, 1), chunks)
        for cx, cz in chunks:
            self.assertLessEqual(cx * cx + cz * cz, 100)
            self.assertTrue(hud.is_slime_chunk(123456789, cx, cz))

    def test_format_coords_time_slime(self):
        text = hud.format_coords(self.STATE, '【坐标】{dimension}｜X {x} Y {y} Z {z}｜朝向 {facing}')
        self.assertIn('主世界', text)
        self.assertIn('123.4', text)
        self.assertIn('-55.6', text)
        self.assertIn('南', text)
        ttext = hud.format_time(self.STATE, '【时间】{daytime} 第 {day} 天 {phase} {clock} {now}')
        self.assertIn('6000', ttext)
        self.assertIn('第 12 天', ttext)
        self.assertIn('12:00', ttext)
        self.assertRegex(ttext, r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}')
        stext = hud.format_slime(123456789, self.STATE, 10, '共 {count} 个：{chunks}')
        self.assertIn('共 ', stext)
        self.assertIn('(0,1)', stext.replace(' ', ''))
        # 未知占位符保持原样
        self.assertEqual(hud._safe_format('{a} {unknown}', {'a': 1}), '1 {unknown}')


class ChatAvatarTests(unittest.TestCase):
    def tearDown(self):
        photo_server.configure_chat_avatars(False, '')

    def test_avatar_html_enabled_and_disabled(self):
        msg = {'id': 1, 't': 1700000000, 'kind': 'player', 'player': 'Steve',
               'tag': '', 'text': 'hello'}
        photo_server.configure_chat_avatars(False, '')
        self.assertNotIn('class="avatar"', photo_server._chat_msg_html(msg))
        photo_server.configure_chat_avatars(True, 'https://mc-heads.net/avatar/{player}/24')
        html = photo_server._chat_msg_html(msg)
        self.assertIn('class="avatar"', html)
        self.assertIn('https://mc-heads.net/avatar/Steve/24', html)
        # 服务器公告 / 非法名字不加头像
        srv = dict(msg, kind='server', player='服务器')
        self.assertNotIn('class="avatar"', photo_server._chat_msg_html(srv))
        bad = dict(msg, player='<script>')
        self.assertNotIn('class="avatar"', photo_server._chat_msg_html(bad))

    def test_day_html_embeds_avatar_config(self):
        photo_server.configure_chat_avatars(True, 'https://example.test/{player}.png')
        msgs = [{'id': 1, 't': 1700000000, 'kind': 'player', 'player': 'Alex',
                 'tag': '', 'text': 'hi'}]
        page = photo_server.build_chat_day_html('2024-01-01', msgs).decode('utf-8')
        self.assertIn('__CHAT_AVATAR__', page)
        self.assertIn('https://example.test/Alex.png', page)
        self.assertIn('https://example.test/{player}.png', page)
        self.assertIn('im.className="avatar"', page)


class BotFeatureCommandTests(unittest.TestCase):
    def _controller(self):
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c._engine = SimpleNamespace(running=True,
                                    send=Mock(return_value=True),
                                    say=Mock(return_value=True))
        c._persist_config = Mock()
        c._bot_state_req = 0
        c._bot_state_pending = {}
        c._printer_running = False
        c._printer_last_progress = {}
        c._post_ui = Mock()
        c.send_chat = Mock()
        c._quiz_private = Mock()
        return c

    def test_autofish_chat_commands(self):
        c = self._controller()
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]开始自动钓鱼'))
        self.assertTrue(c.config.features.enabled('autofish'))
        sent = [call.args[0] for call in c._engine.send.call_args_list]
        self.assertTrue(any(x.get('type') == 'setFeatures' for x in sent))
        self.assertIn('已开启', c.send_chat.call_args.args[0])
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]关闭自动钓鱼'))
        self.assertFalse(c.config.features.enabled('autofish'))
        self.assertIn('已关闭', c.send_chat.call_args.args[0])
        self.assertFalse(c._maybe_bot_features('Alice', '[Bot]向前'))

    def test_coords_time_slime_reports(self):
        c = self._controller()
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]坐标'))
        req = c._bot_state_req
        call = c._engine.send.call_args.args[0]
        self.assertEqual(call['type'], 'reportState')
        self.assertEqual(call['reqId'], req)
        c._finish_bot_state(req, HudTests.STATE)
        text = c.send_chat.call_args.args[0]
        self.assertIn('主世界', text)
        self.assertIn('123.4', text)

        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]时间'))
        req = c._bot_state_req
        c._finish_bot_state(req, HudTests.STATE)
        text = c.send_chat.call_args.args[0]
        self.assertIn('6000', text)

        # 未配置种子 → 提示去配置
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]史莱姆区块'))
        req = c._bot_state_req
        c._finish_bot_state(req, HudTests.STATE)
        self.assertIn('世界种子', c.send_chat.call_args.args[0])

        # 配置种子 → 私聊汇报
        c.config.features.update('hud_slime', {'seed': '123456789', 'radius': 10})
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]史莱姆区块'))
        req = c._bot_state_req
        c._finish_bot_state(req, HudTests.STATE)
        self.assertTrue(c._quiz_private.called)
        self.assertIn('(0,1)', c._quiz_private.call_args.args[1].replace(' ', ''))

    def test_report_without_state_and_offline(self):
        c = self._controller()
        c._maybe_bot_features('Alice', '[Bot]坐标')
        req = c._bot_state_req
        c._finish_bot_state(req, None)
        self.assertIn('读不到', c.send_chat.call_args.args[0])

        c._engine.running = False
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]坐标'))
        self.assertIn('还没上线', c.send_chat.call_args.args[0])

    def test_start_printer_requires_file(self):
        c = self._controller()
        res = c.start_printer({'mode': 'print', 'file': ''})
        self.assertFalse(res['ok'])
        self.assertIn('投影文件', res['message'])
        res = c.start_printer({'mode': 'print', 'file': os.path.join(tempfile.gettempdir(),
                                                                    'no-such-file.litematic')})
        self.assertFalse(res['ok'])
        self.assertIn('找不到', res['message'])
        # 非 print 模式也必须有投影文件
        res = c.start_printer({'mode': 'mine', 'file': ''})
        self.assertFalse(res['ok'])

    def test_start_printer_print_mode_job(self):
        c = self._controller()
        palette = [_pal_entry('minecraft:air'), _pal_entry('minecraft:stone')]
        raw = _make_litematic((3, 1, 2), palette, lambda x, y, z: 1)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'demo.litematic')
            with open(path, 'wb') as fh:
                fh.write(raw)
            c.config.features.update('container_area', {
                'x1': 10, 'y1': 70, 'z1': 5, 'x2': 1, 'y2': 60, 'z2': -2,
                'containerType': 'barrel'})
            res = c.start_printer({'mode': 'print', 'file': path,
                                   'x': 10, 'y': 64, 'z': -5, 'rotation': 90,
                                   'iteration': 'right_left', 'askOnError': True})
            self.assertTrue(res['ok'], res)
            self.assertEqual(res['total'], 6)
            job = c._engine.send.call_args.args[0]['job']
            self.assertEqual(job['mode'], 'print')
            self.assertEqual(len(job['blocks']), 6)
            xs = {b['x'] for b in job['blocks']}
            # 3x1x2 旋转 90° → 2x1x3，x 占 2 格
            self.assertEqual(len(xs), 2)
            self.assertEqual(job['opts']['iteration'], 'right_left')
            self.assertIs(job['opts']['askOnError'], True)
            # 缺材料时去容器取：复用「容器区域」起止坐标（自动排大小序）与容器类型
            self.assertIs(job['opts']['fetchFromContainers'], True)
            self.assertEqual(job['opts']['containers'], {
                'min': {'x': 1, 'y': 60, 'z': -2},
                'max': {'x': 10, 'y': 70, 'z': 5},
                'type': 'barrel'})
            # 关掉开关后不再传容器区域（先模拟上一轮打印结束）
            c._printer_running = False
            res = c.start_printer({'mode': 'print', 'file': path,
                                   'fetchFromContainers': False})
            self.assertTrue(res['ok'], res)
            job2 = c._engine.send.call_args.args[0]['job']
            self.assertIs(job2['opts']['fetchFromContainers'], False)
            self.assertNotIn('containers', job2['opts'])

    def test_printer_events_post_ui(self):
        c = self._controller()
        c._process_bot_event = Controller._process_bot_event.__get__(c)
        posted = []
        c._post_ui = lambda ev: posted.append(ev)
        c._process_bot_event({'event': 'printerAsk', 'x': 1, 'y': 2, 'z': 3,
                              'name': 'stone', 'reason': 'no_item'})
        self.assertTrue(any(e.get('kind') == 'printerAsk' for e in posted))
        posted.clear()
        c._process_bot_event({'event': 'printerResult', 'ok': True, 'mode': 'print',
                              'done': 6, 'total': 6, 'message': '完成'})
        self.assertFalse(c._printer_running)
        self.assertTrue(any(e.get('kind') == 'printerResult' for e in posted))
        posted.clear()
        c._process_bot_event({'event': 'printerProgress', 'mode': 'fill', 'done': 3,
                              'total': 10, 'placed': 3, 'skipped': 0, 'missing': 0,
                              'failed': 0, 'current': {'x': 1, 'y': 2, 'z': 3}})
        self.assertTrue(c._printer_running)
        self.assertEqual(c._printer_last_progress['done'], 3)

    def test_start_printer_foot_opts_and_properties(self):
        c = self._controller()
        palette = [_pal_entry('minecraft:air'),
                   _pal_entry('minecraft:oak_stairs',
                              {'facing': 'north', 'half': 'bottom'})]
        raw = _make_litematic((2, 1, 1), palette, lambda x, y, z: 1)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'foot.litematic')
            with open(path, 'wb') as fh:
                fh.write(raw)
            res = c.start_printer({'mode': 'print', 'file': path,
                                   'footFill': True, 'footCoord': '4,65,4',
                                   'footBlock': 'dirt'})
            self.assertTrue(res['ok'], res)
            job = c._engine.send.call_args.args[0]['job']
            self.assertIs(job['opts']['footFill'], True)
            self.assertEqual(job['opts']['footCoord'], '4,65,4')
            self.assertEqual(job['opts']['footBlock'], 'dirt')
            self.assertTrue(all(b.get('properties', {}).get('facing') == 'north'
                                for b in job['blocks']))
            # 打印进行中：禁止重复启动
            res2 = c.start_printer({'mode': 'print', 'file': path})
            self.assertFalse(res2['ok'])
            self.assertIn('正在进行中', res2['message'])
            # 打印进行中：定时 /lobby 不发（避免把机器人传走）
            c._connected = True
            c._manual_disconnect = False
            c.config.reconnect.autoLobbyEnabled = True
            c.config.reconnect.autoLobbyIntervalSeconds = 1
            c._auto_lobby_at = 0
            c._engine.say.reset_mock()
            c._maybe_auto_lobby()
            self.assertFalse(c._engine.say.called)


if __name__ == '__main__':
    unittest.main()
