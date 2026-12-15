# -*- coding: utf-8 -*-
"""Audit regressions: chat dedupe/cursor, CTk config parity, installer naming, SSH safety."""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aafm_py.chatlog import ChatLogStore
from aafm_py.config import (AiPlayerConfig, AppConfig, OneBotConfig,
                            PromptTemplateManager)
from aafm_py.controller import Controller
from aafm_py.photo_server import PhotoServer


class FakeVar:
    def __init__(self, value=''):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeText:
    def __init__(self):
        self.value = ''

    def delete(self, *_args):
        self.value = ''

    def insert(self, _index, text):
        self.value += str(text or '')

    def get(self, *_args):
        return self.value


class ChatRegressionTests(unittest.TestCase):
    def test_record_chat_dedupe_keeps_different_sources(self):
        ctrl = Controller.__new__(Controller)
        ctrl.config = SimpleNamespace(chatlog=SimpleNamespace(
            enabled=True, colorCodes=True, playerKeywords=[],
            playerKeywordOnly=False, serverKeywords=[], serverKeywordOnly=False))
        ctrl._chat_dedupe = {}
        ctrl.chat_log = Mock()
        ctrl._is_self_name = lambda _name: False

        ctrl._record_chat('player', 'Alice', '同一句话')
        ctrl._record_chat('player', 'Bob', '同一句话')
        ctrl._record_chat('server', '', '同一句话', tag='公告')
        self.assertEqual(ctrl.chat_log.record.call_count, 3)

        # Same source + same text within 3 seconds is still deduplicated.
        ctrl._record_chat('player', 'Alice', '同一句话')
        self.assertEqual(ctrl.chat_log.record.call_count, 3)

    def test_chatlog_since_returns_oldest_batch_and_cursor_advances(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ChatLogStore(Path(tmp), max_entries=100)
            for i in range(5):
                store.record('player', 'Alice', 'm%d' % i)
            first = store.since(0, limit=2)
            self.assertEqual([m['id'] for m in first], [1, 2])
            second = store.since(int(first[-1]['id']), limit=2)
            self.assertEqual([m['id'] for m in second], [3, 4])
            third = store.since(int(second[-1]['id']), limit=2)
            self.assertEqual([m['id'] for m in third], [5])
            self.assertEqual(store.since(5, limit=2), [])
            self.assertEqual(store.last_id, 5)

    def test_chat_data_endpoint_paginates_without_skipping(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ChatLogStore(Path(tmp), max_entries=100)
            now = time.time()
            date = time.strftime('%Y-%m-%d', time.localtime(now))
            for i in range(5):
                store.record('player', 'Alice', 'msg-%d' % i, ts=now)
            srv = PhotoServer()
            srv.chat_log = store
            srv.start(host='127.0.0.1', port=0)
            port = srv._httpd.server_address[1]
            try:
                def get(path):
                    with urllib.request.urlopen(
                            'http://127.0.0.1:%d%s' % (port, path), timeout=5) as r:
                        return json.loads(r.read().decode('utf-8'))

                first = get('/chat/data?since=0&limit=2')
                self.assertEqual([m['id'] for m in first['messages']], [1, 2])
                self.assertEqual(first['last_id'], 2)
                second = get('/chat/data?since=%d&limit=2' % first['last_id'])
                self.assertEqual([m['id'] for m in second['messages']], [3, 4])
                self.assertEqual(second['last_id'], 4)
                third = get('/chat/data?since=%d&limit=2' % second['last_id'])
                self.assertEqual([m['id'] for m in third['messages']], [5])
                self.assertEqual(third['last_id'], 5)

                d1 = get('/chat/data?date=%s&since=0&limit=2' % date)
                self.assertEqual([m['id'] for m in d1['messages']], [1, 2])
                self.assertEqual(d1['last_id'], 2)
                d2 = get('/chat/data?date=%s&since=%d&limit=2' % (date, d1['last_id']))
                self.assertEqual([m['id'] for m in d2['messages']], [3, 4])
            finally:
                srv.stop()


class CtkConfigParityTests(unittest.TestCase):
    def _make_headless(self):
        from aafm_py.gui_ctk import CtkApp

        class HeadlessCtk(CtkApp):
            def __init__(self, cfg, ai):
                self.controller = SimpleNamespace(
                    config=cfg, ai_config=ai,
                    sync_roster_runtime=Mock(), set_ai_enabled=Mock(),
                    reload_ai_player=Mock(), clear_ai_context=Mock())

            def __getattr__(self, name):
                if name.startswith('var_'):
                    obj = FakeVar()
                    object.__setattr__(self, name, obj)
                    return obj
                if name.endswith('_box'):
                    obj = FakeText()
                    object.__setattr__(self, name, obj)
                    return obj
                raise AttributeError(name)

            def _refresh_qa(self):
                pass

            def _refresh_storage(self):
                pass

            def _refresh_chatlog_info(self):
                pass

            def _refresh_roster_list(self):
                pass

            def _refresh_templates(self):
                pass

            def _storage_vars_to_config(self):
                return self.controller.config.storage

        return HeadlessCtk

    def test_ctk_load_gather_roundtrip_covers_legacy_fields(self):
        cfg = AppConfig()
        ai = AiPlayerConfig()
        cfg.server.brand = 'brand-x'
        cfg.server.viewDistance = 'far'
        cfg.auth.type = 'littleskin'
        cfg.auth.username = 'BotX'
        cfg.auth.site = 'https://skin.example'
        cfg.auth.clientId = '1234'
        cfg.auth.clientSecret = 'client-secret'
        cfg.auth.redirectPort = 12345
        cfg.auth.profilesFolder = 'profiles'

        ai.enabled = True
        ai.templateName = 'tpl-x'
        ai.systemPrompt = 'sys prompt'
        ai.triggerRegex = '!ai'
        ai.triggerEnabled = False
        ai.maxReplyMessages = 7
        ai.maxCharsPerMessage = 123
        ai.restrictionEnabled = False
        ai.retryCount = 4
        ai.idleChatEnabled = True
        ai.idleChatItems = [{'text': 'hello world', 'min': 5, 'max': 10}]
        ai.idleChatCountMin = 2
        ai.idleChatCountMax = 3
        ai.searchEnabled = True
        ai.searchProvider = 'duckduckgo'
        ai.searchApiUrl = 'https://search.example'
        ai.searchApiKey = 'search-key'
        ai.searchMaxResults = 9
        ai.searchTriggerRegex = '!search'
        ai.imageGenerationEnabled = True
        ai.imageModel = 'image-x'
        ai.blockedRegexPatterns = ['bad', 'worse']
        ai.blockedPlayers = [{'name': 'BlockedOne'}]

        cfg.quiz.enabled = False
        cfg.autoeat.enabled = False
        cfg.commandBlock.enabled = False
        cfg.commandBlock.commands = ['pay', 'op']
        cfg.commandBlock.message = '&cblocked'
        cfg.healthAlert.enabled = True
        cfg.healthAlert.threshold = 8
        cfg.healthAlert.cooldownSeconds = 45
        cfg.healthAlert.message = '&elow hp'
        cfg.verify.enabled = True
        cfg.verify.titleKeyword = 'TitleX'
        cfg.verify.nameKeyword = 'ItemX'
        cfg.verify.clickDelayMs = 333
        cfg.logForward.enabled = True
        cfg.logForward.format = '&7log {log}'
        cfg.logForward.levels = ['error', 'warn']

        cfg.roster.enabled = False
        cfg.roster.personalityEnabled = False
        cfg.roster.aliasEnabled = False
        cfg.roster.researchIntervalSeconds = 99

        cfg.qq.enabled = True
        cfg.qq.framework = 'napcat'
        cfg.qq.snowluma = OneBotConfig(launcherPath='snow-path', url='ws://snow:1')
        cfg.qq.napcat = OneBotConfig(
            launcherPath='nap-path', mode='reverse', url='ws://nap:2',
            accessToken='nap-token', listenHost='127.0.0.1', listenPort=3999,
            autoConfigNewAccounts=False)
        cfg.qq.groups = ['10001', '10002']
        cfg.qq.format = '&7[{group}][{name}] {message}'
        cfg.qq.toolTrigger = '[工具]'
        cfg.qq.qqToMcEnabled = False
        cfg.qq.forwardRequireToolTrigger = True
        cfg.qq.mcToQqEnabled = True
        cfg.qq.mcTrigger = '[sent]'
        cfg.qq.mcTargetGroup = '20001'
        cfg.qq.mcFormat = '[MC] {player}: {message}'
        cfg.qq.mcCooldownSeconds = 7
        cfg.qq.mcSuccessMsg = '&aok @{player}'
        cfg.qq.mcFailureMsg = '&cfail @{player}'
        cfg.qq.imageAsLink = True
        cfg.qq.imageHttpHost = '127.0.0.1'
        cfg.qq.imageHttpPort = 8999
        cfg.qq.imagePublicBase = 'https://img.example'
        cfg.qq.webApiEnabled = True
        cfg.qq.webApiToken = 'web-token'
        cfg.qq.webMode = 'relay'
        cfg.qq.imagePreserveName = True
        cfg.qq.mediaMaxMB = 123
        cfg.qq.mediaMinFreeMB = 456
        cfg.qq.mediaAutoClean = False
        cfg.qq.mediaKeepDays = 11
        cfg.qq.mediaMaxTotalMB = 2048
        cfg.qq.autoReconnect = False
        cfg.qq.healthCheckSeconds = 44

        cfg.reconnect.customTriggers = ['kick one', 'kick two']
        cfg.reconnect.onlineReconnectIntervalSeconds = 77

        cfg.song.trigger = '[歌]'
        cfg.song.stopWord = '停'
        cfg.song.replyEnabled = False
        cfg.song.postPlayLink = False
        cfg.song.instantPlay = False
        cfg.song.privatePlay = False
        cfg.song.modUrl = 'https://mod.example'
        cfg.song.replyText = 'reply {url}'
        cfg.song.replyCooldownSeconds = 12
        cfg.song.neteaseCookie = 'MUSIC_U=abc'
        cfg.song.playText = '{player} -> {music}'

        misc = cfg.misc
        misc.videoEnabled = False
        misc.videoSource = 'fav'
        misc.videoCount = 3
        misc.videoCooldownSeconds = 31
        misc.videoTitle = 'title {player}'
        misc.videoItemText = '{index} {title}'
        misc.videoCoolText = 'cool {wait}'
        misc.videoFailText = 'fail'
        misc.biliCookie = 'SESSDATA=1'
        misc.biliFavMediaId = 987654
        misc.biliFavName = 'favorites'
        misc.luckEnabled = False
        misc.luckMax = 88
        misc.luckText = 'luck {player} {value}'
        misc.checkinEnabled = False
        misc.checkinMoneyMin = 11
        misc.checkinMoneyMax = 22
        misc.checkinStreakBonus = 3
        misc.checkinItem = 'diamond'
        misc.checkinItemCount = 4
        misc.checkinMoneyCmd = 'eco give {player} {value}'
        misc.checkinItemCmd = 'give {player} {item} {count}'
        misc.checkinText = 'checkin {player}'
        misc.checkinRepeatText = 'repeat {player}'
        misc.checkinOffText = 'off'
        misc.fortuneEnabled = False
        misc.fortuneTitle = 'fortune {player} {level}'
        misc.fortuneYiPrefix = 'yes-'
        misc.fortuneJiPrefix = 'no-'
        misc.massGapSeconds = 0.75
        misc.massSkipSelf = False
        misc.mcChatPrintEnabled = True
        misc.mcChatPrinterName = 'XP-58'
        misc.mcChatPaperWidth = 80
        misc.mcChatPrintIgnoreCommands = False
        misc.mcChatPrintMaxPerMinute = 30
        misc.mcChatPrintDryRun = True

        cfg.appearance.backgroundImage = 'C:/tmp/bg.png'
        cfg.appearance.backgroundDarkness = 55
        cfg.appearance.textTheme = 'light'

        cfg.validate()
        ai.validate()
        cfg.save = Mock(return_value=True)
        ai.save = Mock(return_value=True)
        expected_cfg = cfg.to_dict()
        expected_ai = ai.to_dict()

        gui = self._make_headless()(cfg, ai)
        with patch.object(PromptTemplateManager, 'save', return_value=True):
            gui._load_config()
            # _refresh_templates is stubbed, so restore the loaded template name.
            gui.var_template.set(ai.templateName)
            self.assertTrue(gui._gather_config())
        self.assertEqual(cfg.to_dict(), expected_cfg)
        self.assertEqual(ai.to_dict(), expected_ai)

    def test_bot_trigger_samples_default_and_multiple_triggers(self):
        cfg, ai = AppConfig(), AiPlayerConfig()
        gui = self._make_headless()(cfg, ai)
        from aafm_py.ai_player import _compile_trigger
        for regex in ('(?i)^(ai|@ai)[，, ]', '[DiaoHelper],@DiaoHelper', '@helper'):
            ai.triggerRegex = regex
            trigger = gui._bot_trigger()
            first = regex.split(',')[0] if regex.startswith('[') else regex
            if regex == '(?i)^(ai|@ai)[，, ]':
                first = regex
            self.assertTrue(_compile_trigger(first).search(trigger + '视频推荐'),
                            (regex, trigger))


class InstallerAndSshTests(unittest.TestCase):
    def test_installer_collects_only_canonical_mod_jar_names(self):
        path = Path(__file__).resolve().parents[1] / 'installer' / 'build_installer.py'
        spec = importlib.util.spec_from_file_location('test_build_installer', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / 'mc-song-mod' / 'dist'
            dist.mkdir(parents=True)
            good = 'AI-Helper-In-Minecraft-0.3.10-fixed-Client-1.21.11.jar'
            (dist / good).write_bytes(b'good')
            (dist / 'AI-Helper-In-Minecraft_0.3.10_1.21.11.jar').write_bytes(b'old')
            (dist / 'Song_0.1.0_1.21.11.jar').write_bytes(b'old')
            with patch.object(module, 'ROOT', root), \
                    patch.object(module, 'PAYLOAD', root / 'payload'), \
                    patch.object(module, 'ROOT_FILES', []), \
                    patch.object(module, 'ROOT_DIRS', []), \
                    patch.object(module, 'log'):
                module.stage_app()
            jars = sorted(p.name for p in (root / 'payload' / 'Mod').glob('*.jar'))
            self.assertEqual(jars, [good])
        self.assertEqual(module.CLIENT_GAME_VERSION, '1.21.1-26.2')

    def test_ssh_requires_known_hosts_and_does_not_pass_password_to_tasks(self):
        from tools import deploy_ssh
        results = []

        class FakeSSHClient:
            def __init__(self):
                self.policy = None
                self.host_keys = None
                self.system_keys = False
                self.connected = None

            def load_host_keys(self, path):
                self.host_keys = path

            def load_system_host_keys(self):
                self.system_keys = True

            def set_missing_host_key_policy(self, policy):
                self.policy = policy

            def connect(self, *args, **kwargs):
                self.connected = (args, kwargs)

            def close(self):
                pass

        policy = object()

        class FakeParamiko:
            SSHClient = FakeSSHClient
            RejectPolicy = staticmethod(lambda: policy)

        with patch.dict(sys.modules, {'paramiko': FakeParamiko}), \
                patch.dict(os.environ, {}, clear=False):
            os.environ.pop('AHIM_SSH_KNOWN_HOSTS', None)
            cli = deploy_ssh.connect('example', 'user', 'pw', known_hosts='C:/keys/known_hosts')
            self.assertEqual(cli.policy, policy)
            self.assertEqual(cli.host_keys, 'C:/keys/known_hosts')
            self.assertFalse(cli.system_keys)
            cli2 = deploy_ssh.connect('example', 'user', 'pw')
            self.assertEqual(cli2.policy, policy)
            self.assertTrue(cli2.system_keys)
            results.extend([cli, cli2])

        class FakeFile:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def write(self, _data):
                pass

        class FakeSftp:
            def file(self, _path, _mode='r'):
                return FakeFile()

            def close(self):
                pass

        cli = SimpleNamespace(open_sftp=lambda: FakeSftp())
        with patch.object(deploy_ssh, 'run', return_value=('', 0)) as run, \
                patch.object(deploy_ssh.time, 'sleep'):
            deploy_ssh.ps_connect(cli)
            deploy_ssh.ps_restart(cli, 'C:/AIHelper', 'python')
        commands = [call.args[1] for call in run.call_args_list]
        joined = '\n'.join(commands)
        self.assertNotIn('/rp ', joined)
        self.assertNotIn('/ru ', joined)
        self.assertNotIn('pw', joined)


if __name__ == '__main__':
    unittest.main()
