# -*- coding: utf-8 -*-
"""QQ 群「睡觉」彩蛋回归测试。"""
from __future__ import annotations

import base64
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aafm_py.config import AppConfig
from aafm_py.controller import Controller


class _FakeQq:
    def __init__(self):
        self.sent = []
        self.running = True

    def send_group(self, group_id, text, segments=None):
        self.sent.append({'group': str(group_id), 'text': str(text),
                          'segments': segments})
        return True


class SleepMemeTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.img = os.path.join(self.folder.name, 'wakeup.jpg')
        with open(self.img, 'wb') as f:
            f.write(b'\xff\xd8fake-jpeg-data')

    def tearDown(self):
        self.folder.cleanup()

    def make_controller(self):
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c.config.qq.sleepMemeReplyImage = self.img
        c.config.qq.sleepMemeCooldownSeconds = 0
        c.config.qq.qqToMcEnabled = False
        c._qq = _FakeQq()
        c.events = []
        c._post_ui = lambda ev: c.events.append(ev)
        c._handle_qq_command = lambda ev: False
        return c

    @staticmethod
    def msg(content, group='470579814'):
        return {'content': content, 'groupId': group, 'sender': 'Alice',
                'senderId': '12345'}

    def test_text_keyword_sends_image_segment(self):
        c = self.make_controller()
        c._relay_qq_message(self.msg('我先睡觉了'))
        self.assertEqual(len(c._qq.sent), 1)
        item = c._qq.sent[0]
        self.assertEqual(item['group'], '470579814')
        self.assertIsNone(item['text'] or None)
        segs = item['segments']
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0]['type'], 'image')
        data = segs[0]['data']['file']
        self.assertTrue(data.startswith('base64://'))
        self.assertEqual(base64.b64decode(data[len('base64://'):]),
                         b'\xff\xd8fake-jpeg-data')
        self.assertTrue(any('QQ彩蛋' in e.get('message', '') for e in c.events))

    def test_classic_face_and_sticker_summary_trigger(self):
        c = self.make_controller()
        ev = self.msg('\ue000')
        ev['stickers'] = [{'type': 'face', 'id': '8'}]
        self.assertTrue(c._maybe_sleep_meme_reply(ev))
        self.assertEqual(len(c._qq.sent), 1)

        c2 = self.make_controller()
        ev2 = self.msg('')
        ev2['stickers'] = [{'type': 'mface', 'summary': '[睡觉]'}]
        self.assertTrue(c2._maybe_sleep_meme_reply(ev2))
        self.assertEqual(len(c2._qq.sent), 1)

    def test_image_without_text_uses_ocr(self):
        c = self.make_controller()
        ev = self.msg('\ue000')
        ev['images'] = [[{'type': 'path', 'value': self.img}]]
        with patch('aafm_py.ocr.ocr_bytes', return_value='好 困 啊 想 睡 觉'):
            c._sleep_meme_ocr_worker(ev, '470579814', c._sleep_keyword_list())
        self.assertEqual(len(c._qq.sent), 1)
        self.assertTrue(any('表情包文字' in e.get('message', '') for e in c.events))

    def test_image_without_sleep_text_does_not_send(self):
        c = self.make_controller()
        ev = self.msg('\ue000')
        ev['images'] = [[{'type': 'path', 'value': self.img}]]
        with patch('aafm_py.ocr.ocr_bytes', return_value='今天 吃 什么'):
            c._sleep_meme_ocr_worker(ev, '470579814', c._sleep_keyword_list())
        self.assertEqual(c._qq.sent, [])

    def test_cooldown_and_disable(self):
        c = self.make_controller()
        c.config.qq.sleepMemeCooldownSeconds = 60
        self.assertTrue(c._maybe_sleep_meme_reply(self.msg('睡觉')))
        self.assertFalse(c._maybe_sleep_meme_reply(self.msg('睡觉')))
        self.assertEqual(len(c._qq.sent), 1)

        c2 = self.make_controller()
        c2.config.qq.sleepMemeEnabled = False
        self.assertFalse(c2._maybe_sleep_meme_reply(self.msg('睡觉')))
        self.assertEqual(c2._qq.sent, [])

    def test_config_defaults_and_validate(self):
        cfg = AppConfig()
        self.assertTrue(cfg.qq.sleepMemeEnabled)
        self.assertIn('睡觉', cfg.qq.sleepMemeKeywords)
        self.assertIn('assets/', cfg.qq.sleepMemeReplyImage)
        cfg.qq.sleepMemeKeywords = ''
        cfg.qq.sleepMemeReplyImage = ''
        cfg.qq.sleepMemeFaces = None
        cfg.qq.sleepMemeCooldownSeconds = -5
        cfg.qq.validate()
        self.assertIn('睡觉', cfg.qq.sleepMemeKeywords)
        self.assertTrue(cfg.qq.sleepMemeReplyImage.endswith('.jpg'))
        self.assertEqual(cfg.qq.sleepMemeFaces, '8,25,47')
        self.assertEqual(cfg.qq.sleepMemeCooldownSeconds, 0)


if __name__ == '__main__':
    unittest.main()
