# -*- coding: utf-8 -*-
"""聊天记录玩家头像（Chat Heads 方式）：从皮肤裁脸、叠外层、默认头像、HTTP 路由。"""
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from aafm_py import chat_heads, photo_server
from aafm_py.chatlog import ChatLogStore
from aafm_py.features import FeaturesConfig
from aafm_py.photo_server import PhotoServer


def _make_skin(face_rgba=(200, 30, 30, 255), hat_rgba=(0, 0, 255, 128),
               height=64, hat_pixel=None):
    """生成一张 64x{32,64} 的测试皮肤 PNG：脸部 8x8 全为 face_rgba，帽层只画一个像素。"""
    w, h = 64, height
    px = bytearray(w * h * 4)

    def put(x, y, rgba):
        i = (y * w + x) * 4
        px[i:i + 4] = bytes(rgba)

    for y in range(8, 16):
        for x in range(8, 16):
            put(x, y, face_rgba)
    hat_y = 40 if height >= 64 else 8
    if hat_pixel is None:
        hat_pixel = (40, 40)
    put(hat_pixel[0], hat_y + (hat_pixel[1] - hat_y), hat_rgba)
    return chat_heads._encode_png(w, h, bytes(px))


class RenderHeadTests(unittest.TestCase):
    def test_face_and_hat_layer_composited(self):
        skin = _make_skin(face_rgba=(200, 30, 30, 255), hat_rgba=(0, 0, 255, 128),
                          hat_pixel=(41, 41))
        png = chat_heads.render_head(skin)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        w, h, px = chat_heads._decode_png(png)
        self.assertEqual((w, h), (32, 32))
        # 没被帽层覆盖的像素（放大 4 倍后的 (0,0) 区块）就是脸的颜色
        self.assertEqual(tuple(px[0:4]), (200, 30, 30, 255))
        # 帽层像素 (41,41) → 脸内偏移 (1,1) → 放大后 (4,4) 开始
        i = (4 * 32 + 4) * 4
        r, g, b, a = px[i:i + 4]
        self.assertEqual(a, 255)
        self.assertGreater(b, 100)       # 混入蓝色
        self.assertLess(r, 150)          # 红色被蓝色稀释
        # 邻格（没被帽层覆盖）仍保持原色
        j = (0 * 32 + 4) * 4
        self.assertEqual(tuple(px[j:j + 4]), (200, 30, 30, 255))

    def test_transparent_hat_pixel_shows_face(self):
        skin = _make_skin(face_rgba=(10, 200, 10, 255), hat_rgba=(0, 0, 0, 0))
        w, h, px = chat_heads._decode_png(chat_heads.render_head(skin))
        self.assertEqual(tuple(px[0:4]), (10, 200, 10, 255))

    def test_legacy_64x32_skin_hat_offset(self):
        # 旧版 64x32 皮肤没有 40,40 那一层，外层在 (40,8)
        skin = _make_skin(face_rgba=(10, 10, 200, 255), hat_rgba=(250, 250, 0, 255),
                          height=32, hat_pixel=(40, 8))
        w, h, px = chat_heads._decode_png(chat_heads.render_head(skin))
        self.assertEqual(tuple(px[0:4]), (250, 250, 0, 255))

    def test_too_small_skin_rejected(self):
        tiny = chat_heads._encode_png(8, 8, bytes([0] * (8 * 8 * 4)))
        with self.assertRaises(ValueError):
            chat_heads.render_head(tiny)

    def test_default_head_is_png(self):
        png = chat_heads.default_head_png()
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        w, h, px = chat_heads._decode_png(png)
        self.assertEqual((w, h), (32, 32))
        self.assertEqual(len(px), 32 * 32 * 4)


