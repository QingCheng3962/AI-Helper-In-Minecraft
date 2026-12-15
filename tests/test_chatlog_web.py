# -*- coding: utf-8 -*-
import json
import re
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from aafm_py.chatlog import ChatLogStore
from aafm_py.chat_review import ChatPendingStore
from aafm_py.photo_server import (PhotoServer, PHOTO_DIR, build_chat_day_html,
                                  parse_chat_log)


class ChatLogStoreTest(unittest.TestCase):
    def test_record_since_and_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ChatLogStore(Path(tmp), max_entries=100)
            a = store.record('player', 'Alice', 'hello')
            b = store.record('server', '', '§a服务器公告')
            self.assertEqual((a['id'], b['id']), (1, 2))
            self.assertEqual([m['id'] for m in store.since(0)], [1, 2])
            self.assertEqual([m['id'] for m in store.since(1)], [2])
            # 重新加载（按天 jsonl）
            store2 = ChatLogStore(Path(tmp), max_entries=100)
            self.assertEqual(store2.last_id, 2)
            self.assertEqual([m['text'] for m in store2.recent()], ['hello', '§a服务器公告'])
            self.assertTrue(any(True for _ in Path(tmp).glob('chat-*.jsonl')))

    def test_empty_text_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ChatLogStore(Path(tmp))
            self.assertIsNone(store.record('player', 'A', '   '))


class WebPagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.store = ChatLogStore(Path(cls.tmp.name))
        cls.store.record('player', 'Alice', 'hi')
        cls.store.record('server', '', 'welcome')
        cls.srv = PhotoServer()
        cls.srv.chat_log = cls.store
        cls.srv.chat_title = '测试聊天'
        cls.srv.chat_upload_enabled = True
        cls.srv.start(host='127.0.0.1', port=0)
        cls.port = cls.srv._httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def _get(self, path):
        with urllib.request.urlopen('http://127.0.0.1:%d%s' % (self.port, path), timeout=5) as r:
            return r.status, r.read()

    def _post_log(self, text: str, date: str = ''):
        boundary = '----aafmtest'
        parts = []
        if date:
            parts.append('--%s\r\nContent-Disposition: form-data; name="date"\r\n\r\n%s\r\n'
                         % (boundary, date))
        parts.append('--%s\r\nContent-Disposition: form-data; name="log"; filename="chat.txt"\r\n'
                     'Content-Type: text/plain\r\n\r\n%s\r\n' % (boundary, text))
        body = ('\r\n'.join(parts) + '--%s--\r\n' % boundary).encode('utf-8')
        req = urllib.request.Request(
            'http://127.0.0.1:%d/chat/upload' % self.port, data=body, method='POST',
            headers={'Content-Type': 'multipart/form-data; boundary=%s' % boundary})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                return r.status, json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode('utf-8'))

    def test_upload_button_and_import(self):
        day = self.store.dates()[0]['date']
        status, body = self._get('/chat')
        self.assertIn('上传日志', body.decode('utf-8'))
        status, body = self._get('/chat/' + day)
        page = body.decode('utf-8')
        self.assertIn('上传日志', page)
        self.assertIn('2 MB', page)  # 单文件上限提示

        text = ('[12:34:56] <Steve> 我是补传的发言\n'
                '[12:35:10] Alex: 这条也补\n'
                '[12:36:00] [Server] 服务器重启通知\n'
                '这一行没有时间戳，应该被忽略\n')
        self.srv._upload_last.clear()
        status, data = self._post_log(text, day)
        self.assertEqual(status, 200)
        self.assertTrue(data['ok'])
        self.assertEqual(data['added'], 3)

        status, body = self._get('/chat/' + day)
        page = body.decode('utf-8')
        self.assertIn('我是补传的发言', page)
        self.assertIn('服务器重启通知', page)
        self.assertNotIn('应该被忽略', page)

        # 再传一次同样的内容：全部按重复跳过，不会写两遍
        self.srv._upload_last.clear()
        status, data = self._post_log(text, day)
        self.assertEqual(data['added'], 0)
        self.assertEqual(data['skipped'], 3)

    def test_upload_hidden_and_rejected_when_disabled(self):
        day = self.store.dates()[0]['date']
        self.srv.chat_upload_enabled = False
        self.srv.chat_upload_policy = None
        try:
            status, body = self._get('/chat/' + day)
            self.assertNotIn('上传日志', body.decode('utf-8'))
            self.srv._upload_last.clear()
            status, data = self._post_log('[12:00:00] <Bob> x', day)
            self.assertEqual(status, 403)
            self.assertFalse(data['ok'])
        finally:
            self.srv.chat_upload_enabled = True

    def test_chat_index_and_day_page(self):
        status, body = self._get('/chat')
        self.assertEqual(status, 200)
        page = body.decode('utf-8')
        self.assertIn('测试聊天', page)
        self.assertIn('2026', page)  # 日期列表
        day = self.store.dates()[0]['date']
        status, body = self._get('/chat/' + day)
        self.assertEqual(status, 200)
        page = body.decode('utf-8')
        self.assertIn('hi', page)
        # v0.3.10 起单日页面是「玩家 + 服务器公告」合并单列表
        self.assertIn('welcome', page)
        # 服务器消息统一显示成 Server，玩家显示自己名字，都在同一行
        self.assertIn('<span class="name">Server</span>', page)
        self.assertIn('<span class="name">Alice</span>', page)
        self.assertIn('kind-server', page)
        data = json.loads(self._get('/chat/data?since=0')[1].decode('utf-8'))
        self.assertEqual([m['text'] for m in data['messages']], ['hi', 'welcome'])

    def test_invalid_chat_date_rejected(self):
        # date 会拼进文件名/响应头，必须只接受 YYYY-MM-DD
        import urllib.error
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get('/chat/2026-1-1')
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get('/chat/download?date=..%2F..%2Fx')
        self.assertEqual(ctx.exception.code, 400)
        self.assertEqual(self.store.messages_for_date('../../config'), [])

    def test_pic_page_and_numbered_file(self):
        name = 'unit_pic_test.png'
        full = Path(PHOTO_DIR) / name
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(b'\x89PNG\r\n\x1a\nFAKE')
        try:
            self.srv._images.append({'name': name, 'time': 1})
            self.srv._pic_seq = max(self.srv._pic_numbers, default=0) + 1
            self.srv._pic_numbers[self.srv._pic_seq] = name
            num = self.srv._pic_seq
            status, body = self._get('/pic')
            self.assertEqual(status, 200)
            self.assertIn(self.srv.pic_name_by_number(str(num)).encode(), body)
            status, body = self._get('/pic/%d.png' % num)
            self.assertEqual(status, 200)
            self.assertTrue(body.startswith(b'\x89PNG'))
            import urllib.error
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._get('/pic/9999.png')
            self.assertEqual(ctx.exception.code, 404)
        finally:
            try:
                full.unlink()
            except OSError:
                pass


