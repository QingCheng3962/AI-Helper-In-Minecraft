# -*- coding: utf-8 -*-
"""v0.4.4：好感度上限 / 档位与签到加成、聊天随机加分、视频推荐加分。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aafm_py.affinity import (AffinityStore, tier_boost_percent,
                              tier_count_for, tier_for)
from aafm_py.bot_engine import SendResult
from aafm_py.config import AffinityConfig, AppConfig, MiscConfig
from aafm_py.controller import Controller
from aafm_py.dailydb import DailyDB
from aafm_py import storage


class TierRules(unittest.TestCase):
    def test_auto_tier_counts_follow_max_score(self):
        self.assertEqual(tier_count_for(100), 5)
        self.assertEqual(tier_count_for(1000), 10)
        self.assertEqual(tier_count_for(10000), 1000)
        # 上限 0（不限）按 1000 参考；手动档数覆盖并夹在 1~2000
        self.assertEqual(tier_count_for(0), 10)
        self.assertEqual(tier_count_for(100, 7), 7)
        self.assertEqual(tier_count_for(100, 99999), 2000)
        self.assertEqual(tier_count_for(100, -3), 5)

    def test_tier_boundaries(self):
        # 上限 100 → 5 档（每 20 分一档）
        self.assertEqual(tier_for(0, 100), (1, 5))
        self.assertEqual(tier_for(19, 100), (1, 5))
        self.assertEqual(tier_for(20, 100), (2, 5))
        self.assertEqual(tier_for(80, 100), (5, 5))
        self.assertEqual(tier_for(100, 100), (5, 5))
        self.assertEqual(tier_for(999, 100), (5, 5))   # 超过上限按上限算
        # 上限 1000 → 10 档（每 100 分一档）
        self.assertEqual(tier_for(0, 1000), (1, 10))
        self.assertEqual(tier_for(99, 1000), (1, 10))
        self.assertEqual(tier_for(100, 1000), (2, 10))
        self.assertEqual(tier_for(1000, 1000), (10, 10))
        # 上限 10000 → 1000 档（每 10 分一档）
        self.assertEqual(tier_for(0, 10000), (1, 1000))
        self.assertEqual(tier_for(9, 10000), (1, 1000))
        self.assertEqual(tier_for(10, 10000), (2, 1000))
        self.assertEqual(tier_for(10000, 10000), (1000, 1000))

    def test_boost_percent_linear_between_tiers(self):
        self.assertEqual(tier_boost_percent(0, 100, 0, 100), (1, 5, 0))
        # 上限 100 的 5 档：第 3 档 = 一半加成
        self.assertEqual(tier_boost_percent(40, 100, 0, 100), (3, 5, 50))
        self.assertEqual(tier_boost_percent(100, 100, 0, 100), (5, 5, 100))
        # 上限 1000 的 10 档：第 2 档 100/9 ≈ 11%，第 6 档 500/9 ≈ 56%
        self.assertEqual(tier_boost_percent(100, 1000, 0, 100), (2, 10, 11))
        self.assertEqual(tier_boost_percent(500, 1000, 0, 100), (6, 10, 56))
        # 自定义最高档加成与关闭加成
        self.assertEqual(tier_boost_percent(100, 100, 0, 200), (5, 5, 200))
        self.assertEqual(tier_boost_percent(100, 100, 0, 0), (5, 5, 0))
        # 手动 1 档时不给加成
        self.assertEqual(tier_boost_percent(50, 100, 1, 100), (1, 1, 0))


class StoreCapAndVideo(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = AffinityStore(os.path.join(self.folder.name, 'affinity.json'))

    def tearDown(self):
        self.store = None
        storage.Database.close_all()
        self.folder.cleanup()

    def test_max_score_caps_score(self):
        self.assertEqual(self.store.add('Alice', 6, daily_bonus=0, max_score=10), 6)
        self.assertEqual(self.store.add('Alice', 6, daily_bonus=0, max_score=10), 10)
        # 到顶后不再增长，但仍返回上限分数
        self.assertEqual(self.store.add('Alice', 4, daily_bonus=0, max_score=10), 10)
        self.assertEqual(self.store.score('Alice'), 10)
        self.assertEqual(self.store.info('Alice')['chats'], 3)

    def test_daily_bonus_respects_cap(self):
        self.assertEqual(self.store.add('Bob', 9, daily_bonus=5, max_score=10), 10)

    def test_video_reason_cooldown_and_counter(self):
        self.assertEqual(self.store.add('Carol', 2, 'video', cooldown=60,
                                        daily_bonus=0, max_score=1000), 2)
        self.assertIsNone(self.store.add('Carol', 2, 'video', cooldown=60,
                                         daily_bonus=0, max_score=1000))
        info = self.store.info('Carol')
        self.assertEqual(info['score'], 2)
        self.assertEqual(info['videos'], 1)
        # 冷却为 0 时可直接再加
        self.assertEqual(self.store.add('Carol', 2, 'video', cooldown=0,
                                        daily_bonus=0, max_score=1000), 4)
        self.assertEqual(self.store.info('Carol')['videos'], 2)


class ControllerAffinityGains(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        c = Controller.__new__(Controller)
        c.config = AppConfig()
        c.config.misc.checkinTimeBonusEnabled = False
        c.config.misc.checkinMoneyMin = c.config.misc.checkinMoneyMax = 100
        c.config.misc.checkinItem = ''
        c.config.misc.checkinStreakBonus = 0
        c.config.misc.checkinAffinityBoostPercent = 100
        c.config.affinity.dailyGain = 0
        c.config.affinity.enabled = True
        c.config.affinity.maxScore = 100
        c.config.affinity.tierCount = 0
        c.config.affinity.chatGainMin = 1
        c.config.affinity.chatGainMax = 3
        c.affinity = AffinityStore(os.path.join(self.folder.name, 'affinity.json'))
        c.daily = DailyDB(os.path.join(self.folder.name, 'daily.db'))
        c._engine = SimpleNamespace(say=Mock(return_value=True),
                                    say_result=Mock(return_value=SendResult('submitted')))
        c.send_chat = Mock()
        c._post_ui = Mock()
        c._remember_sent = Mock()
        c._video_seen = {}
        self.c = c

    def tearDown(self):
        try:
            self.c.daily.close()
        except Exception:  # noqa: BLE001
            pass
        self.c = None
        storage.Database.close_all()
        self.folder.cleanup()

    def _checkin(self, player):
        lines = []
        info = self.c._do_checkin(player, reply=lines.append)
        return info, '\n'.join(lines)

    def _first_line(self, player):
        _, text = self._checkin(player)
        return text.splitlines()[0]

    def test_chat_gain_random_range_and_cooldown(self):
        c = self.c
        with patch('aafm_py.controller.random.randint', return_value=3) as rnd:
            c._on_ai_replied('Alice')
        rnd.assert_called_once_with(1, 3)
        self.assertEqual(c.affinity.score('Alice'), 3)
        # 冷却内不再加（即使调用了随机数，分数也不变）
        with patch('aafm_py.controller.random.randint', return_value=3):
            c._on_ai_replied('Alice')
        self.assertEqual(c.affinity.score('Alice'), 3)
        # 冷却结束后按新范围加
        c.affinity.data['players']['Alice']['lastChatAt'] = 0
        c.config.affinity.chatGainMin = c.config.affinity.chatGainMax = 2
        c._on_ai_replied('Alice')
        self.assertEqual(c.affinity.score('Alice'), 5)

    def test_chat_gain_respects_max_score(self):
        c = self.c
        c.config.affinity.maxScore = 4
        c.config.affinity.chatGainMin = c.config.affinity.chatGainMax = 10
        c._on_ai_replied('Bob')
        self.assertEqual(c.affinity.score('Bob'), 4)

    def test_chat_gain_zero_is_ignored(self):
        c = self.c
        c.config.affinity.chatGainMin = c.config.affinity.chatGainMax = 0
        c._on_ai_replied('Zero')
        self.assertEqual(c.affinity.score('Zero'), 0)

    def test_video_recommend_grants_affinity(self):
        c = self.c
        day_items = [{'id': 'BV1', 'title': 't', 'owner': 'o', 'link': 'l'}]
        with patch('aafm_py.bilibili.recommend_ex', return_value=(day_items, '')), \
                patch('aafm_py.controller.time.sleep'):
            c._video_worker('Steve', True)
        self.assertEqual(c.affinity.score('Steve'), 2)
        self.assertEqual(c.affinity.info('Steve')['videos'], 1)
        log_text = ' '.join(str(x) for x in c._post_ui.call_args_list)
        self.assertIn('视频推荐 +2', log_text)

    def test_video_recommend_cooldown_blocks_second_gain(self):
        c = self.c
        day_items = [{'id': 'BV1', 'title': 't', 'owner': 'o', 'link': 'l'}]
        with patch('aafm_py.bilibili.recommend_ex', return_value=(day_items, '')), \
                patch('aafm_py.controller.time.sleep'):
            c._video_worker('Steve', True)
            c._video_worker('Steve', True)
        self.assertEqual(c.affinity.score('Steve'), 2)
        self.assertEqual(c.affinity.info('Steve')['videos'], 1)

    def test_video_gain_can_be_disabled_or_zero(self):
        c = self.c
        day_items = [{'id': 'BV1', 'title': 't', 'owner': 'o', 'link': 'l'}]
        c.config.affinity.videoGain = 0
        with patch('aafm_py.bilibili.recommend_ex', return_value=(day_items, '')), \
                patch('aafm_py.controller.time.sleep'):
            c._video_worker('Steve', True)
        self.assertEqual(c.affinity.score('Steve'), 0)
        c.config.affinity.videoGain = 2
        c.config.affinity.enabled = False
        with patch('aafm_py.bilibili.recommend_ex', return_value=(day_items, '')), \
                patch('aafm_py.controller.time.sleep'):
            c._video_worker('Steve', True)
        self.assertEqual(c.affinity.score('Steve'), 0)

    def test_checkin_boost_by_affinity_tier(self):
        c = self.c
        c.config.misc.checkinItem = 'diamond'
        c.config.misc.checkinItemCount = 2
        c.config.misc.checkinText = 'T {tier}/{tiers} {affinity} {affinity_boost} {money}'
        # 0 分：第 1 档，无加成
        info, text = self._checkin('Carol')
        self.assertTrue(info.get('ok'))
        self.assertTrue(text.startswith('T 1/5 0 0 100'))
        self.assertEqual(c._engine.say_result.call_args.args[0], '/give Carol diamond 2')
        # 40 分：上限 100 → 第 3/5 档，+50%
        c.affinity.add('Bob', 40, daily_bonus=0, max_score=100)
        self.assertTrue(self._first_line('Bob').startswith('T 3/5 40 50 150'))
        # 100 分（上限）：第 5/5 档，+100% → 金币与物品都翻倍
        c.affinity.add('Alice', 100, daily_bonus=0, max_score=100)
        self.assertTrue(self._first_line('Alice').startswith('T 5/5 100 100 200'))
        self.assertEqual(c._engine.say_result.call_args.args[0], '/give Alice diamond 4')

    def test_checkin_boost_disabled_paths(self):
        c = self.c
        c.affinity.add('Alice', 100, daily_bonus=0, max_score=100)
        # 好感度总开关关闭 → 不加成
        c.config.affinity.enabled = False
        _, text = self._checkin('Alice')
        self.assertIn('100', text)
        self.assertNotIn('150', text)
        # 加成百分比为 0 → 不加成
        c.config.affinity.enabled = True
        c.config.misc.checkinAffinityBoostPercent = 0
        info, _ = self._checkin('Alice')
        self.assertFalse(info.get('ok'))       # 今天已签过
        self.assertEqual(c._engine.say_result.call_count, 1)  # 没重复发奖

    def test_checkin_item_count_rounds_half_up_with_boost(self):
        c = self.c
        c.config.misc.checkinItem = 'diamond'
        c.config.misc.checkinItemCount = 1
        # 第 2/10 档（上限 1000）：100 分 → 11% → 1*1.11 ≈ 1
        c.config.affinity.maxScore = 1000
        c.affinity.add('Dave', 150, daily_bonus=0, max_score=1000)   # 第 2 档, 11%
        _, text = self._checkin('Dave')
        self.assertEqual(c._engine.say_result.call_args.args[0], '/give Dave diamond 1')
        # 第 6/10 档：500 分 → 56% → 1*1.56 ≈ 2
        c.affinity.add('Erin', 500, daily_bonus=0, max_score=1000)
        _, text = self._checkin('Erin')
        self.assertEqual(c._engine.say_result.call_args.args[0], '/give Erin diamond 2')

    def test_affinity_query_shows_checkin_tier(self):
        c = self.c
        c.affinity.add('Alice', 40, daily_bonus=0, max_score=100)
        c._reply_to = Mock()
        c._reply_affinity('Alice', 'Alice', False)
        msg = c._reply_to.call_args.args[1]
        self.assertIn('签到档位 3/5', msg)
        self.assertIn('金币/物品 +50%', msg)


class AffinityConfigValidation(unittest.TestCase):
    def test_defaults_and_clamps(self):
        cfg = AffinityConfig()
        self.assertEqual((cfg.enabled, cfg.maxScore, cfg.chatGainMin, cfg.chatGainMax,
                          cfg.chatCooldownSeconds, cfg.songGain, cfg.videoGain,
                          cfg.videoCooldownSeconds, cfg.dailyGain, cfg.tierCount),
                         (True, 1000, 1, 3, 300, 2, 2, 60, 1, 0))
        cfg.chatGainMin, cfg.chatGainMax = 5, 2
        cfg.maxScore = -1
        cfg.videoGain = 999
        cfg.tierCount = 99999
        cfg.validate()
        self.assertEqual(cfg.chatGainMin, 2)
        self.assertEqual(cfg.chatGainMax, 5)
        self.assertEqual(cfg.maxScore, 0)
        self.assertEqual(cfg.videoGain, 100)
        self.assertEqual(cfg.tierCount, 2000)

    def test_misc_boost_clamp(self):
        misc = MiscConfig()
        self.assertEqual(misc.checkinAffinityBoostPercent, 100)
        misc.checkinAffinityBoostPercent = -5
        misc.validate()
        self.assertEqual(misc.checkinAffinityBoostPercent, 0)
        misc.checkinAffinityBoostPercent = 99999
        misc.validate()
        self.assertEqual(misc.checkinAffinityBoostPercent, 1000)

    def test_load_roundtrip_and_legacy_chat_gain(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'config.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'affinity': {'chatGain': 1}}, f)
            cfg = AppConfig.load(path)
            # 旧版固定 chatGain 字段不再生效 → 用新的 1~3 默认值
            self.assertEqual((cfg.affinity.chatGainMin, cfg.affinity.chatGainMax), (1, 3))
            self.assertEqual(cfg.affinity.maxScore, 1000)
            self.assertEqual(cfg.misc.checkinAffinityBoostPercent, 100)
            cfg.affinity.maxScore = 100
            cfg.affinity.videoGain = 4
            cfg.affinity.tierCount = 8
            cfg.misc.checkinAffinityBoostPercent = 150
            self.assertTrue(cfg.save(path))
            again = AppConfig.load(path)
            self.assertEqual(again.affinity.maxScore, 100)
            self.assertEqual(again.affinity.videoGain, 4)
            self.assertEqual(again.affinity.tierCount, 8)
            self.assertEqual(again.misc.checkinAffinityBoostPercent, 150)


if __name__ == '__main__':
    unittest.main()
