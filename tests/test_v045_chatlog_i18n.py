# -*- coding: utf-8 -*-
"""聊天记录页：加入/离开/死亡/成就等系统消息强制收录（无视服务器命中词过滤）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from aafm_py.chatlog import ChatLogStore
from aafm_py.config import AppConfig
from aafm_py.controller import Controller


class ChatForceRecordTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.tmp = self.folder.name
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c.config.chatlog.enabled = True
        c.config.chatlog.serverKeywordOnly = True
        c.config.chatlog.serverKeywords = ['[Server]']
        c.chat_log = ChatLogStore(os.path.join(self.tmp, 'chat'), max_entries=1000)
        c._chat_dedupe = {}
        c._post_ui = Mock()
        c._check_reconnect_triggers = Mock()
        c._engine = SimpleNamespace(running=True)
        c.ai_player = None
        self.ctrl = c

    def tearDown(self):
        self.folder.cleanup()

    def texts(self):
        return [m['text'] for m in self.ctrl.chat_log.recent(50)]

    def test_force_record_ignores_keyword_filter(self):
        # 普通服务器消息（非命中词）被 keywordOnly 过滤
        self.ctrl._record_chat('server', '服务器', 'Steve加入了游戏')
        self.assertEqual(self.texts(), [])
        # 加入/离开/死亡/成就消息由机器人打上 forceChatLog，强制收录
        self.ctrl._process_bot_event({
            'event': 'serverMessage', 'raw': 'Steve加入了游戏',
            'formatted': 'Steve加入了游戏', 'forceChatLog': True})
        self.ctrl._process_bot_event({
            'event': 'serverMessage', 'raw': 'Steve被僵尸杀死了',
            'formatted': 'Steve被僵尸杀死了', 'forceChatLog': True})
        self.ctrl._process_bot_event({
            'event': 'serverMessage', 'raw': 'Steve取得了进度石器时代',
            'formatted': 'Steve取得了进度石器时代', 'forceChatLog': True})
        self.assertEqual(self.texts(), ['Steve加入了游戏', 'Steve被僵尸杀死了', 'Steve取得了进度石器时代'])
        kinds = {(m['kind'], m['player']) for m in self.ctrl.chat_log.recent(10)}
        self.assertEqual(kinds, {('server', '服务器')})

    def test_force_record_dedupes_repeated_presence_text(self):
        for _ in range(2):
            self.ctrl._record_chat('server', '服务器', 'Alex退出了游戏', force=True)
        self.assertEqual(self.texts(), ['Alex退出了游戏'])


if __name__ == '__main__':
    unittest.main()