class ParseChatLogTest(unittest.TestCase):
    def test_mc_html_hex_and_legacy_x(self):
        from aafm_py.photo_server import _mc_html
        html = _mc_html('&#a39c8f甲&r乙&x&a&3&9&c&8&f丙')
        self.assertIn('color:#a39c8f', html)
        self.assertIn('>甲</span>', html)
        self.assertIn('>乙', html)
        self.assertIn('color:#a39c8f', html)
        self.assertIn('>丙</span>', html)
        self.assertNotIn('&#', html)
        self.assertNotIn('&x', html)

    def test_common_formats(self):
        items = parse_chat_log(
            '[12:00:01] <Steve> 你好\n'
            '[2026-12-11 12:00:02] Alex: 在的\n'
            '[12:00:03] [Server] 服务器公告\n'
            '[12:00:04] [Server thread/INFO]: <Steve> 带线程前缀\n'
            '没有时间戳的行\n'
            '[不合法时间] <x> y\n', date_hint='2026-12-13')
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0]['kind'], 'player')
        self.assertEqual(items[0]['player'], 'Steve')
        self.assertEqual(items[0]['text'], '你好')
        self.assertEqual(items[1]['player'], 'Alex')
        self.assertEqual(items[2]['kind'], 'server')
        self.assertEqual(items[2]['player'], '')
        self.assertEqual(items[2]['text'], '服务器公告')
        self.assertEqual(items[3]['text'], '带线程前缀')
        self.assertEqual(time.strftime('%Y-%m-%d', time.localtime(items[1]['t'])), '2026-12-11')

    def test_color_codes_kept(self):
        items = parse_chat_log('[12:00:00] <Steve> §a绿色文本', '2026-12-13')
        self.assertEqual(items[0]['text'], '§a绿色文本')

    def test_hex_color_codes_kept(self):
        items = parse_chat_log('[12:00:00] <Steve> &#a39c8f十六进制文本', '2026-12-13')
        self.assertEqual(items[0]['text'], '&#a39c8f十六进制文本')
        page = build_chat_day_html('2026-12-13', [{
            'id': 1, 'kind': 'player', 'player': 'Steve',
            'text': '&#a39c8f十六进制文本&r普通', 't': 1.0,
        }]).decode('utf-8')
        self.assertIn('color:#a39c8f', page)
        self.assertIn('十六进制文本', page)
        self.assertIn('普通', page)

    def test_fabric_client_log(self):
        """真实客户端日志：行首带 [Render thread/INFO]，聊天行再套 [CHAT] 与服务器时间。"""
        log = '\n'.join([
            '[23:30:00] [Render thread/INFO]: [CHAT] §b[23:30:00] §r<Steve> 有人吗',
            '[23:30:10] [Render thread/INFO]: [CHAT] §b[23:30:10] §rAlex: 在的',
            '[23:30:30] [Render thread/INFO]: [CHAT] §b[23:30:30] §r[Replay Mod] 开始录制',
            '[23:30:31] [main/INFO]: Sodium: [0.8.7+mc1.21.11], Iris: [1.10.7+mc1.21.11]',
            '[23:30:32] [Render thread/INFO]: Homepage: https://m.zplu.cc',
            '[23:30:33] [Render thread/INFO]: Created: 512x256x0 minecraft:textures/atlas/particles.png-atlas',
            '[23:30:36] [Render thread/INFO]: [CHAT] §b[23:30:36] §r',
        ])
        players = parse_chat_log(log, '2026-12-11')
        self.assertEqual([i['player'] for i in players], ['Steve', 'Alex'])
        self.assertEqual([i['text'] for i in players], ['有人吗', '在的'])
        both = parse_chat_log(log, '2026-12-11', include_server=True)
        self.assertEqual(len(both), 3)          # 模组/显卡/贴图集日志不算聊天
        self.assertEqual(both[2]['kind'], 'server')
        self.assertEqual(both[2]['text'], '[Replay Mod] 开始录制')
        # 纯装饰行（只有 [CHAT] + 服务器时间）不上记录
        self.assertNotIn('', [i['text'] for i in both])

    def test_midnight_rollover(self):
        items = parse_chat_log('[23:59:00] <Steve> 睡前\n[00:01:00] <Alex> 早上好', '2026-12-11')
        self.assertEqual(time.strftime('%Y-%m-%d', time.localtime(items[1]['t'])), '2026-12-12')
        self.assertLess(items[0]['t'], items[1]['t'])

    def test_upload_size_limit_is_2mb(self):
        from aafm_py.photo_server import PhotoServer as _PS
        srv = _PS()
        self.assertEqual(srv.chat_upload_settings(), (True, 2 * 1024 * 1024))
        srv.chat_upload_policy = lambda: (False, 2048 * 1024)
        self.assertEqual(srv.chat_upload_settings(), (False, 2 * 1024 * 1024))

    def test_server_hit_words(self):
        """服务器公告靠命中词识别：玩家发言不需要命中，广播要命中才收。"""
        log = '\n'.join([
            '[23:40:00] [Render thread/INFO]: [CHAT] §b[23:40:00] §r<Steve> 随便说一句',
            '[23:40:05] [Render thread/INFO]: [CHAT] §b[23:40:05] §r[权力宝石] 你获得了 1 颗宝石',
            '[23:40:06] [Render thread/INFO]: [CHAT] §b[23:40:06] §r[教育部] 今日题目已更新',
            '[23:40:07] [Render thread/INFO]: [CHAT] §b[23:40:07] §r[+] Alex',
            '[23:40:08] [Render thread/INFO]: [CHAT] §b[23:40:08] §r[-] Bob',
            '[23:40:09] [Render thread/INFO]: [CHAT] §b[23:40:09] §r[Server] 服务器将在 5 分钟后重启',
            '[23:40:10] [Render thread/INFO]: [CHAT] §b[23:40:10] §rSteve joined the game',
            '[23:40:11] [Render thread/INFO]: [CHAT] §b[23:40:11] §r[Replay Mod] 开始录制',
        ])
        items = parse_chat_log(log, '2026-12-11')
        kinds = [(i['kind'], i['text']) for i in items]
        # 玩家发言不需要命中词；命中词里的广播都算服务器；没命中的插件提示被丢掉
        self.assertEqual(items[0]['kind'], 'player')
        self.assertEqual(items[0]['player'], 'Steve')
        self.assertEqual(len(items), 7)
        self.assertTrue(all(k == 'server' for k, _ in kinds[1:]))
        self.assertEqual(items[1]['text'], '[权力宝石] 你获得了 1 颗宝石')
        self.assertIn('joined the game', items[6]['text'])
        self.assertNotIn('[Replay Mod] 开始录制', [text for _, text in kinds])

    def test_custom_server_words(self):
        items = parse_chat_log('[12:00:00] [CHAT] [公告] 关服维护', '2026-12-13',
                               server_words=['[公告]'])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['kind'], 'server')

    def test_cross_day_upload_days(self):
        items = parse_chat_log('[23:59:00] <Steve> 睡前一句\n[00:02:00] <Steve> 第二天了',
                               '2026-12-11')
        self.assertEqual(len(items), 2)
        days = sorted({time.strftime('%Y-%m-%d', time.localtime(i['t'])) for i in items})
        self.assertEqual(days, ['2026-12-11', '2026-12-12'])


