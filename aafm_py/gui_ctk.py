"""CustomTkinter 版主界面（新的默认入口）。

**CustomTkinter** 主界面：功能已与原 tkinter 界面同步（v0.3.6-26.11.15 起），
安装包里的 .exe 默认就是它，不再需要 --legacy 才能用全功能：

- 设置：服务器地址/端口/版本、登录方式、机器人名字、连接/断开、AI 开关、发聊天
- AI 配置：提供方 / 地址 / 密钥 / 模型 / 温度 / 最大 token / 联网搜索 / 文生图
- 玩家配置：系统提示词 / 触发正则 / 冷却 / 自动·定时回复 / 上下文 / 黑名单
- 点歌：点歌（含倍速）、停止、一起听名单、当前播放/队列
- 文档转书：文档 → 游戏内书与笔（分页预览 / 成书署名 / 暂停停止续写清空）
- 玩家资料库：xlsx/csv 资料表、性格研究、别名分析
- QQ 转述：SnowLuma / NapCat 网关（启动/连接/重连/断开、双向转发）
- 重连·踢出：自动重连、被踢后 /lobby、主动重连、在线检测
- 工具：端口扫描（常见/自定义/全端口 + Minecraft status 识别）、视频推荐、幸运值、签到、群发
- 日志：实时日志 + 自己往游戏里发消息
- 关于：支持与工单、开发者博客、仓库链接、版本信息

原 tkinter 界面仍保留（python main.py --legacy），两边共用同一个 Controller 与 data.db。
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from tkinter import filedialog
from typing import Any, Dict, List

try:
    import customtkinter as ctk
except Exception as exc:  # noqa: BLE001
    raise SystemExit('缺少 customtkinter：pip install customtkinter（或 python main.py --legacy 用旧界面）') from exc

from tkinter import messagebox

from . import docbook, links, portscan, storage
from .config import PromptTemplateManager
from .controller import Controller

APP_TITLE = 'aafm AI 玩家'
VERSION = 'v0.4.3'

LEVEL_COLORS = {
    'error': '#ff6b6b',
    'warn': '#ffb74d',
    'song': '#4dd0e1',
    'server': '#90caf9',
    'chat': '#e0e0e0',
    'private': '#ce93d8',
    'info': '#b0bec5',
}


def _fmt_time() -> str:
    return time.strftime('[%H:%M:%S] ')


def _regex_sample(pattern: str) -> str:
    """为一个正则生成一个最短可匹配样例（用于 GUI 按钮前缀提示词）。"""
    try:
        try:
            from re import _parser as parse_mod  # Python 3.11+
        except ImportError:  # pragma: no cover - Python <= 3.10
            import sre_parse as parse_mod
        parsed = parse_mod.parse(pattern)

        def gen(seq):
            out = []
            for op, av in seq:
                name = str(op)
                if name == 'LITERAL':
                    out.append(chr(av))
                elif name == 'NOT_LITERAL':
                    out.append('b' if av == ord('a') else 'a')
                elif name == 'ANY':
                    out.append('a')
                elif name == 'IN':
                    chosen = 'a'
                    for iop, iav in av:
                        iname = str(iop)
                        if iname == 'LITERAL':
                            chosen = chr(iav)
                            break
                        if iname == 'RANGE':
                            chosen = chr(iav[0])
                            break
                        if iname == 'CATEGORY':
                            cname = str(iav)
                            chosen = '0' if 'DIGIT' in cname else (' ' if 'SPACE' in cname else 'a')
                            break
                    out.append(chosen)
                elif name in ('MAX_REPEAT', 'MIN_REPEAT'):
                    lo, _hi, sub = av
                    out.append(gen(sub) * int(lo))
                elif name == 'SUBPATTERN':
                    out.append(gen(av[-1]))
                elif name == 'BRANCH':
                    branches = av[1]
                    out.append(gen(branches[0]) if branches else '')
                elif name == 'CATEGORY':
                    cname = str(av)
                    out.append('0' if 'DIGIT' in cname else (' ' if 'SPACE' in cname else 'a'))
            return ''.join(out)

        return gen(parsed)
    except Exception:  # noqa: BLE001
        return ''


class CtkApp:
    """CustomTkinter 主窗口。"""

    def __init__(self) -> None:
        ctk.set_appearance_mode('dark')
        ctk.set_default_color_theme('blue')
        self.root = ctk.CTk()
        self.root.title(APP_TITLE + ' ' + VERSION)
        self.root.geometry('980x680')
        self.root.minsize(880, 600)
        self.controller = Controller()
        self._closed = False
        self._scan_stop = False
        self._scanning = False
        self._last_song_text = ''
        self._last_scan_mc: List[Dict[str, Any]] = []
        self._pending_items: List[Dict[str, Any]] = []

        self._build_topbar()
        self._build_tabs()
        self._load_config()
        try:
            ctk.set_appearance_mode('dark')
        except Exception:  # noqa: BLE001
            pass
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self.root.after(200, self._poll)

    # ------------------------------------------------------------------
    def _build_topbar(self) -> None:
        bar = ctk.CTkFrame(self.root, height=54, corner_radius=0)
        bar.pack(fill='x', side='top')
        self.status_label = ctk.CTkLabel(bar, text='未连接', anchor='w',
                                         font=ctk.CTkFont(size=14, weight='bold'))
        self.status_label.pack(side='left', padx=16, pady=12)
        ctk.CTkButton(bar, text='断开', width=82, fg_color='#5c6bc0', hover_color='#3f51b5',
                      command=self._on_disconnect).pack(side='right', padx=(6, 16), pady=10)
        ctk.CTkButton(bar, text='连接', width=82, fg_color='#2e7d32', hover_color='#1b5e20',
                      command=self._on_connect).pack(side='right', padx=6, pady=10)
        ctk.CTkButton(bar, text='保存设置', width=100,
                      command=self._on_save).pack(side='right', padx=6, pady=10)

        # 未发放签到奖励提示条（非模态，不阻塞任何界面操作；默认隐藏）
        self.pending_banner = ctk.CTkFrame(self.root, corner_radius=0, fg_color='#3a301f')
        self.pending_banner_label = ctk.CTkLabel(
            self.pending_banner, text='', anchor='w', justify='left', wraplength=600,
            text_color='#ffd58a', font=ctk.CTkFont(size=12))
        self.pending_banner_label.pack(side='left', fill='x', expand=True, padx=(14, 8), pady=8)
        self.pending_confirm_btn = ctk.CTkButton(
            self.pending_banner, text='确定', width=68, height=28,
            fg_color='#2e7d32', hover_color='#1b5e20',
            command=self._confirm_pending_checkin)
        self.pending_confirm_btn.pack(side='right', padx=(6, 14), pady=8)
        self.pending_cancel_btn = ctk.CTkButton(
            self.pending_banner, text='取消', width=68, height=28,
            fg_color='#5c6bc0', hover_color='#3f51b5',
            command=self._cancel_pending_checkin)
        self.pending_cancel_btn.pack(side='right', padx=6, pady=8)

    # ------------------------------------------------------------------
    def _build_tabs(self) -> None:
        self.tabs = ctk.CTkTabview(self.root)
        self.tabs.pack(fill='both', expand=True, padx=12, pady=(10, 12))
        for name in ('设置', 'AI 配置', '玩家配置', '点歌', '文档转书',
                     '资料库', 'QQ 转述', '重连', '杂项', '扩展功能', '日志', '关于'):
            self.tabs.add(name)

        def _page(name: str):
            # 配置项很多，除日志/关于外统一放进可滚动页，避免超出窗口高度被裁掉。
            if name in ('日志', '关于'):
                return self.tabs.tab(name)
            page = ctk.CTkScrollableFrame(self.tabs.tab(name))
            page.pack(fill='both', expand=True)
            return page

        self._build_settings_tab(_page('设置'))
        self._build_ai_tab(_page('AI 配置'))
        self._build_player_tab(_page('玩家配置'))
        self._build_song_tab(_page('点歌'))
        self._build_docbook_tab(_page('文档转书'))
        self._build_roster_tab(_page('资料库'))
        self._build_qq_tab(_page('QQ 转述'))
        self._build_reconnect_tab(_page('重连'))
        self._build_tools_tab(_page('杂项'))
        self._build_features_tab(_page('扩展功能'))
        self._build_log_tab(self.tabs.tab('日志'))
        self._build_about_tab(self.tabs.tab('关于'))

    # ---------------------------- 设置 ----------------------------
    def _build_settings_tab(self, tab) -> None:
        frame = ctk.CTkFrame(tab)
        frame.pack(fill='x', padx=8, pady=8)

        self.var_host = ctk.StringVar(value='localhost')
        self.var_port = ctk.StringVar(value='25565')
        self.var_version = ctk.StringVar(value='1.20')
        self.var_brand = ctk.StringVar(value='aafm-python')
        self.var_view = ctk.StringVar(value='tiny')
        self.var_auth = ctk.StringVar(value='offline')
        self.var_username = ctk.StringVar(value='AI_Bot')
        self.var_site = ctk.StringVar(value='')
        self.var_client_id = ctk.StringVar(value='1153')
        self.var_client_secret = ctk.StringVar(value='')
        self.var_redirect_port = ctk.StringVar(value='25876')
        self.var_profiles_folder = ctk.StringVar(value='')

        rows = [
            ('服务器地址', self.var_host, 26),
            ('端口', self.var_port, 10),
            ('游戏版本', self.var_version, 12),
            ('机器人名字', self.var_username, 20),
            ('服务器品牌', self.var_brand, 18),
            ('视距', self.var_view, 10),
        ]
        for index, (label, var, width) in enumerate(rows):
            ctk.CTkLabel(frame, text=label, width=90, anchor='e').grid(
                row=index, column=0, padx=(12, 8), pady=6, sticky='e')
            ctk.CTkEntry(frame, textvariable=var, width=width * 9).grid(
                row=index, column=1, padx=8, pady=6, sticky='w')
            if label == '端口':
                ctk.CTkButton(frame, text='端口扫描', width=100,
                              command=lambda: self.tabs.set('杂项')).grid(
                    row=index, column=2, padx=8, pady=6, sticky='w')

        ctk.CTkLabel(frame, text='登录方式', width=90, anchor='e').grid(
            row=6, column=0, padx=(12, 8), pady=6, sticky='e')
        ctk.CTkOptionMenu(frame, values=['offline', 'littleskin', 'microsoft'],
                          variable=self.var_auth, width=180).grid(
            row=6, column=1, padx=8, pady=6, sticky='w')
        ctk.CTkLabel(frame, text='offline=离线 / littleskin=皮肤站 / microsoft=正版',
                     text_color='#90a4ae').grid(row=6, column=2, columnspan=2,
                                                padx=8, pady=6, sticky='w')
        auth_rows = [
            ('皮肤站地址', self.var_site, 36),
            ('Client ID', self.var_client_id, 18),
            ('Client Secret', self.var_client_secret, 28),
            ('回调端口', self.var_redirect_port, 10),
            ('正版令牌目录', self.var_profiles_folder, 30),
        ]
        for index, (label, var, width) in enumerate(auth_rows, start=7):
            ctk.CTkLabel(frame, text=label, width=90, anchor='e').grid(
                row=index, column=0, padx=(12, 8), pady=6, sticky='e')
            ctk.CTkEntry(frame, textvariable=var, width=width * 9,
                         show='*' if label == 'Client Secret' else None).grid(
                row=index, column=1, padx=8, pady=6, sticky='w')

        ai_frame = ctk.CTkFrame(tab)
        ai_frame.pack(fill='x', padx=8, pady=(0, 8))
        self.var_ai = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(ai_frame, text='启用 AI 回复',
                        variable=self.var_ai, command=self._on_ai_toggle).pack(
            side='left', padx=12, pady=12)
        ctk.CTkButton(ai_frame, text='清空 AI 上下文', width=130,
                      command=lambda: self.controller.clear_ai_context()).pack(
            side='left', padx=8, pady=12)

        look = ctk.CTkFrame(tab)
        look.pack(fill='x', padx=8, pady=(0, 8))
        ctk.CTkLabel(look, text='界面主题', width=90, anchor='e').pack(
            side='left', padx=(12, 8), pady=12)
        self.var_theme = ctk.StringVar(value='深色')
        ctk.CTkOptionMenu(look, values=['深色', '浅色', '跟随系统'],
                          variable=self.var_theme, width=140,
                          command=self._on_theme_changed).pack(side='left', padx=8, pady=12)
        ctk.CTkButton(look, text='打开旧界面（兼容）', width=160,
                      fg_color='#455a64', hover_color='#37474f',
                      command=self._open_legacy).pack(side='right', padx=12, pady=12)

        appearance = ctk.CTkFrame(tab)
        appearance.pack(fill='x', padx=8, pady=(0, 8))
        self.var_bg_image = ctk.StringVar(value='')
        self.var_bg_darkness = ctk.StringVar(value='40')
        self._field(appearance, '背景图片', self.var_bg_image, 300)
        ctk.CTkButton(appearance, text='选择图片…', width=100,
                      command=self._on_choose_bg_image).pack(side='left', padx=4, pady=2)
        self._field(appearance, '背景变暗 (0-100)', self.var_bg_darkness, 90)

        logfwd = self._section(tab, '日志转发到公屏')
        self.var_logfwd_enabled = ctk.BooleanVar(value=False)
        self.var_logfwd_format = ctk.StringVar(value='&7Log -> &c{log}')
        self.var_logfwd_error = ctk.BooleanVar(value=True)
        self.var_logfwd_warn = ctk.BooleanVar(value=False)
        self._check(logfwd, '启用日志转发（把程序错误/警告发到游戏公屏）',
                    self.var_logfwd_enabled)
        self._field(logfwd, '格式', self.var_logfwd_format, 360)
        self._check(logfwd, '错误 (error)', self.var_logfwd_error)
        self._check(logfwd, '警告 (warn)', self.var_logfwd_warn)

        chat_frame = ctk.CTkFrame(tab)
        chat_frame.pack(fill='x', padx=8, pady=(0, 8))
        ctk.CTkLabel(chat_frame, text='让机器人说话', width=90, anchor='e').pack(
            side='left', padx=(12, 8), pady=12)
        self.var_chat = ctk.StringVar(value='')
        entry = ctk.CTkEntry(chat_frame, textvariable=self.var_chat,
                             placeholder_text='输入要发到游戏公屏的一句话，回车发送')
        entry.pack(side='left', fill='x', expand=True, padx=8, pady=12)
        entry.bind('<Return>', lambda _e: self._on_send_chat())
        ctk.CTkButton(chat_frame, text='发送', width=80,
                      command=self._on_send_chat).pack(side='left', padx=(0, 12), pady=12)

    # ---------------------------- 点歌 ----------------------------
    def _build_song_tab(self, tab) -> None:
        self.var_song_trigger = ctk.StringVar(value='[点歌]')
        self.var_song_stop_word = ctk.StringVar(value='停止')
        self.var_song_reply_enabled = ctk.BooleanVar(value=True)
        self.var_song_post_play_link = ctk.BooleanVar(value=True)
        self.var_song_instant_play = ctk.BooleanVar(value=True)
        self.var_song_private_play = ctk.BooleanVar(value=True)
        self.var_song_mod_url = ctk.StringVar(value='')
        self.var_song_reply_text = ctk.StringVar(value='')
        self.var_song_reply_cooldown = ctk.StringVar(value='20')
        self.var_song_netease_cookie = ctk.StringVar(value='')
        self.var_song_play_text = ctk.StringVar(value='{player} 点了一首 {music}')

        top = ctk.CTkFrame(tab)
        top.pack(fill='x', padx=8, pady=8)
        self.song_now_label = ctk.CTkLabel(top, text='当前没有在放歌', anchor='w',
                                           font=ctk.CTkFont(size=15, weight='bold'))
        self.song_now_label.pack(side='left', padx=12, pady=12)

        line = ctk.CTkFrame(tab)
        line.pack(fill='x', padx=8, pady=(0, 8))
        self.var_song = ctk.StringVar(value='')
        song_entry = ctk.CTkEntry(line, textvariable=self.var_song,
                                  placeholder_text='歌名 / 网易云链接 / 歌曲ID')
        song_entry.pack(side='left', fill='x', expand=True, padx=(12, 8), pady=12)
        song_entry.bind('<Return>', lambda _e: self._on_play_song())
        self.var_speed = ctk.StringVar(value='1.0')
        ctk.CTkOptionMenu(line, values=['0.5', '0.75', '1.0', '1.5', '2.0'],
                          variable=self.var_speed, width=90).pack(side='left', padx=6, pady=12)
        ctk.CTkButton(line, text='点歌', width=84, command=self._on_play_song).pack(
            side='left', padx=6, pady=12)
        ctk.CTkButton(line, text='停止', width=84, fg_color='#b71c1c', hover_color='#7f0000',
                      command=self._on_song_stop).pack(side='left', padx=(6, 12), pady=12)

        line2 = ctk.CTkFrame(tab)
        line2.pack(fill='x', padx=8, pady=(0, 8))
        ctk.CTkButton(line2, text='一起听名单', width=110,
                      command=self._on_listen_list).pack(side='left', padx=12, pady=12)
        ctk.CTkLabel(line2, text='（在游戏里对某个玩家发 点歌触发词+一起听 玩家 就能跟听）',
                     text_color='#90a4ae').pack(side='left', padx=6, pady=12)
        ctk.CTkButton(line2, text='点歌帮助（私聊我）', width=150,
                      command=self._on_song_help).pack(side='right', padx=12, pady=12)

        song_cfg = self._section(tab, '点歌配置（Mod 触发词 / 回复 / 网易云 Cookie / 播放文案）')
        self._field(song_cfg, '触发词', self.var_song_trigger, 140)
        self._field(song_cfg, '停止词', self.var_song_stop_word, 140)
        self._check(song_cfg, '点歌时在公屏回复（提醒没装 Mod 的人）',
                    self.var_song_reply_enabled)
        self._field(song_cfg, 'Mod 下载链接', self.var_song_mod_url, 360)
        self._field(song_cfg, '回复文案（{url}=下载链接）', self.var_song_reply_text, 360)
        self._field(song_cfg, '回复冷却 (秒)', self.var_song_reply_cooldown, 90)
        self._check(song_cfg, '解析后把可播放直链发出去', self.var_song_post_play_link)
        self._field(song_cfg, '网易云 Cookie', self.var_song_netease_cookie, 360, show='*')
        self._field(song_cfg, '播放数据文案', self.var_song_play_text, 360)
        self._check(song_cfg, '新点歌立刻插播', self.var_song_instant_play)
        self._check(song_cfg, '谁点谁听（私聊直链给点歌者）', self.var_song_private_play)

        ctk.CTkLabel(tab, text='机器人播放队列：', anchor='w').pack(fill='x', padx=20, pady=(6, 0))
        self.song_queue_box = ctk.CTkTextbox(tab, height=260)
        self.song_queue_box.pack(fill='both', expand=True, padx=12, pady=8)
        self.song_queue_box.configure(state='disabled')

    # ---------------------------- 工具 ----------------------------
    def _build_tools_tab(self, tab) -> None:
        # ---- 问答（聊天抢答）：题库 quiz.db + 答题记录 ----
        qa = self._section(tab, '问答（聊天抢答）：<触发词>出题 / <触发词>答题记录 / <触发词>答案')
        self.var_qa_enabled = ctk.BooleanVar(value=False)
        self.var_qa_interval = ctk.StringVar(value='360')
        self.var_qa_timeout = ctk.StringVar(value='60')
        self.var_qa_askperday = ctk.StringVar(value='3')
        self.var_qa_threshold = ctk.StringVar(value='0.8')
        self.var_qa_wrong = ctk.StringVar(value='{player} 答案错误')
        self.var_qa_correct = ctk.StringVar(value='【问答】{player} 答对了（答案：{answer}）')
        self.var_qa_timeoutmsg = ctk.StringVar(value='【问答】本题超时，答案是：{answer}')
        self._check(qa, '启用问答（定时出题；玩家可用 <触发词>出题 自主提问）', self.var_qa_enabled)
        self._field(qa, '自动出题间隔(秒)', self.var_qa_interval, 90)
        self._field(qa, '答题超时(秒)', self.var_qa_timeout, 90)
        self._field(qa, '每人每日提问次数(0=不限)', self.var_qa_askperday, 90)
        self._field(qa, '模糊匹配阈值(0-1)', self.var_qa_threshold, 90)
        self.var_qa_wrong_once = ctk.BooleanVar(value=True)
        self._check(qa, '答错同一玩家每题只公屏一次', self.var_qa_wrong_once)
        self._field(qa, '答错文案', self.var_qa_wrong, 360)
        self._field(qa, '答对文案', self.var_qa_correct, 360)
        self._field(qa, '超时文案', self.var_qa_timeoutmsg, 360)
        ctk.CTkLabel(qa, text='答对奖励命令（每行一条，支持 {player}，例如 /pay {player} 100）',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(4, 0))
        self.qa_rewards_box = ctk.CTkTextbox(qa, height=90)
        self.qa_rewards_box.pack(fill='x', padx=12, pady=(2, 6))
        qa_bar = ctk.CTkFrame(qa)
        qa_bar.pack(fill='x', padx=12, pady=(0, 6))
        for text, handler in (('保存问答设置', self._save_qa),
                              ('立即出题', self._on_qa_ask),
                              ('导入题库JSON…', self._on_qa_import),
                              ('导出题库JSON…', self._on_qa_export),
                              ('刷新统计', self._refresh_qa)):
            ctk.CTkButton(qa_bar, text=text, width=130, command=handler).pack(
                side='left', padx=4, pady=4)
        self.qa_info = ctk.CTkLabel(qa, text='题库：-', text_color='#90a4ae', anchor='w')
        self.qa_info.pack(anchor='w', padx=16, pady=(0, 6))
        # ---- 聊天记录网页（/chat）----
        chatlog = self._section(tab, '聊天记录网页（/chat）：服务器消息 + 玩家消息合并显示')
        self.var_chatlog_enabled = ctk.BooleanVar(value=True)
        self.var_chatlog_base = ctk.StringVar(value='')
        self.var_chatlog_keywords = ctk.StringVar(value='')
        self.var_chatlog_only = ctk.BooleanVar(value=False)
        self.var_chatlog_server_keywords = ctk.StringVar(value='')
        self.var_chatlog_server_only = ctk.BooleanVar(value=False)
        self.var_chatlog_upload = ctk.BooleanVar(value=True)
        self.var_chatlog_review = ctk.BooleanVar(value=False)
        self._check(chatlog, '启用聊天记录（按天写入 chat/data/，网页实时查看）', self.var_chatlog_enabled)
        self._field(chatlog, '公网地址（空=本机）', self.var_chatlog_base, 360)
        ctk.CTkLabel(chatlog, text='玩家消息', text_color='#9ecbff').pack(anchor='w', padx=16, pady=(6, 0))
        self._field(chatlog, '玩家消息关键词', self.var_chatlog_keywords, 360)
        self._check(chatlog, '玩家消息：仅记录包含关键词的聊天（不开=全部记录）', self.var_chatlog_only)
        ctk.CTkLabel(chatlog, text='服务器消息', text_color='#7ee787').pack(anchor='w', padx=16, pady=(6, 0))
        self._field(chatlog, '服务器消息关键词', self.var_chatlog_server_keywords, 360)
        self._check(chatlog, '服务器消息：仅记录包含关键词的消息（不开=全部记录）', self.var_chatlog_server_only)
        self._check(chatlog, '允许玩家在网页上传日志补充聊天记录（关闭后网页隐藏上传按钮）',
                    self.var_chatlog_upload)
        self._check(chatlog, '开启上传审核：/chat/studio 通过后才入档（账号密码在 .env）',
                    self.var_chatlog_review)
        chatlog_bar = ctk.CTkFrame(chatlog)
        chatlog_bar.pack(fill='x', padx=12, pady=4)
        ctk.CTkButton(chatlog_bar, text='保存聊天记录设置', width=150,
                      command=self._save_chatlog).pack(side='left', padx=4)
        ctk.CTkButton(chatlog_bar, text='打开聊天记录网页', width=150,
                      command=self._open_chat_page).pack(side='left', padx=4)
        self.chatlog_info = ctk.CTkLabel(chatlog, text='', text_color='#90a4ae', anchor='w')
        self.chatlog_info.pack(anchor='w', padx=16, pady=(0, 6))

    # ------------------------------------------------------------------
    # 问答（杂项页）
    # ------------------------------------------------------------------
        scan = ctk.CTkFrame(tab)
        scan.pack(fill='x', padx=8, pady=8)
        ctk.CTkLabel(scan, text='端口扫描', anchor='w',
                     font=ctk.CTkFont(size=16, weight='bold')).grid(
            row=0, column=0, columnspan=6, padx=12, pady=(10, 2), sticky='w')
        self.var_scan_host = ctk.StringVar(value='')
        self.var_scan_mode = ctk.StringVar(value='常见端口')
        self.var_scan_start = ctk.StringVar(value='25500')
        self.var_scan_end = ctk.StringVar(value='25600')
        ctk.CTkLabel(scan, text='地址', width=50, anchor='e').grid(
            row=1, column=0, padx=(12, 6), pady=6, sticky='e')
        ctk.CTkEntry(scan, textvariable=self.var_scan_host, width=240,
                     placeholder_text='域名或 IP（空=用设置里的地址）').grid(
            row=1, column=1, padx=6, pady=6, sticky='w')
        ctk.CTkOptionMenu(scan, values=['常见端口', '自定义范围', '全端口(慢)'],
                          variable=self.var_scan_mode, width=120).grid(
            row=1, column=2, padx=6, pady=6, sticky='w')
        ctk.CTkEntry(scan, textvariable=self.var_scan_start, width=90).grid(
            row=1, column=3, padx=4, pady=6, sticky='w')
        ctk.CTkEntry(scan, textvariable=self.var_scan_end, width=90).grid(
            row=1, column=4, padx=4, pady=6, sticky='w')
        ctk.CTkButton(scan, text='开始扫描', width=100, command=self._on_scan).grid(
            row=1, column=5, padx=(6, 12), pady=6, sticky='w')
        self.scan_status = ctk.CTkLabel(scan, text='', anchor='w', text_color='#90a4ae')
        self.scan_status.grid(row=2, column=0, columnspan=6, padx=12, pady=(0, 4), sticky='w')
        self.scan_box = ctk.CTkTextbox(scan, height=190, font=ctk.CTkFont(family='Consolas', size=12))
        self.scan_box.grid(row=3, column=0, columnspan=6, padx=12, pady=(0, 8), sticky='ew')
        self.scan_box.configure(state='disabled')
        buttons = ctk.CTkFrame(scan)
        buttons.grid(row=4, column=0, columnspan=6, padx=12, pady=(0, 10), sticky='w')
        ctk.CTkButton(buttons, text='把扫到的 MC 端口填到设置里', width=230,
                      command=self._apply_scanned_port).pack(side='left', padx=(0, 8))
        ctk.CTkButton(buttons, text='停止扫描', width=100, fg_color='#5c6bc0',
                      command=self._stop_scan).pack(side='left')

        extra = ctk.CTkFrame(tab)
        extra.pack(fill='x', padx=8, pady=8)
        ctk.CTkLabel(extra, text='常用指令（发给机器人，走 AI 提示词）',
                     font=ctk.CTkFont(size=15, weight='bold')).pack(anchor='w', padx=12, pady=(10, 4))
        row = ctk.CTkFrame(extra)
        row.pack(fill='x', padx=8, pady=4)
        for text, handler in (
            ('视频推荐', self._on_video),
            ('今日幸运值', self._on_lucky),
            ('签到', self._on_checkin),
            ('谁在听歌', self._on_listen_list),
        ):
            ctk.CTkButton(row, text=text, width=110, command=handler).pack(
                side='left', padx=6, pady=6)
        mass = ctk.CTkFrame(extra)
        mass.pack(fill='x', padx=8, pady=(4, 6))
        self.var_mass = ctk.StringVar(value='')
        ctk.CTkEntry(mass, textvariable=self.var_mass,
                     placeholder_text='群发命令（{player} 会替换成玩家名）').pack(
            side='left', fill='x', expand=True, padx=(6, 8), pady=6)
        ctk.CTkButton(mass, text='群发命令', width=96, command=self._on_mass).pack(
            side='left', padx=(0, 6), pady=6)

        # ---- 杂项：视频推荐 / 幸运值 / 签到 / 小票机 ----
        self.var_misc_video_enabled = ctk.BooleanVar(value=True)
        self.var_misc_video_source = ctk.StringVar(value='番剧追番榜')
        self.var_misc_video_count = ctk.StringVar(value='3')
        self.var_misc_video_cooldown = ctk.StringVar(value='30')
        self.var_misc_video_title = ctk.StringVar(value='【视频推荐】{player} 点的{source}前 {count} 条：')
        self.var_misc_video_item = ctk.StringVar(value='{index}. {title} {owner} {link}')
        self.var_misc_video_cool = ctk.StringVar(value='【视频推荐】刚推过啦，{wait} 秒后再来（会换一批新的）')
        self.var_misc_video_fail = ctk.StringVar(value='【视频推荐】B 站接口暂时抽风了，稍等一下再试~')
        self.var_misc_bili_cookie = ctk.StringVar(value='')
        self.var_misc_bili_fav_id = ctk.StringVar(value='0')
        self.var_misc_bili_fav_name = ctk.StringVar(value='')
        self.var_misc_luck_enabled = ctk.BooleanVar(value=True)
        self.var_misc_luck_max = ctk.StringVar(value='100')
        self.var_misc_luck_text = ctk.StringVar(
            value='【今日幸运值】{player}：{value}/{max} — {comment}（明天 0 点刷新）')
        self.var_misc_checkin_enabled = ctk.BooleanVar(value=True)
        self.var_misc_checkin_money_min = ctk.StringVar(value='100')
        self.var_misc_checkin_money_max = ctk.StringVar(value='300')
        self.var_misc_checkin_streak_bonus = ctk.StringVar(value='0')
        self.var_misc_checkin_item = ctk.StringVar(value='')
        self.var_misc_checkin_item_count = ctk.StringVar(value='1')
        self.var_misc_checkin_money_cmd = ctk.StringVar(value='eco give {player} {value}')
        self.var_misc_checkin_item_cmd = ctk.StringVar(value='give {player} {item} {count}')
        self.var_misc_checkin_text = ctk.StringVar(value='')
        self.var_misc_checkin_repeat = ctk.StringVar(value='')
        self.var_misc_checkin_off = ctk.StringVar(value='')
        self.var_misc_checkin_aff_boost = ctk.StringVar(value='100')
        self.var_aff_enabled = ctk.BooleanVar(value=True)
        self.var_aff_max = ctk.StringVar(value='1000')
        self.var_aff_chat_min = ctk.StringVar(value='1')
        self.var_aff_chat_max = ctk.StringVar(value='3')
        self.var_aff_chat_cool = ctk.StringVar(value='300')
        self.var_aff_song_gain = ctk.StringVar(value='2')
        self.var_aff_video_gain = ctk.StringVar(value='2')
        self.var_aff_video_cool = ctk.StringVar(value='60')
        self.var_aff_daily_gain = ctk.StringVar(value='1')
        self.var_aff_tier_count = ctk.StringVar(value='0')
        self.var_misc_qqbind_enabled = ctk.BooleanVar(value=True)
        self.var_misc_qqbind_unbind_cool = ctk.StringVar(value='10')
        self.var_misc_qqbind_change_cool = ctk.StringVar(value='120')
        self.var_misc_qqbind_points_min = ctk.StringVar(value='10')
        self.var_misc_qqbind_points_max = ctk.StringVar(value='20')
        self.var_misc_qqbind_rate = ctk.StringVar(value='1')
        self.var_misc_qqbind_exchange_cmd = ctk.StringVar(value='pay {player} {value}')
        self.var_misc_qqbind_bind_ok = ctk.StringVar(value='')
        self.var_misc_qqbind_unbind_ok = ctk.StringVar(value='')
        self.var_misc_qqbind_change_ok = ctk.StringVar(value='')
        self.var_misc_qqbind_not_bound = ctk.StringVar(value='')
        self.var_misc_qqbind_checkin_points = ctk.StringVar(value='')
        self.var_misc_qqbind_points_text = ctk.StringVar(value='')
        self.var_misc_qqbind_exchange_text = ctk.StringVar(value='')
        self.var_misc_qqbind_off_text = ctk.StringVar(value='')
        self.var_misc_qqbind_checkin_broadcast = ctk.StringVar(value='')
        self.var_misc_qqbind_exchange_broadcast = ctk.StringVar(value='')
        self.var_misc_ach_enabled = ctk.BooleanVar(value=True)
        self.var_misc_ach_task = ctk.StringVar(value='500')
        self.var_misc_ach_goal = ctk.StringVar(value='1000')
        self.var_misc_ach_challenge = ctk.StringVar(value='1500')
        self.var_misc_ach_cmd = ctk.StringVar(value='')
        self.var_misc_ach_text = ctk.StringVar(value='')
        self.var_misc_tip_enabled = ctk.BooleanVar(value=True)
        self.var_misc_tip_text = ctk.StringVar(value='')
        self.var_misc_makeup_price = ctk.StringVar(value='20')
        self.var_misc_double_p1 = ctk.StringVar(value='50')
        self.var_misc_double_p3 = ctk.StringVar(value='100')
        self.var_misc_double_p5 = ctk.StringVar(value='188')
        self.var_misc_time_enabled = ctk.BooleanVar(value=True)
        self.var_misc_time_slots = ctk.StringVar(value='')
        self.var_misc_help_link = ctk.StringVar(value='')
        self.var_misc_help_link_text = ctk.StringVar(value='')
        self.var_fortune_enabled = ctk.BooleanVar(value=True)
        self.var_fortune_title = ctk.StringVar(value='【今日运势】{player}：{level}')
        self.var_fortune_yi = ctk.StringVar(value='宜-')
        self.var_fortune_ji = ctk.StringVar(value='忌-')
        self.var_mass_gap = ctk.StringVar(value='0.5')
        self.var_misc_mass_skipself = ctk.BooleanVar(value=True)
        self.var_receipt_enabled = ctk.BooleanVar(value=False)
        self.var_receipt_printer = ctk.StringVar(value='')
        self.var_receipt_paper = ctk.StringVar(value='58')
        self.var_receipt_maxper = ctk.StringVar(value='20')
        self.var_misc_mcprint_ignore_cmd = ctk.BooleanVar(value=True)
        self.var_receipt_dryrun = ctk.BooleanVar(value=False)

        misc = self._section(tab, '杂项：视频推荐 / 幸运值 / 签到 / 小票机')
        row = ctk.CTkFrame(misc)
        row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(row, text='视频来源', width=96, anchor='e').pack(side='left')
        ctk.CTkOptionMenu(row, values=['番剧追番榜', 'B 站首页推荐', 'B 站首页热门',
                                       'B 站排行榜', 'B 站收藏夹'],
                          variable=self.var_misc_video_source, width=150).pack(
            side='left', padx=8, pady=2)
        self._check(misc, '启用视频推荐', self.var_misc_video_enabled)
        self._field(misc, '每次推荐条数', self.var_misc_video_count, 90)
        self._field(misc, '推荐冷却 (秒)', self.var_misc_video_cooldown, 90)
        self._field(misc, '推荐标题文案', self.var_misc_video_title, 380)
        self._field(misc, '推荐条目文案', self.var_misc_video_item, 380)
        self._field(misc, '推荐冷却文案', self.var_misc_video_cool, 380)
        self._field(misc, '推荐失败文案', self.var_misc_video_fail, 380)
        self._field(misc, 'B 站 Cookie', self.var_misc_bili_cookie, 380, show='*')
        self._field(misc, '收藏夹 media_id', self.var_misc_bili_fav_id, 140)
        self._field(misc, '收藏夹名称/备注', self.var_misc_bili_fav_name, 240)
        self._check(misc, '启用今日幸运值', self.var_misc_luck_enabled)
        self._field(misc, '幸运值上限', self.var_misc_luck_max, 90)
        self._field(misc, '幸运值文案', self.var_misc_luck_text, 380)
        ctk.CTkLabel(misc, text='— 好感度（[提示词]好感度 查询；上限决定每日签到奖励档位）—',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(8, 0))
        self._check(misc, '开启好感度', self.var_aff_enabled)
        self._field(misc, '好感度上限', self.var_aff_max, 90)
        self._field(misc, '聊天加分下限', self.var_aff_chat_min, 90)
        self._field(misc, '聊天加分上限', self.var_aff_chat_max, 90)
        self._field(misc, '聊天加分冷却(秒)', self.var_aff_chat_cool, 90)
        self._field(misc, '点歌加分', self.var_aff_song_gain, 90)
        self._field(misc, '视频推荐加分', self.var_aff_video_gain, 90)
        self._field(misc, '视频加分冷却(秒)', self.var_aff_video_cool, 90)
        self._field(misc, '每日首次额外加分', self.var_aff_daily_gain, 90)
        self._field(misc, '签到档位数(0自动)', self.var_aff_tier_count, 90)
        self._field(misc, '签到最高档加成(%)', self.var_misc_checkin_aff_boost, 90)
        self._check(misc, '启用每日签到', self.var_misc_checkin_enabled)
        self._field(misc, '签到金币下限', self.var_misc_checkin_money_min, 90)
        self._field(misc, '签到金币上限', self.var_misc_checkin_money_max, 90)
        self._field(misc, '连签加成', self.var_misc_checkin_streak_bonus, 90)
        self._field(misc, '签到物品', self.var_misc_checkin_item, 180)
        self._field(misc, '签到物品数量', self.var_misc_checkin_item_count, 90)
        self._field(misc, '金币发放命令', self.var_misc_checkin_money_cmd, 360)
        self._field(misc, '物品发放命令', self.var_misc_checkin_item_cmd, 360)
        self._field(misc, '签到成功文案', self.var_misc_checkin_text, 380)
        self._field(misc, '重复签到文案', self.var_misc_checkin_repeat, 380)
        self._field(misc, '签到关闭文案', self.var_misc_checkin_off, 380)
        self._check(misc, '签到附带今日运势', self.var_fortune_enabled)
        self._field(misc, '运势开头语', self.var_fortune_title, 380)
        self._field(misc, '宜开头语', self.var_fortune_yi, 90)
        self._field(misc, '凶开头语', self.var_fortune_ji, 90)
        ctk.CTkLabel(misc, text='— QQ 群绑定游戏账号 / 群签到 / 活跃积分（触发词用「QQ 转述」页）—',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(8, 0))
        self._check(misc, '开启 QQ 群绑定 / 群签到 / 活跃积分', self.var_misc_qqbind_enabled)
        self._field(misc, '解绑冷却(分)', self.var_misc_qqbind_unbind_cool, 90)
        self._field(misc, '换绑冷却(分)', self.var_misc_qqbind_change_cool, 90)
        self._field(misc, '签到积分下限', self.var_misc_qqbind_points_min, 90)
        self._field(misc, '签到积分上限', self.var_misc_qqbind_points_max, 90)
        self._field(misc, '积分兑1币', self.var_misc_qqbind_rate, 90)
        self._field(misc, '兑换发币命令', self.var_misc_qqbind_exchange_cmd, 360)
        self._field(misc, '绑定成功文案', self.var_misc_qqbind_bind_ok, 380)
        self._field(misc, '解绑成功文案', self.var_misc_qqbind_unbind_ok, 380)
        self._field(misc, '换绑成功文案', self.var_misc_qqbind_change_ok, 380)
        self._field(misc, '未绑定提示', self.var_misc_qqbind_not_bound, 380)
        self._field(misc, '签到积分文案', self.var_misc_qqbind_checkin_points, 380)
        self._field(misc, '积分查询文案', self.var_misc_qqbind_points_text, 380)
        self._field(misc, '兑换成功文案', self.var_misc_qqbind_exchange_text, 380)
        self._field(misc, '功能关闭文案', self.var_misc_qqbind_off_text, 380)
        self._field(misc, '签到公屏喊话', self.var_misc_qqbind_checkin_broadcast, 380)
        self._field(misc, '兑换公屏喊话', self.var_misc_qqbind_exchange_broadcast, 380)
        ctk.CTkLabel(misc, text='— 成就奖励 / 打赏 / 补签卡·翻倍卡 / 签到时段加成（v0.4.5）—',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(8, 0))
        self._check(misc, '开启成就达成奖励（真实进度事件触发）', self.var_misc_ach_enabled)
        self._field(misc, '普通进度奖励金币', self.var_misc_ach_task, 90)
        self._field(misc, '目标进度奖励金币', self.var_misc_ach_goal, 90)
        self._field(misc, '挑战进度奖励金币', self.var_misc_ach_challenge, 90)
        self._field(misc, '成就发金币命令', self.var_misc_ach_cmd, 360)
        self._field(misc, '成就播报文案', self.var_misc_ach_text, 380)
        self._check(misc, '开启游戏内打赏（[Bot]打赏 <QQ号> <活跃积分>）', self.var_misc_tip_enabled)
        self._field(misc, '打赏公屏文案', self.var_misc_tip_text, 380)
        self._field(misc, '补签卡价格(活跃积分)', self.var_misc_makeup_price, 90)
        self._field(misc, '翻倍卡1次(活跃积分)', self.var_misc_double_p1, 90)
        self._field(misc, '翻倍卡3次(活跃积分)', self.var_misc_double_p3, 90)
        self._field(misc, '翻倍卡5次(活跃积分)', self.var_misc_double_p5, 90)
        self._check(misc, '开启签到时段加成（24H，按签到时刻）', self.var_misc_time_enabled)
        self._field(misc, '签到时段加成格式', self.var_misc_time_slots, 380)
        ctk.CTkLabel(misc, text='— 游戏内 Help 链接（[Bot]Help / [提示词]帮助）—',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(8, 0))
        self._field(misc, 'Help 链接', self.var_misc_help_link, 380)
        self._field(misc, 'Help 文案', self.var_misc_help_link_text, 380)
        self._field(misc, '群发间隔 (秒)', self.var_mass_gap, 90)
        self._check(misc, '群发时跳过机器人自己', self.var_misc_mass_skipself)
        ctk.CTkLabel(misc, text='— Minecraft 聊天小票机（ESC/POS）—',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(8, 0))
        self._check(misc, '打印玩家聊天到小票机', self.var_receipt_enabled)
        self._field(misc, '打印机名', self.var_receipt_printer, 240)
        self._field(misc, '纸宽 (58/80)', self.var_receipt_paper, 90)
        self._check(misc, '小票机忽略命令消息', self.var_misc_mcprint_ignore_cmd)
        self._field(misc, '每分钟上限', self.var_receipt_maxper, 90)
        self._check(misc, '仅生成预览不真打印（dry-run）', self.var_receipt_dryrun)

        # ---- 数据存储：本地 SQLite / 网络 MySQL ----
        self.var_storage_mode = ctk.StringVar(value='local')
        self.var_storage_host = ctk.StringVar(value='127.0.0.1')
        self.var_storage_port = ctk.StringVar(value='3306')
        self.var_storage_user = ctk.StringVar(value='root')
        self.var_storage_password = ctk.StringVar(value='')
        self.var_storage_database = ctk.StringVar(value='aafm')
        self.var_storage_charset = ctk.StringVar(value='utf8mb4')
        store = self._section(tab, '数据存储（默认本地 .db；切 MySQL 自动建库建表，重启生效）')
        mode_row = ctk.CTkFrame(store)
        mode_row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(mode_row, text='存储位置', width=96, anchor='e').pack(side='left')
        ctk.CTkRadioButton(mode_row, text='本地 SQLite（默认）', value='local',
                           variable=self.var_storage_mode,
                           command=self._on_storage_mode).pack(side='left', padx=8, pady=2)
        ctk.CTkRadioButton(mode_row, text='网络 MySQL', value='mysql',
                           variable=self.var_storage_mode,
                           command=self._on_storage_mode).pack(side='left', padx=8, pady=2)
        self._field(store, '主机', self.var_storage_host, 260)
        self._field(store, '端口', self.var_storage_port, 90)
        self._field(store, '用户名', self.var_storage_user, 180)
        self._field(store, '密码', self.var_storage_password, 180, show='*')
        self._field(store, '数据库名', self.var_storage_database, 180)
        self._field(store, '字符集', self.var_storage_charset, 90)
        btn_row = ctk.CTkFrame(store)
        btn_row.pack(fill='x', padx=12, pady=(4, 2))
        ctk.CTkLabel(btn_row, text='', width=96).pack(side='left')
        ctk.CTkButton(btn_row, text='测试连接', width=100,
                      command=self._on_storage_test).pack(side='left', padx=8)
        self.var_storage_status = ctk.StringVar(value='')
        ctk.CTkLabel(store, textvariable=self.var_storage_status,
                     text_color='#90a4ae', anchor='w').pack(anchor='w', padx=16, pady=(0, 2))
        ctk.CTkLabel(store, text='首次连上且远端表为空时，会把本地 data.db / daily.db / quiz.db '
                                 '的数据导入一次（本地文件保留）；连不上会自动回退本地并在日志提示。',
                     text_color='#90a4ae', anchor='w', justify='left').pack(
            anchor='w', padx=16, pady=(0, 8))


    def _storage_vars_to_config(self):
        from .config import StorageConfig
        st = StorageConfig()
        st.mode = (self.var_storage_mode.get() or 'local').strip().lower()
        st.mysqlHost = (self.var_storage_host.get() or '').strip()
        st.mysqlPort = self._as_int(self.var_storage_port, 3306)
        st.mysqlUser = (self.var_storage_user.get() or '').strip()
        st.mysqlPassword = self.var_storage_password.get() or ''
        st.mysqlDatabase = (self.var_storage_database.get() or '').strip()
        st.mysqlCharset = (self.var_storage_charset.get() or '').strip()
        st.validate()
        return st

    def _on_storage_mode(self) -> None:
        if (self.var_storage_mode.get() or 'local') == 'mysql':
            self.var_storage_status.set('填好下面几项后点「测试连接」；保存并重启后生效。')
        else:
            self.var_storage_status.set('使用本地 SQLite，无需连接。')

    def _on_storage_test(self) -> None:
        from . import dbbackend
        st = self._storage_vars_to_config()
        if st.mode != 'mysql':
            self.var_storage_status.set('本地 SQLite 模式，不需要连接。')
            return
        self.var_storage_status.set('正在连接…')

        def work() -> None:
            try:
                dbbackend.probe(st)
            except Exception as e:  # noqa: BLE001
                message = '❌ ' + str(e)
            else:
                message = '✅ 连接成功（库/表会在启动时自动创建）'
            self.root.after(0, lambda m=message: self.var_storage_status.set(m))

        threading.Thread(target=work, daemon=True).start()

    def _refresh_storage(self) -> None:
        st = getattr(self.controller.config, 'storage', None)
        if st is None:
            return
        self.var_storage_mode.set('mysql' if str(getattr(st, 'mode', 'local')) == 'mysql'
                                  else 'local')
        self.var_storage_host.set(getattr(st, 'mysqlHost', '127.0.0.1'))
        self.var_storage_port.set(str(getattr(st, 'mysqlPort', 3306)))
        self.var_storage_user.set(getattr(st, 'mysqlUser', 'root'))
        self.var_storage_password.set(getattr(st, 'mysqlPassword', ''))
        self.var_storage_database.set(getattr(st, 'mysqlDatabase', 'aafm'))
        self.var_storage_charset.set(getattr(st, 'mysqlCharset', 'utf8mb4'))
        self._on_storage_mode()


    def _save_qa(self) -> None:
        cfg = self.controller.config
        qa = cfg.qa
        qa.enabled = bool(self.var_qa_enabled.get())
        qa.intervalSeconds = self._as_int(self.var_qa_interval, 360)
        qa.timeoutSeconds = self._as_int(self.var_qa_timeout, 60)
        qa.askPerDay = self._as_int(self.var_qa_askperday, 3)
        qa.fuzzyThreshold = self._as_float(self.var_qa_threshold, 0.8)
        qa.wrongPublicOnce = bool(self.var_qa_wrong_once.get())
        qa.wrongMessage = self.var_qa_wrong.get()
        qa.correctMessage = self.var_qa_correct.get()
        qa.timeoutMessage = self.var_qa_timeoutmsg.get()
        qa.rewards = [line.strip() for line in
                      (self.qa_rewards_box.get('1.0', 'end') or '').splitlines()
                      if line.strip()]
        qa.validate()
        cfg.validate()
        cfg.save()
        self._refresh_qa()
        self._append_log('问答设置已保存。', 'info')

    def _save_chatlog(self) -> None:
        cfg = self.controller.config
        cl = cfg.chatlog
        cl.enabled = bool(self.var_chatlog_enabled.get())
        cl.publicBase = (self.var_chatlog_base.get() or '').strip()
        cl.playerKeywords = [x.strip() for x in re.split(r'[,，\s]+',
                                                      self.var_chatlog_keywords.get() or '') if x.strip()]
        cl.playerKeywordOnly = bool(self.var_chatlog_only.get())
        cl.serverKeywords = [x.strip() for x in re.split(r'[,，\s]+',
                                                      self.var_chatlog_server_keywords.get() or '') if x.strip()]
        cl.serverKeywordOnly = bool(self.var_chatlog_server_only.get())
        cl.allowUpload = bool(self.var_chatlog_upload.get())
        cl.reviewUpload = bool(self.var_chatlog_review.get())
        # 兼容旧字段
        cl.keywords = list(cl.playerKeywords)
        cl.keywordOnly = cl.playerKeywordOnly
        cl.validate()
        cfg.save()
        self._refresh_chatlog_info()
        self._append_log('聊天记录设置已保存。', 'info')

    def _open_chat_page(self) -> None:
        import webbrowser
        webbrowser.open(self.controller.chat_page_url())

    def _refresh_chatlog_info(self) -> None:
        try:
            stats = self.controller.chat_log.stats()
            url = self.controller.chat_page_url()
            self.chatlog_info.configure(
                text='已记录 %d 条（玩家 %d 人）｜ %s ｜ 数据：%s'
                     % (stats['entries'], stats['players'], url, stats['dir']))
        except Exception:  # noqa: BLE001
            pass

    def _on_qa_ask(self) -> None:
        status = self.controller.quiz.ask_public(manual=True)
        self._append_log('问答出题：' + status, 'info' if status == 'ok' else 'warn')
        self._refresh_qa()

    def _on_qa_import(self) -> None:
        path = filedialog.askopenfilename(title='导入题库 JSON',
                                          filetypes=[('JSON', '*.json'), ('所有文件', '*.*')])
        if not path:
            return
        try:
            added = self.controller.quiz_store.import_json(Path(path))
            self._append_log('题库已导入 %d 题。' % added, 'info')
            self._refresh_qa()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '导入失败：\n' + str(exc))

    def _on_qa_export(self) -> None:
        path = filedialog.asksaveasfilename(title='导出题库 JSON', defaultextension='.json',
                                            filetypes=[('JSON', '*.json')])
        if not path:
            return
        try:
            count = self.controller.quiz_store.export_json(Path(path))
            self._append_log('题库已导出 %d 题：%s' % (count, path), 'info')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '导出失败：\n' + str(exc))

    def _refresh_qa(self) -> None:
        try:
            count = self.controller.quiz_store.count()
            current = self.controller.quiz.current
            title = current.get('q') if current else '（当前没有题目）'
            self.qa_info.configure(text='题库：%d 题 ｜ 当前：%s' % (count, title))
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------- 日志 ----------------------------
    def _build_log_tab(self, tab) -> None:
        bar = ctk.CTkFrame(tab)
        bar.pack(fill='x', padx=8, pady=(8, 0))
        ctk.CTkButton(bar, text='清空日志', width=100,
                      command=self._clear_log).pack(side='left', padx=8, pady=8)
        ctk.CTkLabel(bar, text='（日志会按天自动保存到 logs/）', text_color='#90a4ae').pack(
            side='left', padx=4, pady=8)
        self.log_box = ctk.CTkTextbox(tab, font=ctk.CTkFont(family='Consolas', size=12))
        self.log_box.pack(fill='both', expand=True, padx=12, pady=8)
        self.log_box.configure(state='disabled')
        send = ctk.CTkFrame(tab)
        send.pack(fill='x', padx=8, pady=(0, 8))
        self.var_chat2 = ctk.StringVar(value='')
        entry = ctk.CTkEntry(send, textvariable=self.var_chat2, placeholder_text='发到游戏公屏')
        entry.pack(side='left', fill='x', expand=True, padx=(12, 8), pady=10)
        entry.bind('<Return>', lambda _e: self._on_send_chat(self.var_chat2))
        ctk.CTkButton(send, text='发送', width=84,
                      command=lambda: self._on_send_chat(self.var_chat2)).pack(
            side='left', padx=(0, 12), pady=10)

    # ---------------------------- 关于 ----------------------------
    def _build_about_tab(self, tab) -> None:
        frame = ctk.CTkFrame(tab)
        frame.pack(fill='both', expand=True, padx=8, pady=8)
        ctk.CTkLabel(frame, text=APP_TITLE + ' ' + VERSION, anchor='w',
                     font=ctk.CTkFont(size=20, weight='bold')).pack(
            anchor='w', padx=16, pady=(16, 4))
        ctk.CTkLabel(frame, text='无客户端的 Minecraft AI 玩家 + 游戏内点歌 Mod + QQ 转述',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(0, 16))
        ctk.CTkButton(frame, text='支持与工单  ' + links.SUPPORT_URL, width=420,
                      command=lambda: self._open_link(links.SUPPORT_URL)).pack(
            anchor='w', padx=16, pady=6)
        ctk.CTkButton(frame, text='开发者博客  ' + links.BLOG_URL, width=420,
                      fg_color='#5c6bc0', hover_color='#3f51b5',
                      command=lambda: self._open_link(links.BLOG_URL)).pack(
            anchor='w', padx=16, pady=6)
        ctk.CTkButton(frame, text='GitHub 仓库', width=420,
                      fg_color='#37474f', hover_color='#263238',
                      command=lambda: self._open_link(links.REPO_URL)).pack(
            anchor='w', padx=16, pady=6)
        ctk.CTkLabel(frame, text=('新界面已包含全部功能（AI/玩家配置、文档转书、玩家资料库、QQ 转述、重连踢出、端口扫描等）；'
                                  '旧 tkinter 界面仍可用 python main.py --legacy 打开，两边共用同一份 data.db 数据。'),
                     justify='left', text_color='#78909c').pack(anchor='w', padx=16, pady=(20, 16))

    # ------------------------------------------------------------------
    # 通用小工具
    # ------------------------------------------------------------------
    def _section(self, parent, title: str):
        frame = ctk.CTkFrame(parent)
        frame.pack(fill='x', padx=8, pady=6)
        ctk.CTkLabel(frame, text=title, anchor='w',
                     font=ctk.CTkFont(size=14, weight='bold')).pack(
            anchor='w', padx=12, pady=(8, 2))
        return frame

    def _field(self, parent, label: str, var, width: int = 260, show=None):
        row = ctk.CTkFrame(parent)
        row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(row, text=label, width=96, anchor='e').pack(side='left')
        ctk.CTkEntry(row, textvariable=var, width=width, show=show).pack(
            side='left', padx=8, pady=2)
        return row

    def _check(self, parent, text: str, var, command=None):
        box = ctk.CTkCheckBox(parent, text=text, variable=var, command=command)
        box.pack(anchor='w', padx=14, pady=3)
        return box

    def _save_all(self, message: str = '设置已保存。') -> None:
        if self._gather_config():
            self._append_log(message)

    # ------------------------------------------------------------------
    # 扩展功能（v0.4.3）
    # ------------------------------------------------------------------
    def _build_features_tab(self, tab) -> None:
        from . import features as features_mod
        self._feature_vars: Dict[str, Any] = {}
        self._feature_dialog = None
        self._feature_progress_label = None
        self._feature_dialog_ctrl: Dict[str, Any] = {}
        tip = ctk.CTkLabel(
            tab,
            text='每个功能前面的勾就是总开关（切换即时生效并写入 config.json）；'
                 '点「配置」打开该功能的详细设置。投影打印在「配置」里开始 / 暂停 / 继续 / 停止。',
            anchor='w', justify='left', text_color='#90a4ae', wraplength=820)
        tip.pack(anchor='w', padx=14, pady=(8, 4))
        for group, defs in features_mod.groups():
            frame = self._section(tab, group)
            for fdef in defs:
                row = ctk.CTkFrame(frame, fg_color='transparent')
                row.pack(fill='x', padx=12, pady=2)
                var = ctk.BooleanVar(value=self.controller.config.features.enabled(fdef.id))
                self._feature_vars[fdef.id] = var
                ctk.CTkCheckBox(row, text=fdef.name, variable=var, width=230,
                                command=lambda fid=fdef.id: self._on_feature_toggle(fid)
                                ).pack(side='left', padx=(0, 6))
                ctk.CTkButton(row, text='配置', width=58, height=26,
                              command=lambda fid=fdef.id: self._open_feature_dialog(fid)
                              ).pack(side='right', padx=(8, 0))
                ctk.CTkLabel(row, text=fdef.desc, anchor='w', justify='left',
                             text_color='#90a4ae', wraplength=480).pack(side='left', padx=(6, 0))

    def _sync_feature_vars(self) -> None:
        vars_ = getattr(self, '_feature_vars', None)
        if not vars_:
            return
        feats = self.controller.config.features
        for fid, var in vars_.items():
            try:
                var.set(bool(feats.enabled(fid)))
            except Exception:  # noqa: BLE001
                pass

    def _gather_features_config(self, cfg) -> None:
        vars_ = getattr(self, '_feature_vars', None)
        if not vars_:
            return
        for fid, var in vars_.items():
            raw = cfg.features.values.get(fid)
            cur = bool(raw.get('enabled')) if isinstance(raw, dict) else False
            want = bool(var.get())
            if want != cur:
                cfg.features.set_enabled(fid, want)

    def _on_feature_toggle(self, fid: str) -> None:
        var = getattr(self, '_feature_vars', {}).get(fid)
        if var is None:
            return
        enabled = bool(var.get())
        try:
            self.controller.set_feature_enabled(fid, enabled)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '保存失败：%s' % exc)
            return
        self._append_log('[扩展功能] %s 已%s' % (fid, '开启' if enabled else '关闭'), 'info')

    def _open_feature_dialog(self, fid: str) -> None:
        from . import features as features_mod
        fdef = features_mod.feature_by_id(fid)
        if fdef is None:
            return
        old = getattr(self, '_feature_dialog', None)
        if old is not None:
            try:
                old.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._feature_dialog = None
        values = self.controller.config.features.get(fid)
        win = ctk.CTkToplevel(self.root)
        win.title('配置 - ' + fdef.name)
        win.geometry('780x600')
        self._feature_dialog = win
        self._feature_dialog_fid = fid
        self._feature_dialog_ctrl = {}
        self._feature_progress_label = None
        win.protocol('WM_DELETE_WINDOW', self._close_feature_dialog)

        sc = ctk.CTkScrollableFrame(win)
        sc.pack(fill='both', expand=True, padx=8, pady=(8, 0))
        ctk.CTkLabel(sc, text=fdef.desc, anchor='w', justify='left', wraplength=700).pack(
            anchor='w', padx=8, pady=(6, 4))
        if fdef.chat:
            ctk.CTkLabel(sc, text='聊天命令：' + fdef.chat, anchor='w', justify='left',
                         text_color='#4fc3f7', wraplength=700).pack(
                anchor='w', padx=8, pady=(0, 8))
        for p in fdef.params:
            row = ctk.CTkFrame(sc, fg_color='transparent')
            row.pack(fill='x', padx=8, pady=3)
            ctk.CTkLabel(row, text=p.label, width=240, anchor='w').pack(side='left')
            val = values.get(p.key, p.default)
            if p.kind == 'bool':
                var = ctk.BooleanVar(value=bool(val))
                ctk.CTkCheckBox(row, text='', variable=var, width=24).pack(side='left', padx=4)
            elif p.kind == 'choice':
                var = ctk.StringVar(value=str(val))
                ctk.CTkOptionMenu(row, values=list(p.choices or ()), variable=var,
                                  width=190).pack(side='left', padx=4)
            else:
                if p.kind == 'int' and isinstance(val, float) and float(val).is_integer():
                    text = str(int(val))
                else:
                    text = '' if val is None else str(val)
                var = ctk.StringVar(value=text)
                ctk.CTkEntry(row, textvariable=var, width=360).pack(side='left', padx=4)
                if p.kind == 'file':
                    ctk.CTkButton(row, text='浏览…', width=64, height=28,
                                  command=lambda v=var: self._browse_feature_file(v)
                                  ).pack(side='left', padx=4)
            self._feature_dialog_ctrl[p.key] = (p, var)
            if p.hint:
                ctk.CTkLabel(sc, text=p.hint, anchor='w', justify='left',
                             text_color='#78909c', wraplength=700).pack(
                    anchor='w', padx=(24, 8), pady=(0, 2))

        bar = ctk.CTkFrame(win, fg_color='transparent')
        bar.pack(fill='x', padx=8, pady=8)
        ctk.CTkButton(bar, text='保存', width=72,
                      command=lambda: self._save_feature_dialog(True)).pack(side='left', padx=3)
        ctk.CTkButton(bar, text='恢复默认', width=82,
                      command=self._reset_feature_dialog).pack(side='left', padx=3)
        if fid == 'printer':
            ctk.CTkButton(bar, text='开始打印', width=82,
                          command=self._start_printer_from_dialog).pack(side='left', padx=(18, 3))
            ctk.CTkButton(bar, text='暂停', width=56,
                          command=lambda: self.controller.printer_control('pause')
                          ).pack(side='left', padx=3)
            ctk.CTkButton(bar, text='继续', width=56,
                          command=lambda: self.controller.printer_control('resume')
                          ).pack(side='left', padx=3)
            ctk.CTkButton(bar, text='停止', width=56,
                          command=lambda: self.controller.printer_control('stop')
                          ).pack(side='left', padx=3)
        ctk.CTkButton(bar, text='关闭', width=64,
                      command=self._close_feature_dialog).pack(side='right', padx=3)
        if fid == 'printer':
            lbl = ctk.CTkLabel(win, text='进度：空闲', anchor='w', text_color='#4fc3f7')
            lbl.pack(anchor='w', padx=14, pady=(0, 8))
            self._feature_progress_label = lbl
            last = getattr(self.controller, '_printer_last_progress', None)
            if last:
                self._update_printer_progress(last)

    def _browse_feature_file(self, var) -> None:
        path = filedialog.askopenfilename(
            title='选择投影文件（.litematic）',
            filetypes=[('Litematica 投影', '*.litematic'), ('所有文件', '*.*')])
        if path:
            var.set(path)

    def _collect_feature_dialog(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for key, (p, var) in (getattr(self, '_feature_dialog_ctrl', None) or {}).items():
            try:
                if p.kind == 'bool':
                    out[key] = bool(var.get())
                elif p.kind == 'int':
                    out[key] = int(float(str(var.get()).strip()))
                elif p.kind == 'float':
                    out[key] = float(str(var.get()).strip())
                else:
                    out[key] = str(var.get() or '')
            except (TypeError, ValueError):
                out[key] = p.default
        return out

    def _save_feature_dialog(self, show_msg: bool = True) -> bool:
        fid = getattr(self, '_feature_dialog_fid', '')
        if not fid:
            return False
        vals = self._collect_feature_dialog()
        try:
            ok = self.controller.set_feature_values(fid, vals)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '保存失败：%s' % exc)
            return False
        if ok and show_msg:
            self._append_log('[扩展功能] %s 配置已保存' % fid, 'info')
        elif not ok:
            messagebox.showwarning(APP_TITLE, '保存失败：未知功能。')
        return bool(ok)

    def _reset_feature_dialog(self) -> None:
        fid = getattr(self, '_feature_dialog_fid', '')
        if not fid:
            return
        try:
            self.controller.reset_feature(fid)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '恢复默认失败：%s' % exc)
            return
        self._open_feature_dialog(fid)

    def _start_printer_from_dialog(self) -> None:
        fid = getattr(self, '_feature_dialog_fid', '')
        if fid != 'printer':
            return
        vals = self._collect_feature_dialog()
        try:
            self.controller.set_feature_values(fid, vals)
        except Exception:  # noqa: BLE001
            pass
        res = self.controller.start_printer(vals)
        if not res.get('ok'):
            messagebox.showwarning('投影打印', str(res.get('message') or '无法开始打印。'))
        else:
            self._append_log('[投影打印] ' + str(res.get('message') or '已开始'), 'info')

    def _close_feature_dialog(self) -> None:
        old = getattr(self, '_feature_dialog', None)
        self._feature_dialog = None
        self._feature_progress_label = None
        if old is not None:
            try:
                old.destroy()
            except Exception:  # noqa: BLE001
                pass

    def _update_printer_progress(self, ev) -> None:
        lbl = getattr(self, '_feature_progress_label', None)
        if lbl is None:
            return
        try:
            if ev.get('kind') == 'printerResult':
                lbl.configure(text='结果：' + str(ev.get('message') or ''))
                return
            cur = ev.get('current') or {}
            pos = (f"｜当前 ({cur.get('x')},{cur.get('y')},{cur.get('z')})"
                   if isinstance(cur, dict) and cur else '')
            lbl.configure(
                text=f"进度：{ev.get('done', 0)}/{ev.get('total', 0)}"
                     f"｜已处理 {ev.get('placed', 0)}｜跳过 {ev.get('skipped', 0)}"
                     f"｜缺料 {ev.get('missing', 0)}｜失败 {ev.get('failed', 0)}{pos}")
        except Exception:  # noqa: BLE001
            pass

    def _ask_printer_error(self, ev) -> None:
        text = (f"位置 ({ev.get('x')}, {ev.get('y')}, {ev.get('z')}) 的 "
                f"{ev.get('name') or '方块'} 出错：\n{ev.get('reason') or ''}\n\n"
                f"是否跳过这一个方块？\n选「否」将停止投影打印。")
        parent = getattr(self, '_feature_dialog', None) or self.root
        try:
            skip = messagebox.askyesno('投影打印 - 遇到错误方块', text, parent=parent)
        except Exception:  # noqa: BLE001
            skip = True
        try:
            self.controller.answer_printer(bool(skip))
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # AI 配置
    # ------------------------------------------------------------------
    def _build_ai_tab(self, tab) -> None:
        self.var_ai_provider = ctk.StringVar(value='openai')
        self.var_ai_base = ctk.StringVar(value='')
        self.var_ai_key = ctk.StringVar(value='')
        self.var_ai_model = ctk.StringVar(value='gpt-4o-mini')
        self.var_ai_temp = ctk.StringVar(value='0.7')
        self.var_ai_maxtok = ctk.StringVar(value='1024')
        self.var_ai_timeout = ctk.StringVar(value='30')
        self.var_ai_retry = ctk.StringVar(value='1')
        self.var_ai_max_msgs = ctk.StringVar(value='3')
        self.var_ai_max_chars = ctk.StringVar(value='100')
        self.var_ai_image_model = ctk.StringVar(value='gpt-image-1')
        self.var_ai_search = ctk.BooleanVar(value=False)
        self.var_ai_search_provider = ctk.StringVar(value='bing')
        self.var_ai_search_url = ctk.StringVar(value='')
        self.var_ai_search_key = ctk.StringVar(value='')
        self.var_ai_search_max = ctk.StringVar(value='5')
        self.var_ai_search_trigger = ctk.StringVar(value='')
        self.var_ai_image = ctk.BooleanVar(value=False)
        self.var_ai_idle_enabled = ctk.BooleanVar(value=False)
        self.var_ai_idle_min = ctk.StringVar(value='1')
        self.var_ai_idle_max = ctk.StringVar(value='1')
        self.var_quiz = ctk.BooleanVar(value=True)
        self.var_autoeat = ctk.BooleanVar(value=True)
        self.var_cmdblock_enabled = ctk.BooleanVar(value=True)
        self.var_cmdblock_msg = ctk.StringVar(value='')
        self.var_health_enabled = ctk.BooleanVar(value=False)
        self.var_health_threshold = ctk.StringVar(value='6')
        self.var_health_cooldown = ctk.StringVar(value='30')
        self.var_health_msg = ctk.StringVar(value='')
        self.var_verify_enabled = ctk.BooleanVar(value=False)
        self.var_verify_title = ctk.StringVar(value='HumanVerify')
        self.var_verify_name = ctk.StringVar(value='点击这里')
        self.var_verify_delay = ctk.StringVar(value='250')

        api = self._section(tab, '模型 API（OpenAI 兼容，也支持 Anthropic）')
        row = ctk.CTkFrame(api)
        row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(row, text='提供方', width=96, anchor='e').pack(side='left')
        ctk.CTkOptionMenu(row, values=['openai', 'deepseek', 'moonshot', 'ollama',
                                       'anthropic', 'custom'],
                          variable=self.var_ai_provider, width=160).pack(
            side='left', padx=8, pady=2)
        self._field(api, 'API 地址', self.var_ai_base, 360)
        self._field(api, 'API Key', self.var_ai_key, 360, show='*')
        self._field(api, '模型', self.var_ai_model, 240)
        self._field(api, '温度 (0-2)', self.var_ai_temp, 100)
        self._field(api, '最大 tokens', self.var_ai_maxtok, 100)
        self._field(api, '超时 (秒)', self.var_ai_timeout, 100)
        self._field(api, '失败重试次数', self.var_ai_retry, 100)
        ctk.CTkLabel(api, text='地址留空 = 用提供方默认；API Key 只存在本机 config/mcai_chat.json',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(2, 8))

        reply = self._section(tab, '单次回复限制')
        self._field(reply, '最多回复条数 (1-10)', self.var_ai_max_msgs, 100)
        self._field(reply, '每条最大字数 (1-256)', self.var_ai_max_chars, 100)

        search = self._section(tab, '联网搜索')
        self._check(search, '联网搜索（遇到需要新鲜信息的问题时自动搜）', self.var_ai_search)
        search_row = ctk.CTkFrame(search)
        search_row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(search_row, text='搜索提供方', width=96, anchor='e').pack(side='left')
        ctk.CTkOptionMenu(search_row, values=['bing', 'duckduckgo', 'custom'],
                          variable=self.var_ai_search_provider, width=150).pack(
            side='left', padx=8, pady=2)
        self._field(search, '搜索 API 地址', self.var_ai_search_url, 360)
        self._field(search, '搜索 API Key', self.var_ai_search_key, 300, show='*')
        self._field(search, '最大结果条数', self.var_ai_search_max, 90)
        self._field(search, '搜索触发正则', self.var_ai_search_trigger, 360)

        image = self._section(tab, '扩展能力')
        self._check(image, '文生图（把图片 URL 发到聊天）', self.var_ai_image)
        self._field(image, '文生图模型', self.var_ai_image_model, 220)

        idle = self._section(tab, '随机发言（空闲时主动说几句）')
        self._check(idle, '启用随机发言', self.var_ai_idle_enabled)
        self._field(idle, '每次随机条数下限', self.var_ai_idle_min, 90)
        self._field(idle, '每次随机条数上限', self.var_ai_idle_max, 90)
        ctk.CTkLabel(idle, text='发言条目（每行：文本|最小秒|最大秒）',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(4, 0))
        self.ai_idle_box = ctk.CTkTextbox(idle, height=90)
        self.ai_idle_box.pack(fill='x', padx=12, pady=(2, 8))

        auto = self._section(tab, '自动行为与安全')
        self._check(auto, '启用题库问答', self.var_quiz)
        self._check(auto, '启用自动进食', self.var_autoeat)
        self._check(auto, '拦截危险命令（AI 回复里的 /pay /op 等）', self.var_cmdblock_enabled)
        ctk.CTkLabel(auto, text='拦截命令名单（每行一个命令名，不含 /）',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(4, 0))
        self.cmdblock_box = ctk.CTkTextbox(auto, height=70)
        self.cmdblock_box.pack(fill='x', padx=12, pady=(2, 4))
        self._field(auto, '拦截提示文案', self.var_cmdblock_msg, 360)

        self._check(auto, '启用低血量提醒', self.var_health_enabled)
        self._field(auto, '血量阈值 (1-20)', self.var_health_threshold, 90)
        self._field(auto, '提醒冷却 (秒)', self.var_health_cooldown, 90)
        self._field(auto, '提醒文案', self.var_health_msg, 360)

        self._check(auto, '启用人机验证自动点击', self.var_verify_enabled)
        self._field(auto, '窗口标题关键词', self.var_verify_title, 220)
        self._field(auto, '点击物品名关键词', self.var_verify_name, 220)
        self._field(auto, '点击间隔 (毫秒)', self.var_verify_delay, 100)

        buttons = ctk.CTkFrame(tab)
        buttons.pack(fill='x', padx=8, pady=8)
        ctk.CTkButton(buttons, text='保存 AI 配置', width=130,
                      command=lambda: self._save_all('AI 配置已保存。')).pack(
            side='left', padx=12, pady=8)
        ctk.CTkButton(buttons, text='测试连接', width=110,
                      fg_color='#455a64', hover_color='#37474f',
                      command=self._on_test_ai).pack(side='left', padx=6, pady=8)

    def _on_test_ai(self) -> None:
        self._gather_config()
        try:
            from .llm import LLMClient  # noqa: F401
        except Exception:  # noqa: BLE001
            pass
        self._append_log('已保存配置。连接服务器后可用「让机器人说话」验证模型是否正常。', 'info')

    # ------------------------------------------------------------------
    # 玩家配置
    # ------------------------------------------------------------------
    def _build_player_tab(self, tab) -> None:
        self.var_trigger = ctk.StringVar(value='')
        self.var_trigger_enabled = ctk.BooleanVar(value=True)
        self.var_cooldown = ctk.StringVar(value='10')
        self.var_restriction = ctk.BooleanVar(value=True)
        self.var_ctx_enabled = ctk.BooleanVar(value=True)
        self.var_ctx_len = ctk.StringVar(value='20')
        self.var_ctx_server = ctk.BooleanVar(value=True)
        self.var_auto_reply = ctk.BooleanVar(value=False)
        self.var_schedule = ctk.BooleanVar(value=False)
        self.var_schedule_interval = ctk.StringVar(value='30')
        self.var_ai_enabled_cfg = ctk.BooleanVar(value=False)
        self.var_blocked_regex = ctk.StringVar(value='')

        prompt = self._section(tab, '系统提示词（决定 AI 的说话风格与人设）')
        self.prompt_box = ctk.CTkTextbox(prompt, height=170)
        self.prompt_box.pack(fill='x', padx=12, pady=(2, 10))

        tpl = ctk.CTkFrame(tab)
        tpl.pack(fill='x', padx=8, pady=(0, 6))
        self.var_template = ctk.StringVar(value='')
        ctk.CTkLabel(tpl, text='提示词模板', width=96, anchor='e').pack(side='left', padx=(12, 4))
        self.template_menu = ctk.CTkOptionMenu(tpl, values=['（无）'], width=180,
                                               variable=self.var_template)
        self.template_menu.pack(side='left', padx=6, pady=6)
        ctk.CTkButton(tpl, text='应用模板', width=90, command=self._on_apply_template).pack(
            side='left', padx=4, pady=6)
        ctk.CTkButton(tpl, text='保存为模板', width=100, command=self._on_save_template).pack(
            side='left', padx=4, pady=6)
        ctk.CTkButton(tpl, text='删除模板', width=90, command=self._on_delete_template).pack(
            side='left', padx=4, pady=6)

        trig = self._section(tab, '触发与回复')
        self._field(trig, '触发正则', self.var_trigger, 380)
        self._field(trig, '触发冷却 (秒)', self.var_cooldown, 100)
        self._check(trig, '启用触发词回复（关=只响应自动/定时回复）', self.var_trigger_enabled)
        self._check(trig, '启用「自动回复」（有人在聊天里说话就回）', self.var_auto_reply)
        self._check(trig, '启用「定时回复」（每隔一段时间主动说一句）', self.var_schedule)
        self._field(trig, '定时间隔 (秒)', self.var_schedule_interval, 100)
        self._check(trig, 'AI 玩家总开关（等同顶部工具栏的 AI 开关）', self.var_ai_enabled_cfg,
                    command=self._on_ai_toggle_cfg)
        ctk.CTkLabel(trig, text='触发正则说明：[DiaoHelper] 这种整体是正则/字面量，多个用英文逗号分隔',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(2, 8))

        ctx = self._section(tab, '上下文')
        self._check(ctx, '启用对话上下文', self.var_ctx_enabled)
        self._field(ctx, '上下文条数', self.var_ctx_len, 100)
        self._check(ctx, '服务器公告/指令输出也进上下文', self.var_ctx_server)

        blocked = self._section(tab, '过滤与黑名单')
        self._check(blocked, '启用消息过滤/限制（关闭后不应用过滤规则）', self.var_restriction)
        self._field(blocked, '过滤正则', self.var_blocked_regex, 380)
        ctk.CTkLabel(blocked, text='黑名单玩家（每行一个名字）',
                     text_color='#90a4ae').pack(anchor='w', padx=16)
        self.blocked_box = ctk.CTkTextbox(blocked, height=90)
        self.blocked_box.pack(fill='x', padx=12, pady=(2, 10))

        buttons = ctk.CTkFrame(tab)
        buttons.pack(fill='x', padx=8, pady=8)
        ctk.CTkButton(buttons, text='保存玩家配置', width=130,
                      command=lambda: self._save_all('玩家配置已保存。')).pack(
            side='left', padx=12, pady=8)
        ctk.CTkButton(buttons, text='清空 AI 上下文', width=130,
                      fg_color='#455a64', hover_color='#37474f',
                      command=lambda: self.controller.clear_ai_context()).pack(
            side='left', padx=6, pady=8)

    # ------------------------------------------------------------------
    # 文档转书
    # ------------------------------------------------------------------
    def _build_docbook_tab(self, tab) -> None:
        self.var_book_file = ctk.StringVar(value='')
        self.var_book_lines = ctk.StringVar(value='14')
        self.var_book_pages = ctk.StringVar(value='100')
        self.var_book_title = ctk.StringVar(value='')
        self.var_book_start = ctk.StringVar(value='')
        self.var_book_end = ctk.StringVar(value='')
        self.var_book_startbook = ctk.StringVar(value='1')
        self.var_book_sign = ctk.BooleanVar(value=False)
        self.var_book_drop = ctk.BooleanVar(value=False)
        self.var_book_autoget = ctk.BooleanVar(value=True)

        src = self._section(tab, '文档')
        row = ctk.CTkFrame(src)
        row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(row, text='文件', width=96, anchor='e').pack(side='left')
        ctk.CTkEntry(row, textvariable=self.var_book_file, width=380).pack(
            side='left', padx=8, pady=2)
        ctk.CTkButton(row, text='选择文件…', width=100,
                      command=self._on_choose_book_file).pack(side='left', padx=4)
        self._field(src, '每页最大行数', self.var_book_lines, 100)
        self._field(src, '每本书最大页数', self.var_book_pages, 100)
        self._check(src, '编辑为成书（署名）', self.var_book_sign)
        self._field(src, '书名模板 ({number})', self.var_book_title, 240)
        self._field(src, '开始提示', self.var_book_start, 320)
        self._field(src, '结束提示', self.var_book_end, 320)
        self._check(src, '写完后把书丢出', self.var_book_drop)
        self._check(src, '创造模式下缺书时自动获取', self.var_book_autoget)

        ctl = ctk.CTkFrame(tab)
        ctl.pack(fill='x', padx=8, pady=6)
        ctk.CTkButton(ctl, text='预览分页', width=100,
                      command=self._on_preview_book).pack(side='left', padx=8, pady=6)
        ctk.CTkButton(ctl, text='写入书与笔', width=110,
                      command=self._on_write_book).pack(side='left', padx=6, pady=6)
        ctk.CTkButton(ctl, text='从第', width=50,
                      fg_color='#455a64', command=self._on_start_from_book).pack(
            side='left', padx=(12, 0), pady=6)
        ctk.CTkEntry(ctl, textvariable=self.var_book_startbook, width=50).pack(
            side='left', padx=2, pady=6)
        ctk.CTkLabel(ctl, text='册开始').pack(side='left', padx=(0, 6))
        for text, handler in (('暂停', lambda: self._on_book_control('pause')),
                              ('停止', lambda: self._on_book_control('stop')),
                              ('继续', self._on_continue_book),
                              ('重写', self._on_rewrite_book),
                              ('清空书页', self._on_clear_book)):
            ctk.CTkButton(ctl, text=text, width=70, fg_color='#37474f',
                          hover_color='#263238', command=handler).pack(
                side='left', padx=4, pady=6)
        self.book_preview = ctk.CTkTextbox(tab, height=220)
        self.book_preview.pack(fill='both', expand=True, padx=12, pady=(0, 8))

    def _on_choose_book_file(self) -> None:
        path = filedialog.askopenfilename(
            title='选择要转换的文档',
            filetypes=[('文档', '*.txt *.docx *.doc'), ('所有文件', '*.*')])
        if not path:
            return
        self.var_book_file.set(path)
        self._on_preview_book()

    def _book_pages(self):
        path = (self.var_book_file.get() or '').strip()
        if not path:
            messagebox.showwarning(APP_TITLE, '请先选择要转换的文档。')
            return None
        if not os.path.exists(path):
            messagebox.showerror(APP_TITLE, '文件不存在：\n' + path)
            return None
        try:
            lines = int((self.var_book_lines.get() or '14').strip())
        except ValueError:
            lines = 14
        lines = max(1, min(docbook.MAX_LINES_PER_PAGE, lines))
        try:
            return docbook.load_pages(path, max_chars=docbook.MAX_PAGE_CHARS,
                                      max_lines=lines)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '读取文档失败：\n' + str(exc))
            return None

    def _on_preview_book(self) -> None:
        pages = self._book_pages()
        if pages is None:
            return
        self.book_preview.configure(state='normal')
        self.book_preview.delete('1.0', 'end')
        if not pages:
            self.book_preview.insert('end', '（没有解析到文本内容）')
        else:
            total = sum(len(p) for p in pages)
            self.book_preview.insert(
                'end', '共 %d 页，%d 字符（每页 ≤ %d 行）\n%s\n' % (
                    len(pages), total, docbook.MAX_LINES_PER_PAGE, '=' * 48))
            for i, page in enumerate(pages, 1):
                self.book_preview.insert('end', '—— 第 %d 页 ——\n%s\n\n' % (i, page))
        self.book_preview.configure(state='disabled')
        self._append_log('已预览分页：%d 页。' % len(pages), 'info')

    def _on_write_book(self) -> None:
        pages = self._book_pages()
        if pages is None:
            return
        if not pages:
            messagebox.showwarning(APP_TITLE, '没有解析到可写入的文本内容。')
            return
        if not self._gather_config():
            return
        cfg = self.controller.config.docBook
        ok = self.controller.write_book(
            pages,
            start_text=cfg.startText, end_text=cfg.endText,
            end_drop=cfg.endDrop, auto_get_book=cfg.autoGetBook,
            pages_per_book=cfg.pagesPerBook, sign_book=cfg.signBook,
            title_template=cfg.titleTemplate,
            doc_file=(self.var_book_file.get() or '').strip(),
            start_page=0, book_start=1)
        self._append_log('已发送写入指令：%d 页。' % len(pages) if ok
                         else '写入指令发送失败（未连接或引擎未就绪）。',
                         'song' if ok else 'error')

    def _on_start_from_book(self) -> None:
        pages = self._book_pages()
        if pages is None or not pages:
            return
        if not self._gather_config():
            return
        cfg = self.controller.config.docBook
        per_book = max(1, int(cfg.pagesPerBook or 100))
        total_books = max(1, (len(pages) + per_book - 1) // per_book)
        try:
            book_no = int((self.var_book_startbook.get() or '1').strip())
        except ValueError:
            book_no = 1
        if book_no < 1 or book_no > total_books:
            messagebox.showwarning(APP_TITLE, '本文档约 %d 册，起始册号超出范围。' % total_books)
            return
        start_page = (book_no - 1) * per_book
        ok = self.controller.write_book(
            pages,
            start_text=cfg.startText, end_text=cfg.endText,
            end_drop=cfg.endDrop, auto_get_book=cfg.autoGetBook,
            pages_per_book=per_book, sign_book=cfg.signBook,
            title_template=cfg.titleTemplate,
            doc_file=(self.var_book_file.get() or '').strip(),
            start_page=start_page, book_start=book_no)
        self._append_log('已发送写入指令：从第 %d 册开始。' % book_no if ok
                         else '写入指令发送失败。', 'song' if ok else 'error')

    def _on_book_control(self, action: str) -> None:
        self._gather_config()
        self.controller.pause_book(action)

    def _on_continue_book(self) -> None:
        if self._gather_config():
            self.controller.continue_book()

    def _on_rewrite_book(self) -> None:
        if not messagebox.askyesno(APP_TITLE, '从第一页重新写入？（已记录的进度将被覆盖）'):
            return
        if self._gather_config():
            self.controller.rewrite_book()

    def _on_clear_book(self) -> None:
        if not messagebox.askyesno(APP_TITLE, '清空机器人背包里所有「书与笔」的内容？'):
            return
        ok = self.controller.clear_book()
        self._append_log('已发送清空书与笔指令。' if ok else '清空指令发送失败。',
                         'song' if ok else 'error')

    # ------------------------------------------------------------------
    # 玩家资料库
    # ------------------------------------------------------------------
    def _build_roster_tab(self, tab) -> None:
        self.var_roster_enabled = ctk.BooleanVar(value=True)
        self.var_roster_persona = ctk.BooleanVar(value=True)
        self.var_roster_alias = ctk.BooleanVar(value=True)
        self.var_roster_interval = ctk.StringVar(value='180')
        box = self._section(tab, '资料表（xlsx / csv：玩家名 | 玩家描述 | 别名 | AI 记录）')
        self._check(box, '启用玩家资料库（「xxx是谁」按表回答、聊天自动学习）',
                    self.var_roster_enabled)
        self._check(box, '启用性格研究（AI 读聊天后写 AI 记录）', self.var_roster_persona)
        self._field(box, '研究间隔 (秒)', self.var_roster_interval, 100)
        self._check(box, '启用别名分析', self.var_roster_alias)
        ctk.CTkLabel(box, text='已加载资料表：', text_color='#90a4ae').pack(
            anchor='w', padx=16, pady=(6, 0))
        self.roster_box = ctk.CTkTextbox(tab, height=160)
        self.roster_box.pack(fill='x', padx=12, pady=6)
        self.roster_box.configure(state='disabled')
        bar = ctk.CTkFrame(tab)
        bar.pack(fill='x', padx=8, pady=6)
        for text, handler in (('添加文件…', self._on_roster_add),
                              ('移除选中', self._on_roster_remove),
                              ('导出模板…', self._on_roster_template),
                              ('刷新列表', self._refresh_roster_list)):
            ctk.CTkButton(bar, text=text, width=110, command=handler).pack(
                side='left', padx=6, pady=6)
        ctk.CTkButton(bar, text='保存资料库设置', width=150,
                      command=lambda: self._save_all('资料库设置已保存。')).pack(
            side='right', padx=6, pady=6)

    def _refresh_roster_list(self) -> None:
        paths = []
        try:
            paths = list(self.controller.roster.file_paths())
        except Exception:  # noqa: BLE001
            paths = list(getattr(self.controller.config.roster, 'files', []) or [])
        self.roster_box.configure(state='normal')
        self.roster_box.delete('1.0', 'end')
        self.roster_box.insert('end', '\n'.join(paths) if paths else '（还没有资料表）')
        self.roster_box.configure(state='disabled')

    def _on_roster_add(self) -> None:
        path = filedialog.askopenfilename(
            title='选择玩家资料表',
            filetypes=[('表格', '*.xlsx *.csv'), ('所有文件', '*.*')])
        if not path:
            return
        try:
            count = self.controller.roster_add_file(path)
            self._refresh_roster_list()
            self._append_log('已添加资料表：%s（%s 行）' % (path, count), 'info')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '添加失败：\n' + str(exc))

    def _on_roster_remove(self) -> None:
        try:
            indexes = self.roster_box.tag_ranges('sel')
            if not indexes:
                messagebox.showinfo(APP_TITLE, '先在列表里选中要移除的文件。')
                return
            selected = self.roster_box.get('sel.first', 'sel.last')
        except Exception:  # noqa: BLE001
            return
        try:
            self.controller.roster_remove_file(selected.strip())
            self._refresh_roster_list()
            self._append_log('已移除资料表：' + selected.strip(), 'info')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '移除失败：\n' + str(exc))

    def _on_roster_template(self) -> None:
        path = filedialog.asksaveasfilename(
            title='导出玩家资料模板', defaultextension='.xlsx',
            filetypes=[('Excel', '*.xlsx')])
        if not path:
            return
        try:
            self.controller.export_roster_template(path)
            self._append_log('已导出资料模板：' + path, 'info')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '导出失败：\n' + str(exc))

    # ------------------------------------------------------------------
    # QQ 转述
    # ------------------------------------------------------------------
    def _build_qq_tab(self, tab) -> None:
        self._qq_editing_framework = 'snowluma'
        self.var_qq_enabled = ctk.BooleanVar(value=False)
        self.var_qq_framework = ctk.StringVar(value='snowluma')
        self.var_qq_path = ctk.StringVar(value='')
        self.var_qq_mode = ctk.StringVar(value='forward')
        self.var_qq_url = ctk.StringVar(value='ws://127.0.0.1:3001')
        self.var_qq_token = ctk.StringVar(value='')
        self.var_qq_listen_host = ctk.StringVar(value='0.0.0.0')
        self.var_qq_listen_port = ctk.StringVar(value='3002')
        self.var_qq_autoconfig = ctk.BooleanVar(value=True)
        self.var_qq_groups = ctk.StringVar(value='')
        self.var_qq_format = ctk.StringVar(value='&7&o[{group}][{name}]：{message}')
        self.var_qq_to_mc = ctk.BooleanVar(value=True)
        self.var_qq_require_tool = ctk.BooleanVar(value=False)
        self.var_mc_to_qq = ctk.BooleanVar(value=False)
        self.var_mc_trigger = ctk.StringVar(value='[sentQ]')
        self.var_qq_image_link = ctk.BooleanVar(value=False)
        self.var_qq_img_host = ctk.StringVar(value='0.0.0.0')
        self.var_qq_img_port = ctk.StringVar(value='8767')
        self.var_qq_img_base = ctk.StringVar(value='')
        self.var_qq_web_api = ctk.BooleanVar(value=False)
        self.var_qq_web_token = ctk.StringVar(value='')
        self.var_qq_web_mode = ctk.StringVar(value='local')
        self.var_qq_img_preserve = ctk.BooleanVar(value=False)
        self.var_qq_media_max = ctk.StringVar(value='100')
        self.var_qq_media_min_free = ctk.StringVar(value='200')
        self.var_qq_media_clean = ctk.BooleanVar(value=True)
        self.var_qq_media_keep = ctk.StringVar(value='7')
        self.var_qq_media_total = ctk.StringVar(value='2048')
        self.var_qq_autoreconnect = ctk.BooleanVar(value=True)
        self.var_qq_health = ctk.StringVar(value='30')
        self.var_mc2qq_group = ctk.StringVar(value='')
        self.var_mc2qq_format = ctk.StringVar(value='[MC] {player}：{message}')
        self.var_mc2qq_cooldown = ctk.StringVar(value='3')
        self.var_mc2qq_ok = ctk.StringVar(value='&a@{player}转述成功')
        self.var_mc2qq_fail = ctk.StringVar(value='&c@{player}转述失败')
        self.var_sleep_enabled = ctk.BooleanVar(value=True)
        self.var_sleep_keywords = ctk.StringVar(value='睡觉,睡了,晚安,好困,困了,哈欠')
        self.var_sleep_image = ctk.StringVar(value='assets/3f9019f0fe8a67df5340c86b70780046.jpg')
        self.var_sleep_cooldown = ctk.StringVar(value='30')
        self.var_sleep_ocr = ctk.BooleanVar(value=True)

        net = self._section(tab, 'OneBot 11 网关（SnowLuma / NapCat）')
        self._check(net, '启用 QQ 转述（连接 OneBot 网关）', self.var_qq_enabled)
        row = ctk.CTkFrame(net)
        row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(row, text='框架', width=96, anchor='e').pack(side='left')
        ctk.CTkOptionMenu(row, values=['snowluma', 'napcat'],
                          variable=self.var_qq_framework, width=140,
                          command=self._on_qq_framework_changed).pack(
            side='left', padx=8, pady=2)
        self._field(net, '启动路径', self.var_qq_path, 380)
        self._field(net, '连接模式', self.var_qq_mode, 120)
        self._field(net, '正向地址', self.var_qq_url, 300)
        self._field(net, 'Access Token', self.var_qq_token, 300, show='*')
        self._field(net, '反向监听地址', self.var_qq_listen_host, 180)
        self._field(net, '反向监听端口', self.var_qq_listen_port, 100)
        self._check(net, 'NapCat：自动为新账号写入 OneBot 配置', self.var_qq_autoconfig)
        self._check(net, '自动重连 QQ 网关', self.var_qq_autoreconnect)
        self._field(net, '网关健康检查间隔 (秒)', self.var_qq_health, 100)
        self.qq_status = ctk.CTkLabel(net, text='QQ 未连接', text_color='#90a4ae')
        self.qq_status.pack(anchor='w', padx=16, pady=(2, 8))

        bar = ctk.CTkFrame(tab)
        bar.pack(fill='x', padx=8, pady=4)
        for text, handler in (('启动框架', self._on_qq_launch),
                              ('连接', self._on_qq_start),
                              ('重连', self._on_qq_restart),
                              ('断开', self._on_qq_stop)):
            ctk.CTkButton(bar, text=text, width=100, command=handler).pack(
                side='left', padx=6, pady=6)

        relay = self._section(tab, '双向转发')
        self._check(relay, 'QQ → MC（群消息发到游戏公屏）', self.var_qq_to_mc)
        self._field(relay, '群号(逗号分隔)', self.var_qq_groups, 300)
        self.var_qq_tool_trigger = ctk.StringVar(value='[AI工具]')
        self._field(relay, 'QQ 触发词', self.var_qq_tool_trigger, 200)
        self._check(relay, '仅转发带群内工具提示词的群消息（不开=全部直接转发）',
                    self.var_qq_require_tool)
        self._field(relay, 'QQ → MC 格式', self.var_qq_format, 360)
        self._check(relay, 'MC → QQ（公屏以触发词开头时转发到群）', self.var_mc_to_qq)
        self._field(relay, 'MC 触发词', self.var_mc_trigger, 160)
        self._field(relay, 'MC → QQ 目标群（空=第一个群）', self.var_mc2qq_group, 180)
        self._field(relay, 'MC → QQ 格式', self.var_mc2qq_format, 360)
        self._field(relay, 'MC → QQ 冷却 (秒)', self.var_mc2qq_cooldown, 90)
        self._field(relay, 'MC → QQ 成功文案', self.var_mc2qq_ok, 300)
        self._field(relay, 'MC → QQ 失败文案', self.var_mc2qq_fail, 300)

        fun = self._section(tab, 'QQ 群彩蛋：睡觉检测（有人发「睡觉」就喊起床）')
        self._check(fun, '启用：检测到「睡觉」文字 / 睡觉表情包时自动回一张图', self.var_sleep_enabled)
        self._field(fun, '触发词（逗号分隔）', self.var_sleep_keywords, 360)
        self._field(fun, '回复图片路径', self.var_sleep_image, 360)
        self._field(fun, '冷却 (秒)', self.var_sleep_cooldown, 90)
        self._check(fun, '识别表情包图片里的文字（Windows OCR）', self.var_sleep_ocr)

        media = self._section(tab, 'QQ 图片 / 媒体与网站接口')
        self._check(media, '图片/视频保存到本地并通过链接转发', self.var_qq_image_link)
        self._field(media, '图片服务监听地址', self.var_qq_img_host, 160)
        self._field(media, '图片服务端口', self.var_qq_img_port, 90)
        self._field(media, '图片公网地址', self.var_qq_img_base, 320)
        self._check(media, '保留 QQ 原文件名', self.var_qq_img_preserve)
        self._check(media, '启用网站 API（/api/qq/*）', self.var_qq_web_api)
        self._field(media, '网站 API Token', self.var_qq_web_token, 280, show='*')
        mode_row = ctk.CTkFrame(media)
        mode_row.pack(fill='x', padx=12, pady=2)
        ctk.CTkLabel(mode_row, text='网站出口模式', width=96, anchor='e').pack(side='left')
        ctk.CTkOptionMenu(mode_row, values=['local', 'relay'],
                          variable=self.var_qq_web_mode, width=140).pack(
            side='left', padx=8, pady=2)
        self._field(media, '单文件大小上限 (MB)', self.var_qq_media_max, 100)
        self._field(media, '最小剩余磁盘 (MB)', self.var_qq_media_min_free, 100)
        self._check(media, '自动清理旧媒体', self.var_qq_media_clean)
        self._field(media, '媒体保留天数', self.var_qq_media_keep, 100)
        self._field(media, '媒体总量上限 (MB)', self.var_qq_media_total, 100)

        ctk.CTkButton(tab, text='保存 QQ 设置', width=130,
                      command=lambda: self._save_all('QQ 设置已保存。')).pack(
            anchor='w', padx=20, pady=10)

    def _qq_framework_value(self) -> str:
        fw = str(self.var_qq_framework.get() or 'snowluma').strip().lower()
        return 'napcat' if fw.startswith('nap') else 'snowluma'

    def _load_qq_endpoint_widgets(self, fw: str) -> None:
        qq = self.controller.config.qq
        ep = qq.napcat if fw == 'napcat' else qq.snowluma
        self.var_qq_path.set(ep.launcherPath or '')
        self.var_qq_mode.set(ep.mode if ep.mode in ('forward', 'reverse') else 'forward')
        self.var_qq_url.set(ep.url or 'ws://127.0.0.1:3001')
        self.var_qq_token.set(ep.accessToken or '')
        self.var_qq_listen_host.set(ep.listenHost or '0.0.0.0')
        self.var_qq_listen_port.set(str(ep.listenPort or 3002))
        self.var_qq_autoconfig.set(bool(ep.autoConfigNewAccounts))

    def _store_qq_endpoint_widgets(self, fw: str) -> None:
        qq = self.controller.config.qq
        ep = qq.napcat if fw == 'napcat' else qq.snowluma
        ep.launcherPath = (self.var_qq_path.get() or '').strip()
        mode = (self.var_qq_mode.get() or 'forward').strip()
        ep.mode = mode if mode in ('forward', 'reverse') else 'forward'
        ep.url = (self.var_qq_url.get() or '').strip() or 'ws://127.0.0.1:3001'
        ep.accessToken = (self.var_qq_token.get() or '').strip()
        ep.listenHost = (self.var_qq_listen_host.get() or '').strip() or '0.0.0.0'
        ep.listenPort = self._as_int(self.var_qq_listen_port, 3002)
        ep.autoConfigNewAccounts = bool(self.var_qq_autoconfig.get())

    def _on_qq_framework_changed(self, _value=None) -> None:
        # 切换框架先保存旧框架的路径/地址/Token，再加载新框架的独立配置。
        old = getattr(self, '_qq_editing_framework', 'snowluma')
        self._store_qq_endpoint_widgets(old)
        new = self._qq_framework_value()
        self._qq_editing_framework = new
        self.controller.config.qq.framework = new
        self._load_qq_endpoint_widgets(new)

    def _load_qq_widgets(self) -> None:
        cfg = self.controller.config.qq
        framework = 'napcat' if str(cfg.framework or '').strip().lower() == 'napcat' else 'snowluma'
        self.var_qq_framework.set(framework)
        self._qq_editing_framework = framework
        self._load_qq_endpoint_widgets(framework)
        self.var_qq_enabled.set(bool(cfg.enabled))
        self.var_qq_groups.set(','.join(cfg.groups or []))
        self.var_qq_format.set(cfg.format or '&7&o[{group}][{name}]：{message}')
        self.var_qq_tool_trigger.set(getattr(cfg, 'toolTrigger', '[AI工具]') or '[AI工具]')
        self.var_qq_to_mc.set(bool(cfg.qqToMcEnabled))
        self.var_qq_require_tool.set(bool(getattr(cfg, 'forwardRequireToolTrigger', False)))
        self.var_qq_image_link.set(bool(cfg.imageAsLink))
        self.var_qq_img_host.set(cfg.imageHttpHost or '0.0.0.0')
        self.var_qq_img_port.set(str(cfg.imageHttpPort or 8767))
        self.var_qq_img_base.set(cfg.imagePublicBase or '')
        self.var_qq_web_api.set(bool(cfg.webApiEnabled))
        self.var_qq_web_token.set(cfg.webApiToken or '')
        self.var_qq_web_mode.set(cfg.webMode or 'local')
        self.var_qq_img_preserve.set(bool(cfg.imagePreserveName))
        self.var_qq_media_max.set(str(cfg.mediaMaxMB or 100))
        self.var_qq_media_min_free.set(str(cfg.mediaMinFreeMB or 0))
        self.var_qq_media_clean.set(bool(cfg.mediaAutoClean))
        self.var_qq_media_keep.set(str(cfg.mediaKeepDays or 0))
        self.var_qq_media_total.set(str(cfg.mediaMaxTotalMB or 0))
        self.var_qq_autoreconnect.set(bool(cfg.autoReconnect))
        self.var_qq_health.set(str(cfg.healthCheckSeconds or 0))
        self.var_mc_to_qq.set(bool(cfg.mcToQqEnabled))
        self.var_mc_trigger.set(cfg.mcTrigger or '[sentQ]')
        self.var_mc2qq_group.set(cfg.mcTargetGroup or '')
        self.var_mc2qq_format.set(cfg.mcFormat or '[MC] {player}：{message}')
        self.var_mc2qq_cooldown.set(str(cfg.mcCooldownSeconds if cfg.mcCooldownSeconds is not None else 3))
        self.var_mc2qq_ok.set(cfg.mcSuccessMsg or '&a@{player}转述成功')
        self.var_mc2qq_fail.set(cfg.mcFailureMsg or '&c@{player}转述失败')
        self.var_sleep_enabled.set(bool(getattr(cfg, 'sleepMemeEnabled', True)))
        self.var_sleep_keywords.set(getattr(cfg, 'sleepMemeKeywords', '')
                                    or '睡觉,睡了,晚安,好困,困了,哈欠')
        self.var_sleep_image.set(getattr(cfg, 'sleepMemeReplyImage', '')
                                 or 'assets/3f9019f0fe8a67df5340c86b70780046.jpg')
        self.var_sleep_cooldown.set(str(getattr(cfg, 'sleepMemeCooldownSeconds', 30)))
        self.var_sleep_ocr.set(bool(getattr(cfg, 'sleepMemeOcr', True)))

    def _on_qq_launch(self) -> None:
        if not self._gather_config():
            return
        try:
            self.controller.start_qq_framework()
            self._append_log('已请求启动 QQ 框架（详见日志页输出）。', 'info')
        except Exception as exc:  # noqa: BLE001
            self._append_log('启动 QQ 框架失败：' + str(exc), 'error')

    def _on_qq_start(self) -> None:
        if not self._gather_config():
            return
        try:
            self.controller.start_qq()
            self._append_log('正在连接 QQ 网关…', 'info')
        except Exception as exc:  # noqa: BLE001
            self._append_log('连接 QQ 失败：' + str(exc), 'error')

    def _on_qq_restart(self) -> None:
        if not self._gather_config():
            return
        try:
            self.controller.restart_qq()
            self._append_log('正在重连 QQ 网关…', 'info')
        except Exception as exc:  # noqa: BLE001
            self._append_log('重连 QQ 失败：' + str(exc), 'error')

    def _on_qq_stop(self) -> None:
        try:
            self.controller.stop_qq()
            self._append_log('已断开 QQ 网关。', 'info')
        except Exception as exc:  # noqa: BLE001
            self._append_log('断开 QQ 失败：' + str(exc), 'error')

    # ------------------------------------------------------------------
    # 重连·踢出
    # ------------------------------------------------------------------
    def _build_reconnect_tab(self, tab) -> None:
        self.var_rc_enabled = ctk.BooleanVar(value=True)
        self.var_rc_delay = ctk.StringVar(value='5')
        self.var_rc_max = ctk.StringVar(value='5')
        self.var_rc_lobby = ctk.BooleanVar(value=True)
        self.var_rc_lobby_delay = ctk.StringVar(value='2')
        self.var_rc_proactive = ctk.BooleanVar(value=False)
        self.var_rc_proactive_interval = ctk.StringVar(value='300')
        self.var_rc_keep = ctk.BooleanVar(value=False)
        self.var_rc_keep_minutes = ctk.StringVar(value='0')
        self.var_rc_autolobby = ctk.BooleanVar(value=False)
        self.var_rc_autolobby_interval = ctk.StringVar(value='300')
        self.var_rc_online = ctk.BooleanVar(value=False)
        self.var_rc_online_interval = ctk.StringVar(value='60')
        self.var_rc_online_reconnect = ctk.StringVar(value='30')

        base = self._section(tab, '掉线 / 被踢自动重连')
        self._check(base, '连接意外断开时自动重连（手动断开不触发）', self.var_rc_enabled)
        self._field(base, '重连延迟 (秒)', self.var_rc_delay, 100)
        self._field(base, '最多尝试次数', self.var_rc_max, 100)
        self._check(base, '被踢后重连成功时自动发 /lobby', self.var_rc_lobby)
        self._field(base, '/lobby 延迟 (秒)', self.var_rc_lobby_delay, 100)
        self._check(base, '一直重试直到服务器回来', self.var_rc_keep)
        self._field(base, '最长重试 (分钟, 0=不限)', self.var_rc_keep_minutes, 120)
        ctk.CTkLabel(base, text='自定义踢出/重连触发词（每行一条正则，忽略大小写）',
                     text_color='#90a4ae').pack(anchor='w', padx=16, pady=(4, 0))
        self.rc_triggers_box = ctk.CTkTextbox(base, height=80)
        self.rc_triggers_box.pack(fill='x', padx=12, pady=(2, 6))

        extra = self._section(tab, '主动保活')
        self._check(extra, '在线时主动掉线重连（刷新会话）', self.var_rc_proactive)
        self._field(extra, '主动重连间隔 (秒)', self.var_rc_proactive_interval, 120)
        self._check(extra, '在线时定时发 /lobby', self.var_rc_autolobby)
        self._field(extra, '/lobby 间隔 (秒)', self.var_rc_autolobby_interval, 120)
        self._check(extra, '定时检查在线状态，掉线自动重连', self.var_rc_online)
        self._field(extra, '在线检测间隔 (秒)', self.var_rc_online_interval, 120)
        self._field(extra, '掉线后重试连接间隔 (秒)', self.var_rc_online_reconnect, 120)

        ctk.CTkButton(tab, text='保存重连设置', width=140,
                      command=lambda: self._save_all('重连设置已保存。')).pack(
            anchor='w', padx=20, pady=10)

    # ------------------------------------------------------------------
    def _load_config(self) -> None:
        cfg = self.controller.config
        self.var_host.set(cfg.server.host or 'localhost')
        self.var_port.set(str(cfg.server.port or 25565))
        self.var_version.set(cfg.server.version or '1.20')
        self.var_brand.set(cfg.server.brand or 'aafm-python')
        self.var_view.set(cfg.server.viewDistance or 'tiny')
        self.var_auth.set(cfg.auth.type if cfg.auth.type in ('offline', 'littleskin', 'microsoft') else 'offline')
        self.var_username.set(cfg.auth.username or 'AI_Bot')
        self.var_site.set(cfg.auth.site_base())
        self.var_client_id.set(str(cfg.auth.clientId or '1153'))
        self.var_client_secret.set(cfg.auth.clientSecret or '')
        self.var_redirect_port.set(str(cfg.auth.redirectPort))
        self.var_profiles_folder.set(cfg.auth.profilesFolder or '')
        self.var_scan_host.set(cfg.server.host or '')
        self._load_extended()

    def _gather_config(self) -> bool:
        cfg = self.controller.config
        cfg.server.host = (self.var_host.get() or '').strip() or 'localhost'
        try:
            cfg.server.port = int((self.var_port.get() or '').strip())
        except ValueError:
            cfg.server.port = 25565
        cfg.server.version = (self.var_version.get() or '').strip() or '1.20'
        cfg.server.brand = (self.var_brand.get() or '').strip() or 'aafm-python'
        cfg.server.viewDistance = (self.var_view.get() or '').strip() or 'tiny'
        cfg.auth.type = self.var_auth.get() or 'offline'
        cfg.auth.username = (self.var_username.get() or '').strip() or 'AI_Bot'
        cfg.auth.site = (self.var_site.get() or '').strip().rstrip('/')
        cfg.auth.clientId = (self.var_client_id.get() or '').strip() or '1153'
        cfg.auth.clientSecret = (self.var_client_secret.get() or '').strip()
        cfg.auth.redirectPort = self._as_int(self.var_redirect_port,
                                             int(cfg.auth.redirectPort or 25876))
        cfg.auth.profilesFolder = (self.var_profiles_folder.get() or '').strip()
        cfg.validate()
        if not cfg.save():
            messagebox.showerror(APP_TITLE, '设置保存失败（磁盘/权限问题？）')
            return False
        if not self._gather_extended():
            messagebox.showerror(APP_TITLE, '部分设置保存失败（AI / QQ / 重连 / 资料库），请检查 data.db 写入权限。')
            return False
        reload_ai = getattr(self.controller, 'reload_ai_player', None)
        if callable(reload_ai):
            try:
                reload_ai()
            except Exception:  # noqa: BLE001
                pass
        return True

    # ------------------------------------------------------------------
    # 外观主题
    # ------------------------------------------------------------------
    def _on_choose_bg_image(self) -> None:
        path = filedialog.askopenfilename(
            title='选择背景图片',
            filetypes=[('图片', '*.png;*.jpg;*.jpeg;*.bmp;*.gif;*.webp'), ('所有文件', '*.*')])
        if path:
            self.var_bg_image.set(path)

    def _on_theme_changed(self, label: str) -> None:
        mode = {'深色': 'dark', '浅色': 'light', '跟随系统': 'system'}.get(label, 'dark')
        try:
            ctk.set_appearance_mode(mode)
        except Exception:  # noqa: BLE001
            pass
        self._append_log('界面主题已切换：' + label, 'info')

    # ------------------------------------------------------------------
        # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 扩展配置：AI / 玩家 / 文档转书 / 资料库 / QQ / 重连 / 杂项
    # ------------------------------------------------------------------
    @staticmethod
    def _as_int(var, default: int) -> int:
        try:
            return int(str(var.get()).strip())
        except (TypeError, ValueError, AttributeError):
            return default

    @staticmethod
    def _as_float(var, default: float) -> float:
        try:
            return float(str(var.get()).strip())
        except (TypeError, ValueError, AttributeError):
            return default

    @staticmethod
    def _text_int(value, default: int) -> int:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _text_float(value, default: float) -> float:
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            return default

    def _refresh_templates(self) -> None:
        try:
            names = [str(t.get('name') or '') for t in PromptTemplateManager.get_all()]
        except Exception:  # noqa: BLE001
            names = []
        names = [n for n in names if n]
        try:
            self.template_menu.configure(values=['（无）'] + names)
        except Exception:  # noqa: BLE001
            pass

    def _on_apply_template(self) -> None:
        name = (self.var_template.get() or '').strip()
        if not name or name == '（无）':
            return
        for item in PromptTemplateManager.get_all():
            if str(item.get('name')) == name:
                self.prompt_box.delete('1.0', 'end')
                self.prompt_box.insert('end', str(item.get('prompt') or ''))
                self._append_log('已应用提示词模板：' + name, 'info')
                return
        messagebox.showinfo(APP_TITLE, '模板不存在：' + name)

    def _on_save_template(self) -> None:
        dialog = ctk.CTkInputDialog(text='给这个提示词起个名字：', title='保存提示词模板')
        name = (dialog.get_input() or '').strip()
        if not name:
            return
        prompt = self.prompt_box.get('1.0', 'end').strip()
        if PromptTemplateManager.save(name, prompt):
            self._refresh_templates()
            self.var_template.set(name)
            self._append_log('提示词模板已保存：' + name, 'info')
        else:
            messagebox.showerror(APP_TITLE, '模板保存失败（data.db 写入失败）。')

    def _on_delete_template(self) -> None:
        name = (self.var_template.get() or '').strip()
        if not name or name == '（无）':
            return
        if not messagebox.askyesno(APP_TITLE, '删除提示词模板「' + name + '」？'):
            return
        if PromptTemplateManager.delete(name):
            self._refresh_templates()
            self.var_template.set('（无）')
            self._append_log('已删除提示词模板：' + name, 'info')

    def _load_extended(self) -> None:
        cfg = self.controller.config
        ai = self.controller.ai_config
        # --- AI 配置 ---
        self.var_ai_provider.set(ai.provider or 'openai')
        self.var_ai_base.set(ai.baseUrl or '')
        self.var_ai_key.set(ai.apiKey or '')
        self.var_ai_model.set(ai.model or 'gpt-4o-mini')
        self.var_ai_temp.set(str(ai.temperature))
        self.var_ai_maxtok.set(str(ai.maxTokens))
        self.var_ai_timeout.set(str(ai.timeoutSeconds))
        self.var_ai_retry.set(str(ai.retryCount))
        self.var_ai_max_msgs.set(str(ai.maxReplyMessages))
        self.var_ai_max_chars.set(str(ai.maxCharsPerMessage))
        self.var_ai_search.set(bool(ai.searchEnabled))
        self.var_ai_search_provider.set(ai.searchProvider or 'bing')
        self.var_ai_search_url.set(ai.searchApiUrl or '')
        self.var_ai_search_key.set(ai.searchApiKey or '')
        self.var_ai_search_max.set(str(ai.searchMaxResults))
        self.var_ai_search_trigger.set(ai.searchTriggerRegex or '')
        self.var_ai_image.set(bool(ai.imageGenerationEnabled))
        self.var_ai_image_model.set(ai.imageModel or 'gpt-image-1')
        self.var_ai_idle_enabled.set(bool(ai.idleChatEnabled))
        self.var_ai_idle_min.set(str(ai.idleChatCountMin))
        self.var_ai_idle_max.set(str(ai.idleChatCountMax))
        idle_lines = []
        for item in ai.idleChatItems or []:
            if not isinstance(item, dict):
                continue
            text = str(item.get('text') or '').strip()
            if not text:
                continue
            idle_lines.append('%s|%s|%s' % (
                text, item.get('min', 60), item.get('max', 300)))
        self.ai_idle_box.delete('1.0', 'end')
        self.ai_idle_box.insert('end', '\n'.join(idle_lines))
        # --- 玩家配置 ---
        self.var_trigger.set(ai.triggerRegex or '')
        self.var_trigger_enabled.set(bool(ai.triggerEnabled))
        self.var_cooldown.set(str(ai.triggerCooldownSeconds))
        self.var_ctx_enabled.set(bool(ai.contextEnabled))
        self.var_ctx_len.set(str(ai.contextLength))
        self.var_ctx_server.set(bool(ai.serverMessagesInContext))
        self.var_auto_reply.set(bool(ai.autoReplyEnabled))
        self.var_schedule.set(bool(ai.scheduleEnabled))
        self.var_schedule_interval.set(str(ai.scheduleIntervalSeconds))
        self.var_restriction.set(bool(ai.restrictionEnabled))
        self.var_ai.set(bool(ai.enabled))
        self.var_ai_enabled_cfg.set(bool(ai.enabled))
        self.prompt_box.delete('1.0', 'end')
        self.prompt_box.insert('end', ai.systemPrompt or '')
        self.var_blocked_regex.set(';'.join(ai.blockedRegexPatterns or []))
        names = []
        for item in ai.blockedPlayers or []:
            if isinstance(item, dict) and item.get('name'):
                names.append(str(item['name']))
        self.blocked_box.delete('1.0', 'end')
        self.blocked_box.insert('end', '\n'.join(names))
        self._refresh_templates()
        self.var_template.set(ai.templateName or '（无）')
        # --- 自动行为 / 安全 ---
        self.var_quiz.set(bool(cfg.quiz.enabled))
        self.var_autoeat.set(bool(cfg.autoeat.enabled))
        self.var_cmdblock_enabled.set(bool(cfg.commandBlock.enabled))
        self.cmdblock_box.delete('1.0', 'end')
        self.cmdblock_box.insert('end', '\n'.join(cfg.commandBlock.commands or []))
        self.var_cmdblock_msg.set(cfg.commandBlock.message or '')
        self.var_health_enabled.set(bool(cfg.healthAlert.enabled))
        self.var_health_threshold.set(str(cfg.healthAlert.threshold))
        self.var_health_cooldown.set(str(cfg.healthAlert.cooldownSeconds))
        self.var_health_msg.set(cfg.healthAlert.message or '')
        self.var_verify_enabled.set(bool(cfg.verify.enabled))
        self.var_verify_title.set(cfg.verify.titleKeyword or '')
        self.var_verify_name.set(cfg.verify.nameKeyword or '')
        self.var_verify_delay.set(str(cfg.verify.clickDelayMs))
        lf = cfg.logForward
        self.var_logfwd_enabled.set(bool(lf.enabled))
        self.var_logfwd_format.set(lf.format or '&7Log -> &c{log}')
        _lf_levels = [str(x).lower() for x in (lf.levels or [])]
        self.var_logfwd_error.set('error' in _lf_levels)
        self.var_logfwd_warn.set('warn' in _lf_levels)
        # --- 文档转书 ---
        db = cfg.docBook
        self.var_book_lines.set(str(db.pageLines or 14))
        self.var_book_pages.set(str(db.pagesPerBook or 100))
        self.var_book_sign.set(bool(db.signBook))
        self.var_book_title.set(db.titleTemplate or '')
        self.var_book_start.set(db.startText or '')
        self.var_book_end.set(db.endText or '')
        self.var_book_drop.set(bool(db.endDrop))
        self.var_book_autoget.set(bool(db.autoGetBook))
        if db.lastFile:
            self.var_book_file.set(db.lastFile)
        # --- 资料库 ---
        roster = cfg.roster
        self.var_roster_enabled.set(bool(roster.enabled))
        self.var_roster_persona.set(bool(roster.personalityEnabled))
        self.var_roster_alias.set(bool(roster.aliasEnabled))
        self.var_roster_interval.set(str(roster.researchIntervalSeconds))
        self._refresh_roster_list()
        # --- QQ / 重连 ---
        self._load_qq_widgets()
        rc = cfg.reconnect
        self.var_rc_enabled.set(bool(rc.enabled))
        self.var_rc_delay.set(str(rc.delaySeconds))
        self.var_rc_max.set(str(rc.maxAttempts))
        self.var_rc_lobby.set(bool(rc.kickLobbyEnabled))
        self.var_rc_lobby_delay.set(str(rc.kickLobbyDelaySeconds))
        self.var_rc_proactive.set(bool(rc.proactiveEnabled))
        self.var_rc_proactive_interval.set(str(rc.proactiveIntervalSeconds))
        self.var_rc_keep.set(bool(rc.keepRetrying))
        self.var_rc_keep_minutes.set(str(rc.keepRetryMaxMinutes))
        self.var_rc_autolobby.set(bool(rc.autoLobbyEnabled))
        self.var_rc_autolobby_interval.set(str(rc.autoLobbyIntervalSeconds))
        self.var_rc_online.set(bool(rc.onlineCheckEnabled))
        self.var_rc_online_interval.set(str(rc.onlineCheckIntervalSeconds))
        self.var_rc_online_reconnect.set(str(rc.onlineReconnectIntervalSeconds))
        self.rc_triggers_box.delete('1.0', 'end')
        self.rc_triggers_box.insert('end', '\n'.join(rc.customTriggers or []))
        # --- 点歌 ---
        song = cfg.song
        self.var_song_trigger.set(song.trigger or '[点歌]')
        self.var_song_stop_word.set(song.stopWord or '停止')
        self.var_song_reply_enabled.set(bool(song.replyEnabled))
        self.var_song_post_play_link.set(bool(song.postPlayLink))
        self.var_song_instant_play.set(bool(song.instantPlay))
        self.var_song_private_play.set(bool(song.privatePlay))
        self.var_song_mod_url.set(song.modUrl or '')
        self.var_song_reply_text.set(song.replyText or '')
        self.var_song_reply_cooldown.set(str(song.replyCooldownSeconds))
        self.var_song_netease_cookie.set(song.neteaseCookie or '')
        self.var_song_play_text.set(song.playText or '{player} 点了一首 {music}')
        # --- 问答 ---
        qa_cfg = cfg.qa
        self.var_qa_enabled.set(bool(qa_cfg.enabled))
        self.var_qa_interval.set(str(qa_cfg.intervalSeconds))
        self.var_qa_timeout.set(str(qa_cfg.timeoutSeconds))
        self.var_qa_askperday.set(str(qa_cfg.askPerDay))
        self.var_qa_threshold.set(str(qa_cfg.fuzzyThreshold))
        self.var_qa_wrong_once.set(bool(getattr(qa_cfg, 'wrongPublicOnce', True)))
        self.var_qa_wrong.set(qa_cfg.wrongMessage)
        self.var_qa_correct.set(qa_cfg.correctMessage)
        self.var_qa_timeoutmsg.set(qa_cfg.timeoutMessage)
        self.qa_rewards_box.delete('1.0', 'end')
        self.qa_rewards_box.insert('end', '\n'.join(qa_cfg.rewards or []))
        self._refresh_qa()
        # --- 聊天记录网页 ---
        cl_cfg = cfg.chatlog
        self.var_chatlog_enabled.set(bool(cl_cfg.enabled))
        self.var_chatlog_base.set(cl_cfg.publicBase or '')
        self.var_chatlog_keywords.set('，'.join(getattr(cl_cfg, 'playerKeywords', None) or getattr(cl_cfg, 'keywords', []) or []))
        self.var_chatlog_only.set(bool(getattr(cl_cfg, 'playerKeywordOnly', getattr(cl_cfg, 'keywordOnly', True))))
        self.var_chatlog_server_keywords.set('，'.join(getattr(cl_cfg, 'serverKeywords', []) or []))
        self.var_chatlog_server_only.set(bool(getattr(cl_cfg, 'serverKeywordOnly', False)))
        self.var_chatlog_upload.set(bool(getattr(cl_cfg, 'allowUpload', True)))
        self.var_chatlog_review.set(bool(getattr(cl_cfg, 'reviewUpload', False)))
        self._refresh_chatlog_info()
        # --- 数据存储 ---
        self._refresh_storage()
        # --- 杂项 / 外观 ---
        misc = cfg.misc
        source_labels = {'anime': '番剧追番榜', 'home': 'B 站首页推荐',
                         'hot': 'B 站首页热门', 'rank': 'B 站排行榜',
                         'fav': 'B 站收藏夹'}
        self.var_misc_video_enabled.set(bool(misc.videoEnabled))
        self.var_misc_video_source.set(source_labels.get(misc.videoSource, '番剧追番榜'))
        self.var_misc_video_count.set(str(misc.videoCount))
        self.var_misc_video_cooldown.set(str(misc.videoCooldownSeconds))
        self.var_misc_video_title.set(misc.videoTitle or '')
        self.var_misc_video_item.set(misc.videoItemText or '')
        self.var_misc_video_cool.set(misc.videoCoolText or '')
        self.var_misc_video_fail.set(misc.videoFailText or '')
        self.var_misc_bili_cookie.set(misc.biliCookie or '')
        self.var_misc_bili_fav_id.set(str(misc.biliFavMediaId or 0))
        self.var_misc_bili_fav_name.set(misc.biliFavName or '')
        self.var_misc_luck_enabled.set(bool(misc.luckEnabled))
        self.var_misc_luck_max.set(str(misc.luckMax or 100))
        self.var_misc_luck_text.set(misc.luckText or '')
        self.var_misc_checkin_enabled.set(bool(misc.checkinEnabled))
        self.var_misc_checkin_money_min.set(str(misc.checkinMoneyMin))
        self.var_misc_checkin_money_max.set(str(misc.checkinMoneyMax))
        self.var_misc_checkin_streak_bonus.set(str(misc.checkinStreakBonus))
        self.var_misc_checkin_item.set(misc.checkinItem or '')
        self.var_misc_checkin_item_count.set(str(misc.checkinItemCount))
        self.var_misc_checkin_money_cmd.set(misc.checkinMoneyCmd or '')
        self.var_misc_checkin_item_cmd.set(misc.checkinItemCmd or '')
        self.var_misc_checkin_text.set(misc.checkinText or '')
        self.var_misc_checkin_repeat.set(misc.checkinRepeatText or '')
        self.var_misc_checkin_off.set(misc.checkinOffText or '')
        self.var_misc_checkin_aff_boost.set(
            str(getattr(misc, 'checkinAffinityBoostPercent', 100)))
        aff = getattr(cfg, 'affinity', None)
        if aff is not None:
            self.var_aff_enabled.set(bool(getattr(aff, 'enabled', True)))
            self.var_aff_max.set(str(getattr(aff, 'maxScore', 1000)))
            self.var_aff_chat_min.set(str(getattr(aff, 'chatGainMin', 1)))
            self.var_aff_chat_max.set(str(getattr(aff, 'chatGainMax', 3)))
            self.var_aff_chat_cool.set(str(getattr(aff, 'chatCooldownSeconds', 300)))
            self.var_aff_song_gain.set(str(getattr(aff, 'songGain', 2)))
            self.var_aff_video_gain.set(str(getattr(aff, 'videoGain', 2)))
            self.var_aff_video_cool.set(str(getattr(aff, 'videoCooldownSeconds', 60)))
            self.var_aff_daily_gain.set(str(getattr(aff, 'dailyGain', 1)))
            self.var_aff_tier_count.set(str(getattr(aff, 'tierCount', 0)))
        self.var_misc_qqbind_enabled.set(bool(getattr(misc, 'qqBindEnabled', True)))
        self.var_misc_qqbind_unbind_cool.set(str(getattr(misc, 'qqBindUnbindCooldownMinutes', 10)))
        self.var_misc_qqbind_change_cool.set(str(getattr(misc, 'qqBindChangeCooldownMinutes', 120)))
        self.var_misc_qqbind_points_min.set(str(getattr(misc, 'qqCheckinPointsMin', 10)))
        self.var_misc_qqbind_points_max.set(str(getattr(misc, 'qqCheckinPointsMax', 20)))
        self.var_misc_qqbind_rate.set(str(getattr(misc, 'qqPointExchangeRate', 1)))
        self.var_misc_qqbind_exchange_cmd.set(getattr(misc, 'qqPointExchangeCmd', '') or '')
        self.var_misc_qqbind_bind_ok.set(getattr(misc, 'qqBindSuccessText', '') or '')
        self.var_misc_qqbind_unbind_ok.set(getattr(misc, 'qqUnbindSuccessText', '') or '')
        self.var_misc_qqbind_change_ok.set(getattr(misc, 'qqChangeSuccessText', '') or '')
        self.var_misc_qqbind_not_bound.set(getattr(misc, 'qqNotBoundText', '') or '')
        self.var_misc_qqbind_checkin_points.set(getattr(misc, 'qqCheckinPointsText', '') or '')
        self.var_misc_qqbind_points_text.set(getattr(misc, 'qqPointsText', '') or '')
        self.var_misc_qqbind_exchange_text.set(getattr(misc, 'qqExchangeText', '') or '')
        self.var_misc_qqbind_off_text.set(getattr(misc, 'qqBindOffText', '') or '')
        self.var_misc_qqbind_checkin_broadcast.set(
            getattr(misc, 'qqCheckinBroadcastText', '') or '')
        self.var_misc_qqbind_exchange_broadcast.set(
            getattr(misc, 'qqExchangeBroadcastText', '') or '')
        self.var_misc_ach_enabled.set(bool(getattr(misc, 'achievementEnabled', True)))
        self.var_misc_ach_task.set(str(getattr(misc, 'achievementTaskReward', 500)))
        self.var_misc_ach_goal.set(str(getattr(misc, 'achievementGoalReward', 1000)))
        self.var_misc_ach_challenge.set(str(getattr(misc, 'achievementChallengeReward', 1500)))
        self.var_misc_ach_cmd.set(getattr(misc, 'achievementMoneyCmd', '') or '')
        self.var_misc_ach_text.set(getattr(misc, 'achievementText', '') or '')
        self.var_misc_tip_enabled.set(bool(getattr(misc, 'tipEnabled', True)))
        self.var_misc_tip_text.set(getattr(misc, 'tipBroadcastText', '') or '')
        self.var_misc_makeup_price.set(str(getattr(misc, 'makeupCardPrice', 20)))
        self.var_misc_double_p1.set(str(getattr(misc, 'doubleCardPrice1', 50)))
        self.var_misc_double_p3.set(str(getattr(misc, 'doubleCardPrice3', 100)))
        self.var_misc_double_p5.set(str(getattr(misc, 'doubleCardPrice5', 188)))
        self.var_misc_time_enabled.set(bool(getattr(misc, 'checkinTimeBonusEnabled', True)))
        self.var_misc_time_slots.set(getattr(misc, 'checkinTimeSlots', '') or '')
        self.var_misc_help_link.set(getattr(misc, 'helpLink', '') or '')
        self.var_misc_help_link_text.set(getattr(misc, 'helpLinkText', '') or '')
        self.var_fortune_enabled.set(bool(getattr(misc, 'fortuneEnabled', True)))
        self.var_fortune_title.set(getattr(misc, 'fortuneTitle', '【今日运势】{player}：{level}'))
        self.var_fortune_yi.set(getattr(misc, 'fortuneYiPrefix', '宜-'))
        self.var_fortune_ji.set(getattr(misc, 'fortuneJiPrefix', '忌-'))
        self.var_mass_gap.set(str(misc.massGapSeconds))
        self.var_misc_mass_skipself.set(bool(misc.massSkipSelf))
        self.var_receipt_enabled.set(bool(misc.mcChatPrintEnabled))
        self.var_receipt_printer.set(misc.mcChatPrinterName or '')
        self.var_receipt_paper.set(str(misc.mcChatPaperWidth or 58))
        self.var_misc_mcprint_ignore_cmd.set(bool(misc.mcChatPrintIgnoreCommands))
        self.var_receipt_maxper.set(str(misc.mcChatPrintMaxPerMinute or 20))
        self.var_receipt_dryrun.set(bool(misc.mcChatPrintDryRun))
        ap = cfg.appearance
        self.var_bg_image.set(ap.backgroundImage or '')
        self.var_bg_darkness.set(str(ap.backgroundDarkness if ap.backgroundDarkness is not None else 40))
        self.var_theme.set({'dark': '深色', 'light': '浅色'}.get(
            str(getattr(ap, 'textTheme', 'auto') or 'auto'), '跟随系统'))
        self._sync_feature_vars()

    def _gather_extended(self) -> bool:
        cfg = self.controller.config
        ai = self.controller.ai_config
        # --- AI ---
        ai.provider = (self.var_ai_provider.get() or 'openai').strip() or 'openai'
        ai.baseUrl = (self.var_ai_base.get() or '').strip()
        ai.apiKey = (self.var_ai_key.get() or '').strip()
        ai.model = (self.var_ai_model.get() or 'gpt-4o-mini').strip() or 'gpt-4o-mini'
        ai.temperature = max(0.0, min(2.0, self._as_float(self.var_ai_temp, 0.7)))
        ai.maxTokens = max(16, self._as_int(self.var_ai_maxtok, 1024))
        ai.timeoutSeconds = max(5, self._as_int(self.var_ai_timeout, 30))
        ai.retryCount = max(0, self._as_int(self.var_ai_retry, 1))
        ai.maxReplyMessages = max(1, self._as_int(self.var_ai_max_msgs, 3))
        ai.maxCharsPerMessage = max(1, self._as_int(self.var_ai_max_chars, 100))
        ai.searchEnabled = bool(self.var_ai_search.get())
        ai.searchProvider = (self.var_ai_search_provider.get() or 'bing').strip().lower()
        ai.searchApiUrl = (self.var_ai_search_url.get() or '').strip()
        ai.searchApiKey = (self.var_ai_search_key.get() or '').strip()
        ai.searchMaxResults = max(1, self._as_int(self.var_ai_search_max, 5))
        ai.searchTriggerRegex = (self.var_ai_search_trigger.get() or '').strip()
        ai.imageGenerationEnabled = bool(self.var_ai_image.get())
        ai.imageModel = (self.var_ai_image_model.get() or 'gpt-image-1').strip() or 'gpt-image-1'
        ai.idleChatEnabled = bool(self.var_ai_idle_enabled.get())
        ai.idleChatCountMin = max(1, self._as_int(self.var_ai_idle_min, 1))
        ai.idleChatCountMax = max(1, self._as_int(self.var_ai_idle_max, 1))
        idle_items = []
        for raw_line in (self.ai_idle_box.get('1.0', 'end') or '').splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split('|')
            if len(parts) >= 3:
                text = '|'.join(parts[:-2]).strip()
                lo = self._text_int(parts[-2], 60)
                hi = self._text_int(parts[-1], max(60, lo))
            else:
                text, lo, hi = line, 60, 300
            if text:
                idle_items.append({'text': text, 'min': lo, 'max': hi})
        ai.idleChatItems = idle_items
        # --- 玩家 ---
        ai.systemPrompt = self.prompt_box.get('1.0', 'end').strip()
        template = (self.var_template.get() or '').strip()
        ai.templateName = '' if template in ('', '（无）') else template
        ai.triggerRegex = (self.var_trigger.get() or '').strip()
        ai.triggerEnabled = bool(self.var_trigger_enabled.get())
        ai.triggerCooldownSeconds = max(0, self._as_int(self.var_cooldown, 10))
        ai.contextEnabled = bool(self.var_ctx_enabled.get())
        ai.contextLength = max(0, self._as_int(self.var_ctx_len, 20))
        ai.serverMessagesInContext = bool(self.var_ctx_server.get())
        ai.autoReplyEnabled = bool(self.var_auto_reply.get())
        ai.scheduleEnabled = bool(self.var_schedule.get())
        ai.scheduleIntervalSeconds = max(5, self._as_int(self.var_schedule_interval, 30))
        ai.restrictionEnabled = bool(self.var_restriction.get())
        regex_text = (self.var_blocked_regex.get() or '').strip()
        ai.blockedRegexPatterns = [p.strip() for p in re.split(r'[;,，\n]', regex_text) if p.strip()]
        blocked_names = [line.strip() for line in
                         (self.blocked_box.get('1.0', 'end') or '').splitlines()
                         if line.strip()]
        ai.blockedPlayers = [{'name': name} for name in blocked_names]
        enabled = bool(self.var_ai.get())
        ai.enabled = enabled
        # --- 自动行为与安全 ---
        cfg.quiz.enabled = bool(self.var_quiz.get())
        cfg.autoeat.enabled = bool(self.var_autoeat.get())
        cb = cfg.commandBlock
        cb.enabled = bool(self.var_cmdblock_enabled.get())
        cb.commands = [line.strip() for line in
                       (self.cmdblock_box.get('1.0', 'end') or '').splitlines()
                       if line.strip()]
        cb.message = (self.var_cmdblock_msg.get() or '').strip()
        cfg.healthAlert.enabled = bool(self.var_health_enabled.get())
        cfg.healthAlert.threshold = self._as_int(self.var_health_threshold, 6)
        cfg.healthAlert.cooldownSeconds = self._as_int(self.var_health_cooldown, 30)
        cfg.healthAlert.message = (self.var_health_msg.get() or '').strip()
        cfg.verify.enabled = bool(self.var_verify_enabled.get())
        cfg.verify.titleKeyword = (self.var_verify_title.get() or '').strip()
        cfg.verify.nameKeyword = (self.var_verify_name.get() or '').strip()
        cfg.verify.clickDelayMs = self._as_int(self.var_verify_delay, 250)
        cfg.logForward.enabled = bool(self.var_logfwd_enabled.get())
        cfg.logForward.format = (self.var_logfwd_format.get() or '').strip()
        lf_levels = []
        if self.var_logfwd_error.get():
            lf_levels.append('error')
        if self.var_logfwd_warn.get():
            lf_levels.append('warn')
        cfg.logForward.levels = lf_levels or ['error']
        # --- 文档转书 ---
        db = cfg.docBook
        db.pageChars = int(docbook.MAX_PAGE_CHARS)
        db.pageLines = max(1, min(14, self._as_int(self.var_book_lines, 14)))
        db.pagesPerBook = max(1, min(100, self._as_int(self.var_book_pages, 100)))
        db.signBook = bool(self.var_book_sign.get())
        db.titleTemplate = (self.var_book_title.get() or '').strip()
        db.startText = (self.var_book_start.get() or '').strip()
        db.endText = (self.var_book_end.get() or '').strip()
        db.endDrop = bool(self.var_book_drop.get())
        db.autoGetBook = bool(self.var_book_autoget.get())
        if self.var_book_file.get():
            db.lastFile = self.var_book_file.get().strip()
        # --- 资料库 ---
        roster = cfg.roster
        roster.enabled = bool(self.var_roster_enabled.get())
        roster.personalityEnabled = bool(self.var_roster_persona.get())
        roster.aliasEnabled = bool(self.var_roster_alias.get())
        roster.researchIntervalSeconds = max(10, self._as_int(self.var_roster_interval, 180))
        # --- QQ ---
        qq = cfg.qq
        framework = self._qq_framework_value()
        qq.framework = framework
        self._store_qq_endpoint_widgets(framework)
        qq.enabled = bool(self.var_qq_enabled.get())
        qq.groups = [g.strip() for g in re.split(r'[,，\s]+',
                                                self.var_qq_groups.get() or '') if g.strip()]
        qq.format = (self.var_qq_format.get() or '').strip()
        qq.toolTrigger = (self.var_qq_tool_trigger.get() or '').strip() or '[AI工具]'
        qq.qqToMcEnabled = bool(self.var_qq_to_mc.get())
        qq.forwardRequireToolTrigger = bool(self.var_qq_require_tool.get())
        qq.mcToQqEnabled = bool(self.var_mc_to_qq.get())
        qq.mcTrigger = (self.var_mc_trigger.get() or '[sentQ]').strip() or '[sentQ]'
        qq.mcTargetGroup = (self.var_mc2qq_group.get() or '').strip()
        qq.mcFormat = (self.var_mc2qq_format.get() or '').strip()
        qq.mcCooldownSeconds = self._as_int(self.var_mc2qq_cooldown, 3)
        qq.mcSuccessMsg = (self.var_mc2qq_ok.get() or '').strip()
        qq.mcFailureMsg = (self.var_mc2qq_fail.get() or '').strip()
        qq.imageAsLink = bool(self.var_qq_image_link.get())
        qq.imageHttpHost = (self.var_qq_img_host.get() or '').strip()
        qq.imageHttpPort = self._as_int(self.var_qq_img_port, 8767)
        qq.imagePublicBase = (self.var_qq_img_base.get() or '').strip()
        qq.webApiEnabled = bool(self.var_qq_web_api.get())
        qq.webApiToken = (self.var_qq_web_token.get() or '').strip()
        qq.webMode = (self.var_qq_web_mode.get() or 'local').strip()
        qq.imagePreserveName = bool(self.var_qq_img_preserve.get())
        qq.mediaMaxMB = self._as_int(self.var_qq_media_max, 100)
        qq.mediaMinFreeMB = self._as_int(self.var_qq_media_min_free, 200)
        qq.mediaAutoClean = bool(self.var_qq_media_clean.get())
        qq.mediaKeepDays = self._as_int(self.var_qq_media_keep, 7)
        qq.mediaMaxTotalMB = self._as_int(self.var_qq_media_total, 2048)
        qq.autoReconnect = bool(self.var_qq_autoreconnect.get())
        qq.healthCheckSeconds = self._as_int(self.var_qq_health, 30)
        qq.sleepMemeEnabled = bool(self.var_sleep_enabled.get())
        qq.sleepMemeKeywords = (self.var_sleep_keywords.get() or '').strip()
        qq.sleepMemeReplyImage = (self.var_sleep_image.get() or '').strip()
        qq.sleepMemeCooldownSeconds = self._as_int(self.var_sleep_cooldown, 30)
        qq.sleepMemeOcr = bool(self.var_sleep_ocr.get())
        # --- 重连 ---
        rc = cfg.reconnect
        rc.enabled = bool(self.var_rc_enabled.get())
        rc.delaySeconds = max(0, self._as_int(self.var_rc_delay, 5))
        rc.maxAttempts = max(1, self._as_int(self.var_rc_max, 5))
        rc.kickLobbyEnabled = bool(self.var_rc_lobby.get())
        rc.kickLobbyDelaySeconds = max(0, self._as_int(self.var_rc_lobby_delay, 2))
        rc.proactiveEnabled = bool(self.var_rc_proactive.get())
        rc.proactiveIntervalSeconds = max(1, self._as_int(self.var_rc_proactive_interval, 300))
        rc.keepRetrying = bool(self.var_rc_keep.get())
        rc.keepRetryMaxMinutes = max(0, self._as_int(self.var_rc_keep_minutes, 0))
        rc.autoLobbyEnabled = bool(self.var_rc_autolobby.get())
        rc.autoLobbyIntervalSeconds = max(1, self._as_int(self.var_rc_autolobby_interval, 300))
        rc.onlineCheckEnabled = bool(self.var_rc_online.get())
        rc.onlineCheckIntervalSeconds = max(1, self._as_int(self.var_rc_online_interval, 60))
        rc.onlineReconnectIntervalSeconds = max(1, self._as_int(self.var_rc_online_reconnect, 30))
        rc.customTriggers = [line.strip() for line in
                             (self.rc_triggers_box.get('1.0', 'end') or '').splitlines()
                             if line.strip()] or ['You were kicked from lobby']
        # --- 点歌 ---
        song = cfg.song
        song.trigger = (self.var_song_trigger.get() or '').strip() or '[点歌]'
        song.stopWord = (self.var_song_stop_word.get() or '').strip() or '停止'
        song.replyEnabled = bool(self.var_song_reply_enabled.get())
        song.postPlayLink = bool(self.var_song_post_play_link.get())
        song.instantPlay = bool(self.var_song_instant_play.get())
        song.privatePlay = bool(self.var_song_private_play.get())
        song.modUrl = (self.var_song_mod_url.get() or '').strip()
        song.replyText = (self.var_song_reply_text.get() or '').strip()
        song.replyCooldownSeconds = self._as_int(self.var_song_reply_cooldown, 20)
        song.neteaseCookie = (self.var_song_netease_cookie.get() or '').strip()
        song.playText = (self.var_song_play_text.get() or '').strip()
        # --- 杂项 ---
        misc = cfg.misc
        misc.videoEnabled = bool(self.var_misc_video_enabled.get())
        keys = {'番剧追番榜': 'anime', 'B 站首页推荐': 'home', 'B 站首页热门': 'hot',
                'B 站排行榜': 'rank', 'B 站收藏夹': 'fav'}
        misc.videoSource = keys.get(self.var_misc_video_source.get(), 'anime')
        misc.videoCount = max(1, min(10, self._as_int(self.var_misc_video_count, 3)))
        misc.videoCooldownSeconds = max(0, self._as_int(self.var_misc_video_cooldown, 30))
        misc.videoTitle = (self.var_misc_video_title.get() or '').strip()
        misc.videoItemText = (self.var_misc_video_item.get() or '').strip()
        misc.videoCoolText = (self.var_misc_video_cool.get() or '').strip()
        misc.videoFailText = (self.var_misc_video_fail.get() or '').strip()
        misc.biliCookie = (self.var_misc_bili_cookie.get() or '').strip()
        misc.biliFavMediaId = self._as_int(self.var_misc_bili_fav_id, 0)
        misc.biliFavName = (self.var_misc_bili_fav_name.get() or '').strip()
        misc.luckEnabled = bool(self.var_misc_luck_enabled.get())
        misc.luckMax = max(10, self._as_int(self.var_misc_luck_max, 100))
        misc.luckText = (self.var_misc_luck_text.get() or '').strip()
        misc.checkinEnabled = bool(self.var_misc_checkin_enabled.get())
        misc.checkinMoneyMin = self._as_int(self.var_misc_checkin_money_min, 100)
        misc.checkinMoneyMax = self._as_int(self.var_misc_checkin_money_max, 300)
        misc.checkinStreakBonus = self._as_int(self.var_misc_checkin_streak_bonus, 0)
        misc.checkinAffinityBoostPercent = max(
            0, self._as_int(self.var_misc_checkin_aff_boost, 100))
        aff = getattr(cfg, 'affinity', None)
        if aff is not None:
            aff.enabled = bool(self.var_aff_enabled.get())
            aff.maxScore = max(0, self._as_int(self.var_aff_max, 1000))
            aff.chatGainMin = max(0, self._as_int(self.var_aff_chat_min, 1))
            aff.chatGainMax = max(0, self._as_int(self.var_aff_chat_max, 3))
            aff.chatCooldownSeconds = max(0, self._as_int(self.var_aff_chat_cool, 300))
            aff.songGain = max(0, self._as_int(self.var_aff_song_gain, 2))
            aff.videoGain = max(0, self._as_int(self.var_aff_video_gain, 2))
            aff.videoCooldownSeconds = max(0, self._as_int(self.var_aff_video_cool, 60))
            aff.dailyGain = max(0, self._as_int(self.var_aff_daily_gain, 1))
            aff.tierCount = max(0, self._as_int(self.var_aff_tier_count, 0))
        misc.checkinItem = (self.var_misc_checkin_item.get() or '').strip()
        misc.checkinItemCount = self._as_int(self.var_misc_checkin_item_count, 1)
        misc.checkinMoneyCmd = (self.var_misc_checkin_money_cmd.get() or '').strip()
        misc.checkinItemCmd = (self.var_misc_checkin_item_cmd.get() or '').strip()
        misc.checkinText = (self.var_misc_checkin_text.get() or '').strip()
        misc.checkinRepeatText = (self.var_misc_checkin_repeat.get() or '').strip()
        misc.checkinOffText = (self.var_misc_checkin_off.get() or '').strip()
        misc.qqBindEnabled = bool(self.var_misc_qqbind_enabled.get())
        misc.qqBindUnbindCooldownMinutes = self._as_int(self.var_misc_qqbind_unbind_cool, 10)
        misc.qqBindChangeCooldownMinutes = self._as_int(self.var_misc_qqbind_change_cool, 120)
        misc.qqCheckinPointsMin = self._as_int(self.var_misc_qqbind_points_min, 10)
        misc.qqCheckinPointsMax = self._as_int(self.var_misc_qqbind_points_max, 20)
        misc.qqPointExchangeRate = self._as_int(self.var_misc_qqbind_rate, 1)
        misc.qqPointExchangeCmd = (self.var_misc_qqbind_exchange_cmd.get() or '').strip()
        misc.qqBindSuccessText = (self.var_misc_qqbind_bind_ok.get() or '').strip()
        misc.qqUnbindSuccessText = (self.var_misc_qqbind_unbind_ok.get() or '').strip()
        misc.qqChangeSuccessText = (self.var_misc_qqbind_change_ok.get() or '').strip()
        misc.qqNotBoundText = (self.var_misc_qqbind_not_bound.get() or '').strip()
        misc.qqCheckinPointsText = (self.var_misc_qqbind_checkin_points.get() or '').strip()
        misc.qqPointsText = (self.var_misc_qqbind_points_text.get() or '').strip()
        misc.qqExchangeText = (self.var_misc_qqbind_exchange_text.get() or '').strip()
        misc.qqBindOffText = (self.var_misc_qqbind_off_text.get() or '').strip()
        misc.qqCheckinBroadcastText = (self.var_misc_qqbind_checkin_broadcast.get() or '').strip()
        misc.qqExchangeBroadcastText = (self.var_misc_qqbind_exchange_broadcast.get() or '').strip()
        misc.achievementEnabled = bool(self.var_misc_ach_enabled.get())
        misc.achievementTaskReward = self._as_int(self.var_misc_ach_task, 500)
        misc.achievementGoalReward = self._as_int(self.var_misc_ach_goal, 1000)
        misc.achievementChallengeReward = self._as_int(self.var_misc_ach_challenge, 1500)
        misc.achievementMoneyCmd = (self.var_misc_ach_cmd.get() or '').strip()
        misc.achievementText = (self.var_misc_ach_text.get() or '').strip()
        misc.tipEnabled = bool(self.var_misc_tip_enabled.get())
        misc.tipBroadcastText = (self.var_misc_tip_text.get() or '').strip()
        misc.makeupCardPrice = self._as_int(self.var_misc_makeup_price, 20)
        misc.doubleCardPrice1 = self._as_int(self.var_misc_double_p1, 50)
        misc.doubleCardPrice3 = self._as_int(self.var_misc_double_p3, 100)
        misc.doubleCardPrice5 = self._as_int(self.var_misc_double_p5, 188)
        misc.checkinTimeBonusEnabled = bool(self.var_misc_time_enabled.get())
        misc.checkinTimeSlots = (self.var_misc_time_slots.get() or '').strip()
        misc.helpLink = (self.var_misc_help_link.get() or '').strip()
        misc.helpLinkText = (self.var_misc_help_link_text.get() or '').strip()
        misc.fortuneEnabled = bool(self.var_fortune_enabled.get())
        misc.fortuneTitle = (self.var_fortune_title.get() or '').strip()
        misc.fortuneYiPrefix = (self.var_fortune_yi.get() or '').strip()
        misc.fortuneJiPrefix = (self.var_fortune_ji.get() or '').strip()
        misc.massGapSeconds = max(0.0, self._as_float(self.var_mass_gap, 0.5))
        misc.massSkipSelf = bool(self.var_misc_mass_skipself.get())
        misc.mcChatPrintEnabled = bool(self.var_receipt_enabled.get())
        misc.mcChatPrinterName = (self.var_receipt_printer.get() or '').strip()
        misc.mcChatPaperWidth = 80 if self._as_int(self.var_receipt_paper, 58) == 80 else 58
        misc.mcChatPrintIgnoreCommands = bool(self.var_misc_mcprint_ignore_cmd.get())
        misc.mcChatPrintMaxPerMinute = max(0, self._as_int(self.var_receipt_maxper, 20))
        misc.mcChatPrintDryRun = bool(self.var_receipt_dryrun.get())
        # --- 数据存储 ---
        cfg.storage = self._storage_vars_to_config()
        # --- 外观 ---
        theme = {'深色': 'dark', '浅色': 'light', '跟随系统': 'auto'}.get(
            self.var_theme.get(), 'auto')
        cfg.appearance.backgroundImage = (self.var_bg_image.get() or '').strip()
        cfg.appearance.backgroundDarkness = max(
            0, min(100, self._as_int(self.var_bg_darkness, 40)))
        cfg.appearance.textTheme = theme
        self._gather_features_config(cfg)

        ai.validate()
        cfg.validate()
        ok = ai.save()
        ok = cfg.save() and ok
        self.var_ai_enabled_cfg.set(enabled)
        try:
            self.controller.sync_roster_runtime()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.controller.set_ai_enabled(enabled)
        except Exception:  # noqa: BLE001
            pass
        reload_ai = getattr(self.controller, 'reload_ai_player', None)
        if callable(reload_ai):
            try:
                reload_ai()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.controller.apply_features()
        except Exception:  # noqa: BLE001
            pass
        return bool(ok)

    # ------------------------------------------------------------------
    def _on_save(self) -> None:
        if self._gather_config():
            self._append_log('设置已保存。')

    def _on_connect(self) -> None:
        if not self._gather_config():
            return
        self.controller.sync_roster_runtime()
        try:
            self.controller.apply_features()
        except Exception:  # noqa: BLE001
            pass
        self.controller.connect()
        self.status_label.configure(text='正在连接…', text_color='#4fc3f7')

    def _on_disconnect(self) -> None:
        self.controller.disconnect()
        self.status_label.configure(text='已断开', text_color='#b0bec5')

    def _on_ai_toggle(self) -> None:
        value = bool(self.var_ai.get())
        if hasattr(self, 'var_ai_enabled_cfg'):
            self.var_ai_enabled_cfg.set(value)
        if not self._gather_config():
            return
        self.controller.set_ai_enabled(value)

    def _on_ai_toggle_cfg(self) -> None:
        value = bool(self.var_ai_enabled_cfg.get())
        self.var_ai.set(value)
        self._on_ai_toggle()

    def _on_send_chat(self, var=None) -> None:
        source = var or self.var_chat
        text = (source.get() or '').strip()
        if not text:
            return
        self.controller.send_chat(text)
        source.set('')

    def _on_play_song(self) -> None:
        query = (self.var_song.get() or '').strip()
        if not query:
            return
        speed = (self.var_speed.get() or '1.0').strip()
        line = query + ('' if speed in ('', '1.0') else ' ' + speed)
        if not self.controller.connected:
            messagebox.showwarning(APP_TITLE, '还没连上服务器，先点「连接」。')
            return
        self.controller.send_chat(self._song_trigger() + line)
        self.controller.enqueue_song(query, '我', 'gui')
        self.var_song.set('')

    def _song_trigger(self) -> str:
        try:
            return (self.controller.config.song.trigger or '[点歌]').strip() or '[点歌]'
        except Exception:  # noqa: BLE001
            return '[点歌]'

    def _on_song_stop(self) -> None:
        self.controller.clear_song_queue()

    def _on_listen_list(self) -> None:
        self.controller.send_chat(self._song_trigger() + '一起听')

    def _on_song_help(self) -> None:
        self.controller.send_chat(self._song_trigger() + 'help')

    def _on_video(self) -> None:
        self.controller.send_chat(self._bot_trigger() + '视频推荐')

    def _on_lucky(self) -> None:
        self.controller.send_chat(self._bot_trigger() + '今日幸运值')

    def _on_checkin(self) -> None:
        self.controller.send_chat(self._bot_trigger() + '签到')

    def _bot_trigger(self) -> str:
        try:
            from .ai_player import _BRACKET_LITERAL, _compile_trigger, _split_top_level_commas
            regex = (self.controller.ai_config.triggerRegex or '').strip()
            for part in _split_top_level_commas(regex):
                if _BRACKET_LITERAL.fullmatch(part):
                    return part
                sample = _regex_sample(part)
                if sample:
                    try:
                        if _compile_trigger(part).search(sample):
                            return sample
                    except re.error:
                        return part
                return part
        except Exception:  # noqa: BLE001
            pass
        return '[AI]'

    def _on_mass(self) -> None:
        text = (self.var_mass.get() or '').strip()
        if not text:
            return
        self.controller.mass_message(text)
        self.var_mass.set('')

    def _open_link(self, url: str) -> None:
        if not links.open_url(url):
            messagebox.showwarning(APP_TITLE, '打开浏览器失败，请手动访问：' + url)

    def _open_legacy(self) -> None:
        root = Path(__file__).resolve().parent.parent
        main_py = root / 'main.py'
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable, '--legacy']
        else:
            if not main_py.exists():
                messagebox.showwarning(APP_TITLE, '找不到 main.py，无法启动旧界面。')
                return
            cmd = [sys.executable, str(main_py), '--legacy']
        try:
            subprocess.Popen(cmd, cwd=str(root))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, '启动旧界面失败：\n' + str(exc))
            return
        self._append_log('已打开旧界面（独立窗口），两个窗口不要同时连接同一服务器。', 'info')

    # ------------------------------------------------------------------
    def _set_scan_text(self, text: str) -> None:
        self.scan_box.configure(state='normal')
        self.scan_box.delete('1.0', 'end')
        self.scan_box.insert('end', text)
        self.scan_box.configure(state='disabled')

    def _on_scan(self) -> None:
        if self._scanning:
            return
        host = (self.var_scan_host.get() or self.var_host.get() or '').strip()
        if not host:
            messagebox.showwarning(APP_TITLE, '先填服务器地址')
            return
        mode = self.var_scan_mode.get()
        try:
            start = int((self.var_scan_start.get() or '25500').strip())
            end = int((self.var_scan_end.get() or '25600').strip())
        except ValueError:
            start, end = 25500, 25600
        self._scanning = True
        self._scan_stop = False
        self.scan_status.configure(text='正在扫描 ' + host + ' …')
        self._set_scan_text('')
        threading.Thread(target=self._scan_worker, args=(host, mode, start, end),
                         daemon=True).start()

    def _stop_scan(self) -> None:
        self._scan_stop = True

    def _scan_worker(self, host: str, mode: str, start: int, end: int) -> None:
        started = time.time()
        try:
            if mode == '自定义范围':
                ports: List[int] = list(range(max(1, start), min(65535, end) + 1))
            elif mode.startswith('全端口'):
                ports = list(range(1, 65536))
            else:
                ports = list(portscan.COMMON_PORTS)
            open_ports = portscan.scan(host, ports, timeout=0.35, workers=64,
                                       should_stop=lambda: self._scan_stop or self._closed)
            self.root.after(0, lambda: self.scan_status.configure(
                text='开放端口 %d 个，正在识别 Minecraft…' % len(open_ports)))
            rows: List[str] = []
            mc_rows: List[Dict[str, Any]] = []
            for port in open_ports:
                if self._scan_stop or self._closed:
                    break
                info = portscan.minecraft_status(host, port, timeout=2.0)
                if info:
                    mc_rows.append({'port': port, 'info': info})
                    rows.append('%-6s  [MC]  %-12s %s/%s  %s' % (
                        port, info.get('version') or '?', info.get('online'), info.get('max'),
                        (info.get('motd') or '').replace('\n', ' ')[:60]))
                else:
                    rows.append('%-6s  端口开放（不是 MC 或未响应 status）' % port)
            elapsed = time.time() - started
            summary = '扫描完成：%d 个开放端口，其中 %d 个是 Minecraft（%.1fs）' % (
                len(open_ports), len(mc_rows), elapsed)
            self.root.after(0, lambda: self._show_scan_results(summary, rows, mc_rows))
        except Exception as exc:  # noqa: BLE001
            message = '扫描出错：' + str(exc)
            self.root.after(0, lambda: self._show_scan_results(message, [], []))
        finally:
            self._scanning = False

    def _show_scan_results(self, summary: str, rows: List[str],
                           mc_rows: List[Dict[str, Any]]) -> None:
        self._last_scan_mc = mc_rows
        self.scan_status.configure(text=summary)
        self._set_scan_text('\n'.join(rows) + '\n' if rows else '（没有扫描到开放端口）\n')

    def _apply_scanned_port(self) -> None:
        rows = self._last_scan_mc or []
        if not rows:
            messagebox.showinfo(APP_TITLE, '还没扫到 Minecraft 端口')
            return
        port = rows[0]['port']
        self.var_port.set(str(port))
        messagebox.showinfo(APP_TITLE, '已把端口 ' + str(port) + ' 填到设置里')

    # ------------------------------------------------------------------
    def _append_log(self, text: str, level: str = 'info') -> None:
        self.log_box.configure(state='normal')
        self.log_box.insert('end', _fmt_time() + text + '\n')
        self.log_box.configure(state='disabled')
        self.log_box.see('end')
        if not getattr(self, '_from_backend', False):
            try:
                self.controller.record_log(text, level)
            except Exception:  # noqa: BLE001
                pass

    def _clear_log(self) -> None:
        self.log_box.configure(state='normal')
        self.log_box.delete('1.0', 'end')
        self.log_box.configure(state='disabled')

    def _handle_event(self, ev: Dict[str, Any]) -> None:
        kind = ev.get('kind')
        if kind == 'log':
            self._append_log(str(ev.get('message') or ''), str(ev.get('level') or 'info'))
        elif kind == 'chat':
            prefix = '[私聊] ' if ev.get('private') else ''
            self._append_log(prefix + str(ev.get('player') or '?') + ': '
                             + str(ev.get('content') or ''),
                             'private' if ev.get('private') else 'chat')
        elif kind == 'status':
            self.status_label.configure(text=str(ev.get('text') or ''), text_color='#4fc3f7')
        elif kind == 'spawn':
            who = ev.get('username') or ''
            self.status_label.configure(text=('已连接（%s）' % who).strip(),
                                        text_color='#7ddb7d')
        elif kind == 'disconnected':
            self.status_label.configure(text='已断开', text_color='#ff8a80')
        elif kind == 'reconnect':
            state = ev.get('state')
            if state == 'scheduled':
                self.status_label.configure(
                    text='掉线，%ss 后自动重连（%s/%s）' % (
                        ev.get('delay', 0), ev.get('attempt'), ev.get('max')),
                    text_color='#ffb74d')
            elif state == 'giveup':
                self.status_label.configure(text='自动重连已放弃', text_color='#ff6b6b')
        elif kind in ('printerProgress', 'printerResult'):
            self._update_printer_progress(ev)
        elif kind == 'printerAsk':
            self._ask_printer_error(ev)
        elif kind == 'pendingCheckin':
            self._show_pending_checkin(ev.get('items') or [])

    @staticmethod
    def _pending_banner_lines(items) -> List[str]:
        lines: List[str] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            qq = str(it.get('qq') or '').strip() or '未绑定QQ'
            player = str(it.get('player') or '?')
            summary = str(it.get('summary') or '').strip()
            row = f'QQ {qq} → {player}'
            if summary:
                row += f'（{summary}）'
            lines.append(row)
        return lines

    def _show_pending_checkin(self, items):
        """机器人进入服务器后：在窗口顶部显示未发放奖励提示条，不弹模态框。

        只有点「确定」才会在当前服务器发送；不在服务器时点确定不会误发，
        奖励继续保持「未发放」。点「取消」则标记为已发放（不发送）。
        """
        items = [it for it in (items or []) if isinstance(it, dict)]
        if not items:
            return
        self._pending_items = items
        self._render_pending_banner(
            '以下成员有未发放的签到奖励：\n' + '\n'.join(self._pending_banner_lines(items)) +
            '\n点「确定」在机器人当前所在服务器发送；点「取消」不再发放并标记已发放。')

    def _render_pending_banner(self, text: str) -> None:
        self.pending_banner_label.configure(text=text)
        if not self.pending_banner.winfo_ismapped():
            try:
                self.pending_banner.pack(fill='x', side='top', padx=12, pady=(8, 0),
                                         before=self.tabs)
            except Exception:  # noqa: BLE001
                self.pending_banner.pack(fill='x', side='top', padx=12, pady=(8, 0))

    def _refresh_pending_banner(self, prefix: str = '') -> None:
        try:
            items = self.controller.pending_checkin_groups()
        except Exception:  # noqa: BLE001
            items = []
        if not items:
            self._pending_items = []
            self.pending_banner.pack_forget()
            return
        self._pending_items = items
        text = '以下成员有未发放的签到奖励：\n' + '\n'.join(self._pending_banner_lines(items))
        if prefix:
            text += '\n' + prefix
        text += '\n点「确定」在机器人当前所在服务器发送；点「取消」不再发放并标记已发放。'
        self._render_pending_banner(text)

    def _confirm_pending_checkin(self):
        if not self._pending_items:
            return
        try:
            res = self.controller.resolve_pending_checkin(True, self._pending_items)
        except Exception as exc:  # noqa: BLE001
            self._render_pending_banner(f'发放失败：{exc}')
            return
        if isinstance(res, dict) and not res.get('ok'):
            self._render_pending_banner(str(res.get('message') or '发放失败'))
            return
        msg = str(res.get('message') or '已发送') if isinstance(res, dict) else '已发送'
        self._refresh_pending_banner('发送结果：' + msg)

    def _cancel_pending_checkin(self):
        if not self._pending_items:
            return
        try:
            res = self.controller.resolve_pending_checkin(False, self._pending_items)
        except Exception as exc:  # noqa: BLE001
            self._render_pending_banner(f'操作失败：{exc}')
            return
        if isinstance(res, dict) and not res.get('ok'):
            self._render_pending_banner(str(res.get('message') or '操作失败'))
            return
        self._refresh_pending_banner()

    def _refresh_song(self) -> None:
        try:
            state = self.controller.song_state()
        except Exception:  # noqa: BLE001
            return
        current = state.get('current') or {}
        if current:
            self.song_now_label.configure(
                text='正在播放：%s - %s（%s 点）' % (
                    current.get('title') or '?', current.get('artist') or '?',
                    current.get('who') or '?'))
        else:
            self.song_now_label.configure(text='当前没有在放歌')
        queue = state.get('queue') or []
        lines = []
        for index, item in enumerate(queue[:30]):
            lines.append('%2d. %s - %s（%s 点）' % (
                index + 1, item.get('title') or '?', item.get('artist') or '?',
                item.get('who') or '?'))
        text = '\n'.join(lines) if lines else '（队列为空）'
        if text != self._last_song_text:
            self._last_song_text = text
            self.song_queue_box.configure(state='normal')
            self.song_queue_box.delete('1.0', 'end')
            self.song_queue_box.insert('end', text)
            self.song_queue_box.configure(state='disabled')

    def _poll(self) -> None:
        if self._closed:
            return
        self._from_backend = True
        try:
            for ev in self.controller.drain_ui(200):
                self._handle_event(ev)
            self._refresh_song()
        except Exception as exc:  # noqa: BLE001
            print('[ctk] poll error:', exc)
        finally:
            self._from_backend = False
        self.root.after(200, self._poll)

    def _on_close(self) -> None:
        self._closed = True
        self._scan_stop = True
        try:
            self.controller.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> None:
        self._append_log('欢迎使用 ' + APP_TITLE + ' ' + VERSION)
        self._append_log('支持与工单：' + links.SUPPORT_URL
                         + '    开发者博客：' + links.BLOG_URL)
        self.root.mainloop()


def main() -> None:
    app = CtkApp()
    app.run()
