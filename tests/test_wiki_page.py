# -*- coding: utf-8 -*-
"""内置 HTTP 服务的 /wiki 使用百科页（静态单页）。"""
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from aafm_py.chatlog import ChatLogStore
from aafm_py.photo_server import PhotoServer, wiki_page_bytes


class WikiPageTest(unittest.TestCase):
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

    def _get(self, path):
        with urllib.request.urlopen('http://127.0.0.1:%d%s' % (self.port, path), timeout=5) as r:
            return r.status, r.read().decode('utf-8'), r.headers.get('Content-Type', '')

    def test_wiki_page_served(self):
        for path in ('/wiki', '/wiki/', '/wiki.html'):
            status, body, ctype = self._get(path)
            self.assertEqual(status, 200)
            self.assertIn('text/html', ctype)
            self.assertIn('使用百科', body)
            self.assertIn('id="player"', body)
            self.assertIn('id="owner"', body)
            self.assertIn('id="config"', body)

    def test_wiki_is_self_contained(self):
        body = wiki_page_bytes().decode('utf-8')
        # 单文件：不引用外部 css / js / 字体
        self.assertNotIn('<link rel="stylesheet"', body)
        self.assertNotIn('src="http', body)
        self.assertIn('<style>', body)
        self.assertIn('<script>', body)

    def test_wiki_unknown_path_still_404(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get('/wiki/whatever')
        self.assertEqual(ctx.exception.code, 404)

    def test_chat_page_links_wiki(self):
        status, body, _ = self._get('/chat')
        self.assertEqual(status, 200)
        self.assertIn('href="/wiki"', body)


if __name__ == '__main__':
    unittest.main()