class StudioTest(unittest.TestCase):
    """/chat/studio：登录、待审、通过/拒绝，全部后端校验。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.store = ChatLogStore(Path(cls.tmp.name) / 'data')
        cls.pending = ChatPendingStore(Path(cls.tmp.name) / 'pending')
        cls.srv = PhotoServer()
        cls.srv.chat_log = cls.store
        cls.srv.chat_upload_enabled = True
        cls.srv.chat_upload_policy = None
        cls.srv._pending_store = cls.pending
        cls.srv.studio_credentials_override = ('admin', 's3cret')
        cls.srv.chat_review_policy = lambda: True
        cls.srv.chat_server_words_policy = None
        cls.srv.start(host='127.0.0.1', port=0)
        cls.port = cls.srv._httpd.server_address[1]
        cls.base = 'http://127.0.0.1:%d' % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def _open(self):
        import http.cookiejar
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)), jar

    def _post(self, opener, path, data):
        body = urllib.parse.urlencode(data).encode('utf-8')
        req = urllib.request.Request(self.base + path, data=body, method='POST',
                                     headers={'Content-Type': 'application/x-www-form-urlencoded'})
        try:
            with opener.open(req, timeout=8) as r:
                return r.status, r.read().decode('utf-8')
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode('utf-8')

    def _upload(self, text, date='2026-12-11'):
        boundary = '----studio'
        body = ('--%s\r\nContent-Disposition: form-data; name="date"\r\n\r\n%s\r\n'
                '--%s\r\nContent-Disposition: form-data; name="log"; filename="a.log"\r\n'
                'Content-Type: text/plain\r\n\r\n%s\r\n--%s--\r\n'
                % (boundary, date, boundary, text, boundary)).encode('utf-8')
        req = urllib.request.Request(self.base + '/chat/upload', data=body, method='POST',
                                     headers={'Content-Type': 'multipart/form-data; boundary=%s' % boundary})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode('utf-8'))

    def test_login_required_and_wrong_password(self):
        opener, _ = self._open()
        with urllib.request.urlopen(self.base + '/chat/studio', timeout=5) as r:
            page = r.read().decode('utf-8')
        self.assertIn('管理登录', page)
        status, _ = self._post(opener, '/chat/studio/login',
                               {'user': 'admin', 'password': 'bad'})
        self.assertEqual(status, 401)
        status, page = self._post(opener, '/chat/studio/approve', {'id': 'x', 'csrf': 'x'})
        self.assertEqual(status, 401)     # 没登录直接操作被挡

    def test_review_flow_approve(self):
        opener, jar = self._open()
        status, _ = self._post(opener, '/chat/studio/login',
                               {'user': 'admin', 'password': 's3cret'})
        self.assertEqual(status, 200)
        self.assertTrue(any(c.name == 'aafm_studio' for c in jar))

        self.srv._upload_last.clear()
        data = self._upload('[12:00:00] <Steve> 审核前不该出现\n'
                            '[12:00:05] [权力宝石] 广播测试')
        self.assertTrue(data['ok'])
        self.assertTrue(data.get('pending'))
        pending_id = data['pending_id']
        self.assertEqual(self.store.messages_for_date('2026-12-11'), [])
        self.assertEqual(self.pending.count(), 1)

        with opener.open(self.base + '/chat/studio', timeout=8) as r:
            page = r.read().decode('utf-8')
        self.assertIn('审核前不该出现', page)
        self.assertIn(pending_id, page)
        # CSRF 令牌从页面里取（服务端签发）
        m = re.search(r'name="csrf" value="([0-9a-f]{32})"', page)
        self.assertIsNotNone(m)
        csrf = m.group(1)
        status, _ = self._post(opener, '/chat/studio/approve',
                               {'id': pending_id, 'csrf': 'deadbeef'})
        self.assertEqual(status, 403)          # 令牌不对不许通过
        status, page = self._post(opener, '/chat/studio/approve',
                                  {'id': pending_id, 'csrf': csrf})
        self.assertEqual(status, 200)
        self.assertIn('已通过并入库 2 条', page)
        msgs = self.store.messages_for_date('2026-12-11')
        self.assertEqual([m['text'] for m in msgs], ['审核前不该出现', '[权力宝石] 广播测试'])
        self.assertEqual(self.pending.count(), 0)

    def test_review_flow_reject(self):
        self.srv._upload_last.clear()
        data = self._upload('[13:00:00] <Bob> 假的记录')
        pending_id = data['pending_id']
        opener, jar = self._open()
        self._post(opener, '/chat/studio/login', {'user': 'admin', 'password': 's3cret'})
        with opener.open(self.base + '/chat/studio', timeout=8) as r:
            page = r.read().decode('utf-8')
        csrf = re.search(r'name="csrf" value="([0-9a-f]{32})"', page).group(1)
        status, page = self._post(opener, '/chat/studio/reject',
                                  {'id': pending_id, 'csrf': csrf})
        self.assertEqual(status, 200)
        self.assertIn('已拒绝', page)
        self.assertEqual(self.pending.count(), 0)
        self.assertEqual(self.store.messages_for_date('2026-12-11')
                         .__len__() >= 0, True)
        self.assertNotIn('假的记录',
                         [m['text'] for m in self.store.messages_for_date('2026-12-11')])

    def test_review_off_records_directly(self):
        self.srv.chat_review_policy = lambda: False
        try:
            self.srv._upload_last.clear()
            data = self._upload('[14:00:00] <Cara> 直接入库')
            self.assertTrue(data['ok'])
            self.assertFalse(data.get('pending'))
            self.assertEqual(data['added'], 1)
            self.assertIn('直接入库',
                          [m['text'] for m in self.store.messages_for_date('2026-12-11')])
        finally:
            self.srv.chat_review_policy = lambda: True


if __name__ == '__main__':
    unittest.main()
