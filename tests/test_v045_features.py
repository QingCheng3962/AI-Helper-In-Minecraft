# -*- coding: utf-8 -*-
"""v0.4.5 意见 1~6 回归测试：成就校验 / 时段加成 / 补签卡 / 翻倍卡 / 打赏 / 链接还原。"""
from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from aafm_py import storage
from aafm_py.bot_engine import SendResult
from aafm_py.config import (AppConfig, checkin_time_bonus_percent,
                            parse_checkin_time_slots)
from aafm_py.controller import Controller
from aafm_py.dailydb import DailyDB, today_str
from datetime import date, timedelta


class V045FeaturesTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.tmp = self.folder.name
        self.db = DailyDB(os.path.join(self.tmp, 'daily.db'))

    def tearDown(self):
        self.db.close()
        storage.Database.close_all()
        self.folder.cleanup()

    def make_controller(self):
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c.config.misc.checkinMoneyMin = c.config.misc.checkinMoneyMax = 100
        c.config.misc.checkinItem = ''
        c.config.misc.checkinStreakBonus = 0
        c.config.misc.fortuneEnabled = False
        c.config.misc.checkinTimeSlots = '00:00-24:00=0'
        c.config.misc.achievementTaskReward = 500
        c.config.misc.achievementText = '成就 {player} {achievement} {money}'
        c.daily = self.db
        c._bot_username = 'Bot'
        c._engine = SimpleNamespace(
            running=True,
            say=Mock(return_value=True),
            say_result=Mock(return_value=SendResult('submitted')))
        c.send_chat = Mock()
        c._post_ui = Mock()
        c._remember_sent = Mock()
        c._is_self_name = lambda name: str(name).lower() == 'bot'
        c._qq_points_table = lambda: storage.JsonTable(
            os.path.join(self.tmp, 'qq_points.json'), 'qq_points')
        c._qq_cards_table = lambda: storage.JsonTable(
            os.path.join(self.tmp, 'qq_cards.json'), 'qq_cards')
        c._qq_bindings_table = lambda: storage.BindingTable(self.tmp)
        return c

    # ---------------- 时段加成解析 ----------------
    def test_time_slot_parse_and_lookup(self):
        slots = parse_checkin_time_slots('00:00-06:00=30;06:00-12:00=0;12:00-18:00=10;18:00-24:00=20')
        self.assertEqual(slots[0], (0, 360, 30))
        self.assertEqual(slots[3][1], 1440)
        import time as _t
        def at(h, m):
            return checkin_time_bonus_percent(
                '00:00-06:00=30;12:00-18:00=10', _t.mktime((2026, 12, 25, h, m, 0, 0, 0, -1)))
        self.assertEqual(at(3, 0), 30)
        self.assertEqual(at(13, 0), 10)
        self.assertEqual(at(20, 0), 0)

    # ---------------- 3 时段加成 + 5 翻倍卡 ----------------
    def test_checkin_time_boost_and_double_card(self):
        c = self.make_controller()
        c.config.misc.checkinTimeSlots = '00:00-24:00=50'
        self.db.conn.execute("INSERT INTO checkin(day,player,streak,total,updated) VALUES('2000-01-01','Other',1,1,0)")
        self.db.conn.commit()
        c._do_checkin('Alice')
        self.assertEqual(c._engine.say_result.call_args.args[0], '/eco give Alice 150')
        # 再开一个玩家 Bob：购买翻倍卡 1 次（50 积分），签到金币翻倍且消耗 1 次
        c._qq_points_set('Bob', 100)
        msg = c._buy_double_card('Bob', '1', '/')
        self.assertIn('50', msg)
        self.assertEqual(c._qq_points_get('Bob'), 50)
        self.assertEqual(c._qq_cards_get('Bob')['double'], 1)
        c._do_checkin('Bob')
        # 金额 = 100 * 1.5 (时段) * 2 (翻倍卡) = 300
        cmd = c._engine.say_result.call_args.args[0]
        self.assertTrue(cmd.startswith('/eco give Bob 300'), c._engine.say_result.call_args_list)
        self.assertEqual(c._qq_cards_get('Bob')['double'], 0)
        # 今天已签过不消耗翻倍卡
        c._qq_cards_set('Bob', 0, 2)
        c._do_checkin('Bob')
        self.assertEqual(c._qq_cards_get('Bob')['double'], 2)

    def test_double_card_prices_and_guard(self):
        c = self.make_controller()
        c._qq_points_set('Bob', 20)
        self.assertIn('不足', c._buy_double_card('Bob', '1', '/'))
        self.assertIn('用法', c._buy_double_card('Bob', '2', '/'))
        c._qq_points_set('Bob', 188)
        self.assertIn('5 次', c._buy_double_card('Bob', '5', '/'))
        self.assertEqual(c._qq_points_get('Bob'), 0)
        self.assertEqual(c._qq_cards_get('Bob')['double'], 5)

    # ---------------- 4 补签卡 ----------------
    def test_makeup_card_restores_streak_without_money(self):
        c = self.make_controller()
        today = date.fromisoformat(today_str())
        yday = (today - timedelta(days=1)).isoformat()
        two = (today - timedelta(days=2)).isoformat()
        self.db.conn.execute(
            'INSERT INTO player_stats(player,last_day,streak,total) VALUES(?,?,?,?)',
            ('Alice', two, 4, 9))
        self.db.conn.commit()
        c._qq_points_set('Alice', 20)
        self.assertIn('购买 1 张', c._buy_makeup_card('Alice', '/'))
        self.assertEqual(c._qq_points_get('Alice'), 0)
        self.assertEqual(c._qq_cards_get('Alice')['makeup'], 1)
        msg = c._use_makeup_card('Alice', '/')
        self.assertIn('已补签', msg)
        self.assertIn('累计 10 次', msg)
        row = self.db.conn.execute(
            'SELECT streak,total FROM checkin WHERE day=? AND player=?', (yday, 'Alice')).fetchone()
        self.assertEqual(tuple(row), (5, 10))
        stats = self.db.stats('Alice')
        self.assertEqual((stats['last_day'], stats['streak'], stats['total']), (yday, 5, 10))
        self.assertEqual(c._engine.say_result.call_count, 0)
        self.assertEqual(c._qq_cards_get('Alice')['makeup'], 0)
        self.assertIn('没有补签卡', c._use_makeup_card('Alice', '/'))

    def test_makeup_rejects_after_signed_today(self):
        c = self.make_controller()
        c._do_checkin('Alice')
        c._qq_cards_set('Alice', 1, 0)
        self.assertIn('今天已经签到', c._use_makeup_card('Alice', '/'))
        self.assertEqual(c._qq_cards_get('Alice')['makeup'], 1)

    # ---------------- 6 打赏 ----------------
    def test_tip_transfers_points_and_broadcasts(self):
        c = self.make_controller()
        c._qq_binding_save('88888', {'game_id': 'Bob', 'bound_at': 1, 'unbound_at': 0})
        c._qq_points_set('Alice', 100)
        c._qq_points_set('Bob', 5)
        self.assertTrue(c._maybe_card_or_tip_command('Alice', '打赏 88888 40'))
        self.assertEqual(c._qq_points_get('Alice'), 60)
        self.assertEqual(c._qq_points_get('Bob'), 45)
        sent = c.send_chat.call_args.args[0]
        self.assertIn('Alice', sent)
        self.assertIn('Bob', sent)
        self.assertIn('40', sent)
        # 目标未绑定 / 给自己 / 积分不足
        c.send_chat.reset_mock()
        self.assertTrue(c._maybe_card_or_tip_command('Alice', '打赏 99999 1'))
        self.assertEqual(c._qq_points_get('Alice'), 60)
        c._qq_binding_save('77777', {'game_id': 'Alice', 'bound_at': 1, 'unbound_at': 0})
        self.assertTrue(c._maybe_card_or_tip_command('Alice', '打赏 77777 1'))
        self.assertEqual(c._qq_points_get('Alice'), 60)
        self.assertTrue(c._maybe_card_or_tip_command('Alice', '打赏 88888 999'))
        self.assertEqual(c._qq_points_get('Alice'), 60)
        # 游戏内 [Bot]打赏 完整触发路径（走 _maybe_bot_literal）
        self.assertTrue(c._maybe_bot_literal('Alice', '[Bot]打赏 88888 10'))
        self.assertEqual(c._qq_points_get('Alice'), 50)
        self.assertEqual(c._qq_points_get('Bob'), 55)

    # ---------------- 1 成就奖励与防伪造 ----------------
    def test_advancement_reward_once_per_hour_and_dedup(self):
        c = self.make_controller()
        c._handle_advancement({'player': 'Alice', 'title': 'Stone Age', 'kind': 'task'})
        self.assertEqual(c._engine.say_result.call_count, 1)
        self.assertIn('500', c._engine.say_result.call_args.args[0])
        self.assertIn('成就 Alice Stone Age 500', c.send_chat.call_args.args[0])
        # 相同成就一小时内不重复发
        c._handle_advancement({'player': 'Alice', 'title': 'Stone Age', 'kind': 'task'})
        self.assertEqual(c._engine.say_result.call_count, 1)
        # 非法玩家名/未知类型忽略
        c._handle_advancement({'player': 'inject space', 'title': 'X', 'kind': 'task'})
        c._handle_advancement({'player': 'Bob', 'title': 'X', 'kind': 'bogus'})
        self.assertEqual(c._engine.say_result.call_count, 1)

    # ---------------- 命令入口 ----------------
    def test_bot_literal_card_commands(self):
        c = self.make_controller()
        c._qq_points_set('Alice', 200)
        self.assertTrue(c._maybe_bot_literal('Alice', '[Bot]购买补签卡'))
        self.assertIn('补签卡', c.send_chat.call_args.args[0])
        self.assertTrue(c._maybe_bot_literal('Alice', '[Bot]购买翻倍卡 3'))
        self.assertIn('3 次', c.send_chat.call_args.args[0])
        cards = c._qq_cards_get('Alice')
        self.assertEqual(cards, {'makeup': 1, 'double': 3})
        self.assertEqual(c._qq_points_get('Alice'), 80)

    # ---------------- 签到积分：游戏内/群内都发 + 好感度决定多少 ----------------
    def test_checkin_points_inside_game_and_affinity_scaled(self):
        from unittest.mock import patch
        c = self.make_controller()
        c.config.misc.qqCheckinPointsMin = c.config.misc.qqCheckinPointsMax = 10
        c._do_checkin('Alice')
        self.assertEqual(c._qq_points_get('Alice'), 10)
        # 当天已签过不再发积分
        c._do_checkin('Alice')
        self.assertEqual(c._qq_points_get('Alice'), 10)
        # 好感度档位加成作为积分多少的决定性因素：最高档 +100% → 积分翻倍
        c.affinity = SimpleNamespace(score=lambda p: 1000)
        c.config.affinity.maxScore = 1000
        with patch('aafm_py.controller.tier_boost_percent', return_value=(10, 10, 100)):
            c._do_checkin('Bob')
        self.assertEqual(c._qq_points_get('Bob'), 20)

    def test_double_card_accepts_ci_and_usage_text(self):
        c = self.make_controller()
        c._qq_points_set('Alice', 1000)
        msg = c._buy_double_card('Alice', '3次', '/')
        self.assertIn('3 次', msg)
        self.assertEqual(c._qq_points_get('Alice'), 900)
        self.assertEqual(c._qq_cards_get('Alice')['double'], 3)
        usage = c._buy_double_card('Alice', '9', '/')
        self.assertIn('次数：1|3|5', usage)
        self.assertIn('1次', usage)
        # 游戏内 [Bot] 买卡/补签也扣积分并生效
        self.assertTrue(c._maybe_bot_literal('Alice', '[Bot]购买翻倍卡 1次'))
        self.assertEqual(c._qq_points_get('Alice'), 850)
        self.assertEqual(c._qq_cards_get('Alice')['double'], 4)
        self.assertTrue(c._maybe_bot_literal('Alice', '[Bot]购买补签卡'))
        self.assertEqual(c._qq_points_get('Alice'), 830)
        self.assertEqual(c._qq_cards_get('Alice')['makeup'], 1)


if __name__ == '__main__':
    unittest.main()
