# -*- coding: utf-8 -*-
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from aafm_py.chatlog import ChatLogStore
from aafm_py.photo_server import PhotoServer, PHOTO_DIR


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
        cls.srv.start(host='127.0.0.1', port=0)
        cls.port = cls.srv._httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def _get(self, path):
        with urllib.request.urlopen('http://127.0.0.1:%d%s' % (self.port, path), timeout=5) as r:
            return r.status, r.read()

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


if __name__ == '__main__':
    unittest.main()
