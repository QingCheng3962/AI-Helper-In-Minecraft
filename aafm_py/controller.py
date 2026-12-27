"""Controller tying the bot engine, AI player and UI together."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import random
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .ai_player import AiPlayer, _BRACKET_LITERAL, _compile_trigger, _split_top_level_commas
from .affinity import AffinityStore, tier_boost_percent
from .dailydb import DailyDB
from . import dbbackend, docbook, hud, storage
from .bot_engine import BotEngine, BASE_DIR, SendResult
from .config import (AiPlayerConfig, AppConfig, BOOK_PROGRESS_FILE,
                     DEFAULT_BASE_URLS, checkin_time_bonus_percent,
                     load_auth_profile, save_json)
from .log_saver import LogSaver
from .mc_text import mc_len as _mc_len, mc_clip as _mc_clip
from .photo_server import (PHOTO_DIR, PhotoServer, cleanup_media_dir,
                           save_image_bytes)
from .qq_engine import QqEngine
from .roster import Roster, RosterError

NAPCAT_DIR = os.path.join(BASE_DIR, 'NapCat')
NAPCAT_INNER_DIR = os.path.join(NAPCAT_DIR, 'napcat')
NAPCAT_LAUNCHER = os.path.join(NAPCAT_INNER_DIR, 'launcher-win10.bat')
NAPCAT_CACHE_DIR = os.path.join(NAPCAT_INNER_DIR, 'cache')
NAPCAT_CONFIG_DIR = os.path.join(NAPCAT_INNER_DIR, 'config')
QQ_ACCOUNTS_FILE = os.path.join(BASE_DIR, 'qq_accounts.json')
QQ_BINDINGS_FILE = os.path.join(BASE_DIR, 'qq_bindings.json')
QQ_POINTS_FILE = os.path.join(BASE_DIR, 'qq_points.json')
QQ_CARDS_FILE = os.path.join(BASE_DIR, 'qq_cards.json')
# QQ 群内绑定游戏账号规则（v0.4.4）：冷却 / 积分 / 文案都在杂项配置 misc.qqBind* 里
QQ_GAME_ID_RE = re.compile(r'^[A-Za-z0-9_]{1,16}$')

# Phrases that indicate the LittleSkin / yggdrasil session became invalid and a
# fresh login is needed. Matched (case-insensitively) against engine errors and
# pre-login kicks.
AUTH_FAIL_HINTS = (
    'invalid access token',
    'invalid session',
    'access token',
    'token invalid',
    '令牌无效',
    'token 无效',
    '登录失效',
    '登录已过期',
    '请重新登录',
    '重新登录',
    'session expired',
    'unauthorized',
    'bad login',
    'login failed',
    'failed to verify',
    '身份验证失败',
)

# 伺服器登入/等待區卡住時的兜底超時（秒）：引擎連上但一直沒 spawn 就斷開重連。
LOGIN_STUCK_TIMEOUT_SECONDS = 90
# 服務端提示「認證完成但自動連接目標伺服器失敗」→ 不等超時直接重連。
BUILTIN_RECONNECT_TRIGGERS = (
    'auto-connecting to the target server failed',
)


def _qq_mode_label(qq) -> str:
    ep = qq.active() if hasattr(qq, 'active') else qq
    if ep.mode == 'reverse':
        return f'反向监听 {ep.listenHost}:{ep.listenPort}'
    return f'正向连接 {ep.url}'


def _resolve_llm_endpoint(provider: str, base: str) -> str:
    """Full chat endpoint mirroring llm.py (so the quiz uses the global config)."""
    b = (base or '').strip().rstrip('/')
    if not b:
        return ''
    provider = (provider or 'openai').lower()
    if provider == 'anthropic':
        return b if b.endswith('/v1/messages') else b + '/v1/messages'
    if b.endswith('/chat/completions'):
        return b
    return b + '/chat/completions'


_MC_COLOR_RE = re.compile(
    r'(?:&|§)x(?:[&§]?[0-9a-fA-F]){6}'
    r'|(?:&|§)#[0-9a-fA-F]{6}'
    r'|(?:&|§)[0-9a-fk-orA-FK-OR]')

# 客户端 Mod 的 SentQ 发送框会发 ``[SentQ]xxxx``；服务端兼容它和 ``[Bot]xxxx`` 两种写法，
# 解析前统一换成 ``[Bot]`` 交给原有逻辑。
_SENTQ_RE = re.compile(r'\[SentQ\]', re.I)

# qq_engine.js 用私有区字符标记「真图片/真视频」，避免群友在正文里打
# ``[图片]`` / ``[视频]`` 时把真正的链接“吃掉”。
QQ_IMAGE_TOKEN = '\ue000'
QQ_VIDEO_TOKEN = '\ue001'

# 玩家说明书（docs/help-player.md）的 GitHub 网页地址，游戏内帮助末尾直接给出链接，
# 玩家点开就是排版好的说明，不用去翻本地文件。
HELP_PAGE_URL = 'https://github.com/QingCheng3962/AI-Helper-In-Minecraft/blob/main/docs/help-player.md'


class _MediaTooLarge(Exception):
    """媒体超过单文件大小上限（由配置决定）。"""


def _escape_mc_codes(text: str) -> str:
    """Neutralise Minecraft colour codes coming from QQ user text.

    ``&`` is visually preserved as the full-width ``＆`` so a QQ user cannot
    recolour / spoof the relayed chat line with ``&c`` / ``§c``.
    """
    return str(text or '').replace('&', '＆').replace('§', '?')


_MC_URL_ILLEGAL_RE = re.compile(r'(https?://[^\s\[\]{}"<>\\^`|]+)(?=[\[\]{}"<>\\^`|])')
_QQ_AT_RE = re.compile(r'(?<![\w@])@(\d{5,12})(?!\w)')


def _separate_mc_urls(text: str) -> str:
    """Insert a space between a URL and a following URI-illegal character.

    Some servers build a click event with ``URI.create(url)``; a URL glued to a
    QQ emoticon code such as ``x.gif[哭]`` makes ``[`` part of the URL and the
    whole system-chat packet fails to encode. Images/emotes are the common
    trigger, but user-typed URLs are handled here too.
    """
    return _MC_URL_ILLEGAL_RE.sub(r'\1 ', str(text or ''))


def _strip_mc_codes(text: str) -> str:
    """Drop Minecraft legacy color/format codes (&a, §c, &x&f&f&0&0&0&0...)."""
    return _MC_COLOR_RE.sub('', text or '')


def _sanitize_text(value) -> str:
    """Replace transport-breaking characters (control chars, lone surrogates,
    Unicode noncharacters) with '?'. Normal text, emoji and '&' codes survive."""
    s = '' if value is None else str(value)
    out = []
    for ch in s:
        o = ord(ch)
        if o < 0x20 or o == 0x7F or 0x80 <= o <= 0x9F or o in (0xFFFE, 0xFFFF) \
                or 0xD800 <= o <= 0xDFFF:
            out.append('?')
        else:
            out.append(ch)
    return ''.join(out)


def _is_auth_failure(text: str) -> bool:
    if not text:
        return False
    low = str(text).lower()
    for hint in AUTH_FAIL_HINTS:
        if hint in low:
            return True
    return False


# 机器人自己发到公屏的播放数据里一定有音频直链；带直链的消息一律不再当成新点歌（防自触发死循环）。
_AUDIO_URL_RE = re.compile(r'https?://\S*(?:music\.126\.net|\.mp3|\.m4a|\.flac)', re.I)

# 直链混淆：公屏的链接过滤会把 http(s):// 整条替换成「[链接]」，所以机器人把直链
# ①去掉 query ②去掉协议头（¤=http、¥=https）③把 . / : 换成安全字符，客户端 Mod 还原。
URL_MARK_HTTP = '¤'
URL_MARK_HTTPS = '¥'


class Controller:
    # 支持转成公屏链接的媒体扩展名（图片 + 视频）。
    _MEDIA_EXTS = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp',
                   '.mp4', '.m4v', '.mov')

    def _configure_storage(self) -> None:
        """按配置决定本地/MySQL；MySQL 连不上就本次退回本地，不挡启动。"""
        spec = getattr(self.config, 'storage', None)
        if spec is None or str(getattr(spec, 'mode', 'local')).lower() != 'mysql':
            dbbackend.configure(None)
            return
        try:
            dbbackend.probe(spec)
        except Exception as e:  # noqa: BLE001
            self.storage_error = str(e)
            print('[mcai] MySQL 连接失败，本次使用本地存储：%s' % e)
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': 'MySQL 连接失败，本次已回退本地 SQLite：%s' % e})
            dbbackend.configure(None)
            return
        dbbackend.configure(spec)

    def __init__(self) -> None:
        self.config: AppConfig = AppConfig.load()
        self.ai_config: AiPlayerConfig = AiPlayerConfig.load()
        self.ui_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()

        # ---- 存储方式：本地 SQLite（默认）/ MySQL；选 MySQL 先探活，失败本次回退本地 ----
        self.storage_error = ''
        self._configure_storage()

        self.roster = Roster(enabled=self.config.roster.enabled)
        self._load_roster_files()

        self._bot_events: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._engine = BotEngine(cwd=BASE_DIR, on_event=self._on_bot_event)
        self.ai_player: Optional[AiPlayer] = None

        self._qq_events: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._qq = QqEngine(cwd=BASE_DIR, on_event=self._on_qq_event)
        self._qq_connected = False
        self._qq_last_state: Optional[str] = None
        self._qq_pending_relays: List[str] = []
        self._qq_relay_warn_at = 0.0
        self._snowluma_uin = ''
        self._last_mc_to_qq_time = 0.0
        # QQ 群「睡觉」彩蛋：冷却时间戳 / 锁 / OCR 结果缓存（按图片 md5）
        self._last_sleep_meme_at = 0.0
        self._sleep_meme_lock = threading.Lock()
        self._sleep_ocr_cache: Dict[str, str] = {}
        self._last_health_alert = 0.0
        self._song_reply_at: Dict[str, float] = {}
        self._song_posted_at: Dict[str, float] = {}
        # 视频推荐：**全服共用一个** 30 秒冷却（谁点都算，过了再点就换一批新的）
        self._video_last_at: float = 0.0
        # 在线玩家名单（引擎 spawn / players 事件更新；群发私信用）
        self._player_list: List[str] = []
        self._players_req_at: float = 0.0
        self._players_got_at: float = 0.0
        self._players_req_seq: int = 0
        self._players_req_id: int = 0
        self._mass_running: bool = False
        # 媒体自动清理（每小时最多跑一次）
        self._last_media_cleanup: float = 0.0
        # Minecraft 聊天小票机：后台队列 + 限速（不阻塞 MC 事件线程）
        self._receipt_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=200)
        self._receipt_thread: Optional[threading.Thread] = None
        self._receipt_stop = threading.Event()
        self._receipt_last_at = 0.0
        self._receipt_times: List[float] = []
        self._receipt_error_at = 0.0
        self._receipt_full_warn_at = 0.0
        self._receipt_rate_warn_at = 0.0
        # 最近发过的歌：key -> (时间, 队列条目快照)。同一首歌又被点时直接复用，**不再搜一遍**
        # （链接里带的 id: 还能让 Mod 自己兜底重取）。
        self._song_recent: Dict[str, Any] = {}
        # 点歌播放队列（机器人真队列：按歌长依次播放）
        self._song_queue: List[Dict[str, Any]] = []
        self._song_current: Optional[Dict[str, Any]] = None
        self._song_next_at = 0.0
        self._song_seq = 0
        self._song_lock = threading.RLock()
        self._song_epoch = 0
        self._song_player_epochs: Dict[str, int] = {}
        # 「一起听」：谁正在听哪首歌（机器人发出播放数据时记账；键 = 玩家名 casefold）
        self._song_listeners: Dict[str, Dict[str, Any]] = {}
        self._qq_nicknames: Dict[str, str] = {}
        self._load_qq_accounts()
        self._photo = PhotoServer()
        # ---- 聊天记录（/chat）：所有玩家发言 + 服务器公告 ----
        from .chatlog import ChatLogStore
        self.chat_log = ChatLogStore(max_entries=getattr(self.config.chatlog, 'maxEntries', 50000))
        self._photo.chat_log = self.chat_log
        self._photo.chat_title = getattr(self.config.chatlog, 'pageTitle', '服务器聊天记录')
        self._sync_chat_avatars()
        # 网页上的「上传日志」：开关与大小上限实时读配置，GUI 改完立刻生效（不用重启）
        self._photo.chat_upload_policy = lambda: (
            bool(getattr(self.config.chatlog, 'enabled', True)
                 and getattr(self.config.chatlog, 'allowUpload', True)),
            int(getattr(self.config.chatlog, 'uploadMaxKb', 512)) * 1024,
        )
        # 上传审核：开启后玩家上传进待审队列，管理员在 /chat/studio 通过才入档
        self._photo.chat_review_policy = lambda: (
            bool(getattr(self.config.chatlog, 'enabled', True))
            and bool(getattr(self.config.chatlog, 'reviewUpload', False))
        )
        # 服务器公告命中词（上传解析与 /chat/studio 说明页共用）
        self._photo.chat_server_words_policy = lambda: list(
            getattr(self.config.chatlog, 'serverKeywords', []) or [])
        try:
            self._photo.pending_store().max_files = 200
        except Exception:  # noqa: BLE001
            pass
        self._chat_dedupe: Dict[Tuple[str, str, str, str], float] = {}
        # ---- 问答（聊天抢答）：SQLite 题库/记录 + 出题状态机 ----
        from .quiz import QuizStore, QuizEngine
        self.quiz_store = QuizStore(Path(BASE_DIR) / 'quiz.db')
        self.quiz = QuizEngine(
            self.quiz_store,
            lambda: self.config.qa,
            send_chat=self.send_chat,
            send_private=self._quiz_private,
            send_actionbar=None,
            send_title=None,
            run_commands=self._quiz_reward_commands,
            post_log=lambda m: self._post_ui({'kind': 'log', 'level': 'quiz',
                                              'message': '[问答] ' + str(m)}),
        )
        # 点歌 HTTP API（/api/song/*）：Mod/网页/脚本可以不走聊天直接点歌
        self._public_base_cache = ''

        self.log_saver = LogSaver(BASE_DIR)
        # 好感度（[触发词]好感度 查询；聊天/点歌慢慢涨）
        self.affinity = AffinityStore(os.path.join(BASE_DIR, 'affinity.json'))
        # 每日数据（SQLite）：当日幸运值 + 当日签到。重启不会改写；
        # 跨天自动「备份 → 删除 → 重建」，旧库存到 db_backup/db_backup_<时间>.db
        self.daily = DailyDB(os.path.join(BASE_DIR, 'daily.db'),
                             os.path.join(BASE_DIR, 'db_backup'))

        self._worker: Optional[threading.Thread] = None
        self._running = False
        self._connected = False
        self._connecting = False
        self._bot_username: Optional[str] = None
        self._relogin_triggered = False
        # 等待瀏覽器重登期間不跑普通重連；重新 connect() 或手動斷開時清除。
        self._relogin_wait = False
        # connect() 起算，spawn 時清零；超過 LOGIN_STUCK_TIMEOUT_SECONDS 視為卡死。
        self._login_started_at: Optional[float] = None

        # 扩展功能（v0.4.3）：[Bot]坐标 / 时间 / 史莱姆区块 的状态回报 + 投影打印状态
        self._bot_state_req = 0
        self._bot_state_pending: Dict[int, Dict[str, Any]] = {}
        self._printer_running = False
        self._printer_last_progress: Dict[str, Any] = {}

        # Auto reconnect / kick handling.
        self._manual_disconnect = False
        self._reconnect_at: Optional[float] = None
        self._reconnect_attempts = 0
        self._keep_retry_deadline: Optional[float] = None
        self._kick_lobby_pending = False
        self._lobby_at: Optional[float] = None
        # 外置登录 / 网络服务异常时进入退避重试（避免刷屏 + 打风暴）。
        self._service_outage: Optional[str] = None
        self._service_error_count = 0
        self._last_service_error_log = 0.0
        self._proactive_at: Optional[float] = None
        self._auto_lobby_at: Optional[float] = None
        self._online_next_check: Optional[float] = None
        self._online_retry_at: Optional[float] = None

        self.check_updates_async()
        threading.Thread(target=self._napcat_config_loop, daemon=True).start()
        threading.Thread(target=self._log_save_loop, daemon=True).start()

    # ------------------------------------------------------------------
    # Log persistence loop (daily rollover)
    # ------------------------------------------------------------------
    def _log_save_loop(self) -> None:
        while True:
            try:
                self.tick_log_save()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(30)

    # ------------------------------------------------------------------
    # Auto-configure OneBot network for newly scanned QQ accounts
    # ------------------------------------------------------------------
    def _napcat_config_loop(self) -> None:
        # First pass shortly after startup, then poll for new accounts.
        while True:
            try:
                # Auto-writing the OneBot config only applies to NapCat; SnowLuma
                # is configured through its own WebUI.
                if self.config.qq.napcat.autoConfigNewAccounts and self.config.qq.framework == 'napcat':
                    self._ensure_napcat_configs()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(5)

    def _desired_network(self):
        """Build the WS server/client entry from the NapCat settings."""
        cfg = self.config.qq.napcat
        if cfg.mode == 'reverse':
            host = cfg.listenHost or '0.0.0.0'
            if host in ('0.0.0.0', '::'):
                host = '127.0.0.1'
            client = {
                'name': 'mc-relay',
                'enable': True,
                'url': f'ws://{host}:{int(cfg.listenPort)}/onebot/v11/ws',
                'messagePostFormat': 'array',
                'reportSelfMessage': False,
                'reconnectInterval': 5000,
                'token': cfg.accessToken or '',
                'debug': False,
                'heartInterval': 30000,
                'verifyCertificate': True,
            }
            return None, client
        # forward (default): NapCat runs the WS server we connect to.
        parsed = urllib.parse.urlparse(cfg.url or 'ws://127.0.0.1:3001')
        host = parsed.hostname or '127.0.0.1'
        try:
            port = parsed.port or 3001
        except ValueError:
            port = 3001
        token = cfg.accessToken or ''
        if not token and parsed.query:
            for kv in parsed.query.split('&'):
                if kv.startswith('access_token='):
                    token = urllib.parse.unquote(kv.split('=', 1)[1])
        server = {
            'name': 'mc-relay',
            'enable': True,
            'host': host,
            'port': int(port),
            'messagePostFormat': 'array',
            'reportSelfMessage': False,
            'token': token,
            'enableForcePushEvent': True,
            'debug': False,
            'heartInterval': 30000,
        }
        return server, None

    def _ensure_napcat_configs(self) -> None:
        d = self._napcat_config_dir()
        if not os.path.isdir(d):
            return
        uins = set()
        for name in os.listdir(d):
            m = re.match(r'(?:onebot11|napcat|napcat_protocol)_(\d+)\.json$', name)
            if m:
                uins.add(m.group(1))
        for uin in uins:
            self._ensure_account_config(d, uin)

    def _ensure_account_config(self, d: str, uin: str) -> None:
        # Core + protocol configs (NapCat normally creates these itself).
        core_path = os.path.join(d, f'napcat_{uin}.json')
        if not os.path.exists(core_path):
            self._write_json(core_path, {
                'fileLog': False, 'consoleLog': True, 'fileLogLevel': 'debug',
                'consoleLogLevel': 'info', 'packetBackend': 'auto', 'packetServer': '',
                'o3HookMode': 1, 'bypass': {
                    'hook': False, 'window': False, 'module': False,
                    'process': False, 'container': False, 'js': False},
                'autoTimeSync': True,
            })
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[NapCat] 已为账号 {uin} 生成 napcat_{uin}.json'})
        proto_path = os.path.join(d, f'napcat_protocol_{uin}.json')
        if not os.path.exists(proto_path):
            self._write_json(proto_path, {
                'enable': False,
                'network': {'httpServers': [], 'websocketServers': [], 'websocketClients': []},
            })

        # OneBot network config: make sure our relay is present and enabled.
        path = os.path.join(d, f'onebot11_{uin}.json')
        data = {}
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except Exception:  # noqa: BLE001
                return  # never clobber a file we can't parse
        if not isinstance(data, dict):
            data = {}
        data.setdefault('musicSignUrl', '')
        data.setdefault('enableLocalFile2Url', False)
        data.setdefault('parseMultMsg', False)
        data.setdefault('imageDownloadProxy', '')
        data.setdefault('timeout', {
            'baseTimeout': 10000, 'uploadSpeedKBps': 256,
            'downloadSpeedKBps': 256, 'maxTimeout': 1800000})
        net = data.get('network')
        if not isinstance(net, dict):
            net = {}
            data['network'] = net
        for key in ('httpServers', 'httpSseServers', 'httpClients', 'websocketClients', 'plugins'):
            if not isinstance(net.get(key), list):
                net[key] = []
        servers = net.get('websocketServers')
        if not isinstance(servers, list):
            servers = []
            net['websocketServers'] = servers

        server, client = self._desired_network()
        changed = False
        if server is not None:
            exists = any(isinstance(s, dict) and s.get('name') == 'mc-relay'
                         and int(s.get('port') or 0) == server['port']
                         for s in servers)
            if not exists:
                servers.append(server)
                changed = True
        if client is not None:
            clients = net['websocketClients']
            exists = any(isinstance(c, dict) and c.get('name') == 'mc-relay'
                         and c.get('url') == client['url']
                         for c in clients)
            if not exists:
                clients.append(client)
                changed = True

        if changed or not os.path.exists(path):
            self._write_json(path, data)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[NapCat] 已为账号 {uin} 写入 OneBot 转述配置。'})

    @staticmethod
    def _write_json(path: str, data: Dict[str, Any]) -> None:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    # ------------------------------------------------------------------
    # Online update check
    # ------------------------------------------------------------------
    def check_updates_async(self) -> None:
        """Check NapCat / this program for updates in the background."""
        def worker():
            try:
                from . import updater
                updater.check_updates(
                    lambda level, msg: self._post_ui({'kind': 'log', 'level': level, 'message': msg}))
            except Exception as e:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': '[更新] 检查失败（可忽略）: ' + str(e)})
        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Connection control
    # ------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self._connected and self._engine.running

    def _bot_in_game(self) -> bool:
        """机器人是否真正进入了服务器（已 spawn 且不在重连/连接中）。

        仅判断 engine.running 不够：重连的「正在连接...」阶段子进程已启动，
        但角色还在认证/等待进服，此时发送奖励命令只会堆在 Node 队列里，
        一旦这次连接失败就丢失。因此奖励发放统一用这个更严格的条件。
        """
        eng = getattr(self, '_engine', None)
        if eng is None or not getattr(eng, 'running', True):
            return False
        if getattr(self, '_connecting', False):
            return False
        if getattr(self, '_reconnect_at', None) is not None:
            return False
        # 兼容测试里 __new__ 构造、未设置 _connected 的控制器。
        return bool(getattr(self, '_connected', True))

    @property
    def connecting(self) -> bool:
        return self._connecting

    def connect(self) -> None:
        if self._connecting or self.connected:
            return
        self._relogin_triggered = False
        self._relogin_wait = False
        self._login_started_at = None
        self._manual_disconnect = False
        self._reconnect_at = None
        self._keep_retry_deadline = None
        self._persist_config(self.config)
        self._persist_config(self.ai_config)
        self._connecting = True
        self._connected = False
        self._post_ui({'kind': 'status', 'text': '正在连接...'})

        runtime = self._build_runtime_config()
        try:
            self._engine.start(runtime)
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'status', 'text': f'启动失败: {e}'})
            self._connecting = False
            return
        self._login_started_at = time.time()

        if self.ai_player:
            # Reuse the bounded worker across reconnects; a slow old request
            # must not create an additional worker on each connection attempt.
            self.ai_player.set_online(False)
            self.ai_player.reload(self.ai_config)
        else:
            self.ai_player = AiPlayer(
                self.ai_config,
                on_send_chat=self._on_ai_send_chat,
                log=lambda m: self._post_ui({'kind': 'log', 'level': 'ai', 'message': m}),
                error=lambda m: self._post_ui({'kind': 'log', 'level': 'error', 'message': m}),
                roster=self.roster,
                on_reply=self._on_ai_replied,
            )
            self.ai_player.set_online(False)
        if self._bot_username:
            self.ai_player.set_bot_username(self._bot_username)

        if self.config.qq.enabled and not self._qq.running:
            self._start_qq()

        self._running = True
        self._ensure_worker()

    def _ensure_worker(self) -> None:
        """Start the event loop if it is not already running."""
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._worker_loop, daemon=True)
            self._worker.start()

    def disconnect(self) -> None:
        self._manual_disconnect = True
        self._relogin_wait = False
        self._login_started_at = None
        self._reconnect_at = None
        self._lobby_at = None
        self._kick_lobby_pending = False
        self._running = False
        self._connecting = False
        self._connected = False
        if self.ai_player:
            self.ai_player.stop_now()
            self.ai_player.set_online(False)
        self._proactive_at = None
        self._auto_lobby_at = None
        self._online_next_check = None
        self._online_retry_at = None
        self._engine.stop()
        self._post_ui({'kind': 'status', 'text': '已断开连接'})
        self._post_ui({'kind': 'disconnected', 'reason': 'user'})

    def shutdown(self) -> None:
        """Full stop used on app close: MC connection plus the QQ relay."""
        self._stop_receipt_worker()
        self.disconnect()
        if self.ai_player:
            self.ai_player.close()
        self._stop_qq()
        try:
            self.log_saver.flush()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # Auto reconnect / kick handling
    # ------------------------------------------------------------------
    def _schedule_reconnect(self, kicked: bool) -> None:
        """Queue a reconnect after a non-user disconnect (or server kick)."""
        cfg = self.config.reconnect
        if not cfg.enabled or self._manual_disconnect:
            return
        if getattr(self, '_relogin_wait', False):
            # 登入失效已交给 GUI 的重新登入流程，別用舊 token 反覆重連。
            return
        if self._reconnect_at is not None:
            return
        self._login_started_at = None
        # Start the keep-retrying window on the first schedule.
        if (getattr(cfg, 'keepRetrying', False) and self._keep_retry_deadline is None
                and int(cfg.keepRetryMaxMinutes or 0) > 0):
            self._keep_retry_deadline = time.time() + int(cfg.keepRetryMaxMinutes) * 60

        max_attempts = max(1, cfg.maxAttempts)
        keep = self._can_keep_retrying(cfg)
        if self._reconnect_attempts >= max_attempts and not keep:
            self._post_ui({'kind': 'reconnect', 'state': 'giveup',
                           'attempts': self._reconnect_attempts})
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'已连续重连 {self._reconnect_attempts} 次仍未成功，停止重连。'})
            return
        self._reconnect_attempts += 1
        if self._service_outage is not None:
            # 外置登录 / 网络服务异常：指数退避（最高 15 分钟），避免反复打风暴。
            base = max(1, int(cfg.delaySeconds or 0) or 1)
            delay = min(900, base * (2 ** min(self._reconnect_attempts - 1, 7)))
        else:
            delay = max(0, cfg.delaySeconds)
        self._reconnect_at = time.time() + delay
        self._connected = False
        if self.ai_player:
            self.ai_player.set_online(False)
        if kicked and cfg.kickLobbyEnabled:
            self._kick_lobby_pending = True
        # Drop the dead engine process now so no stale events race the retry.
        self._engine.stop()
        self._post_ui({'kind': 'reconnect', 'state': 'scheduled',
                       'attempt': self._reconnect_attempts, 'max': max_attempts,
                       'delay': delay})
        if self._service_outage is not None:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'外置登录/网络服务异常，{delay}s 后重试'
                                      f'（第 {self._reconnect_attempts} 次，退避中）…'})
        else:
            suffix = '，持续重连中…' if keep and self._reconnect_attempts >= max_attempts else '…'
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'检测到{"被踢出" if kicked else "非主动断线"}，'
                                      f'{delay}s 后自动重连（第 {self._reconnect_attempts} 次）{suffix}'})

    def _can_keep_retrying(self, cfg) -> bool:
        if not getattr(cfg, 'keepRetrying', False):
            return False
        total = int(cfg.keepRetryMaxMinutes or 0)
        if total <= 0:
            return True  # unlimited
        if self._keep_retry_deadline is None:
            return True
        return time.time() < self._keep_retry_deadline

    def _run_reconnect(self) -> None:
        self._reconnect_at = None
        if self._manual_disconnect or not self.config.reconnect.enabled:
            return
        if getattr(self, '_relogin_wait', False):
            return
        self._post_ui({'kind': 'reconnect', 'state': 'connecting',
                       'attempt': self._reconnect_attempts})
        self._connecting = False
        self.connect()

    def _schedule_kick_lobby(self) -> None:
        if not self._kick_lobby_pending:
            return
        delay = max(0, self.config.reconnect.kickLobbyDelaySeconds)
        self._lobby_at = time.time() + delay
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f'重连成功，将在 {delay}s 后自动发送 /lobby。'})

    def _run_kick_lobby(self) -> None:
        self._lobby_at = None
        if not self._kick_lobby_pending:
            return
        if getattr(self, '_printer_running', False):
            # 打印中先不发，过几秒再看
            self._lobby_at = time.time() + 5
            return
        self._kick_lobby_pending = False
        if self._engine.say('/lobby'):
            self._post_ui({'kind': 'log', 'level': 'sent', 'message': '» /lobby （自动）'})
        else:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '自动发送 /lobby 失败（未连接）。'})

    def _check_reconnect_triggers(self, text) -> bool:
        """Force a reconnect when a server line matches a configured trigger."""
        cfg = self.config.reconnect
        if not cfg.enabled or self._manual_disconnect:
            return False
        patterns = list(cfg.customTriggers or [])
        for _p in BUILTIN_RECONNECT_TRIGGERS:
            if _p not in patterns:
                patterns.append(_p)
        s = str(text or '')
        if not patterns or not s:
            return False
        for p in patterns:
            try:
                matched = re.search(p, s, re.IGNORECASE) is not None
            except re.error:
                matched = p.lower() in s.lower()
            if not matched:
                continue
            if self._reconnect_at is None:
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': f'命中重连触发词「{p}」，将自动重连…'})
                self._schedule_reconnect(kicked=True)
            return True
        return False

    def _maybe_proactive_reconnect(self) -> None:
        """While online, drop + reconnect every configured interval."""
        cfg = self.config.reconnect
        if (not cfg.enabled or not cfg.proactiveEnabled or self._manual_disconnect
                or not self.connected or self._reconnect_at is not None or self._connecting
                or getattr(self, '_printer_running', False)):
            return
        now = time.time()
        interval = max(1, int(cfg.proactiveIntervalSeconds or 0))
        if self._proactive_at is None:
            self._proactive_at = now + interval
            return
        if now >= self._proactive_at:
            self._proactive_at = None
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'主动重连：每 {interval}s 刷新一次连接…'})
            self._schedule_reconnect(kicked=False)

    def _maybe_auto_lobby(self) -> None:
        """Send /lobby every configured interval while online."""
        cfg = self.config.reconnect
        if not cfg.autoLobbyEnabled or self._manual_disconnect or not self.connected:
            return
        now = time.time()
        interval = max(1, int(cfg.autoLobbyIntervalSeconds or 0))
        if getattr(self, '_printer_running', False):
            # 打印期间不要 /lobby 把机器人传走，结束后再重新计时
            self._auto_lobby_at = now + interval
            return
        if self._auto_lobby_at is None:
            self._auto_lobby_at = now + interval
            return
        if now >= self._auto_lobby_at:
            if self._engine.say('/lobby'):
                self._post_ui({'kind': 'log', 'level': 'sent',
                               'message': '» /lobby （定时）'})
            else:
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '定时 /lobby 发送失败（未连接）。'})
            self._auto_lobby_at = now + interval

    def _maybe_online_check(self) -> None:
        """Check online every interval; if offline, retry connecting until back."""
        cfg = self.config.reconnect
        if not cfg.onlineCheckEnabled or self._manual_disconnect:
            return
        if getattr(self, '_relogin_wait', False):
            return
        now = time.time()
        interval = max(1, int(cfg.onlineCheckIntervalSeconds or 0))
        retry = max(1, int(cfg.onlineReconnectIntervalSeconds or 0))
        if self.connected:
            self._online_retry_at = None
            self._online_next_check = now + interval
            return
        # Offline: start the retry loop at the next check tick, then retry.
        if self._online_retry_at is None:
            if self._online_next_check is None:
                self._online_next_check = now + interval
                return
            if now < self._online_next_check:
                return
            self._online_next_check = now + interval
            if self._connecting or self._engine.running or self._reconnect_at is not None:
                return
            self._online_retry_at = now + retry
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'主动连接：检测到离线，每 {retry}s 重试（直到连上）。'})
            return
        if self._connecting or self._engine.running or self._reconnect_at is not None:
            return
        if now >= self._online_retry_at:
            self._online_retry_at = now + retry
            self._post_ui({'kind': 'log', 'level': 'warn', 'message': '主动连接：尝试重连…'})
            self._connecting = False
            self.connect()

    def _maybe_login_watchdog(self, now: float) -> None:
        """登录/认证阶段卡住（引擎在跑但一直不 spawn）→ 断开并重新连接。"""
        started = getattr(self, '_login_started_at', None)
        if (started is None or self._connected or self._manual_disconnect
                or not self._connecting):
            return
        if now - started < LOGIN_STUCK_TIMEOUT_SECONDS:
            return
        waited = max(0, int(now - started))
        self._login_started_at = None
        self._connecting = False
        self._post_ui({'kind': 'log', 'level': 'warn',
                       'message': f'登录超时：{waited}s 未进入服务器，断开并重新连接…'})
        try:
            self._engine.stop()
        except Exception:  # noqa: BLE001
            pass
        self._schedule_reconnect(kicked=False)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def send_chat(self, text: str) -> None:
        # 公屏单包上限 256（UTF-16 码元）：留 6 个余量，emoji 也算对（#19）
        text = _mc_clip((text or '').strip(), 250).strip()
        if not text:
            return
        self._remember_sent(text)
        if not self._engine.say(text):
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '无法发送（未连接）。'})

    def _reply_to(self, player: str, text: str, private: bool = False) -> None:
        """按触发渠道回复：/msg、/tell 私聊触发就用 /msg 回给玩家，公屏触发照旧发公屏。"""
        if private:
            self._quiz_private(player, text)
        else:
            self.send_chat(text)

    # ------------------------------------------------------------------
    # 自触发防线：记住「机器人自己发出去的话」，服务器把它广播回来时别再当成新消息
    # ------------------------------------------------------------------
    @staticmethod
    def _norm_line(text: str) -> str:
        """归一化一行聊天（去掉颜色码/空白，转小写），用于比对「这是不是我自己发过的」。"""
        t = re.sub(r'§.', '', str(text or ''))
        t = re.sub(r'&[0-9a-fk-or]', '', t, flags=re.IGNORECASE)
        t = re.sub(r'\s+', '', t)
        return t.strip().lower()

    def _remember_sent(self, text: str) -> None:
        n = self._norm_line(text)
        if not n:
            return
        if not hasattr(self, '_sent_lines'):
            self._sent_lines: Dict[str, float] = {}
        self._sent_lines[n] = time.time()
        if len(self._sent_lines) > 400:
            for k in sorted(self._sent_lines, key=lambda x: self._sent_lines[x])[:150]:
                self._sent_lines.pop(k, None)

    def _is_own_echo(self, text: str) -> bool:
        """这条聊天是不是我自己刚发出去的（15 分钟内、完全一致或明显包含）。"""
        n = self._norm_line(text)
        if len(n) < 4:
            return False
        now = time.time()
        for k, ts in getattr(self, '_sent_lines', {}).items():
            if now - ts > 900:
                continue
            if k == n:
                return True
            if len(k) >= 6 and len(n) >= 6 and (k in n or n in k):
                return True
        return False

    # ------------------------------------------------------------------
    # Document -> book and quill (with progress + stop/pause/continue)
    # ------------------------------------------------------------------
    def _settings_from_config(self) -> Dict[str, Any]:
        db = self.config.docBook
        return {
            # Pagination is line-driven; the char count is only the game's hard
            # limit (1024), so a small leftover value can never shorten pages.
            'pageChars': int(docbook.MAX_PAGE_CHARS),
            'pageLines': int(db.pageLines),
            'pagesPerBook': int(db.pagesPerBook),
            'signBook': bool(db.signBook),
            'titleTemplate': str(db.titleTemplate or ''),
            'startText': str(db.startText or ''),
            'endText': str(db.endText or ''),
            'endDrop': bool(db.endDrop),
            'autoGetBook': bool(db.autoGetBook),
        }

    def _book_progress_store(self) -> 'storage.KeyValueStore':
        # 兼容：BOOK_PROGRESS_FILE 仍然作为迁移来源；数据本体在 data.db 的 kv 表
        return storage.KeyValueStore(BOOK_PROGRESS_FILE, 'book_progress')

    def load_book_progress(self) -> Dict[str, Any]:
        try:
            return self._book_progress_store().get() or {}
        except Exception:  # noqa: BLE001
            return {}

    def save_book_progress(self, **fields) -> bool:
        data = self.load_book_progress()
        data.update(fields)
        try:
            self._book_progress_store().set(data)
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 进度保存失败（data.db 写入失败）；续写前请核对游戏内书籍。'})
        return ok

    def clear_book_progress(self) -> None:
        try:
            self._book_progress_store().delete()
        except Exception:  # noqa: BLE001
            pass

    def _book_source_signature(self, path: str,
                               settings: Dict[str, Any]) -> Dict[str, Any]:
        """文档内容 + 分页设置的指纹；用于续写前确认来源没变。"""
        if not path or not os.path.isfile(path):
            return {}
        try:
            digest = hashlib.sha256()
            with open(path, 'rb') as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b''):
                    digest.update(chunk)
            return {
                'sha256': digest.hexdigest(),
                'pageLines': int(settings.get('pageLines', 14)),
                'pageChars': int(settings.get('pageChars', docbook.MAX_PAGE_CHARS)),
                'pagesPerBook': int(settings.get('pagesPerBook', 100)),
            }
        except (OSError, TypeError, ValueError):
            return {}

    def _send_book_write(self, pages, settings, doc_file, start_page, book_start) -> bool:
        pages = [str(p) for p in (pages or [])]
        if not pages:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 没有可写入的内容。'})
            return False
        if not self._engine.running:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 未连接服务器，无法写入。'})
            return False
        self.save_book_progress(
            file=doc_file, settings=settings, pagesPerBook=int(settings.get('pagesPerBook', 100)),
            nextPage=int(start_page), nextBook=int(book_start), totalPages=len(pages),
            sourceSignature=self._book_source_signature(doc_file, settings),
            updated=time.strftime('%Y-%m-%d %H:%M:%S'))
        ok = self._engine.write_book(
            pages,
            start_text=settings.get('startText', ''),
            end_text=settings.get('endText', ''),
            end_drop=bool(settings.get('endDrop', False)),
            auto_get_book=bool(settings.get('autoGetBook', True)),
            pages_per_book=int(settings.get('pagesPerBook', 100)),
            start_page=int(start_page), book_start=int(book_start),
            sign_book=bool(settings.get('signBook', False)),
            title_template=settings.get('titleTemplate', ''))
        if not ok:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 指令发送失败（引擎未就绪）。'})
        return ok

    def write_book_from_file(self, doc_file: str, pages, settings, start_page: int = 0,
                             book_start: int = 1) -> bool:
        """Start writing a document (used for both 写入/重新写入)."""
        return self._send_book_write(pages, settings, doc_file, start_page, book_start)

    def _pages_from_progress(self, prog: Dict[str, Any]):
        path = str(prog.get('file') or '')
        if not path or not os.path.exists(path):
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 找不到上次的文档，无法继续。'})
            return None, None, None
        settings = prog.get('settings') or self._settings_from_config()
        try:
            pages = docbook.load_pages(
                path,
                max_chars=docbook.MAX_PAGE_CHARS,
                max_lines=int(settings.get('pageLines', 14)))
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 重新读取文档失败：' + str(e)})
            return None, None, None
        return path, pages, settings

    def continue_book(self) -> bool:
        """继续上次未写完的文档（从未写入的地方开始）。"""
        prog = self.load_book_progress()
        if not prog:
            self._post_ui({'kind': 'log', 'level': 'warn', 'message': '[书与笔] 没有可继续的进度。'})
            return False
        path, pages, settings = self._pages_from_progress(prog)
        if pages is None:
            return False
        stored_sig = prog.get('sourceSignature')
        current_sig = self._book_source_signature(path, settings)
        if stored_sig and current_sig and stored_sig != current_sig:
            self._post_ui({
                'kind': 'log', 'level': 'error',
                'message': '[书与笔] 文档内容或分页设置已变化，不能按旧页码继续写入；'
                           '请用「重新写入」或从指定册数重新开始。'})
            return False
        if not stored_sig and current_sig:
            # 旧进度没有指纹：补记当前来源，避免下次仍然无法判断。
            self.save_book_progress(sourceSignature=current_sig)
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[书与笔] 旧进度没有来源指纹，本次按当前文档续写；'
                                      '下次修改文档后会提示重新开始。'})
        start_page = max(0, int(prog.get('nextPage', 0)))
        book_start = max(1, int(prog.get('nextBook', 1)))
        if start_page >= len(pages):
            self._post_ui({'kind': 'log', 'level': 'info', 'message': '[书与笔] 上次已全部写完。'})
            return False
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f'[书与笔] 从第 {start_page + 1} 页继续写入（第 {book_start} 本起）。'})
        return self._send_book_write(pages, settings, path, start_page, book_start)

    def rewrite_book(self) -> bool:
        """从第一页重新写入。"""
        prog = self.load_book_progress()
        if not prog:
            self._post_ui({'kind': 'log', 'level': 'warn', 'message': '[书与笔] 没有可重新写入的进度。'})
            return False
        path, pages, settings = self._pages_from_progress(prog)
        if pages is None:
            return False
        self._post_ui({'kind': 'log', 'level': 'info', 'message': '[书与笔] 从第一页重新写入。'})
        return self._send_book_write(pages, settings, path, 0, 1)

    def pause_book(self, action: str = 'pause') -> bool:
        if not self._engine.running:
            self._post_ui({'kind': 'log', 'level': 'error', 'message': '[书与笔] 未连接服务器。'})
            return False
        ok = self._engine.book_control(action)
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': '[书与笔] 已请求' + ('暂停' if action == 'pause' else '停止')
                                  + '，将在当前这本写完后停下。'})
        return ok

    def write_book(self, pages, start_text: str = '', end_text: str = '',
                   end_drop: bool = False, auto_get_book: bool = True,
                   pages_per_book: int = 100, start_page: int = 0,
                   book_start: int = 1, sign_book: bool = False,
                   title_template: str = '', doc_file: str = '') -> bool:
        settings = self._settings_from_config()
        settings.update({
            'startText': start_text or settings['startText'],
            'endText': end_text or settings['endText'],
            'endDrop': bool(end_drop),
            'autoGetBook': bool(auto_get_book),
            'pagesPerBook': int(pages_per_book or 100),
            'signBook': bool(sign_book),
            'titleTemplate': str(title_template or ''),
        })
        return self._send_book_write(pages, settings, doc_file, start_page, book_start)

    def check_book_stock(self) -> bool:
        """问一下引擎：背包里还剩多少本空白书与笔。"""
        if not self._engine.running:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 未连接服务器，读不到背包。'})
            return False
        ok = self._engine.book_stock(int(self.config.docBook.pagesPerBook or 100))
        if not ok:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 检查指令发送失败（引擎未就绪）。'})
        return ok

    def clear_book(self) -> bool:
        if not self._engine.running:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 未连接服务器，无法清空。'})
            return False
        ok = self._engine.clear_book()
        if not ok:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[书与笔] 清空指令发送失败（引擎未就绪）。'})
        return ok

    def reload_ai_player(self) -> None:
        self.ai_config = AiPlayerConfig.load()
        if self.ai_player:
            self.ai_player.reload(self.ai_config)
        self._post_ui({'kind': 'log', 'level': 'info', 'message': 'AI 玩家配置已重载。'})

    def clear_ai_context(self) -> None:
        if self.ai_player:
            self.ai_player.clear_context()
        self._post_ui({'kind': 'log', 'level': 'info', 'message': '上下文已清空。'})

    def set_ai_enabled(self, enabled: bool) -> None:
        self.ai_config.enabled = bool(enabled)
        if self.ai_player:
            self.ai_player.config.enabled = bool(enabled)
            if enabled:
                self.ai_player.resume()
            else:
                self.ai_player.stop_now()
        self._persist_config(self.ai_config)
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': 'AI 玩家已' + ('启用' if enabled else '禁用') + '。'})

    def add_blocked_player(self, name: str) -> None:
        name = (name or '').strip()
        if not name:
            return
        players = self.ai_config.blockedPlayers
        for b in players:
            if b.get('name') and str(b['name']).lower() == name.lower():
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': f'玩家已在黑名单: {name}'})
                return
        players.append({'name': name, 'enabled': True})
        self._persist_config(self.ai_config)
        if self.ai_player:
            self.ai_player.config = self.ai_config
            self.ai_player._compile_patterns()
        self._post_ui({'kind': 'log', 'level': 'info', 'message': f'已添加黑名单: {name}'})

    def set_extra_enabled(self, which: str, enabled: bool) -> None:
        if which == 'autoeat':
            self.config.autoeat.enabled = bool(enabled)
            self._persist_config(self.config)
            self._engine.set_autoeat(enabled)
        elif which == 'quiz':
            self.config.quiz.enabled = bool(enabled)
            self._persist_config(self.config)
            self._engine.set_quiz(enabled)

    # ------------------------------------------------------------------
    # 扩展功能（v0.4.3）
    # ------------------------------------------------------------------
    def apply_features(self, push: bool = True) -> None:
        """把当前 features 配置推给正在运行的引擎，并刷新依赖功能的网页设置。"""
        self._sync_chat_avatars()
        if not push:
            return
        try:
            if getattr(self._engine, 'running', False):
                self._engine.send({'type': 'setFeatures',
                                   'features': self.config.features.to_engine()})
        except Exception:  # noqa: BLE001
            pass

    def _sync_chat_avatars(self) -> None:
        try:
            from .photo_server import configure_chat_avatars
            configure_chat_avatars(
                self.config.features.enabled('chat_heads'),
                str(self.config.features.param('chat_heads', 'url_template', '') or ''),
                str(self.config.features.param('chat_heads', 'skin_api', '') or ''))
        except Exception:  # noqa: BLE001
            pass

    def set_feature_enabled(self, fid: str, enabled: bool, persist: bool = True) -> bool:
        from .features import feature_by_id
        if feature_by_id(fid) is None:
            return False
        self.config.features.set_enabled(fid, bool(enabled))
        if persist:
            self._persist_config(self.config)
        self.apply_features()
        return True

    def set_feature_values(self, fid: str, values: Dict[str, Any],
                           persist: bool = True) -> bool:
        from .features import feature_by_id
        if feature_by_id(fid) is None:
            return False
        self.config.features.update(fid, values or {})
        if persist:
            self._persist_config(self.config)
        self.apply_features()
        return True

    def reset_feature(self, fid: str, persist: bool = True) -> bool:
        from .features import feature_by_id
        if feature_by_id(fid) is None:
            return False
        try:
            self.config.features.values.pop(fid, None)
        except Exception:  # noqa: BLE001
            return False
        if persist:
            self._persist_config(self.config)
        self.apply_features()
        return True

    def printer_control(self, action: str) -> bool:
        if not self._engine.running:
            return False
        act = str(action or 'stop').lower()
        if act not in ('pause', 'resume', 'stop'):
            act = 'stop'
        ok = self._engine.send({'type': 'printerControl', 'action': act})
        if act == 'stop':
            self._printer_running = False
        return ok

    def answer_printer(self, skip: bool) -> bool:
        if not self._engine.running:
            return False
        return self._engine.send({'type': 'printerAnswer', 'skip': bool(skip)})

    def start_printer(self, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按「扩展功能 → 投影打印」的配置启动四模式打印（print/mine/fill/fluid）。"""
        if not self._engine.running:
            return {'ok': False, 'message': '机器人还没上线，无法开始投影打印。'}
        if getattr(self, '_printer_running', False):
            return {'ok': False, 'message': '投影打印正在进行中，请先停止。'}
        p = dict(self.config.features.get('printer'))
        for k, v in (params or {}).items():
            if v is not None:
                p[k] = v
        mode = str(p.get('mode') or 'print').strip().lower()
        if mode not in ('print', 'mine', 'fill', 'fluid'):
            mode = 'print'
        try:
            x = int(float(p.get('x') or 0))
            y = int(float(p.get('y') or 0))
            z = int(float(p.get('z') or 0))
            rotation = int(float(p.get('rotation') or 0)) % 360
            if rotation not in (0, 90, 180, 270):
                rotation = rotation - (rotation % 90)
        except (TypeError, ValueError):
            return {'ok': False, 'message': '加载坐标 / 旋转角度不是有效数字。'}
        opts = {
            'fillBlock': str(p.get('fillBlock') or 'stone'),
            'iteration': str(p.get('iteration') or 'bottom_up'),
            'creativeMode': str(p.get('creativeMode') or 'auto'),
            'scaffold': bool(p.get('scaffold', True)),
            'scaffoldBlock': str(p.get('scaffoldBlock') or ''),
            'footFill': bool(p.get('footFill', True)),
            'footBlock': str(p.get('footBlock') or ''),
            'footCoord': str(p.get('footCoord') or ''),
            'fetchFromContainers': bool(p.get('fetchFromContainers', True)),
            'askOnError': bool(p.get('askOnError', True)),
            'breakExtra': bool(p.get('breakExtra', True)),
            'intervalMs': int(float(p.get('intervalMs') or 0) or 0),
            'reach': float(p.get('reach') or 4.2),
        }
        if opts['fetchFromContainers']:
            # 打印时背包缺材料 → 复用「容器区域」的起止坐标与容器类型去容器里取
            opts['containers'] = self._printer_containers()
        job: Dict[str, Any] = {'mode': mode, 'opts': opts}
        path = str(p.get('file') or '').strip()
        if mode == 'print' and not path:
            return {'ok': False, 'message': '请先选择 .litematic 投影文件。'}
        if not path or not os.path.isfile(path):
            if mode == 'print':
                return {'ok': False, 'message': f'找不到投影文件：{path}'}
            # 非 print 模式必须用投影包围盒当选区
            return {'ok': False, 'message': '挖 / 填 / 排流体模式需要用投影文件确定选区范围，请先选择投影文件。'}
        try:
            from . import litematic
            sch = litematic.load_litematic(path)
        except Exception as exc:  # noqa: BLE001
            return {'ok': False, 'message': f'读取投影失败：{exc}'}
        if mode == 'print':
            blocks = litematic.absolute_blocks(sch, (x, y, z), rotation)
            if not blocks:
                return {'ok': False, 'message': '投影里没有可放置的方块。'}
            job['blocks'] = []
            for b in blocks:
                item = {'x': int(b['x']), 'y': int(b['y']), 'z': int(b['z']),
                        'name': b['name']}
                props = b.get('properties')
                if isinstance(props, dict) and props:
                    item['properties'] = props
                job['blocks'].append(item)
            job['region'] = {
                'min': {'x': min(b['x'] for b in job['blocks']),
                        'y': min(b['y'] for b in job['blocks']),
                        'z': min(b['z'] for b in job['blocks'])},
                'max': {'x': max(b['x'] for b in job['blocks']),
                        'y': max(b['y'] for b in job['blocks']),
                        'z': max(b['z'] for b in job['blocks'])},
            }
        else:
            size = litematic.rotate_size(tuple(sch.size), rotation)
            sx, sy, sz = int(size[0]), int(size[1]), int(size[2])
            job['region'] = {
                'min': {'x': x, 'y': y, 'z': z},
                'max': {'x': x + max(0, sx - 1), 'y': y + max(0, sy - 1),
                        'z': z + max(0, sz - 1)},
            }
        self._printer_last_progress = {
            'mode': mode, 'done': 0, 'total': len(job.get('blocks') or []),
            'placed': 0, 'skipped': 0, 'missing': 0, 'failed': 0,
        }
        ok = self._engine.send({'type': 'printerStart', 'job': job})
        if not ok:
            return {'ok': False, 'message': '发送打印任务失败（未连接）。'}
        self._printer_running = True
        rng = job.get('region') or {}
        rng_txt = ''
        if isinstance(rng.get('min'), dict) and isinstance(rng.get('max'), dict):
            rng_txt = (f'（范围 X {rng["min"]["x"]}..{rng["max"]["x"]}，'
                       f'Y {rng["min"]["y"]}..{rng["max"]["y"]}，'
                       f'Z {rng["min"]["z"]}..{rng["max"]["z"]}）')
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f'[投影打印] 已开始 {mode}，共 {len(job.get("blocks") or []) or "选区"} 格{rng_txt}'})
        return {'ok': True, 'message': '已开始投影打印。', 'mode': mode,
                'total': len(job.get('blocks') or [])}

    def _printer_containers(self) -> Optional[Dict[str, Any]]:
        """投影打印取材料用的容器区域：复用「容器区域」功能的起止坐标与容器类型。"""
        try:
            ca = dict(self.config.features.get('container_area') or {})
        except Exception:  # noqa: BLE001
            return None
        try:
            xs = [int(float(ca.get('x1') or 0)), int(float(ca.get('x2') or 0))]
            ys = [int(float(ca.get('y1') or 0)), int(float(ca.get('y2') or 0))]
            zs = [int(float(ca.get('z1') or 0)), int(float(ca.get('z2') or 0))]
        except (TypeError, ValueError):
            return None
        return {
            'min': {'x': min(xs), 'y': min(ys), 'z': min(zs)},
            'max': {'x': max(xs), 'y': max(ys), 'z': max(zs)},
            'type': str(ca.get('containerType') or 'chest'),
        }

    def _request_bot_state(self, player: str, kind: str, private: bool = False) -> bool:
        if not self._engine.running:
            self._reply_to(player, '【Bot】我还没上线，读不到位置 / 时间。', private)
            return False
        self._bot_state_req += 1
        rid = self._bot_state_req
        self._bot_state_pending = {rid: {'player': player, 'kind': kind,
                                         'private': bool(private)}}
        try:
            self._engine.send({'type': 'reportState', 'reqId': rid})
        except Exception:  # noqa: BLE001
            return False
        return True

    def _finish_bot_state(self, req_id: int, state: Optional[Dict[str, Any]]) -> None:
        req = self._bot_state_pending.pop(int(req_id or 0), None)
        if not req:
            return
        private = bool(req.get('private'))
        player = req.get('player') or ''
        if not state:
            self._reply_to(player, '【Bot】还没进入服务器，读不到当前位置。', private)
            return
        kind = req.get('kind')
        feats = self.config.features
        if kind == 'coords':
            tmpl = str(feats.param('hud_coords', 'template', ''))
            text = hud.format_coords(state, tmpl)
            self._reply_to(player, text, private)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[坐标] {player} 查询了坐标'})
        elif kind == 'time':
            tmpl = str(feats.param('hud_time', 'template', ''))
            text = hud.format_time(state, tmpl)
            self._reply_to(player, text, private)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[时间] {player} 查询了时间'})
        elif kind == 'slime':
            seed_raw = str(feats.param('hud_slime', 'seed', '') or '').strip()
            if not seed_raw:
                self._reply_to(player, '【史莱姆区块】还没配置世界种子：请在 GUI「扩展功能 → MiniHUD 史莱姆区块 → 配置」里填写世界种子。', private)
                return
            try:
                seed = int(seed_raw)
            except ValueError:
                self._reply_to(player, '【史莱姆区块】世界种子不是有效整数，请重新配置。', private)
                return
            radius = int(float(feats.param('hud_slime', 'radius', 10) or 10) or 10)
            tmpl = str(feats.param('hud_slime', 'template', ''))
            text = hud.format_slime(seed, state, radius, tmpl)
            self._quiz_private(player, text)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[史莱姆区块] {player} 查询了半径 {radius} 内的史莱姆区块（已私聊）'})

    def _maybe_bot_features(self, player: str, content: str, raw: str = '',
                            private: bool = False) -> bool:
        """[Bot]开始/关闭自动钓鱼、[Bot]坐标、[Bot]史莱姆区块、[Bot]时间。"""
        text = re.sub(r'[&§][0-9a-fk-orA-FK-OR]', '', str(content or raw or ''), flags=re.I).strip()
        text = _SENTQ_RE.sub('[Bot]', text)
        m = re.search(r'(?:^|\s)\[Bot\]\s*(.+)$', text, re.I)
        if not m:
            return False
        body = m.group(1).strip()
        low = body.lower()
        if not low:
            return False
        if low in ('开始自动钓鱼', '开启自动钓鱼', '自动钓鱼开始', '开启钓鱼', '开始钓鱼', 'autofish on'):
            self.set_feature_enabled('autofish', True)
            self._reply_to(player, '【自动钓鱼】已开启，机器人会自动抛竿 / 收杆。', private)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[自动钓鱼] {player} 开启了自动钓鱼'})
            return True
        if low in ('关闭自动钓鱼', '停止自动钓鱼', '结束自动钓鱼', '关闭钓鱼', '停止钓鱼', 'autofish off'):
            self.set_feature_enabled('autofish', False)
            self._reply_to(player, '【自动钓鱼】已关闭。', private)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[自动钓鱼] {player} 关闭了自动钓鱼'})
            return True
        if low in ('坐标', '位置', '当前位置', '坐标汇报', 'coords', 'pos'):
            self._request_bot_state(player, 'coords', private)
            return True
        if low in ('史莱姆区块', '史莱姆', '史莱姆区块查询', 'slime'):
            self._request_bot_state(player, 'slime', private)
            return True
        if low in ('时间', '游戏时间', '现在时间', '时间汇报', 'time', 'now'):
            self._request_bot_state(player, 'time', private)
            return True
        return False

    # ------------------------------------------------------------------
    # QQ group-chat relay (OneBot 11 gateway)
    # ------------------------------------------------------------------
    @property
    def qq_connected(self) -> bool:
        return self._qq_connected and self._qq.running

    @property
    def qq_running(self) -> bool:
        return self._qq.running

    def _detect_running_snowluma_dir(self) -> str:
        """Find the directory of the currently running SnowLuma process.

        SnowLuma's full Windows package ships its own ``node.exe`` next to
        ``index.mjs``, so we look for that; on Linux we read ``/proc``. This makes
        the connection work on any machine regardless of the configured path.
        Cached for a few seconds.
        """
        now = time.time()
        cached = getattr(self, '_snowluma_detected', None)
        if cached is not None and now - getattr(self, '_snowluma_detect_at', 0) < 5:
            return cached
        found = ''
        try:
            for _attempt in range(2):
                paths = []
                if os.name == 'nt':
                    kwargs = {}
                    if hasattr(subprocess, 'CREATE_NO_WINDOW'):
                        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
                    out = subprocess.run(
                        ['powershell', '-NoProfile', '-Command',
                         "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | "
                         "Select-Object -ExpandProperty ExecutablePath"],
                        capture_output=True, text=True, timeout=8, **kwargs)
                    paths = [ln.strip() for ln in (out.stdout or '').splitlines() if ln.strip()]
                else:
                    for pid in os.listdir('/proc'):
                        if not pid.isdigit():
                            continue
                        try:
                            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                                cmd = f.read().decode('utf-8', 'ignore')
                        except OSError:
                            continue
                        if 'index.mjs' in cmd:
                            try:
                                paths.append(os.path.join(os.readlink(f'/proc/{pid}/cwd'), 'node'))
                            except OSError:
                                pass
                for p in paths:
                    d = os.path.dirname(p)
                    if os.path.isfile(os.path.join(d, 'index.mjs')):
                        found = d
                        break
                if found:
                    break
        except Exception:  # noqa: BLE001
            found = ''
        if found:
            self._snowluma_detected = found
            self._snowluma_detect_at = now
        return found

    def _snowluma_config_dir(self) -> str:
        bases = []
        p = (self.config.qq.snowluma.launcherPath or '').strip()
        if p:
            bases.append(p)
        detected = self._detect_running_snowluma_dir()
        if detected:
            bases.append(detected)
        bases.append(os.path.join(BASE_DIR, 'SnowLuma'))
        for base in bases:
            cfg = os.path.join(base, 'config')
            if os.path.isdir(cfg):
                return cfg
        return os.path.join(bases[0], 'config')

    def _snowluma_candidates(self):
        """All (uin, host, port, token) from SnowLuma's onebot_*.json, best first.

        SnowLuma can leave a stale token in the file after a restart, so callers
        should probe the candidates and use the one that actually handshakes.
        """
        cfg_dir = self._snowluma_config_dir()
        if not os.path.isdir(cfg_dir):
            return []
        try:
            names = [n for n in os.listdir(cfg_dir)
                     if n.startswith('onebot_') and n.endswith('.json')]
        except OSError:
            return []
        last = (self.config.qq.lastLoginUin or '').strip()

        def _mtime(name):
            try:
                return os.path.getmtime(os.path.join(cfg_dir, name))
            except OSError:
                return 0.0

        def _rank(name):
            uin = name[len('onebot_'):-len('.json')]
            return (0 if (last and uin == last) else 1, -_mtime(name))

        out = []
        for name in sorted(names, key=_rank):
            try:
                with open(os.path.join(cfg_dir, name), 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except Exception:  # noqa: BLE001
                continue
            servers = ((data.get('networks') or {}).get('wsServers') or [])
            if not servers:
                continue
            s = servers[0]
            try:
                port = int(s.get('port') or 3001)
            except (TypeError, ValueError):
                port = 3001
            out.append({
                'uin': name[len('onebot_'):-len('.json')],
                'host': str(s.get('host') or '127.0.0.1'),
                'port': port,
                'token': str(s.get('accessToken') or ''),
            })
        return out

    def _probe_ws_token(self, host: str, port: int, token: str,
                        timeout: float = 1.5):
        """Return True if a WebSocket handshake to host:port with token succeeds.

        SnowLuma answers ``401`` for a wrong token without upgrading; a correct
        token gets ``101 Switching Protocols``. Pure stdlib (raw socket).
        """
        query = ('?access_token=' + urllib.parse.quote(token, safe='')) if token else ''
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        req = (f'GET /{query} HTTP/1.1\r\n'
               f'Host: {host}:{port}\r\n'
               'Upgrade: websocket\r\nConnection: Upgrade\r\n'
               f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n')
        try:
            sock = socket.create_connection((host, int(port)), timeout=timeout)
        except OSError:
            return None
        try:
            sock.sendall(req.encode('ascii'))
            data = sock.recv(64)
        except OSError:
            return None
        finally:
            try:
                sock.close()
            except OSError:
                pass
        return data.startswith(b'HTTP/1.1 101') or data.startswith(b'HTTP/1.0 101')

    def snowluma_ws_auth(self):
        """(host, port, accessToken) that actually works with the running SnowLuma.

        Reads ``<launcherPath>/config/onebot_*.json`` candidates (preferring the
        last-logged-in UIN, then the most recently modified file), then **probes**
        each token with a real WebSocket handshake so a stale token left behind by
        a SnowLuma restart never causes a 401. The chosen UIN goes to
        ``self._snowluma_uin``.
        """
        self._snowluma_uin = ''
        cands = self._snowluma_candidates()
        if not cands:
            return None
        for c in cands:
            if self._probe_ws_token(c['host'], c['port'], c['token']):
                self._snowluma_uin = c['uin']
                return (c['host'], c['port'], c['token'])
        # Server not reachable / no token handshook: return the best guess.
        c = cands[0]
        self._snowluma_uin = c['uin']
        return (c['host'], c['port'], c['token'])

    def _build_qq_runtime_config(self) -> Dict[str, Any]:
        qq = self.config.qq
        ep = qq.active()          # per-framework endpoint config
        url = (ep.url or '').strip()
        token = ep.accessToken or ''
        # For SnowLuma, auto-read the port/token from its own config so the user
        # doesn't have to copy the access token by hand (a wrong/empty token is
        # what makes the WS server answer 401).
        if qq.framework == 'snowluma':
            det = self.snowluma_ws_auth()
            if det:
                host, port, det_token = det
                if not url:
                    url = f'ws://{host}:{port}'
                # Prefer the live token from SnowLuma's config: after switching
                # accounts a previously saved token would make the WS answer 401.
                if det_token:
                    token = det_token
                uin = getattr(self, '_snowluma_uin', '')
                if uin:
                    self._post_ui({'kind': 'log', 'level': 'info',
                                   'message': f'[QQ] SnowLuma 账号 UIN={uin}：'
                                              f'已从 config/onebot_{uin}.json 读取端口/token。'})
        return {
            'mode': ep.mode,
            'url': url or 'ws://127.0.0.1:3001',
            'accessToken': token,
            'listenHost': ep.listenHost or '0.0.0.0',
            'listenPort': ep.listenPort,
            'groups': list(qq.groups or []),
            'imageAsLink': bool(qq.imageAsLink),
            # Website API needs the image candidates even when MC relay is off.
            'collectImages': bool(qq.imageAsLink or qq.webApiEnabled
                                  or getattr(qq, 'sleepMemeEnabled', False)),
            'autoReconnect': bool(qq.autoReconnect),
            'healthCheckSeconds': int(qq.healthCheckSeconds),
        }

    def start_qq(self) -> None:
        if self._qq.running:
            # Already connected: push updated settings (e.g. the group filter)
            # without a full reconnect, so editing 「群号」 + 连接 takes effect.
            try:
                self._qq.set_groups(self.config.qq.groups or [])
            except Exception:  # noqa: BLE001
                pass
            return
        self._start_qq()

    def stop_qq(self) -> None:
        self._stop_qq()

    def _qq_accounts_table(self) -> 'storage.NamedTable':
        return storage.NamedTable(QQ_ACCOUNTS_FILE, 'qq_accounts', legacy_format='dict')

    def _load_qq_accounts(self) -> None:
        try:
            self._qq_nicknames = {str(k): str(v)
                                  for k, v in self._qq_accounts_table().load_all().items()}
        except Exception:  # noqa: BLE001
            self._qq_nicknames = {}

    def _save_qq_accounts(self) -> bool:
        try:
            self._qq_accounts_table().replace_all(
                {str(k): str(v) for k, v in self._qq_nicknames.items()})
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': 'QQ 账号记录保存失败（data.db 写入失败）。'})
        return ok

    def list_qq_accounts(self) -> List[str]:
        """QQ numbers known locally (NapCat config files + remembered ones)."""
        uins = set(self._qq_nicknames.keys())
        try:
            for name in os.listdir(self._napcat_config_dir()):
                m = re.match(r'(?:napcat|onebot11|napcat_protocol)_(\d+)\.json$', name)
                if m:
                    uins.add(m.group(1))
        except OSError:
            pass
        last = (self.config.qq.lastLoginUin or '').strip()
        if last:
            uins.add(last)
        return sorted(uins)

    def qq_account_choices(self):
        """List of (uin, display_label) for the quick-login picker."""
        choices = []
        for uin in self.list_qq_accounts():
            nick = self._qq_nicknames.get(uin, '')
            label = f'{uin}  {nick}'.rstrip()
            if uin == (self.config.qq.lastLoginUin or '').strip():
                label = '★ ' + label
            choices.append((uin, label))
        return choices

    def start_qq_framework(self, uin: str = '') -> None:
        """Launch the selected OneBot framework (SnowLuma or NapCat)."""
        if self.config.qq.framework == 'napcat':
            self._start_napcat(uin)
        else:
            self._start_snowluma(uin)

    def _resolve_launcher(self, path: str):
        """Return (argv_prefix, cwd) for a folder / .bat / .exe launcher path."""
        if os.path.isdir(path):
            names = ('launcher.bat', 'launcher.cmd', 'launcher.exe',
                     'start.bat', 'start.cmd', 'run.bat', 'launcher.sh')
            target = None
            for name in names:
                cand = os.path.join(path, name)
                if os.path.isfile(cand):
                    target = cand
                    break
            if target is None:
                entries = sorted(os.listdir(path))
                # prefer a launcher/start script
                for name in entries:
                    low = name.lower()
                    if ('launcher' in low or 'start' in low) and low.endswith(
                            ('.bat', '.cmd', '.exe')):
                        target = os.path.join(path, name)
                        break
            if target is None:
                # fall back to the first runnable-looking .exe / .bat
                for name in sorted(os.listdir(path)):
                    low = name.lower()
                    if low.endswith('.exe') and not any(
                            w in low for w in ('uninstall', 'unins', 'update', 'remove')):
                        target = os.path.join(path, name)
                        break
            if target is None:
                for name in sorted(os.listdir(path)):
                    low = name.lower()
                    if low.endswith(('.bat', '.cmd')):
                        target = os.path.join(path, name)
                        break
            if target is None:
                return None, path
        else:
            target = path
        cwd = os.path.dirname(target) or None
        if target.lower().endswith(('.bat', '.cmd')):
            return ['cmd', '/c', target], cwd
        return [target], cwd

    def _start_snowluma(self, uin: str = '') -> None:
        """Launch SnowLuma from the configured path (folder or executable)."""
        path = (self.config.qq.snowluma.launcherPath or '').strip()
        if not path or not os.path.exists(path):
            for cand in (os.path.join(BASE_DIR, 'SnowLuma'),
                         self._detect_running_snowluma_dir()):
                if cand and os.path.exists(cand):
                    path = cand
                    break
        if not path:
            path = os.path.join(BASE_DIR, 'SnowLuma')
        if not os.path.exists(path):
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'未找到 SnowLuma 启动路径：{path}'
                                      '（请在 QQ 转述页「启动路径」里填写 SnowLuma 目录或 launcher 文件）。'})
            return
        argv, cwd = self._resolve_launcher(path)
        if not argv:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'在 {path} 里找不到 launcher.bat / launcher.exe / start.bat，'
                                      '请直接填写可执行文件路径。'})
            return
        try:
            kwargs = {}
            if os.name == 'nt':
                kwargs['creationflags'] = subprocess.CREATE_NEW_CONSOLE
            subprocess.Popen(argv, cwd=cwd, **kwargs)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': '已启动 SnowLuma（首次请在它的 WebUI 里完成 QQ 登录与 OneBot 连接配置；'
                                      'OneBot 正向地址默认 ws://127.0.0.1:3001）。'})
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '启动 SnowLuma 失败: ' + str(e)})
            return
        if cwd:
            try:
                if os.name == 'nt':
                    os.startfile(cwd)
            except Exception:  # noqa: BLE001
                pass

    def _napcat_base_dir(self) -> str:
        p = (self.config.qq.napcat.launcherPath or '').strip()
        return p if p else NAPCAT_DIR

    def _napcat_inner_dir(self) -> str:
        base = self._napcat_base_dir()
        inner = os.path.join(base, 'napcat')
        return inner if os.path.isdir(inner) else base

    def _napcat_config_dir(self) -> str:
        for d in (os.path.join(self._napcat_inner_dir(), 'config'),
                  os.path.join(self._napcat_base_dir(), 'config')):
            if os.path.isdir(d):
                return d
        return os.path.join(self._napcat_inner_dir(), 'config')

    def _napcat_cache_dir(self) -> str:
        return os.path.join(self._napcat_inner_dir(), 'cache')

    def _start_napcat(self, uin: str = '') -> None:
        """Launch NapCat from the configured folder (or the bundled copy)."""
        custom = (self.config.qq.napcat.launcherPath or '').strip()
        argv, cwd = None, None
        if custom and os.path.exists(custom):
            argv, cwd = self._resolve_launcher(custom)
        if not argv and os.path.isfile(NAPCAT_LAUNCHER):
            argv, cwd = ['cmd', '/c', NAPCAT_LAUNCHER], NAPCAT_INNER_DIR
        if not argv:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '未找到 NapCat 启动器。请在「QQ 转述 → 网关设置」的「启动路径」'
                                      '填写 NapCat 目录（含 launcher-win10.bat / launcher.bat），'
                                      '或留空使用随项目携带的 NapCat。'})
            return
        uin = str(uin or '').strip()
        if uin:
            argv = list(argv) + ['-q', uin]
            self.config.qq.lastLoginUin = uin
            self._persist_config(self.config)
        try:
            kwargs = {}
            if os.name == 'nt':
                kwargs['creationflags'] = subprocess.CREATE_NEW_CONSOLE
            subprocess.Popen(argv, cwd=cwd, **kwargs)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': ('已启动 NapCat 并请求快速登录 ' + uin) if uin
                                      else '已启动 NapCat（会弹窗/UAC 提权，首次请扫码登录）。'})
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '启动 NapCat 失败: ' + str(e)})
            return
        self._open_napcat_cache()

    # Backwards-compatible alias.
    def start_napcat(self, uin: str = '') -> None:
        self.start_qq_framework(uin)

    def _open_napcat_cache(self) -> None:
        try:
            cache = self._napcat_cache_dir()
            os.makedirs(cache, exist_ok=True)
            if os.name == 'nt':
                os.startfile(cache)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': '已打开 NapCat cache 目录（扫码二维码 qrcode.png 会出现在这里）。'})
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '无法打开 cache 目录: ' + str(e)})

    def _start_qq(self) -> None:
        self._qq_connected = False
        cfg = self.config.qq
        if cfg.imageAsLink or cfg.webApiEnabled or getattr(self.config.chatlog, 'enabled', False):
            try:
                self._public_base_cache = ''
                self._photo.chat_log = self.chat_log
                self._photo.chat_title = getattr(self.config.chatlog, 'pageTitle', '服务器聊天记录')
                self._sync_chat_avatars()
                self._photo.start(cfg.imageHttpHost, cfg.imageHttpPort,
                                  token=cfg.webApiToken,
                                  public_base=cfg.imagePublicBase)
                # Detect the public base in the background: it does several HTTP
                # requests and must never freeze the UI thread (which would make
                # the 「启用」 checkbox un-clickable).
                extra = ''
                if cfg.webApiEnabled:
                    mode = '内网其他设备（B 跑 other_qq_pic_sent/relay.py）' \
                        if getattr(cfg, 'webMode', 'local') == 'relay' else '本机'
                    extra = (f'；网站 API 已开启（出站：{mode}）：/api/qq/messages、'
                             f'/api/qq/images、/api/qq/stream（Token '
                             f'{"已设置" if cfg.webApiToken else "未设置，建议设置"}）')
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': f'图片服务已启动（端口 {cfg.imageHttpPort}）'
                                          f'{extra}，公网地址探测中…'})
                threading.Thread(target=self._log_public_base, daemon=True).start()
            except Exception as e:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'error',
                               'message': '启动图片服务失败: ' + str(e)})
        try:
            self._qq.start(self._build_qq_runtime_config())
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '启动 QQ 转述失败: ' + str(e)})
            return
        self._post_ui({'kind': 'qqStatus', 'state': 'connecting'})
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': 'QQ 转述已启动（' + _qq_mode_label(self.config.qq) + '）。'})
        # QQ can run without the MC connection, so make sure the event loop
        # (which processes QQ engine events) is alive.
        self._ensure_worker()

    def _log_public_base(self) -> None:
        try:
            base = self._image_base_url()
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'图片链接公网地址：{base}/pic_http/'})
        except Exception:  # noqa: BLE001
            pass

    def _stop_qq(self) -> None:
        was_running = self._qq.running
        try:
            self._qq.stop()
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '停止 QQ 引擎时出错: ' + str(e)})
        try:
            self._photo.stop()
        except Exception:  # noqa: BLE001
            pass
        self._qq_connected = False
        self._qq_last_state = None
        self._post_ui({'kind': 'qqStatus', 'state': 'disconnected'})
        if was_running:
            self._post_ui({'kind': 'log', 'level': 'info', 'message': 'QQ 转述已停止。'})

    def restart_qq(self) -> None:
        """(Re)start the QQ relay with the current settings."""
        self._stop_qq()
        self._start_qq()

    def set_qq_enabled(self, enabled: bool) -> None:
        self.config.qq.enabled = bool(enabled)
        self._persist_config(self.config)
        try:
            if enabled:
                if not self._qq.running:
                    self._start_qq()
            else:
                self._stop_qq()
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '切换 QQ 转述出错: ' + str(e)})
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': 'QQ 转述已' + ('启用' if enabled else '禁用') + '。'})

    def _on_qq_event(self, ev: Dict[str, Any]) -> None:
        gen = ev.get('__engine_generation')
        if gen is not None and gen != getattr(self._qq, 'generation', gen):
            return
        self._qq_events.put(ev)

    def _process_qq_event(self, ev: Dict[str, Any]) -> None:
        gen = ev.pop('__engine_generation', None)
        if gen is not None and gen != getattr(self._qq, 'generation', gen):
            return
        event = ev.get('event')
        if event == 'log':
            self._post_ui({'kind': 'log', 'level': ev.get('level', 'info'),
                           'message': '[QQ] ' + ev.get('message', '')})
        elif event == 'error':
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[QQ] ' + ev.get('message', '')})
        elif event == 'status':
            state = ev.get('state')
            self._qq_connected = (state == 'connected')
            self._post_ui({'kind': 'qqStatus', 'state': state,
                           'selfId': ev.get('selfId', '')})
            if state != self._qq_last_state:
                self._qq_last_state = state
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': '[QQ] ' + ('已连接网关' if self._qq_connected else '已断开')})
        elif event == 'restricted':
            self._qq_connected = False
            self._post_ui({'kind': 'qqStatus', 'state': 'restricted'})
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[QQ] 账号可能受限/离线：' + str(ev.get('message') or '')
                                      + '（已停止自动重连，请登录 NapCat 检查；修复后点「启动/重连 QQ」）'})
        elif event == 'loginInfo':
            uin = str(ev.get('uin') or '').strip()
            nick = str(ev.get('nickname') or '').strip()
            if uin:
                if self._qq_nicknames.get(uin) != nick:
                    self._qq_nicknames[uin] = nick
                    self._save_qq_accounts()
                if nick:
                    self._post_ui({'kind': 'log', 'level': 'info',
                                   'message': f'[QQ] 已登录 {nick}({uin})'})
        elif event == 'health':
            if ev.get('online'):
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': '[QQ] 在线检测恢复：'
                                          + str(ev.get('nickname') or ev.get('selfId') or '')})
        elif event == 'groups':
            names = ev.get('groups') or []
            if names:
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': '[QQ] 群列表: ' + ', '.join(
                                   f"{g.get('name')}({g.get('id')})" for g in names)})
        elif event == 'qqMessage':
            self._relay_qq_message(ev)
        elif event == 'end':
            self._qq_connected = False
            self._post_ui({'kind': 'qqStatus', 'state': 'disconnected'})

    # ------------------------------------------------------------------
    # QQ 群彩蛋：有人发「睡觉」/ 睡觉表情包时回一张图片
    # ------------------------------------------------------------------
    def _sleep_keyword_list(self) -> List[str]:
        raw = str(getattr(self.config.qq, 'sleepMemeKeywords', '') or '')
        out: List[str] = []
        for part in re.split(r'[,，;；、\s]+', raw):
            part = part.strip()
            if part and part not in out:
                out.append(part)
        return out or ['睡觉']

    def _sleep_face_list(self) -> List[str]:
        raw = str(getattr(self.config.qq, 'sleepMemeFaces', '') or '')
        out: List[str] = []
        for part in re.split(r'[,，;；、\s]+', raw):
            part = part.strip()
            if part and part not in out:
                out.append(part)
        return out

    def _sleep_lock(self) -> threading.Lock:
        lock = getattr(self, '_sleep_meme_lock', None)
        if lock is None:
            lock = threading.Lock()
            self._sleep_meme_lock = lock
        return lock

    def _sleep_image_path(self) -> str:
        raw = str(getattr(self.config.qq, 'sleepMemeReplyImage', '') or '').strip()
        if not raw:
            return ''
        if raw.lower().startswith('file://'):
            raw = urllib.parse.unquote(raw[7:])
            if re.match(r'^/[A-Za-z]:', raw):
                raw = raw[1:]
        if os.path.isabs(raw):
            return raw
        return os.path.join(BASE_DIR, raw)

    def _match_sleep_sticker(self, ev: Dict[str, Any], keywords: List[str],
                             faces: List[str]) -> bool:
        stickers = ev.get('stickers') or []
        if not isinstance(stickers, list):
            return False
        low_keywords = [k.lower() for k in keywords if k]
        for st in stickers:
            if not isinstance(st, dict):
                continue
            stype = str(st.get('type') or '').strip().lower()
            if stype == 'face':
                fid = str(st.get('id') or '').strip()
                if fid and fid in faces:
                    return True
            for key in ('summary', 'file', 'text', 'faceText'):
                val = str(st.get(key) or '').strip().lower()
                if val and any(k in val for k in low_keywords):
                    return True
        return False

    def _sleep_meme_send(self, group_id: str, reason: str) -> bool:
        qq = self.config.qq
        cooldown = max(0, int(getattr(qq, 'sleepMemeCooldownSeconds', 30) or 0))
        now = time.time()
        with self._sleep_lock():
            last = float(getattr(self, '_last_sleep_meme_at', 0.0) or 0.0)
            if cooldown and last and now - last < cooldown:
                return False
            path = self._sleep_image_path()
            if not path or not os.path.isfile(path):
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '[QQ彩蛋] 回复图片不存在：' + str(path)})
                return False
            try:
                with open(path, 'rb') as f:
                    data = f.read()
            except OSError as e:
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '[QQ彩蛋] 读取回复图片失败：' + str(e)})
                return False
            if not data:
                return False
            segments = [{'type': 'image', 'data': {
                'file': 'base64://' + base64.b64encode(data).decode('ascii')}}]
            ok = self._qq.send_group(group_id, '', segments=segments)
            if ok:
                self._last_sleep_meme_at = now
                self._post_ui({'kind': 'log', 'level': 'qq',
                               'message': f'[QQ彩蛋] 检测到{reason}，已在群 {group_id} 发送起床图片。'})
            else:
                self._post_ui({'kind': 'log', 'level': 'error',
                               'message': '[QQ彩蛋] 发送起床图片失败（QQ 未连接？）'})
            return ok

    def _sleep_ocr_text(self, data: bytes) -> str:
        key = hashlib.md5(data).hexdigest()
        cache = getattr(self, '_sleep_ocr_cache', None)
        if cache is None:
            cache = {}
            self._sleep_ocr_cache = cache
        if key in cache:
            return cache[key]
        try:
            from . import ocr as ocr_mod
            text = ocr_mod.ocr_bytes(data, timeout=8.0)
        except Exception:  # noqa: BLE001
            text = ''
        if len(cache) > 256:
            cache.clear()
        cache[key] = text
        return text

    @staticmethod
    def _iter_image_candidates(images) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for item in images or []:
            if isinstance(item, dict):
                out.append(item)
            elif isinstance(item, (list, tuple)):
                for sub in item:
                    if isinstance(sub, dict):
                        out.append(sub)
        return out

    def _sleep_meme_ocr_worker(self, ev: Dict[str, Any], group_id: str,
                               keywords: List[str]) -> None:
        try:
            cands = self._iter_image_candidates(ev.get('images'))
            if not cands:
                return
            seen = set()
            for cand in cands[:6]:
                data = None
                try:
                    data = self._fetch_image_bytes(cand, timeout=6.0,
                                                   max_bytes=8 * 1024 * 1024)
                except Exception:  # noqa: BLE001
                    data = None
                if not data:
                    continue
                sig = hashlib.md5(data).hexdigest()
                if sig in seen:
                    continue
                seen.add(sig)
                text = self._sleep_ocr_text(data)
                if not text:
                    continue
                flat = re.sub(r'\s+', '', text).lower()
                hit = next((k for k in keywords if k.lower() in flat), '')
                if hit:
                    self._sleep_meme_send(group_id, f'表情包文字「{hit}」')
                    return
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[QQ彩蛋] 识别表情包失败: ' + str(e)})

    def _maybe_sleep_meme_reply(self, ev: Dict[str, Any]) -> bool:
        qq = self.config.qq
        if not bool(getattr(qq, 'sleepMemeEnabled', False)):
            return False
        group_id = str(ev.get('groupId') or '').strip()
        if not group_id:
            return False
        keywords = self._sleep_keyword_list()
        faces = self._sleep_face_list()
        content = str(ev.get('content') or '')
        text = content.replace(QQ_IMAGE_TOKEN, ' ').replace(QQ_VIDEO_TOKEN, ' ')
        flat = re.sub(r'\s+', '', text).lower()
        hit = next((k for k in keywords if k.lower() in flat), '')
        if hit:
            return self._sleep_meme_send(group_id, f'文字「{hit}」')
        if self._match_sleep_sticker(ev, keywords, faces):
            return self._sleep_meme_send(group_id, '睡觉表情')
        if bool(getattr(qq, 'sleepMemeOcr', True)) and (ev.get('images') or []):
            # OCR 启动外部进程较慢，放到后台线程，避免卡住事件循环。
            threading.Thread(target=self._sleep_meme_ocr_worker,
                             args=(ev, group_id, keywords), daemon=True).start()
        return False

    def _relay_qq_message(self, ev: Dict[str, Any]) -> None:
        qq = self.config.qq
        tool_trigger = self._qq_tool_trigger()
        content_raw = str(ev.get('content') or '')
        # 开了「必须带群内工具提示词」时，只有含该提示词的消息才转发到 MC。
        # 网站 API 记录不受影响，仍然是完整群消息。
        mc_forward_allowed = (not qq.forwardRequireToolTrigger
                              or (bool(tool_trigger) and tool_trigger in content_raw))
        # QQ 群内命令（如 [AI]在线玩家）只回复群，不转发到 MC / 网站。
        if self._handle_qq_command(ev):
            return
        # 彩蛋：群友发「睡觉」文字 / 睡觉表情包时回一张「起床」图。与 QQ→MC
        # 是否开启无关，只要 QQ 网关在线就生效。
        try:
            self._maybe_sleep_meme_reply(ev)
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[QQ彩蛋] 处理失败: ' + str(e)})
        # Save media once: they are needed by both the website API and the
        # in-game link relay (and must still be saved when MC is offline).
        saved_images: List[Dict[str, Any]] = []
        saved_videos: List[Dict[str, Any]] = []
        if (qq.imageAsLink or qq.webApiEnabled) and (ev.get('images') or ev.get('videos')):
            try:
                saved_images = self._prepare_qq_images(ev)
                saved_videos = self._prepare_qq_videos(ev)
            except Exception as e:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'error',
                               'message': '[QQ] 图片/视频处理失败: ' + str(e)})
        if qq.webApiEnabled:
            try:
                display_ev = dict(ev)
                display_ev['content'] = self._qq_display_text(ev.get('content') or '')
                self._photo.record_qq_message(
                    display_ev, [x['name'] for x in saved_images],
                    [x['name'] for x in saved_videos])
            except Exception as e:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '[QQ] 记录网站消息失败: ' + str(e)})
        # Direction switch: turning QQ->MC off only stops forwarding; the QQ /
        # OneBot connection (and MC->QQ) keeps running.
        if not qq.qqToMcEnabled:
            return
        if not mc_forward_allowed:
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': '[QQ] 未带群内工具提示词，已跳过转发到 MC：'
                                      + content_raw[:80]})
            return
        if not self._engine.running:
            # Surface *why* nothing was forwarded instead of silently dropping.
            now = time.time()
            if now - self._qq_relay_warn_at > 30:
                self._qq_relay_warn_at = now
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '[QQ] 收到群消息，但 MC 机器人未连接，无法转发到游戏；'
                                          '请先点顶部「连接」进入服务器。'})
            return
        content = ev.get('content') or ''
        if qq.forwardRequireToolTrigger and tool_trigger:
            content = content.replace(tool_trigger, '', 1).strip()
        if qq.imageAsLink and (saved_images or saved_videos):
            content = self._attach_image_links(ev, content, saved_images, saved_videos)
        # 下载失败/未开转链接时，把内部标记还原成可读占位符。
        content = self._qq_display_text(content)
        text = self._format_qq_message(ev, content=content)
        if not text:
            return
        if not self._engine.say(text):
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[QQ] 转述失败（MC 未连接）。'})
            return
        # Log the relay once: the engine's chatSent echo below is re-tagged as
        # 'qq' when it matches this pending entry (avoids a duplicate line).
        self._qq_pending_relays.append(text)
        if len(self._qq_pending_relays) > 50:
            del self._qq_pending_relays[:len(self._qq_pending_relays) - 50]

    # ------------------------------------------------------------------
    # QQ 群内命令
    # ------------------------------------------------------------------
    @staticmethod
    def _qq_display_text(content: str) -> str:
        """把内部媒体标记还原成网站/日志里可读的 ``[图片]`` / ``[视频]``。"""
        return (str(content or '')
                .replace(QQ_IMAGE_TOKEN, '[图片]')
                .replace(QQ_VIDEO_TOKEN, '[视频]'))

    def _qq_tool_trigger(self) -> str:
        trigger = str(getattr(self.config.qq, 'toolTrigger', '') or '').strip()
        return trigger or '[AI工具]'

    def _qq_online_reply(self) -> str:
        if not self._engine.running:
            return '机器人不在线（未连接游戏服务器），暂时查不到在线玩家。'
        players = self.refresh_player_list(wait=3.0)
        fresh = self.player_list_fresh()
        me = (self._bot_username or '').strip().lower()
        names = []
        for name in players:
            name = str(name or '').strip()
            if not name or (me and name.lower() == me):
                continue
            if name not in names:
                names.append(name)
        names.sort(key=str.lower)
        if names:
            text = f'在线玩家（{len(names)}）：' + '、'.join(names)
            if not fresh:
                text += '\n（服务器未及时返回最新名单，可能过期）'
            return text
        return '当前没有其他在线玩家。' if fresh else '没拿到最新在线名单（服务器未及时返回），请稍后再试。'

    def _qq_usage(self) -> str:
        t = self._qq_tool_trigger()
        lines = [f'群内工具命令（发 {t}帮助菜单 随时再看）：',
                 f'{t}在线玩家',
                 f'{t}视频',
                 f'{t}音乐 歌名']
        cfg = self._misc()
        if cfg.qqBindEnabled:
            lines += [
                f'{t}绑定游戏账号 <游戏ID>',
                f'{t}换绑游戏账号 <新游戏ID>（绑定满 {cfg.qqBindChangeCooldownMinutes} 分钟才可换）',
                f'{t}解绑游戏账号（解绑后 {cfg.qqBindUnbindCooldownMinutes} 分钟内不能再绑定）',
                f'{t}签到（群签到，奖励发到游戏内 + 送活跃积分）',
                f'{t}积分（查询活跃积分；{cfg.qqPointExchangeRate} 积分 = 1 游戏币）',
                f'{t}兑换 <积分数量>（兑换成游戏币）',
                f'{t}购买补签卡（{getattr(cfg, "makeupCardPrice", 20)} 积分/张）',
                f'{t}补签（补昨天漏签；恢复连签、累计 +1，不发金币）',
                f'{t}购买翻倍卡 <次数：1|3|5>（生效 1/3/5 次，'
                f'{getattr(cfg, "doubleCardPrice1", 50)}/'
                f'{getattr(cfg, "doubleCardPrice3", 100)}/'
                f'{getattr(cfg, "doubleCardPrice5", 188)} 积分）',
            ]
        return '\n'.join(lines)

    def _qq_send_text(self, group_id: str, text: str, limit: int = 1500) -> None:
        """把长文本按行/长度切成几条 QQ 消息发出去。"""
        text = str(text or '').strip()
        if not text:
            return
        while text:
            if len(text) <= limit:
                chunk, text = text, ''
            else:
                cut = text.rfind('\n', 0, limit)
                if cut < limit // 3:
                    cut = limit
                chunk, text = text[:cut], text[cut:].lstrip('\n')
            if not self._qq.send_group(group_id, chunk):
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '[QQ] 工具命令回复失败（QQ 未连接？）'})
                return
            if text:
                time.sleep(0.3)

    def _handle_qq_command(self, ev: Dict[str, Any]) -> bool:
        """处理 QQ 群内工具命令；返回 True 表示已消费（不再转发到 MC）。"""
        trigger = self._qq_tool_trigger()
        content = str(ev.get('content') or '').strip()
        m = re.match(r'^' + re.escape(trigger) + r'\s*(.*)$', content,
                     re.IGNORECASE | re.DOTALL)
        if not m:
            return False
        group_id = str(ev.get('groupId') or '').strip()
        rest = m.group(1).strip()
        sender = str(ev.get('sender') or '').strip()
        low = rest.lower()
        # 任何以工具前缀开头的消息都消费掉，避免落到 MC 里触发 AI 对话。
        if not group_id:
            return True
        if (not rest or low in ('帮助', '帮助菜单', '菜单', '菜单命令', '命令', '命令列表',
                                'help', 'help menu', '?', '？', '用法', '说明')):
            self._qq_send_text(group_id, self._qq_usage())
            return True
        if (low in ('在线玩家', '在线人数', '玩家', '在线', '谁在线', 'players', 'list')
                or low.startswith('在线玩家')):
            reply = self._qq_online_reply()
            self._qq_send_text(group_id, reply)
            self._post_ui({'kind': 'log', 'level': 'qq',
                           'message': f'[QQ] 在线玩家查询（{group_id}）：{reply}'})
            return True
        if (low in ('视频', '视频推荐', '推荐视频', 'b站', 'bilibili', '看看视频', '追番')
                or low.startswith('视频')):
            self._qq_video_request(group_id, sender)
            return True
        for word in ('音乐', '点歌', 'music', 'song', '搜歌'):
            if low == word or low.startswith(word):
                query = rest[len(word):].strip(' ：:，,、')
                if not query:
                    self._qq_send_text(group_id, f'用法：{trigger}音乐 歌名')
                else:
                    threading.Thread(target=self._qq_music_worker,
                                     args=(group_id, query), daemon=True).start()
                return True
        if self._handle_qq_account_command(group_id, ev, rest, low):
            return True
        if getattr(self.config.qq, 'forwardRequireToolTrigger', False):
            # 开了「必须带工具提示词」时，未知内容不当作工具命令消费，
            # 让它带着提示词转发到 MC。
            return False
        self._qq_send_text(group_id, '不认识的工具命令。\n' + self._qq_usage())
        return True

    # ------------------------------------------------------------------
    # QQ 群内绑定游戏账号 / 群签到 / 活跃积分（v0.4.4）
    # ------------------------------------------------------------------
    def _qq_bindings_table(self) -> 'storage.BindingTable':
        # QQ 绑定独立库 qq_bindings.db（MySQL 模式仍走远端 data_qq_bindings，行为不变）
        return storage.BindingTable(BASE_DIR, QQ_BINDINGS_FILE)

    def _qq_points_table(self) -> 'storage.JsonTable':
        return storage.JsonTable(QQ_POINTS_FILE, 'qq_points')

    @staticmethod
    def _qq_fmt(template: Any, **kw: Any) -> str:
        text = str(template or '')
        for key, val in kw.items():
            text = text.replace('{' + key + '}', str(val))
        return text

    def _qq_binding_get(self, qq_id: str) -> Dict[str, Any]:
        try:
            rec = self._qq_bindings_table().get(str(qq_id))
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[QQ绑定] 读取绑定记录失败：{exc}'})
            return {}
        return rec if isinstance(rec, dict) else {}

    def _qq_binding_save(self, qq_id: str, rec: Dict[str, Any]) -> bool:
        try:
            self._qq_bindings_table().set(str(qq_id), rec)
            return True
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[QQ绑定] 保存绑定记录失败：{exc}'})
            return False

    @staticmethod
    def _qq_points_key(player: str) -> str:
        return str(player or '').strip().lower()

    def _qq_points_get(self, player: str) -> int:
        key = self._qq_points_key(player)
        if not key:
            return 0
        try:
            rec = self._qq_points_table().get(key)
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[QQ积分] 读取积分失败：{exc}'})
            return 0
        try:
            return max(0, int((rec or {}).get('points') or 0))
        except (TypeError, ValueError):
            return 0

    def _qq_points_set(self, player: str, points: int) -> bool:
        key = self._qq_points_key(player)
        if not key:
            return False
        value = max(0, int(points))
        try:
            self._qq_points_table().set(key, {'player': str(player).strip(),
                                              'points': value})
            return True
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[QQ积分] 保存积分失败：{exc}'})
            return False

    def _qq_points_add(self, player: str, delta: int) -> Optional[int]:
        cur = self._qq_points_get(player)
        new_total = max(0, cur + int(delta))
        return new_total if self._qq_points_set(player, new_total) else None

    # ------------------------------------------------------------------
    # 补签卡 / 签到翻倍卡库存（qq_cards 表，按游戏账号）
    # ------------------------------------------------------------------
    def _qq_cards_table(self) -> 'storage.JsonTable':
        return storage.JsonTable(QQ_CARDS_FILE, 'qq_cards')

    @staticmethod
    def _qq_cards_norm(rec: Any) -> Dict[str, int]:
        rec = rec if isinstance(rec, dict) else {}
        try:
            makeup = max(0, int(rec.get('makeup') or 0))
        except (TypeError, ValueError):
            makeup = 0
        try:
            double = max(0, int(rec.get('double') or 0))
        except (TypeError, ValueError):
            double = 0
        return {'makeup': makeup, 'double': double}

    def _qq_cards_get(self, player: str) -> Dict[str, int]:
        key = self._qq_points_key(player)
        if not key:
            return {'makeup': 0, 'double': 0}
        try:
            rec = self._qq_cards_table().get(key)
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[卡片] 读取库存失败：{exc}'})
            return {'makeup': 0, 'double': 0}
        return self._qq_cards_norm(rec)

    def _qq_cards_set(self, player: str, makeup: int, double: int) -> bool:
        key = self._qq_points_key(player)
        if not key:
            return False
        try:
            self._qq_cards_table().set(key, {
                'player': str(player).strip(),
                'makeup': max(0, int(makeup)),
                'double': max(0, int(double)),
            })
            return True
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[卡片] 保存库存失败：{exc}'})
            return False

    def _qq_cards_add(self, player: str, makeup: int = 0,
                      double: int = 0) -> Optional[Dict[str, int]]:
        cur = self._qq_cards_get(player)
        nm = max(0, cur['makeup'] + int(makeup))
        nd = max(0, cur['double'] + int(double))
        if not self._qq_cards_set(player, nm, nd):
            return None
        return {'makeup': nm, 'double': nd}

    # ------------------------------------------------------------------
    # 补签卡 / 翻倍卡（活跃积分购买）与游戏内打赏
    # ------------------------------------------------------------------
    def _buy_makeup_card(self, player: str, trigger: str = '/') -> str:
        cfg = self._misc()
        price = max(0, int(getattr(cfg, 'makeupCardPrice', 20) or 0))
        bal = self._qq_points_get(player)
        if bal < price:
            return f'【补签卡】活跃积分不足：当前 {bal} 积分，需要 {price} 积分。'
        if not self._qq_points_set(player, bal - price):
            return '【补签卡】扣除积分失败，请稍后再试。'
        cards = self._qq_cards_add(player, makeup=1)
        if cards is None:
            self._qq_points_set(player, bal)
            return '【补签卡】保存卡片失败，积分已退回，请稍后再试。'
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[补签卡] {player} 用 {price} 积分购买 1 张（现有 {cards["makeup"]} 张）'})
        return (f'【补签卡】已用 {price} 活跃积分购买 1 张补签卡'
                f'（现有 {cards["makeup"]} 张，剩余 {bal - price} 积分）。'
                f'用 {trigger}补签 补昨天漏签。')

    def _buy_double_card(self, player: str, qty_text: Any, trigger: str = '/') -> str:
        cfg = self._misc()
        qty_raw = re.sub(r'\s*次\s*$', '', str(qty_text or '').strip())
        prices = {
            '1': max(0, int(getattr(cfg, 'doubleCardPrice1', 50) or 0)),
            '3': max(0, int(getattr(cfg, 'doubleCardPrice3', 100) or 0)),
            '5': max(0, int(getattr(cfg, 'doubleCardPrice5', 188) or 0)),
        }
        if qty_raw not in prices:
            return (f'【翻倍卡】用法：{trigger}购买翻倍卡 <次数：1|3|5>（1 次生效 {prices["1"]} 积分 / '
                    f'3 次生效 {prices["3"]} 积分 / 5 次生效 {prices["5"]} 积分）。'
                    f'例：{trigger}购买翻倍卡 1次')
        qty = int(qty_raw)
        price = prices[qty_raw]
        bal = self._qq_points_get(player)
        if bal < price:
            return f'【翻倍卡】活跃积分不足：当前 {bal} 积分，需要 {price} 积分。'
        if not self._qq_points_set(player, bal - price):
            return '【翻倍卡】扣除积分失败，请稍后再试。'
        cards = self._qq_cards_add(player, double=qty)
        if cards is None:
            self._qq_points_set(player, bal)
            return '【翻倍卡】保存卡片失败，积分已退回，请稍后再试。'
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[翻倍卡] {player} 用 {price} 积分购买 {qty} 次（剩余 {cards["double"]} 次）'})
        return (f'【翻倍卡】已用 {price} 活跃积分购买 {qty} 次签到翻倍'
                f'（剩余 {cards["double"]} 次，剩余 {bal - price} 积分）。'
                f'下次签到自动消耗 1 次，金币奖励 ×2（不翻物品）。')

    def _use_makeup_card(self, player: str, trigger: str = '/') -> str:
        cards = self._qq_cards_get(player)
        if cards['makeup'] <= 0:
            return (f'【补签】你没有补签卡。可发送 {trigger}购买补签卡'
                    f'（{max(0, int(getattr(self._misc(), "makeupCardPrice", 20) or 0))} 活跃积分/张）。')
        info = self.daily.makeup_yesterday(player)
        reason = str(info.get('reason') or '')
        if reason == 'already_signed_today':
            return '【补签】你今天已经签到过了，补签卡只能补昨天漏签（请在今天签到前使用）。'
        if reason == 'already_signed_yesterday':
            return '【补签】昨天已经签过，不需要补签。'
        if not info.get('ok'):
            return '【补签】读写签到记录失败，补签卡未扣除，请稍后再试。'
        after = self._qq_cards_add(player, makeup=-1)
        left = after['makeup'] if after is not None else max(0, cards['makeup'] - 1)
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[补签] {player} 补签 {info.get("day")} 成功'
                                  f'（连签 {info.get("streak")} 天 / 累计 {info.get("total")} 次）'})
        return (f'【补签】{player} 已补签 {info.get("day")}'
                f'（连续 {info.get("streak")} 天，累计 {info.get("total")} 次）；'
                f'剩余补签卡 {left} 张。本次补签不发金币奖励。')

    def _tip_command(self, player: str, arg: str, private: bool = False) -> None:
        cfg = self._misc()
        if not getattr(cfg, 'tipEnabled', True):
            self._reply_to(player, '【打赏】打赏功能没开（服主可在「杂项」配置打开）。', private)
            return
        m = re.match(r'^(\d{5,12})\s+(\d+)\s*$', str(arg or '').strip())
        if not m:
            self._reply_to(player, '【打赏】用法：打赏 <QQ号> <活跃积分>（例：打赏 12345678 50）', private)
            return
        qq, amount = m.group(1), int(m.group(2))
        if amount <= 0:
            self._reply_to(player, '【打赏】积分数量必须是正整数。', private)
            return
        rec = self._qq_binding_get(qq)
        target = str(rec.get('game_id') or '').strip()
        if not target:
            self._reply_to(player, f'【打赏】QQ {qq} 还没有绑定游戏账号，暂时无法打赏。', private)
            return
        if target.lower() == str(player or '').strip().lower():
            self._reply_to(player, '【打赏】不能打赏给自己。', private)
            return
        bal = self._qq_points_get(player)
        if bal < amount:
            self._reply_to(player, f'【打赏】活跃积分不足：当前 {bal} 积分，想打赏 {amount} 积分。', private)
            return
        if not self._qq_points_set(player, bal - amount):
            self._reply_to(player, '【打赏】扣除积分失败，请稍后再试。', private)
            return
        added = self._qq_points_add(target, amount)
        if added is None:
            self._qq_points_set(player, bal)
            self._reply_to(player, '【打赏】入账失败，积分已退回，请稍后再试。', private)
            return
        self._reply_to(player,
                       f'【打赏】已打赏 QQ {qq}（游戏账号 {target}）{amount} 活跃积分，'
                       f'你剩余 {bal - amount} 积分。', private)
        try:
            tpl = str(getattr(cfg, 'tipBroadcastText', '') or '').strip()
            if tpl and getattr(self._engine, 'running', False):
                text = _strip_mc_codes(self._qq_fmt(
                    tpl, **{'from': player, 'qq': qq, 'to': target, 'points': amount}))
                if text:
                    self.send_chat(text)
        except Exception:  # noqa: BLE001
            pass
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[打赏] {player} → QQ {qq}（{target}）{amount} 活跃积分'})

    def _maybe_card_or_tip_command(self, player: str, body: str,
                                   private: bool = False) -> bool:
        """[Bot]购买补签卡 / [Bot]补签 / [Bot]购买翻倍卡 <次数：1|3|5> / [Bot]打赏 QQ 积分。"""
        raw = re.sub(r'[&§][0-9a-fk-orA-FK-OR]', '', str(body or ''), flags=re.I).strip()
        if not raw:
            return False
        low = raw.lower()
        trigger = '/'
        if low in ('购买补签卡', '买补签卡', '买补签'):
            self._reply_to(player, self._buy_makeup_card(player, trigger), private)
            return True
        if low in ('补签', '补签签到', '使用补签卡'):
            self._reply_to(player, self._use_makeup_card(player, trigger), private)
            return True
        m = re.match(r'^(?:购买|买)翻倍卡(?:\s+(.*))?$', raw)
        if m:
            self._reply_to(player, self._buy_double_card(player, m.group(1) or '', trigger), private)
            return True
        m = re.match(r'^打赏(?:\s+(.*))?$', raw)
        if m:
            self._tip_command(player, m.group(1) or '', private)
            return True
        return False

    @staticmethod
    def _fmt_wait(seconds: float) -> str:
        s = max(0, int(float(seconds) + 0.999))
        if s >= 3600:
            h, rem = divmod(s, 3600)
            m = rem // 60
            return f'{h} 小时 {m} 分钟' if m else f'{h} 小时'
        if s >= 60:
            m, rem = divmod(s, 60)
            return f'{m} 分 {rem} 秒' if rem else f'{m} 分钟'
        return f'{s} 秒'

    def _qq_binding_owner(self, game_id: str, exclude_qq: str = '') -> Optional[str]:
        """返回已绑定该游戏账号的其他 QQ 号（无则 None）。"""
        want = str(game_id or '').strip().lower()
        if not want:
            return None
        try:
            rows = self._qq_bindings_table().load_all()
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[QQ绑定] 读取绑定列表失败：{exc}'})
            return None
        for qq, rec in rows.items():
            if str(qq) == str(exclude_qq) or not isinstance(rec, dict):
                continue
            gid = str(rec.get('game_id') or '').strip()
            if gid and gid.lower() == want:
                return str(qq)
        return None

    def _qq_bind_vars(self, cfg, **extra: Any) -> Dict[str, Any]:
        out = {
            'trigger': self._qq_tool_trigger(),
            'unbind_minutes': int(cfg.qqBindUnbindCooldownMinutes),
            'change_minutes': int(cfg.qqBindChangeCooldownMinutes),
            'rate': int(cfg.qqPointExchangeRate),
        }
        out.update(extra)
        return out

    def _qq_broadcast_in_game(self, cfg, template: Any, **extra: Any) -> None:
        """QQ 群签到 / 积分兑换成功后在游戏公屏再喊一遍（模板为空或机器人离线则跳过）。"""
        raw = str(template or '').strip()
        if not raw or not self._bot_in_game():
            return
        text = _strip_mc_codes(self._qq_fmt(raw, **self._qq_bind_vars(cfg, **extra)))
        if text:
            self.send_chat(text)

    @staticmethod
    def _qq_sender_id(ev: Dict[str, Any]) -> str:
        return str(ev.get('senderId') or ev.get('userId') or '').strip()

    def _qq_account_gate(self, group_id: str, ev: Dict[str, Any]):
        """账号类命令公共检查：功能开关 + QQ 号；通过返回 (cfg, qq_id, sender)。"""
        cfg = self._misc()
        if not cfg.qqBindEnabled:
            self._qq_send_text(group_id, self._qq_fmt(cfg.qqBindOffText,
                                                      trigger=self._qq_tool_trigger()))
            return None
        qq_id = self._qq_sender_id(ev)
        if not qq_id:
            self._qq_send_text(group_id, '识别不到你的 QQ 号，请确认 QQ 引擎已更新并重启后再试。')
            return None
        return cfg, qq_id, str(ev.get('sender') or '').strip()

    def _handle_qq_account_command(self, group_id: str, ev: Dict[str, Any],
                                   rest: str, low: str) -> bool:
        """QQ 群内游戏账号绑定 / 解绑 / 换绑 / 签到 / 积分 / 兑换；返回 True 表示已消费。"""
        if low in ('签到', '打卡', 'checkin', 'check-in', '每日签到'):
            self._qq_checkin_command(group_id, ev)
            return True
        if low in ('购买补签卡', '买补签卡', '购买翻倍卡', '买翻倍卡', '补签', '补签签到') \
                or low.startswith(('购买翻倍卡', '买翻倍卡')):
            self._qq_card_command(group_id, ev, rest, low)
            return True
        if low in ('积分', '查询积分', '我的积分', '活跃积分', '积分查询', 'points'):
            self._qq_points_command(group_id, ev)
            return True
        m = re.match(r'^(?:积分)?兑换(?:积分|金币|游戏币)?\s*(.*)$', rest, re.DOTALL)
        if m:
            self._qq_exchange_command(group_id, ev, m.group(1))
            return True
        m = re.match(r'^换绑(?:\s*(?:游戏账号|账号))?\s*(.*)$', rest, re.DOTALL)
        if m:
            self._qq_change_bind_command(group_id, ev, m.group(1))
            return True
        if re.match(r'^解绑(?:\s*(?:游戏账号|账号))?\s*$', rest):
            self._qq_unbind_command(group_id, ev)
            return True
        m = re.match(r'^绑定(?:\s*(?:游戏账号|账号))?\s*(.*)$', rest, re.DOTALL)
        if m:
            self._qq_bind_command(group_id, ev, m.group(1))
            return True
        if re.match(r'^(绑定|解绑|换绑|兑换)', rest):
            t = self._qq_tool_trigger()
            self._qq_send_text(group_id, '账号 / 积分命令用法：\n'
                                         f'{t}绑定游戏账号 <游戏ID>\n'
                                         f'{t}换绑游戏账号 <新游戏ID>\n'
                                         f'{t}解绑游戏账号\n'
                                         f'{t}签到\n'
                                         f'{t}积分\n'
                                         f'{t}兑换 <积分数量>')
            return True
        return False

    def _qq_bind_command(self, group_id: str, ev: Dict[str, Any], game_id: str) -> None:
        gate = self._qq_account_gate(group_id, ev)
        if gate is None:
            return
        cfg, qq_id, sender = gate
        trigger = self._qq_tool_trigger()
        gid = str(game_id or '').strip()
        if not gid:
            self._qq_send_text(group_id, f'用法：{trigger}绑定游戏账号 <游戏ID>')
            return
        if not QQ_GAME_ID_RE.match(gid):
            self._qq_send_text(group_id, '游戏 ID 格式不对：只能填 1~16 位字母、数字或下划线。')
            return
        now = time.time()
        rec = self._qq_binding_get(qq_id)
        cur = str(rec.get('game_id') or '').strip()
        if cur:
            self._qq_send_text(group_id, f'你已绑定游戏账号 {cur}。\n'
                                         f'换绑：{trigger}换绑游戏账号 <新游戏ID>'
                                         f'（需绑定满 {int(cfg.qqBindChangeCooldownMinutes)} 分钟）\n'
                                         f'解绑：{trigger}解绑游戏账号')
            return
        unbind_cool = max(0, int(cfg.qqBindUnbindCooldownMinutes)) * 60
        unbound_at = float(rec.get('unbound_at') or 0)
        if unbind_cool and unbound_at and now - unbound_at < unbind_cool:
            wait = unbind_cool - (now - unbound_at)
            self._qq_send_text(group_id, f'解绑后需要冷却 {int(cfg.qqBindUnbindCooldownMinutes)} '
                                         f'分钟才能绑定新的游戏账号，还剩 {self._fmt_wait(wait)}。')
            return
        owner = self._qq_binding_owner(gid, exclude_qq=qq_id)
        if owner:
            self._qq_send_text(group_id, f'游戏账号 {gid} 已被其他 QQ 绑定，不能重复绑定。')
            return
        if not self._qq_binding_save(qq_id, {
                'game_id': gid, 'bound_at': now, 'unbound_at': 0.0, 'nick': sender}):
            self._qq_send_text(group_id, '绑定失败：保存记录出错，请稍后再试。')
            return
        self._qq_send_text(group_id, self._qq_fmt(
            cfg.qqBindSuccessText, **self._qq_bind_vars(cfg, qq=qq_id, player=gid)))
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[QQ绑定] {sender}({qq_id}) 绑定游戏账号 {gid}'})

    def _qq_unbind_command(self, group_id: str, ev: Dict[str, Any]) -> None:
        gate = self._qq_account_gate(group_id, ev)
        if gate is None:
            return
        cfg, qq_id, sender = gate
        trigger = self._qq_tool_trigger()
        rec = self._qq_binding_get(qq_id)
        cur = str(rec.get('game_id') or '').strip()
        if not cur:
            self._qq_send_text(group_id, f'你当前没有绑定游戏账号。绑定请发送 {trigger}绑定游戏账号 <游戏ID>')
            return
        rec.update({'game_id': '', 'bound_at': 0.0, 'unbound_at': time.time(),
                    'nick': sender})
        if not self._qq_binding_save(qq_id, rec):
            self._qq_send_text(group_id, '解绑失败：保存记录出错，请稍后再试。')
            return
        self._qq_send_text(group_id, self._qq_fmt(
            cfg.qqUnbindSuccessText, **self._qq_bind_vars(cfg, qq=qq_id, player=cur)))
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[QQ绑定] {sender}({qq_id}) 解绑游戏账号 {cur}'})

    def _qq_change_bind_command(self, group_id: str, ev: Dict[str, Any],
                                game_id: str) -> None:
        gate = self._qq_account_gate(group_id, ev)
        if gate is None:
            return
        cfg, qq_id, sender = gate
        trigger = self._qq_tool_trigger()
        gid = str(game_id or '').strip()
        if not gid:
            self._qq_send_text(group_id, f'用法：{trigger}换绑游戏账号 <新游戏ID>')
            return
        if not QQ_GAME_ID_RE.match(gid):
            self._qq_send_text(group_id, '游戏 ID 格式不对：只能填 1~16 位字母、数字或下划线。')
            return
        rec = self._qq_binding_get(qq_id)
        cur = str(rec.get('game_id') or '').strip()
        if not cur:
            self._qq_send_text(group_id, self._qq_fmt(
                cfg.qqNotBoundText, **self._qq_bind_vars(cfg)))
            return
        now = time.time()
        change_cool = max(0, int(cfg.qqBindChangeCooldownMinutes)) * 60
        bound_at = float(rec.get('bound_at') or 0)
        elapsed = (now - bound_at) if bound_at else change_cool
        if change_cool and elapsed < change_cool:
            wait = change_cool - elapsed
            self._qq_send_text(group_id, f'绑定满 {int(cfg.qqBindChangeCooldownMinutes)} 分钟才能换绑'
                                         f'（每 {int(cfg.qqBindChangeCooldownMinutes)} 分钟可换一次），'
                                         f'还需等待 {self._fmt_wait(wait)}。')
            return
        if gid.lower() == cur.lower():
            self._qq_send_text(group_id, '新游戏账号与当前绑定的相同，无需换绑。')
            return
        owner = self._qq_binding_owner(gid, exclude_qq=qq_id)
        if owner:
            self._qq_send_text(group_id, f'游戏账号 {gid} 已被其他 QQ 绑定，不能换绑到该账号。')
            return
        rec.update({'game_id': gid, 'bound_at': now, 'unbound_at': 0.0, 'nick': sender})
        if not self._qq_binding_save(qq_id, rec):
            self._qq_send_text(group_id, '换绑失败：保存记录出错，请稍后再试。')
            return
        self._qq_send_text(group_id, self._qq_fmt(
            cfg.qqChangeSuccessText, **self._qq_bind_vars(cfg, qq=qq_id, old=cur, player=gid)))
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[QQ绑定] {sender}({qq_id}) 换绑游戏账号 {cur} → {gid}'})

    def _qq_card_command(self, group_id: str, ev: Dict[str, Any],
                         rest: str, low: str) -> None:
        gate = self._qq_account_gate(group_id, ev)
        if gate is None:
            return
        cfg, qq_id, sender = gate
        trigger = self._qq_tool_trigger()
        rec = self._qq_binding_get(qq_id)
        gid = str(rec.get('game_id') or '').strip()
        if not gid:
            self._qq_send_text(group_id, self._qq_fmt(
                cfg.qqNotBoundText, **self._qq_bind_vars(cfg)))
            return
        if low in ('补签', '补签签到'):
            text = self._use_makeup_card(gid, trigger)
        elif low in ('购买补签卡', '买补签卡'):
            text = self._buy_makeup_card(gid, trigger)
        else:
            m = re.match(r'^(?:购买|买)翻倍卡(?:\s*(.*))?$', rest)
            arg = (m.group(1) or '').strip() if m else ''
            text = self._buy_double_card(gid, arg, trigger)
        self._qq_send_text(group_id, text)
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[QQ卡片] {sender}({qq_id}) → {gid}：{text.splitlines()[0][:80]}'})

    def _qq_checkin_command(self, group_id: str, ev: Dict[str, Any]) -> None:
        gate = self._qq_account_gate(group_id, ev)
        if gate is None:
            return
        cfg, qq_id, sender = gate
        rec = self._qq_binding_get(qq_id)
        gid = str(rec.get('game_id') or '').strip()
        if not gid:
            self._qq_send_text(group_id, self._qq_fmt(
                cfg.qqNotBoundText, **self._qq_bind_vars(cfg)))
            return
        online = self._bot_in_game()
        lines: List[str] = []
        # 机器人未连接服务器时也允许签到：奖励只入库标记「未发放」(pending)，
        # 等机器人进入服务器后由 GUI 弹出未发放成员列表让管理员决定发/不发。
        info = self._do_checkin(gid, reply=lines.append, defer=not online,
                                qq_id=qq_id, qq_nick=sender)
        info = info if isinstance(info, dict) else {}
        # 积分已由 _do_checkin 统一发放（群内/游戏内签到同一套逻辑），这里只取结果用于文案与公屏播报
        pts = int(info.get('points') or 0)
        balance = int(info.get('points_balance') or self._qq_points_get(gid))
        text = '\n'.join(str(x) for x in lines if str(x or '').strip()).strip()
        if not text:
            text = f'【签到】{gid} 本次签到没有返回结果，请稍后再试。'
        if not online and info.get('ok'):
            has_pending = False
            try:
                has_pending = any(r.get('player') == gid
                                  for r in self.daily.pending_rewards())
            except Exception:  # noqa: BLE001
                has_pending = True
            if has_pending:
                text += ('\n（机器人未连接游戏服务器：本次游戏内签到奖励已记录为「未发放」，'
                         '进入服务器后会提示管理员确认发放。）')
        self._qq_send_text(group_id, f'【QQ签到】{sender} → 游戏账号 {gid}\n{text}')
        # 有未发放奖励时立刻推给界面提示条（非模态；离线/重连期间也会显示，
        # 但只有进服后点「确定」才会真正发送）。
        if info.get('ok'):
            try:
                self._maybe_prompt_pending_checkin()
            except Exception:  # noqa: BLE001
                pass
        # 群里签到成功后在游戏公屏再喊一遍
        if info.get('ok'):
            self._qq_broadcast_in_game(cfg, cfg.qqCheckinBroadcastText,
                                       sender=sender, qq=qq_id, player=gid, points=pts,
                                       balance=balance, streak=info.get('streak', 0),
                                       total=info.get('total', 0))
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[QQ签到] {sender}({qq_id}) → {gid}：{text.splitlines()[0][:80]}'})

    def _qq_points_command(self, group_id: str, ev: Dict[str, Any]) -> None:
        gate = self._qq_account_gate(group_id, ev)
        if gate is None:
            return
        cfg, qq_id, sender = gate
        rec = self._qq_binding_get(qq_id)
        gid = str(rec.get('game_id') or '').strip()
        if not gid:
            self._qq_send_text(group_id, self._qq_fmt(
                cfg.qqNotBoundText, **self._qq_bind_vars(cfg)))
            return
        rate = max(1, int(cfg.qqPointExchangeRate))
        points = self._qq_points_get(gid)
        value = points // rate
        self._qq_send_text(group_id, self._qq_fmt(
            cfg.qqPointsText, **self._qq_bind_vars(cfg, player=gid, points=points,
                                                   value=value, qq=qq_id)))
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[QQ积分] {sender}({qq_id}) 查询 {gid}：{points} 积分'})

    def _qq_exchange_command(self, group_id: str, ev: Dict[str, Any],
                             raw_amount: str) -> None:
        gate = self._qq_account_gate(group_id, ev)
        if gate is None:
            return
        cfg, qq_id, sender = gate
        trigger = self._qq_tool_trigger()
        rec = self._qq_binding_get(qq_id)
        gid = str(rec.get('game_id') or '').strip()
        if not gid:
            self._qq_send_text(group_id, self._qq_fmt(
                cfg.qqNotBoundText, **self._qq_bind_vars(cfg)))
            return
        rate = max(1, int(cfg.qqPointExchangeRate))
        points = self._qq_points_get(gid)
        raw = str(raw_amount or '').strip()
        if raw in ('全部', '所有', 'all', 'max'):
            amount = (points // rate) * rate
        elif raw.isdigit():
            amount = int(raw)
        else:
            self._qq_send_text(group_id, f'用法：{trigger}兑换 <积分数量>'
                                         f'（{rate} 积分 = 1 游戏币；填「全部」可兑完）')
            return
        if amount <= 0 or points < rate:
            self._qq_send_text(group_id, f'你的活跃积分不足：当前 {points} 积分，'
                                         f'至少需要 {rate} 积分才能兑换 1 游戏币。')
            return
        if amount % rate != 0:
            self._qq_send_text(group_id, f'兑换数量需为 {rate} 的倍数（{rate} 积分 = 1 游戏币）。')
            return
        if amount > points:
            self._qq_send_text(group_id, f'积分不足：当前 {points} 积分，想兑换 {amount} 积分。')
            return
        if not getattr(self._engine, 'running', False):
            self._qq_send_text(group_id, '机器人还没上线（未连接游戏服务器），暂时不能兑换，请稍后再试。')
            return
        coins = amount // rate
        try:
            command = self._reward_command(cfg.qqPointExchangeCmd, gid, coins, '', 0)
        except ValueError:
            self._qq_send_text(group_id, '【积分兑换】兑换命令配置无效，本次未扣积分，'
                                         '请服主检查「杂项 → QQ 绑定」里的兑换命令。')
            return
        if not self._qq_points_set(gid, points - amount):
            self._qq_send_text(group_id, '【积分兑换】积分扣除失败（保存出错），本次未兑换，请稍后再试。')
            return
        status = 'unknown'
        try:
            self._remember_sent(command)
            result = self._engine.say_result(command)
            status = result.status
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[QQ积分兑换] 发币命令异常：{exc}'})
            status = 'unknown'
        left = points - amount
        if status == 'submitted':
            self._qq_send_text(group_id, self._qq_fmt(
                cfg.qqExchangeText, **self._qq_bind_vars(cfg, player=gid, points=amount,
                                                         value=coins, balance=left, qq=qq_id)))
            self._qq_broadcast_in_game(cfg, cfg.qqExchangeBroadcastText,
                                       sender=sender, qq=qq_id, player=gid,
                                       points=amount, value=coins, balance=left)
            self._post_ui({'kind': 'log', 'level': 'qq',
                           'message': f'[QQ积分兑换] {sender}({qq_id}) → {gid}：'
                                      f'{amount} 积分 → {coins} 游戏币（{command}）'})
            return
        if status == 'not_sent':
            self._qq_points_set(gid, points)
            self._qq_send_text(group_id, '【积分兑换】发币命令没有送出，积分已退回，请稍后再试。')
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[QQ积分兑换] {gid} 发币未送出，已退回 {amount} 积分'})
            return
        self._qq_send_text(group_id, f'【积分兑换】已扣除 {amount} 积分并提交发币命令，但结果未确认；'
                                     f'请管理员核对 {gid} 是否到账（剩余 {left} 积分）。')
        self._post_ui({'kind': 'log', 'level': 'warn',
                       'message': f'[QQ积分兑换] {gid} {amount} 积分 → {coins} 游戏币结果未知（{command}）'})

    def _qq_video_request(self, group_id: str, sender: str) -> None:
        cfg = self._misc()
        if not cfg.videoEnabled:
            self._qq_send_text(group_id, '【视频推荐】这个功能没开（服主可在「杂项」页打开）')
            return
        if (cfg.videoSource or '') == 'fav' and not (cfg.biliCookie or '').strip():
            self._qq_send_text(group_id, '【视频推荐】现在是「我的收藏夹」来源，'
                                         '但还没配 B 站 Cookie，暂时用不了。')
            return
        now = time.time()
        cool = float(cfg.videoCooldownSeconds)
        last = self._video_last_at
        if last and now - last < cool:
            wait = int(cool - (now - last)) + 1
            text = _strip_mc_codes(cfg.videoCoolText)
            text = text.replace('{wait}', str(wait)).replace('{player}', sender)
            self._qq_send_text(group_id, text or f'视频推荐冷却中，请 {wait} 秒后再试。')
            return
        self._video_last_at = now
        threading.Thread(target=self._qq_video_worker,
                         args=(group_id, sender), daemon=True).start()

    def _qq_video_worker(self, group_id: str, sender: str) -> None:
        from . import bilibili
        cfg = self._misc()
        source = cfg.videoSource or 'anime'
        seen_key = source if source != 'fav' else 'fav:%d' % int(cfg.biliFavMediaId or 0)
        count = int(cfg.videoCount or 5)
        seen: Dict[str, List[str]] = getattr(self, '_video_seen', None) or {}
        self._video_seen = seen
        used = list(seen.get(seen_key) or [])
        try:
            items, why = bilibili.recommend_ex(source, count, exclude=used,
                                               cookie=cfg.biliCookie,
                                               media_id=cfg.biliFavMediaId)
        except Exception as e:  # noqa: BLE001
            items, why = [], f'{type(e).__name__}: {e}'
        if not items:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[视频推荐] QQ 抓取失败（{cfg.source_name()}）：{why}'})
            text = _strip_mc_codes(cfg.videoFailText).replace('{player}', sender)
            self._qq_send_text(group_id, text or '视频推荐暂时抓取失败，请稍后再试。')
            return
        seen[seen_key] = (used + [str(x.get('id')) for x in items])[-60:]
        lines = [f'【视频推荐】{cfg.source_name()}（{len(items)} 条）']
        for i, it in enumerate(items, 1):
            title = str(it.get('title') or '').strip()
            owner = str(it.get('owner') or '').strip()
            link = str(it.get('link') or '').strip()
            line = f'{i}. {title}'
            if owner:
                line += f' - {owner}'
            if link:
                line += f'\n{link}'
            lines.append(line)
        self._qq_send_text(group_id, '\n'.join(lines))
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[视频推荐] QQ 群 {group_id} 推了 {len(items)} 条'
                                  f'（{cfg.source_name()}，{sender} 点的）'})

    def _qq_music_worker(self, group_id: str, query: str) -> None:
        from . import netease
        try:
            song = netease.resolve(query, self.config.song.neteaseCookie)
        except Exception as e:  # noqa: BLE001
            self._qq_send_text(group_id, f'【音乐】搜索失败：{e}')
            return
        if not song:
            self._qq_send_text(group_id, f'【音乐】没找到「{query}」')
            return
        title = str(song.get('title') or query).strip()
        artists = ' / '.join(str(x) for x in (song.get('artists') or []) if x)
        text = f'【音乐】{title}' + (f' - {artists}' if artists else '')
        song_id = str(song.get('id') or '').strip()
        if song_id:
            text += f'\nhttps://music.163.com/song?id={song_id}'
        note = str(song.get('note') or '').strip()
        if note and not song.get('url'):
            text += f'\n{note}'
        self._qq_send_text(group_id, text)
        self._post_ui({'kind': 'log', 'level': 'qq',
                       'message': f'[音乐] QQ 群 {group_id} 搜索「{query}」→ {title}'})

    def _format_qq_message(self, ev: Dict[str, Any], content: Optional[str] = None) -> str:
        cfg = self.config.qq
        template = cfg.format or '&7&o[{group}][{name}]：{message}'
        group = _escape_mc_codes(_sanitize_text(ev.get('groupName') or ev.get('groupId') or ''))
        name = _escape_mc_codes(_sanitize_text(ev.get('sender') or ''))
        message = _escape_mc_codes(_sanitize_text(
            content if content is not None else (ev.get('content') or '')))
        try:
            text = template.format(group=group, name=name, message=message)
        except (KeyError, IndexError, ValueError):
            text = group + name + message
        text = _sanitize_text(text.replace('\n', ' ').strip())
        # 防止 URL 把后面的 [哭] 之类表情代码吞进 clickEvent.open_url。
        text = _separate_mc_urls(text)
        limit = min(250, max(20, int(cfg.maxLength or 220)))
        if _mc_len(text) > limit:
            text = _mc_clip(text, limit - 1) + '…'
        return text

    # ------------------------------------------------------------------
    # QQ image -> local HTTP links
    # ------------------------------------------------------------------
    def _image_base_url(self) -> str:
        cfg = self.config.qq
        if cfg.imagePublicBase:
            return cfg.imagePublicBase.rstrip('/')
        if self._public_base_cache:
            return self._public_base_cache
        self._public_base_cache = self._detect_public_base(cfg.imageHttpPort)
        return self._public_base_cache

    def _detect_public_base(self, port: int) -> str:
        fallback = f'http://127.0.0.1:{int(port)}'
        try:
            import httpx
        except Exception:  # noqa: BLE001
            return fallback
        for url in ('https://api.ipify.org', 'https://ifconfig.me/ip',
                    'https://ip.3322.net', 'https://api.ip.sb/ip'):
            try:
                r = httpx.get(url, timeout=4.0, headers={'User-Agent': 'curl/8'})
                ip = (r.text or '').strip().split()[0]
                # basic IPv4/IPv6 sanity
                if ip and len(ip) <= 45 and all(
                        c.isdigit() or c in '.:abcdefABCDEF' for c in ip):
                    return f'http://{ip}:{int(port)}'
            except Exception:  # noqa: BLE001
                continue
        return fallback

    @staticmethod
    def _image_hint(candidates) -> str:
        """优先挑「像文件名」的候选（带图片/视频扩展名），否则退回第一个。"""
        fallback = ''
        for cand in (candidates or []):
            if not isinstance(cand, dict):
                continue
            value = str(cand.get('value') or '')
            if not value:
                continue
            base = value.replace('\\', '/').split('?', 1)[0].rsplit('/', 1)[-1]
            if base.lower().endswith(Controller._MEDIA_EXTS):
                return value
            if not fallback:
                fallback = value
        return fallback

    def _media_limits(self):
        qq = self.config.qq
        try:
            max_mb = int(getattr(qq, 'mediaMaxMB', 100) or 0)
        except (TypeError, ValueError):
            max_mb = 100
        try:
            min_free_mb = int(getattr(qq, 'mediaMinFreeMB', 0) or 0)
        except (TypeError, ValueError):
            min_free_mb = 0
        return max(0, max_mb) * 1024 * 1024, max(0, min_free_mb)

    def _log_media(self, level: str, message: str) -> None:
        try:
            self._post_ui({'kind': 'log', 'level': level, 'message': message})
        except Exception:  # noqa: BLE001
            pass

    def _prepare_qq_media(self, candidates_list,
                          timeout: float = 8.0) -> List[Dict[str, Any]]:
        """把一组 QQ 图片/视频候选下载到 ``pic_http/``。

        返回含 name、url 與內部位置 index 的紀錄；下載失敗的
        项目会被跳过。网站 API 与 MC 公屏链接共用这一份结果，避免重复下载。
        """
        saved: List[Dict[str, Any]] = []
        preserve = bool(getattr(self.config.qq, 'imagePreserveName', False))
        max_bytes, min_free_mb = self._media_limits()
        if min_free_mb:
            try:
                free_mb = shutil.disk_usage(BASE_DIR).free / (1024 * 1024)
            except OSError:
                free_mb = float(min_free_mb)
            if free_mb < min_free_mb:
                now = time.time()
                if now - getattr(self, '_media_warn_at', 0.0) > 60:
                    self._media_warn_at = now
                    self._log_media('warn',
                                    f'[QQ] 磁盘剩余 {free_mb:.0f} MB，低于 {min_free_mb} MB，'
                                    '已暂停保存图片/视频')
                return saved
        for index, candidates in enumerate(candidates_list or []):
            data = None
            hint = self._image_hint(candidates)
            try:
                for cand in (candidates or []):
                    if not isinstance(cand, dict):
                        continue
                    data = self._fetch_image_bytes(cand, timeout=timeout,
                                                   max_bytes=max_bytes)
                    if data:
                        break
            except _MediaTooLarge:
                self._log_media('warn',
                                f'[QQ] 媒体超过单文件上限 {max_bytes // (1024 * 1024)} MB，'
                                '已跳过')
                continue
            if not data:
                continue
            name = save_image_bytes(data, hint, preserve_name=preserve)
            saved.append({'name': name, 'url': '/pic_http/' + name, 'index': index})
        return saved

    def _prepare_qq_images(self, ev: Dict[str, Any]) -> List[Dict[str, Any]]:
        """保存一条 QQ 消息里的图片（``ev['images']``）。"""
        return self._prepare_qq_media(ev.get('images') or [])

    def _prepare_qq_videos(self, ev: Dict[str, Any]) -> List[Dict[str, Any]]:
        """保存一条 QQ 消息里的视频（``ev['videos']``，如 .mp4）。

        视频比图片大，给更长的下载超时。
        """
        return self._prepare_qq_media(ev.get('videos') or [], timeout=30.0)

    def _apply_media_links(self, content: str, saved,
                           placeholder: str, token: str = '') -> str:
        """把占位符依次替换成可点链接。

        链接**后面强制加一个空格**：MC 客户端按「非空白」识别 URL，若紧跟
        中文/英文正文，正文会被并入链接，点开就变成 404。
        """
        if not saved:
            return content or ''
        base = self._image_base_url()
        out = content or ''
        pending = {}
        for index, item in enumerate(saved):
            name = str(item.get('name') if isinstance(item, dict) else item or '')
            if name:
                slot = item.get('index', index) if isinstance(item, dict) else index
                pending[slot] = base + '/pic_http/' + name
        # 新引擎用私有区标记真图片/真视频；老内容仍兼容 ``[图片]`` 占位符。
        use_token = bool(token and token in out)
        marker = token if use_token else placeholder
        ordinal = 0

        def replace(match):
            nonlocal ordinal
            link = pending.pop(ordinal, None)
            ordinal += 1
            if link is None:
                return match.group()
            end = match.end()
            tail = '' if end >= len(out) or out[end].isspace() else ' '
            return match.group() + ' ' + link + tail

        out = re.sub(re.escape(marker), replace, out)
        if use_token:
            out = out.replace(token, placeholder)
        # 没有对应占位符（如纯视频消息被网关省略了 [视频]）时补到末尾。
        for link in pending.values():
            out = out.rstrip() + ' ' + placeholder + ' ' + link
        return out

    def _attach_image_links(self, ev: Dict[str, Any], content: str,
                            saved: Optional[List[Dict[str, Any]]] = None,
                            videos: Optional[List[Dict[str, Any]]] = None) -> str:
        """把 ``[图片]`` / ``[视频]`` 依次替换成公屏可点的链接。"""
        if saved is None and videos is None:
            saved = self._prepare_qq_images(ev)
            videos = self._prepare_qq_videos(ev)
        out = self._apply_media_links(content, saved or [], '[图片]',
                                      QQ_IMAGE_TOKEN)
        return self._apply_media_links(out, videos or [], '[视频]',
                                       QQ_VIDEO_TOKEN)

    def _fetch_image_bytes(self, cand, timeout: float = 8.0,
                           max_bytes: int = 0) -> Optional[bytes]:
        if not isinstance(cand, dict):
            return None
        kind = cand.get('type')
        value = str(cand.get('value') or '')
        if not value:
            return None

        path = None
        if kind == 'path':
            path = value
        elif kind == 'file':
            if re.match(r'^https?://', value, re.IGNORECASE):
                kind = 'url'
            else:
                path = value
        if path:
            p = path
            if p.lower().startswith('file://'):
                p = p[7:]
            p = urllib.parse.unquote(p)
            if re.match(r'^/[A-Za-z]:', p):
                p = p[1:]
            try:
                if os.path.isfile(p):
                    if max_bytes and os.path.getsize(p) > max_bytes:
                        raise _MediaTooLarge(p)
                    with open(p, 'rb') as f:
                        return f.read()
            except OSError:
                pass
            return None

        if kind == 'url':
            try:
                import httpx
                headers = {'User-Agent': 'Mozilla/5.0',
                           'Referer': 'https://qun.qq.com/'}
                with httpx.stream('GET', value, timeout=timeout,
                                  follow_redirects=True, headers=headers) as r:
                    if r.status_code != 200:
                        return None
                    if max_bytes:
                        cl = r.headers.get('content-length')
                        if cl:
                            try:
                                if int(cl) > max_bytes:
                                    raise _MediaTooLarge(cl)
                            except ValueError:
                                pass
                    chunks = []
                    total = 0
                    for chunk in r.iter_bytes(64 * 1024):
                        total += len(chunk)
                        if max_bytes and total > max_bytes:
                            raise _MediaTooLarge(total)
                        chunks.append(chunk)
                    return b''.join(chunks) if chunks else None
            except _MediaTooLarge:
                raise
            except Exception:  # noqa: BLE001
                return None
        return None

    # ------------------------------------------------------------------
    # MC -> QQ relay ("[sentQ] ..." in public chat)
    # ------------------------------------------------------------------
    def _is_self_name(self, name: str) -> bool:
        """宽松判断某个聊天显示名是不是机器人自己（去掉称号/括号再比）。"""
        if not name or not self._bot_username:
            return False
        bot = str(self._bot_username).strip().lower()
        raw = str(name).strip().lower()
        if raw == bot:
            return True
        cleaned = re.sub(r'[\[【（(][^\]】）)]*[\]】）)]', '', raw).strip()
        return bool(bot) and (cleaned == bot or cleaned.endswith(bot) or raw.endswith(bot))

    def _looks_like_play_text(self, text: str) -> bool:
        """payload 是否像机器人自己发的播放文案（按 playText 的固定文字判断）。"""
        t = (text or '').strip().lower()
        if not t:
            return False
        template = (self.config.song.playText or '{player} 点了一首 {music}').lower()
        for chunk in re.split(r'\{[a-z]+\}', template):
            chunk = chunk.strip()
            if len(chunk) >= 3 and chunk in t:
                return True
        return False

    @staticmethod
    def _song_key(text: str) -> str:
        """歌曲去重用的归一化 key（去掉直链、括号备注、by 尾巴）。"""
        t = re.sub(r'\s*\|\s*.*$', '', str(text or '')).strip().lower()
        t = re.sub(r'[（(][^）)]*[）)]', '', t)
        t = re.sub(r'\bby\b.*$', '', t)
        return t.strip(' -—·\t')

    @staticmethod
    def _trigger_aliases(trigger: str) -> List[str]:
        """触发词的全角写法（``【点歌】`` / ``〔点歌〕`` / ``［点歌］``）。

        帮助说明里用的是这种写法 → 玩家照着打也能点歌（机器人两种都认），
        而客户端 Mod 只认半角 ``[点歌]``，所以**帮助消息不会被 Mod 当成一次点歌**
        （否则每个看帮助的人都会让 Mod 干等 30 秒，再报一句「没找到」）。
        """
        t = str(trigger or '').strip()
        if len(t) < 3 or t[0] != '[' or t[-1] != ']':
            return []
        body = t[1:-1]
        return [lb + body + rb for lb, rb in (('【', '】'), ('〔', '〕'), ('［', '］'))]

    @staticmethod
    def _msg_name(name: str) -> str:
        """玩家名能不能拿来发 ``/msg``（不能就返回空串）。

        顺手挡掉带空格 / 换行 / ``/`` / ``§`` 的名字，避免命令注入。
        """
        n = str(name or '').strip()
        if not n or len(n) > 32:
            return ''
        if any(ch.isspace() or ch in '/\\§' for ch in n):
            return ''
        return n

    def _song_private(self) -> bool:
        """是否「谁点谁听」：播放数据私聊发给点歌的人。"""
        return bool(getattr(self.config.song, 'privatePlay', True))

    def _send_song_line(self, who: str, line: str, is_play_data: bool = False) -> bool:
        """把一条点歌相关消息发出去：谁都听（公屏）或只放给点歌的人（私聊）。

        返回 True 表示是私聊发出去的。**长度按「整条命令」算**：私聊时 ``/msg <名字> ``
        也算进 MC 的 256 上限，超了服务器会直接踢机器人。
        """
        target = self._msg_name(who) if self._song_private() else ''
        if target:
            cmd = f'/msg {target} '
            budget = max(40, 250 - _mc_len(cmd))
            if _mc_len(line) > budget:
                line = _mc_clip(line, budget)   # 兜底截断（正常不会走到这：上面已按 limit 拆好）
            self._remember_sent(cmd + line)
            try:
                if self._engine.say(cmd + line):
                    return True
            except Exception:  # noqa: BLE001
                pass
            # 私聊发不出去（机器人没连上？）→ 退回公屏，至少点歌的人能听到
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[点歌] 私聊 {target} 失败，改发公屏'})
        self.send_chat(line)
        return False

    # ------------------------------------------------------------------
    # 通用指令：[触发词]帮助 / [触发词]好感度
    # （[触发词] = 机器人 AI 的触发词或点歌触发词，例如 [DiaoHelper]帮助 / [点歌]好感度）
    # ------------------------------------------------------------------
    def _bot_command_words(self) -> List[str]:
        """**提示词**（玩家配置页「触发正则」里配的那些，例如 ``[AI]`` / ``@DiaoHelper``）。

        和点歌的 ``[点歌]`` 不是一回事：``[点歌]xxx`` 是 Mod 的点歌指令，这里只认 AI 提示词。
        只在 AI 一个提示词都没配的时候，才拿点歌触发词兜底（免得一个都用不了）。
        """
        tokens: List[str] = []
        for src in (getattr(self, 'ai_config', None), getattr(self, 'ai_player', None)):
            cfg = getattr(src, 'config', src)
            try:
                raw = str(getattr(cfg, 'triggerRegex', '') or '')
            except Exception:  # noqa: BLE001
                raw = ''
            for part in _split_top_level_commas(raw):
                if part and part not in tokens:
                    tokens.append(part)
        if not tokens:
            t = (self.config.song.trigger or '').strip()
            if t:
                tokens.append(t)
        return tokens

    def _bot_command_patterns(self) -> List[Any]:
        """提示词编译成正则（复用 AI 自己那套规则：``[xxx]`` 当字面量，其余当正则）。"""
        pats: List[Any] = []
        for tok in self._bot_command_words():
            try:
                pats.append(_compile_trigger(tok))
            except Exception:  # noqa: BLE001
                continue
        return pats

    def _bot_trigger_hint(self) -> str:
        """帮助文案里展示的提示词（挑一个像 ``[AI]`` / ``@xxx`` 的）。"""
        tokens = self._bot_command_words()
        for tok in tokens:
            if _BRACKET_LITERAL.fullmatch(tok) or tok.startswith('@'):
                return tok
        return tokens[0] if tokens else '[AI]'

    def _maybe_bot_literal(self, player: str, content: str, raw: str = '',
                           private: bool = False) -> bool:
        """[Bot]Help / [Bot]运势 / [Bot]签到 等固定菜单命令（也兼容 [SentQ]xxx）。"""
        text = re.sub(r'[&§][0-9a-fk-orA-FK-OR]', '', str(content or raw or ''), flags=re.I).strip()
        text = _SENTQ_RE.sub('[Bot]', text)
        m = re.search(r'(?:^|\s)\[Bot\]\s*(.+)$', text, re.I)
        if not m:
            return False
        body = m.group(1).strip()
        if self._maybe_card_or_tip_command(player, body, private):
            return True
        cmd = body.lower()
        if cmd in ('help', '帮助', '菜单', '用法', '?', '？', '功能'):
            self._send_bot_help(player)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[帮助] {player} 打开了 [Bot]Help 菜单（已私聊）'})
            return True
        if cmd in ('运势', '今日运势', '今日吉凶', '吉凶', 'fortune'):
            self._reply_fortune(player, private)
            return True
        if cmd in ('签到', '打卡', 'checkin', 'check-in', '每日签到'):
            self._do_checkin(player, private)
            return True
        if cmd in ('聊天记录', '聊天记录网页', '记录', 'chat'):
            self._quiz_private(player, '聊天记录网页：' + self.chat_page_url())
            return True
        return False

    def _maybe_bot_movement(self, player: str, content: str, raw: str = '',
                            private: bool = False) -> bool:
        """[Bot]向前/后/左/右/左后... 或 [Bot]走到 x,z → 交给 mineflayer 行走（也兼容 [SentQ]xxx）。"""
        text = re.sub(r'[&§][0-9a-fk-orA-FK-OR]', '', str(content or raw or ''), flags=re.I).strip()
        text = _SENTQ_RE.sub('[Bot]', text)
        m = re.search(r'(?:^|\s)\[Bot\]\s*(.+)$', text, re.I)
        if not m:
            return False
        body = m.group(1).strip()
        if not body:
            return False
        if body in ('停止', '停下', '停', 'stop'):
            try:
                self._engine.send({'type': 'stopMove'})
                self._reply_to(player, '【Bot】已停止移动。', private)
            except Exception:  # noqa: BLE001
                pass
            return True
        dirs = {
            '向前': 'forward', '前进': 'forward', '前': 'forward',
            '向后': 'back', '后退': 'back', '后': 'back',
            '向左': 'left', '左': 'left', '向右': 'right', '右': 'right',
            '左后': 'left_back', '左前': 'left_forward',
            '右后': 'right_back', '右前': 'right_forward',
        }
        dm = re.fullmatch(r'(向前|前进|向后|后退|向左|向右|左后|右后|左前|右前|前|后|左|右)'
                          r'(?:\s*(\d+(?:\.\d+)?)\s*秒)?', body)
        if dm:
            direction = dirs.get(dm.group(1))
            seconds = float(dm.group(2)) if dm.group(2) else 1.2
            seconds = max(0.2, min(10.0, seconds))
            if not self._engine.running:
                self._reply_to(player, '【Bot】我还没上线，暂时走不了。', private)
                return True
            # 真正的移动由 bot_engine.js 直接解析并执行；这里只负责回复，
            # 不再重复发 stdin 命令，避免两个移动定时器互相打断。
            self._reply_to(player, f'【Bot】向{self._dir_label(direction)}走 {seconds:g} 秒。', private)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[Bot移动] {player} → {direction} {seconds:g}s'})
            return True
        cm = re.search(r'(?:走到|走到|前往|移动到|移动至|去)\s*x?\s*[=:：]?\s*(-?\d+(?:\.\d+)?)'
                       r'\s*[,，\s]+z?\s*[=:：]?\s*(-?\d+(?:\.\d+)?)', body, re.I)
        if cm:
            if not self._engine.running:
                self._reply_to(player, '【Bot】我还没上线，暂时走不了。', private)
                return True
            x, z = float(cm.group(1)), float(cm.group(2))
            # 移动由 Node 端直接执行，Python 只回复。
            self._reply_to(player, f'【Bot】开始走向 x={x:g}, z={z:g}。', private)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[Bot移动] {player} → x={x:g}, z={z:g}'})
            return True
        return False

    @staticmethod
    def _dir_label(direction: str) -> str:
        return {'forward': '前', 'back': '后', 'left': '左', 'right': '右',
                'left_forward': '左前', 'right_forward': '右前',
                'left_back': '左后', 'right_back': '右后'}.get(direction, direction)

    def _maybe_bot_command(self, player: str, content: str, raw: str = '',
                           private: bool = False) -> bool:
        """处理 ``[提示词]帮助`` / ``[提示词]好感度`` / ``[提示词]视频推荐`` / ``[提示词]今日幸运值``。

        返回 True 表示已处理（AI 别再插嘴）。``private=True`` 表示来自 /msg、/tell 私聊，
        回复也会走私聊。
        """
        text = (raw or content or '').strip()
        if not text:
            return False
        text = _SENTQ_RE.sub('[Bot]', text)
        for pat in self._bot_command_patterns():
            try:
                m = pat.search(text)
            except Exception:  # noqa: BLE001
                continue
            if not m:
                continue
            after = text[m.end():].strip().lstrip('：:，,、 ').strip()
            if not after:
                continue
            if self._maybe_card_or_tip_command(player, after, private):
                return True
            head = after.split()[0] if after.split() else after
            head_low = head.lower()
            if head_low in ('帮助', 'help', '?', '？', '用法', '说明书', '玩法'):
                self._send_bot_help(player)
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': f'[帮助] {player} 查看了机器人用法（已私聊）'})
                return True
            if head_low in ('好感度', '好感', '亲密度', 'affinity'):
                target = after[len(head):].strip() or player
                self._reply_affinity(player, target, private)
                return True
            if head_low in ('视频推荐', '推荐视频', '视频', 'b站', 'bilibili', '看看视频', '追番'):
                self._handle_video_request(player, private)
                return True
            if head_low in ('今日幸运值', '幸运值', '今日幸运', '幸运', 'lucky'):
                self._reply_lucky(player, private)
                return True
            if head_low in ('签到', '打卡', 'checkin', 'check-in', '每日签到'):
                self._do_checkin(player, private)
                return True
            if head_low in ('今日运势', '运势', '今日吉凶', '吉凶', 'fortune'):
                self._reply_fortune(player, private)
                return True
        return False

    # ------------------------------------------------------------------
    # 视频推荐（公屏；全服共用冷却，冷却过后再点会**换一批新的**）
    # ------------------------------------------------------------------
    def _misc(self):
        """杂项配置（老 config.json 里没有这段时给个默认的，别炸）。"""
        cfg = getattr(self.config, 'misc', None)
        if cfg is None:
            from .config import MiscConfig
            cfg = MiscConfig()
            self.config.misc = cfg
        return cfg

    def _handle_video_request(self, player: str, private: bool = False) -> None:
        cfg = self._misc()
        if not cfg.videoEnabled:
            self._reply_to(player, '【视频推荐】这个功能没开（服主可在「杂项」页打开）', private)
            return
        if (cfg.videoSource or '') == 'fav' and not (cfg.biliCookie or '').strip():
            self._reply_to(player, '【视频推荐】现在是「我的收藏夹」来源，但还没配 B 站 Cookie，'
                                   '服主在「杂项」页填一下 SESSDATA 就能用~', private)
            return
        now = time.time()
        cool = float(cfg.videoCooldownSeconds)
        last = self._video_last_at
        if last and now - last < cool:
            wait = int(cool - (now - last)) + 1
            self._reply_to(player, cfg.videoCoolText.replace('{wait}', str(wait))
                           .replace('{player}', player), private)
            return
        self._video_last_at = now
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f'[视频推荐] {player} 要推荐（{cfg.source_name()}，正在抓一批新的）'})
        threading.Thread(target=self._video_worker, args=(player, private),
                         daemon=True).start()

    def _video_worker(self, player: str, private: bool = False) -> None:
        from . import bilibili
        cfg = self._misc()
        source = cfg.videoSource or 'anime'
        # 换收藏夹就当换了个来源，别把上一个夹子的「推过」记录带过来
        seen_key = source if source != 'fav' else 'fav:%d' % int(cfg.biliFavMediaId or 0)
        count = int(cfg.videoCount or 5)
        # 最近推过的 id：换一批用（每个来源各记一份，保留最近 60 条）
        seen: Dict[str, List[str]] = getattr(self, '_video_seen', None) or {}
        self._video_seen = seen
        used = list(seen.get(seen_key) or [])
        items = []
        try:
            items, why = bilibili.recommend_ex(source, count, exclude=used,
                                               cookie=cfg.biliCookie,
                                               media_id=cfg.biliFavMediaId)
        except Exception as e:  # noqa: BLE001
            why = f'{type(e).__name__}: {e}'
            items = []
        if not items:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[视频推荐] 抓取失败（{cfg.source_name()}）：{why}'})
            self._reply_to(player, cfg.videoFailText.replace('{player}', player), private)
            return
        seen[seen_key] = (used + [str(x.get('id')) for x in items])[-60:]
        # 好感度：视频推荐成功 +N（只有真实玩家名才算；QQ 侧请求不算）
        self._grant_video_affinity(player)
        head = (cfg.videoTitle.replace('{player}', player)
                .replace('{count}', str(len(items)))
                .replace('{source}', cfg.source_name()))
        self._reply_to(player, head, private)
        for i, it in enumerate(items, 1):
            line = (cfg.videoItemText
                    .replace('{index}', str(i))
                    .replace('{title}', it.get('title') or '')
                    .replace('{owner}', it.get('owner') or '')
                    .replace('{link}', it.get('link') or ''))
            line = ' '.join(line.split())
            if len(line) > 200:
                line = line[:196] + '… ' + (it.get('link') or '')
            self._reply_to(player, line, private)
            time.sleep(0.4)
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f'[视频推荐] 已{"私聊" if private else "在公屏"}推 {len(items)} 条'
                                  f'（{cfg.source_name()}，{player} 点的）'})

    # ------------------------------------------------------------------
    # 今日幸运值（当天第一次查询时随机定下来，存进 daily.db → 重启不变）
    # ------------------------------------------------------------------
    def _lucky_value(self, player: str, date_str: Optional[str] = None) -> int:
        """取玩家今天的幸运值；库里没有就随机定一个存起来（当天不再变）。"""
        cfg = self._misc()
        mx = max(2, int(cfg.luckMax or 100))
        try:
            return int(self.daily.get_lucky(player, mx, date_str))
        except Exception:  # noqa: BLE001
            import hashlib
            day = date_str or time.strftime('%Y-%m-%d', time.localtime())
            raw = (day + '|' + str(player or '').strip().lower() + '|' + str(mx)).encode('utf-8')
            return int(hashlib.md5(raw).hexdigest(), 16) % mx + 1

    def _fortune_text(self, player: str, day: Optional[str] = None) -> str:
        """按日期+玩家生成固定运势：大吉/中吉/.../大忌 + 宜/忌。"""
        cfg = self._misc()
        if not cfg.fortuneEnabled:
            return ''
        day = day or time.strftime('%Y-%m-%d', time.localtime())
        seed = int.from_bytes(hashlib.sha256((day + '|' + str(player).lower()).encode('utf-8')).digest()[:8], 'big')
        rng = random.Random(seed)
        weights = [(k, max(0, int(v))) for k, v in (cfg.fortuneLevelWeights or {}).items()]
        weights = [(k, v) for k, v in weights if v > 0]
        total = sum(v for _, v in weights)
        level = '平'
        if total > 0:
            pick = rng.randrange(total)
            for k, v in weights:
                pick -= v
                if pick < 0:
                    level = k
                    break
        yi_pool = list(cfg.fortuneYiPool or [])
        ji_pool = list(cfg.fortuneJiPool or [])
        rng.shuffle(yi_pool)
        rng.shuffle(ji_pool)
        n = max(1, int(cfg.fortuneMaxItems or 2))
        yi = yi_pool[:n]
        ji = ji_pool[:n]
        title = (cfg.fortuneTitle or '【今日运势】{player}：{level}').format(
            player=player, level=level, date=day,
            good=cfg.fortuneGoodText, bad=cfg.fortuneBadText)
        parts = [title]
        level_text = (cfg.fortuneLevelTexts or {}).get(level, '')
        if level_text:
            parts.append(level_text)
        if yi:
            parts.append('，'.join(str(cfg.fortuneYiPrefix) + item for item in yi))
        if ji:
            parts.append('，'.join(str(cfg.fortuneJiPrefix) + item for item in ji))
        return '｜'.join(parts)

    def _reply_fortune(self, player: str, private: bool = False) -> None:
        line = self._fortune_text(player)
        if not line:
            self._reply_to(player, '【今日运势】这个功能没开（服主可在「杂项」页打开）', private)
            return
        self._reply_to(player, line, private)
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f'[今日运势] {player} 查询了今日运势'})

    def _reply_lucky(self, player: str, private: bool = False) -> None:
        cfg = self._misc()
        if not cfg.luckEnabled:
            self._reply_to(player, '【今日幸运值】这个功能没开（服主可在「杂项」页打开）', private)
            return
        mx = max(2, int(cfg.luckMax or 100))
        val = self._lucky_value(player)
        pct = val / mx
        if pct >= 0.9:
            tail = '欧皇附体，今天适合开箱/抽卡！'
        elif pct >= 0.7:
            tail = '手气不错，适合挑战一下。'
        elif pct >= 0.4:
            tail = '普普通通的一天，稳扎稳打。'
        elif pct >= 0.2:
            tail = '有点背，别乱冒险。'
        else:
            tail = '今天宜挂机、宜听歌、忌作死。'
        text = (cfg.luckText
                .replace('{player}', player)
                .replace('{value}', str(val))
                .replace('{max}', str(mx))
                .replace('{comment}', tail)
                .replace('{date}', time.strftime('%Y-%m-%d', time.localtime())))
        self._reply_to(player, text, private)

    # ------------------------------------------------------------------
    # 未发放的群签到奖励（机器人离线时签到 → 上线后弹框让管理员确认发/不发）
    # ------------------------------------------------------------------
    @staticmethod
    def _reward_summary_text(reward: Dict[str, Any]) -> str:
        snap = reward.get('snapshot') or {}
        day = str(reward.get('day') or '')
        kind = str(reward.get('kind') or '')
        if kind == 'money':
            part = f"金币 {snap.get('money', '')}".strip()
        elif kind == 'item':
            part = f"{snap.get('item') or '物品'} x{snap.get('count') or 1}"
        else:
            part = kind
        return f'{day} {part}'.strip()

    def _pending_checkin_groups(self) -> List[Dict[str, Any]]:
        """把全部 pending 奖励按游戏 ID 归并成弹框条目（含 QQ 号 + 游戏 ID）。"""
        rows = self.daily.pending_rewards()
        if not rows:
            return []
        bindings: Dict[str, tuple] = {}
        try:
            table = self._qq_bindings_table()
            for qq, rec in (table.load_all() or {}).items():
                if not isinstance(rec, dict):
                    continue
                gid = str(rec.get('game_id') or '').strip()
                if gid:
                    bindings.setdefault(gid.lower(), (str(qq), str(rec.get('nick') or '')))
        except Exception:  # noqa: BLE001
            pass
        groups: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            player = str(r.get('player') or '').strip()
            if not player:
                continue
            key = player.lower()
            grp = groups.setdefault(key, {'player': player, 'qq': '', 'nick': '',
                                          'keys': [], 'parts': []})
            snap = r.get('snapshot') or {}
            qq = str(snap.get('qq') or '').strip()
            nick = str(snap.get('qq_nick') or '').strip()
            if qq and not grp['qq']:
                grp['qq'] = qq
                grp['nick'] = nick
            grp['keys'].append({'day': r['day'], 'player': player, 'kind': r['kind']})
            grp['parts'].append(self._reward_summary_text(r))
        for key, grp in groups.items():
            if not grp['qq']:
                bound = bindings.get(key)
                if bound:
                    grp['qq'], grp['nick'] = bound
        out = sorted(groups.values(), key=lambda g: g['player'].lower())
        for grp in out:
            grp['summary'] = '；'.join(x for x in grp['parts'] if x)
            grp.pop('parts', None)
        return out

    def pending_checkin_groups(self) -> List[Dict[str, Any]]:
        """供界面在操作后刷新提示条用的公开接口。"""
        return self._pending_checkin_groups()

    def _maybe_prompt_pending_checkin(self) -> None:
        """机器人进入服务器后，把未发放的签到成员列表推给 GUI 弹框。"""
        groups = self._pending_checkin_groups()
        if not groups:
            return
        self._post_ui({'kind': 'pendingCheckin', 'items': groups})
        self._post_ui({'kind': 'log', 'level': 'warn',
                       'message': f'[签到补发] 发现 {len(groups)} 位成员有未发放的签到奖励，'
                                  f'等待管理员确认。'})

    def resolve_pending_checkin(self, issue: bool,
                                items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """GUI 弹框点「确定」(issue=True 发放) / 「取消」(issue=False 标记已发放)。"""
        keys: List[tuple] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            for key in it.get('keys') or []:
                if not isinstance(key, dict):
                    continue
                day = str(key.get('day') or '').strip()
                player = str(key.get('player') or '').strip()
                kind = str(key.get('kind') or '').strip()
                if day and player and kind:
                    keys.append((day, player, kind))
        if not keys:
            return {'ok': False, 'message': '没有可处理的未发放签到奖励。'}
        if not issue:
            marked = 0
            try:
                for day, player, kind in keys:
                    if self.daily.mark_reward_issued(day, player, kind):
                        marked += 1
            except Exception as exc:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'error',
                               'message': f'[签到补发] 标记已发放失败：{exc}'})
                return {'ok': False, 'message': f'标记失败：{exc}'}
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[签到补发] 已取消发放并标记已发放 {marked} 项。'})
            return {'ok': True, 'issued': False, 'marked': marked,
                    'message': f'已标记 {marked} 项为已发放（不发放）。'}
        if not self._bot_in_game():
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[签到补发] 机器人未进入服务器（离线/重连中），暂不发放，'
                                      '奖励保持「未发放」，进入服务器后再点「确定」。'})
            return {'ok': False,
                    'message': '机器人当前不在服务器（离线/重连中），奖励保持「未发放」；'
                               '进入服务器后再点「确定」发送。'}
        try:
            pending = {(str(r['day']), str(r['player']), str(r['kind'])): r
                       for r in self.daily.pending_rewards()}
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[签到补发] 读取未发放奖励失败：{exc}'})
            return {'ok': False, 'message': f'读取失败：{exc}'}
        selected = [pending[k] for k in keys if k in pending]
        if not selected:
            return {'ok': False, 'message': '这些奖励已不在未发放状态。'}
        try:
            stats = self._dispatch_checkin_rewards(selected)
        except Exception as exc:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[签到补发] 发放失败：{exc}'})
            return {'ok': False, 'message': f'发放失败：{exc}'}
        msg = (f"已发放 {stats.get('submitted', 0)} 项；仍待发放 {stats.get('pending', 0)} 项；"
               f"结果未确认 {stats.get('unknown', 0)} 项。")
        level = 'info' if not stats.get('unknown') and not stats.get('pending') else 'warn'
        self._post_ui({'kind': 'log', 'level': level,
                       'message': f'[签到补发] 管理员确认发放：{msg}'})
        return {'ok': True, 'issued': True, **stats, 'message': msg}

    def _dispatch_checkin_rewards(self, rewards: List[Dict[str, Any]]) -> Dict[str, Any]:
        """逐项 claim → 发送 → 记录结果；异常向上抛给调用方。"""
        attempted = 0
        submitted = pending = unknown = 0
        if not self._bot_in_game():
            waiting = sum(1 for r in rewards if r.get('state') == 'pending')
            return {'attempted': 0, 'submitted': 0, 'pending': waiting, 'unknown': 0}
        for reward in rewards:
            if reward.get('state') != 'pending' or not self.daily.claim_reward(reward):
                continue
            attempted += 1
            command = reward['snapshot']['command']
            try:
                self._remember_sent(command)
                result = self._engine.say_result(command)
                if result.status not in ('submitted', 'not_sent', 'unknown'):
                    result = SendResult('unknown', 'invalid_send_result')
            except Exception as exc:  # noqa: BLE001
                result = SendResult('unknown', type(exc).__name__)
            self.daily.finish_reward(reward, result.status, result.error)
            self._post_ui({'kind': 'log', 'level': 'info' if result.status == 'submitted' else 'warn',
                           'message': f"[簽到獎勵] {reward.get('player', '')} {reward.get('day', '')} "
                                      f"{reward.get('kind', '')}：{result.status} {result.error}"})
            if result.status == 'submitted':
                submitted += 1
            elif result.status == 'not_sent':
                pending += 1
            else:
                unknown += 1
                break
        return {'attempted': attempted, 'submitted': submitted,
                'pending': pending, 'unknown': unknown}

    # ------------------------------------------------------------------
    # 每日签到（[提示词]签到）：奖励金钱 / 物品，用配好的两条命令发出去
    # ------------------------------------------------------------------
    def _do_checkin(self, player: str, private: bool = False, reply=None,
                    defer: bool = False, qq_id: str = '',
                    qq_nick: str = '') -> Dict[str, Any]:
        cfg = self._misc()

        def say(t: str) -> None:
            if reply is not None:
                reply(t)
            else:
                self._reply_to(player, t, private)

        if not cfg.checkinEnabled:
            say(cfg.checkinOffText.replace('{player}', player))
            return {'ok': False, 'reason': 'disabled'}
        meta = {}
        card_before = self._qq_cards_get(player)
        double_before = int(card_before.get('double') or 0)
        time_boost_pct = 0
        if getattr(cfg, 'checkinTimeBonusEnabled', False):
            try:
                time_boost_pct = checkin_time_bonus_percent(
                    getattr(cfg, 'checkinTimeSlots', ''), time.time())
            except Exception:  # noqa: BLE001
                time_boost_pct = 0

        def reward_plan(streak: int, total: int):
            lo, hi = int(cfg.checkinMoneyMin or 0), int(cfg.checkinMoneyMax or 0)
            money = random.randint(min(lo, hi), max(lo, hi))
            money += int(cfg.checkinStreakBonus or 0) * max(0, streak - 1)
            item, count = (cfg.checkinItem or '').strip(), int(cfg.checkinItemCount or 0)
            if not item or count <= 0:
                item, count = '', 0
            # 好感度档位加成：最低档 0%，最高档 = checkinAffinityBoostPercent%
            tier, tiers, boost_pct, affinity_score = 1, 1, 0, 0
            aff_cfg = getattr(self.config, 'affinity', None)
            aff_store = getattr(self, 'affinity', None)
            boost_cfg = int(getattr(cfg, 'checkinAffinityBoostPercent', 0) or 0)
            if (aff_cfg is not None and getattr(aff_cfg, 'enabled', False)
                    and aff_store is not None and boost_cfg > 0):
                try:
                    affinity_score = int(aff_store.score(player) or 0)
                    tier, tiers, boost_pct = tier_boost_percent(
                        affinity_score, getattr(aff_cfg, 'maxScore', 0),
                        getattr(aff_cfg, 'tierCount', 0), boost_cfg)
                except Exception:  # noqa: BLE001
                    tier, tiers, boost_pct, affinity_score = 1, 1, 0, 0
            if boost_pct > 0:
                money = int(round(money * (100 + boost_pct) / 100.0))
                if count > 0:
                    count = max(1, int(round(count * (100 + boost_pct) / 100.0)))
            # 每日 24H 签到时段加成（与好感度加成叠乘，只影响金币/物品数量）
            if time_boost_pct > 0:
                money = int(round(money * (100 + time_boost_pct) / 100.0))
                if count > 0:
                    count = max(1, int(round(count * (100 + time_boost_pct) / 100.0)))
            # 签到翻倍卡：只翻金币奖励（不翻物品），每次签到消耗 1 次
            double_used = bool(double_before > 0 and money > 0)
            if double_used:
                money *= 2
            meta.update(money=money, item=item, count=count, streak=streak, total=total,
                        affinity=affinity_score, tier=tier, tiers=tiers,
                        affinityBoost=boost_pct, timeBoost=time_boost_pct,
                        doubleCard=double_used)
            if qq_id:
                meta['qq'] = str(qq_id)
            if qq_nick:
                meta['qq_nick'] = str(qq_nick)
            plans = []
            for kind, enabled, template in (
                    ('money', money > 0, cfg.checkinMoneyCmd),
                    ('item', bool(item), cfg.checkinItemCmd)):
                if enabled:
                    plans.append(dict(meta, kind=kind, command=self._reward_command(
                        template, player, money, item, count)))
            return plans

        info = self.daily.sign(player, reward_factory=reward_plan)
        if info.get('reason') in ('storage_error', 'invalid_player'):
            say(f'【簽到】{player} 本次簽到未能儲存，未發送獎勵，請稍後重試。')
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[簽到] {player} 簽到儲存失敗，已阻止發獎。'})
            return info
        if info.get('reason') == 'invalid_reward':
            say(f'【簽到】{player} 獎勵命令設定無效，本次未簽到、未發獎，請管理者修正後重試。')
            return info
        points_awarded = False

        def award_points() -> None:
            nonlocal points_awarded
            if points_awarded or not info.get('ok'):
                return
            points_awarded = True
            # 签到活跃积分：群内、游戏内签到都发（仅本次新签到成功时），按好感度档位加成放大
            lo, hi = int(cfg.qqCheckinPointsMin or 0), int(cfg.qqCheckinPointsMax or 0)
            pts = random.randint(min(lo, hi), max(lo, hi))
            boost_pct = int(meta.get('affinityBoost') or 0)
            if pts > 0 and boost_pct > 0:
                pts = int(round(pts * (100 + boost_pct) / 100.0))
            info['points'] = 0
            info['points_balance'] = self._qq_points_get(player)
            if pts > 0:
                new_total = self._qq_points_add(player, pts)
                if new_total is None:
                    info['points_error'] = True
                    say(f'【签到积分】{player} 本次签到积分 +{pts} 记录失败，请联系管理员。')
                else:
                    info['points'] = pts
                    info['points_balance'] = new_total
                    say(self._qq_fmt(
                        cfg.qqCheckinPointsText,
                        **self._qq_bind_vars(cfg, player=player, points=pts,
                                             balance=new_total,
                                             streak=info.get('streak', 0),
                                             total=info.get('total', 0))))
                    self._post_ui({'kind': 'log', 'level': 'info',
                                   'message': f'[签到积分] {player} +{pts} 积分'
                                              f'（好感度档位加成 {boost_pct}%），当前 {new_total}'})

        attempted = False
        try:
            to_send = [r for r in self.daily.rewards(player, info['day'])
                       if r['state'] == 'pending']
            if not defer:
                stats = self._dispatch_checkin_rewards(to_send)
                attempted = bool(stats.get('attempted'))
            rewards = self.daily.rewards(player, info['day'])
        except Exception:  # noqa: BLE001
            say(f'【簽到】{player} 獎勵紀錄讀寫失敗，已停止發送；請管理者核對，勿盲目補發。')
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'[簽到] {player} 獎勵紀錄讀寫失敗，已停止本輪發送。'})
            return info
        pending = sum(r['state'] == 'pending' for r in rewards)
        unknown = sum(r['state'] in ('sending', 'unknown') for r in rewards)
        submitted = sum(r['state'] == 'submitted' for r in rewards)
        status = '獎勵命令已提交，實際到帳尚未確認。' if rewards else '本次未設定獎勵。'
        if pending or unknown:
            award_points()
            say(f'【簽到】{player} 簽到已記錄；待補送 {pending} 項、已提交 {submitted} 項、'
                           f'結果未確認 {unknown} 項。再次簽到只補送確定未送出的項目；未知結果請管理者核對。')
            return info
        if not info.get('ok'):
            if attempted:
                say(f'【簽到】{player} 補領處理完成；{status}')
                return info
            text = (cfg.checkinRepeatText
                    .replace('{player}', player)
                    .replace('{streak}', str(info.get('streak') or 0))
                    .replace('{total}', str(info.get('total') or 0)))
            say(text + (' ' + status if rewards else ''))
            return info
        money, item, count = meta['money'], meta['item'], meta['count']
        if meta.get('doubleCard') and info.get('ok'):
            if self._qq_cards_add(player, double=-1) is None:
                self._post_ui({'kind': 'log', 'level': 'error',
                               'message': f'[签到翻倍卡] {player} 消耗次数失败（库存未扣，请管理员核对）'})
        items_txt = f'{item} x{count}' if item else ''
        text = (cfg.checkinText
                .replace('{player}', player)
                .replace('{money}', str(money))
                .replace('{value}', str(money))
                .replace('{item}', item)
                .replace('{count}', str(count))
                .replace('{items}', f' + {items_txt}' if items_txt else '')
                .replace('{streak}', str(info['streak']))
                .replace('{total}', str(info['total']))
                .replace('{affinity}', str(meta.get('affinity', 0)))
                .replace('{tier}', str(meta.get('tier', 1)))
                .replace('{tiers}', str(meta.get('tiers', 1)))
                .replace('{affinity_boost}', str(meta.get('affinityBoost', 0))))
        text = text.replace('{time_boost}', str(meta.get('timeBoost', 0)))
        text = text.replace('{double_card}', '1' if meta.get('doubleCard') else '0')
        text = text.replace('{reward_status}', status) if '{reward_status}' in text else text + ' ' + status
        notes = []
        if meta.get('timeBoost'):
            notes.append(f'时段加成 +{meta["timeBoost"]}%')
        if meta.get('doubleCard'):
            left = max(0, double_before - 1) if info.get('ok') else double_before
            notes.append(f'翻倍卡生效（金币×2，剩余 {left} 次）')
        if notes:
            text += '（' + '，'.join(notes) + '）'
        say(text)
        award_points()
        if cfg.fortuneEnabled:
            fortune = self._fortune_text(player)
            if fortune:
                say(fortune)
        return info

    @staticmethod
    def _reward_command(template: str, player: str, value: int,
                        item: str, count: int) -> str:
        """凍結前驗證命令；不截斷命令後假裝成功。"""
        cmd = (str(template or '')
               .replace('{player}', str(player))
               .replace('{value}', str(value))
               .replace('{money}', str(value))
               .replace('{item}', item or '')
               .replace('{count}', str(count)))
        if '\n' in cmd or '\r' in cmd or re.search(r'\{[A-Za-z_][A-Za-z_0-9]*\}', cmd):
            raise ValueError('Invalid reward command')
        cmd = ' '.join(cmd.split())
        if not cmd or cmd == '/':
            raise ValueError('Empty reward command')
        if not cmd.startswith('/'):
            cmd = '/' + cmd
        if len(cmd.encode('utf-16-le')) // 2 > 250:
            raise ValueError('Reward command too long')
        return cmd

    # ------------------------------------------------------------------
    # 群发私聊：把一句话 /msg 给所有在线玩家（GUI「杂项」页的输入框 + 按钮）
    # ------------------------------------------------------------------
    def refresh_player_list(self, wait: float = 3.0) -> List[str]:
        """请引擎报一份在线名单；等引擎针对本次请求返回（带 reqId），超时才用缓存。"""
        try:
            eng = self._engine
            if eng is not None and eng.running:
                self._players_req_seq += 1
                req_id = self._players_req_seq
                self._players_req_at = time.time()
                self._players_req_id = 0
                eng.send({'type': 'listPlayers', 'reqId': req_id})
                deadline = time.time() + max(0.0, float(wait))
                while time.time() < deadline:
                    if self._players_req_id == req_id:
                        break
                    time.sleep(0.05)
        except Exception:  # noqa: BLE001
            pass
        return list(self._player_list)

    def player_list_fresh(self) -> bool:
        """最近一次 refresh_player_list 是否真的拿到了本次请求的实时名单。"""
        return (self._players_req_id > 0
                and self._players_req_id == self._players_req_seq
                and self._players_got_at >= self._players_req_at)

    def mass_message(self, text: str, gap: Optional[float] = None,
                     background: bool = True):
        """群发命令：对在线玩家执行命令模板（支持 {player} 占位符）。

        命令必须以 ``/`` 开头；没有 ``/`` 会自动补。模板里含 ``{player}`` 时
        对每个在线玩家执行一次；不含时只执行一次。
        """
        text = (text or '').strip()
        if not text:
            return 0
        if self._mass_running:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[群发] 上一次还没执行完，稍等一下。'})
            return 0
        if background:
            threading.Thread(target=self._mass_worker, args=(text, gap), daemon=True).start()
            return -1
        return self._mass_worker(text, gap)

    def _mass_worker(self, text: str, gap: Optional[float] = None) -> int:
        cfg = self._misc()
        g = cfg.massGapSeconds if gap is None else gap
        try:
            g = max(0.0, min(10.0, float(g)))
        except (TypeError, ValueError):
            g = 0.5
        template = text.strip()
        if not template.startswith('/'):
            template = '/' + template
        self._mass_running = True
        try:
            if '{player}' not in template:
                self._remember_sent(template)
                try:
                    ok = bool(self._engine.say(template))
                except Exception:  # noqa: BLE001
                    ok = False
                self._post_ui({'kind': 'log', 'level': 'info' if ok else 'warn',
                               'message': f'[群发命令] 执行一次：{template} → {"成功" if ok else "失败"}'})
                return 1 if ok else 0
            players = self.refresh_player_list()
            me = (self._bot_username or '').strip().lower()
            names: List[str] = []
            for p in players:
                n = self._msg_name(p)
                if not n:
                    continue
                if cfg.massSkipSelf and me and n.lower() == me:
                    continue
                if n not in names:
                    names.append(n)
            if not names:
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '[群发命令] 没拿到在线玩家名单（机器人没连上？）'})
                return 0
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[群发命令] 对 {len(names)} 个玩家执行，间隔 {g:g} 秒：{template}'})
            ok = 0
            for i, name in enumerate(names, 1):
                cmd = template.replace('{player}', name)
                self._remember_sent(cmd)
                try:
                    if self._engine.say(cmd):
                        ok += 1
                except Exception:  # noqa: BLE001
                    pass
                if i < len(names) and g > 0:
                    time.sleep(g)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[群发命令] 完成：{ok}/{len(names)} 个玩家'})
            return ok
        finally:
            self._mass_running = False

    def _send_bot_help(self, player: str) -> None:
        """私聊玩家：机器人用法链接（v0.4.4 起改发可配置链接，不再刷一长串菜单）。"""
        name = self._msg_name(player)
        if not name:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[帮助] 「{player}」不像游戏 ID，帮助没发出去'})
            return
        cfg = self._misc()
        link = str(getattr(cfg, 'helpLink', '') or '').strip() or HELP_PAGE_URL
        template = (str(getattr(cfg, 'helpLinkText', '') or '').strip()
                    or '【帮助】完整用法见：{link}')
        text = template.replace('{link}', link).replace('{player}', name)
        lines = [ln for ln in text.splitlines() if ln.strip()] or [link]
        for line in lines:
            try:
                if not self._engine.say(f'/msg {name} {line}'):
                    break
            except Exception:  # noqa: BLE001
                break
            time.sleep(0.35)

    def _reply_affinity(self, asker: str, target: str, private: bool = False) -> None:
        """回复好感度（带等级）；私聊触发就用 /msg 回。"""
        cfg = getattr(self.config, 'affinity', None)
        if cfg is not None and not cfg.enabled:
            self._reply_to(asker, '【好感度】这个功能没开（服主可在 config.json 的 affinity 段打开）',
                           private)
            return
        try:
            info = self.affinity.info(target)
            tail = '已经是最高档啦' if info['next'] is None else f"距离下一档还差 {info['toNext']} 点"
            bonus = ''
            misc = getattr(self.config, 'misc', None)
            boost_cfg = int(getattr(misc, 'checkinAffinityBoostPercent', 0) or 0) if misc else 0
            if cfg is not None and cfg.enabled and boost_cfg > 0:
                tier, tiers, pct = tier_boost_percent(
                    info['score'], getattr(cfg, 'maxScore', 0),
                    getattr(cfg, 'tierCount', 0), boost_cfg)
                if tiers > 1:
                    bonus = f'；签到档位 {tier}/{tiers}' + (f'（金币/物品 +{pct}%）' if pct > 0 else '')
            self._reply_to(asker, f"【好感度】{info['name']}：{info['score']} 分"
                                  f"（{info['level']}，{info['blurb']}）— {tail}{bonus}", private)
        except Exception:  # noqa: BLE001
            self._reply_to(asker, '【好感度】查询失败，请稍后再试', private)
            return
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f"[好感度] {asker} 查询了 {info['name']}："
                                  f"{info['score']}（{info['level']}）"})

    def _grant_video_affinity(self, player: str) -> None:
        """视频推荐成功 → 给点视频的玩家加好感度（默认 +2，60 秒冷却）。"""
        try:
            cfg = getattr(self.config, 'affinity', None)
            store = getattr(self, 'affinity', None)
            if cfg is None or store is None or not cfg.enabled:
                return
            gain = int(getattr(cfg, 'videoGain', 0) or 0)
            name = self._msg_name(player)
            if gain <= 0 or not name:
                return
            before = store.score(str(name))
            after = store.add(str(name), gain, 'video',
                              cooldown=int(getattr(cfg, 'videoCooldownSeconds', 60) or 0),
                              daily_bonus=cfg.dailyGain,
                              max_score=getattr(cfg, 'maxScore', 0))
            if after is not None and after != before:
                self._post_ui({'kind': 'log', 'level': 'info',
                               'message': f'[好感度] {name} 视频推荐 +{after - before} → {after}'})
            elif store.last_error:
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': f'[好感度] {name} 保存失败：{store.last_error}'})
        except Exception:  # noqa: BLE001
            pass

    def _on_ai_replied(self, player: Optional[str]) -> None:
        """AI 回了话 → 给这个玩家加好感度（随机 1~3，有冷却，防刷屏刷分）。"""
        cfg = getattr(self.config, 'affinity', None)
        if cfg is None or not cfg.enabled or not player:
            return
        lo = int(getattr(cfg, 'chatGainMin', 0) or 0)
        hi = int(getattr(cfg, 'chatGainMax', lo) or 0)
        if hi < lo:
            lo, hi = hi, lo
        gain = random.randint(lo, hi) if hi > lo else lo
        if gain <= 0:
            return
        before = self.affinity.score(player)
        after = self.affinity.add(str(player), gain, 'chat',
                                  cooldown=cfg.chatCooldownSeconds,
                                  daily_bonus=cfg.dailyGain,
                                  max_score=getattr(cfg, 'maxScore', 0))
        if after is not None and after != before:
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[好感度] {player} +{after - before} → {after}'})
        elif self.affinity.last_error:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[好感度] {player} 保存失败：{self.affinity.last_error}'})

    def _send_song_help(self, who: str) -> None:
        """私聊（``/msg``）玩家：点歌触发词的全部用法。跑在后台线程里，一条一条慢慢发。"""
        name = str(who or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9_]{1,16}', name):
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[点歌] 「{who}」不像游戏 ID，帮助私聊没发出去'})
            return
        trigger = (self.config.song.trigger or '[点歌]').strip() or '[点歌]'
        aliases = self._trigger_aliases(trigger)
        t = aliases[0] if aliases else trigger
        stop_word = (self.config.song.stopWord or '停止').strip() or '停止'
        lines = [
            f'点歌用法：聊天里发 {t} 后面跟下面这些词（半角中括号写法也一样）',
            f'{t}歌名 → 点歌，例：{t}起风了（装了 Mod 的人全都能听到）',
            f'{t}歌名 1.5 → 指定倍速（0.5 / 0.75 / 1.0 / 1.5 / 2.0，只影响你自己）',
            f'{t}一起听 → 看服务器上谁在听歌；{t}一起听 玩家 → 跟 TA 一起听（按对方进度跟上）',
            f'{t}{stop_word} → 停止播放并清空播放队列',
            f'{t}台 → 打开点歌台界面（Mod 里按 K 也能开；界面里能拖进度条、调倍速、看歌词）',
            f'{t}歌词 [动作条/标题/聊天/关] → 切换游戏内歌词显示方式',
            f'{t}help → 看这条帮助；{t}登录/{t}登出 → 提示去哪登录网易云；'
            f'也可以直接发网易云链接或数字 id，例：{t}1901371647',
            '没装 Mod 听不到：在聊天里发一次点歌，机器人会回你 Mod 下载链接',
        ]
        ok = 0
        for line in lines:
            try:
                if not self._engine.say(f'/msg {name} {line}'):
                    break
            except Exception:  # noqa: BLE001
                break
            ok += 1
            time.sleep(0.4)      # 别刷太快被服务器当刷屏
        self._post_ui({'kind': 'log', 'level': 'song' if ok else 'warn',
                       'message': (f'[点歌] 已私聊 {name} 点歌用法（{ok}/{len(lines)} 条）'
                                   if ok else f'[点歌] 私聊 {name} 失败（机器人没连上？）')})

    @staticmethod
    def _encode_url(url: str) -> str:
        """把直链编码成「公屏链接过滤完全认不出来」的形式（消息里连 http 都不出现）。

        ① 去掉查询串（`?vuutv=…`，实测去掉照样能播，也短一截、不容易超 256 字符上限）；
        ② 去掉协议头，用 {@code ¤}=http、{@code ¥}=https 代替；
        ③ 把 `.` `/` `:` 换成 URL 里绝不会出现的安全字符。
        客户端 Mod 还原（见 SongModClient.extractObfuscatedUrl）。
        """
        u = str(url or '').strip().split('?', 1)[0]
        mark = URL_MARK_HTTP
        if u.startswith('https://'):
            mark, u = URL_MARK_HTTPS, u[len('https://'):]
        elif u.startswith('http://'):
            mark, u = URL_MARK_HTTP, u[len('http://'):]
        return mark + u.replace('.', '·').replace('/', '¦').replace(':', '∶')

    # ------------------------------------------------------------------
    # 「一起听」+「倍速」语法
    # ------------------------------------------------------------------

    #: 客户端 Mod 支持的倍速档位（写在歌名后面：[点歌]起风了 1.5）
    _SONG_SPEEDS = ('0.5', '0.75', '1.0', '1.5', '2.0')

    @classmethod
    def strip_speed_token(cls, text: str):
        """剥掉末尾的倍速 token：'起风了 1.5' → ('起风了', '1.5')。

        只有「前面还有别的内容」且 token 正好是 0.5/0.75/1.0/1.5/2.0（可带 x/倍）时才剥，
        免得把纯数字歌名吃掉。返回 (内容, 倍速或空串)。
        """
        s = (text or '').strip()
        if not s:
            return '', ''
        parts = s.rsplit(None, 1)
        if len(parts) != 2 or not parts[0].strip():
            return s, ''
        token = parts[1].lstrip('xX×').rstrip('xX×倍').strip()
        if token not in cls._SONG_SPEEDS:
            return s, ''
        return parts[0].strip(), token

    def _remember_listener(self, entry, now: float, duration_ms: int) -> None:
        """记下「某个玩家现在在听哪首歌」，供别人一起听。"""
        who = str(entry.get('who') or '').strip()
        name = self._msg_name(who)
        if not name:
            return
        self._song_listeners[name.casefold()] = {
            'who': name,
            'title': str(entry.get('title') or ''),
            'artist': str(entry.get('artist') or ''),
            'url': str(entry.get('url') or ''),
            'id': str(entry.get('id') or ''),
            'duration': int(duration_ms or 0),
            'posted_at': float(now),
        }
        self._prune_listeners(now)

    @staticmethod
    def _listener_elapsed(item, now: float) -> float:
        return max(0.0, now - float((item or {}).get('posted_at') or now))

    @classmethod
    def _listener_active(cls, item, now=None) -> bool:
        """这个人现在是不是**真的还在播**（按歌曲时长判断，没时长就按 5 分钟封顶）。"""
        if not item:
            return False
        now = time.time() if now is None else now
        duration = int(item.get('duration') or 0) / 1000.0
        if duration <= 0:
            duration = 300.0
        elapsed = cls._listener_elapsed(item, now)
        return 0.0 <= elapsed < max(10.0, duration - 2.0)

    def _prune_listeners(self, now=None) -> None:
        """清掉已经放完/太旧的记录。"""
        now = time.time() if now is None else now
        for key in list(self._song_listeners):
            item = self._song_listeners.get(key) or {}
            duration = int(item.get('duration') or 0) / 1000.0
            limit = max(600.0, duration + 60.0)
            if now - float(item.get('posted_at') or 0.0) > limit:
                self._song_listeners.pop(key, None)

    def _listener_for(self, player: str):
        self._prune_listeners()
        name = (player or '').strip().casefold()
        if not name:
            return None
        return self._song_listeners.get(name)

    def _send_listen_list(self, who: str) -> None:
        """把「谁在听什么」私聊给请求者（格式与客户端 Mod 约定）。"""
        self._prune_listeners()
        now = time.time()
        rows = []
        for item in self._song_listeners.values():
            if not self._listener_active(item, now):
                continue
            elapsed = int(self._listener_elapsed(item, now))
            label = str(item.get('title') or '')
            if item.get('artist'):
                label = label + '-' + str(item.get('artist'))
            # 分隔符规定：条目用 ';'，字段用 '~'（Mod 侧 SongProtocol.parseListenList 解析）
            safe_label = label.replace(';', ' ').replace('~', ' ').replace('|', ' ')[:16]
            rows.append(str(item.get('who')) + '~' + safe_label + '~' + str(elapsed))
            if len(rows) >= 6:
                break
        body = '[点歌]一起听名单|' + ';'.join(rows)
        name = self._msg_name(who)
        if not name:
            self.send_chat(body)
            return
        cmd = '/msg ' + name + ' '
        budget = max(40, 250 - _mc_len(cmd))
        line = _mc_clip(body, budget)
        self._remember_sent(cmd + line)
        try:
            if not self._engine.say(cmd + line):
                raise RuntimeError('engine offline')
            self._post_ui({'kind': 'log', 'level': 'song',
                           'message': '[点歌] 已私聊 ' + name + ' 一起听名单（' + str(len(rows)) + ' 人）'})
        except Exception:  # noqa: BLE001
            self.send_chat(line)

    def _listen_join_info(self, target: str):
        """target 正在播的歌的「一起听」信息（不在播返回 None）。"""
        item = self._listener_for(target)
        if not item or not item.get('url'):
            return None
        now = time.time()
        elapsed = max(0.0, now - float(item.get('posted_at') or now))
        duration = int(item.get('duration') or 0)
        if duration > 0:
            elapsed = min(elapsed, max(0.0, duration / 1000.0 - 5.0))
        title = str(item.get('title') or '')
        artist = str(item.get('artist') or '')
        label = (title + ' - ' + artist) if artist else title
        return {
            'target': str(target),
            'title': title,
            'artist': artist,
            'label': label,
            'url': str(item.get('url')),
            'song_id': str(item.get('id') or ''),
            'at': int(elapsed),
            'duration': duration or 180000,
        }

    def _join_listen(self, who: str, target: str) -> bool:
        """把 target 正在听的歌按估算进度私聊给 who（客户端从那里开始播）。"""
        info = self._listen_join_info(target)
        if not info:
            self._send_song_line(who, '[点歌]一起听：' + str(target)
                                 + ' 现在没在放歌（或已经放完了），等 TA 点一首再来吧')
            return False
        label = info['label']
        title = info['title']
        enc = self._encode_url(info['url'])
        sid = info['song_id']
        idtag = (' id:' + sid) if sid else ''
        at = info['at']
        trigger = (self.config.song.trigger or '[点歌]').strip() or '[点歌]'
        name = self._msg_name(who)
        target_cmd = ('/msg ' + name + ' ') if name else ''
        limit = max(90, 250 - _mc_len(target_cmd))
        line = trigger + label + ' | ' + enc + idtag + ' at:' + str(at)
        if _mc_len(line) > limit:
            line = trigger + title + ' | ' + enc + ' at:' + str(at)
        if _mc_len(line) > limit:
            line = trigger + title + ' | ' + enc
        sent_private = self._send_song_line(who, line, is_play_data=True)
        # 记成「who 也在听这首歌」：别人再对 who 点一起听时，进度按同一首歌估算
        self._remember_listener({'who': who, 'title': title,
                                 'artist': info['artist'], 'url': info['url'],
                                 'id': sid},
                                time.time() - at, info['duration'])
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': '[点歌] ' + str(who) + ' 一起听 ' + str(target) + ' 的《'
                                  + title + '》（从 ' + str(at) + 's 处加入'
                                  + ('，公屏' if not sent_private else '') + '）'})
        return True

    @staticmethod
    def _parse_listen_command(after: str):
        """解析「一起听」指令：返回 (player, speed)；player 为空表示只要名单；不是该指令返回 None。"""
        text = (after or '').strip()
        if not text.startswith('一起听'):
            return None
        rest = text[len('一起听'):].strip()
        core, speed = Controller.strip_speed_token(rest)
        if not core:
            return '', speed
        player = core.split()[0].strip()
        if not player or len(player) > 16:
            return '', speed
        if not all(ch.isalnum() or ch == '_' for ch in player):
            return '', speed
        return player, speed

    # ------------------------------------------------------------------
    # 问答（聊天抢答）：<触发词>出题 / <触发词>答题记录 / <触发词>答案
    # ------------------------------------------------------------------
    def _quiz_private(self, player: str, text: str) -> None:
        name = self._msg_name(player)
        if not name:
            return
        line = _mc_clip(str(text or ''), 200)
        if not line:
            return
        cmd = '/msg ' + name + ' ' + line
        try:
            self._remember_sent(cmd)
            self._engine.say(cmd)
        except Exception:  # noqa: BLE001
            pass

    def _quiz_reward_commands(self, player: str, commands) -> None:
        for raw_cmd in list(commands or []):
            text = str(raw_cmd or '').replace('{player}', player).strip()
            if not text:
                continue
            if not text.startswith('/'):
                text = '/' + text
            if _mc_len(text) > 250:
                text = _mc_clip(text, 250)
            try:
                self._engine.say(text)
                self._post_ui({'kind': 'log', 'level': 'quiz',
                               'message': '[问答] 奖励命令：' + text})
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.3)

    def _quiz_trigger_patterns(self):
        try:
            from .ai_player import _compile_trigger, _split_top_level_commas
            regex = str(getattr(self.ai_config, 'triggerRegex', '') or '')
            return [_compile_trigger(part) for part in _split_top_level_commas(regex)]
        except Exception:  # noqa: BLE001
            return []

    # ------------------------------------------------------------------
    # 聊天记录网页（/chat）
    # ------------------------------------------------------------------
    @staticmethod
    def _chat_text_with_colors(formatted: str, player: str, fallback: str) -> str:
        """从 toMotd() 的整行里取出正文，保留 § 颜色代码。"""
        raw = str(formatted or '').strip()
        fallback = str(fallback or '').strip()
        if not raw:
            return fallback
        name = str(player or '').strip()
        if name:
            idx = raw.find(name)
            if idx >= 0:
                tail = raw[idx + len(name):]
                tail = re.sub(r'^[\s\]>»:：]+', '', tail).strip()
                if tail:
                    return tail
        return raw or fallback

    def _handle_advancement(self, ev: Dict[str, Any]) -> None:
        """机器人兜底：只认聊天组件 translate 为 chat.type.advancement.* 的系统广播。

        玩家在公屏手打「xxx 达成了进度」的组件是 chat.type.text 字面量，不会走到这里，
        因此伪造文本不会触发奖励；若服主装了 AIHelperPaper，则由插件真实事件权威发放。
        """
        cfg = self._misc()
        if not getattr(cfg, 'achievementEnabled', True):
            return
        kind = str(ev.get('kind') or 'task').strip().lower()
        if kind not in ('task', 'goal', 'challenge'):
            return
        player = str(ev.get('player') or '').strip()
        title = str(ev.get('title') or '').strip()
        if not QQ_GAME_ID_RE.fullmatch(player) or not title:
            return
        if self._is_self_name(player):
            return
        key = (player.lower(), kind, title[:120])
        seen = getattr(self, '_adv_seen', None)
        if seen is None:
            seen = {}
            self._adv_seen = seen
        now = time.time()
        if key in seen and now - seen[key] < 3600:
            return
        seen[key] = now
        if len(seen) > 1000:
            for k in sorted(seen, key=lambda x: seen[x])[:200]:
                seen.pop(k, None)
        money = int({
            'task': getattr(cfg, 'achievementTaskReward', 500),
            'goal': getattr(cfg, 'achievementGoalReward', 1000),
            'challenge': getattr(cfg, 'achievementChallengeReward', 1500),
        }.get(kind, 0) or 0)
        template = str(getattr(cfg, 'achievementText', '') or '').strip()
        text = self._qq_fmt(template, **{
            'player': player, 'achievement': title, 'money': money, 'kind': kind})
        if money > 0:
            try:
                cmd = self._reward_command(getattr(cfg, 'achievementMoneyCmd',
                                                   'eco give {player} {value}'),
                                           player, money, '', 0)
            except Exception as exc:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'error',
                               'message': f'[成就奖励] 命令配置无效（{exc}），{player} 未发奖'})
                return
            try:
                self._remember_sent(cmd)
                result = self._engine.say_result(cmd)
                status = getattr(result, 'status', 'unknown')
                err = getattr(result, 'error', '')
            except Exception as exc:  # noqa: BLE001
                status, err = 'unknown', type(exc).__name__
            self._post_ui({'kind': 'log',
                           'level': 'info' if status == 'submitted' else 'warn',
                           'message': f'[成就奖励] {player} 达成「{title}」（{kind}）：'
                                      f'{money} 金币 {status} {err}'})
        if text:
            self._reply_to(player, text, False)
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[成就奖励] {player} → {title}（{kind}，{money} 金币）'})

    def _record_chat(self, kind: str, player: str, text: str, tag: str = '',
                     force: bool = False) -> None:
        try:
            cfg = self.config.chatlog
            if not getattr(cfg, 'enabled', True):
                return
            if kind == 'player' and self._is_self_name(player):
                return
            raw_text = str(text or '').strip()
            if not raw_text:
                return
            # 关键词匹配时先去掉颜色代码，避免 &a[Bot] / &#a39c8f 被当成正文
            plain = _strip_mc_codes(raw_text).strip()
            if not plain:
                return
            if kind == 'server':
                keywords = [str(x).strip() for x in (getattr(cfg, 'serverKeywords', []) or []) if str(x).strip()]
                keyword_only = bool(getattr(cfg, 'serverKeywordOnly', False))
            else:
                keywords = [str(x).strip() for x in (getattr(cfg, 'playerKeywords', []) or []) if str(x).strip()]
                keyword_only = bool(getattr(cfg, 'playerKeywordOnly', True))
            if (not force) and keyword_only and keywords:
                low = plain.lower()
                if not any(k.lower() in low for k in keywords):
                    return
            # 3 秒内去重：必须带上来源（玩家/服务器）与发言者，避免不同玩家
            # 或服务器公告恰好同文时被误丢；同来源同文重复才忽略。
            now = time.time()
            dedupe_key = (
                str(kind or '').strip().lower(),
                str(player or '').strip().casefold(),
                str(tag or '').strip().casefold(),
                plain,
            )
            last = self._chat_dedupe.get(dedupe_key)
            if last is not None and now - last < 3.0:
                return
            self._chat_dedupe[dedupe_key] = now
            if len(self._chat_dedupe) > 200:
                for k in list(self._chat_dedupe)[:100]:
                    self._chat_dedupe.pop(k, None)
            # 原版颜色：把 § 统一成 &，网页端按 &0~&f / &l / &o 等还原
            stored = raw_text.replace('§', '&') if getattr(cfg, 'colorCodes', True) else plain
            self.chat_log.record(kind, player, stored, tag=tag)
        except Exception:  # noqa: BLE001
            pass

    def chat_page_url(self) -> str:
        base = str(getattr(self.config.chatlog, 'publicBase', '') or '').strip().rstrip('/')
        if base:
            return base + '/chat'
        try:
            qq_cfg = getattr(self.config, 'qq', None)
            port = int(getattr(qq_cfg, 'imageHttpPort', 8767) or 8767)
        except (TypeError, ValueError):
            port = 8767
        return 'http://127.0.0.1:%d/chat' % port

    def _maybe_chatlog_chat(self, player: str, content: str, raw: str = '') -> bool:
        """<触发词>聊天记录 → 私聊发聊天记录网页链接。"""
        if self._is_self_name(player):
            return False
        if not getattr(self.config.chatlog, 'enabled', True):
            return False
        text = (content or raw or '').strip()
        if not text:
            return False
        for pattern in self._quiz_trigger_patterns():
            try:
                m = pattern.search(text)
            except Exception:  # noqa: BLE001
                m = None
            if not m:
                continue
            rest = text[m.end():].strip().replace(' ', '').lower()
            if rest in ('聊天记录', '聊天记录网页', '聊天网页', '历史记录', '网页记录'):
                url = self.chat_page_url()
                self._quiz_private(player, '聊天记录网页：' + url)
                return True
            return False
        return False

    def _maybe_quiz_chat(self, player: str, content: str, raw: str = '') -> bool:
        """抢答/出题/记录。返回 True 表示这条消息已被问答处理。"""
        if self._is_self_name(player):
            return False
        text = (content or raw or '').strip()
        if not text:
            return False
        cfg = self.config.qa
        stripped = None
        for pattern in self._quiz_trigger_patterns():
            try:
                m = pattern.search(text)
            except Exception:  # noqa: BLE001
                m = None
            if m:
                stripped = text[m.end():].strip()
                break
        if stripped is not None:
            low = stripped.replace(' ', '').lower()
            if low in ('出题', '问题', '来一题', '来道题', '题目'):
                self.quiz.ask_manual(player)
                return True
            if low in ('答题记录', '问答记录', '我的记录', '记录', '统计'):
                self._quiz_private(player, self.quiz.stats_text(player))
                return True
            if not stripped:
                return False
            if cfg.enabled and self.quiz.current is not None:
                self.quiz.handle_answer(player, stripped)
                return True
            return False
        # 没有触发词：题目进行中时，把「像答案」的短消息都当抢答（答错也能给反馈）
        if cfg.enabled and self.quiz.current is not None and 0 < len(text) <= 40:
            question = self.quiz.current
            try:
                matched = self.quiz._matches(question, text)
                looked = matched or self._looks_like_quiz_attempt(question, text)
                try:
                    self._post_ui({'kind': 'log', 'level': 'quiz',
                                   'message': '[问答] 收到 ' + str(player) + ' 的「'
                                              + text + '」→ '
                                              + ('正确' if matched else
                                                 ('按答题尝试处理' if looked else '忽略'))
                                              + '（题型 ' + str(question.get('type')) + '，标准答案 '
                                              + self.quiz.answer_text(question) + '）'})
                except Exception:  # noqa: BLE001
                    pass
                if matched or looked:
                    self.quiz.handle_answer(player, text)
                    return True
            except Exception:  # noqa: BLE001
                pass
        return False

    @staticmethod
    def _looks_like_quiz_attempt(question, text: str) -> bool:
        """没有触发词时，判断这条聊天气泡是不是在答题（避免把正常聊天全判成答错）。"""
        import re as _re
        qtype = str((question or {}).get('type') or 'text')
        t = str(text or '').strip()
        if not t or len(t) > 40:
            return False
        if qtype == 'choice':
            return bool(_re.fullmatch(r'[A-Za-z]\s*[.。、]?', t))
        if qtype == 'blank':
            answers = question.get('a')
            blanks = answers if isinstance(answers, list) else [answers]
            parts = [p for p in t.replace('，', ' ').replace(',', ' ').replace('、', ' ').split() if p]
            return len(parts) == len(blanks)
        # 纯问答：无触发词时只认「完全答对」，避免中文日常聊天被当成答错
        return False

    def _maybe_song_reply(self, player: str, content: str, raw: str = '') -> bool:
        """看到聊天里的「点歌」触发词：
        ① 日志页记一条歌曲日志；
        ②（可选）用**机器人的会员 Cookie** 解析出可播放直链，发到公屏（客户端 Mod 播放）；
        ③（可选）回一条 Mod 下载链接（提醒没装的人）。
        返回 True 表示这条消息已被处理。"""
        song = self.config.song
        if self._is_self_name(player):
            return False
        trigger = (song.trigger or '').strip()
        if not trigger:
            return False
        text = raw or content or ''
        # 全角写法也认（【点歌】歌名 / 〔点歌〕歌名 / ［点歌］歌名）——帮助里用的就是这个写法，
        # 玩家直接抄也能点；而客户端 Mod 只认半角 [点歌]，所以帮助消息不会被 Mod 当成点歌。
        if trigger not in text:
            for alias in self._trigger_aliases(trigger):
                if alias and alias in text:
                    text = text.replace(alias, trigger)
                    break
        low = text.lower()
        pos = low.find(trigger.lower())
        if pos < 0:
            return False
        after = text[pos + len(trigger):].strip()
        stop_word = (song.stopWord or '').strip()
        who = player or '?'

        # ⓞ 自触发防线①：这句话是不是我自己刚发出去的（服务器把我自己的话广播回来）
        if self._is_own_echo(text) or self._is_own_echo(after):
            return False
        # ⓞ② 自触发防线②：熔断 —— 同一句话几秒内被反复「点」，就是循环的特征，停一会儿
        loop_key = self._song_key(after)
        now_l = time.time()
        if (loop_key and loop_key == getattr(self, '_song_loop_key', '')
                and now_l - getattr(self, '_song_loop_at', 0.0) < 8):
            self._song_loop_n = getattr(self, '_song_loop_n', 0) + 1
        else:
            self._song_loop_key, self._song_loop_n = loop_key, 1
        self._song_loop_at = now_l
        if getattr(self, '_song_loop_n', 0) >= 3:
            self._song_loop_n = 0
            self._song_loop_until = now_l + 60
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[点歌] 检测到自触发循环（同一句话连点多次）→ 暂停点歌 60 秒'})
            return False
        if now_l < getattr(self, '_song_loop_until', 0.0):
            return False

        # ⓞ③ 机器人自己发出的「一起听名单」：不管被服务器改写成什么样，都不能再当指令处理
        #     （否则公屏回声 → 再发一次 → 无限刷屏）
        if '一起听名单' in after:
            return False
        # ⓞ④ 机器人自己发的播放数据（带混淆直链 / id: / 文案模板）也直接忽略，放在指令解析之前
        if (' | ' in after or URL_MARK_HTTP in after or URL_MARK_HTTPS in after
                or _AUDIO_URL_RE.search(after) or self._looks_like_play_text(after)):
            return False

        # 停止指令：[点歌]停止 —— **只清这个玩家自己的**（谁点谁听，别把别人的歌关了）
        if stop_word and after.lower() == stop_word.lower():
            self.clear_song_queue(who)
            self._post_ui({'kind': 'log', 'level': 'song',
                           'message': f'[点歌] {who} 停止了点歌'})
            return False
        # 登录/登出等指令：不算点歌，也不回链接
        if after in ('登录', '登出'):
            self._post_ui({'kind': 'log', 'level': 'song',
                           'message': f'[点歌] {who} 执行了「{after}」'})
            return False
        if not after:
            return False
        # 帮助：[点歌]help → /msg 私聊这个玩家，列出所有提示词用法（不进队列、不回下载链接）
        if after.lower() in ('help', 'h', '?', '？', '帮助', '用法', '指令'):
            self._post_ui({'kind': 'log', 'level': 'song',
                           'message': f'[点歌] {who} 看了点歌用法（已私聊 {who}）'})
            threading.Thread(target=self._send_song_help, args=(who,), daemon=True).start()
            return True
        # 「点歌台」是 Mod 的游戏内界面（Mod 自己会开），机器人不当成点歌请求
        if after.lower() in ('台', '界面', 'gui', '菜单', '点歌台'):
            self._post_ui({'kind': 'log', 'level': 'song',
                           'message': f'[点歌] {who} 打开了点歌台界面'})
            return True
        # 倍速语法：剥掉末尾的 0.5 / 0.75 / 1.0 / 1.5 / 2.0（客户端自己按倍速播，机器人搜索时要忽略它）
        after, speed_token = self.strip_speed_token(after)
        if not after:
            return False
        # 一起听：[点歌]一起听（要名单）/ [点歌]一起听 <玩家>（按对方进度加入）
        listen = self._parse_listen_command(after)
        if listen is not None:
            target_player, _listen_speed = listen
            name = self._msg_name(who)
            if not name:
                # 机器人自己的回声 / 系统消息：不回应（尤其不能发公屏）
                return False
            now_l2 = time.time()
            cooldowns = self.__dict__.setdefault('_listen_cool', {})
            key = 'list' if not target_player else 'join:' + target_player.casefold()
            last = float(cooldowns.get((name.casefold(), key), 0.0))
            wait = 10.0 if not target_player else 5.0
            if now_l2 - last < wait:
                return True          # 冷却中：静默吞掉，别再刷消息
            cooldowns[(name.casefold(), key)] = now_l2
            if len(cooldowns) > 200:
                for k in sorted(cooldowns, key=lambda x: cooldowns[x])[:80]:
                    cooldowns.pop(k, None)
            if target_player:
                self._join_listen(name, target_player)
            else:
                self._send_listen_list(name)
            return True
        # ② 文案里带播放模板的固定文字（默认「点了一首」）→ 也是机器人自己发的
        # ③ 这首歌刚刚发过（多半是同一首歌又被点了一次）：**不再搜一遍**，直接把缓存好的直链
        #    换成新的点歌人重发 —— 快速响应、不等待；链接里还有 `id:` 供 Mod 自己兜底重取。
        posted_key = self._song_key(after)
        recent = self._song_recent.get(posted_key) if posted_key else None
        if recent and (time.time() - recent[0]) < 480:
            # 防死循环（万一服务器把我们的格式全洗掉、自己的消息又被当成点歌）：
            # 同一首歌 20 秒内被「再点」超过 4 次 → 当成回声，直接忽略
            now1 = time.time()
            if now1 - getattr(self, '_replay_window_at', 0.0) > 20:
                self._replay_window_at = now1
                self._replay_window_n = 0
            self._replay_window_n = getattr(self, '_replay_window_n', 0) + 1
            if self._replay_window_n > 4:
                return False
            replay = dict(recent[1])
            replay['who'] = who
            self._post_ui({'kind': 'log', 'level': 'song',
                           'message': f'[点歌] {who} 又点了《{replay.get("title")}》→ '
                                      f'直接复用刚才的直链重播（不再搜索）'})
            if song.postPlayLink:
                with self._song_lock:
                    replay['_generation'] = self._song_ticket(who)
                    self._song_queue.insert(0, replay)   # 停止後的新點歌使用新代次
            # 回下载链接的逻辑照走（让没装 Mod 的人也能看到）
            if not song.replyEnabled:
                return True
            now = time.time()
            if now - self._song_reply_at.get(who, 0.0) < max(0, int(song.replyCooldownSeconds)):
                return True
            self._song_reply_at[who] = now
            if song.modUrl:
                self._send_song_line(who, song.build_reply())
            return True
        # ④ 突发限流：20 秒内最多处理 12 次点歌（防止任何形式的刷屏/循环）
        now0 = time.time()
        if now0 - getattr(self, '_song_burst_at', 0.0) > 20:
            self._song_burst_at = now0
            self._song_burst_n = 0
        self._song_burst_n = getattr(self, '_song_burst_n', 0) + 1
        if self._song_burst_n > 12:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[点歌] 短时间点歌太多，已忽略这条（防刷屏）'})
            return False

        # 每次点歌记一条日志
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': f'[点歌] {who} 点了歌：{after}'})

        # ② 解析后加入播放队列（网络操作放后台线程）
        if song.postPlayLink:
            self.enqueue_song(after, who, 'player')

        # ③ 回一条 Mod 下载链接
        if not song.replyEnabled:
            return True
        now = time.time()
        if now - self._song_reply_at.get(who, 0.0) < max(0, int(song.replyCooldownSeconds)):
            return True
        self._song_reply_at[who] = now
        if not song.modUrl:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[点歌] 「点歌」页还没填 Mod 下载链接，无法回复给需要的人。'})
            return True
        private = self._send_song_line(who, song.build_reply())
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': f"[点歌] 已{'私聊 ' + who if private else '公屏回复'} Mod 下载链接"})
        return True

    # ------------------------------------------------------------------
    # 点歌播放队列（机器人真队列）
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 点歌 HTTP API（/api/song/*）：不经过聊天，Mod/网页/脚本直接调用
    # ------------------------------------------------------------------
    def song_state(self) -> Dict[str, Any]:
        """给 GUI 用：当前播放 + 队列快照。"""
        with self._song_lock:
            return {
                'current': dict(self._song_current) if self._song_current else None,
                'queue': [dict(e) for e in self._song_queue],
            }

    def _song_ticket(self, who: str):
        return (self._song_epoch, self._song_player_epochs.get(str(who).strip().casefold(), 0))

    def enqueue_song(self, query: str, who: str = '我', source: str = 'gui') -> None:
        """把一次点歌解析后加入播放队列（解析在后台线程做）。"""
        query = (query or '').strip()
        if not query:
            return
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': f'[点歌] {who} 点了歌：{query}（加入队列）'})
        with self._song_lock:
            ticket = self._song_ticket(who)
            threading.Thread(target=self._resolve_into_queue,
                             args=(query, who, source, ticket), daemon=True).start()

    def _resolve_into_queue(self, query: str, who: str, source: str, ticket=None) -> None:
        with self._song_lock:
            ticket = self._song_ticket(who) if ticket is None else ticket
            if ticket != self._song_ticket(who):
                return
        cookie = self.config.song.neteaseCookie
        try:
            from . import netease
            info = netease.resolve(query, cookie)
        except Exception as e:  # noqa: BLE001
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[点歌] 解析「{query}」失败：{e}'})
            return
        with self._song_lock:
            if ticket != self._song_ticket(who):
                return
            self._add_resolved_song(info, query, who, source, ticket)

    def _add_resolved_song(self, info, query, who, source, ticket) -> None:
        """Publish while holding _song_lock, atomically with stop/queue ticks."""
        if not info:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[点歌] 没找到「{query}」'})
            return
        title = info.get('title') or query
        artists = info.get('artists') or []
        artist = '/'.join([str(a) for a in artists]) if artists else '未知歌手'
        if not info.get('url'):
            note = info.get('note') or '无法获取播放地址'
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[点歌] {title} - {artist}：{note}'})
            return
        self._song_seq += 1
        entry = {
            'seq': self._song_seq,
            '_generation': ticket,
            'who': who,
            'source': source,
            'query': query,
            'title': title,
            'artist': artist,
            'url': info['url'],
            'id': str(info.get('id') or ''),
            'duration': int(info.get('duration') or 0),
            'trial': int(info.get('trial') or 0),
            'added_at': time.time(),
        }
        self._song_queue.append(entry)
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': f'[点歌] 已加入队列：{title} - {artist}'
                                  f'（队列 {len(self._song_queue)} 首）'})
        # 好感度：点歌成功 +N（只有真实玩家名才算，GUI 里的「我」不算）
        try:
            cfg = getattr(self.config, 'affinity', None)
            if cfg is not None and cfg.enabled and cfg.songGain > 0 and self._msg_name(who):
                before = self.affinity.score(str(who))
                after = self.affinity.add(str(who), cfg.songGain, 'song',
                                          cooldown=60, daily_bonus=cfg.dailyGain,
                                          max_score=getattr(cfg, 'maxScore', 0))
                if after is not None and after != before:
                    self._post_ui({'kind': 'log', 'level': 'info',
                                   'message': f'[好感度] {who} 点歌 +{after - before} → {after}'})
                elif self.affinity.last_error:
                    self._post_ui({'kind': 'log', 'level': 'warn',
                                   'message': f'[好感度] {who} 保存失败：{self.affinity.last_error}'})
        except Exception:  # noqa: BLE001
            pass

    def enqueue_existing(self, entry: Dict[str, Any], who: str = '我', source: str = 'gui') -> None:
        """把队列里已有的某首（别人的）歌，按原样再加进队列（不再解析）。"""
        with self._song_lock:
            self._enqueue_existing_locked(entry, who, source)

    def _enqueue_existing_locked(self, entry, who, source) -> None:
        url = entry.get('url')
        if not url:
            return
        self._song_seq += 1
        item = {
            'seq': self._song_seq,
            '_generation': self._song_ticket(who),
            'who': who,
            'source': source,
            'query': entry.get('query') or entry.get('title') or '',
            'title': entry.get('title') or '',
            'artist': entry.get('artist') or '',
            'url': url,
            'id': str(entry.get('id') or ''),
            'duration': int(entry.get('duration') or 0),
            'trial': int(entry.get('trial') or 0),
            'added_at': time.time(),
        }
        self._song_queue.append(item)
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': f"[点歌] {who} 也要听：{item['title']} - {item['artist']}"
                                  f"（队列 {len(self._song_queue)} 首）"})

    def clear_song_queue(self, who: str = '') -> None:
        """停止/清空播放队列。

        带 ``who`` 时**只清这个玩家自己的** —— 「谁点谁听」下这是必须的：
        A 发 ``[点歌]停止`` 不该把 B 正在听的歌也关了。不带 ``who`` 就是全清（GUI 的「清空队列」用）。
        """
        with self._song_lock:
            self._clear_song_queue_locked(who)

    def _clear_song_queue_locked(self, who: str) -> None:
        target = str(who or '').strip().casefold()
        if target:
            self._song_player_epochs[target] = self._song_player_epochs.get(target, 0) + 1
            before = len(self._song_queue)
            self._song_queue[:] = [
                e for e in self._song_queue
                if str(e.get('who') or '').strip().casefold() != target
            ]
            removed = before - len(self._song_queue)
            mine_current = (self._song_current is not None
                            and str(self._song_current.get('who') or '').strip().casefold() == target)
            if mine_current:
                self._song_current = None
                self._song_next_at = 0.0
            self._post_ui({'kind': 'log', 'level': 'song',
                           'message': f'[点歌] {who} 停止：只清了他/她自己的 {removed} 首'
                                      f'{"（含正在放的那首）" if mine_current else ""}，'
                                      f'别人的 {len(self._song_queue)} 首不动'})
            return
        self._song_epoch += 1
        self._song_player_epochs.clear()
        n = len(self._song_queue)
        self._song_queue.clear()
        self._song_current = None
        self._song_next_at = 0.0
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': f'[点歌] 已清空播放队列（{n} 首）'})

    def _maybe_daily_rotate(self) -> None:
        """跨天检查：daily.db 备份 → 删除 → 重建（幸运值 / 签到按天重置）。"""
        try:
            info = self.daily.ensure_day()
        except Exception:  # noqa: BLE001
            return
        if info.get('rotated'):
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': '新的一天：每日数据已重置，旧库备份到 '
                                      + str(info.get('backup') or 'db_backup/')})

    def _maybe_media_cleanup(self) -> None:
        """每小时最多一次：按保留天数 / 总大小上限清理 pic_http/。"""
        qq = getattr(getattr(self, 'config', None), 'qq', None)
        if qq is None:
            return
        if not bool(getattr(qq, 'mediaAutoClean', False)):
            return
        now = time.time()
        if now - self._last_media_cleanup < 3600:
            return
        self._last_media_cleanup = now
        try:
            keep_days = int(getattr(qq, 'mediaKeepDays', 7) or 0)
            max_total_mb = int(getattr(qq, 'mediaMaxTotalMB', 0) or 0)
            removed, freed = cleanup_media_dir(PHOTO_DIR, keep_days, max_total_mb,
                                               now=now)
        except Exception:  # noqa: BLE001
            return
        if removed:
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'[QQ] 已清理旧媒体 {removed} 个，'
                                      f'释放 {freed / (1024 * 1024):.1f} MB'})

    # ------------------------------------------------------------------
    # Minecraft 聊天小票机
    # ------------------------------------------------------------------
    def _queue_mc_receipt(self, kind: str, sender: str, text: str) -> None:
        """只把玩家聊天排进小票机队列（服务器消息 / 机器人 / ActionBar 都不打）。"""
        if kind not in ('chat', 'private'):
            return
        try:
            misc = self._misc()
        except Exception:  # noqa: BLE001
            return
        if not bool(getattr(misc, 'mcChatPrintEnabled', False)):
            return
        text = str(text or '').strip()
        if not text:
            return
        if bool(getattr(misc, 'mcChatPrintIgnoreCommands', True)) \
                and text.lstrip().startswith('/'):
            return
        if not hasattr(self, '_receipt_queue'):
            return
        if getattr(self, '_receipt_stop', None) is not None \
                and self._receipt_stop.is_set():
            return
        try:
            self._receipt_queue.put_nowait({
                'kind': kind or 'chat',
                'sender': str(sender or '').strip(),
                'text': text,
                'time': time.time(),
            })
        except queue.Full:
            now = time.time()
            if now - getattr(self, '_receipt_full_warn_at', 0.0) > 60:
                self._receipt_full_warn_at = now
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '[小票] 队列已满，跳过一些聊天（打印机跟不上）'})
            return
        self._ensure_receipt_worker()

    def _ensure_receipt_worker(self) -> None:
        try:
            if self._receipt_stop.is_set():
                return
            if self._receipt_thread is not None and self._receipt_thread.is_alive():
                return
            self._receipt_thread = threading.Thread(
                target=self._receipt_worker, name='mc-receipt', daemon=True)
            self._receipt_thread.start()
        except Exception:  # noqa: BLE001
            pass

    def _stop_receipt_worker(self) -> None:
        """关闭时停止打印线程，丢弃尚未开始的排队小票（#46）。"""
        self._receipt_stop.set()
        try:
            while True:
                self._receipt_queue.get_nowait()
                self._receipt_queue.task_done()
        except queue.Empty:
            pass
        try:
            self._receipt_queue.put_nowait(None)
        except queue.Full:
            pass
        thread = self._receipt_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _receipt_worker(self) -> None:
        from . import receipt_printer
        while True:
            item = self._receipt_queue.get()
            try:
                if item is None or self._receipt_stop.is_set():
                    return
                misc = self._misc()
                if not bool(getattr(misc, 'mcChatPrintEnabled', False)):
                    continue
                now = time.time()
                min_interval = max(0.0, float(
                    getattr(misc, 'mcChatPrintMinInterval', 0.2) or 0.0))
                if min_interval and now - self._receipt_last_at < min_interval:
                    self._receipt_stop.wait(min_interval - (now - self._receipt_last_at))
                    if self._receipt_stop.is_set():
                        return
                    now = time.time()
                if self._receipt_stop.is_set():
                    return
                cap = int(getattr(misc, 'mcChatPrintMaxPerMinute', 20) or 0)
                if cap > 0:
                    self._receipt_times = [t for t in self._receipt_times
                                           if now - t < 60]
                    if len(self._receipt_times) >= cap:
                        if now - getattr(self, '_receipt_rate_warn_at', 0.0) > 60:
                            self._receipt_rate_warn_at = now
                            self._post_ui({'kind': 'log', 'level': 'warn',
                                           'message': f'[小票] 超过每分钟 {cap} 张，'
                                                      '已跳过部分聊天'})
                        continue
                    self._receipt_times.append(now)
                self._receipt_last_at = now
                msg = receipt_printer.ChatMessage(
                    sender=str(item.get('sender') or ''),
                    text=str(item.get('text') or ''),
                    kind=str(item.get('kind') or 'chat'),
                    time=float(item.get('time') or now),
                )
                result = receipt_printer.print_chat_ticket(
                    msg,
                    paper_width=int(getattr(misc, 'mcChatPaperWidth', 58) or 58),
                    printer_name=str(getattr(misc, 'mcChatPrinterName', '') or ''),
                    dry_run=bool(getattr(misc, 'mcChatPrintDryRun', False)),
                    preview_dir=os.path.join(BASE_DIR, 'preview'),
                )
                if result.dry_run:
                    self._post_ui({'kind': 'log', 'level': 'info',
                                   'message': f'[小票] 已生成预览：{result.out_file}'})
                else:
                    self._post_ui({'kind': 'log', 'level': 'info',
                                   'message': f'[小票] 已打印 {msg.sender}：'
                                              + msg.text.replace('\n', ' ')[:30]})
            except Exception as e:  # noqa: BLE001
                now = time.time()
                if now - getattr(self, '_receipt_error_at', 0.0) > 60:
                    self._receipt_error_at = now
                    self._post_ui({'kind': 'log', 'level': 'error',
                                   'message': '[小票] 打印失败：' + str(e)})
            finally:
                try:
                    self._receipt_queue.task_done()
                except Exception:  # noqa: BLE001
                    pass

    def test_receipt_print(self, printer_name: str = '', paper_width: int = 58,
                           dry_run: bool = False):
        """GUI「测试打印」：打一行示例聊天。"""
        from . import receipt_printer
        return receipt_printer.test_print(
            paper_width=paper_width,
            printer_name=printer_name,
            dry_run=dry_run,
            preview_dir=os.path.join(BASE_DIR, 'preview'),
        )

    def _song_tick(self) -> None:
        """每秒调用：当前放完就播下一首；开了「立刻插播」就新歌一到马上放（打断当前这首）。"""
        with self._song_lock:
            self._song_tick_locked()

    def _song_tick_locked(self) -> None:
        now = time.time()
        if self._song_current is not None:
            if now < self._song_next_at:
                # 当前这首还没放完。没排队的就继续等；有排队的且开了「立刻插播」就马上换歌。
                instant = bool(getattr(self.config.song, 'instantPlay', True))
                if not self._song_queue or not instant:
                    return
                self._post_ui({'kind': 'log', 'level': 'song',
                               'message': f"[点歌] 新点歌立刻插播，打断："
                                          f"{self._song_current.get('title')}"})
            else:
                self._post_ui({'kind': 'log', 'level': 'song',
                               'message': f"[点歌] 播完：{self._song_current.get('title')}"})
            self._song_current = None
        if not self._song_queue:
            return
        entry = self._song_queue.pop(0)
        self._post_song_entry(entry, now)

    def _post_song_entry(self, entry: Dict[str, Any], now: Optional[float] = None) -> None:
        """把一条点歌发出去（客户端 Mod 播放），并记账（防自触发 + 供重复点歌复用）。

        「谁点谁听」（``song.privatePlay`` 默认开）时播放数据用 ``/msg`` **私聊**发给点歌的人，
        公屏上不出现 —— 其他玩家的 Mod 不会跟着响。
        """
        with self._song_lock:
            ticket = self._song_ticket(entry.get('who') or '')
            if entry.get('_generation', ticket) != ticket:
                return
            self._post_song_entry_locked(entry, now)

    def _post_song_entry_locked(self, entry, now=None) -> None:
        now = time.time() if now is None else now
        trigger = (self.config.song.trigger or '[点歌]').strip() or '[点歌]'
        music = f"{entry['title']} - {entry['artist']}"
        trial = int(entry.get('trial') or 0)
        if trial:
            music += (f'（试听{trial}s，机器人未登录会员）' if trial > 0 else '（试听片段）')
        template = (self.config.song.playText or '{player} 点了一首 {music}')
        text = (template.replace('{player}', str(entry.get('who') or '?'))
                .replace('{music}', music)
                .replace('{title}', str(entry.get('title')))
                .replace('{artist}', str(entry.get('artist'))))
        # 公屏会把 http(s):// 链接整条替换成「[链接]」，所以发**混淆后的直链**（Mod 侧还原）。
        enc = self._encode_url(entry['url'])
        title = str(entry.get('title') or '')
        # 再附一个歌曲 id（第二道保险）：万一服务器还动了这条消息，Mod 可以自己用 id 取链。
        # ⚠ 不能用 `#`（会被服务器当十六进制颜色码吃掉，`#3399839173` → `9173`）、也不能用 `&`（MC 颜色符）。
        sid = str(entry.get('id') or '')
        idtag = f' id:{sid}' if sid else ''
        who = str(entry.get('who') or '')
        # 私聊时整条要发的是命令 `/msg <名字> <内容>` —— MC 单包上限 256，命令名+名字也算长度！
        # （之前没算：文案长一点就直接超限，服务器反手把机器人踢了）
        target = self._msg_name(who) if self._song_private() else ''
        limit = 250 - (_mc_len(f'/msg {target} ') if target else 0)
        limit = max(80, limit)

        def build(title_text: str, with_enc: bool, with_id: bool) -> str:
            parts = [f'{trigger}{title_text} | ']
            if with_enc:
                parts.append(enc)
            if with_id and idtag:
                parts.append(idtag)
            return ''.join(parts).strip()

        line = build(text, True, True)
        if _mc_len(line) > limit:
            # 太长：文案单独发一条（**不带触发词**，Mod 忽略、玩家看得见）
            try:
                self._send_song_line(who, _mc_clip(text, limit))
            except Exception:  # noqa: BLE001
                pass
            line = build(title, True, True)
        if _mc_len(line) > limit:
            line = build(title, True, False)          # 丢掉 id 标记
        if _mc_len(line) > limit:
            keep = max(0, limit - _mc_len(trigger) - _mc_len(enc) - 3)
            line = build(_mc_clip(title, keep), True, False)   # 缩歌名
        if _mc_len(line) > limit:
            # 直链实在太长（罕见）：只发 id，Mod 用自己的 Cookie 取链（没填 Cookie 就是试听）
            line = build(title, False, True)
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[点歌] 直链太长发不出去，已改成只发歌曲 id（Mod 自己取链）'})
        private = self._send_song_line(who, line, is_play_data=True)
        # 记下刚发过的这首歌：① 防止自己的消息被再次当成点歌（循环）；② 重复点时直接复用
        try:
            snapshot = dict(entry)
            # 同一首歌的多种写法都登记（歌名 / 歌名-歌手 / 渲染后的文案 / 玩家当初打的关键词），
            # 这样「又点同一首」时无论怎么写都能命中缓存 → 不再重新搜索
            alias_keys = [
                self._song_key(music),
                self._song_key(text),
                self._song_key(title),
                self._song_key(f"{title} {entry.get('artist') or ''}"),
                self._song_key(entry.get('query') or ''),
            ]
            for key in alias_keys:
                if key:
                    self._song_posted_at[key] = now
                    self._song_recent[key] = (now, snapshot)
        except Exception:  # noqa: BLE001
            pass
        self._song_current = entry
        duration = int(entry.get('duration') or 0)
        if duration <= 0:
            duration = 180000
        self._song_next_at = now + duration / 1000.0 + 2.0
        # 「一起听」记账：这个玩家现在在听这首歌（别人点「一起听 他」时按这里的 posted_at 估算进度）
        try:
            self._remember_listener(entry, now, duration)
        except Exception:  # noqa: BLE001
            pass
        self._post_ui({'kind': 'log', 'level': 'song',
                       'message': f"[点歌] {'已私聊 ' + who if private else '已发公屏'}："
                                  f"{entry['title']} - {entry['artist']}"
                                  f"（{int(duration / 1000)}s，队列剩 {len(self._song_queue)} 首）"})

    def _maybe_relay_mc_to_qq(self, player: str, content: str) -> bool:
        """If an in-game message starts with the trigger, forward it to a QQ
        group. Returns True when the message was consumed (AI should skip it)."""
        cfg = self.config.qq
        if not cfg.mcToQqEnabled:
            return False
        text = (content or '').strip()
        if not text:
            return False
        matched = self._match_mc_trigger(text, cfg.mcTrigger or '[sentQ]')
        if matched is None:
            return False
        target, body = matched
        body = body.strip()
        if not body:
            self._send_mc_feedback(player, False)
            return True
        if not self._qq.running:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[MC→QQ] QQ 未连接，忽略：' + text})
            self._send_mc_feedback(player, False)
            return True
        group_id = target or cfg.mcTargetGroup or (cfg.groups[0] if cfg.groups else '')
        if not group_id:
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[MC→QQ] 未配置目标群，忽略：' + text})
            self._send_mc_feedback(player, False)
            return True
        now = time.time()
        cooldown = int(cfg.mcCooldownSeconds or 0)
        if cooldown > 0 and now - self._last_mc_to_qq_time < cooldown:
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': '[MC→QQ] 冷却中，忽略。'})
            self._send_mc_feedback(player, False)
            return True
        out = self._format_mc_to_qq(player, body)
        if not out:
            self._send_mc_feedback(player, False)
            return True
        segments = self._qq_segments_from_text(out)
        if self._qq.send_group(group_id, out, segments=segments):
            self._last_mc_to_qq_time = now
            self._post_ui({'kind': 'log', 'level': 'qq',
                           'message': f'[MC→QQ] {group_id}: {out}'})
            self._send_mc_feedback(player, True)
        else:
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '[MC→QQ] 发送失败。'})
            self._send_mc_feedback(player, False)
        return True

    def _send_mc_feedback(self, player: str, ok: bool) -> None:
        """Say a configurable success/failure line in MC public chat."""
        cfg = self.config.qq
        tmpl = cfg.mcSuccessMsg if ok else cfg.mcFailureMsg
        if not tmpl or not self._engine.running:
            return
        who = _sanitize_text(player or '')
        try:
            text = tmpl.format(player=who)
        except (KeyError, IndexError, ValueError):
            text = tmpl.replace('{player}', who)
        text = _sanitize_text(text.replace('\n', ' ').strip())
        if text:
            self._engine.say(text)

    def _match_mc_trigger(self, text: str, triggers: str):
        """Return (target_group_or_None, body) or None when not a trigger.

        ``triggers`` may hold several comma-separated words (``[sentQ],[MC]``);
        the message is relayed when it starts with any of them. Each trigger
        accepts ``[sentQ] 内容`` and ``[sentQ:群号] 内容`` (bracketed form) as
        well as a plain prefix without brackets.
        """
        parts = [p.strip() for p in re.split(r'[,，]', str(triggers or '')) if p.strip()]
        if not parts:
            parts = ['[sentQ]']
        for trig in parts:
            matched = self._match_one_trigger(text, trig)
            if matched is not None:
                return matched
        return None

    def _match_one_trigger(self, text: str, trig: str):
        if text.startswith('['):
            end = text.find(']')
            if end > 0:
                token = text[1:end].strip()
                base, grp = token, None
                if ':' in token or '：' in token:
                    sep = ':' if ':' in token else '：'
                    base, grp = token.split(sep, 1)
                    base, grp = base.strip(), grp.strip()
                trig_base = (trig or '').strip()
                if trig_base.startswith('[') and trig_base.endswith(']'):
                    trig_base = trig_base[1:-1].strip()
                if base and base.lower() == trig_base.lower():
                    return (grp or None, text[end + 1:].strip())
        if trig and text.lower().startswith(trig.lower()):
            return (None, text[len(trig):].strip(' :：'))
        return None

    @staticmethod
    def _qq_segments_from_text(text: str):
        """把 MC 消息里的 ``@QQ号`` 变成 OneBot at 段。

        没有 @QQ号 时返回 None（继续用纯文本发送，保持原行为）。
        """
        value = str(text or '')
        matches = list(_QQ_AT_RE.finditer(value))
        if not matches:
            return None
        segments = []
        pos = 0
        for match in matches:
            if match.start() > pos:
                segments.append({'type': 'text',
                                 'data': {'text': value[pos:match.start()]}})
            segments.append({'type': 'at', 'data': {'qq': match.group(1)}})
            pos = match.end()
        if pos < len(value):
            segments.append({'type': 'text', 'data': {'text': value[pos:]}})
        return segments or None

    def _format_mc_to_qq(self, player: str, message: str) -> str:
        cfg = self.config.qq
        who = _sanitize_text(_strip_mc_codes(player or ''))
        body = _sanitize_text(_strip_mc_codes(message or ''))
        template = cfg.mcFormat or '[MC] {player}：{message}'
        try:
            out = template.format(player=who, message=body)
        except (KeyError, IndexError, ValueError):
            out = f'[MC] {who}：{body}'
        out = _sanitize_text(_strip_mc_codes(out.replace('\n', ' ').strip()))
        if len(out) > 500:
            out = out[:499] + '…'
        return out

    # ------------------------------------------------------------------
    # Low-health alert
    # ------------------------------------------------------------------
    def _maybe_health_alert(self, health) -> None:
        cfg = self.config.healthAlert
        if not cfg.enabled or health is None:
            return
        try:
            hp = float(health)
        except (TypeError, ValueError):
            return
        if hp > int(cfg.threshold):
            return
        text = (cfg.message or '').strip()
        if not text:
            return
        now = time.time()
        cooldown = int(cfg.cooldownSeconds or 0)
        if cooldown > 0 and now - self._last_health_alert < cooldown:
            return
        if self._engine.say(text):
            self._last_health_alert = now
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[血量] {hp:.0f} ≤ {int(cfg.threshold)}，已发送提醒。'})

    # ------------------------------------------------------------------
    # Roster (local "who is this player" table)
    # ------------------------------------------------------------------
    def _load_roster_files(self) -> None:
        paths = list(self.config.roster.files or [])
        self.roster.clear()
        for err in self.roster.load_files(paths):
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': '[玩家资料库] ' + err})
        # Drop entries whose file no longer exists so the GUI list stays clean.
        kept = [p for p in paths if os.path.exists(p)]
        if len(kept) != len(paths):
            self.config.roster.files = kept
            self._persist_config(self.config)
        self.roster.enabled = self.config.roster.enabled
        self.roster.personality_enabled = self.config.roster.personalityEnabled
        self.roster.alias_enabled = self.config.roster.aliasEnabled
        self.roster.research_interval_ms = max(
            30, self.config.roster.researchIntervalSeconds) * 1000
        self.roster.research_min_messages = max(
            1, self.config.roster.researchMinMessages)
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': f'玩家资料库: {self.roster.total} 条记录。'})

    def roster_set_personality(self, enabled: bool, interval_seconds: int) -> None:
        self.config.roster.personalityEnabled = bool(enabled)
        self.config.roster.researchIntervalSeconds = max(30, int(interval_seconds or 180))
        self._persist_config(self.config)
        self.roster.personality_enabled = self.config.roster.personalityEnabled
        self.roster.research_interval_ms = self.config.roster.researchIntervalSeconds * 1000
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': 'AI 性格研究已' + ('启用' if enabled else '禁用') + '。'})

    def sync_roster_runtime(self) -> None:
        """Push current config.roster values into the live Roster object."""
        self.roster.enabled = self.config.roster.enabled
        self.roster.personality_enabled = self.config.roster.personalityEnabled
        self.roster.alias_enabled = self.config.roster.aliasEnabled
        self.roster.research_interval_ms = max(
            30, self.config.roster.researchIntervalSeconds) * 1000
        self.roster.research_min_messages = max(
            1, self.config.roster.researchMinMessages)

    def roster_set_alias(self, enabled: bool) -> None:
        self.config.roster.aliasEnabled = bool(enabled)
        self._persist_config(self.config)
        self.roster.alias_enabled = self.config.roster.aliasEnabled
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': 'AI 别名分析已' + ('启用' if enabled else '禁用') + '。'})

    def export_roster_template(self, path: str):
        from .roster import make_template
        try:
            make_template(path)
            return True, '模板已导出。'
        except RosterError as e:
            return False, str(e)

    def roster_set_enabled(self, enabled: bool) -> None:
        self.config.roster.enabled = bool(enabled)
        self._persist_config(self.config)
        self.roster.enabled = self.config.roster.enabled
        self._post_ui({'kind': 'log', 'level': 'info',
                       'message': '玩家身份问答已' + ('启用' if enabled else '禁用') + '。'})

    def roster_add_file(self, path: str):
        path = os.path.abspath(path)
        if not os.path.exists(path):
            return False, '文件不存在。'
        files = self.config.roster.files
        if any(os.path.normcase(os.path.abspath(f)) == os.path.normcase(path)
               for f in files):
            return False, '该文件已在资料库中。'
        try:
            count = self.roster.add_file(path)
        except RosterError as e:
            return False, str(e)
        files.append(path)
        self._persist_config(self.config)
        return True, f'已导入 {count} 条记录。'

    def roster_remove_file(self, path: str) -> bool:
        files = self.config.roster.files
        match = next((f for f in files
                      if os.path.normcase(os.path.abspath(f)) == os.path.normcase(
                          os.path.abspath(path))), None)
        if match is None:
            return False
        files.remove(match)
        self.roster.remove_source(match)
        self._persist_config(self.config)
        return True

    # ------------------------------------------------------------------
    # Config helpers
    # ------------------------------------------------------------------
    def _persist_config(self, config) -> bool:
        ok = config.save()
        if not ok:
            name = 'AI 设置' if isinstance(config, AiPlayerConfig) else '主设置'
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': f'{name}保存失败，原文件已保留；当前修改仅在内存中，请重试保存。'})
        return ok

    def _build_runtime_config(self) -> Dict[str, Any]:
        cfg = self.config
        auth = {'type': cfg.auth.type, 'username': cfg.auth.username,
                'uuid': cfg.auth.uuid, 'session': cfg.auth.session}
        if cfg.auth.type == 'littleskin':
            auth = {
                'type': 'littleskin',
                'site': cfg.auth.site_base(),
                'username': cfg.auth.username,
            }
            profile = load_auth_profile()
            if profile:
                auth['username'] = profile.get('username')
                auth['uuid'] = profile.get('uuid')
                auth['session'] = profile.get('session')
                if profile.get('site'):
                    auth['site'] = profile['site'].rstrip('/')
            else:
                # Fall back to a config-built offline session if no profile yet.
                auth = {'type': 'offline', 'username': cfg.auth.username or 'AI_Bot'}
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': '未找到 LittleSkin 登录信息，将尝试以离线身份进入。'
                                          '请先在设置页点「LittleSkin 登录」。'})
        elif cfg.auth.type == 'microsoft':
            auth = {
                'type': 'microsoft',
                'username': cfg.auth.username or 'MSA_Account',
                'profilesFolder': (cfg.auth.profilesFolder or '').strip(),
            }
        # Resolve the same OpenAI-compatible endpoint the AI player uses, so the
        # quiz answers with the global AI config (base URL auto-appended path).
        provider = (self.ai_config.provider or cfg.llm.provider or 'openai').lower()
        base = (self.ai_config.baseUrl or cfg.llm.baseUrl or '').strip()
        if not base:
            base = DEFAULT_BASE_URLS.get(provider, '')
        llm = {
            'endpoint': _resolve_llm_endpoint(provider, base),
            'model': self.ai_config.model or cfg.llm.model,
            'apiKey': self.ai_config.apiKey or cfg.llm.apiKey,
            'headers': {},
        }
        return {
            'server': {
                'host': cfg.server.host,
                'port': cfg.server.port,
                'version': cfg.server.version or '',
                'brand': cfg.server.brand or 'aafm-python',
                'viewDistance': cfg.server.viewDistance or 'tiny',
            },
            'auth': auth,
            'llm': llm,
            'autoeat': {'enabled': cfg.autoeat.enabled},
            'quiz': {'enabled': cfg.quiz.enabled, 'minDelay': cfg.quiz.minDelay,
                     'questionBank': cfg.quiz.questionBank},
            'verify': {'enabled': cfg.verify.enabled,
                       'titleKeyword': cfg.verify.titleKeyword,
                       'nameKeyword': cfg.verify.nameKeyword,
                       'minMajority': cfg.verify.minMajority,
                       'maxTargets': cfg.verify.maxTargets,
                       'clickDelayMs': cfg.verify.clickDelayMs,
                       'startDelayMs': cfg.verify.startDelayMs,
                       'debug': cfg.verify.debug},
            'features': cfg.features.to_engine(),
        }

    # ------------------------------------------------------------------
    # Bot event handling
    # ------------------------------------------------------------------
    def _on_bot_event(self, ev: Dict[str, Any]) -> None:
        gen = ev.get('__engine_generation')
        if gen is not None and gen != getattr(self._engine, 'generation', gen):
            return
        self._bot_events.put(ev)

    def _on_ai_send_chat(self, text: str) -> None:
        blocked = self._blocked_command(text)
        if blocked:
            cfg = self.config.commandBlock
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'已屏蔽危险命令：/{blocked}（防注入）'})
            note = (cfg.message or '').strip()
            if note:
                who = getattr(self.ai_player, '_current_player', None) or '未知'
                try:
                    note = note.format(player=who, command=blocked, cmd=blocked)
                except (KeyError, IndexError, ValueError):
                    note = (note.replace('{player}', who)
                            .replace('{command}', blocked).replace('{cmd}', blocked))
                self._engine.say(note)
            return
        if not self._engine.say(text):
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': 'AI 回复发送失败（未连接）。'})

    def _blocked_command(self, text: str) -> str:
        """Return the blocked command entry if ``text`` starts with one.

        Matches the command *path*, so multi-word entries work too:
        entry ``land`` blocks ``/land create ...``; entry ``land create``
        blocks ``/land create ...`` but not ``/land claim``. Unqualified
        entries also cover namespaced roots; explicit namespaces stay specific.
        """
        cfg = self.config.commandBlock
        if not cfg.enabled:
            return ''
        s = (text or '').strip()
        if not s.startswith('/'):
            return ''
        rest = s[1:].lower().split()
        if not rest:
            return ''
        for entry in (cfg.commands or []):
            e = str(entry).strip().lower().lstrip('/').split()
            if not e:
                continue
            root = rest[0] if ':' in e[0] else rest[0].rsplit(':', 1)[-1]
            if root == e[0] and rest[1:len(e)] == e[1:]:
                return ' '.join(e)
        return ''

    def _worker_loop(self) -> None:
        last_tick = time.time()
        while self._running or self._qq.running:
            try:
                ev = self._bot_events.get(timeout=0.3)
            except queue.Empty:
                ev = None
            if ev is not None:
                try:
                    self._process_bot_event(ev)
                except Exception as e:  # noqa: BLE001
                    self._post_ui({'kind': 'log', 'level': 'error',
                                   'message': '处理游戏事件出错: ' + str(e)})
            while True:
                try:
                    qev = self._qq_events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._process_qq_event(qev)
                except Exception as e:  # noqa: BLE001
                    self._post_ui({'kind': 'log', 'level': 'error',
                                   'message': '处理 QQ 事件出错: ' + str(e)})
            now = time.time()
            if self._reconnect_at is not None and now >= self._reconnect_at:
                self._run_reconnect()
            if self._lobby_at is not None and now >= self._lobby_at:
                self._run_kick_lobby()
            if now - last_tick >= 1.0:
                self._maybe_proactive_reconnect()
                self._maybe_auto_lobby()
                self._maybe_online_check()
                self._maybe_login_watchdog(now)
                self._maybe_daily_rotate()
                try:
                    self.quiz.tick()
                except Exception:  # noqa: BLE001
                    pass
                self._maybe_media_cleanup()
                try:
                    self._song_tick()
                except Exception:  # noqa: BLE001
                    pass
                if self.ai_player:
                    try:
                        self.ai_player.tick()
                    except Exception as e:  # noqa: BLE001
                        self._post_ui({'kind': 'log', 'level': 'error',
                                       'message': 'AI 定时回复出错: ' + str(e)})
                last_tick = now

    def _process_bot_event(self, ev: Dict[str, Any]) -> None:
        gen = ev.pop('__engine_generation', None)
        if gen is not None and gen != getattr(self._engine, 'generation', gen):
            return
        event = ev.get('event')

        if event == 'log':
            self._post_ui({'kind': 'log', 'level': ev.get('level', 'info'),
                           'message': ev.get('message', '')})
        elif event == 'message':
            # raw system chat; the parsed forms are handled below
            pass
        elif event == 'advancement':
            try:
                self._handle_advancement(ev)
            except Exception as exc:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': f'[成就奖励] 处理失败：{exc}'})
        elif event == 'serverMessage':
            raw = ev.get('raw') or ''
            if raw.strip():
                self._post_ui({'kind': 'log', 'level': 'server', 'message': raw})
                self._record_chat('server', '服务器', ev.get('formatted') or raw,
                                  force=bool(ev.get('forceChatLog')))
                if self.ai_player:
                    try:
                        self.ai_player.on_server_message(raw)
                    except Exception:  # noqa: BLE001
                        pass
                self._check_reconnect_triggers(raw)
        elif event == 'quizLog':
            self._post_ui({'kind': 'log', 'level': 'quiz',
                           'message': '[答题] ' + ev.get('message', '')})
        elif event == 'chat':
            player = ev.get('player', '?')
            content = ev.get('content', '')
            private = ev.get('isPrivate', False)
            raw = ev.get('raw') or ''
            self._post_ui({'kind': 'chat', 'player': player, 'content': content,
                           'private': bool(private)})
            self._queue_mc_receipt('private' if private else 'chat',
                                   player, content)
            if not private:
                log_text = self._chat_text_with_colors(
                    ev.get('formatted') or '', player, content)
                self._record_chat('player', player, log_text,
                                   tag=ev.get('guild') or '')
            if not private and self._maybe_chatlog_chat(player, content, raw):
                return
            if not private and self._check_reconnect_triggers(raw or content):
                return
            if not private and self._maybe_relay_mc_to_qq(player, content):
                return
            if self._maybe_bot_literal(player, content, raw, private):
                return
            if self._maybe_bot_movement(player, content, raw, private):
                return
            if self._maybe_bot_features(player, content, raw, private):
                return
            if self._maybe_bot_command(player, content, raw, private):
                return
            if self._maybe_quiz_chat(player, content, raw):
                return
            if not private and self._maybe_song_reply(player, content, raw):
                return
            if private:
                # /msg、/tell 私聊只触发上面的 [Bot] 功能 / 提示词命令，
                # 不再进入 AI 对话（私聊发 [Bot]xxx 不会被 AI 回复）。
                return
            if self.ai_player:
                try:
                    self.ai_player.on_player_message(player, content, raw=raw)
                except Exception as e:  # noqa: BLE001
                    self._post_ui({'kind': 'log', 'level': 'error',
                                   'message': 'AI 处理消息出错: ' + str(e)})
        elif event == 'actionBar':
            self._post_ui({'kind': 'actionBar', 'text': ev.get('text', '')})
            self._check_reconnect_triggers(ev.get('text', ''))
        elif event == 'health':
            self._post_ui({'kind': 'health', 'health': ev.get('health'),
                           'food': ev.get('food')})
            self._maybe_health_alert(ev.get('health'))
        elif event == 'spawn':
            self._connected = True
            self._connecting = False
            self._login_started_at = None
            self._reconnect_attempts = 0
            self._reconnect_at = None
            self._keep_retry_deadline = None
            self._service_outage = None
            self._service_error_count = 0
            username = ev.get('username') or ''
            if username:
                self._bot_username = username
                if self.ai_player:
                    self.ai_player.set_bot_username(username)
                    self.ai_player.set_online(True)
            players = ev.get('players') or []
            self._player_list = [str(p) for p in players if str(p or '').strip()]
            self._players_got_at = time.time()
            self._post_ui({'kind': 'status', 'text': f'已连接（{username}）'})
            self._post_ui({'kind': 'spawn', 'username': username, 'players': players})
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'已进入服务器，在线玩家: {", ".join(players) or "无"}'})
            self._schedule_kick_lobby()
            if self.config.reconnect.proactiveEnabled:
                self._proactive_at = (time.time()
                                      + max(1, self.config.reconnect.proactiveIntervalSeconds))
            else:
                self._proactive_at = None
            self._auto_lobby_at = None
            self._online_next_check = None
            self._online_retry_at = None
            try:
                self._maybe_prompt_pending_checkin()
            except Exception as exc:  # noqa: BLE001
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': f'[签到补发] 检查未发放奖励失败：{exc}'})
        elif event == 'players':
            # 引擎回的在线名单（群发私信用；也顺手给 UI 更新一下）
            players = ev.get('players') or []
            self._player_list = [str(p) for p in players if str(p or '').strip()]
            self._players_got_at = time.time()
            self._players_req_id = int(ev.get('reqId') or 0)
            self._post_ui({'kind': 'players', 'players': list(self._player_list)})
        elif event == 'kicked':
            was_connected = self._connected
            self._connected = False
            self._connecting = False
            self._login_started_at = None
            if self.ai_player:
                self.ai_player.set_online(False)
            self._post_ui({'kind': 'status', 'text': '被踢出服务器'})
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': '被踢出: ' + ev.get('reason', '')})
            relogin = self._maybe_request_relogin(ev.get('reason', ''))
            if not relogin:
                self._schedule_reconnect(kicked=was_connected)
        elif event == 'serviceError':
            kind = ev.get('kind') or 'unknown'
            detail = ev.get('detail') or ''
            friendly = ev.get('message') or '连接服务出错'
            self._service_outage = kind
            self._service_error_count += 1
            now = time.time()
            # 首次、或每 60 秒提示一次，避免刷屏。
            if self._service_error_count == 1 or now - self._last_service_error_log >= 60:
                self._last_service_error_log = now
                extra = f'（{detail}）' if detail else ''
                self._post_ui({'kind': 'log', 'level': 'warn',
                               'message': f'{friendly}{extra}。已进入退避重试，不会一直刷屏；'
                                          f'等对方恢复后会自动连上。'})
        elif event == 'error':
            self._login_started_at = None
            self._post_ui({'kind': 'log', 'level': 'error',
                           'message': 'Bot 错误: ' + ev.get('message', '')})
            self._maybe_request_relogin(ev.get('message', ''))
        elif event == 'end':
            self._connected = False
            self._connecting = False
            self._login_started_at = None
            if self.ai_player:
                self.ai_player.set_online(False)
            reason = ev.get('reason') or ''
            self._post_ui({'kind': 'status', 'text': '连接已结束'})
            self._post_ui({'kind': 'disconnected', 'reason': reason})
            if (not self._manual_disconnect and reason != 'quit'
                    and not getattr(self, '_relogin_wait', False)):
                self._schedule_reconnect(kicked=False)
        elif event == 'chatSent':
            text = ev.get('text', '')
            self._remember_sent(text)      # 自触发防线：记下自己发过的话
            if text in self._qq_pending_relays:
                self._qq_pending_relays.remove(text)
                self._post_ui({'kind': 'log', 'level': 'qq', 'message': '» ' + text})
            else:
                self._post_ui({'kind': 'log', 'level': 'sent', 'message': '» ' + text})
        elif event == 'pong':
            self._post_ui({'kind': 'log', 'level': 'info', 'message': 'pong'})
        elif event == 'msaCode':
            code = str(ev.get('user_code') or '')
            uri = str(ev.get('verification_uri') or 'https://www.microsoft.com/link')
            self._post_ui({'kind': 'log', 'level': 'msa',
                           'message': f'[正版登录] 请在浏览器打开 {uri} ，输入代码 {code} 完成微软账户授权。'})
        elif event == 'msa':
            self._post_ui({'kind': 'log', 'level': 'msa',
                           'message': '[正版登录] ' + str(ev.get('message') or '')})
        elif event == 'bookStock':
            ok = bool(ev.get('ok'))
            self._post_ui({'kind': 'log', 'level': 'info' if ok else 'error',
                           'message': '[书与笔] ' + str(ev.get('message') or '')})
        elif event == 'bookProgress':
            self.save_book_progress(
                nextPage=int(ev.get('nextPage', 0)),
                nextBook=int(ev.get('nextBook', 1)),
                updated=time.strftime('%Y-%m-%d %H:%M:%S'))
            prog = self.load_book_progress()
            self._post_ui({'kind': 'bookProgress',
                           'nextPage': int(ev.get('nextPage', 0)),
                           'nextBook': int(ev.get('nextBook', 1)),
                           'done': int(ev.get('done', 0)),
                           'total': int(ev.get('total', 0)),
                           'totalPages': int(prog.get('totalPages', 0) or 0)})
        elif event == 'bookResult':
            ok = bool(ev.get('ok'))
            self._post_ui({'kind': 'log', 'level': 'sent' if ok else 'error',
                           'message': '[书与笔] ' + str(ev.get('message') or '')})
        elif event == 'botState':
            self._finish_bot_state(int(ev.get('reqId') or 0), ev.get('state'))
        elif event == 'printerProgress':
            self._printer_running = True
            data = {
                'kind': 'printerProgress',
                'mode': ev.get('mode') or 'print',
                'done': int(ev.get('done') or 0),
                'total': int(ev.get('total') or 0),
                'placed': int(ev.get('placed') or 0),
                'skipped': int(ev.get('skipped') or 0),
                'missing': int(ev.get('missing') or 0),
                'failed': int(ev.get('failed') or 0),
                'current': ev.get('current'),
            }
            self._printer_last_progress = data
            self._post_ui(data)
        elif event == 'printerAsk':
            info = {
                'kind': 'printerAsk',
                'x': ev.get('x'), 'y': ev.get('y'), 'z': ev.get('z'),
                'name': ev.get('name') or '',
                'mode': ev.get('mode') or '',
                'reason': ev.get('reason') or '',
            }
            self._post_ui(info)
            self._post_ui({'kind': 'log', 'level': 'warn',
                           'message': f'[投影打印] ({info["x"]}, {info["y"]}, {info["z"]}) '
                                      f'{info["name"] or ""} 出错：{info["reason"]}，等待 GUI 选择是否跳过。'})
        elif event == 'printerResult':
            self._printer_running = False
            ok = bool(ev.get('ok'))
            data = {
                'kind': 'printerResult',
                'ok': ok,
                'stopped': bool(ev.get('stopped')),
                'mode': ev.get('mode') or 'print',
                'done': int(ev.get('done') or 0),
                'total': int(ev.get('total') or 0),
                'placed': int(ev.get('placed') or 0),
                'skipped': int(ev.get('skipped') or 0),
                'missing': int(ev.get('missing') or 0),
                'failed': int(ev.get('failed') or 0),
                'message': str(ev.get('message') or ''),
            }
            self._printer_last_progress = data
            self._post_ui(data)
            self._post_ui({'kind': 'log', 'level': 'sent' if ok else 'warn',
                           'message': '[投影打印] ' + data['message']})

    def _maybe_request_relogin(self, text: str) -> bool:
        """When a LittleSkin session appears invalid, ask the GUI to re-login once.

        Returns True when a re-login was requested (the GUI drives the reconnect),
        so the caller can skip the generic auto-reconnect. 普通重连同时被挂起，
        避免拿失效 token 反复重试（旧日志里会连刷多次「访问令牌无效」）。
        """
        if self._relogin_triggered:
            return False
        if self.config.auth.type != 'littleskin':
            return False
        if not _is_auth_failure(text):
            return False
        self._relogin_triggered = True
        self._relogin_wait = True
        self._reconnect_at = None
        self._connecting = False
        self._connected = False
        self._login_started_at = None
        if self.ai_player:
            self.ai_player.set_online(False)
        try:
            self._engine.stop()
        except Exception:  # noqa: BLE001
            pass
        self._post_ui({'kind': 'reloginNeeded', 'message': str(text or '')})
        return True

    def clear_relogin_wait(self) -> None:
        """GUI 启动重新登录失败时调用：恢复普通重连/手动连接能力。"""
        self._relogin_wait = False
        self._relogin_triggered = False

    def _post_ui(self, ev: Dict[str, Any]) -> None:
        if isinstance(ev, dict) and ev.get('kind') == 'log':
            # 机器人自己写的、带触发词的日志 → 也记成「自己说过的话」：
            # 万一它被转到游戏里（日志转发/AI 复述），服务器广播回来时就不会再当成新点歌。
            try:
                msg = str(ev.get('message') or '')
                trigger = (self.config.song.trigger or '').strip()
                if trigger and trigger in msg:
                    self._remember_sent(msg)
            except Exception:  # noqa: BLE001
                pass
            try:
                self._maybe_forward_log_to_mc(ev.get('level'), ev.get('message'))
            except Exception:  # noqa: BLE001
                pass
        try:
            self._record_ui_event(ev)
        except Exception:  # noqa: BLE001
            pass
        self.ui_queue.put(ev)

    # ------------------------------------------------------------------
    # Log persistence (low level)
    # ------------------------------------------------------------------
    def record_log(self, text, level: str = 'info') -> None:
        """Record a UI-originated log line into the persistent log buffer."""
        try:
            self.log_saver.add(text, level)
        except Exception:  # noqa: BLE001
            pass

    def _record_ui_event(self, ev: Dict[str, Any]) -> None:
        """Mirror every user-visible backend event into the persistent log.

        Server chat / announcements / command output (``kind == 'log'`` with
        level ``server``), private messages, action bars, connection states,
        errors/warnings and everything else shown in the app are saved here so
        the TXT/HTML log is a complete record even if nobody watches the GUI.
        """
        if not isinstance(ev, dict):
            return
        saver = getattr(self, 'log_saver', None)
        if saver is None:
            return
        kind = ev.get('kind')
        if kind == 'log':
            saver.add(ev.get('message', ''), ev.get('level', 'info'))
        elif kind == 'chat':
            prefix = '[私聊] ' if ev.get('private') else ''
            saver.add(f'{prefix}{ev.get("player", "?")}: {ev.get("content", "")}',
                      'info')
        elif kind == 'actionBar':
            saver.add(f'[ActionBar] {ev.get("text", "")}', 'info')
        elif kind == 'status':
            text = str(ev.get('text') or '').strip()
            if text:
                saver.add(f'[状态] {text}', 'info')
        elif kind == 'spawn':
            who = str(ev.get('username') or '').strip()
            players = ev.get('players') or []
            line = f'[进入服务器] {who or "?"}'
            if players:
                line += f'；在线玩家: {", ".join(str(p) for p in players)}'
            saver.add(line, 'info')
        elif kind == 'disconnected':
            reason = str(ev.get('reason') or '').strip() or '未知'
            saver.add(f'[连接断开] {reason}', 'warn')
        elif kind == 'reconnect':
            state = ev.get('state')
            if state == 'scheduled':
                saver.add(f"自动重连：{ev.get('delay', 0)}s 后第 {ev.get('attempt')}/"
                          f"{ev.get('max')} 次", 'warn')
            elif state == 'connecting':
                saver.add(f"自动重连：正在连接（第 {ev.get('attempt')} 次）", 'warn')
            elif state == 'giveup':
                saver.add(f"自动重连已放弃（已尝试 {ev.get('attempts')} 次）", 'error')
        elif kind == 'reloginNeeded':
            saver.add(f'LittleSkin 登录失效: {ev.get("message", "")}', 'error')
        elif kind == 'qqStatus':
            saver.add(f'[QQ状态] {ev.get("state", "")}', 'info')
        elif kind == 'health':
            saver.add(f'[状态] 生命值 {ev.get("health")} 饥饿 {ev.get("food")}', 'info')
        elif kind == 'pendingCheckin':
            items = ev.get('items') or []
            saver.add(f'[签到补发] 待确认未发放成员 {len(items)} 位', 'warn')
            for it in items:
                if isinstance(it, dict):
                    qq = it.get('qq') or '未绑定QQ'
                    saver.add(f"[签到补发] QQ {qq} → 游戏账号 {it.get('player', '?')}"
                              f"（{it.get('summary', '')}）", 'warn')
        elif kind in ('bookStock', 'bookResult', 'printerResult'):
            saver.add(f'[{kind}] {ev.get("message", "")}',
                      'info' if ev.get('ok', True) else 'warn')
        elif kind == 'printerAsk':
            saver.add(f'[投影打印] ({ev.get("x")}, {ev.get("y")}, {ev.get("z")}) '
                      f'{ev.get("name", "")} 出错：{ev.get("reason", "")}', 'warn')

    def tick_log_save(self) -> None:
        """Flush the log buffer when the calendar day rolls over."""
        saved = self.log_saver.maybe_roll()
        if saved:
            self._post_ui({'kind': 'log', 'level': 'info',
                           'message': f'日志已保存：{os.path.basename(saved)}'})

    def _maybe_forward_log_to_mc(self, level: Optional[str], message) -> None:
        """Forward selected log lines (default: errors) to the MC public chat."""
        cfg = self.config.logForward
        if not cfg.enabled or not self._engine.running:
            return
        if (level or 'info') not in (cfg.levels or []):
            return
        text = re.sub(r'\s+', ' ', str(message or '')).strip()
        if not text:
            return
        # ⚠ 千万别把「带点歌触发词的日志」转到游戏里：那等于让机器人自己喊一句 [点歌]…，
        #    服务器广播回来又被当成新的点歌 → 自触发死循环（实测能把机器人刷到被踢）。
        trigger = (self.config.song.trigger or '').strip()
        for word in ([trigger] + self._trigger_aliases(trigger)) if trigger else []:
            if word and word in text:
                return
        tmpl = cfg.format or '&7Log -> &c{log}'
        try:
            out = tmpl.format(log=text)
        except (KeyError, IndexError, ValueError):
            out = '&7Log -> &c' + text
        self._engine.say(out)

    def drain_ui(self, max_items: int = 500) -> List[Dict[str, Any]]:
        items = []
        try:
            for _ in range(max_items):
                items.append(self.ui_queue.get_nowait())
        except queue.Empty:
            pass
        return items
