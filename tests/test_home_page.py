# -*- coding: utf-8 -*-
"""内置 HTTP 服务的首页 /（入口页）与统一素雅风格。"""
import tempfile
import unittest
import urllib.request
from pathlib import Path

from aafm_py.chatlog import ChatLogStore
from aafm_py.photo_server import (PhotoServer, build_chat_day_html,
                                  build_chat_index_html, build_pic_html,
                                  home_page_bytes)


class HomePageTest(unittest.TestCase):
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

    def test_home_page_served(self):
        for path in ('/', '/home', '/home/', '/home.html', '/index.html'):
            status, body, ctype = self._get(path)
            self.assertEqual(status, 200)
            self.assertIn('text/html', ctype)
            self.assertIn('AI Helper In Minecraft', body)
            self.assertIn('href="/wiki"', body)
            self.assertIn('href="/chat"', body)
            self.assertIn('href="/pic"', body)

    def test_home_is_self_contained(self):
        body = home_page_bytes().decode('utf-8')
        self.assertNotIn('<link rel="stylesheet"', body)
        self.assertNotIn('src="http', body)
        self.assertIn('<style>', body)
        # 与 /wiki 同一套素雅浅色变量
        self.assertIn('--page:#ffffff', body)
        self.assertIn('--link:#3366cc', body)

    def test_wiki_links_home_and_pic(self):
        status, body, _ = self._get('/wiki')
        self.assertEqual(status, 200)
        self.assertIn('href="/"', body)
        self.assertIn('href="/pic"', body)

    def test_chat_page_uses_light_theme_and_nav(self):
        status, body, _ = self._get('/chat')
        self.assertEqual(status, 200)
        self.assertIn('href="/"', body)
        self.assertIn('href="/wiki"', body)
        self.assertIn('href="/pic"', body)
        self.assertIn('--page:#ffffff', body)
        self.assertNotIn('radial-gradient', body)
        self.assertNotIn('--bg:#05060b', body)

    def test_chat_day_page_light_style(self):
        page = build_chat_day_html('2024-01-01', [{
            'id': 1, 't': 1700000000, 'kind': 'player', 'player': 'Alex',
            'tag': '', 'text': 'hi'}]).decode('utf-8')
        self.assertNotIn('radial-gradient', page)
        self.assertIn('href="/"', page)
        self.assertIn('class="msg kind-player"', page)

    def test_chat_index_light_style(self):
        page = build_chat_index_html([{'date': '2024-01-01', 'count': 2}]).decode('utf-8')
        self.assertNotIn('radial-gradient', page)
        self.assertIn('href="/"', page)
        self.assertIn('/chat/2024-01-01', page)

    def test_pic_page_uses_light_theme_and_nav(self):
        status, body, _ = self._get('/pic')
        self.assertEqual(status, 200)
        self.assertIn('href="/"', body)
        self.assertIn('href="/wiki"', body)
        self.assertIn('href="/chat"', body)
        self.assertIn('--page:#fff', body)
        self.assertNotIn('radial-gradient', body)
        page = build_pic_html([{'number': 3, 'name': 'a.png', 'ext': '.png'}]).decode('utf-8')
        self.assertIn('/pic/3.png', page)
        self.assertIn('href="/"', page)

    def test_b_side_qq_style_is_light(self):
        css = (Path(__file__).resolve().parent.parent
               / 'other_qq_pic_sent' / 'web' / 'static' / 'style.css').read_text(encoding='utf-8')
        self.assertIn('--page: #ffffff', css)
        self.assertNotIn('color-scheme: dark', css)


if __name__ == '__main__':
    unittest.main()
