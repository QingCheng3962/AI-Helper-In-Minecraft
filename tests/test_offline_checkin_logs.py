# -*- coding: utf-8 -*-
"""离线群签到未发放确认 + 登录卡死/重登竞态 + 日志 HTML 回归测试。"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from aafm_py import storage
from aafm_py.bot_engine import SendResult
from aafm_py.config import AppConfig
from aafm_py.controller import Controller
from aafm_py.dailydb import DailyDB
from aafm_py.log_saver import LogSaver, convert_txt_to_html


class _FakeQq:
    def __init__(self):
        self.sent = []
        self.running = True

    def send_group(self, group_id, text, segments=None):
        self.sent.append((str(group_id), str(text)))
        return True

    @property
    def last(self):
        return self.sent[-1][1] if self.sent else ''


class OfflineCheckinPendingTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.tmp = self.folder.name
        self.db = None

    def tearDown(self):
        if self.db is not None:
            self.db.close()
        storage.Database.close_all()
        self.folder.cleanup()

    def make_controller(self, running=False):
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c.config.misc.checkinTimeBonusEnabled = False
        c.config.misc.checkinMoneyMin = c.config.misc.checkinMoneyMax = 20
        c.config.misc.checkinItem = ''
        c.config.misc.fortuneEnabled = False
        c.config.misc.qqCheckinPointsMin = c.config.misc.qqCheckinPointsMax = 15
        c.daily = DailyDB(os.path.join(self.tmp, 'daily.db'))
        self.db = c.daily
        c._engine = SimpleNamespace(
            running=running,
            say_result=Mock(return_value=SendResult('submitted')),
            say=Mock(return_value=True),
            stop=Mock())
        c._qq = _FakeQq()
        c.events = []
        c._post_ui = lambda ev: c.events.append(ev)
        c._remember_sent = Mock()
        c._qq_bindings_table = lambda: storage.BindingTable(self.tmp)
        c._qq_points_table = lambda: storage.JsonTable(
            os.path.join(self.tmp, 'qq_points.json'), 'qq_points')
        return c

    @staticmethod
    def msg(content, sender='Alice', qq='12345', group='100'):
        return {'content': content, 'groupId': group, 'sender': sender,
                'senderId': qq}

    def _bind_and_offline_checkin(self):
        ctrl = self.make_controller(running=False)
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq.sent.clear()
        ctrl.events.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]签到')))
        return ctrl

    def _pending_items(self, ctrl):
        ctrl._maybe_prompt_pending_checkin()
        evs = [e for e in ctrl.events if e.get('kind') == 'pendingCheckin']
        self.assertGreaterEqual(len(evs), 1)
        return evs[-1]['items']

    def test_offline_checkin_stores_pending_and_prompts_with_qq_and_game_id(self):
        ctrl = self._bind_and_offline_checkin()
        self.assertIn('未发放', ctrl._qq.last)
        ctrl._engine.say_result.assert_not_called()
        self.assertTrue(ctrl.daily.is_signed('Steve'))
        self.assertEqual(ctrl._qq_points_get('Steve'), 15)
        items = self._pending_items(ctrl)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['player'], 'Steve')
        self.assertEqual(items[0]['qq'], '12345')
        self.assertEqual(len(items[0]['keys']), 1)
        self.assertIn('金币 20', items[0]['summary'])

    def test_confirm_issues_rewards_after_online(self):
        ctrl = self._bind_and_offline_checkin()
        items = self._pending_items(ctrl)
        ctrl._engine.running = True
        res = ctrl.resolve_pending_checkin(True, items)
        self.assertTrue(res['ok'])
        self.assertEqual(res['submitted'], 1)
        ctrl._engine.say_result.assert_called_once_with('/eco give Steve 20')
        self.assertEqual(ctrl.daily.pending_rewards(), [])
        rewards = ctrl.daily.rewards('Steve')
        self.assertEqual(rewards[0]['state'], 'submitted')

    def test_cancel_marks_issued_without_sending(self):
        ctrl = self._bind_and_offline_checkin()
        items = self._pending_items(ctrl)
        ctrl._engine.running = True
        res = ctrl.resolve_pending_checkin(False, items)
        self.assertTrue(res['ok'])
        self.assertEqual(res['marked'], 1)
        ctrl._engine.say_result.assert_not_called()
        self.assertEqual(ctrl.daily.pending_rewards(), [])
        self.assertEqual(ctrl.daily.rewards('Steve')[0]['state'], 'submitted')

    def test_confirm_while_offline_keeps_pending(self):
        ctrl = self._bind_and_offline_checkin()
        items = self._pending_items(ctrl)
        res = ctrl.resolve_pending_checkin(True, items)
        self.assertFalse(res['ok'])
        ctrl._engine.say_result.assert_not_called()
        self.assertEqual(len(ctrl.daily.pending_rewards()), 1)


    # ---------------- 重连/连接中/离线状态下的群签到 ----------------
    def _sign_while(self, running, connecting, connected, reconnect_at=None):
        ctrl = self.make_controller(running=running)
        ctrl._connecting = connecting
        ctrl._connected = connected
        ctrl._reconnect_at = reconnect_at
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq.sent.clear()
        ctrl.events.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]签到')))
        return ctrl

    def test_checkin_during_connecting_phase_is_pending_not_auto_sent(self):
        ctrl = self._sign_while(running=True, connecting=True, connected=False)
        self.assertTrue(ctrl.daily.is_signed('Steve'))
        ctrl._engine.say_result.assert_not_called()
        self.assertIn('未发放', ctrl._qq.last)
        reward = ctrl.daily.rewards('Steve')[0]
        self.assertEqual(reward['state'], 'pending')
        self.assertEqual(ctrl._qq_points_get('Steve'), 15)

    def test_checkin_during_reconnect_backoff_is_pending(self):
        ctrl = self._sign_while(running=False, connecting=False, connected=False,
                                reconnect_at=time.time() + 5)
        self.assertTrue(ctrl.daily.is_signed('Steve'))
        ctrl._engine.say_result.assert_not_called()
        self.assertIn('未发放', ctrl._qq.last)
        self.assertEqual(ctrl.daily.rewards('Steve')[0]['state'], 'pending')

    def test_confirm_while_still_connecting_keeps_pending_and_does_not_send(self):
        ctrl = self.make_controller(running=False)
        ctrl._connecting = False
        ctrl._connected = False
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._handle_qq_command(self.msg('[AI工具]签到'))
        items = self._pending_items(ctrl)
        # 机器人进入重连的连接阶段：子进程已启动但角色还没进服
        ctrl._engine.running = True
        ctrl._connected = False
        ctrl._connecting = True
        res = ctrl.resolve_pending_checkin(True, items)
        self.assertFalse(res['ok'])
        ctrl._engine.say_result.assert_not_called()
        self.assertEqual(len(ctrl.daily.pending_rewards()), 1)

    def test_confirm_in_game_sends_on_current_server(self):
        ctrl = self.make_controller(running=False)
        ctrl._connecting = False
        ctrl._connected = False
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._handle_qq_command(self.msg('[AI工具]签到'))
        items = self._pending_items(ctrl)
        ctrl._engine.running = True
        ctrl._connected = True
        ctrl._connecting = False
        ctrl._reconnect_at = None
        res = ctrl.resolve_pending_checkin(True, items)
        self.assertTrue(res['ok'])
        ctrl._engine.say_result.assert_called_once_with('/eco give Steve 20')
        self.assertEqual(ctrl.daily.pending_rewards(), [])


class ReconnectRegressionTest(unittest.TestCase):
    def make_controller(self):
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c.config.auth.type = 'littleskin'
        c.config.reconnect.enabled = True
        c.config.reconnect.kickLobbyEnabled = False
        c.config.reconnect.delaySeconds = 5
        c.events = []
        c._post_ui = lambda ev: c.events.append(ev)
        c._engine = SimpleNamespace(stop=Mock(), generation=1)
        c.ai_player = None
        c._manual_disconnect = False
        c._connected = False
        c._connecting = True
        c._relogin_triggered = False
        c._relogin_wait = False
        c._reconnect_at = None
        c._reconnect_attempts = 0
        c._keep_retry_deadline = None
        c._service_outage = None
        c._kick_lobby_pending = False
        c._login_started_at = time.time()
        return c

    def test_auth_error_waits_for_relogin_instead_of_generic_reconnect(self):
        ctrl = self.make_controller()
        ctrl._process_bot_event({
            'event': 'error',
            'message': '访问令牌无效，请重新登录。Invalid access token, please re-login.'})
        self.assertTrue(ctrl._relogin_wait)
        self.assertIsNone(ctrl._reconnect_at)
        ctrl._engine.stop.assert_called()
        self.assertTrue(any(e.get('kind') == 'reloginNeeded' for e in ctrl.events))
        self.assertFalse(any(e.get('kind') == 'reconnect' for e in ctrl.events))
        # 重登等待期间普通重连被挡下
        ctrl._schedule_reconnect(kicked=False)
        self.assertIsNone(ctrl._reconnect_at)
        # 清除等待后恢复普通重连
        ctrl.clear_relogin_wait()
        ctrl._connecting = False
        ctrl._schedule_reconnect(kicked=False)
        self.assertIsNotNone(ctrl._reconnect_at)

    def test_builtin_trigger_reconnects_on_target_server_failure(self):
        ctrl = self.make_controller()
        ctrl._reconnect_attempts = 0
        handled = ctrl._check_reconnect_triggers(
            'Authentication completed, but auto-connecting to the target server failed: '
            'io.netty.handler.timeout.ReadTimeoutException')
        self.assertTrue(handled)
        self.assertIsNotNone(ctrl._reconnect_at)
        ctrl._engine.stop.assert_called()

    def test_schedule_reconnect_marks_bot_not_in_game(self):
        ctrl = self.make_controller()
        ctrl._connected = True
        ctrl._connecting = False
        ctrl._engine.running = True
        ctrl._schedule_reconnect(kicked=False)
        self.assertFalse(ctrl._connected)
        self.assertFalse(ctrl._bot_in_game())

    def test_login_watchdog_disconnects_and_schedules_reconnect(self):
        ctrl = self.make_controller()
        ctrl._login_started_at = time.time() - 120
        ctrl._maybe_login_watchdog(time.time())
        ctrl._engine.stop.assert_called()
        self.assertIsNotNone(ctrl._reconnect_at)
        self.assertTrue(any('登录超时' in str(e.get('message', '')) for e in ctrl.events))


class LogHtmlTest(unittest.TestCase):
    def test_txt_and_html_same_name_with_three_colored_levels(self):
        with tempfile.TemporaryDirectory() as folder:
            saver = LogSaver(folder)
            saver.add('正常信息 <ok>', 'info')
            saver.add('这是一条警告', 'warn')
            saver.add('这是一条错误', 'error')
            saver.add('[ActionBar] 服务器将在 5秒 后重启!', 'server')
            txt_path = saver.flush()
            self.assertTrue(txt_path and txt_path.endswith('.txt'))
            txt = Path(txt_path).read_text(encoding='utf-8')
            self.assertIn('正常信息 <ok>', txt)
            self.assertIn('这是一条警告', txt)
            html_path = os.path.splitext(txt_path)[0] + '.html'
            self.assertTrue(os.path.isfile(html_path))
            html = Path(html_path).read_text(encoding='utf-8')
            self.assertIn('class="line info"', html)
            self.assertIn('class="line warn"', html)
            self.assertIn('class="line error"', html)
            self.assertIn('正常信息 &lt;ok&gt;', html)
            # Server line with "重启" keyword is highlighted as warning.
            server_line = [x for x in html.splitlines() if '服务器将在 5秒 后重启' in x]
            self.assertEqual(len(server_line), 1)
            self.assertIn('class="line warn"', server_line[0])

    def test_convert_old_txt_without_levels(self):
        with tempfile.TemporaryDirectory() as folder:
            txt = Path(folder) / '2026_12_23_第9次.txt'
            txt.write_text(
                '[2026-12-23 04:00:18] Bot 错误: Invalid access token\n'
                '[2026-12-23 04:00:19] 检测到非主动断线，5s 后自动重连\n'
                '[2026-12-23 04:00:20] 已进入服务器\n', encoding='utf-8')
            html_path = convert_txt_to_html(str(txt))
            html = Path(html_path).read_text(encoding='utf-8')
            self.assertEqual(Path(html_path).name, '2026_12_23_第9次.html')
            self.assertIn('class="line error"', html)
            self.assertIn('class="line warn"', html)
            self.assertIn('class="line info"', html)

    def test_record_ui_event_records_state_and_pending_events(self):
        with tempfile.TemporaryDirectory() as folder:
            ctrl = Controller.__new__(Controller)
            ctrl.log_saver = LogSaver(folder)
            for ev in (
                {'kind': 'status', 'text': '正在连接...'},
                {'kind': 'reloginNeeded', 'message': 'Invalid access token'},
                {'kind': 'pendingCheckin', 'items': [
                    {'qq': '12345', 'player': 'Steve', 'summary': '2026-12-23 金币 20'}]},
                {'kind': 'disconnected', 'reason': 'error'},
            ):
                ctrl._record_ui_event(ev)
            path = ctrl.log_saver.flush()
            html = Path(os.path.splitext(path)[0] + '.html').read_text(encoding='utf-8')
            self.assertIn('[状态] 正在连接...', html)
            self.assertIn('LittleSkin 登录失效: Invalid access token', html)
            self.assertIn('QQ 12345 → 游戏账号 Steve', html)
            self.assertIn('[连接断开] error', html)


if __name__ == '__main__':
    unittest.main()
