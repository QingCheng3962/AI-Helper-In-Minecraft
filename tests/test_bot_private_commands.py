# -*- coding: utf-8 -*-
"""/msg、/tell 私聊触发 [Bot] 功能（并私聊回复），但不触发 AI 对话。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from aafm_py.config import AppConfig
from aafm_py.controller import Controller


STATE = {
    'dimension': 'minecraft:overworld', 'x': 123.4, 'y': 64.0, 'z': -56.7,
    'facing': 'north', 'yaw': 180.0, 'day': 3, 'timeOfDay': 6000,
    'phase': '白天', 'daytime': '06:00', 'isDay': True, 'now': '2026-12-18 22:00:00',
    'seed': 123456789,
}


class PrivateBotCommandTests(unittest.TestCase):
    def _controller(self):
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c._engine = SimpleNamespace(running=True,
                                    send=Mock(return_value=True),
                                    say=Mock(return_value=True))
        c._persist_config = Mock()
        c._bot_state_req = 0
        c._bot_state_pending = {}
        c._post_ui = Mock()
        c.send_chat = Mock()
        c._quiz_private = Mock()
        return c

    def test_reply_to_routes_by_channel(self):
        c = self._controller()
        c._reply_to('Alice', 'hi', private=True)
        c._quiz_private.assert_called_once_with('Alice', 'hi')
        c.send_chat.assert_not_called()
        c._reply_to('Alice', 'hi', private=False)
        c.send_chat.assert_called_once_with('hi')

    def test_private_coords_reports_privately(self):
        c = self._controller()
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]坐标', '', private=True))
        req = c._bot_state_req
        self.assertTrue(c._bot_state_pending[req]['private'])
        c._finish_bot_state(req, STATE)
        c.send_chat.assert_not_called()
        c._quiz_private.assert_called_once()
        self.assertEqual(c._quiz_private.call_args.args[0], 'Alice')
        self.assertIn('主世界', c._quiz_private.call_args.args[1])
        self.assertIn('123.4', c._quiz_private.call_args.args[1])

    def test_public_coords_still_public(self):
        c = self._controller()
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]坐标'))
        req = c._bot_state_req
        self.assertFalse(c._bot_state_pending[req]['private'])
        c._finish_bot_state(req, STATE)
        c._quiz_private.assert_not_called()
        self.assertIn('主世界', c.send_chat.call_args.args[0])

    def test_sentq_prefix_same_as_bot(self):
        """客户端 Mod 的 [SentQ]xxxx 发送框与服务端 [Bot]xxxx 等价。"""
        c = self._controller()
        self.assertTrue(c._maybe_bot_features('Alice', '[SentQ]坐标', '', private=True))
        req = c._bot_state_req
        self.assertTrue(c._bot_state_pending[req]['private'])
        self.assertTrue(c._maybe_bot_movement('Alice', '[SentQ]向前', '', private=True))
        c.send_chat.assert_not_called()
        self.assertIn('向', c._quiz_private.call_args.args[1])

    def test_private_autofish_and_movement_reply_privately(self):
        c = self._controller()
        self.assertTrue(c._maybe_bot_features('Alice', '[Bot]开始自动钓鱼', '', private=True))
        self.assertTrue(c.config.features.enabled('autofish'))
        c.send_chat.assert_not_called()
        self.assertIn('已开启', c._quiz_private.call_args.args[1])

        c._quiz_private.reset_mock()
        self.assertTrue(c._maybe_bot_movement('Alice', '[Bot]向前', '', private=True))
        c.send_chat.assert_not_called()
        self.assertIn('向', c._quiz_private.call_args.args[1])
        self.assertIn('前走', c._quiz_private.call_args.args[1])

    def test_private_end_to_end_skips_ai_chat(self):
        c = self._controller()
        c._process_bot_event = Controller._process_bot_event.__get__(c)
        c._queue_mc_receipt = Mock()
        c._maybe_bot_literal = Mock(return_value=False)
        c._maybe_bot_movement = Mock(return_value=False)
        c._maybe_bot_features = Mock(return_value=False)
        c._maybe_bot_command = Mock(return_value=False)
        c._maybe_quiz_chat = Mock(return_value=False)
        c.ai_player = Mock()
        # 私聊 [Bot]xxx：各功能处理器都不认，也绝不能再进 AI 对话
        c._process_bot_event({'event': 'chat', 'player': 'Alice',
                              'content': '[Bot]随便聊聊', 'isPrivate': True})
        c._maybe_bot_literal.assert_called_once()
        self.assertIs(c._maybe_bot_literal.call_args.args[3], True)
        c.ai_player.on_player_message.assert_not_called()
        # 私聊 [Bot]坐标：功能处理器返回 True，命中后正常返回
        c._maybe_bot_features = Mock(return_value=True)
        c._process_bot_event({'event': 'chat', 'player': 'Alice',
                              'content': '[Bot]坐标', 'isPrivate': True})
        self.assertIs(c._maybe_bot_features.call_args.args[3], True)
        c.ai_player.on_player_message.assert_not_called()

    def test_public_unknown_bot_still_reaches_ai(self):
        c = self._controller()
        c._process_bot_event = Controller._process_bot_event.__get__(c)
        c._queue_mc_receipt = Mock()
        c._chat_text_with_colors = Mock(return_value='[Bot]随便聊聊')
        c._record_chat = Mock()
        c._maybe_chatlog_chat = Mock(return_value=False)
        c._check_reconnect_triggers = Mock(return_value=False)
        c._maybe_relay_mc_to_qq = Mock(return_value=False)
        c._maybe_bot_literal = Mock(return_value=False)
        c._maybe_bot_movement = Mock(return_value=False)
        c._maybe_bot_features = Mock(return_value=False)
        c._maybe_bot_command = Mock(return_value=False)
        c._maybe_quiz_chat = Mock(return_value=False)
        c._maybe_song_reply = Mock(return_value=False)
        c.ai_player = Mock()
        c._process_bot_event({'event': 'chat', 'player': 'Alice',
                              'content': '[Bot]随便聊聊', 'isPrivate': False})
        c.ai_player.on_player_message.assert_called_once()


if __name__ == '__main__':
    unittest.main()
