# -*- coding: utf-8 -*-
"""QQ 群内绑定游戏账号 / 换绑 / 解绑 / 群签到 / 活跃积分 / 帮助链接回归测试（v0.4.4）。"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aafm_py import storage
from aafm_py.bot_engine import SendResult
from aafm_py.config import AppConfig, MiscConfig
from aafm_py.controller import Controller
from aafm_py.dailydb import DailyDB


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


class QqBindingTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.tmp = self.folder.name
        self.db = None

    def tearDown(self):
        if self.db is not None:
            self.db.close()
        storage.Database.close_all()
        self.folder.cleanup()

    def make_controller(self, running=True, trigger='[AI工具]'):
        if self.db is not None:
            self.db.close()
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c.config.misc.checkinTimeBonusEnabled = False
        c.config.qq.toolTrigger = trigger
        c.config.misc.checkinMoneyMin = c.config.misc.checkinMoneyMax = 20
        c.config.misc.checkinItem = ''
        c.config.misc.fortuneEnabled = False
        c.config.misc.qqCheckinPointsMin = c.config.misc.qqCheckinPointsMax = 15
        c.daily = DailyDB(os.path.join(self.tmp, 'daily.db'))
        self.db = c.daily
        c._engine = SimpleNamespace(
            running=running,
            say_result=Mock(return_value=SendResult('submitted')),
            say=Mock(return_value=True))
        c._qq = _FakeQq()
        c._post_ui = Mock()
        c._remember_sent = Mock()
        c._qq_bindings_table = lambda: storage.BindingTable(self.tmp)
        c._qq_points_table = lambda: storage.JsonTable(
            os.path.join(self.tmp, 'qq_points.json'), 'qq_points')
        return c

    @staticmethod
    def msg(content, sender='Alice', qq='12345', group='100'):
        return {'content': content, 'groupId': group, 'sender': sender,
                'senderId': qq}

    def record(self, ctrl, qq='12345'):
        return ctrl._qq_bindings_table().get(qq) or {}

    # ------------------------------------------------------------------
    # 绑定 / 解绑 / 换绑
    # ------------------------------------------------------------------
    def test_bind_and_persist(self):
        ctrl = self.make_controller()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve')))
        self.assertIn('绑定成功', ctrl._qq.last)
        self.assertIn('Steve', ctrl._qq.last)
        rec = self.record(ctrl)
        self.assertEqual(rec['game_id'], 'Steve')
        self.assertGreater(rec['bound_at'], 0)
        self.assertEqual(rec.get('unbound_at') or 0, 0)
        # 重新构造控制器（模拟重启）后仍能读到绑定
        ctrl2 = self.make_controller()
        self.assertEqual(self.record(ctrl2)['game_id'], 'Steve')

    def test_bind_usage_and_validation(self):
        ctrl = self.make_controller()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号')))
        self.assertIn('用法', ctrl._qq.last)
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 坏名字!')))
        self.assertIn('格式不对', ctrl._qq.last)
        self.assertEqual(self.record(ctrl), {})
        # 绑定后再次绑定提示已绑定，不覆盖
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Alex')))
        self.assertIn('已绑定', ctrl._qq.last)
        self.assertEqual(self.record(ctrl)['game_id'], 'Steve')

    def test_same_game_account_cannot_bind_two_qq(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        self.assertTrue(ctrl._handle_qq_command(
            self.msg('[AI工具]绑定游戏账号 steve', sender='Bob', qq='999')))
        self.assertIn('已被其他 QQ 绑定', ctrl._qq.last)
        self.assertEqual(self.record(ctrl, '999'), {})

    def test_unbind_then_cooldown_configurable(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]解绑游戏账号')))
        self.assertIn('已解绑', ctrl._qq.last)
        rec = self.record(ctrl)
        self.assertEqual(rec['game_id'], '')
        self.assertGreater(rec['unbound_at'], 0)
        self.assertEqual(rec['bound_at'], 0)
        # 立即重新绑定被冷却拦住
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Alex')))
        self.assertIn('冷却 10 分钟', ctrl._qq.last)
        self.assertEqual(self.record(ctrl)['game_id'], '')
        # 冷却过后可以绑定下一个
        rec = self.record(ctrl)
        rec['unbound_at'] = time.time() - 601
        ctrl._qq_bindings_table().set('12345', rec)
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Alex')))
        self.assertIn('绑定成功', ctrl._qq.last)
        self.assertEqual(self.record(ctrl)['game_id'], 'Alex')

    def test_unbind_without_binding(self):
        ctrl = self.make_controller()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]解绑游戏账号')))
        self.assertIn('没有绑定', ctrl._qq.last)

    def test_change_bind_requires_configured_cooldown(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号 Alex')))
        self.assertIn('才能换绑', ctrl._qq.last)
        self.assertIn('还需等待', ctrl._qq.last)
        self.assertEqual(self.record(ctrl)['game_id'], 'Steve')
        # 满 2 小时（配置 120 分钟）后可以换绑，并重新计时
        rec = self.record(ctrl)
        rec['bound_at'] = time.time() - ctrl.config.misc.qqBindChangeCooldownMinutes * 60 - 5
        ctrl._qq_bindings_table().set('12345', rec)
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号 Alex')))
        self.assertIn('换绑成功', ctrl._qq.last)
        self.assertIn('Alex', ctrl._qq.last)
        rec = self.record(ctrl)
        self.assertEqual(rec['game_id'], 'Alex')
        self.assertGreater(rec['bound_at'], time.time() - 5)
        # 刚换绑完不能马上再换
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号 Bob')))
        self.assertIn('才能换绑', ctrl._qq.last)
        self.assertEqual(self.record(ctrl)['game_id'], 'Alex')

    def test_change_bind_edge_cases(self):
        ctrl = self.make_controller()
        # 还没绑定
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号 Alex')))
        self.assertIn('还没有绑定', ctrl._qq.last)
        # 缺参数 / 格式不对
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号')))
        self.assertIn('用法', ctrl._qq.last)
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号 bad id')))
        self.assertIn('格式不对', ctrl._qq.last)
        # 换绑到别人已绑定的账号被拒
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Bob', sender='B', qq='999'))
        rec = self.record(ctrl)
        rec['bound_at'] = time.time() - ctrl.config.misc.qqBindChangeCooldownMinutes * 60 - 5
        ctrl._qq_bindings_table().set('12345', rec)
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号 bob')))
        self.assertIn('已被其他 QQ 绑定', ctrl._qq.last)
        self.assertEqual(self.record(ctrl)['game_id'], 'Steve')
        # 换绑到相同账号提示无需换绑
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]换绑游戏账号 Steve')))
        self.assertIn('无需换绑', ctrl._qq.last)

    def test_missing_sender_id(self):
        ctrl = self.make_controller()
        self.assertTrue(ctrl._handle_qq_command(
            {'content': '[AI工具]绑定游戏账号 Steve', 'groupId': '100', 'sender': 'Alice'}))
        self.assertIn('识别不到你的 QQ 号', ctrl._qq.last)

    def test_custom_trigger_and_aliases(self):
        ctrl = self.make_controller(trigger='[助手]')
        self.assertTrue(ctrl._handle_qq_command(self.msg('[助手]绑定 Steve')))
        self.assertIn('绑定成功', ctrl._qq.last)
        rec = self.record(ctrl)
        self.assertEqual(rec['game_id'], 'Steve')
        self.assertTrue(ctrl._handle_qq_command(self.msg('[助手]解绑账号')))
        self.assertIn('已解绑', ctrl._qq.last)

    def test_disabled_switch_replies_off_text(self):
        ctrl = self.make_controller()
        ctrl.config.misc.qqBindEnabled = False
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]签到')))
        self.assertIn('没开', ctrl._qq.last)
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve')))
        self.assertIn('没开', ctrl._qq.last)
        self.assertEqual(self.record(ctrl), {})

    # ------------------------------------------------------------------
    # QQ 群签到（奖励发游戏内）+ 活跃积分
    # ------------------------------------------------------------------
    def test_qq_checkin_requires_binding(self):
        ctrl = self.make_controller()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]签到')))
        self.assertIn('还没有绑定游戏账号', ctrl._qq.last)
        ctrl._engine.say_result.assert_not_called()

    def test_qq_checkin_offline_engine(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._engine.running = False
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]签到')))
        text = ctrl._qq.last
        self.assertIn('【QQ签到】', text)
        self.assertIn('未发放', text)
        # 离线也允许签到：奖励入库标记未发放，等上线后弹框确认
        ctrl._engine.say_result.assert_not_called()
        self.assertTrue(ctrl.daily.is_signed('Steve'))
        pending = ctrl.daily.pending_rewards()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['player'], 'Steve')
        self.assertEqual(pending[0]['state'], 'pending')
        self.assertEqual(pending[0]['snapshot'].get('qq'), '12345')

    def test_qq_checkin_sends_reward_and_points(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve', sender='Alice', qq='12345'))
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]签到', sender='Alice', qq='12345')))
        text = ctrl._qq.last
        self.assertIn('【QQ签到】', text)
        self.assertIn('Steve', text)
        self.assertIn('签到', text)
        self.assertIn('活跃积分', text)
        self.assertIn('15 积分', text)
        ctrl._engine.say_result.assert_called_once_with('/eco give Steve 20')
        # 第一条记账是发奖命令，第二条是公屏播报
        self.assertEqual(ctrl._remember_sent.call_args_list[0].args, ('/eco give Steve 20',))
        self.assertTrue(ctrl.daily.is_signed('Steve'))
        self.assertEqual(ctrl._qq_points_get('Steve'), 15)
        # 同一天再签到：只回重复提示，不再发奖励、不再加积分
        ctrl._engine.say_result.reset_mock()
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]签到', sender='Alice', qq='12345')))
        self.assertIn('已经签过', ctrl._qq.last)
        self.assertNotIn('活跃积分', ctrl._qq.last)
        ctrl._engine.say_result.assert_not_called()
        self.assertEqual(ctrl._qq_points_get('Steve'), 15)

    def test_qq_checkin_uses_each_users_own_binding(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve', sender='Alice', qq='12345'))
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Alex', sender='Bob', qq='999'))
        ctrl._engine.say_result.side_effect = lambda cmd: SendResult('submitted')
        ctrl._handle_qq_command(self.msg('[AI工具]签到', sender='Alice', qq='12345'))
        ctrl._handle_qq_command(self.msg('[AI工具]签到', sender='Bob', qq='999'))
        self.assertEqual(
            [c.args[0] for c in ctrl._engine.say_result.call_args_list],
            ['/eco give Steve 20', '/eco give Alex 20'])
        self.assertTrue(ctrl.daily.is_signed('Steve'))
        self.assertTrue(ctrl.daily.is_signed('Alex'))
        self.assertEqual(ctrl._qq_points_get('Alex'), 15)

    def test_points_award_respects_configured_range(self):
        ctrl = self.make_controller()
        ctrl.config.misc.qqCheckinPointsMin = 5
        ctrl.config.misc.qqCheckinPointsMax = 12
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        with patch('aafm_py.controller.random.randint', return_value=9) as rand:
            ctrl._handle_qq_command(self.msg('[AI工具]签到'))
            self.assertIn(((5, 12), {}), [((c.args, c.kwargs)) for c in rand.call_args_list])
        self.assertEqual(ctrl._qq_points_get('Steve'), 9)

    # ------------------------------------------------------------------
    # 积分查询 / 兑换
    # ------------------------------------------------------------------
    def test_points_query(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq_points_set('Steve', 100)
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]积分')))
        self.assertIn('【活跃积分】', ctrl._qq.last)
        self.assertIn('100 积分', ctrl._qq.last)
        self.assertIn('可兑换 100 游戏币', ctrl._qq.last)
        # 没绑定提示先绑定
        ctrl = self.make_controller()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]积分', qq='777')))
        self.assertIn('还没有绑定游戏账号', ctrl._qq.last)

    def test_exchange_points_to_coins(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq_points_set('Steve', 100)
        ctrl._engine.say_result.reset_mock()
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]兑换 30')))
        ctrl._engine.say_result.assert_called_once_with('/pay Steve 30')
        self.assertIn('兑换了 30 游戏币', ctrl._qq.last)
        self.assertIn('剩余 70 积分', ctrl._qq.last)
        self.assertEqual(ctrl._qq_points_get('Steve'), 70)
        # 全部兑换
        ctrl._engine.say_result.reset_mock()
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]兑换 全部')))
        ctrl._engine.say_result.assert_called_once_with('/pay Steve 70')
        self.assertEqual(ctrl._qq_points_get('Steve'), 0)
        # 积分不足不调用发币
        ctrl._engine.say_result.reset_mock()
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]兑换 10')))
        self.assertIn('积分不足', ctrl._qq.last)
        ctrl._engine.say_result.assert_not_called()

    def test_exchange_rate_and_validation(self):
        ctrl = self.make_controller()
        ctrl.config.misc.qqPointExchangeRate = 2
        ctrl.config.misc.qqPointExchangeCmd = 'eco give {player} {value}'
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq_points_set('Steve', 100)
        ctrl._engine.say_result.reset_mock()
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]积分兑换 10')))
        ctrl._engine.say_result.assert_called_once_with('/eco give Steve 5')
        self.assertIn('兑换了 5 游戏币', ctrl._qq.last)
        self.assertEqual(ctrl._qq_points_get('Steve'), 90)
        # 非倍数 / 非法数量提示用法
        ctrl._engine.say_result.reset_mock()
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]兑换 3')))
        self.assertIn('倍数', ctrl._qq.last)
        ctrl._engine.say_result.assert_not_called()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]兑换 abc')))
        self.assertIn('用法', ctrl._qq.last)

    def test_exchange_not_sent_refunds_points(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq_points_set('Steve', 50)
        ctrl._engine.say_result = Mock(return_value=SendResult('not_sent'))
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]兑换 20')))
        self.assertIn('积分已退回', ctrl._qq.last)
        self.assertEqual(ctrl._qq_points_get('Steve'), 50)

    def test_exchange_unknown_keeps_deducted(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq_points_set('Steve', 50)
        ctrl._engine.say_result = Mock(return_value=SendResult('unknown'))
        ctrl._qq.sent.clear()
        self.assertTrue(ctrl._handle_qq_command(self.msg('[AI工具]兑换 20')))
        self.assertIn('结果未确认', ctrl._qq.last)
        self.assertEqual(ctrl._qq_points_get('Steve'), 30)

    # ------------------------------------------------------------------
    # 独立 QQ 绑定库 qq_bindings.db + 游戏内公屏播报（v0.4.4）
    # ------------------------------------------------------------------
    def test_bindings_in_separate_db_and_points_stay_in_data_db(self):
        import sqlite3
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        bind_db = os.path.join(self.tmp, 'qq_bindings.db')
        self.assertTrue(os.path.isfile(bind_db))
        # 明文列，方便直接用 SQLite 工具查看/修改
        conn = sqlite3.connect(bind_db)
        try:
            row = conn.execute(
                'SELECT qq, game_id, nick FROM qq_bindings WHERE qq = ?', ('12345',)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row, ('12345', 'Steve', 'Alice'))
        # data.db 的 qq_bindings 表不再写入；积分仍留在 data.db 的 qq_points
        ctrl._qq_points_set('Steve', 7)
        data_db = storage.Database.for_base(self.tmp)
        self.assertEqual(data_db.count('qq_bindings'), 0)
        self.assertIsNotNone(data_db.get('qq_points', 'steve'))

    def test_migrates_bindings_from_data_db_only_once(self):
        import json as _json
        import sqlite3
        old = sqlite3.connect(os.path.join(self.tmp, 'data.db'))
        try:
            old.execute('CREATE TABLE qq_bindings ('
                        ' qq TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL DEFAULT 0)')
            old.execute('INSERT INTO qq_bindings (qq, data, updated) VALUES (?, ?, ?)',
                        ('12345', _json.dumps({'game_id': 'Steve', 'bound_at': 100.0,
                                               'unbound_at': 0, 'nick': 'Alice'}),
                         100.0))
            old.commit()
        finally:
            old.close()
        table = storage.BindingTable(self.tmp)
        rec = table.get('12345')
        self.assertEqual((rec['game_id'], rec['bound_at'], rec['nick']),
                         ('Steve', 100.0, 'Alice'))
        table.delete('12345')
        self.assertIsNone(table.get('12345'))
        # 删空独立库后不会又从老表搬回来（只迁移一次）
        self.assertIsNone(storage.BindingTable(self.tmp).get('12345'))

    def test_qq_checkin_broadcasts_in_game(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._engine.say.reset_mock()
        ctrl._qq.sent.clear()
        ctrl._handle_qq_command(self.msg('[AI工具]签到'))
        ctrl._engine.say.assert_called_once()
        said = ctrl._engine.say.call_args.args[0]
        self.assertIn('QQ签到', said)
        self.assertIn('Alice', said)
        self.assertIn('Steve', said)
        self.assertIn('12345', said)
        # 重复签到（未成功）不播报
        ctrl._engine.say.reset_mock()
        ctrl._qq.sent.clear()
        ctrl._handle_qq_command(self.msg('[AI工具]签到'))
        ctrl._engine.say.assert_not_called()

    def test_qq_exchange_broadcasts_in_game(self):
        ctrl = self.make_controller()
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._qq_points_set('Steve', 100)
        ctrl._engine.say.reset_mock()
        ctrl._qq.sent.clear()
        ctrl._handle_qq_command(self.msg('[AI工具]兑换 30'))
        ctrl._engine.say.assert_called_once()
        said = ctrl._engine.say.call_args.args[0]
        self.assertIn('积分兑换', said)
        self.assertIn('Alice', said)
        self.assertIn('30 积分', said)
        self.assertIn('30 游戏币', said)
        # 发币命令未送出（积分退回）不播报
        ctrl._engine.say_result = Mock(return_value=SendResult('not_sent'))
        ctrl._engine.say.reset_mock()
        ctrl._qq.sent.clear()
        ctrl._handle_qq_command(self.msg('[AI工具]兑换 20'))
        self.assertIn('积分已退回', ctrl._qq.last)
        ctrl._engine.say.assert_not_called()

    def test_broadcast_text_template_variables(self):
        ctrl = self.make_controller()
        ctrl.config.misc.qqCheckinBroadcastText = 'HB {sender}/{qq}/{player}/{points}/{balance}'
        ctrl._handle_qq_command(self.msg('[AI工具]绑定游戏账号 Steve'))
        ctrl._engine.say.reset_mock()
        ctrl._handle_qq_command(self.msg('[AI工具]签到'))
        said = ctrl._engine.say.call_args.args[0]
        self.assertTrue(said.startswith('HB Alice/12345/Steve/15/15'), said)

    # ------------------------------------------------------------------
    # 帮助菜单 / 游戏内 Help 链接
    # ------------------------------------------------------------------
    def test_help_menu_lists_commands_with_configured_trigger(self):
        ctrl = self.make_controller(trigger='[Bot]')
        self.assertTrue(ctrl._handle_qq_command(self.msg('[Bot]帮助菜单')))
        text = ctrl._qq.last
        for cmd in ('在线玩家', '视频', '音乐', '绑定游戏账号', '换绑游戏账号',
                    '解绑游戏账号', '签到', '积分', '兑换'):
            self.assertIn('[Bot]' + cmd, text)
        self.assertNotIn('[QQ触发词]', text)

    def test_ingame_help_sends_configurable_link(self):
        ctrl = self.make_controller()
        ctrl.config.misc.helpLink = 'https://example.test/help'
        ctrl.config.misc.helpLinkText = '【帮助】看这里：{link}'
        with patch('aafm_py.controller.time.sleep'):
            ctrl._send_bot_help('Steve')
        ctrl._engine.say.assert_called_once_with('/msg Steve 【帮助】看这里：https://example.test/help')
        # 默认文案：直接发默认链接
        ctrl2 = self.make_controller()
        default_link = MiscConfig().helpLink
        self.assertIn('github.com', default_link)
        with patch('aafm_py.controller.time.sleep'):
            ctrl2._send_bot_help('Steve')
        self.assertIn(default_link, ctrl2._engine.say.call_args.args[0])

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def test_config_defaults_and_validation(self):
        cfg = MiscConfig()
        self.assertTrue(cfg.qqBindEnabled)
        self.assertIn('{sender}', cfg.qqCheckinBroadcastText)
        self.assertIn('{value}', cfg.qqExchangeBroadcastText)
        self.assertEqual(cfg.qqBindUnbindCooldownMinutes, 10)
        self.assertEqual(cfg.qqBindChangeCooldownMinutes, 120)
        self.assertEqual(cfg.qqPointExchangeRate, 1)
        self.assertEqual(cfg.qqPointExchangeCmd, 'pay {player} {value}')
        self.assertIn('{link}', cfg.helpLinkText)
        # 非法值回退 / 夹紧
        cfg.qqBindUnbindCooldownMinutes = -5
        cfg.qqBindChangeCooldownMinutes = 999999
        cfg.qqCheckinPointsMin = 50
        cfg.qqCheckinPointsMax = 10
        cfg.qqPointExchangeRate = 0
        cfg.qqPointExchangeCmd = '   '
        cfg.qqBindSuccessText = '  '
        cfg.helpLink = ''
        cfg.validate()
        self.assertEqual(cfg.qqBindUnbindCooldownMinutes, 0)
        self.assertEqual(cfg.qqBindChangeCooldownMinutes, 30 * 24 * 60)
        self.assertEqual((cfg.qqCheckinPointsMin, cfg.qqCheckinPointsMax), (10, 50))
        self.assertEqual(cfg.qqPointExchangeRate, 1)
        self.assertEqual(cfg.qqPointExchangeCmd, 'pay {player} {value}')
        self.assertIn('绑定成功', cfg.qqBindSuccessText)
        self.assertIn('github.com', cfg.helpLink)
        # AppConfig 往返保留新字段
        import json
        app = AppConfig()
        app.misc.qqBindEnabled = False
        app.misc.qqPointExchangeRate = 3
        app.misc.qqPointsText = 'points {points} {rate}'
        app.misc.helpLink = 'https://example.test/x'
        path = os.path.join(self.tmp, 'config.json')
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(app.to_dict(), fh, ensure_ascii=False)
        again = AppConfig.load(path)
        self.assertIs(again.misc.qqBindEnabled, False)
        self.assertEqual(again.misc.qqPointExchangeRate, 3)
        self.assertEqual(again.misc.qqPointsText, 'points {points} {rate}')
        self.assertEqual(again.misc.helpLink, 'https://example.test/x')


if __name__ == '__main__':
    unittest.main()