class AvatarCacheTests(unittest.TestCase):
    def setUp(self):
        chat_heads.clear_cache()

    def tearDown(self):
        chat_heads.clear_cache()

    def test_unknown_skin_falls_back_to_default(self):
        with mock.patch.object(chat_heads, '_http_fetch',
                               side_effect=OSError('no network')):
            png = chat_heads.avatar_bytes('NoSuchPlayer')
        self.assertEqual(png, chat_heads.default_head_png())
        # 失败后短时间内不会重复打皮肤站
        with mock.patch.object(chat_heads, '_http_fetch') as m:
            chat_heads.avatar_bytes('NoSuchPlayer')
            m.assert_not_called()

    def test_invalid_name_returns_default(self):
        self.assertEqual(chat_heads.avatar_bytes('<script>'), chat_heads.default_head_png())
        self.assertEqual(chat_heads.avatar_bytes(''), chat_heads.default_head_png())

    def test_skin_resolved_and_cached(self):
        skin = _make_skin(face_rgba=(30, 30, 200, 255), hat_rgba=(0, 0, 0, 0))
        calls = []

        def fake_fetch(url, data=None, headers=None, timeout=6.0):
            calls.append(url)
            if url.endswith('/api/profiles/minecraft'):
                return b'[{"id":"95930c58d7de4ce2bc80abeb789115b4","name":"Alex"}]'
            if '/sessionserver/session/minecraft/profile/' in url:
                import base64
                import json
                tex = {'textures': {'SKIN': {'url': 'https://skin.test/a.png'}}}
                val = base64.b64encode(json.dumps(tex).encode()).decode()
                body = {'id': '95930c58d7de4ce2bc80abeb789115b4',
                        'name': 'Alex',
                        'properties': [{'name': 'textures', 'value': val}]}
                return json.dumps(body).encode()
            return skin

        with mock.patch.object(chat_heads, '_http_fetch', side_effect=fake_fetch):
            first = chat_heads.avatar_bytes('Alex')
            second = chat_heads.avatar_bytes('Alex')
        self.assertEqual(first, second)
        self.assertTrue(first.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(tuple(chat_heads._decode_png(first)[2][0:4]), (30, 30, 200, 255))
        # 只查了一次皮肤站（第二次走缓存）
        self.assertEqual(sum(1 for u in calls if u.endswith('/api/profiles/minecraft')), 1)

    def test_resolve_rejects_bad_username(self):
        self.assertEqual(chat_heads.resolve_skin_url('a b'), '')
        self.assertEqual(chat_heads.resolve_skin_url('名字'), '')


class ChatHeadsFeatureTests(unittest.TestCase):
    def test_default_enabled_but_can_be_turned_off(self):
        cfg = FeaturesConfig()
        self.assertTrue(cfg.enabled('chat_heads'))
        self.assertTrue(cfg.get('chat_heads')['enabled'])
        self.assertTrue(cfg.to_engine()['chat_heads']['enabled'])
        # 其它功能默认仍关闭
        self.assertFalse(cfg.enabled('autofish'))
        cfg.set_enabled('chat_heads', False)
        self.assertFalse(cfg.enabled('chat_heads'))
        self.assertFalse(cfg.to_engine()['chat_heads']['enabled'])

    def test_default_skin_api_param(self):
        cfg = FeaturesConfig()
        self.assertEqual(cfg.param('chat_heads', 'skin_api'),
                         'https://littleskin.cn/api/yggdrasil')
        self.assertEqual(cfg.param('chat_heads', 'url_template'), '')


class ChatAvatarRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.srv = PhotoServer()
        cls.srv.chat_log = ChatLogStore(Path(cls.tmp.name))
        cls.srv.start(host='127.0.0.1', port=0)
        cls.port = cls.srv._httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def tearDown(self):
        photo_server.configure_chat_avatars(False, '')

    def _get(self, path):
        with urllib.request.urlopen(
                'http://127.0.0.1:%d%s' % (self.port, path), timeout=5) as r:
            return r.status, r.read(), r.headers.get('Content-Type', '')

    def test_self_hosted_avatar_url_and_route(self):
        photo_server.configure_chat_avatars(True, '')
        msg = {'id': 1, 't': 1700000000, 'kind': 'player', 'player': 'Steve',
               'tag': '', 'text': 'hello'}
        html = photo_server._chat_msg_html(msg)
        self.assertIn('class="avatar"', html)
        self.assertIn('/chat/avatar/Steve.png', html)
        with mock.patch.object(chat_heads, 'avatar_bytes',
                               return_value=chat_heads.default_head_png()):
            status, body, ctype = self._get('/chat/avatar/Steve.png')
        self.assertEqual(status, 200)
        self.assertIn('image/png', ctype)
        self.assertTrue(body.startswith(b'\x89PNG\r\n\x1a\n'))

    def test_bad_avatar_name_is_404(self):
        photo_server.configure_chat_avatars(True, '')
        for bad in ('/chat/avatar/toolongname_1234567.png', '/chat/avatar/%E5%90%8D%E5%AD%97.png'):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._get(bad)
            self.assertEqual(ctx.exception.code, 404)

    def test_day_page_uses_self_hosted_avatar_by_default(self):
        photo_server.configure_chat_avatars(True, '')
        msgs = [{'id': 1, 't': 1700000000, 'kind': 'player', 'player': 'Alex',
                 'tag': '', 'text': 'hi'}]
        page = photo_server.build_chat_day_html('2024-01-01', msgs).decode('utf-8')
        self.assertIn('"/chat/avatar/"', page)
        self.assertIn('class="avatar"', page)


if __name__ == '__main__':
    unittest.main()
