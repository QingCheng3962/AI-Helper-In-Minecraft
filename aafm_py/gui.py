"""tkinter GUI for the headless AI-player bot.

Three pages:
  1. 设置页     - Minecraft server + login (offline / LittleSkin / Microsoft)
                 + AI API + 辅助功能(quiz / autoeat)
  2. 玩家配置页  - AI player chat behaviour (prompt / triggers / filters / image)
  3. 游戏输出页  - live game & chat output, chat input
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from typing import Any, Dict, List

from .config import (AiPlayerConfig, AppConfig, AUTH_PROFILE_FILE,
                     DEFAULT_BASE_URLS, DEFAULT_LITTLESKIN_REDIRECT_PORT,
                     TEMPLATE_ASSISTANT, TEMPLATE_BUDDY, PromptTemplateManager,
                     load_auth_profile)
from .controller import Controller, BASE_DIR
from . import docbook, links, portscan

TEMPLATE_BUILTINS = {
    '聊天搭子': TEMPLATE_BUDDY,
    '助手': TEMPLATE_ASSISTANT,
}


def _build_templates() -> dict:
    tpls = dict(TEMPLATE_BUILTINS)
    for t in PromptTemplateManager.get_all():
        if t.get('name') and t.get('prompt'):
            tpls[t['name']] = t['prompt']
    return tpls


_PROVIDERS = ['openai', 'deepseek', 'moonshot', 'anthropic', 'ollama']

_THEME_AUTO = '自动（按背景）'
_THEME_LIGHT = '浅色背景（黑字）'
_THEME_DARK = '深色背景（白字）'
_THEME_LABEL_TO_VALUE = {_THEME_AUTO: 'auto', _THEME_LIGHT: 'light', _THEME_DARK: 'dark'}
_THEME_VALUE_TO_LABEL = {v: k for k, v in _THEME_LABEL_TO_VALUE.items()}


class ScrollFrame(ttk.Frame):
    """A vertically scrollable ttk frame."""

    def __init__(self, parent, *args, **kwargs):
        super().__init__(parent, *args, **kwargs)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.vsb = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.vsb.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.inner = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor='nw')

        self.inner.bind('<Configure>', lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>', lambda e: self.canvas.itemconfigure(
            self._window, width=e.width))
        self.canvas.bind('<Enter>', self._bind_wheel)
        self.canvas.bind('<Leave>', self._unbind_wheel)

    def _bind_wheel(self, _e):
        self.canvas.bind_all('<MouseWheel>', self._on_wheel)

    def _unbind_wheel(self, _e):
        self.canvas.unbind_all('<MouseWheel>')

    def _on_wheel(self, e):
        self.canvas.yview_scroll(int(-1 * (e.delta / 120)), 'units')


class AiPlayerGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.controller = Controller()
        self.root.title('Aafm AI 玩家 - 无客户端机器人')
        self.root.geometry('900x680')
        self.root.minsize(780, 580)

        self._tick = 0
        self._relogin_pending = False
        self._relogin_baseline = None
        self._relogin_stable_since = 0.0
        self._bg_image = None
        self._bg_photo = None
        self._bg_resize_job = None
        self._palette = None
        self._pending_items: List[Dict[str, Any]] = []
        self._build_background()
        self._build_toolbar()
        self._build_notebook()
        self._load_config_into_widgets()
        self._apply_theme()
        self.root.bind('<Configure>', self._on_root_configure)
        self.root.after(80, self._refresh_background_image)

        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self.root.after(100, self._poll_ui)

    # ------------------------------------------------------------------
    # Background image / theming
    # ------------------------------------------------------------------
    def _build_background(self) -> None:
        self.bg_canvas = tk.Canvas(self.root, highlightthickness=0, bd=0)
        self.bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)

    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        if self._bg_resize_job is not None:
            try:
                self.root.after_cancel(self._bg_resize_job)
            except Exception:  # noqa: BLE001
                pass
        self._bg_resize_job = self.root.after(200, self._render_background)

    def _background_brightness(self) -> float:
        """Average brightness (0-1) of the loaded background image."""
        if self._bg_image is None:
            return 0.12
        try:
            small = self._bg_image.resize((1, 1))
            r, g, b = small.getpixel((0, 0))
            return (r + g + b) / 3.0 / 255.0
        except Exception:  # noqa: BLE001
            return 0.12

    def _use_dark_theme(self) -> bool:
        """True => dark background with white text; False => light with black text."""
        theme = self.controller.config.appearance.textTheme
        if theme == 'light':
            return False
        if theme == 'dark':
            return True
        darkness = max(0, min(100, self.controller.config.appearance.backgroundDarkness)) / 100.0
        return self._background_brightness() * (1.0 - darkness) <= 0.5

    def _palette_for(self, dark: bool) -> dict:
        if dark:
            return {'bg': '#141414', 'panel': '#232323', 'fg': '#e8e8e8',
                    'muted': '#9a9a9a', 'field': '#2d2d30', 'select': '#0d5a8a',
                    'text_bg': '#1b1b1b', 'border': '#3f3f46', 'accent': '#4fc3f7'}
        return {'bg': '#e9e9e9', 'panel': '#f7f7f7', 'fg': '#111111',
                'muted': '#5a5a5a', 'field': '#ffffff', 'select': '#bcdcf5',
                'text_bg': '#ffffff', 'border': '#bdbdbd', 'accent': '#1565c0'}

    def _apply_theme(self) -> None:
        dark = self._use_dark_theme()
        pal = self._palette_for(dark)
        self._palette = pal

        self.root.configure(bg=pal['bg'])
        if self.bg_canvas is not None:
            self.bg_canvas.configure(bg=pal['bg'])

        style = ttk.Style(self.root)
        try:
            style.theme_use('clam')
        except Exception:  # noqa: BLE001
            pass

        style.configure('.', background=pal['panel'], foreground=pal['fg'],
                        fieldbackground=pal['field'], bordercolor=pal['border'],
                        lightcolor=pal['panel'], darkcolor=pal['panel'])
        style.configure('TFrame', background=pal['panel'])
        style.configure('TLabel', background=pal['panel'], foreground=pal['fg'])
        style.configure('TLabelframe', background=pal['panel'], bordercolor=pal['border'])
        style.configure('TLabelframe.Label', background=pal['panel'], foreground=pal['accent'])
        style.configure('TButton', background=pal['field'], foreground=pal['fg'],
                        bordercolor=pal['border'], focuscolor=pal['panel'])
        style.map('TButton',
                  background=[('active', pal['select']), ('pressed', pal['select'])],
                  foreground=[('disabled', pal['muted'])])
        style.configure('TCheckbutton', background=pal['panel'], foreground=pal['fg'])
        style.map('TCheckbutton', background=[('active', pal['panel'])])
        style.configure('TRadiobutton', background=pal['panel'], foreground=pal['fg'])
        style.map('TRadiobutton', background=[('active', pal['panel'])])
        style.configure('TEntry', fieldbackground=pal['field'], foreground=pal['fg'],
                        insertcolor=pal['fg'])
        style.configure('TCombobox', fieldbackground=pal['field'], foreground=pal['fg'],
                        background=pal['field'], arrowcolor=pal['fg'], bordercolor=pal['border'])
        style.map('TCombobox',
                  fieldbackground=[('readonly', pal['field'])],
                  foreground=[('readonly', pal['fg'])])
        style.configure('TNotebook', background=pal['bg'], bordercolor=pal['border'])
        style.configure('TNotebook.Tab', background=pal['panel'], foreground=pal['muted'],
                        padding=(12, 6))
        style.map('TNotebook.Tab',
                  background=[('selected', pal['select'])],
                  foreground=[('selected', pal['fg'])])
        style.configure('TScrollbar', background=pal['panel'], troughcolor=pal['bg'],
                        bordercolor=pal['border'], arrowcolor=pal['fg'])
        style.configure('TSeparator', background=pal['border'])
        style.configure('TScale', background=pal['panel'], troughcolor=pal['field'])

        self._theme_tk_widgets(self.root, pal)
        self._configure_log_tags(pal)

    def _theme_tk_widgets(self, widget, pal) -> None:
        for child in widget.winfo_children():
            if isinstance(child, tk.Text):
                child.configure(bg=pal['text_bg'], fg=pal['fg'],
                                insertbackground=pal['fg'])
            elif isinstance(child, tk.Listbox):
                child.configure(bg=pal['field'], fg=pal['fg'],
                                selectbackground=pal['select'], selectforeground=pal['fg'])
            elif isinstance(child, tk.Canvas):
                child.configure(bg=pal['panel'])
            self._theme_tk_widgets(child, pal)

    def _configure_log_tags(self, pal) -> None:
        self.log_text.tag_configure('info', foreground=pal['muted'])
        self.log_text.tag_configure('warn', foreground='#e8a13a')
        self.log_text.tag_configure('error', foreground='#e05555')
        self.log_text.tag_configure('ai', foreground=pal['accent'])
        self.log_text.tag_configure('sent', foreground='#4caf50')
        self.log_text.tag_configure('quiz', foreground='#c9a227')
        self.log_text.tag_configure('chat', foreground=pal['fg'])
        self.log_text.tag_configure('private', foreground='#c85fb0')
        self.log_text.tag_configure('msa', foreground='#3fa86a')
        self.log_text.tag_configure('qq', foreground='#9a6fd0')
        self.log_text.tag_configure('song', foreground='#4dd0e1')

    def _refresh_background_image(self) -> None:
        """(Re)load the configured background image from disk."""
        path = (self.controller.config.appearance.backgroundImage or '').strip()
        image = None
        if path and os.path.exists(path):
            try:
                from PIL import Image
                image = Image.open(path).convert('RGB')
            except Exception:  # noqa: BLE001
                image = None
        self._bg_image = image
        self._apply_theme()
        self._render_background()

    def _render_background(self) -> None:
        self._bg_resize_job = None
        if self.bg_canvas is None:
            return
        self.bg_canvas.delete('all')
        pal = self._palette or self._palette_for(True)
        if self._bg_image is None:
            self.bg_canvas.configure(bg=pal['bg'])
            return
        try:
            from PIL import Image, ImageTk
            width = max(1, self.root.winfo_width())
            height = max(1, self.root.winfo_height())
            img = self._bg_image
            scale = max(width / img.width, height / img.height)
            new_w = max(1, int(img.width * scale) + 1)
            new_h = max(1, int(img.height * scale) + 1)
            resized = img.resize((new_w, new_h), Image.LANCZOS)
            left = (new_w - width) // 2
            top = (new_h - height) // 2
            cropped = resized.crop((left, top, left + width, top + height))
            darkness = max(0, min(100, self.controller.config.appearance.backgroundDarkness))
            if darkness > 0:
                overlay = Image.new('RGB', cropped.size, (0, 0, 0))
                cropped = Image.blend(cropped, overlay, darkness / 100.0)
            self._bg_photo = ImageTk.PhotoImage(cropped)
            self.bg_canvas.create_image(0, 0, anchor='nw', image=self._bg_photo)
        except Exception:  # noqa: BLE001
            self._bg_image = None
            self.bg_canvas.configure(bg=pal['bg'])

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(side='top', fill='x', padx=12, pady=(12, 4))

        self.status_label = ttk.Label(bar, text='未连接', font=('Segoe UI', 10, 'bold'),
                                      foreground='#999999')
        self.status_label.pack(side='left')

        self.connect_btn = ttk.Button(bar, text='连接', command=self._on_connect)
        self.connect_btn.pack(side='left', padx=(16, 4))
        self.disconnect_btn = ttk.Button(bar, text='断开', command=self._on_disconnect,
                                         state='disabled')
        self.disconnect_btn.pack(side='left', padx=4)

        ttk.Separator(bar, orient='vertical').pack(side='left', fill='y', padx=12)

        self.ai_enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text='AI 玩家开关', variable=self.ai_enabled,
                        command=self._on_ai_enabled).pack(side='left', padx=4)
        ttk.Button(bar, text='重开上下文', command=self._on_clear_context).pack(side='left', padx=4)
        ttk.Button(bar, text='保存设置', command=self._on_save).pack(side='left', padx=4)

        # 右侧：端口扫描 + 官方链接（和新的 CustomTkinter 界面保持一致）
        ttk.Button(bar, text='开发者博客',
                   command=lambda: self._open_link(links.BLOG_URL, '开发者博客')).pack(
            side='right', padx=(4, 0))
        ttk.Button(bar, text='支持与工单',
                   command=lambda: self._open_link(links.SUPPORT_URL, '支持与工单')).pack(
            side='right', padx=4)
        ttk.Button(bar, text='端口扫描', command=self._on_port_scan).pack(side='right', padx=4)

        # 未发放签到奖励提示条（非模态，不阻塞任何界面操作；默认隐藏）
        self.pending_banner = ttk.Frame(self.root, padding=(10, 6), relief='solid', borderwidth=1)
        self.pending_banner_label = ttk.Label(self.pending_banner, text='', justify='left',
                                              wraplength=560)
        self.pending_banner_label.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.pending_confirm_btn = ttk.Button(self.pending_banner, text='确定',
                                              command=self._confirm_pending_checkin)
        self.pending_confirm_btn.pack(side='right', padx=(6, 0))
        self.pending_cancel_btn = ttk.Button(self.pending_banner, text='取消',
                                             command=self._cancel_pending_checkin)
        self.pending_cancel_btn.pack(side='right', padx=(6, 0))

    def _build_notebook(self) -> None:
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill='both', expand=True, padx=12, pady=(0, 12))

        self._build_settings_tab()
        self._build_ai_tab()
        self._build_player_tab()
        self._build_docbook_tab()
        self._build_song_tab()
        self._build_misc_tab()
        self._build_roster_tab()
        self._build_qq_tab()
        self._build_reconnect_tab()
        self._build_features_tab()
        self._build_appearance_tab()
        self._build_output_tab()
        self._maybe_autotest()

    def _maybe_autotest(self) -> None:
        """仅用于自动化验收（AHIM_AUTOTEST=stock/write），日常运行不会触发。"""
        mode = (os.environ.get('AHIM_AUTOTEST') or '').strip().lower()
        if not mode:
            return
        self._autotest_trace_file = os.path.join(BASE_DIR, 'autotest_trace.txt')
        original_append_log = self._append_log

        def tee(text: str, tag: str = 'info') -> None:
            original_append_log(text, tag)
            try:
                with open(self._autotest_trace_file, 'a', encoding='utf-8') as fh:
                    fh.write(f'{time.strftime("%H:%M:%S")} [{tag}] {text}\n')
            except Exception:  # noqa: BLE001
                pass

        self._append_log = tee
        self.root.after(200, lambda: self.notebook.select(3))  # 文档转书
        self.root.after(3000, self._on_connect)
        if mode == 'stock':
            self.root.after(25000, self._on_check_book_stock)
        elif mode == 'write':
            self.root.after(25000, self._on_check_book_stock)
            self.root.after(32000, self._on_write_book)

    # ------------------------------------------------------------------
    # Tab 1: 设置 (Minecraft 服务器 + 登录方式)
    # ------------------------------------------------------------------
    def _build_settings_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 设置 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        frm = sc.inner

        # --- Server ---
        server = ttk.LabelFrame(frm, text='Minecraft 服务器', padding=8)
        server.pack(fill='x', pady=(0, 8))

        self.var_host = tk.StringVar()
        self.var_port = tk.StringVar()
        self.var_version = tk.StringVar()
        self.var_brand = tk.StringVar()
        self.var_view = tk.StringVar()

        row = 0
        self._entry(server, row, '地址', self.var_host); row += 1
        self._entry(server, row, '端口', self.var_port); row += 1
        self._entry(server, row, '版本', self.var_version); row += 1
        self._entry(server, row, '品牌', self.var_brand); row += 1
        self._entry(server, row, '视距', self.var_view); row += 1

        # --- Login ---
        auth = ttk.LabelFrame(frm, text='登录方式', padding=8)
        auth.pack(fill='x', pady=(0, 8))

        self.var_auth_type = tk.StringVar(value='offline')
        radios = ttk.Frame(auth)
        radios.grid(row=0, column=0, columnspan=4, sticky='w', padx=4, pady=2)
        ttk.Radiobutton(radios, text='离线模式', variable=self.var_auth_type,
                        value='offline', command=self._on_auth_type_changed).pack(side='left', padx=(0, 8))
        ttk.Radiobutton(radios, text='LittleSkin', variable=self.var_auth_type,
                        value='littleskin', command=self._on_auth_type_changed).pack(side='left', padx=(0, 8))
        ttk.Radiobutton(radios, text='正版（微软账户）', variable=self.var_auth_type,
                        value='microsoft', command=self._on_auth_type_changed).pack(side='left')

        # Common username row
        ttk.Label(auth, text='用户名').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.var_username = tk.StringVar()
        ttk.Entry(auth, textvariable=self.var_username, width=30).grid(
            row=1, column=1, columnspan=3, sticky='we', padx=4, pady=3)
        self.username_hint = ttk.Label(auth, text='离线模式下的进服名称', foreground='#888888')
        self.username_hint.grid(row=1, column=4, sticky='w', padx=4, pady=3)

        # --- LittleSkin specific frame ---
        self.ls_frame = ttk.LabelFrame(auth, text='LittleSkin 设置', padding=6)
        self.ls_frame.grid(row=2, column=0, columnspan=5, sticky='we', padx=2, pady=(4, 2))

        self.var_site = tk.StringVar()
        self.var_client_id = tk.StringVar()
        self.var_client_secret = tk.StringVar()
        self.var_redirect_port = tk.StringVar()
        self._entry(self.ls_frame, 0, '站点地址', self.var_site,
                    hint='例 https://littleskin.cn')
        self._entry(self.ls_frame, 1, 'Client ID', self.var_client_id, col=2)
        self._entry(self.ls_frame, 2, 'Client Secret', self.var_client_secret, col=0, show='*')
        self._entry(self.ls_frame, 3, '回调端口', self.var_redirect_port, col=2)
        ttk.Button(self.ls_frame, text='LittleSkin 登录', command=self._on_littleskin_login).grid(
            row=4, column=0, columnspan=4, sticky='w', padx=4, pady=(6, 2))
        self.auth_profile_label = ttk.Label(self.ls_frame, text='未登录', foreground='#888888')
        self.auth_profile_label.grid(row=5, column=0, columnspan=5, sticky='w', padx=4)
        self.ls_frame.columnconfigure(1, weight=1)
        self.ls_frame.columnconfigure(3, weight=1)

        # --- Microsoft specific frame ---
        self.ms_frame = ttk.LabelFrame(auth, text='正版（微软）登录', padding=6)
        self.ms_frame.grid(row=3, column=0, columnspan=5, sticky='we', padx=2, pady=(4, 2))

        self.var_profiles_folder = tk.StringVar()
        ttk.Label(self.ms_frame, text='缓存目录（留空=默认）').grid(
            row=0, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(self.ms_frame, textvariable=self.var_profiles_folder, width=34).grid(
            row=0, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Button(self.ms_frame, text='正版登录（微软）', command=self._on_msa_login).grid(
            row=1, column=0, columnspan=3, sticky='w', padx=4, pady=(2, 4))
        ttk.Label(self.ms_frame,
                  text='提示：用户名将作为该账户的缓存标识；登录一次后自动静默复用，'
                       '账号须已拥有 Minecraft。',
                  foreground='#888888', wraplength=480, justify='left').grid(
            row=2, column=0, columnspan=4, sticky='w', padx=4, pady=(0, 2))
        self.ms_profile_label = ttk.Label(self.ms_frame, text='未登录', foreground='#888888')
        self.ms_profile_label.grid(row=3, column=0, columnspan=4, sticky='w', padx=4)

        auth.columnconfigure(1, weight=1)

        self._build_logforward_frame(frm)

    def _build_logforward_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='日志转发到 MC（可选项）', padding=8)
        frm.pack(fill='x', pady=(8, 0))

        self.var_logfwd_enabled = tk.BooleanVar(value=False)
        self.var_logfwd_format = tk.StringVar()
        self.var_logfwd_error = tk.BooleanVar(value=True)
        self.var_logfwd_warn = tk.BooleanVar(value=False)

        ttk.Checkbutton(frm, text='启用：把日志转发到 MC 公共聊天',
                        variable=self.var_logfwd_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)

        ttk.Label(frm, text='转发级别').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        ttk.Checkbutton(frm, text='错误', variable=self.var_logfwd_error).grid(
            row=1, column=1, sticky='w', padx=4)
        ttk.Checkbutton(frm, text='警告', variable=self.var_logfwd_warn).grid(
            row=1, column=2, sticky='w', padx=4)

        ttk.Label(frm, text='播报格式').grid(row=2, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_logfwd_format, width=46).grid(
            row=2, column=1, columnspan=3, sticky='we', padx=4, pady=3)
        ttk.Label(frm, text='占位符 {log}=日志内容；默认 &7Log -> &c{log}',
                  foreground='#888888').grid(
            row=3, column=0, columnspan=4, sticky='w', padx=4)
        frm.columnconfigure(1, weight=1)

    # ------------------------------------------------------------------
    # Tab 2: AI 配置 (AI API + 辅助功能)
    # ------------------------------------------------------------------
    def _build_ai_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' AI 配置 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        frm = sc.inner

        # --- AI API ---
        api = ttk.LabelFrame(frm, text='AI API（OpenAI 兼容端点，含 Anthropic）', padding=8)
        api.pack(fill='x', pady=(0, 8))

        self.var_provider = tk.StringVar()
        self.var_base_url = tk.StringVar()
        self.var_api_key = tk.StringVar()
        self.var_model = tk.StringVar()
        self.var_temperature = tk.StringVar()
        self.var_max_tokens = tk.StringVar()
        self.var_timeout = tk.StringVar()
        self.var_retry = tk.StringVar()

        row = 0
        ttk.Label(api, text='提供方').grid(row=row, column=0, sticky='w', padx=4, pady=3)
        self.provider_box = ttk.Combobox(api, textvariable=self.var_provider, values=_PROVIDERS)
        self.provider_box.grid(row=row, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        self.provider_box.bind('<<ComboboxSelected>>', lambda e: self._on_provider_changed())
        row += 1
        self._entry(api, row, 'API 地址', self.var_base_url, hint='留空则使用提供方默认'); row += 1
        self._entry(api, row, 'API 密钥', self.var_api_key, show='*'); row += 1
        self._entry(api, row, '模型', self.var_model); row += 1
        self._entry(api, row, '温度 (0-2)', self.var_temperature); row += 1
        self._entry(api, row, '最大 Token', self.var_max_tokens); row += 1
        self._entry(api, row, '超时秒', self.var_timeout); row += 1
        self._entry(api, row, '重试次数', self.var_retry); row += 1

        ttk.Label(api, text='提示：Ollama 本地模型可留空 API 密钥；baseUrl 形如 '
                            'https://api.deepseek.com/v1', foreground='#888888').grid(
            row=row, column=0, columnspan=5, sticky='w', padx=4, pady=(4, 0))

        # --- 辅助功能 ---
        extra = ttk.LabelFrame(frm, text='辅助功能', padding=8)
        extra.pack(fill='x')
        self.var_quiz = tk.BooleanVar(value=True)
        self.var_autoeat = tk.BooleanVar(value=True)
        ttk.Checkbutton(extra, text='答题（Quiz 自动答题）', variable=self.var_quiz,
                        command=lambda: self._on_extra('quiz', self.var_quiz.get())).pack(side='left')
        ttk.Checkbutton(extra, text='自动进食（AutoEat）', variable=self.var_autoeat,
                        command=lambda: self._on_extra('autoeat', self.var_autoeat.get())).pack(
            side='left', padx=16)

        self._build_search_frame(frm)

    def _build_search_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='联网搜索（AI 需要时自动搜并参考）', padding=8)
        frm.pack(fill='x', pady=(8, 0))

        self.var_search_enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(frm, text='启用联网搜索', variable=self.var_search_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)

        self.var_search_provider = tk.StringVar(value='bing')
        ttk.Label(frm, text='后端').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        ttk.Combobox(frm, textvariable=self.var_search_provider, state='readonly',
                     values=['bing', 'duckduckgo', 'custom'], width=12).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='bing/duckduckgo=免Key；custom=填下面的 API（国内推荐 bing）',
                  foreground='#888888').grid(row=1, column=2, columnspan=2, sticky='w', padx=4)

        self.var_search_url = tk.StringVar()
        self.var_search_key = tk.StringVar()
        self._entry(frm, 2, 'API 地址', self.var_search_url, hint='custom 时才需要')
        self._entry(frm, 3, 'API 密钥', self.var_search_key, show='*')

        self.var_search_n = tk.StringVar()
        self._entry(frm, 4, '结果条数', self.var_search_n)

        self.var_search_regex = tk.StringVar()
        ttk.Label(frm, text='触发正则').grid(row=5, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_search_regex, width=64).grid(
            row=5, column=1, columnspan=3, sticky='we', padx=4, pady=3)
        ttk.Label(frm, text='命中该正则的消息会先联网搜索（留空=默认关键词）',
                  foreground='#888888').grid(row=6, column=0, columnspan=4, sticky='w', padx=4)
        frm.columnconfigure(1, weight=1)

    # ------------------------------------------------------------------
    # Tab: 文档转书
    # ------------------------------------------------------------------
    def _build_docbook_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 文档转书 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        frm = ttk.LabelFrame(
            sc.inner,
            text='上传 .docx / .doc / .txt，转换为游戏内的书与笔（书与笔）',
            padding=8)
        frm.pack(fill='x', pady=(8, 0))

        self.var_book_file = tk.StringVar()
        self.var_book_pagelines = tk.StringVar(value='14')
        self.var_book_perbook = tk.StringVar(value='100')
        self.var_book_start = tk.StringVar()
        self.var_book_endtext = tk.StringVar()
        self.var_book_enddrop = tk.BooleanVar(value=False)
        self.var_book_autoget = tk.BooleanVar(value=True)
        self.var_book_sign = tk.BooleanVar(value=False)
        self.var_book_title = tk.StringVar()
        self.var_book_startbook = tk.StringVar(value='1')

        ttk.Label(frm, text='文档文件').grid(row=0, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_book_file, width=56).grid(
            row=0, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Button(frm, text='选择文件…', command=self._on_choose_book_file).grid(
            row=0, column=3, sticky='w', padx=4, pady=3)

        ttk.Label(frm, text='每页最大行数（Java 上限 14）').grid(
            row=1, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_book_pagelines, width=8).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='每本书最大页数').grid(row=1, column=2, sticky='e', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_book_perbook, width=8).grid(
            row=1, column=3, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='（每页 1024 字为游戏硬上限，自动保证；分页只按行数）',
                  foreground='#888888').grid(row=1, column=4, columnspan=2, sticky='w', padx=4, pady=3)

        ttk.Label(frm, text='开始提示（进服发言，可留空）').grid(
            row=2, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_book_start).grid(
            row=2, column=1, columnspan=5, sticky='we', padx=4, pady=3)

        ttk.Checkbutton(frm, text='写完后把书丢出（多本书时，非最后一本会自动丢出）',
                        variable=self.var_book_enddrop).grid(
            row=3, column=0, columnspan=6, sticky='w', padx=4, pady=3)

        ttk.Label(frm, text='结束提示（写完发言，可留空）').grid(
            row=4, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_book_endtext).grid(
            row=4, column=1, columnspan=5, sticky='we', padx=4, pady=3)

        ttk.Checkbutton(frm, text='创造模式下缺少书与笔时自动获取',
                        variable=self.var_book_autoget).grid(
            row=5, column=0, columnspan=6, sticky='w', padx=4, pady=3)

        signrow = ttk.Frame(frm)
        signrow.grid(row=6, column=0, columnspan=6, sticky='we', padx=4, pady=3)
        ttk.Checkbutton(signrow, text='编辑为成书（署名）',
                        variable=self.var_book_sign).pack(side='left')
        ttk.Label(signrow, text='　书名模板（{number}=第几本，只含数字）：').pack(side='left')
        ttk.Entry(signrow, textvariable=self.var_book_title, width=40).pack(
            side='left', fill='x', expand=True)
        ttk.Label(signrow, text='　例：资本论 P{number}',
                  foreground='#888888').pack(side='left')

        btns = ttk.Frame(frm)
        btns.grid(row=7, column=0, columnspan=6, sticky='w', pady=(6, 0))
        ttk.Button(btns, text='预览分页', command=self._on_preview_book).pack(
            side='left', padx=(0, 6))
        ttk.Button(btns, text='写入书与笔', command=self._on_write_book).pack(
            side='left', padx=(0, 6))
        ttk.Button(btns, text='检查背包书与笔', command=self._on_check_book_stock).pack(
            side='left', padx=(0, 6))
        ttk.Button(btns, text='清空书与笔内容', command=self._on_clear_book).pack(side='left')

        ctl = ttk.Frame(frm)
        ctl.grid(row=8, column=0, columnspan=6, sticky='w', pady=(4, 0))
        ttk.Button(ctl, text='暂停', command=lambda: self._on_book_control('pause')).pack(
            side='left', padx=(0, 6))
        ttk.Button(ctl, text='停止', command=lambda: self._on_book_control('stop')).pack(
            side='left', padx=(0, 6))
        ttk.Button(ctl, text='重新写入', command=self._on_rewrite_book).pack(
            side='left', padx=(0, 6))
        ttk.Button(ctl, text='从未写入的地方开始写入',
                   command=self._on_continue_book).pack(side='left', padx=(0, 12))
        ttk.Label(ctl, text='从第').pack(side='left')
        ttk.Entry(ctl, textvariable=self.var_book_startbook, width=6).pack(side='left', padx=2)
        ttk.Label(ctl, text='册开始').pack(side='left', padx=(0, 4))
        ttk.Button(ctl, text='从该册开始写入',
                   command=self._on_start_from_book).pack(side='left')

        self.book_progress_label = ttk.Label(
            frm, text='进度：未开始', foreground='#888888')
        self.book_progress_label.grid(row=9, column=0, columnspan=6, sticky='w', padx=4, pady=(4, 0))

        ttk.Label(sc.inner, text='分页预览（已按书页宽度自动换行、自动翻页）').pack(
            anchor='w', padx=4, pady=(10, 2))
        self.book_preview = tk.Text(sc.inner, height=14, wrap='word',
                                    font=('Consolas', 9), state='disabled')
        self.book_preview.pack(fill='both', expand=True, padx=4, pady=(0, 4))
        frm.columnconfigure(1, weight=1)
        frm.columnconfigure(3, weight=0)

    # ------------------------------------------------------------------
    # Tab: 玩家资料库
    # ------------------------------------------------------------------
    # Tab: 点歌 (客户端 Mod 方案)
    # ------------------------------------------------------------------
    def _build_song_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 点歌 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)

        basic = ttk.LabelFrame(sc.inner, text='点歌（客户端 Mod：玩家发 [点歌]歌名 即本地播放）', padding=8)
        basic.pack(fill='x', pady=(8, 0))

        self.var_song_trigger = tk.StringVar(value='[点歌]')
        self.var_song_stop_word = tk.StringVar(value='停止')
        self.var_song_query = tk.StringVar()
        self.var_song_reply_enabled = tk.BooleanVar(value=True)
        self.var_song_post_play_link = tk.BooleanVar(value=True)
        self.var_song_instant_play = tk.BooleanVar(value=True)
        self.var_song_private_play = tk.BooleanVar(value=True)
        self.var_song_mod_url = tk.StringVar()
        self.var_song_reply_text = tk.StringVar()
        self.var_song_reply_cooldown = tk.StringVar()

        row = ttk.Frame(basic)
        row.pack(fill='x', pady=3)
        ttk.Label(row, text='触发词').pack(side='left')
        ttk.Entry(row, textvariable=self.var_song_trigger, width=10).pack(
            side='left', padx=(4, 10))
        ttk.Label(row, text='停止词').pack(side='left')
        ttk.Entry(row, textvariable=self.var_song_stop_word, width=6).pack(
            side='left', padx=(4, 10))
        ttk.Label(row, text='让机器人点歌').pack(side='left')
        song_entry = ttk.Entry(row, textvariable=self.var_song_query)
        song_entry.pack(side='left', fill='x', expand=True, padx=(4, 6))
        song_entry.bind('<Return>', lambda _e: self._on_song_play())
        ttk.Button(row, text='点歌', command=self._on_song_play).pack(side='left')
        ttk.Label(basic,
                  text='点「点歌」= 机器人往公屏发「触发词+歌名」，于是所有装了点歌 Mod 的玩家都会听到。',
                  foreground='#888888', wraplength=760, justify='left').pack(anchor='w', padx=4)

        reply = ttk.LabelFrame(sc.inner, text='机器人回复 Mod 下载链接（提醒没装 Mod、听不到的人）', padding=8)
        reply.pack(fill='x', pady=(8, 0))
        ttk.Checkbutton(reply, text='有人发 [点歌] 时，机器人在公屏回一条下载链接',
                        variable=self.var_song_reply_enabled).grid(
            row=0, column=0, columnspan=3, sticky='w', padx=4, pady=3)
        self._entry(reply, 1, 'Mod 下载链接', self.var_song_mod_url)
        self._entry(reply, 2, '回复文案（可留空，{url} 会替换成下载链接）', self.var_song_reply_text)
        self._entry(reply, 3, '回复冷却（秒）', self.var_song_reply_cooldown)
        reply.columnconfigure(1, weight=1)

        # --- 机器人代播（会员 Cookie） ---
        play = ttk.LabelFrame(
            sc.inner, text='机器人代播：用会员账号解析歌曲并发可播放直链（玩家无需各自登录）', padding=8)
        play.pack(fill='x', pady=(8, 0))
        ttk.Checkbutton(play, text='有人发 [点歌] 时，机器人解析并发出「播放文案 | 直链」（客户端 Mod 播放）',
                        variable=self.var_song_post_play_link).grid(
            row=0, column=0, columnspan=3, sticky='w', padx=4, pady=3)
        ttk.Checkbutton(play, text='新点歌立刻插播（不等当前这首放完，响应最快；同一首歌再点会直接重播、不重新搜索）',
                        variable=self.var_song_instant_play).grid(
            row=7, column=0, columnspan=3, sticky='w', padx=4, pady=(4, 2))
        ttk.Checkbutton(play, text='只放给点歌的人（谁点谁听）：播放数据用 /msg 私聊发给点歌的人，'
                                   '公屏不出现点歌消息，别的玩家不会跟着响',
                        variable=self.var_song_private_play).grid(
            row=8, column=0, columnspan=3, sticky='w', padx=4, pady=(0, 2))
        ttk.Label(play, text='播放文案').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.var_song_play_text = tk.StringVar(value='{player} 点了一首 {music}')
        ttk.Entry(play, textvariable=self.var_song_play_text, width=48).grid(
            row=1, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Label(play, text='可用 {player} 点歌的人、{music} 歌名 - 歌手、{title} 歌名、{artist} 歌手；'
                             '后面会自动追加「 | 直链」', foreground='#888888').grid(
            row=2, column=0, columnspan=3, sticky='w', padx=4)
        ttk.Label(play, text='网易云登录（会员）').grid(row=3, column=0, sticky='w', padx=4, pady=3)
        self.var_song_netease_cookie = tk.StringVar()
        ttk.Entry(play, textvariable=self.var_song_netease_cookie, width=40).grid(
            row=3, column=1, sticky='we', padx=4, pady=3)
        netease_btns = ttk.Frame(play)
        netease_btns.grid(row=3, column=2, sticky='w', padx=4)
        ttk.Button(netease_btns, text='扫码登录', command=self._on_netease_login).pack(side='left')
        ttk.Button(netease_btns, text='验证登录', command=self._on_netease_verify).pack(
            side='left', padx=(4, 0))

        qrrow = ttk.Frame(play)
        qrrow.grid(row=4, column=0, columnspan=3, sticky='w', padx=4, pady=4)
        self._netease_qr_label = ttk.Label(qrrow)
        self._netease_qr_label.pack(side='left')
        self._netease_qr_photo = None
        self._netease_url = ''
        qrbtns = ttk.Frame(qrrow)
        qrbtns.pack(side='left', anchor='n', padx=8)
        ttk.Button(qrbtns, text='在浏览器打开登录链接',
                   command=self._on_netease_open).pack(anchor='w', pady=2)
        ttk.Button(qrbtns, text='复制登录链接',
                   command=self._on_netease_copy).pack(anchor='w', pady=2)
        self._netease_status = tk.StringVar(value='未登录（VIP 歌只能放 45 秒试听）')
        ttk.Label(play, textvariable=self._netease_status, foreground='#888888',
                  wraplength=780, justify='left').grid(
            row=5, column=0, columnspan=3, sticky='w', padx=4, pady=(0, 3))
        ttk.Label(play, foreground='#888888', wraplength=780, justify='left',
                  text='点「扫码登录」→ 上面直接出现二维码（也可用浏览器打开链接）→ '
                       '用【网易云音乐 App】扫一扫并在手机上点确认；成功后 Cookie 会自动填入并保存。\n'
                       '自己粘贴 Cookie 的话：把浏览器的 music.163.com Cookie（含 MUSIC_U=…）粘到上面，'
                       '点「验证登录」——会显示账号昵称，并实测一首会员歌能不能拿到完整直链。').grid(
            row=6, column=0, columnspan=3, sticky='w', padx=4)
        play.columnconfigure(1, weight=1)

        info = ttk.LabelFrame(sc.inner, text='说明 / 使用方法', padding=8)
        info.pack(fill='x', pady=(8, 0))
        ttk.Label(info, justify='left', wraplength=780, foreground='#666666',
                  text=(
                      '原理：玩家在聊天里发 [点歌]歌名（或 [点歌]一起听 玩家），机器人用会员 Cookie 解析出\n'
                      '可播放直链并/msg 私聊回来，客户端 Mod 负责播放；GUI 只用来设置倍速/歌词/音量。\n'
                      '  1) 把点歌 Mod（songmod，Fabric 1.21.1~26.2）放进玩家的 mods/ 文件夹；\n'
                      '  2) 玩家在聊天里发 [点歌]告白气球，或直接用 Mod 里的「点歌台」界面；\n'
                      '     （玩家发 [点歌]help 机器人会私聊他全部用法：歌名/停止/台/help/登录）\n'
                      '  3) 没装 Mod 的人听不到 —— 可用上面的「回复 Mod 下载链接」提醒他。\n\n'
                      'Mod 的触发词 / 音量 / 界面按键在客户端 config/songmod.json 里改。\n'
                      '源码：项目目录 mc-song-mod/。'
                  )).pack(anchor='w', padx=4, pady=4)

    def _on_song_play(self):
        if not self._gather_config():
            return
        trigger = (self.var_song_trigger.get() or '[点歌]').strip() or '[点歌]'
        query = self.var_song_query.get().strip()
        if not query:
            self._append_log('请先输入歌名。', 'warn')
            return
        self.controller.send_chat(trigger + query)
        self._append_log(f'点歌：{trigger}{query}', 'info')

    # --- 网易云扫码登录（机器人代播用） ---
    def _ui(self, fn):
        try:
            self.root.after(0, fn)
        except Exception:  # noqa: BLE001
            pass

    def _on_netease_login(self):
        if getattr(self, '_netease_login_running', False):
            self._append_log('网易云登录已在进行中…', 'warn')
            return
        self._netease_login_running = True
        self._netease_status.set('正在获取二维码…')
        self._append_log('正在获取网易云登录二维码…', 'info')
        threading.Thread(target=self._netease_login_worker, daemon=True).start()

    def _show_netease_qr(self, url):
        """把登录链接画成二维码显示在界面里。"""
        self._netease_url = url
        try:
            import qrcode
            from PIL import ImageTk
            img = qrcode.make(url).resize((200, 200))
            photo = ImageTk.PhotoImage(img)
            self._netease_qr_photo = photo   # 必须保留引用
            self._netease_qr_label.configure(image=photo, text='')
        except Exception as e:  # noqa: BLE001
            self._netease_qr_photo = None
            self._netease_qr_label.configure(
                image='', text='（生成二维码失败：' + str(e) + '，请用下面按钮打开链接）')

    def _on_netease_open(self):
        if not self._netease_url:
            self._append_log('还没有登录链接，先点「扫码登录」。', 'warn')
            return
        try:
            import webbrowser
            webbrowser.open(self._netease_url)
        except Exception as e:  # noqa: BLE001
            self._append_log('打开浏览器失败：' + str(e), 'warn')

    def _on_netease_copy(self):
        if not self._netease_url:
            self._append_log('还没有登录链接，先点「扫码登录」。', 'warn')
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._netease_url)
            self._append_log('登录链接已复制到剪贴板。', 'info')
        except Exception as e:  # noqa: BLE001
            self._append_log('复制失败：' + str(e), 'warn')

    def _netease_login_worker(self):
        qr = None
        try:
            from . import netease
            qr = netease.QrLogin()
            unikey = qr.start()
            if not unikey:
                self._ui(lambda: self._netease_status.set('获取二维码失败（网易云接口无响应）'))
                return
            url = qr.login_url()
            self._ui(lambda: self._show_netease_qr(url))
            self._ui(lambda: self._netease_status.set('请用【网易云音乐 App】扫描上方二维码，并在手机上点确认'))
            self._ui(lambda: self._append_log('网易云扫码登录：二维码已显示在界面里（也点「在浏览器打开登录链接」）。', 'info'))
            scanned = False
            for _ in range(120):
                time.sleep(2)
                code, cookie = qr.poll()
                if code == 800:
                    self._ui(lambda: self._netease_status.set('二维码已过期，请重新点「扫码登录」'))
                    return
                if code == 802:
                    if not scanned:
                        scanned = True
                        self._ui(lambda: self._append_log('已扫码，请在手机上点「确认登录」。', 'info'))
                    self._ui(lambda: self._netease_status.set('已扫码，请在手机上点「确认登录」…'))
                elif code == 803:
                    if not cookie:
                        self._ui(lambda: self._netease_status.set(
                            '登录成功但没拿到 Cookie（请把界面上的状态发给开发者）'))
                        self._ui(lambda: self._append_log('网易云 803 但没有 MUSIC_U，请反馈。', 'warn'))
                        return
                    self._ui(lambda: self._apply_netease_cookie(cookie))
                    return
            self._ui(lambda: self._netease_status.set('登录超时，请重试'))
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            self._ui(lambda: self._netease_status.set('登录出错：' + msg))
        finally:
            if qr is not None:
                qr.close()
            self._netease_login_running = False

    # ------------------------------------------------------------------
    # Tab: 杂项（视频推荐 / 今日幸运值 / 群发私聊）
    # ------------------------------------------------------------------
    _VIDEO_SOURCE_LABELS = ['番剧追番榜（追番）', 'B 站首页推荐（主页）', 'B 站首页热门',
                            'B 站全站排行', '我的收藏夹（要登录 B 站）']
    _VIDEO_SOURCE_KEYS = ['anime', 'home', 'hot', 'rank', 'fav']

    def _build_misc_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 杂项 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)

        # ---------------- 数据存储（本地 / MySQL） ----------------
        store = ttk.LabelFrame(
            sc.inner, text='数据存储（默认本地 .db；切 MySQL 后自动建库建表建列，重启生效）', padding=8)
        store.pack(fill='x', pady=(8, 0))
        self.var_storage_mode = tk.StringVar(value='local')
        ttk.Radiobutton(store, text='本地 SQLite（data.db / daily.db / quiz.db，默认）',
                        value='local', variable=self.var_storage_mode,
                        command=self._on_storage_mode).grid(
            row=0, column=0, columnspan=3, sticky='w', padx=4, pady=2)
        ttk.Radiobutton(store, text='网络 MySQL（多台机器共用一份数据）',
                        value='mysql', variable=self.var_storage_mode,
                        command=self._on_storage_mode).grid(
            row=1, column=0, columnspan=3, sticky='w', padx=4, pady=2)
        self.var_storage_host = tk.StringVar(value='127.0.0.1')
        self.var_storage_port = tk.StringVar(value='3306')
        self.var_storage_user = tk.StringVar(value='root')
        self.var_storage_password = tk.StringVar(value='')
        self.var_storage_database = tk.StringVar(value='aafm')
        self.var_storage_charset = tk.StringVar(value='utf8mb4')
        self._entry(store, 2, '主机', self.var_storage_host, hint='例：127.0.0.1 / db.example.com')
        self._entry(store, 3, '端口', self.var_storage_port, hint='默认 3306')
        self._entry(store, 4, '用户名', self.var_storage_user)
        self._entry(store, 5, '密码', self.var_storage_password, show='*')
        self._entry(store, 6, '数据库名', self.var_storage_database,
                    hint='不存在会自动创建；三套数据按 data_/daily_/quiz_ 前缀建表')
        self._entry(store, 7, '字符集', self.var_storage_charset, hint='默认 utf8mb4')
        self.var_storage_status = tk.StringVar(value='')
        ttk.Button(store, text='测试连接', command=self._on_storage_test).grid(
            row=8, column=1, sticky='w', padx=4, pady=(4, 2))
        ttk.Label(store, textvariable=self.var_storage_status,
                  foreground='#888888').grid(row=8, column=2, sticky='w', padx=4)
        ttk.Label(store, text='首次连上且远端表为空时，会把本地 data.db / daily.db / quiz.db '
                             '的数据导入一次（本地文件保留）；MySQL 连不上会自动回退本地并提示。',
                  foreground='#888888', wraplength=760, justify='left').grid(
            row=9, column=0, columnspan=3, sticky='w', padx=4, pady=(2, 0))
        store.columnconfigure(1, weight=1)

        # ---------------- 问答（聊天抢答） ----------------
        qa = ttk.LabelFrame(sc.inner, text='问答（聊天抢答）：<触发词>出题 / <触发词>答题记录 / <触发词>答案', padding=8)
        qa.pack(fill='x', pady=(8, 0))
        self.var_qa_enabled = tk.BooleanVar(value=False)
        row = ttk.Frame(qa)
        row.pack(fill='x', pady=2)
        ttk.Checkbutton(row, text='启用问答（定时出题；玩家可 <触发词>出题 自主提问）',
                        variable=self.var_qa_enabled).pack(side='left', padx=4)
        self.var_qa_interval = tk.StringVar(value='360')
        self.var_qa_timeout = tk.StringVar(value='60')
        self.var_qa_askperday = tk.StringVar(value='3')
        self.var_qa_threshold = tk.StringVar(value='0.8')
        for label, var, width in (('自动间隔(秒)', self.var_qa_interval, 7),
                                  ('超时(秒)', self.var_qa_timeout, 6),
                                  ('每日提问', self.var_qa_askperday, 5),
                                  ('模糊阈值', self.var_qa_threshold, 5)):
            ttk.Label(row, text=label).pack(side='left', padx=(10, 2))
            ttk.Entry(row, textvariable=var, width=width).pack(side='left')
        self.var_qa_wrong_once = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text='答错同一玩家每题只公屏一次',
                        variable=self.var_qa_wrong_once).pack(side='left', padx=(12, 2))
        self.var_qa_wrong = tk.StringVar(value='{player} 答案错误')
        self.var_qa_correct = tk.StringVar(value='【问答】{player} 答对了（答案：{answer}）')
        self.var_qa_timeoutmsg = tk.StringVar(value='【问答】本题超时，答案是：{answer}')
        qa_form = ttk.Frame(qa)
        qa_form.pack(fill='x', padx=4, pady=(6, 0))
        self._entry(qa_form, 0, '答错文案', self.var_qa_wrong, hint='支持 {player}')
        self._entry(qa_form, 1, '答对文案', self.var_qa_correct, hint='支持 {player} {answer}')
        self._entry(qa_form, 2, '超时文案', self.var_qa_timeoutmsg, hint='支持 {answer}')
        qa_form.columnconfigure(1, weight=1)
        ttk.Label(qa, text='答对奖励命令（每行一条，支持 {player}，如 /pay {player} 100、/give {player} diamond 1）',
                  foreground='#888888', wraplength=780, justify='left').pack(
            anchor='w', padx=4, pady=(6, 0))
        self.qa_rewards_box = tk.Text(qa, height=5, wrap='none')
        self.qa_rewards_box.pack(fill='x', padx=4, pady=2)
        bar = ttk.Frame(qa)
        bar.pack(fill='x', pady=(4, 0))
        ttk.Button(bar, text='保存问答设置', command=self._on_save_qa).pack(side='left', padx=4)
        ttk.Button(bar, text='立即出题', command=self._on_qa_ask).pack(side='left', padx=4)
        ttk.Button(bar, text='导入题库JSON…', command=self._on_qa_import).pack(side='left', padx=4)
        ttk.Button(bar, text='导出题库JSON…', command=self._on_qa_export).pack(side='left', padx=4)
        ttk.Button(bar, text='刷新统计', command=self._refresh_qa).pack(side='left', padx=4)
        self.qa_info = ttk.Label(qa, text='题库：-', foreground='#888888')
        self.qa_info.pack(anchor='w', padx=4, pady=(4, 0))
        # ---------------- 聊天记录网页（/chat） ----------------
        chatlog = ttk.LabelFrame(
            sc.inner,
            text='聊天记录网页（/chat）：服务器消息 + 玩家消息合并显示，按天保存到 chat/data/',
            padding=8)
        chatlog.pack(fill='x', pady=(8, 0))
        cl_row = ttk.Frame(chatlog)
        cl_row.pack(fill='x')
        self.var_chatlog_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(cl_row, text='启用聊天记录', variable=self.var_chatlog_enabled).pack(
            side='left', padx=4)
        self.var_chatlog_base = tk.StringVar(value='')
        ttk.Label(cl_row, text='公网地址').pack(side='left', padx=(10, 2))
        ttk.Entry(cl_row, textvariable=self.var_chatlog_base, width=36).pack(side='left')
        cl_kw = ttk.Frame(chatlog)
        cl_kw.pack(fill='x', pady=(4, 0))
        ttk.Label(cl_kw, text='玩家消息关键词').pack(side='left', padx=4)
        self.var_chatlog_keywords = tk.StringVar(value='')
        ttk.Entry(cl_kw, textvariable=self.var_chatlog_keywords).pack(
            side='left', fill='x', expand=True, padx=4)
        self.var_chatlog_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(cl_kw, text='玩家消息仅记录含关键词的聊天',
                        variable=self.var_chatlog_only).pack(side='left', padx=4)
        cl_kw2 = ttk.Frame(chatlog)
        cl_kw2.pack(fill='x', pady=(2, 0))
        ttk.Label(cl_kw2, text='服务器消息关键词').pack(side='left', padx=4)
        self.var_chatlog_server_keywords = tk.StringVar(value='')
        ttk.Entry(cl_kw2, textvariable=self.var_chatlog_server_keywords).pack(
            side='left', fill='x', expand=True, padx=4)
        self.var_chatlog_server_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(cl_kw2, text='服务器消息仅记录含关键词的消息',
                        variable=self.var_chatlog_server_only).pack(side='left', padx=4)
        cl_up = ttk.Frame(chatlog)
        cl_up.pack(fill='x', pady=(2, 0))
        self.var_chatlog_upload = tk.BooleanVar(value=True)
        ttk.Checkbutton(cl_up, text='允许玩家在网页上传日志补充聊天记录',
                        variable=self.var_chatlog_upload).pack(side='left', padx=4)
        ttk.Label(cl_up, text='（关闭后网页隐藏「上传日志」按钮）',
                  foreground='#888888').pack(side='left', padx=2)
        cl_rev = ttk.Frame(chatlog)
        cl_rev.pack(fill='x', pady=(2, 0))
        self.var_chatlog_review = tk.BooleanVar(value=False)
        ttk.Checkbutton(cl_rev, text='开启上传审核（/chat/studio 通过后才入档）',
                        variable=self.var_chatlog_review).pack(side='left', padx=4)
        ttk.Label(cl_rev, text='（账号密码在项目根目录 .env：STUDIO_USER / STUDIO_PASSWORD）',
                  foreground='#888888').pack(side='left', padx=2)
        cl_bar = ttk.Frame(chatlog)
        cl_bar.pack(fill='x', pady=(6, 0))
        ttk.Button(cl_bar, text='保存聊天记录设置', command=self._on_save_chatlog).pack(
            side='left', padx=4)
        ttk.Button(cl_bar, text='打开聊天记录网页', command=self._on_open_chat_page).pack(
            side='left', padx=4)
        ttk.Button(cl_bar, text='刷新统计', command=self._refresh_chatlog_info).pack(
            side='left', padx=4)
        self.chatlog_info = ttk.Label(chatlog, text='', foreground='#888888')
        self.chatlog_info.pack(anchor='w', padx=4, pady=(4, 0))


        # ---------------- 视频推荐 ----------------
        video = ttk.LabelFrame(
            sc.inner, text='视频推荐（玩家发 [触发词]视频推荐 → 公屏推一批 B 站视频）', padding=8)
        video.pack(fill='x', pady=(8, 0))
        self.var_misc_video_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(video, text='开启「视频推荐」',
                        variable=self.var_misc_video_enabled).grid(
            row=0, column=0, columnspan=3, sticky='w', padx=4, pady=3)

        ttk.Label(video, text='推荐来源').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_video_source = tk.StringVar(value=self._VIDEO_SOURCE_LABELS[0])
        ttk.Combobox(video, textvariable=self.var_misc_video_source, state='readonly',
                     values=self._VIDEO_SOURCE_LABELS, width=24).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)

        ttk.Label(video, text='每次推几条').grid(row=1, column=2, sticky='e', padx=(20, 4))
        self.var_misc_video_count = tk.StringVar(value='5')
        ttk.Entry(video, textvariable=self.var_misc_video_count, width=6).grid(
            row=1, column=3, sticky='w', padx=4, pady=3)

        ttk.Label(video, text='全服冷却（秒）').grid(row=2, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_video_cooldown = tk.StringVar(value='30')
        ttk.Entry(video, textvariable=self.var_misc_video_cooldown, width=8).grid(
            row=2, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(video, text='谁的请求都算；冷却过后再发 = 换一批新的（越点越多）',
                  foreground='#888888').grid(row=2, column=2, columnspan=2, sticky='w', padx=4)

        ttk.Label(video, text='抬头文案').grid(row=3, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_video_title = tk.StringVar()
        ttk.Entry(video, textvariable=self.var_misc_video_title, width=62).grid(
            row=3, column=1, columnspan=3, sticky='we', padx=4, pady=3)
        ttk.Label(video, text='可用 {player} 谁点的、{count} 条数、{source} 来源名',
                  foreground='#888888').grid(row=4, column=1, columnspan=3, sticky='w', padx=4)

        ttk.Label(video, text='每条文案').grid(row=5, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_video_item = tk.StringVar()
        ttk.Entry(video, textvariable=self.var_misc_video_item, width=62).grid(
            row=5, column=1, columnspan=3, sticky='we', padx=4, pady=3)
        ttk.Label(video, text='可用 {index} 序号、{title} 标题、{owner} 备注（UP 主 / 更新进度）、{link} 链接',
                  foreground='#888888').grid(row=6, column=1, columnspan=3, sticky='w', padx=4)

        self.var_misc_video_cool = tk.StringVar()
        self.var_misc_video_fail = tk.StringVar()
        self._entry(video, 7, '冷却中提示', self.var_misc_video_cool,
                    hint='可用 {wait} 还要等几秒；{player} 谁点的')
        self._entry(video, 8, '抓取失败提示', self.var_misc_video_fail)

        # ---- B 站账号（来源选「我的收藏夹」才需要）----
        bili = ttk.LabelFrame(video, text='B 站账号（只有来源选「我的收藏夹」才需要）',
                              padding=(6, 6))
        bili.grid(row=9, column=0, columnspan=4, sticky='we', padx=4, pady=(8, 4))
        self.var_misc_bili_cookie = tk.StringVar()
        self.var_misc_bili_fav = tk.StringVar()
        self.var_misc_bili_status = tk.StringVar(value='（还没读取）')
        self._bili_fav_map = {}
        self._bili_fav_cur = {'media_id': 0, 'name': ''}

        ttk.Label(bili, text='SESSDATA').grid(row=0, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(bili, textvariable=self.var_misc_bili_cookie, width=44,
                  show='*').grid(row=0, column=1, sticky='we', padx=4, pady=3)
        ttk.Button(bili, text='读取收藏夹', command=self._on_bili_folders).grid(
            row=0, column=2, sticky='w', padx=4, pady=3)
        ttk.Label(bili, textvariable=self.var_misc_bili_status,
                  foreground='#888888').grid(row=0, column=3, sticky='w', padx=4)

        ttk.Label(bili, text='收藏夹').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.cmb_bili_fav = ttk.Combobox(bili, textvariable=self.var_misc_bili_fav,
                                         width=36, values=[])
        self.cmb_bili_fav.grid(row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(bili, text='点上面按钮读出来再选；也可以直接填收藏夹 id（纯数字）',
                  foreground='#888888').grid(row=1, column=2, columnspan=2, sticky='w', padx=4)
        ttk.Label(bili, text='推荐随机翻页抽，所以每次推的都不一样（同一个夹子也不会老推那几条）',
                  foreground='#888888').grid(row=2, column=1, columnspan=3, sticky='w', padx=4)

        ttk.Label(bili, text='拿法：浏览器登录 bilibili.com → F12 → Application → Cookies → 复制 '
                             'SESSDATA 的值（整条 Cookie 粘进来也行）；再点「读取收藏夹」选一个夹子',
                  foreground='#888888', wraplength=760, justify='left').grid(
            row=3, column=1, columnspan=3, sticky='w', padx=4, pady=(2, 0))
        bili.columnconfigure(1, weight=1)
        video.columnconfigure(1, weight=1)

        # ---------------- 今日幸运值 ----------------
        luck = ttk.LabelFrame(
            sc.inner, text='今日幸运值（玩家发 [触发词]今日幸运值 → 公屏回当天的运气值）', padding=8)
        luck.pack(fill='x', pady=(8, 0))
        self.var_misc_luck_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(luck, text='开启「今日幸运值」', variable=self.var_misc_luck_enabled).grid(
            row=0, column=0, columnspan=3, sticky='w', padx=4, pady=3)
        ttk.Label(luck, text='最大值').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_luck_max = tk.StringVar(value='100')
        ttk.Entry(luck, textvariable=self.var_misc_luck_max, width=8).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(luck, text='当天第一次查询时随机定下来，存进 daily.db，重启程序也不会变；'
                             '跨天自动备份到 db_backup/ 后重置',
                  foreground='#888888').grid(row=1, column=2, sticky='w', padx=4)
        ttk.Label(luck, text='回复文案').grid(row=2, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_luck_text = tk.StringVar()
        ttk.Entry(luck, textvariable=self.var_misc_luck_text, width=62).grid(
            row=2, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Label(luck, text='可用 {player} 玩家、{value} 幸运值、{max} 最大值、'
                             '{comment} 评语（按分数自动给）、{date} 日期',
                  foreground='#888888').grid(row=3, column=1, columnspan=2, sticky='w', padx=4)
        luck.columnconfigure(1, weight=1)

        # ---------------- 好感度（v0.4.4：聊天随机加分 / 点歌·视频加分 / 上限与签到档位） ----------------
        aff = ttk.LabelFrame(
            sc.inner, text='好感度（玩家发 [提示词]好感度 查询；上限决定每日签到奖励档位）', padding=8)
        aff.pack(fill='x', pady=(8, 0))
        self.var_aff_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(aff, text='开启「好感度」', variable=self.var_aff_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)

        ttk.Label(aff, text='好感度上限').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_max = tk.StringVar(value='1000')
        ttk.Entry(aff, textvariable=self.var_aff_max, width=8).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='0 = 不限；到上限不再上涨；签到档位按上限自动划分（≤100 → 5 档，'
                            '≤1000 → 10 档，更大每 10 分一档：10000 → 1000 档）',
                  foreground='#888888').grid(row=1, column=2, columnspan=4, sticky='w', padx=4)

        ttk.Label(aff, text='聊天加分').grid(row=2, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_chat_min = tk.StringVar(value='1')
        ttk.Entry(aff, textvariable=self.var_aff_chat_min, width=6).grid(
            row=2, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='～').grid(row=2, column=2, sticky='w')
        self.var_aff_chat_max = tk.StringVar(value='3')
        ttk.Entry(aff, textvariable=self.var_aff_chat_max, width=6).grid(
            row=2, column=3, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='每次 AI 回复随机加（两个填一样就是固定值）',
                  foreground='#888888').grid(row=2, column=4, sticky='w', padx=4)

        ttk.Label(aff, text='聊天冷却（秒）').grid(row=3, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_chat_cool = tk.StringVar(value='300')
        ttk.Entry(aff, textvariable=self.var_aff_chat_cool, width=8).grid(
            row=3, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='防刷屏：同一玩家多久才能靠聊天再加一次分',
                  foreground='#888888').grid(row=3, column=2, columnspan=3, sticky='w', padx=4)

        ttk.Label(aff, text='点歌加分').grid(row=4, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_song_gain = tk.StringVar(value='2')
        ttk.Entry(aff, textvariable=self.var_aff_song_gain, width=8).grid(
            row=4, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='点歌成功一次加多少（默认 2，60 秒冷却）',
                  foreground='#888888').grid(row=4, column=2, columnspan=3, sticky='w', padx=4)

        ttk.Label(aff, text='视频推荐加分').grid(row=5, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_video_gain = tk.StringVar(value='2')
        ttk.Entry(aff, textvariable=self.var_aff_video_gain, width=8).grid(
            row=5, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='视频推荐成功一次加多少（默认 2）',
                  foreground='#888888').grid(row=5, column=2, columnspan=3, sticky='w', padx=4)

        ttk.Label(aff, text='视频加分冷却（秒）').grid(row=6, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_video_cool = tk.StringVar(value='60')
        ttk.Entry(aff, textvariable=self.var_aff_video_cool, width=8).grid(
            row=6, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='同一玩家两次视频加分之间至少隔多久',
                  foreground='#888888').grid(row=6, column=2, columnspan=3, sticky='w', padx=4)

        ttk.Label(aff, text='每日首次额外加分').grid(row=7, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_daily_gain = tk.StringVar(value='1')
        ttk.Entry(aff, textvariable=self.var_aff_daily_gain, width=8).grid(
            row=7, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='每天第一次互动（聊天 / 点歌 / 视频）额外加多少',
                  foreground='#888888').grid(row=7, column=2, columnspan=3, sticky='w', padx=4)

        ttk.Label(aff, text='签到档位数').grid(row=8, column=0, sticky='w', padx=4, pady=3)
        self.var_aff_tier_count = tk.StringVar(value='0')
        ttk.Entry(aff, textvariable=self.var_aff_tier_count, width=8).grid(
            row=8, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='0 = 自动（按上限划分）；填正整数则手动指定档数',
                  foreground='#888888').grid(row=8, column=2, columnspan=3, sticky='w', padx=4)

        ttk.Label(aff, text='签到最高档加成（%）').grid(row=9, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_checkin_aff_boost = tk.StringVar(value='100')
        ttk.Entry(aff, textvariable=self.var_misc_checkin_aff_boost, width=8).grid(
            row=9, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(aff, text='最低档 0%，最高档按这个比例多给金币和物品（默认 100 = 翻倍），'
                            '中间档按档位线性递增；0 = 不按好感度加成',
                  foreground='#888888').grid(row=9, column=2, columnspan=3, sticky='w', padx=4)

        # ---------------- 每日签到 ----------------
        ck = ttk.LabelFrame(
            sc.inner, text='每日签到（玩家发 [提示词]签到 → 每天一次，发奖励）', padding=8)
        ck.pack(fill='x', pady=(8, 0))
        self.var_misc_checkin_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(ck, text='开启「每日签到」', variable=self.var_misc_checkin_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)

        ttk.Label(ck, text='金币').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_checkin_money_min = tk.StringVar(value='100')
        ttk.Entry(ck, textvariable=self.var_misc_checkin_money_min, width=8).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(ck, text='～').grid(row=1, column=2, sticky='w')
        self.var_misc_checkin_money_max = tk.StringVar(value='300')
        ttk.Entry(ck, textvariable=self.var_misc_checkin_money_max, width=8).grid(
            row=1, column=3, sticky='w', padx=4, pady=3)
        ttk.Label(ck, text='最少～最多，随机给（两个填一样就是固定值）',
                  foreground='#888888').grid(row=1, column=4, sticky='w', padx=4)

        ttk.Label(ck, text='连签加成').grid(row=2, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_checkin_streak_bonus = tk.StringVar(value='0')
        ttk.Entry(ck, textvariable=self.var_misc_checkin_streak_bonus, width=8).grid(
            row=2, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(ck, text='每多连签一天，额外多给多少金币（0 = 不额外给）',
                  foreground='#888888').grid(row=2, column=2, columnspan=3, sticky='w', padx=4)

        ttk.Label(ck, text='物品').grid(row=3, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_checkin_item = tk.StringVar()
        ck_item = ttk.Entry(ck, textvariable=self.var_misc_checkin_item, width=24)
        ck_item.grid(row=3, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Label(ck, text='数量').grid(row=3, column=3, sticky='e', padx=(8, 4))
        self.var_misc_checkin_item_count = tk.StringVar(value='1')
        ttk.Entry(ck, textvariable=self.var_misc_checkin_item_count, width=6).grid(
            row=3, column=4, sticky='w', padx=4, pady=3)
        ttk.Label(ck, text='物品 id，例：diamond / minecraft:diamond（留空 = 只发金币）',
                  foreground='#888888').grid(row=4, column=1, columnspan=4, sticky='w', padx=4)

        self.var_misc_checkin_money_cmd = tk.StringVar()
        self.var_misc_checkin_item_cmd = tk.StringVar()
        self.var_misc_checkin_text = tk.StringVar()
        self.var_misc_checkin_repeat = tk.StringVar()
        self.var_misc_checkin_off = tk.StringVar()
        self._entry(ck, 5, '发金币命令', self.var_misc_checkin_money_cmd,
                    hint='例：eco give {player} {value} / money give {player} {value}')
        self._entry(ck, 6, '发物品命令', self.var_misc_checkin_item_cmd,
                    hint='例：give {player} {item} {count}')
        ttk.Label(ck, text='命令里可用 {player} 玩家、{value}（= {money}）金币、{item} 物品、{count} 数量；'
                           '开头不用写 /，会自动补',
                  foreground='#888888').grid(row=7, column=1, columnspan=4, sticky='w', padx=4)
        self._entry(ck, 8, '签到成功文案', self.var_misc_checkin_text)
        ttk.Label(ck, text='可用 {player}、{money}/{value} 金币、{item}、{count}、'
                           '{items} 物品描述（没物品时为空）、{streak} 连签天数、{total} 累计次数、{reward_status} 发奖状态',
                  foreground='#888888').grid(row=9, column=1, columnspan=4, sticky='w', padx=4)
        self._entry(ck, 10, '今天已签文案', self.var_misc_checkin_repeat,
                    hint='可用 {player}、{streak}、{total}')
        self._entry(ck, 11, '功能关闭文案', self.var_misc_checkin_off,
                    hint='没开签到时回复的话，可用 {player}')
        ttk.Label(ck, text='连签天数 / 累计次数存在 daily.db，重启程序不会丢；跨天自动备份到 db_backup/ 后重置当天记录',
                  foreground='#888888').grid(row=12, column=1, columnspan=4, sticky='w', padx=4, pady=(4, 0))
        self.var_fortune_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(ck, text='签到附带今日运势（11 档吉凶）',
                        variable=self.var_fortune_enabled).grid(
            row=13, column=0, columnspan=4, sticky='w', padx=4, pady=(8, 2))
        self.var_fortune_title = tk.StringVar(value='【今日运势】{player}：{level}')
        self._entry(ck, 14, '运势开头语', self.var_fortune_title,
                    hint='可用 {player}、{level}、{date}、{good}、{bad}')
        self.var_fortune_yi = tk.StringVar(value='宜-')
        self.var_fortune_ji = tk.StringVar(value='忌-')
        ttk.Label(ck, text='宜开头语').grid(row=15, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(ck, textvariable=self.var_fortune_yi, width=12).grid(
            row=15, column=1, sticky='w', padx=4)
        ttk.Label(ck, text='凶开头语').grid(row=15, column=2, sticky='e', padx=(12, 4))
        ttk.Entry(ck, textvariable=self.var_fortune_ji, width=12).grid(
            row=15, column=3, sticky='w', padx=4)
        ttk.Label(ck, text='宜/忌词库和 11 档文案可在 config.json 的 misc.fortune* 里改',
                  foreground='#888888').grid(row=16, column=1, columnspan=4, sticky='w', padx=4)
        ck.columnconfigure(1, weight=1)

        # ---------------- QQ 群绑定游戏账号 / 群签到 / 活跃积分（v0.4.4） ----------------
        qb = ttk.LabelFrame(
            sc.inner,
            text='QQ 群绑定游戏账号 / 群签到 / 活跃积分（触发词用「QQ 转述」页的群内工具提示词）',
            padding=8)
        qb.pack(fill='x', pady=(8, 0))
        self.var_misc_qqbind_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(qb, text='开启「QQ 群绑定 / 群签到 / 活跃积分」',
                        variable=self.var_misc_qqbind_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)

        ttk.Label(qb, text='解绑冷却（分钟）').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_qqbind_unbind_cool = tk.StringVar(value='10')
        ttk.Entry(qb, textvariable=self.var_misc_qqbind_unbind_cool, width=6).grid(
            row=1, column=1, sticky='w', padx=4)
        ttk.Label(qb, text='换绑冷却（分钟）').grid(row=1, column=2, sticky='e', padx=(12, 4))
        self.var_misc_qqbind_change_cool = tk.StringVar(value='120')
        ttk.Entry(qb, textvariable=self.var_misc_qqbind_change_cool, width=6).grid(
            row=1, column=3, sticky='w', padx=4)
        ttk.Label(qb, text='解绑后多久不能绑下一个 / 绑定满多久才可换绑（默认 10 分钟 / 120 分钟 = 2 小时）',
                  foreground='#888888').grid(row=2, column=1, columnspan=3, sticky='w', padx=4)

        ttk.Label(qb, text='签到积分').grid(row=3, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_qqbind_points_min = tk.StringVar(value='10')
        ttk.Entry(qb, textvariable=self.var_misc_qqbind_points_min, width=6).grid(
            row=3, column=1, sticky='w', padx=4)
        ttk.Label(qb, text='～').grid(row=3, column=2, sticky='w')
        self.var_misc_qqbind_points_max = tk.StringVar(value='20')
        ttk.Entry(qb, textvariable=self.var_misc_qqbind_points_max, width=6).grid(
            row=3, column=3, sticky='w', padx=4)
        ttk.Label(qb, text='签到积分基础范围（群内/游戏内签到都发，实际按好感度档位加成；两个填一样 = 固定值）',
                  foreground='#888888').grid(row=4, column=1, columnspan=3, sticky='w', padx=4)

        ttk.Label(qb, text='兑换比例').grid(row=5, column=0, sticky='w', padx=4, pady=3)
        self.var_misc_qqbind_rate = tk.StringVar(value='1')
        ttk.Entry(qb, textvariable=self.var_misc_qqbind_rate, width=6).grid(
            row=5, column=1, sticky='w', padx=4)
        ttk.Label(qb, text='积分 = 1 游戏币（默认 1 积分 = 1 游戏币）',
                  foreground='#888888').grid(row=5, column=2, columnspan=2, sticky='w', padx=4)

        self.var_misc_qqbind_exchange_cmd = tk.StringVar()
        self._entry(qb, 6, '兑换发币命令', self.var_misc_qqbind_exchange_cmd,
                    hint='例：pay {player} {value}；也可写 eco give {player} {value}')
        ttk.Label(qb, text='可用 {player} 绑定的游戏 ID、{value} 兑换到的游戏币；开头不用写 /，会自动补',
                  foreground='#888888').grid(row=7, column=1, columnspan=3, sticky='w', padx=4)

        self.var_misc_qqbind_bind_ok = tk.StringVar()
        self.var_misc_qqbind_unbind_ok = tk.StringVar()
        self.var_misc_qqbind_change_ok = tk.StringVar()
        self.var_misc_qqbind_not_bound = tk.StringVar()
        self.var_misc_qqbind_checkin_points = tk.StringVar()
        self.var_misc_qqbind_points_text = tk.StringVar()
        self.var_misc_qqbind_exchange_text = tk.StringVar()
        self.var_misc_qqbind_off_text = tk.StringVar()
        self.var_misc_qqbind_checkin_broadcast = tk.StringVar()
        self.var_misc_qqbind_exchange_broadcast = tk.StringVar()
        self._entry(qb, 8, '绑定成功文案', self.var_misc_qqbind_bind_ok,
                    hint='可用 {trigger} {qq} {player} {change_minutes} {unbind_minutes}')
        self._entry(qb, 9, '解绑成功文案', self.var_misc_qqbind_unbind_ok,
                    hint='可用 {trigger} {qq} {player} {unbind_minutes}')
        self._entry(qb, 10, '换绑成功文案', self.var_misc_qqbind_change_ok,
                    hint='可用 {trigger} {qq} {old} {player} {change_minutes}')
        self._entry(qb, 11, '未绑定提示', self.var_misc_qqbind_not_bound,
                    hint='可用 {trigger}')
        self._entry(qb, 12, '签到积分文案', self.var_misc_qqbind_checkin_points,
                    hint='可用 {player} {points} {balance} {streak} {total}')
        self._entry(qb, 13, '积分查询文案', self.var_misc_qqbind_points_text,
                    hint='可用 {player} {points} {rate} {value}')
        self._entry(qb, 14, '兑换成功文案', self.var_misc_qqbind_exchange_text,
                    hint='可用 {player} {points} {value} {balance} {rate}')
        self._entry(qb, 15, '功能关闭文案', self.var_misc_qqbind_off_text,
                    hint='关掉开关后 QQ 群命令回复的话，可用 {trigger}')
        self._entry(qb, 16, '签到公屏喊话', self.var_misc_qqbind_checkin_broadcast,
                    hint='群签到成功后游戏公屏喊一遍；{sender} {qq} {player} {points} {balance} {streak} {total}')
        self._entry(qb, 17, '兑换公屏喊话', self.var_misc_qqbind_exchange_broadcast,
                    hint='群兑换成功后游戏公屏喊一遍；{sender} {qq} {player} {points} {value} {balance}')
        ttk.Label(qb, text='绑定关系存在独立的 qq_bindings.db（表 qq_bindings，可直接用 SQLite 工具改），'
                           '活跃积分按游戏账号累计存在 data.db 的 qq_points；一个游戏账号只能被一个 QQ 绑定',
                  foreground='#888888').grid(row=18, column=1, columnspan=3, sticky='w', padx=4, pady=(4, 0))
        qb.columnconfigure(1, weight=1)

        # ---------------- v0.4.5：成就奖励 / 打赏 / 补签翻倍卡 / 签到时段加成 ----------------
        av = ttk.LabelFrame(
            sc.inner,
            text='成就奖励 / 打赏 / 补签卡·翻倍卡 / 签到时段加成', padding=8)
        av.pack(fill='x', pady=(8, 0))
        self.var_misc_ach_enabled = tk.BooleanVar(value=True)
        self.var_misc_ach_task = tk.StringVar(value='500')
        self.var_misc_ach_goal = tk.StringVar(value='1000')
        self.var_misc_ach_challenge = tk.StringVar(value='1500')
        self.var_misc_ach_cmd = tk.StringVar()
        self.var_misc_ach_text = tk.StringVar()
        self.var_misc_tip_enabled = tk.BooleanVar(value=True)
        self.var_misc_tip_text = tk.StringVar()
        self.var_misc_makeup_price = tk.StringVar(value='20')
        self.var_misc_double_p1 = tk.StringVar(value='50')
        self.var_misc_double_p3 = tk.StringVar(value='100')
        self.var_misc_double_p5 = tk.StringVar(value='188')
        self.var_misc_time_enabled = tk.BooleanVar(value=True)
        self.var_misc_time_slots = tk.StringVar()

        ttk.Checkbutton(av, text='开启成就达成奖励（真实进度事件触发；普通 / 目标 / 挑战进度发金币）',
                        variable=self.var_misc_ach_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=(0, 2))
        ttk.Label(av, text='普通 / 目标 / 挑战奖励金币').grid(row=1, column=0, sticky='w', padx=4)
        ach_row = ttk.Frame(av)
        ach_row.grid(row=1, column=1, columnspan=3, sticky='w', padx=4)
        for _v in (self.var_misc_ach_task, self.var_misc_ach_goal, self.var_misc_ach_challenge):
            ttk.Entry(ach_row, textvariable=_v, width=7).pack(side='left', padx=(0, 4))
        self._entry(av, 2, '成就发金币命令', self.var_misc_ach_cmd,
                    hint='{player} 玩家、{value} 金币（开头不用写 /）')
        self._entry(av, 3, '成就播报文案', self.var_misc_ach_text,
                    hint='{player} 玩家、{achievement} 成就名、{money} 金币、{kind} task/goal/challenge')
        ttk.Checkbutton(av, text='开启游戏内打赏（[Bot]打赏 <QQ号> <活跃积分>，插件 /打赏）',
                        variable=self.var_misc_tip_enabled).grid(
            row=4, column=0, columnspan=4, sticky='w', padx=4, pady=(6, 2))
        self._entry(av, 5, '打赏公屏文案', self.var_misc_tip_text,
                    hint='{from} 打赏者、{qq} 目标 QQ、{to} 目标游戏账号、{points} 积分')
        ttk.Label(av, text='补签卡 / 翻倍卡价格（活跃积分）').grid(row=6, column=0, sticky='w', padx=4, pady=3)
        price_row = ttk.Frame(av)
        price_row.grid(row=6, column=1, columnspan=3, sticky='w', padx=4)
        ttk.Label(price_row, text='补签卡').pack(side='left')
        ttk.Entry(price_row, textvariable=self.var_misc_makeup_price, width=6).pack(side='left', padx=(2, 10))
        ttk.Label(price_row, text='翻倍卡 1/3/5 次').pack(side='left')
        for _v in (self.var_misc_double_p1, self.var_misc_double_p3, self.var_misc_double_p5):
            ttk.Entry(price_row, textvariable=_v, width=6).pack(side='left', padx=2)
        ttk.Label(price_row, text='积分').pack(side='left', padx=(2, 0))
        ttk.Checkbutton(av, text='开启签到时段加成（24H，按签到时刻；与好感度档位加成叠乘）',
                        variable=self.var_misc_time_enabled).grid(
            row=7, column=0, columnspan=4, sticky='w', padx=4, pady=(6, 2))
        self._entry(av, 8, '签到时段加成', self.var_misc_time_slots,
                    hint='格式 HH:MM-HH:MM=百分比;... 默认 00:00-06:00=30;06:00-12:00=0;12:00-18:00=10;18:00-24:00=20')
        ttk.Label(av, text='打赏扣打赏者游戏账号活跃积分、加到目标 QQ 绑定的游戏账号；补签卡 / 翻倍卡购买扣对应游戏账号积分；'
                           '成就仅在真实完成进度时发奖（玩家手打无法触发）。',
                  foreground='#888888', wraplength=780, justify='left').grid(
            row=9, column=0, columnspan=4, sticky='w', padx=4, pady=(4, 0))
        av.columnconfigure(1, weight=1)

        # ---------------- 游戏内 Help 链接 ----------------
        hl = ttk.LabelFrame(
            sc.inner, text='游戏内 Help（[Bot]Help / [提示词]帮助 → 私聊一条链接）', padding=8)
        hl.pack(fill='x', pady=(8, 0))
        self.var_misc_help_link = tk.StringVar()
        self.var_misc_help_link_text = tk.StringVar()
        self._entry(hl, 0, '帮助链接', self.var_misc_help_link,
                    hint='玩家发 [Bot]Help 时私聊发这个链接（可改成自己的文档 / 网页）')
        self._entry(hl, 1, '帮助文案', self.var_misc_help_link_text,
                    hint='可用 {link} 链接、{player} 玩家名')
        hl.columnconfigure(1, weight=1)

        # ---------------- 群发私聊 ----------------
        mass = ttk.LabelFrame(
            sc.inner, text='群发命令（对在线玩家执行命令模板，{player} 会替换）', padding=8)
        mass.pack(fill='x', pady=(8, 0))
        self.var_misc_mass_text = tk.StringVar()
        self.var_misc_mass_skipself = tk.BooleanVar(value=True)
        row = ttk.Frame(mass)
        row.pack(fill='x', pady=3)
        mass_entry = ttk.Entry(row, textvariable=self.var_misc_mass_text)
        mass_entry.pack(side='left', fill='x', expand=True, padx=(4, 6))
        mass_entry.bind('<Return>', lambda _e: self._on_mass_send())
        ttk.Button(row, text='执行群发命令', command=self._on_mass_send).pack(side='left')
        row2 = ttk.Frame(mass)
        row2.pack(fill='x', pady=(0, 2))
        ttk.Label(row2, text='每个玩家之间的间隔（秒）').pack(side='left', padx=4)
        self.var_misc_mass_gap = tk.StringVar(value='0.5')
        ttk.Entry(row2, textvariable=self.var_misc_mass_gap, width=8).pack(side='left')
        ttk.Checkbutton(row2, text='跳过机器人自己',
                        variable=self.var_misc_mass_skipself).pack(side='left', padx=(12, 0))
        ttk.Label(mass, text='发送时先向引擎要一份在线名单，再一个一个私聊；间隔太小容易被服务器当刷屏踢下线，'
                             '建议 0.3～1 秒。',
                  foreground='#888888', wraplength=780, justify='left').pack(anchor='w', padx=4)


        ttk.Button(sc.inner, text='端口扫描（找服务器真实端口）', command=self._on_port_scan).pack(
            anchor='w', padx=4, pady=(8, 0))

        # ---------------- Minecraft 聊天小票机 ----------------
        rp = ttk.LabelFrame(
            sc.inner, text='Minecraft 聊天小票机（Windows 热敏打印机 / ESC-POS）', padding=8)
        rp.pack(fill='x', pady=(8, 0))
        self.var_misc_mcprint_enabled = tk.BooleanVar(value=False)
        self.var_misc_mcprint_printer = tk.StringVar()
        self.var_misc_mcprint_width = tk.StringVar(value='58')
        self.var_misc_mcprint_ignore_cmd = tk.BooleanVar(value=True)
        self.var_misc_mcprint_dryrun = tk.BooleanVar(value=False)
        self.var_misc_mcprint_max = tk.StringVar(value='20')
        self.var_misc_mcprint_status = tk.StringVar(value='未选择打印机')

        r1 = ttk.Frame(rp)
        r1.pack(fill='x', pady=2)
        ttk.Checkbutton(r1, text='只打印玩家聊天（相当于 chat.log）',
                        variable=self.var_misc_mcprint_enabled).pack(side='left')
        ttk.Label(r1, text='打印机').pack(side='left', padx=(12, 4))
        self.cmb_mcprint_printer = ttk.Combobox(
            r1, textvariable=self.var_misc_mcprint_printer, width=28)
        self.cmb_mcprint_printer.pack(side='left')
        ttk.Button(r1, text='刷新', command=self._on_mcprint_refresh).pack(
            side='left', padx=(6, 0))

        r2 = ttk.Frame(rp)
        r2.pack(fill='x', pady=2)
        ttk.Label(r2, text='纸宽').pack(side='left')
        ttk.Combobox(r2, textvariable=self.var_misc_mcprint_width, width=5,
                     values=('58', '80'), state='readonly').pack(side='left', padx=(4, 12))
        ttk.Label(r2, text='每分钟最多').pack(side='left')
        ttk.Entry(r2, textvariable=self.var_misc_mcprint_max,
                  width=5).pack(side='left', padx=(4, 12))
        ttk.Checkbutton(r2, text='跳过 / 命令',
                        variable=self.var_misc_mcprint_ignore_cmd).pack(side='left')
        ttk.Checkbutton(r2, text='只看预览（不真打印）',
                        variable=self.var_misc_mcprint_dryrun).pack(side='left', padx=(12, 0))

        r4 = ttk.Frame(rp)
        r4.pack(fill='x', pady=(4, 2))
        ttk.Button(r4, text='测试打印', command=self._on_mcprint_test).pack(side='left')
        ttk.Label(r4, textvariable=self.var_misc_mcprint_status,
                  foreground='#888888').pack(side='left', padx=(10, 0))
        ttk.Label(rp, text='只打印玩家聊天：每行「[时:分:秒] <玩家> 内容」，不打印服务器消息、'
                           '机器人发言、ActionBar，也没有小票标题/分隔线/切纸。'
                           '打印任务在后台队列里执行，不会卡住 MC。',
                  foreground='#888888', wraplength=780, justify='left').pack(anchor='w', padx=4)
        try:
            self.root.after(300, self._on_mcprint_refresh)
        except Exception:  # noqa: BLE001
            pass

    def _on_mcprint_refresh(self) -> None:
        """刷新 Windows 打印机列表，默认优先选 XP-58。"""
        try:
            from . import receipt_printer
            items = receipt_printer.list_printers()
        except Exception as e:  # noqa: BLE001
            self.var_misc_mcprint_status.set(f'读取失败：{e}')
            return
        names = [str(item.get('name') or '') for item in items if item.get('name')]
        self.cmb_mcprint_printer.configure(values=names)
        current = (self.var_misc_mcprint_printer.get() or '').strip()
        if not current and names:
            xp = [item for item in items
                  if 'XP-58' in str(item.get('name') or '').upper()]
            pick = next((str(item.get('name')) for item in xp
                         if not item.get('offline')), None)
            if not pick and xp:
                pick = str(xp[0].get('name'))
            self.var_misc_mcprint_printer.set(pick or names[0])
        self.var_misc_mcprint_status.set(
            f'已找到 {len(names)} 台打印机' if names else '没有检测到打印机')

    def _on_mcprint_test(self) -> None:
        """测试打印：用当前界面配置打一行示例聊天。"""
        if not self._gather_config():
            return
        name = (self.var_misc_mcprint_printer.get() or '').strip()
        width = 80 if (self.var_misc_mcprint_width.get() or '58') == '80' else 58
        dry_run = bool(self.var_misc_mcprint_dryrun.get())
        self.var_misc_mcprint_status.set('正在测试打印…')

        def work() -> None:
            try:
                result = self.controller.test_receipt_print(
                    printer_name=name, paper_width=width, dry_run=dry_run)
                if result.dry_run:
                    msg = f'已生成预览：{result.out_file}'
                else:
                    msg = f'已发送到 {result.printer_name}（{result.bytes_written} 字节）'
                ok = True
            except Exception as e:  # noqa: BLE001
                msg = f'打印失败：{e}'
                ok = False

            def apply() -> None:
                self.var_misc_mcprint_status.set(('✅ ' if ok else '❌ ') + msg)
                self._append_log('[小票] ' + msg, 'info' if ok else 'error')
            self.root.after(0, apply)

        threading.Thread(target=work, daemon=True).start()

    def _on_bili_folders(self) -> None:
        """读 B 站收藏夹：验证 Cookie + 把收藏夹填进下拉框。"""
        cookie = (self.var_misc_bili_cookie.get() or '').strip()
        if not cookie:
            messagebox.showinfo('aafm AI 玩家',
                                '先在左边填 SESSDATA（或整条 Cookie），再点「读取收藏夹」。')
            return
        self.var_misc_bili_status.set('正在读取…')

        def work() -> None:
            from . import bilibili
            info = bilibili.login_info(cookie)
            if not info.get('ok'):
                msg = '❌ ' + str(info.get('message') or 'Cookie 无效')
                self.root.after(0, lambda: self.var_misc_bili_status.set(msg))
                return
            res = bilibili.fav_folders(cookie)
            name = str(info.get('name') or '')

            def apply() -> None:
                if not res.get('ok'):
                    self.var_misc_bili_status.set('❌ ' + str(res.get('message') or '没读到'))
                    return
                folders = res.get('folders') or []
                self._bili_fav_map = {}
                labels = []
                for f in folders:
                    label = '%s（%s 个）' % (str(f.get('title') or ''),
                                          int(f.get('count') or 0))
                    self._bili_fav_map[label] = f
                    labels.append(label)
                self.cmb_bili_fav.configure(values=labels)
                self.var_misc_bili_status.set('✅ %s：%s 个收藏夹' % (name or '已登录', len(labels)))
                cur = int(getattr(self.controller.config.misc, 'biliFavMediaId', 0) or 0)
                for label, f in self._bili_fav_map.items():
                    if int(f.get('media_id') or 0) == cur:
                        self.var_misc_bili_fav.set(label)
                        self._bili_fav_cur = {'media_id': cur, 'name': str(f.get('title') or '')}
                        break
                else:
                    if not (self.var_misc_bili_fav.get() or '').strip() and labels:
                        first = self._bili_fav_map[labels[0]]
                        self.var_misc_bili_fav.set(labels[0])
                        self._bili_fav_cur = {'media_id': int(first.get('media_id') or 0),
                                              'name': str(first.get('title') or '')}
                self._append_log(f'已读取 B 站收藏夹：{name}，共 {len(labels)} 个', 'info')

            self.root.after(0, apply)

        threading.Thread(target=work, daemon=True).start()

    def _on_mass_send(self) -> None:
        """群发按钮：把输入框里的命令模板执行到在线玩家。"""
        text = (self.var_misc_mass_text.get() or '').strip()
        if not text:
            messagebox.showinfo('aafm AI 玩家', '先写点要发的内容吧。')
            return
        if '[点歌]' in text:
            if not messagebox.askyesno(
                    'aafm AI 玩家',
                    '内容里有半角 [点歌]，装了点歌 Mod 的玩家会把它当成点歌。确定要发吗？'):
                return
        if not self._gather_config():
            return
        gap = self._parse_float(self.var_misc_mass_gap.get(), 0.5)
        n = self.controller.mass_message(text, gap=gap, background=True)
        if n == 0:
            self._append_log('群发没发出去（机器人没连上，或上一次还在发）。', 'warn')
        else:
            self._append_log(f'已开始群发命令：{text}（间隔 {gap:g} 秒）', 'info')

    def _apply_netease_cookie(self, cookie):
        """把扫码拿到的 Cookie 填进输入框并立即保存到 config.json。"""
        try:
            self.var_song_netease_cookie.set(cookie)
        except Exception:  # noqa: BLE001
            pass
        self.controller.config.song.neteaseCookie = cookie
        if not self._save_configs(self.controller.config):
            self._netease_status.set('登录成功，但会员 Cookie 尚未保存，请重试保存。')
            return
        try:
            self._netease_status.set('登录成功 ✅ 已保存会员 Cookie。')
        except Exception:  # noqa: BLE001
            pass
        self._append_log('网易云登录成功，已保存会员 Cookie。现在可以替玩家播放 VIP 歌了。', 'info')

    # --- 验证登录（自己粘贴的 Cookie 能不能用） ---
    def _on_netease_verify(self):
        """验证输入框里的 Cookie：显示账号昵称，并实测一首会员歌能不能播放。"""
        if getattr(self, '_netease_verify_running', False):
            self._append_log('正在验证中，请稍候…', 'warn')
            return
        cookie = (self.var_song_netease_cookie.get() or '').strip()
        if not cookie:
            self._append_log('请先把网易云 Cookie 粘进上面输入框（含 MUSIC_U=…），再点「验证登录」。', 'warn')
            return
        self._netease_verify_running = True
        self._netease_status.set('正在验证 Cookie…')
        self._append_log('正在验证网易云 Cookie…', 'info')
        threading.Thread(target=self._netease_verify_worker, args=(cookie,), daemon=True).start()

    def _netease_verify_worker(self, cookie):
        res = None
        try:
            from . import netease
            res = netease.check_login(cookie)
        except Exception as e:  # noqa: BLE001
            res = {'ok': False, 'message': '验证出错：' + str(e)}
        msg = (res or {}).get('message') or '验证失败'
        ok = bool((res or {}).get('ok'))

        def done():
            self._netease_verify_running = False
            try:
                self._netease_status.set(msg)
            except Exception:  # noqa: BLE001
                pass
            self._append_log(msg, 'info' if ok else 'warn')
            if ok:
                # 验证通过就顺手存进 config.json
                self.controller.config.song.neteaseCookie = cookie
                if not self._save_configs(self.controller.config):
                    self._netease_status.set(msg + '（配置未保存，请重试保存）')
        self._ui(done)

    # ------------------------------------------------------------------
    # Tab: 玩家资料库
    # ------------------------------------------------------------------
    # ---------------- 问答（杂项页） ----------------
    def _on_save_qa(self) -> None:
        cfg = self.controller.config
        qa = cfg.qa
        qa.enabled = bool(self.var_qa_enabled.get())
        qa.intervalSeconds = self._parse_int(self.var_qa_interval.get(), 360)
        qa.timeoutSeconds = self._parse_int(self.var_qa_timeout.get(), 60)
        qa.askPerDay = self._parse_int(self.var_qa_askperday.get(), 3)
        try:
            qa.fuzzyThreshold = float(self.var_qa_threshold.get())
        except (TypeError, ValueError):
            qa.fuzzyThreshold = 0.8
        qa.wrongMessage = self.var_qa_wrong.get()
        qa.wrongPublicOnce = bool(self.var_qa_wrong_once.get())
        qa.correctMessage = self.var_qa_correct.get()
        qa.timeoutMessage = self.var_qa_timeoutmsg.get()
        qa.rewards = [line.strip() for line in
                      (self.qa_rewards_box.get('1.0', 'end') or '').splitlines()
                      if line.strip()]
        qa.validate()
        cfg.validate()
        if not cfg.save():
            self._append_log('问答设置保存失败（磁盘/权限？）。', 'error')
            return
        self._refresh_qa()
        self._append_log('问答设置已保存。', 'info')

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
        except Exception as exc:
            messagebox.showerror('aafm', '导入失败：\n' + str(exc))

    def _on_qa_export(self) -> None:
        path = filedialog.asksaveasfilename(title='导出题库 JSON', defaultextension='.json',
                                            filetypes=[('JSON', '*.json')])
        if not path:
            return
        try:
            count = self.controller.quiz_store.export_json(Path(path))
            self._append_log('题库已导出 %d 题：%s' % (count, path), 'info')
        except Exception as exc:
            messagebox.showerror('aafm', '导出失败：\n' + str(exc))

    def _refresh_qa(self) -> None:
        try:
            count = self.controller.quiz_store.count()
            current = self.controller.quiz.current
            title = current.get('q') if current else '（当前没有题目）'
            self.qa_info.config(text='题库：%d 题 ｜ 当前：%s' % (count, title))
        except Exception:
            pass

    # ---------------- 聊天记录网页 ----------------
    def _on_save_chatlog(self) -> None:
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
        cl.keywords = list(cl.playerKeywords)
        cl.keywordOnly = cl.playerKeywordOnly
        cl.validate()
        if not cfg.save():
            self._append_log('聊天记录设置保存失败（磁盘/权限？）。', 'error')
            return
        self._refresh_chatlog_info()
        self._append_log('聊天记录设置已保存。', 'info')

    def _on_open_chat_page(self) -> None:
        import webbrowser
        webbrowser.open(self.controller.chat_page_url())

    def _refresh_chatlog_info(self) -> None:
        try:
            stats = self.controller.chat_log.stats()
            self.chatlog_info.config(
                text='已记录 %d 条（玩家 %d 人）｜ %s ｜ 数据：%s'
                     % (stats['entries'], stats['players'],
                        self.controller.chat_page_url(), stats['dir']))
        except Exception:  # noqa: BLE001
            pass

    def _build_roster_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 玩家资料库 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        self._build_roster_frame(sc.inner)

    # ------------------------------------------------------------------
    # 玩家配置内的：随机发言 / 屏蔽命令（表格 + 红绿启用按钮）
    # ------------------------------------------------------------------
    def _make_toggle_button(self, parent, var, on_change=None):
        """A green (enabled) / red (disabled) toggle button bound to ``var``."""
        btn = tk.Button(parent, relief='flat', fg='white', font=('Segoe UI', 9, 'bold'),
                        width=8, cursor='hand2')

        def refresh():
            if var.get():
                btn.config(text='已启用', bg='#2e7d32', activebackground='#276b2a')
            else:
                btn.config(text='已禁用', bg='#c62828', activebackground='#a52222')

        def toggle():
            var.set(not var.get())
            refresh()
            if on_change:
                try:
                    on_change()
                except Exception:  # noqa: BLE001
                    pass

        btn.config(command=toggle)
        refresh()
        return btn, refresh

    def _chk(self, parent, text='', variable=None, command=None, **kw):
        """Drop-in Checkbutton replacement: a green(enabled)/red(disabled) button."""
        btn = tk.Button(parent, relief='flat', bd=0, anchor='w', justify='left',
                        activeforeground='white', cursor='hand2', wraplength=680)

        def refresh():
            try:
                on = bool(variable.get()) if variable is not None else False
            except Exception:  # noqa: BLE001
                on = False
            btn.config(text=('● ' if on else '○ ') + str(text),
                       fg='white',
                       bg=('#2e7d32' if on else '#c62828'),
                       activebackground=('#276b2a' if on else '#a52222'))

        def click():
            if variable is not None:
                variable.set(not variable.get())
            refresh()
            if command:
                try:
                    command()
                except Exception:  # noqa: BLE001
                    pass

        btn.config(command=click)
        if variable is not None:
            try:
                variable.trace_add('write', lambda *a: refresh())
            except Exception:  # noqa: BLE001
                pass
        refresh()
        return btn

    def _build_random_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='随机发言（每条独立随机时间，最小~最大秒）', padding=8)
        frm.pack(fill='x', pady=(0, 8))

        self.var_idle_enabled = tk.BooleanVar(value=False)
        head = ttk.Frame(frm)
        head.pack(fill='x')
        self.idle_toggle_btn, self._refresh_idle_toggle = self._make_toggle_button(
            head, self.var_idle_enabled, on_change=self._on_idle_toggle)
        self.idle_toggle_btn.pack(side='left')
        ttk.Label(head, text='  每次条数').pack(side='left', padx=(8, 2))
        self.var_idle_cmin = tk.StringVar()
        self.var_idle_cmax = tk.StringVar()
        ttk.Entry(head, textvariable=self.var_idle_cmin, width=4).pack(side='left')
        ttk.Label(head, text='~').pack(side='left')
        ttk.Entry(head, textvariable=self.var_idle_cmax, width=4).pack(side='left')
        ttk.Label(head, text='  文本', foreground='#888888').pack(side='left', padx=(8, 0))
        ttk.Label(head, text='最小秒', foreground='#888888').pack(side='right', padx=(0, 56))
        ttk.Label(head, text='最大秒', foreground='#888888').pack(side='right', padx=(0, 6))

        self.random_rows_frame = ttk.Frame(frm)
        self.random_rows_frame.pack(fill='x')
        self._random_rows = []
        ttk.Button(frm, text='＋ 添加一行', command=lambda: self._add_random_row()).pack(
            anchor='w', pady=(6, 0))
        ttk.Label(frm, text='每条按自己的「最小~最大秒」随机到点发言；支持 & 颜色码。',
                  foreground='#888888').pack(anchor='w', pady=(2, 0))

    def _add_random_row(self, text: str = '', lo: int = 60, hi: int = 300):
        row = ttk.Frame(self.random_rows_frame)
        row.pack(fill='x', pady=2)
        t_var = tk.StringVar(value=str(text))
        lo_var = tk.StringVar(value=str(lo))
        hi_var = tk.StringVar(value=str(hi))
        ttk.Entry(row, textvariable=t_var).pack(side='left', fill='x', expand=True)
        ttk.Entry(row, textvariable=hi_var, width=7).pack(side='right', padx=(4, 0))
        ttk.Entry(row, textvariable=lo_var, width=7).pack(side='right', padx=(4, 0))

        def remove():
            try:
                row.destroy()
            finally:
                self._random_rows = [r for r in self._random_rows if r['row'] is not row]

        ttk.Button(row, text='删除', command=remove).pack(side='right', padx=(6, 0))
        rec = {'text': t_var, 'min': lo_var, 'max': hi_var, 'row': row}
        self._random_rows.append(rec)
        return rec

    def _build_command_block_frame(self, parent) -> None:
        frm = ttk.LabelFrame(
            parent, text='屏蔽命令（防止提示词注入执行危险命令，如 pay / kick / ban）', padding=8)
        frm.pack(fill='x', pady=(0, 8))

        self.var_cmdblock_enabled = tk.BooleanVar(value=True)
        head = ttk.Frame(frm)
        head.pack(fill='x')
        self.cmd_toggle_btn, self._refresh_cmd_toggle = self._make_toggle_button(
            head, self.var_cmdblock_enabled, on_change=self._on_cmdblock_toggle)
        self.cmd_toggle_btn.pack(side='left')
        ttk.Label(head, text='  机器人发出的这些命令会被拦截（不含斜杠）',
                  foreground='#888888').pack(side='left', padx=(8, 0))

        self.cmd_rows_frame = ttk.Frame(frm)
        self.cmd_rows_frame.pack(fill='x')
        self._cmd_rows = []
        ttk.Button(frm, text='＋ 添加一行', command=lambda: self._add_command_row()).pack(
            anchor='w', pady=(6, 0))

        msgrow = ttk.Frame(frm)
        msgrow.pack(fill='x', pady=(6, 0))
        ttk.Label(msgrow, text='屏蔽后发送').pack(side='left')
        self.var_cmdblock_msg = tk.StringVar()
        ttk.Entry(msgrow, textvariable=self.var_cmdblock_msg).pack(
            side='left', fill='x', expand=True, padx=(6, 0))
        ttk.Label(frm, text='占位符 {cmd}=命令名；留空=只拦截不发送。支持 & 颜色码。',
                  foreground='#888888').pack(anchor='w', pady=(2, 0))

    def _add_command_row(self, cmd: str = ''):
        row = ttk.Frame(self.cmd_rows_frame)
        row.pack(fill='x', pady=2)
        var = tk.StringVar(value=str(cmd))
        ttk.Entry(row, textvariable=var).pack(side='left', fill='x', expand=True)

        def remove():
            try:
                row.destroy()
            finally:
                self._cmd_rows = [r for r in self._cmd_rows if r['row'] is not row]

        ttk.Button(row, text='删除', command=remove).pack(side='right', padx=(6, 0))
        rec = {'cmd': var, 'row': row}
        self._cmd_rows.append(rec)
        return rec

    # ------------------------------------------------------------------
    # Tab: QQ 转述
    # ------------------------------------------------------------------
    def _build_qq_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' QQ 转述 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        self._build_qq_frame(sc.inner)

    # ------------------------------------------------------------------
    # Tab: 重连 / 踢出
    # ------------------------------------------------------------------
    def _build_reconnect_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 重连/踢出 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        frm = ttk.LabelFrame(sc.inner, text='非主动断线与被踢出后的自动处理', padding=8)
        frm.pack(fill='x', pady=(8, 0))

        self.var_reconnect_enabled = tk.BooleanVar(value=True)
        self.var_reconnect_delay = tk.StringVar()
        self.var_reconnect_unit = tk.StringVar(value='秒')
        self.var_reconnect_max = tk.StringVar()
        self.var_keep_retry = tk.BooleanVar(value=False)
        self.var_keep_retry_max = tk.StringVar()
        self.var_kick_lobby = tk.BooleanVar(value=True)
        self.var_kick_lobby_delay = tk.StringVar()

        ttk.Checkbutton(frm, text='启用自动重连（服务器掉线 / 被踢出 / 命中触发语时；手动点「断开」不会重连）',
                        variable=self.var_reconnect_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='重连间隔').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_reconnect_delay, width=8).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Combobox(frm, textvariable=self.var_reconnect_unit, state='readonly',
                     values=['秒', '分钟', '小时', '天'], width=6).grid(
            row=1, column=2, sticky='w', padx=4, pady=3)
        self._entry(frm, 2, '最大重连次数（重连成功后重置）', self.var_reconnect_max)

        self.var_proactive_enabled = tk.BooleanVar(value=False)
        self.var_proactive_value = tk.StringVar()
        self.var_proactive_unit = tk.StringVar(value='分钟')
        ttk.Checkbutton(frm, text='在线定时主动重连（每隔设定时间断开重连一次）',
                        variable=self.var_proactive_enabled).grid(
            row=3, column=0, columnspan=2, sticky='w', padx=4, pady=(8, 3))
        ttk.Entry(frm, textvariable=self.var_proactive_value, width=8).grid(
            row=3, column=2, sticky='w', padx=4, pady=(8, 3))
        ttk.Combobox(frm, textvariable=self.var_proactive_unit, state='readonly',
                     values=['秒', '分钟', '小时', '天'], width=6).grid(
            row=3, column=3, sticky='w', padx=4, pady=(8, 3))

        ttk.Checkbutton(frm, text='被踢出并重连成功后自动发送 /lobby',
                        variable=self.var_kick_lobby).grid(
            row=4, column=0, columnspan=4, sticky='w', padx=4, pady=(8, 3))
        self._entry(frm, 5, '/lobby 延迟（秒）', self.var_kick_lobby_delay)

        ttk.Label(frm, text='自定义重连触发语（每行一个，正则/包含，命中即自动重连）').grid(
            row=6, column=0, columnspan=5, sticky='w', padx=4, pady=(8, 2))
        self.reconnect_triggers_text = tk.Text(frm, height=4, width=72, wrap='word')
        self.reconnect_triggers_text.grid(row=7, column=0, columnspan=5, sticky='we', padx=4)
        ttk.Label(frm, text='例：You were kicked from lobby  —— 服务器聊天/公告里出现该句就重连。',
                  foreground='#888888', wraplength=720, justify='left').grid(
            row=8, column=0, columnspan=5, sticky='w', padx=4, pady=(2, 0))

        ttk.Label(frm,
                  text='说明：连接意外结束（被踢/掉线）时按上面设置自动重连；若属于 LittleSkin '
                       '登录失效，则走自动重新登录流程，不做普通重连。重连成功进入服务器后，'
                       '等待「/lobby 延迟」再发送 /lobby。',
                  foreground='#888888', wraplength=720, justify='left').grid(
            row=9, column=0, columnspan=5, sticky='w', padx=4, pady=(6, 0))

        active = ttk.LabelFrame(sc.inner, text='主动连接', padding=8)
        active.pack(fill='x', pady=(8, 0))

        self.var_autolobby_enabled = tk.BooleanVar(value=False)
        self.var_autolobby_value = tk.StringVar()
        self.var_autolobby_unit = tk.StringVar(value='分钟')
        r1 = ttk.Frame(active)
        r1.pack(fill='x')
        b1, _ = self._make_toggle_button(r1, self.var_autolobby_enabled,
                                         on_change=self._on_active_toggle)
        b1.pack(side='left')
        ttk.Label(r1, text='  每隔').pack(side='left', padx=(8, 2))
        ttk.Entry(r1, textvariable=self.var_autolobby_value, width=6).pack(side='left')
        ttk.Combobox(r1, textvariable=self.var_autolobby_unit, state='readonly',
                     values=['秒', '分钟', '小时'], width=6).pack(side='left', padx=4)
        ttk.Label(r1, text='主动发送 /lobby 进入服务器大厅').pack(side='left', padx=4)

        self.var_onlinecheck_enabled = tk.BooleanVar(value=False)
        self.var_onlinecheck_value = tk.StringVar()
        self.var_onlinecheck_unit = tk.StringVar(value='分钟')
        self.var_onlinecheck_retry = tk.StringVar()
        r2 = ttk.Frame(active)
        r2.pack(fill='x', pady=(6, 0))
        b2, _ = self._make_toggle_button(r2, self.var_onlinecheck_enabled,
                                         on_change=self._on_active_toggle)
        b2.pack(side='left')
        ttk.Label(r2, text='  每隔').pack(side='left', padx=(8, 2))
        ttk.Entry(r2, textvariable=self.var_onlinecheck_value, width=6).pack(side='left')
        ttk.Combobox(r2, textvariable=self.var_onlinecheck_unit, state='readonly',
                     values=['秒', '分钟', '小时'], width=6).pack(side='left', padx=4)
        ttk.Label(r2, text='检测在线；离线时每').pack(side='left', padx=4)
        ttk.Entry(r2, textvariable=self.var_onlinecheck_retry, width=6).pack(side='left')
        ttk.Label(r2, text='秒重试，直到连上').pack(side='left', padx=4)

    def _on_active_toggle(self):
        if not self._gather_config():
            return
        self._append_log('主动连接设置已更新。', 'info')

    # ------------------------------------------------------------------
    # Tab: 界面美化
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 扩展功能（v0.4.3）：Tweakeroo / TweakerMore / 自动钓鱼 / 投影打印 / 容器区域 /
    # MiniHUD 汇报 / 聊天头像
    # ------------------------------------------------------------------
    def _build_features_tab(self) -> None:
        from . import features as features_mod
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 扩展功能 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        self._feature_vars: Dict[str, Any] = {}
        self._feature_dialog = None
        self._feature_progress_label = None
        self._feature_dialog_ctrl: Dict[str, Any] = {}
        ttk.Label(
            sc.inner,
            text='每个功能前面的勾就是总开关（切换即时生效并写入 config.json）；'
                 '点「配置」打开该功能的详细设置。投影打印 / 容器区域也可在「配置」里开始、暂停、停止。',
            wraplength=820, justify='left').pack(anchor='w', padx=4, pady=(4, 2))
        for group, defs in features_mod.groups():
            frm = ttk.LabelFrame(sc.inner, text=group, padding=8)
            frm.pack(fill='x', padx=4, pady=(8, 0))
            for fdef in defs:
                row = ttk.Frame(frm)
                row.pack(fill='x', pady=3)
                var = tk.BooleanVar(
                    value=self.controller.config.features.enabled(fdef.id))
                self._feature_vars[fdef.id] = var
                ttk.Checkbutton(row, text=fdef.name, variable=var,
                                command=lambda fid=fdef.id: self._on_feature_toggle(fid)
                                ).pack(side='left')
                ttk.Button(row, text='配置', width=6,
                           command=lambda fid=fdef.id: self._open_feature_dialog(fid)
                           ).pack(side='right', padx=(8, 0))
                ttk.Label(row, text=fdef.desc, foreground='#8a8a8a',
                          wraplength=560, justify='left').pack(side='left', padx=(12, 0))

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
            messagebox.showerror('扩展功能', f'保存失败：{exc}')
            return
        self._append_log(f'[扩展功能] {fid} 已' + ('开启' if enabled else '关闭'), 'info')

    def _browse_feature_file(self, var) -> None:
        path = filedialog.askopenfilename(
            title='选择投影文件（.litematic）',
            filetypes=[('Litematica 投影', '*.litematic'), ('所有文件', '*.*')])
        if path:
            var.set(path)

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
        win = tk.Toplevel(self.root)
        win.title('配置 - ' + fdef.name)
        win.geometry('760x580')
        self._feature_dialog = win
        self._feature_dialog_fid = fid
        self._feature_dialog_ctrl = {}
        self._feature_progress_label = None
        win.protocol('WM_DELETE_WINDOW', self._close_feature_dialog)

        sc = ScrollFrame(win)
        sc.pack(fill='both', expand=True, padx=8, pady=(8, 0))
        ttk.Label(sc.inner, text=fdef.desc, wraplength=700, justify='left').pack(
            anchor='w', padx=4, pady=(4, 6))
        if fdef.chat:
            ttk.Label(sc.inner, text='聊天命令：' + fdef.chat, wraplength=700,
                      foreground='#4a90d9', justify='left').pack(anchor='w', padx=4, pady=(0, 8))
        for p in fdef.params:
            row = ttk.Frame(sc.inner)
            row.pack(fill='x', padx=4, pady=3)
            ttk.Label(row, text=p.label, width=28, anchor='w').pack(side='left')
            val = values.get(p.key, p.default)
            if p.kind == 'bool':
                var = tk.BooleanVar(value=bool(val))
                ttk.Checkbutton(row, variable=var).pack(side='left', padx=4)
            elif p.kind == 'choice':
                var = tk.StringVar(value=str(val))
                ttk.Combobox(row, textvariable=var, values=list(p.choices or ()),
                             state='readonly', width=22).pack(side='left', padx=4)
            else:
                if p.kind == 'int' and isinstance(val, float) and float(val).is_integer():
                    text = str(int(val))
                else:
                    text = '' if val is None else str(val)
                var = tk.StringVar(value=text)
                ttk.Entry(row, textvariable=var, width=36).pack(side='left', padx=4)
                if p.kind == 'file':
                    ttk.Button(row, text='浏览…', width=6,
                               command=lambda v=var: self._browse_feature_file(v)
                               ).pack(side='left', padx=4)
            self._feature_dialog_ctrl[p.key] = (p, var)
            if p.hint:
                ttk.Label(sc.inner, text=p.hint, foreground='#8a8a8a',
                          wraplength=700, justify='left').pack(
                    anchor='w', padx=(32, 4), pady=(0, 2))

        bar = ttk.Frame(win)
        bar.pack(fill='x', padx=8, pady=8)
        ttk.Button(bar, text='保存', command=lambda: self._save_feature_dialog(True)
                   ).pack(side='left', padx=2)
        ttk.Button(bar, text='恢复默认', command=self._reset_feature_dialog
                   ).pack(side='left', padx=2)
        if fid == 'printer':
            ttk.Button(bar, text='开始打印',
                       command=self._start_printer_from_dialog).pack(side='left', padx=(18, 2))
            ttk.Button(bar, text='暂停', width=5,
                       command=lambda: self.controller.printer_control('pause')
                       ).pack(side='left', padx=2)
            ttk.Button(bar, text='继续', width=5,
                       command=lambda: self.controller.printer_control('resume')
                       ).pack(side='left', padx=2)
            ttk.Button(bar, text='停止', width=5,
                       command=lambda: self.controller.printer_control('stop')
                       ).pack(side='left', padx=2)
        ttk.Button(bar, text='关闭', command=self._close_feature_dialog).pack(side='right', padx=2)
        if fid == 'printer':
            lbl = ttk.Label(win, text='进度：空闲', foreground='#4a90d9')
            lbl.pack(anchor='w', padx=12, pady=(0, 8))
            self._feature_progress_label = lbl
            last = getattr(self.controller, '_printer_last_progress', None)
            if last:
                self._update_printer_progress(last)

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
            except (TypeError, ValueError, tk.TclError):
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
            messagebox.showerror('扩展功能', f'保存失败：{exc}')
            return False
        if ok and show_msg:
            self._append_log(f'[扩展功能] {fid} 配置已保存', 'info')
        elif not ok:
            messagebox.showwarning('扩展功能', '保存失败：未知功能。')
        return bool(ok)

    def _reset_feature_dialog(self) -> None:
        fid = getattr(self, '_feature_dialog_fid', '')
        if not fid:
            return
        try:
            self.controller.reset_feature(fid)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('扩展功能', f'恢复默认失败：{exc}')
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
                lbl.config(text='结果：' + str(ev.get('message') or ''))
                return
            cur = ev.get('current') or {}
            pos = (f"｜当前 ({cur.get('x')},{cur.get('y')},{cur.get('z')})"
                   if isinstance(cur, dict) and cur else '')
            lbl.config(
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

    def _build_appearance_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 界面美化 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        frm = ttk.LabelFrame(sc.inner, text='窗口背景图片与明暗', padding=8)
        frm.pack(fill='x', pady=(8, 0))

        self.var_bg_image = tk.StringVar()
        self.var_bg_darkness = tk.IntVar(value=40)
        self.var_text_theme = tk.StringVar(value=_THEME_AUTO)

        ttk.Label(frm, text='背景图片').grid(row=0, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_bg_image, width=52).grid(
            row=0, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Button(frm, text='选择图片…', command=self._on_choose_background).grid(
            row=0, column=3, sticky='w', padx=4, pady=3)
        ttk.Button(frm, text='清除', command=self._on_clear_background).grid(
            row=0, column=4, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='支持 PNG / JPG；图片仅作为窗口背景，面板保持纯色。',
                  foreground='#888888').grid(row=1, column=0, columnspan=5, sticky='w', padx=4)

        ttk.Label(frm, text='暗度').grid(row=2, column=0, sticky='w', padx=4, pady=(8, 3))
        ttk.Scale(frm, from_=0, to=100, orient='horizontal',
                  variable=self.var_bg_darkness,
                  command=self._on_darkness_changed).grid(
            row=2, column=1, columnspan=2, sticky='we', padx=4, pady=(8, 3))
        self.bg_darkness_label = ttk.Label(frm, text='40%', foreground='#888888')
        self.bg_darkness_label.grid(row=2, column=3, sticky='w', padx=4)

        ttk.Label(frm, text='字体主题').grid(row=3, column=0, sticky='w', padx=4, pady=3)
        self.theme_combo = ttk.Combobox(frm, textvariable=self.var_text_theme, state='readonly',
                                        values=[_THEME_AUTO, _THEME_LIGHT, _THEME_DARK], width=24)
        self.theme_combo.grid(row=3, column=1, sticky='w', padx=4, pady=3)
        self.theme_combo.bind('<<ComboboxSelected>>', lambda e: self._on_text_theme_changed())

        ttk.Button(frm, text='应用并保存', command=self._on_apply_appearance).grid(
            row=4, column=0, sticky='w', padx=4, pady=(10, 2))
        ttk.Label(frm, text='「自动」会根据背景图片亮度决定黑字/白字：亮底黑字、暗底白字。',
                  foreground='#888888', wraplength=720, justify='left').grid(
            row=5, column=0, columnspan=5, sticky='w', padx=4)
        frm.columnconfigure(1, weight=1)

    def _on_choose_background(self) -> None:
        path = filedialog.askopenfilename(
            title='选择背景图片',
            filetypes=[('图片', '*.png *.jpg *.jpeg'), ('所有文件', '*.*')])
        if not path:
            return
        self.var_bg_image.set(path)
        self.controller.config.appearance.backgroundImage = path
        self._refresh_background_image()

    def _on_clear_background(self) -> None:
        self.var_bg_image.set('')
        self.controller.config.appearance.backgroundImage = ''
        self._refresh_background_image()

    def _on_darkness_changed(self, _value=None) -> None:
        value = int(self.var_bg_darkness.get())
        self.controller.config.appearance.backgroundDarkness = value
        try:
            self.bg_darkness_label.config(text=f'{value}%')
        except Exception:  # noqa: BLE001
            pass
        self._render_background()

    def _on_text_theme_changed(self) -> None:
        self.controller.config.appearance.textTheme = _THEME_LABEL_TO_VALUE.get(
            self.var_text_theme.get(), 'auto')
        self._apply_theme()
        self._render_background()

    def _on_apply_appearance(self) -> None:
        if not self._gather_config():
            return
        self._refresh_background_image()
        self._append_log('界面设置已保存。', 'info')
        messagebox.showinfo('aafm AI 玩家', '界面设置已保存。')

    # ------------------------------------------------------------------
    # 文档转书 actions
    # ------------------------------------------------------------------
    def _on_choose_book_file(self) -> None:
        path = filedialog.askopenfilename(
            title='选择要转换的文档',
            filetypes=[('文档', '*.txt *.docx *.doc'), ('所有文件', '*.*')])
        if not path:
            return
        self.var_book_file.set(path)
        self._on_preview_book()

    def _book_pages(self):
        """Read the chosen document and split it into pages (or None on error)."""
        path = self.var_book_file.get().strip()
        if not path:
            messagebox.showwarning('aafm', '请先选择要转换的文档。')
            return None
        if not os.path.exists(path):
            messagebox.showerror('aafm', f'文件不存在：\n{path}')
            return None
        max_lines = self._parse_int(self.var_book_pagelines.get(), 14)
        max_lines = max(1, min(docbook.MAX_LINES_PER_PAGE, max_lines))
        try:
            # Pagination is driven by the line count; the character count is only
            # the game's hard limit (1024) used as a safety cap.
            pages = docbook.load_pages(
                path, max_chars=docbook.MAX_PAGE_CHARS, max_lines=max_lines)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror('aafm', f'读取文档失败：\n{e}')
            return None
        return pages

    def _on_preview_book(self) -> None:
        pages = self._book_pages()
        if pages is None:
            return
        self.book_preview.configure(state='normal')
        self.book_preview.delete('1.0', 'end')
        if not pages:
            self.book_preview.insert('end', '（没有解析到文本内容）')
        else:
            total_chars = sum(len(p) for p in pages)
            self.book_preview.insert(
                'end', f'共 {len(pages)} 页，{total_chars} 字符。\n'
                       f'（每页 ≤ {docbook.MAX_LINES_PER_PAGE} 行，行宽按保守字体估算 ≤ '
                       f'{docbook.PAGE_LINE_WIDTH}px，不会超出书页）\n'
                       + '=' * 48 + '\n')
            for i, page in enumerate(pages, 1):
                lines = page.split('\n')
                max_w = max((docbook.line_width(x) for x in lines), default=0)
                self.book_preview.insert(
                    'end',
                    f'—— 第 {i} 页 ({len(page)} 字 / {len(lines)} 行 / 最宽 {max_w}px) ——\n')
                self.book_preview.insert('end', page + '\n\n')
        self.book_preview.configure(state='disabled')
        self._append_log(f'已预览分页：{len(pages)} 页。', 'info')

    def _on_write_book(self) -> None:
        pages = self._book_pages()
        if pages is None:
            return
        if not pages:
            messagebox.showwarning('aafm', '没有解析到可写入的文本内容。')
            return
        if not self._gather_config():
            return
        cfg = self.controller.config.docBook
        if cfg.signBook and not cfg.titleTemplate.strip():
            if not messagebox.askyesno(
                    'aafm', '已勾选“编辑为成书”，但书名模板为空，将签名为无标题成书。继续吗？'):
                return
        ok = self.controller.write_book(
            pages,
            start_text=cfg.startText,
            end_text=cfg.endText,
            end_drop=cfg.endDrop,
            auto_get_book=cfg.autoGetBook,
            pages_per_book=cfg.pagesPerBook,
            sign_book=cfg.signBook,
            title_template=cfg.titleTemplate,
            doc_file=self.var_book_file.get().strip(),
            start_page=0, book_start=1)
        if ok:
            self._append_log(
                f'已发送写入指令：{len(pages)} 页（引擎将写入书与笔）。', 'sent')
        else:
            self._append_log('写入指令发送失败（未连接或引擎未就绪）。', 'error')

    def _on_book_control(self, action: str) -> None:
        # Persistence failure must not prevent pausing/stopping an active job.
        self._gather_config()
        self.controller.pause_book(action)

    def _on_continue_book(self) -> None:
        if not self._gather_config():
            return
        self.controller.continue_book()

    def _on_rewrite_book(self) -> None:
        if not messagebox.askyesno('aafm', '从第一页重新写入？（已记录的进度将被覆盖）'):
            return
        if not self._gather_config():
            return
        self.controller.rewrite_book()

    def _on_start_from_book(self) -> None:
        """Start writing from the N-th volume (册/本): page offset + {number}."""
        pages = self._book_pages()
        if pages is None:
            return
        if not pages:
            messagebox.showwarning('aafm', '没有解析到可写入的文本内容。')
            return
        if not self._gather_config():
            return
        cfg = self.controller.config.docBook
        per_book = max(1, int(cfg.pagesPerBook or 100))
        total_books = max(1, (len(pages) + per_book - 1) // per_book)
        book_no = self._parse_int(self.var_book_startbook.get(), 1)
        if book_no < 1:
            book_no = 1
        if book_no > total_books:
            messagebox.showwarning(
                'aafm', f'本文档共约 {total_books} 册，起始册号 {book_no} 超出范围。')
            return
        start_page = (book_no - 1) * per_book
        ok = self.controller.write_book(
            pages,
            start_text=cfg.startText,
            end_text=cfg.endText,
            end_drop=cfg.endDrop,
            auto_get_book=cfg.autoGetBook,
            pages_per_book=per_book,
            sign_book=cfg.signBook,
            title_template=cfg.titleTemplate,
            doc_file=self.var_book_file.get().strip(),
            start_page=start_page, book_start=book_no)
        if ok:
            self._append_log(
                f'已发送写入指令：从第 {book_no} 册（第 {start_page + 1} 页）开始。', 'sent')
        else:
            self._append_log('写入指令发送失败（未连接或引擎未就绪）。', 'error')

    def _on_check_book_stock(self) -> None:
        if not self.controller.check_book_stock():
            self._append_log('检查背包失败：未连接或引擎未就绪。', 'error')
        else:
            self._append_log('已发送检查指令，结果会显示在日志里。', 'sent')

    def _on_clear_book(self) -> None:
        if not messagebox.askyesno(
                'aafm',
                '确定要清空机器人背包里所有「书与笔」的内容吗？\n'
                '（只删除书页文字，不删除书与笔本身）'):
            return
        if self.controller.clear_book():
            self._append_log('已发送清空书与笔指令（引擎将删除书页内容）。', 'sent')
        else:
            self._append_log('清空指令发送失败（未连接或引擎未就绪）。', 'error')

    def _build_qq_frame(self, parent) -> None:
        # ============ 模块 1：网关设置 ============
        net = ttk.LabelFrame(parent, text='网关设置（OneBot 11：SnowLuma / NapCat）', padding=8)
        net.pack(fill='x', pady=(8, 0))

        self.var_qq_framework = tk.StringVar(value='SnowLuma')
        self.var_qq_enabled = tk.BooleanVar(value=False)
        self.var_qq_mode = tk.StringVar(value='forward')
        self.var_qq_url = tk.StringVar()
        self.var_qq_token = tk.StringVar()
        self.var_qq_listen_host = tk.StringVar()
        self.var_qq_listen_port = tk.StringVar()
        self.var_qq_launcher = tk.StringVar()
        self._qq_editing_framework = 'snowluma'

        r = ttk.Frame(net)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='启动框架').pack(side='left')
        fwbox = ttk.Combobox(r, textvariable=self.var_qq_framework, state='readonly',
                             values=['SnowLuma', 'NapCat'], width=10)
        fwbox.pack(side='left', padx=(4, 12))
        fwbox.bind('<<ComboboxSelected>>', lambda e: self._on_qq_framework_changed())

        r = ttk.Frame(net)
        r.pack(fill='x', pady=2)
        self.qq_launcher_label = ttk.Label(r, text='启动路径')
        self.qq_launcher_label.pack(side='left')
        ttk.Entry(r, textvariable=self.var_qq_launcher).pack(
            side='left', fill='x', expand=True, padx=(4, 0))

        r = ttk.Frame(net)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='连接模式').pack(side='left')
        ttk.Combobox(r, textvariable=self.var_qq_mode, state='readonly',
                     values=['forward', 'reverse'], width=9).pack(side='left', padx=(4, 10))
        ttk.Label(r, text='正向地址').pack(side='left')
        ttk.Entry(r, textvariable=self.var_qq_url).pack(
            side='left', fill='x', expand=True, padx=(4, 0))

        r = ttk.Frame(net)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='Access Token').pack(side='left')
        ttk.Entry(r, textvariable=self.var_qq_token, show='*', width=26).pack(
            side='left', padx=(4, 12))
        ttk.Label(r, text='反向监听').pack(side='left')
        ttk.Entry(r, textvariable=self.var_qq_listen_host, width=13).pack(side='left', padx=(4, 2))
        ttk.Entry(r, textvariable=self.var_qq_listen_port, width=6).pack(side='left')

        r = ttk.Frame(net)
        r.pack(fill='x', pady=(6, 0))
        ttk.Button(r, text='启动', command=self._on_qq_launch_framework).pack(side='left', padx=2)
        ttk.Button(r, text='快速登录', command=self._on_qq_quick_login).pack(side='left', padx=2)
        ttk.Button(r, text='连接', command=self._on_qq_start).pack(side='left', padx=2)
        ttk.Button(r, text='重连', command=self._on_qq_reconnect).pack(side='left', padx=2)
        ttk.Button(r, text='断开', command=self._on_qq_stop).pack(side='left', padx=2)
        self.qq_status_label = ttk.Label(r, text='未连接', foreground='#999999')
        self.qq_status_label.pack(side='left', padx=12)

        ttk.Label(net,
                  text='SnowLuma 填它解压后的目录；NapCat 填含 launcher-win10.bat 的目录（留空用项目自带的 NapCat/）。'
                       '两个框架的路径 / 地址 / Token 各自独立保存，切换「启动框架」即切换。',
                  foreground='#888888', wraplength=780, justify='left').pack(anchor='w', padx=2, pady=(4, 0))

        # ============ 模块 2：双向转发 ============
        relay = ttk.LabelFrame(parent, text='双向转发', padding=8)
        relay.pack(fill='x', pady=(8, 0))

        q2m = ttk.LabelFrame(relay, text='QQ → MC：群消息转述到游戏公屏', padding=6)
        q2m.pack(fill='x')
        self.var_qq_groups = tk.StringVar()
        self.var_qq_format = tk.StringVar()
        self.var_qq_tool_trigger = tk.StringVar()
        self.var_qq_to_mc = tk.BooleanVar(value=True)
        self.var_qq_require_tool = tk.BooleanVar(value=False)
        r = ttk.Frame(q2m)
        r.pack(fill='x', pady=2)
        ttk.Checkbutton(r, text='启用 QQ → MC（关闭只停止发到游戏，不断开 QQ、不影响 MC → QQ）',
                        variable=self.var_qq_to_mc,
                        command=self._on_qq_to_mc).pack(side='left')
        r = ttk.Frame(q2m)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='群号').pack(side='left')
        ttk.Entry(r, textvariable=self.var_qq_groups).pack(
            side='left', fill='x', expand=True, padx=(4, 8))
        ttk.Label(r, text='多个用逗号/空格分隔；留空=全部群', foreground='#888888').pack(side='left')
        r = ttk.Frame(q2m)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='转述格式').pack(side='left')
        ttk.Entry(r, textvariable=self.var_qq_format).pack(
            side='left', fill='x', expand=True, padx=(4, 8))
        ttk.Label(r, text='{group} {name} {message}', foreground='#888888').pack(side='left')
        ttk.Label(q2m, text='图片/表情/视频等非文本以 [图片]/[表情]/[视频] 占位；'
                            '勾选「图片/视频转本地链接」后图片和 .mp4 视频会变成链接。',
                  foreground='#888888', wraplength=780, justify='left').pack(anchor='w', padx=2, pady=(2, 0))
        r_tool = ttk.Frame(q2m)
        r_tool.pack(fill='x', pady=(4, 0))
        ttk.Label(r_tool, text='QQ 触发词').pack(side='left')
        ttk.Entry(r_tool, textvariable=self.var_qq_tool_trigger,
                  width=18).pack(side='left', padx=(4, 8))
        ttk.Label(r_tool, text='例：[AI工具]在线玩家 / 视频 / 音乐 歌名 / 帮助菜单 / 绑定游戏账号 <ID> / 签到 / 积分；'
                               '帮助菜单会自动替换成这里设的触发词。',
                  foreground='#888888').pack(side='left')
        r_req = ttk.Frame(q2m)
        r_req.pack(fill='x', pady=(4, 0))
        ttk.Checkbutton(r_req, text='仅转发带群内工具提示词的群消息（不勾=全部直接转发）',
                        variable=self.var_qq_require_tool).pack(side='left')

        m2q = ttk.LabelFrame(relay, text='MC → QQ：公屏消息以触发词开头即发送到群', padding=6)
        m2q.pack(fill='x', pady=(8, 0))
        self.var_mc2qq_enabled = tk.BooleanVar(value=False)
        self.var_mc2qq_trigger = tk.StringVar()
        self.var_mc2qq_group = tk.StringVar()
        self.var_mc2qq_format = tk.StringVar()
        self.var_mc2qq_cooldown = tk.StringVar()
        self.var_mc2qq_ok = tk.StringVar()
        self.var_mc2qq_fail = tk.StringVar()
        self.var_sleep_enabled = tk.BooleanVar(value=True)
        self.var_sleep_keywords = tk.StringVar()
        self.var_sleep_image = tk.StringVar()
        self.var_sleep_cooldown = tk.StringVar()
        self.var_sleep_ocr = tk.BooleanVar(value=True)
        r = ttk.Frame(m2q)
        r.pack(fill='x', pady=2)
        ttk.Checkbutton(r, text='启用 MC → QQ', variable=self.var_mc2qq_enabled).pack(side='left')
        ttk.Label(r, text='触发词（, 分隔）').pack(side='left', padx=(12, 4))
        ttk.Entry(r, textvariable=self.var_mc2qq_trigger, width=24).pack(side='left')
        ttk.Label(r, text='目标群').pack(side='left', padx=(12, 4))
        ttk.Entry(r, textvariable=self.var_mc2qq_group, width=16).pack(side='left')
        ttk.Label(r, text='留空=用上方群号第一个；也可 [sentQ:群号] 临时指定',
                  foreground='#888888').pack(side='left', padx=(6, 0))
        r = ttk.Frame(m2q)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='消息模板').pack(side='left')
        ttk.Entry(r, textvariable=self.var_mc2qq_format).pack(
            side='left', fill='x', expand=True, padx=(4, 8))
        ttk.Label(r, text='{player} / {message}', foreground='#888888').pack(side='left')
        r = ttk.Frame(m2q)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='冷却秒').pack(side='left')
        ttk.Entry(r, textvariable=self.var_mc2qq_cooldown, width=6).pack(side='left', padx=(4, 12))
        ttk.Label(r, text='成功提示').pack(side='left')
        ttk.Entry(r, textvariable=self.var_mc2qq_ok, width=20).pack(side='left', padx=(4, 8))
        ttk.Label(r, text='失败提示').pack(side='left')
        ttk.Entry(r, textvariable=self.var_mc2qq_fail, width=20).pack(side='left', padx=(4, 0))

        # ============ 模块 2.5：QQ 群彩蛋（睡觉检测） ============
        fun = ttk.LabelFrame(parent, text='QQ 群彩蛋：有人发「睡觉」或睡觉表情包就喊起床', padding=6)
        fun.pack(fill='x', pady=(8, 0))
        r = ttk.Frame(fun)
        r.pack(fill='x', pady=2)
        ttk.Checkbutton(r, text='启用睡觉检测（检测到「睡觉」文字 / 睡觉表情包时自动回一张图）',
                        variable=self.var_sleep_enabled).pack(side='left')
        r = ttk.Frame(fun)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='触发词').pack(side='left')
        ttk.Entry(r, textvariable=self.var_sleep_keywords).pack(
            side='left', fill='x', expand=True, padx=(4, 8))
        ttk.Label(r, text='逗号分隔；文字或表情包 OCR 文字包含任一即触发',
                  foreground='#888888').pack(side='left')
        r = ttk.Frame(fun)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='回复图片').pack(side='left')
        ttk.Entry(r, textvariable=self.var_sleep_image).pack(
            side='left', fill='x', expand=True, padx=(4, 8))
        ttk.Label(r, text='相对路径相对程序目录', foreground='#888888').pack(side='left')
        r = ttk.Frame(fun)
        r.pack(fill='x', pady=2)
        ttk.Label(r, text='冷却秒').pack(side='left')
        ttk.Entry(r, textvariable=self.var_sleep_cooldown, width=6).pack(side='left', padx=(4, 12))
        ttk.Checkbutton(r, text='识别表情包图片里的文字（Windows OCR）',
                        variable=self.var_sleep_ocr).pack(side='left')

        # ============ 模块 3：账号安全 ============
        sec = ttk.LabelFrame(parent, text='账号安全（可选）', padding=6)
        sec.pack(fill='x', pady=(8, 0))
        self.var_qq_autoreconnect = tk.BooleanVar(value=True)
        self.var_qq_health = tk.StringVar()
        self.var_qq_autoconfig = tk.BooleanVar(value=True)
        r = ttk.Frame(sec)
        r.pack(fill='x', pady=2)
        ttk.Checkbutton(r, text='自动重连', variable=self.var_qq_autoreconnect).pack(side='left')
        ttk.Label(r, text='在线检测秒').pack(side='left', padx=(12, 4))
        ttk.Entry(r, textvariable=self.var_qq_health, width=6).pack(side='left')
        ttk.Checkbutton(r, text='自动为新扫码账号写配置（仅 NapCat）',
                        variable=self.var_qq_autoconfig).pack(side='left', padx=(12, 0))
        ttk.Label(sec, text='连接因疑似风控被关闭、或在线检测连续失败时，会告警并停止自动重连，避免反复登录加重风控；恢复后点「重连」。',
                  foreground='#888888', wraplength=780, justify='left').pack(anchor='w', padx=2, pady=(2, 0))

        # ============ 模块 4：图片/视频转本地链接 ============
        img = ttk.LabelFrame(parent, text='图片/视频转本地链接（Python HTTP 服务，仅暴露 /pic_http/）', padding=6)
        img.pack(fill='x', pady=(8, 0))
        self.var_qq_image_link = tk.BooleanVar(value=False)
        self.var_qq_img_host = tk.StringVar()
        self.var_qq_img_port = tk.StringVar()
        self.var_qq_img_base = tk.StringVar()
        self.var_qq_web_api = tk.BooleanVar(value=False)
        self.var_qq_web_token = tk.StringVar()
        self.var_qq_web_mode = tk.StringVar(value='local')
        self.var_qq_img_preserve = tk.BooleanVar(value=False)
        self.var_qq_media_max = tk.StringVar()
        self.var_qq_media_min_free = tk.StringVar()
        self.var_qq_media_clean = tk.BooleanVar(value=True)
        self.var_qq_media_keep = tk.StringVar()
        self.var_qq_media_total = tk.StringVar()
        r = ttk.Frame(img)
        r.pack(fill='x', pady=2)
        ttk.Checkbutton(r, text='图片/视频转链接', variable=self.var_qq_image_link).pack(side='left')
        ttk.Label(r, text='监听地址').pack(side='left', padx=(12, 4))
        ttk.Combobox(r, textvariable=self.var_qq_img_host, width=12,
                     values=('127.0.0.1', '0.0.0.0')).pack(side='left')
        ttk.Label(r, text='端口').pack(side='left', padx=(8, 4))
        ttk.Entry(r, textvariable=self.var_qq_img_port, width=7).pack(side='left')
        ttk.Label(r, text='公网地址').pack(side='left', padx=(12, 4))
        ttk.Entry(r, textvariable=self.var_qq_img_base).pack(
            side='left', fill='x', expand=True, padx=(4, 0))
        r2 = ttk.Frame(img)
        r2.pack(fill='x', pady=(4, 2))
        ttk.Checkbutton(r2, text='启用网站 API（QQ → 网站）',
                        variable=self.var_qq_web_api).pack(side='left')
        ttk.Label(r2, text='Token').pack(side='left', padx=(12, 4))
        ttk.Entry(r2, textvariable=self.var_qq_web_token, width=26,
                  show='*').pack(side='left')
        ttk.Label(r2, text='接口：/api/qq/messages · /api/qq/images · /api/qq/stream',
                  foreground='#888888').pack(side='left', padx=(10, 0))
        r3 = ttk.Frame(img)
        r3.pack(fill='x', pady=(2, 2))
        ttk.Checkbutton(r3, text='保留 QQ 图片/视频原始文件名（重复自动加 _2/_3）',
                        variable=self.var_qq_img_preserve).pack(side='left')
        r3b = ttk.Frame(img)
        r3b.pack(fill='x', pady=(2, 2))
        ttk.Label(r3b, text='单文件上限 MB').pack(side='left')
        ttk.Entry(r3b, textvariable=self.var_qq_media_max, width=6).pack(
            side='left', padx=(4, 10))
        ttk.Label(r3b, text='磁盘剩余低于 MB 暂停保存').pack(side='left')
        ttk.Entry(r3b, textvariable=self.var_qq_media_min_free, width=6).pack(
            side='left', padx=(4, 10))
        ttk.Checkbutton(r3b, text='自动清理', variable=self.var_qq_media_clean).pack(
            side='left')
        ttk.Label(r3b, text='保留天数').pack(side='left', padx=(10, 4))
        ttk.Entry(r3b, textvariable=self.var_qq_media_keep, width=5).pack(side='left')
        ttk.Label(r3b, text='总大小上限 MB').pack(side='left', padx=(10, 4))
        ttk.Entry(r3b, textvariable=self.var_qq_media_total, width=7).pack(side='left')
        ttk.Label(img, text='单文件上限默认 100 MB（超限跳过）；总大小上限 0=不限；'
                            '保留天数 0=不按天删除。清理每小时最多执行一次。',
                  foreground='#888888', wraplength=780, justify='left').pack(
                      anchor='w', padx=2, pady=(0, 2))
        r4 = ttk.Frame(img)
        r4.pack(fill='x', pady=(2, 2))
        ttk.Label(r4, text='网站出站方式').pack(side='left')
        ttk.Radiobutton(r4, text='此设备出站（A 直接给网站）',
                        variable=self.var_qq_web_mode, value='local',
                        command=self._on_qq_web_mode).pack(side='left', padx=(6, 0))
        ttk.Radiobutton(r4, text='内网其他设备出站（B 跑 other_qq_pic_sent）',
                        variable=self.var_qq_web_mode, value='relay',
                        command=self._on_qq_web_mode).pack(side='left', padx=(12, 0))
        ttk.Label(img, text='A 自己开：网站/CF 直接连本机 127.0.0.1:8767；'
                            'B 转发：B 上运行 other_qq_pic_sent/relay.py，'
                            'A 只需让 B 能访问 8767（监听地址 0.0.0.0）。',
                  foreground='#888888', wraplength=780, justify='left').pack(anchor='w', padx=2, pady=(2, 0))
        ttk.Label(img, text='监听地址：127.0.0.1=只给本机反代；0.0.0.0=允许 B 机器经内网访问（需防火墙限制）。'
                            '公网地址留空=自动探测公网 IP，例 https://pic.qingchengsep.top。'
                            '网站 API 建议配合 Nginx/Caddy 反代并设置 Token。',
                  foreground='#888888', wraplength=780, justify='left').pack(anchor='w', padx=2, pady=(2, 0))

    def _build_roster_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent,
                             text='玩家是谁 + AI 性格/别名研究（列：玩家名|玩家描述|别名1..3|描述1..|AI记录1..5）', padding=8)
        frm.pack(fill='x', pady=(8, 0))

        self.var_roster = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text='启用身份问答：问「xxx是谁」直接查表；玩家说「X就是Y/X是Y」会写入其「玩家描述」',
                        variable=self.var_roster,
                        command=self._on_roster_enabled).grid(
            row=0, column=0, columnspan=3, sticky='w', padx=4, pady=3)
        ttk.Button(frm, text='导入 xlsx / csv…', command=self._on_roster_import).grid(
            row=0, column=3, sticky='e', padx=4, pady=3)
        ttk.Button(frm, text='下载模板', command=self._on_roster_template).grid(
            row=0, column=4, sticky='e', padx=4, pady=3)

        self.roster_list = tk.Listbox(frm, height=4, width=90)
        self.roster_list.grid(row=1, column=0, columnspan=3, sticky='we', padx=4, pady=3)
        roster_scroll = ttk.Scrollbar(frm, orient='vertical', command=self.roster_list.yview)
        roster_scroll.grid(row=1, column=3, sticky='ns')
        self.roster_list.configure(yscrollcommand=roster_scroll.set)

        ttk.Button(frm, text='删除所选资料表', command=self._on_roster_delete).grid(
            row=2, column=0, sticky='w', padx=4, pady=(0, 2))
        self.roster_status = ttk.Label(frm, text='', foreground='#888888')
        self.roster_status.grid(row=2, column=1, columnspan=4, sticky='w', padx=4, pady=(0, 2))

        # --- AI 性格研究 / 别名分析 ---
        self.var_roster_research = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text='AI 性格研究：阅读聊天自动研究并写入 AI记录1..5（滚动最新5条）；说「研究X」可手动',
                        variable=self.var_roster_research,
                        command=self._on_roster_research).grid(
            row=3, column=0, columnspan=4, sticky='w', padx=4, pady=3)
        self.var_roster_alias = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text='AI 别名分析：读聊天识别别名，写入 别名1..3 空格（不覆盖手填）；说「X的别名」可手动',
                        variable=self.var_roster_alias,
                        command=self._on_roster_alias).grid(
            row=4, column=0, columnspan=4, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='间隔秒').grid(row=3, column=4, sticky='e', padx=(4, 2), pady=3)
        self.var_roster_research_interval = tk.StringVar(value='180')
        interval_entry = ttk.Entry(frm, textvariable=self.var_roster_research_interval,
                                   width=6, justify='center')
        interval_entry.grid(row=3, column=5, sticky='w', padx=(0, 4), pady=3)
        interval_entry.bind('<Return>', lambda e: self._on_roster_research())
        frm.columnconfigure(4, weight=1)
        frm.columnconfigure(5, weight=1)

        ttk.Label(frm,
                  text='列模型：第1列玩家名；第2列「玩家描述」（权威列，可留空）；第3~5列 别名1/别名2/别名3；'
                       '其后 描述1/描述2/… 随机回答列；最右 AI记录1..5。'
                       '回答「xxx是谁」：优先玩家描述→随机描述；若问的是某玩家的别名（如“碧空是谁”，碧空是 Be_kong 的别名）也按该玩家回答。'
                       '别名/描述/AI记录 均可直接在 xlsx/csv 里手改；AI 只填空别名格、不覆盖手填；身份「X就是Y」写回玩家描述列。'
                       '模板按钮用于另存一张空表自行管理。',
                  foreground='#888888', wraplength=720, justify='left').grid(
            row=5, column=0, columnspan=6, sticky='w', padx=4)
        frm.columnconfigure(0, weight=1)
        self._refresh_roster_list()

    # ------------------------------------------------------------------
    # Tab 2: 玩家配置页
    # ------------------------------------------------------------------
    def _build_player_tab(self) -> None:
        host = ttk.Frame(self.notebook, padding=(8, 8))
        self.notebook.add(host, text=' 玩家配置 ')
        sc = ScrollFrame(host)
        sc.pack(fill='both', expand=True)
        frm = sc.inner

        self._build_prompt_frame(frm)
        self._build_trigger_frame(frm)
        self._build_block_frame(frm)
        self._build_health_frame(frm)
        self._build_verify_frame(frm)
        self._build_random_frame(frm)
        self._build_command_block_frame(frm)

    def _on_idle_toggle(self):
        if not self._gather_config():
            return
        self._append_log('随机发言已' + ('启用' if self.var_idle_enabled.get() else '禁用')
                         + '。', 'info')

    def _on_cmdblock_toggle(self):
        if not self._gather_config():
            return
        self._append_log('屏蔽命令已' + ('启用' if self.var_cmdblock_enabled.get() else '禁用')
                         + '。', 'info')

    def _build_verify_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='进服人机验证自动通过（箱子界面找异类）', padding=8)
        frm.pack(fill='x', pady=(0, 8))

        self.var_verify_enabled = tk.BooleanVar(value=False)
        self.var_verify_title = tk.StringVar()
        self.var_verify_name = tk.StringVar()
        self.var_verify_delay = tk.StringVar()

        ttk.Checkbutton(frm, text='启用：打开验证界面时自动点击目标物品',
                        variable=self.var_verify_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)

        ttk.Label(frm, text='标题关键词').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_verify_title, width=30).grid(
            row=1, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Label(frm, text='例 HumanVerify', foreground='#888888').grid(
            row=1, column=3, sticky='w', padx=4)

        ttk.Label(frm, text='目标物品名').grid(row=2, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_verify_name, width=30).grid(
            row=2, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        ttk.Label(frm, text='含此名的物品会被点击；有“步骤N”则按序号顺序',
                  foreground='#888888').grid(row=2, column=3, sticky='w', padx=4)

        ttk.Label(frm, text='点击间隔(ms)').grid(row=3, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_verify_delay, width=8).grid(
            row=3, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='找不到命名目标时，回退为“找异类”判定（多数=背景，少数=目标）',
                  foreground='#888888').grid(row=4, column=0, columnspan=4, sticky='w', padx=4)
        frm.columnconfigure(1, weight=1)

    def _build_health_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='低血量报警', padding=8)
        frm.pack(fill='x', pady=(0, 8))

        self.var_health_enabled = tk.BooleanVar(value=False)
        self.var_health_threshold = tk.StringVar()
        self.var_health_cooldown = tk.StringVar()
        self.var_health_msg = tk.StringVar()

        ttk.Checkbutton(frm, text='启用：血量低于阈值时在公屏发言',
                        variable=self.var_health_enabled).grid(
            row=0, column=0, columnspan=4, sticky='w', padx=4, pady=3)

        ttk.Label(frm, text='预设血量').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_health_threshold, width=6).grid(
            row=1, column=1, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='（1-20，血量≤该值即触发）', foreground='#888888').grid(
            row=1, column=2, sticky='w', padx=4)
        ttk.Label(frm, text='冷却秒').grid(row=1, column=3, sticky='e', padx=4)
        ttk.Entry(frm, textvariable=self.var_health_cooldown, width=6).grid(
            row=1, column=4, sticky='w', padx=4)

        ttk.Label(frm, text='预设话').grid(row=2, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_health_msg, width=60).grid(
            row=2, column=1, columnspan=4, sticky='we', padx=4, pady=3)
        ttk.Label(frm, text='支持 & 颜色码；冷却内不会重复发言。',
                  foreground='#888888').grid(
            row=3, column=0, columnspan=5, sticky='w', padx=4)
        frm.columnconfigure(2, weight=1)

    def _build_prompt_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='提示词与上下文', padding=8)
        frm.pack(fill='x', pady=(0, 8))

        self.var_template = tk.StringVar(value='聊天搭子')
        ttk.Label(frm, text='模板').grid(row=0, column=0, sticky='w', padx=4, pady=3)
        self.template_combo = ttk.Combobox(frm, textvariable=self.var_template,
                     values=list(_build_templates().keys()),
                     state='readonly')
        self.template_combo.grid(row=0, column=1, sticky='w', padx=4, pady=3)
        ttk.Button(frm, text='应用模板', command=self._on_apply_template).grid(
            row=0, column=2, padx=4)

        self.var_new_tpl_name = tk.StringVar()
        ttk.Entry(frm, textvariable=self.var_new_tpl_name, width=14).grid(
            row=0, column=3, sticky='w', padx=(8, 2), pady=3)
        ttk.Button(frm, text='保存为模板', command=self._on_save_template).grid(
            row=0, column=4, padx=2)
        ttk.Button(frm, text='删除模板', command=self._on_delete_template).grid(
            row=0, column=5, padx=2)

        ttk.Label(frm, text='系统提示词').grid(row=1, column=0, sticky='nw', padx=4, pady=3)
        prompt_txt = tk.Text(frm, height=7, width=72, wrap='word')
        prompt_txt.grid(row=1, column=1, columnspan=2, sticky='we', padx=4, pady=3)
        self.system_prompt_widget = prompt_txt
        prompt_scroll = ttk.Scrollbar(frm, orient='vertical', command=prompt_txt.yview)
        prompt_scroll.grid(row=1, column=3, sticky='ns')
        prompt_txt.configure(yscrollcommand=prompt_scroll.set)
        frm.columnconfigure(1, weight=1)

        self.var_context = tk.BooleanVar(value=True)
        self.var_context_len = tk.StringVar()
        ttk.Checkbutton(frm, text='启用上下文', variable=self.var_context).grid(
            row=2, column=0, sticky='w', padx=4, pady=3)
        self._entry(frm, 2, '长度', self.var_context_len, col=1)
        self.var_max_msgs = tk.StringVar()
        self.var_max_chars = tk.StringVar()
        self._entry(frm, 2, '最多消息', self.var_max_msgs, col=2)
        self._entry(frm, 3, '单条字数', self.var_max_chars, col=1)

        self.var_server_ctx = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text='服务器消息加入上下文（供 AI 参考）',
                        variable=self.var_server_ctx).grid(
            row=3, column=2, columnspan=2, sticky='w', padx=4, pady=3)

    def _build_trigger_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='触发回复（命中任一个正则即回复；用聊天完整原文检测，非触发保持静默）', padding=8)
        frm.pack(fill='x', pady=(0, 8))

        self.var_trigger = tk.BooleanVar(value=True)
        self.var_trigger_regex = tk.StringVar()
        self.var_cooldown = tk.StringVar()
        self.var_auto = tk.BooleanVar(value=False)
        self.var_schedule = tk.BooleanVar(value=False)
        self.var_schedule_interval = tk.StringVar()

        ttk.Checkbutton(frm, text='启用触发回复', variable=self.var_trigger).grid(
            row=0, column=0, sticky='w', padx=4, pady=3)
        ttk.Label(frm, text='触发正则（, 分隔）').grid(row=0, column=1, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_trigger_regex, width=46).grid(
            row=0, column=2, columnspan=3, sticky='we', padx=4, pady=3)
        self._entry(frm, 1, '冷却秒', self.var_cooldown, col=1)

        ttk.Checkbutton(frm, text='自动回复（对每条消息回复）', variable=self.var_auto).grid(
            row=2, column=0, sticky='w', padx=4, pady=3)
        ttk.Checkbutton(frm, text='定时回复（需有匹配消息）', variable=self.var_schedule).grid(
            row=2, column=1, sticky='w', padx=4)
        self._entry(frm, 2, '间隔秒', self.var_schedule_interval, col=2)

        hint = ttk.Label(frm, text='例：填 [DiaoHelper],@Helper,!ai 时，玩家消息(含前缀/称号的完整原文)'
                                  '命中任意一个即回复。多个用英文逗号 , 隔开；留空=不回复。\n'
                                  '提示：单独一个 [名字] 会自动按字面量匹配(忽略大小写)，不会当成字符类；'
                                  '其它写法仍为完整正则。',
                         foreground='#888888', wraplength=680, justify='left')
        hint.grid(row=3, column=0, columnspan=6, sticky='w', padx=4, pady=(4, 0))

    def _build_block_frame(self, parent) -> None:
        frm = ttk.LabelFrame(parent, text='消息过滤 / 黑名单', padding=8)
        frm.pack(fill='x', pady=(0, 8))

        self.var_restrict = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text='启用消息过滤', variable=self.var_restrict).grid(
            row=0, column=0, columnspan=3, sticky='w', padx=4, pady=3)

        self.var_block_regex = tk.StringVar()
        ttk.Label(frm, text='拦截正则（用 ; 分隔）').grid(row=1, column=0, sticky='w', padx=4, pady=3)
        ttk.Entry(frm, textvariable=self.var_block_regex, width=50).grid(
            row=1, column=1, columnspan=3, sticky='we', padx=4, pady=3)

        ttk.Label(frm, text='黑名单玩家').grid(row=2, column=0, sticky='nw', padx=4, pady=3)
        self.blocked_list = tk.Listbox(frm, height=5)
        self.blocked_list.grid(row=2, column=1, columnspan=3, sticky='we', padx=4, pady=3)
        self.var_new_block = tk.StringVar()
        ttk.Entry(frm, textvariable=self.var_new_block, width=26).grid(
            row=3, column=1, sticky='w', padx=4, pady=3)
        ttk.Button(frm, text='添加', command=self._on_add_blocked).grid(row=3, column=2, padx=2)
        ttk.Button(frm, text='删除', command=self._on_remove_blocked).grid(
            row=3, column=3, sticky='w', padx=2)

        img = ttk.LabelFrame(parent, text='文生图（可选）', padding=8)
        img.pack(fill='x')
        self.var_image = tk.BooleanVar(value=False)
        self.var_image_model = tk.StringVar()
        ttk.Checkbutton(img, text='启用文生图', variable=self.var_image).pack(side='left', padx=4)
        ttk.Label(img, text='模型').pack(side='left', padx=(12, 2))
        ttk.Entry(img, textvariable=self.var_image_model, width=22).pack(side='left')

    # ------------------------------------------------------------------
    # Tab: 日志页
    # ------------------------------------------------------------------
    def _build_output_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(tab, text=' 日志 ')

        self.log_text = tk.Text(tab, height=22, wrap='word', state='disabled',
                                font=('Consolas', 9))
        self.log_text.pack(fill='both', expand=True)
        log_scroll = ttk.Scrollbar(tab, orient='vertical', command=self.log_text.yview)
        log_scroll.pack(side='right', fill='y')
        self.log_text.configure(yscrollcommand=log_scroll.set)

        self.log_text.tag_configure('info', foreground='#888888')
        self.log_text.tag_configure('warn', foreground='#ffb74d')
        self.log_text.tag_configure('error', foreground='#ff6b6b')
        self.log_text.tag_configure('ai', foreground='#8fb7ff')
        self.log_text.tag_configure('sent', foreground='#7ddb7d')
        self.log_text.tag_configure('quiz', foreground='#ffd54f')
        self.log_text.tag_configure('chat', foreground='#e9ecf1')
        self.log_text.tag_configure('private', foreground='#ff9ad8')
        self.log_text.tag_configure('msa', foreground='#b9f6ca')
        self.log_text.tag_configure('qq', foreground='#c792ea')
        self.log_text.tag_configure('song', foreground='#4dd0e1')
        self.log_text.tag_configure('server', foreground='#90caf9')

        bottom = ttk.Frame(tab)
        bottom.pack(fill='x', pady=(6, 0))
        self.chat_var = tk.StringVar()
        self.chat_entry = ttk.Entry(bottom, textvariable=self.chat_var)
        self.chat_entry.pack(side='left', fill='x', expand=True, padx=(0, 6))
        self.chat_entry.bind('<Return>', lambda e: self._on_send_chat())
        ttk.Button(bottom, text='发送', command=self._on_send_chat).pack(side='right')

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _entry(self, parent, row, label, var, col=0, hint=None, show=None):
        ttk.Label(parent, text=label).grid(row=row, column=col, sticky='w', padx=4, pady=3)
        e = ttk.Entry(parent, textvariable=var, show=show or '', width=30)
        e.grid(row=row, column=col + 1, sticky='we', padx=4, pady=3)
        if hint:
            ttk.Label(parent, text=hint, foreground='#888888').grid(
                row=row, column=col + 2, sticky='w', padx=4)
        return e

    # ---------------- 数据存储（本地 / MySQL） ----------------
    def _storage_vars_to_config(self):
        from .config import StorageConfig
        st = StorageConfig()
        st.mode = (self.var_storage_mode.get() or 'local').strip().lower()
        st.mysqlHost = self.var_storage_host.get().strip()
        st.mysqlPort = self._parse_int(self.var_storage_port.get(), 3306)
        st.mysqlUser = self.var_storage_user.get().strip()
        st.mysqlPassword = self.var_storage_password.get()
        st.mysqlDatabase = self.var_storage_database.get().strip()
        st.mysqlCharset = self.var_storage_charset.get().strip()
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

    def _append_log(self, text: str, tag: str = 'info', record=None) -> None:
        stamp = time.strftime('[%H:%M:%S] ')
        self.log_text.configure(state='normal')
        self.log_text.insert('end', stamp + text + '\n', tag)
        self.log_text.see('end')
        self.log_text.configure(state='disabled')
        # Backend events are already saved by the controller; GUI-originated
        # lines (including ones printed while handling a backend event, e.g.
        # relogin prompts) are saved explicitly with their level.
        if record is None:
            record = not getattr(self, '_from_backend', False)
        if record:
            try:
                self.controller.record_log(text, tag)
            except Exception:  # noqa: BLE001
                pass

    def _set_connected_state(self, connected: bool):
        if connected:
            self.connect_btn.config(state='disabled')
            self.disconnect_btn.config(state='normal')
        else:
            self.connect_btn.config(state='normal')
            self.disconnect_btn.config(state='disabled')

    def _on_auth_type_changed(self):
        at = self.var_auth_type.get()
        if at == 'littleskin':
            self.ls_frame.grid()
            self.ms_frame.grid_remove()
            self.username_hint.config(text='离线兜底名称（LittleSkin 实际以所选角色为准）')
        elif at == 'microsoft':
            self.ls_frame.grid_remove()
            self.ms_frame.grid()
            self.username_hint.config(text='微软账户的缓存标识（可随意，建议用角色名）')
        else:
            self.ls_frame.grid_remove()
            self.ms_frame.grid_remove()
            self.username_hint.config(text='离线模式下的进服名称')

    def _load_config_into_widgets(self) -> None:
        cfg = self.controller.config
        ai = self.controller.ai_config

        self.var_host.set(cfg.server.host)
        self.var_port.set(str(cfg.server.port))
        self.var_version.set(cfg.server.version)
        self.var_brand.set(cfg.server.brand)
        self.var_view.set(cfg.server.viewDistance)
        self.var_auth_type.set(cfg.auth.type if cfg.auth.type in ('littleskin', 'microsoft') else 'offline')
        self.var_username.set(cfg.auth.username)
        self.var_site.set(cfg.auth.site_base())
        self.var_client_id.set(str(cfg.auth.clientId))
        self.var_client_secret.set(cfg.auth.clientSecret or '')
        self.var_redirect_port.set(str(cfg.auth.redirectPort))
        self.var_profiles_folder.set(cfg.auth.profilesFolder or '')
        self.ai_enabled.set(ai.enabled)

        self.var_provider.set(ai.provider or 'openai')
        self.var_base_url.set(ai.baseUrl or '')
        self.var_api_key.set(ai.apiKey or '')
        self.var_model.set(ai.model)
        self.var_temperature.set(str(ai.temperature))
        self.var_max_tokens.set(str(ai.maxTokens))
        self.var_timeout.set(str(ai.timeoutSeconds))
        self.var_retry.set(str(ai.retryCount))

        self.system_prompt_widget.delete('1.0', 'end')
        self.system_prompt_widget.insert('1.0', ai.systemPrompt)
        self.var_template.set(ai.templateName if ai.templateName in _build_templates() else '')
        self.var_context.set(ai.contextEnabled)
        self.var_context_len.set(str(ai.contextLength))
        self.var_server_ctx.set(bool(getattr(ai, 'serverMessagesInContext', True)))
        self.var_max_msgs.set(str(ai.maxReplyMessages))
        self.var_max_chars.set(str(ai.maxCharsPerMessage))

        self.var_trigger.set(ai.triggerEnabled)
        self.var_trigger_regex.set(ai.triggerRegex)
        self.var_cooldown.set(str(ai.triggerCooldownSeconds))
        self.var_auto.set(ai.autoReplyEnabled)
        self.var_schedule.set(ai.scheduleEnabled)
        self.var_schedule_interval.set(str(ai.scheduleIntervalSeconds))

        self.var_restrict.set(ai.restrictionEnabled)
        self.var_block_regex.set(';'.join(ai.blockedRegexPatterns))
        self._refresh_blocked_list()

        self.var_image.set(ai.imageGenerationEnabled)
        self.var_idle_enabled.set(bool(ai.idleChatEnabled))
        self.var_idle_cmin.set(str(ai.idleChatCountMin))
        self.var_idle_cmax.set(str(ai.idleChatCountMax))
        for _rec in list(getattr(self, '_random_rows', [])):
            _rec['row'].destroy()
        self._random_rows = []
        for _it in (ai.idleChatItems or []):
            self._add_random_row(_it.get('text', ''), _it.get('min', 60), _it.get('max', 300))
        if hasattr(self, '_refresh_idle_toggle'):
            self._refresh_idle_toggle()
        self.var_image_model.set(ai.imageModel)
        self.var_search_enabled.set(bool(ai.searchEnabled))
        self.var_search_provider.set(ai.searchProvider or 'duckduckgo')
        self.var_search_url.set(ai.searchApiUrl or '')
        self.var_search_key.set(ai.searchApiKey or '')
        self.var_search_n.set(str(ai.searchMaxResults))
        self.var_search_regex.set(ai.searchTriggerRegex or '')

        self.var_cmdblock_enabled.set(bool(cfg.commandBlock.enabled))
        for _rec in list(getattr(self, '_cmd_rows', [])):
            _rec['row'].destroy()
        self._cmd_rows = []
        for _c in (cfg.commandBlock.commands or []):
            self._add_command_row(_c)
        self.var_cmdblock_msg.set(cfg.commandBlock.message or '')
        if hasattr(self, '_refresh_cmd_toggle'):
            self._refresh_cmd_toggle()

        self.var_quiz.set(cfg.quiz.enabled)
        self.var_autoeat.set(cfg.autoeat.enabled)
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
        self.var_roster.set(cfg.roster.enabled)
        self.var_roster_research.set(cfg.roster.personalityEnabled)
        self.var_roster_alias.set(cfg.roster.aliasEnabled)
        self.var_roster_research_interval.set(str(cfg.roster.researchIntervalSeconds))

        self.var_qq_enabled.set(cfg.qq.enabled)
        self.var_qq_to_mc.set(bool(cfg.qq.qqToMcEnabled))
        self.var_qq_require_tool.set(bool(getattr(cfg.qq, 'forwardRequireToolTrigger', False)))
        self.var_qq_groups.set(', '.join(cfg.qq.groups or []))
        self.var_qq_format.set(cfg.qq.format or '')
        self.var_qq_tool_trigger.set(getattr(cfg.qq, 'toolTrigger', '[AI工具]') or '[AI工具]')
        self.var_qq_image_link.set(bool(cfg.qq.imageAsLink))
        self.var_qq_img_host.set(cfg.qq.imageHttpHost or '0.0.0.0')
        self.var_qq_img_port.set(str(cfg.qq.imageHttpPort))
        self.var_qq_img_base.set(cfg.qq.imagePublicBase or '')
        self.var_qq_web_api.set(bool(cfg.qq.webApiEnabled))
        self.var_qq_web_token.set(cfg.qq.webApiToken or '')
        self.var_qq_web_mode.set(cfg.qq.webMode or 'local')
        self.var_qq_img_preserve.set(bool(cfg.qq.imagePreserveName))
        self.var_qq_media_max.set(str(getattr(cfg.qq, 'mediaMaxMB', 100)))
        self.var_qq_media_min_free.set(str(getattr(cfg.qq, 'mediaMinFreeMB', 200)))
        self.var_qq_media_clean.set(bool(getattr(cfg.qq, 'mediaAutoClean', True)))
        self.var_qq_media_keep.set(str(getattr(cfg.qq, 'mediaKeepDays', 7)))
        self.var_qq_media_total.set(str(getattr(cfg.qq, 'mediaMaxTotalMB', 2048)))
        self.var_qq_autoreconnect.set(bool(cfg.qq.autoReconnect))
        self.var_qq_health.set(str(cfg.qq.healthCheckSeconds))
        self.var_qq_autoconfig.set(bool(cfg.qq.napcat.autoConfigNewAccounts))
        # Endpoint fields follow the selected framework (SnowLuma / NapCat each
        # keep their own path / url / token).
        self._qq_editing_framework = ('napcat' if cfg.qq.framework == 'napcat' else 'snowluma')
        self.var_qq_framework.set('NapCat' if cfg.qq.framework == 'napcat' else 'SnowLuma')
        self._load_qq_endpoint_widgets(self._qq_editing_framework, auto_token=True)

        self.var_mc2qq_enabled.set(cfg.qq.mcToQqEnabled)
        self.var_mc2qq_trigger.set(cfg.qq.mcTrigger or '[sentQ]')
        self.var_mc2qq_group.set(cfg.qq.mcTargetGroup or '')
        self.var_mc2qq_format.set(cfg.qq.mcFormat or '[MC] {player}：{message}')
        self.var_mc2qq_cooldown.set(str(cfg.qq.mcCooldownSeconds))
        self.var_mc2qq_ok.set(cfg.qq.mcSuccessMsg or '&a@{player}转述成功')
        self.var_mc2qq_fail.set(cfg.qq.mcFailureMsg or '&c@{player}转述失败')
        self.var_sleep_enabled.set(bool(getattr(cfg.qq, 'sleepMemeEnabled', True)))
        self.var_sleep_keywords.set(getattr(cfg.qq, 'sleepMemeKeywords', '')
                                    or '睡觉,睡了,晚安,好困,困了,哈欠')
        self.var_sleep_image.set(getattr(cfg.qq, 'sleepMemeReplyImage', '')
                                 or 'assets/3f9019f0fe8a67df5340c86b70780046.jpg')
        self.var_sleep_cooldown.set(str(getattr(cfg.qq, 'sleepMemeCooldownSeconds', 30)))
        self.var_sleep_ocr.set(bool(getattr(cfg.qq, 'sleepMemeOcr', True)))

        self.var_reconnect_enabled.set(cfg.reconnect.enabled)
        _secs = int(cfg.reconnect.delaySeconds or 0)
        if _secs >= 86400 and _secs % 86400 == 0:
            self.var_reconnect_delay.set(str(_secs // 86400)); self.var_reconnect_unit.set('天')
        elif _secs >= 3600 and _secs % 3600 == 0:
            self.var_reconnect_delay.set(str(_secs // 3600)); self.var_reconnect_unit.set('小时')
        elif _secs >= 60 and _secs % 60 == 0:
            self.var_reconnect_delay.set(str(_secs // 60)); self.var_reconnect_unit.set('分钟')
        else:
            self.var_reconnect_delay.set(str(_secs)); self.var_reconnect_unit.set('秒')
        self.var_reconnect_max.set(str(cfg.reconnect.maxAttempts))
        self.var_kick_lobby.set(cfg.reconnect.kickLobbyEnabled)
        self.var_kick_lobby_delay.set(str(cfg.reconnect.kickLobbyDelaySeconds))
        self.reconnect_triggers_text.delete('1.0', 'end')
        if cfg.reconnect.customTriggers:
            self.reconnect_triggers_text.insert('1.0', '\n'.join(cfg.reconnect.customTriggers))

        self.var_proactive_enabled.set(bool(cfg.reconnect.proactiveEnabled))
        _ps = int(cfg.reconnect.proactiveIntervalSeconds or 0)
        if _ps >= 86400 and _ps % 86400 == 0:
            self.var_proactive_value.set(str(_ps // 86400)); self.var_proactive_unit.set('天')
        elif _ps >= 3600 and _ps % 3600 == 0:
            self.var_proactive_value.set(str(_ps // 3600)); self.var_proactive_unit.set('小时')
        elif _ps >= 60 and _ps % 60 == 0:
            self.var_proactive_value.set(str(_ps // 60)); self.var_proactive_unit.set('分钟')
        else:
            self.var_proactive_value.set(str(_ps)); self.var_proactive_unit.set('秒')

        self.var_autolobby_enabled.set(bool(cfg.reconnect.autoLobbyEnabled))
        _al = int(cfg.reconnect.autoLobbyIntervalSeconds or 0)
        if _al >= 3600 and _al % 3600 == 0:
            self.var_autolobby_value.set(str(_al // 3600)); self.var_autolobby_unit.set('小时')
        elif _al >= 60 and _al % 60 == 0:
            self.var_autolobby_value.set(str(_al // 60)); self.var_autolobby_unit.set('分钟')
        else:
            self.var_autolobby_value.set(str(_al)); self.var_autolobby_unit.set('秒')
        self.var_onlinecheck_enabled.set(bool(cfg.reconnect.onlineCheckEnabled))
        _oc = int(cfg.reconnect.onlineCheckIntervalSeconds or 0)
        if _oc >= 3600 and _oc % 3600 == 0:
            self.var_onlinecheck_value.set(str(_oc // 3600)); self.var_onlinecheck_unit.set('小时')
        elif _oc >= 60 and _oc % 60 == 0:
            self.var_onlinecheck_value.set(str(_oc // 60)); self.var_onlinecheck_unit.set('分钟')
        else:
            self.var_onlinecheck_value.set(str(_oc)); self.var_onlinecheck_unit.set('秒')
        self.var_onlinecheck_retry.set(str(cfg.reconnect.onlineReconnectIntervalSeconds))

        qa_cfg = cfg.qa
        self.var_qa_enabled.set(bool(qa_cfg.enabled))
        self.var_qa_interval.set(str(qa_cfg.intervalSeconds))
        self.var_qa_timeout.set(str(qa_cfg.timeoutSeconds))
        self.var_qa_askperday.set(str(qa_cfg.askPerDay))
        self.var_qa_threshold.set(str(qa_cfg.fuzzyThreshold))
        self.var_qa_wrong.set(qa_cfg.wrongMessage)
        self.var_qa_wrong_once.set(bool(getattr(qa_cfg, 'wrongPublicOnce', True)))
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
        self.var_qa_correct.set(qa_cfg.correctMessage)
        self.var_qa_timeoutmsg.set(qa_cfg.timeoutMessage)
        self.qa_rewards_box.delete('1.0', 'end')
        self.qa_rewards_box.insert('end', '\n'.join(qa_cfg.rewards or []))
        self._refresh_qa()

        self.var_bg_image.set(cfg.appearance.backgroundImage or '')
        self.var_bg_darkness.set(cfg.appearance.backgroundDarkness)
        self.var_text_theme.set(_THEME_VALUE_TO_LABEL.get(cfg.appearance.textTheme, _THEME_AUTO))
        try:
            self.bg_darkness_label.config(text=f'{cfg.appearance.backgroundDarkness}%')
        except Exception:  # noqa: BLE001
            pass

        self.var_book_file.set(cfg.docBook.lastFile or '')
        self.var_book_pagelines.set(str(cfg.docBook.pageLines))
        self.var_book_perbook.set(str(cfg.docBook.pagesPerBook))
        self.var_book_start.set(cfg.docBook.startText or '')
        self.var_book_endtext.set(cfg.docBook.endText or '')
        self.var_book_enddrop.set(bool(cfg.docBook.endDrop))
        self.var_book_autoget.set(bool(cfg.docBook.autoGetBook))
        self.var_book_sign.set(bool(cfg.docBook.signBook))
        self.var_book_title.set(cfg.docBook.titleTemplate or '')

        self.var_song_trigger.set(cfg.song.trigger or '[点歌]')
        self.var_song_stop_word.set(cfg.song.stopWord or '停止')
        self.var_song_reply_enabled.set(bool(cfg.song.replyEnabled))
        self.var_song_post_play_link.set(bool(cfg.song.postPlayLink))
        self.var_song_mod_url.set(cfg.song.modUrl or '')
        self.var_song_reply_text.set(cfg.song.replyText or '')
        self.var_song_reply_cooldown.set(str(cfg.song.replyCooldownSeconds))
        self.var_song_netease_cookie.set(cfg.song.neteaseCookie or '')
        self.var_song_play_text.set(cfg.song.playText or '{player} 点了一首 {music}')
        self.var_song_instant_play.set(bool(getattr(cfg.song, 'instantPlay', True)))
        self.var_song_private_play.set(bool(getattr(cfg.song, 'privatePlay', True)))
        misc = getattr(cfg, 'misc', None)
        if misc is not None:
            self.var_misc_video_enabled.set(bool(misc.videoEnabled))
            src = getattr(misc, 'videoSource', 'anime')
            label = dict(zip(self._VIDEO_SOURCE_KEYS, self._VIDEO_SOURCE_LABELS)).get(
                src, self._VIDEO_SOURCE_LABELS[0])
            self.var_misc_video_source.set(label)
            self.var_misc_video_count.set(str(misc.videoCount))
            self.var_misc_video_cooldown.set(str(misc.videoCooldownSeconds))
            self.var_misc_video_title.set(misc.videoTitle)
            self.var_misc_video_item.set(misc.videoItemText)
            self.var_misc_video_cool.set(misc.videoCoolText)
            self.var_misc_video_fail.set(misc.videoFailText)
            self.var_misc_luck_enabled.set(bool(misc.luckEnabled))
            self.var_misc_luck_max.set(str(misc.luckMax))
            self.var_misc_luck_text.set(misc.luckText)
            self.var_misc_checkin_enabled.set(bool(misc.checkinEnabled))
            self.var_fortune_enabled.set(bool(getattr(misc, 'fortuneEnabled', True)))
            self.var_fortune_title.set(getattr(misc, 'fortuneTitle', '【今日运势】{player}：{level}'))
            self.var_fortune_yi.set(getattr(misc, 'fortuneYiPrefix', '宜-'))
            self.var_fortune_ji.set(getattr(misc, 'fortuneJiPrefix', '忌-'))
            self.var_misc_checkin_money_min.set(str(misc.checkinMoneyMin))
            self.var_misc_checkin_money_max.set(str(misc.checkinMoneyMax))
            self.var_misc_checkin_streak_bonus.set(str(misc.checkinStreakBonus))
            self.var_misc_checkin_item.set(misc.checkinItem or '')
            self.var_misc_checkin_item_count.set(str(misc.checkinItemCount))
            self.var_misc_checkin_money_cmd.set(misc.checkinMoneyCmd)
            self.var_misc_checkin_item_cmd.set(misc.checkinItemCmd)
            self.var_misc_checkin_text.set(misc.checkinText)
            self.var_misc_checkin_repeat.set(misc.checkinRepeatText)
            self.var_misc_checkin_off.set(misc.checkinOffText)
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
            st = getattr(cfg, 'storage', None)
            if st is not None:
                self.var_storage_mode.set('mysql' if str(getattr(st, 'mode', 'local')) == 'mysql'
                                          else 'local')
                self.var_storage_host.set(getattr(st, 'mysqlHost', '127.0.0.1'))
                self.var_storage_port.set(str(getattr(st, 'mysqlPort', 3306)))
                self.var_storage_user.set(getattr(st, 'mysqlUser', 'root'))
                self.var_storage_password.set(getattr(st, 'mysqlPassword', ''))
                self.var_storage_database.set(getattr(st, 'mysqlDatabase', 'aafm'))
                self.var_storage_charset.set(getattr(st, 'mysqlCharset', 'utf8mb4'))
                self._on_storage_mode()
            self.var_misc_bili_cookie.set(misc.biliCookie or '')
            self._bili_fav_cur = {'media_id': int(misc.biliFavMediaId or 0),
                                  'name': str(misc.biliFavName or '')}
            self.var_misc_bili_fav.set(str(misc.biliFavName or ''))
            self.var_misc_bili_status.set(
                '已配置：%s' % misc.biliFavName if misc.biliFavName else '（还没读取）')
            self.var_misc_mass_gap.set(f'{float(misc.massGapSeconds):g}')
            self.var_misc_mass_skipself.set(bool(misc.massSkipSelf))
            self.var_misc_mcprint_enabled.set(bool(getattr(misc, 'mcChatPrintEnabled', False)))
            self.var_misc_mcprint_printer.set(getattr(misc, 'mcChatPrinterName', '') or '')
            self.var_misc_mcprint_width.set('80' if int(getattr(misc, 'mcChatPaperWidth', 58) or 58) == 80 else '58')
            self.var_misc_mcprint_ignore_cmd.set(bool(getattr(misc, 'mcChatPrintIgnoreCommands', True)))
            self.var_misc_mcprint_dryrun.set(bool(getattr(misc, 'mcChatPrintDryRun', False)))
            self.var_misc_mcprint_max.set(str(getattr(misc, 'mcChatPrintMaxPerMinute', 20)))
        if hasattr(self, '_netease_status'):
            self._netease_status.set('已登录（会员 Cookie 已保存）'
                                     if (cfg.song.neteaseCookie or '').strip()
                                     else '未登录（VIP 歌只能放 45 秒试听）')

        self._on_auth_type_changed()
        self._refresh_auth_label()
        self._sync_feature_vars()

    def _refresh_blocked_list(self) -> None:
        self.blocked_list.delete(0, 'end')
        for b in self.controller.ai_config.blockedPlayers:
            mark = '●' if b.get('enabled', True) else '○'
            self.blocked_list.insert('end', f"{mark} {b.get('name', '')}")

    def _refresh_auth_label(self) -> None:
        profile = load_auth_profile()
        if profile:
            site = profile.get('site') or self.var_site.get().strip() or 'LittleSkin'
            self.auth_profile_label.config(
                text=f"已登录: {profile.get('username')}  (UUID {str(profile.get('uuid', ''))[:8]}..., {site})",
                foreground='#7ddb7d')
        else:
            self.auth_profile_label.config(
                text='未找到 auth_profile.json，请点「LittleSkin 登录」或使用离线/正版登录。',
                foreground='#999999')

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _on_provider_changed(self):
        provider = self.var_provider.get()
        if provider in DEFAULT_BASE_URLS and not self.var_base_url.get().strip():
            self.var_base_url.set(DEFAULT_BASE_URLS[provider])

    def _on_apply_template(self):
        name = self.var_template.get()
        prompt = _build_templates().get(name)
        if prompt:
            self.system_prompt_widget.delete('1.0', 'end')
            self.system_prompt_widget.insert('1.0', prompt)

    def _on_save_template(self):
        name = self.var_new_tpl_name.get().strip()
        if not name:
            messagebox.showwarning('aafm', '请输入模板名称。')
            return
        prompt = self.system_prompt_widget.get('1.0', 'end').strip()
        if not prompt:
            messagebox.showwarning('aafm', '提示词内容为空。')
            return
        if not PromptTemplateManager.save(name, prompt):
            self._report_save_failure()
            return
        self.var_new_tpl_name.set('')
        self._refresh_template_combobox()
        self._append_log(f'已保存模板: {name}', 'info')

    def _on_delete_template(self):
        name = self.var_template.get()
        if name in TEMPLATE_BUILTINS:
            messagebox.showwarning('aafm', '内置模板不可删除。')
            return
        if not PromptTemplateManager.delete(name):
            self._report_save_failure()
            return
        self._refresh_template_combobox()
        self._append_log(f'已删除模板: {name}', 'info')

    def _refresh_template_combobox(self):
        tpls = list(_build_templates().keys())
        self.template_combo['values'] = tpls
        if self.var_template.get() not in tpls:
            self.var_template.set(tpls[0] if tpls else '')

    def _report_save_failure(self) -> None:
        message = ('部分设置未能保存；失败文件的原内容已保留，编辑内容仍在当前窗口中。'
                   '请检查文件占用、目录权限或磁盘空间后重试。'
                   '其他文件可能已保存，本次不会重新载入旧设置。')
        self._append_log(message, 'error')
        messagebox.showerror('aafm AI 玩家', message)

    def _save_configs(self, *configs) -> bool:
        results = [cfg.save() for cfg in configs]
        if not all(results):
            self._report_save_failure()
            return False
        return True

    def _gather_config(self) -> bool:
        cfg = self.controller.config
        ai = self.controller.ai_config

        cfg.server.host = self.var_host.get().strip() or 'localhost'
        try:
            cfg.server.port = int(self.var_port.get().strip())
        except ValueError:
            cfg.server.port = 25565
        cfg.server.version = self.var_version.get().strip()
        cfg.server.brand = self.var_brand.get().strip() or 'aafm-python'
        cfg.server.viewDistance = self.var_view.get().strip() or 'tiny'

        cfg.auth.type = self.var_auth_type.get()
        cfg.auth.username = self.var_username.get().strip() or 'AI_Bot'
        cfg.auth.site = self.var_site.get().strip().rstrip('/')
        cfg.auth.clientId = self.var_client_id.get().strip() or '1153'
        cfg.auth.clientSecret = self.var_client_secret.get().strip()
        try:
            cfg.auth.redirectPort = int(self.var_redirect_port.get().strip())
        except ValueError:
            cfg.auth.redirectPort = DEFAULT_LITTLESKIN_REDIRECT_PORT
        cfg.auth.profilesFolder = self.var_profiles_folder.get().strip()

        ai.provider = self.var_provider.get().strip() or 'openai'
        ai.baseUrl = self.var_base_url.get().strip()
        ai.apiKey = self.var_api_key.get()
        ai.model = self.var_model.get().strip() or 'gpt-4o-mini'
        ai.temperature = self._parse_float(self.var_temperature.get(), 0.7)
        ai.maxTokens = self._parse_int(self.var_max_tokens.get(), 1024)
        ai.timeoutSeconds = self._parse_int(self.var_timeout.get(), 30)
        ai.retryCount = self._parse_int(self.var_retry.get(), 1)

        ai.systemPrompt = self.system_prompt_widget.get('1.0', 'end').strip()
        ai.templateName = self.var_template.get()
        ai.contextEnabled = self.var_context.get()
        ai.contextLength = self._parse_int(self.var_context_len.get(), 20)
        ai.serverMessagesInContext = self.var_server_ctx.get()
        ai.maxReplyMessages = self._parse_int(self.var_max_msgs.get(), 3)
        ai.maxCharsPerMessage = self._parse_int(self.var_max_chars.get(), 100)

        ai.triggerEnabled = self.var_trigger.get()
        ai.triggerRegex = self.var_trigger_regex.get().strip()
        ai.triggerCooldownSeconds = self._parse_int(self.var_cooldown.get(), 10)
        ai.autoReplyEnabled = self.var_auto.get()
        ai.scheduleEnabled = self.var_schedule.get()
        ai.scheduleIntervalSeconds = self._parse_int(self.var_schedule_interval.get(), 30)
        if ai.autoReplyEnabled:
            ai.triggerEnabled = False
            ai.scheduleEnabled = False

        ai.restrictionEnabled = self.var_restrict.get()
        raw_regex = self.var_block_regex.get().strip()
        ai.blockedRegexPatterns = [x.strip() for x in raw_regex.split(';') if x.strip()]

        ai.imageGenerationEnabled = self.var_image.get()
        ai.imageModel = self.var_image_model.get().strip() or 'gpt-image-1'

        ai.searchEnabled = self.var_search_enabled.get()
        ai.searchProvider = self.var_search_provider.get().strip() or 'duckduckgo'
        ai.searchApiUrl = self.var_search_url.get().strip()
        ai.searchApiKey = self.var_search_key.get()
        ai.searchMaxResults = self._parse_int(self.var_search_n.get(), 5)
        ai.searchTriggerRegex = self.var_search_regex.get().strip()

        ai.idleChatEnabled = self.var_idle_enabled.get()
        _items = []
        for _rec in self._random_rows:
            _t = _rec['text'].get().strip()
            if not _t:
                continue
            _lo = self._parse_int(_rec['min'].get(), 60)
            _hi = self._parse_int(_rec['max'].get(), max(_lo, 60))
            _items.append({'text': _t, 'min': _lo, 'max': _hi})
        ai.idleChatItems = _items
        ai.idleChatCountMin = self._parse_int(self.var_idle_cmin.get(), 1)
        ai.idleChatCountMax = self._parse_int(self.var_idle_cmax.get(), 1)
        ai.validate()

        cfg.commandBlock.enabled = self.var_cmdblock_enabled.get()
        cfg.commandBlock.commands = [r['cmd'].get().strip() for r in self._cmd_rows
                                     if r['cmd'].get().strip()]
        cfg.commandBlock.message = self.var_cmdblock_msg.get().strip() or '&c已拦截危险命令：/{cmd}'
        cfg.commandBlock.validate()

        cfg.quiz.enabled = self.var_quiz.get()
        cfg.autoeat.enabled = self.var_autoeat.get()

        cfg.healthAlert.enabled = self.var_health_enabled.get()
        cfg.healthAlert.threshold = self._parse_int(self.var_health_threshold.get(), 6)
        cfg.healthAlert.cooldownSeconds = self._parse_int(self.var_health_cooldown.get(), 30)
        cfg.healthAlert.message = (self.var_health_msg.get().strip()
                                   or '&c我血量过低了，快救救我！')
        cfg.healthAlert.validate()

        cfg.verify.enabled = self.var_verify_enabled.get()
        cfg.verify.titleKeyword = self.var_verify_title.get().strip()
        cfg.verify.nameKeyword = self.var_verify_name.get().strip()
        cfg.verify.clickDelayMs = self._parse_int(self.var_verify_delay.get(), 250)
        cfg.verify.validate()

        cfg.logForward.enabled = self.var_logfwd_enabled.get()
        cfg.logForward.format = (self.var_logfwd_format.get().strip()
                                 or '&7Log -> &c{log}')
        _levels = []
        if self.var_logfwd_error.get():
            _levels.append('error')
        if self.var_logfwd_warn.get():
            _levels.append('warn')
        cfg.logForward.levels = _levels or ['error']
        cfg.logForward.validate()

        cfg.roster.enabled = self.var_roster.get()
        cfg.roster.personalityEnabled = self.var_roster_research.get()
        cfg.roster.aliasEnabled = self.var_roster_alias.get()
        try:
            cfg.roster.researchIntervalSeconds = max(
                30, int(self.var_roster_research_interval.get().strip()))
        except (TypeError, ValueError):
            cfg.roster.researchIntervalSeconds = 180

        qq = cfg.qq
        qq.enabled = self.var_qq_enabled.get()
        qq.qqToMcEnabled = self.var_qq_to_mc.get()
        qq.forwardRequireToolTrigger = bool(self.var_qq_require_tool.get())
        qq.framework = ('napcat' if str(self.var_qq_framework.get()).strip().lower().startswith('nap')
                        else 'snowluma')
        # Save the endpoint fields into the framework currently shown in the UI.
        self._store_qq_endpoint_widgets(getattr(self, '_qq_editing_framework', qq.framework))
        qq.napcat.autoConfigNewAccounts = self.var_qq_autoconfig.get()
        qq.groups = [x for x in re.split(r'[,，;\s]+', self.var_qq_groups.get()) if x]
        qq.format = self.var_qq_format.get().strip() or '&7&o[{group}][{name}]：{message}'
        qq.toolTrigger = self.var_qq_tool_trigger.get().strip() or '[AI工具]'
        qq.imageAsLink = self.var_qq_image_link.get()
        qq.imageHttpHost = (self.var_qq_img_host.get() or '0.0.0.0').strip()
        qq.imageHttpPort = self._parse_int(self.var_qq_img_port.get(), 8767)
        qq.imagePublicBase = self.var_qq_img_base.get().strip()
        qq.webApiEnabled = bool(self.var_qq_web_api.get())
        qq.webApiToken = self.var_qq_web_token.get().strip()
        qq.webMode = (self.var_qq_web_mode.get() or 'local').strip()
        qq.imagePreserveName = bool(self.var_qq_img_preserve.get())
        qq.mediaMaxMB = self._parse_int(self.var_qq_media_max.get(), 100)
        qq.mediaMinFreeMB = self._parse_int(self.var_qq_media_min_free.get(), 200)
        qq.mediaAutoClean = bool(self.var_qq_media_clean.get())
        qq.mediaKeepDays = self._parse_int(self.var_qq_media_keep.get(), 7)
        qq.mediaMaxTotalMB = self._parse_int(self.var_qq_media_total.get(), 2048)
        qq.autoReconnect = self.var_qq_autoreconnect.get()
        qq.healthCheckSeconds = self._parse_int(self.var_qq_health.get(), 30)
        qq.mcToQqEnabled = self.var_mc2qq_enabled.get()
        qq.mcTrigger = self.var_mc2qq_trigger.get().strip() or '[sentQ]'
        qq.mcTargetGroup = self.var_mc2qq_group.get().strip()
        qq.mcFormat = self.var_mc2qq_format.get().strip() or '[MC] {player}：{message}'
        qq.mcCooldownSeconds = self._parse_int(self.var_mc2qq_cooldown.get(), 3)
        qq.mcSuccessMsg = self.var_mc2qq_ok.get().strip() or '&a@{player}转述成功'
        qq.mcFailureMsg = self.var_mc2qq_fail.get().strip() or '&c@{player}转述失败'
        qq.sleepMemeEnabled = bool(self.var_sleep_enabled.get())
        qq.sleepMemeKeywords = (self.var_sleep_keywords.get() or '').strip()
        qq.sleepMemeReplyImage = (self.var_sleep_image.get() or '').strip()
        qq.sleepMemeCooldownSeconds = self._parse_int(self.var_sleep_cooldown.get(), 30)
        qq.sleepMemeOcr = bool(self.var_sleep_ocr.get())
        qq.validate()

        rc = cfg.reconnect
        rc.enabled = self.var_reconnect_enabled.get()
        _units = {'秒': 1, '分钟': 60, '小时': 3600, '天': 86400}
        rc.delaySeconds = max(0, self._parse_int(self.var_reconnect_delay.get(), 5)
                              * _units.get(self.var_reconnect_unit.get(), 1))
        rc.maxAttempts = self._parse_int(self.var_reconnect_max.get(), 5)
        rc.kickLobbyEnabled = self.var_kick_lobby.get()
        rc.kickLobbyDelaySeconds = self._parse_int(self.var_kick_lobby_delay.get(), 2)
        _trigs = [x.strip() for x in
                  self.reconnect_triggers_text.get('1.0', 'end').splitlines() if x.strip()]
        rc.customTriggers = _trigs or ['You were kicked from lobby']
        rc.proactiveEnabled = self.var_proactive_enabled.get()
        _punits = {'秒': 1, '分钟': 60, '小时': 3600, '天': 86400}
        rc.proactiveIntervalSeconds = max(
            1, self._parse_int(self.var_proactive_value.get(), 5)
            * _punits.get(self.var_proactive_unit.get(), 60))
        _aunits = {'秒': 1, '分钟': 60, '小时': 3600}
        rc.autoLobbyEnabled = self.var_autolobby_enabled.get()
        rc.autoLobbyIntervalSeconds = max(
            1, self._parse_int(self.var_autolobby_value.get(), 5)
            * _aunits.get(self.var_autolobby_unit.get(), 60))
        rc.onlineCheckEnabled = self.var_onlinecheck_enabled.get()
        rc.onlineCheckIntervalSeconds = max(
            1, self._parse_int(self.var_onlinecheck_value.get(), 1)
            * _aunits.get(self.var_onlinecheck_unit.get(), 60))
        rc.onlineReconnectIntervalSeconds = self._parse_int(self.var_onlinecheck_retry.get(), 30)
        rc.validate()

        ap = cfg.appearance
        ap.backgroundImage = self.var_bg_image.get().strip()
        ap.backgroundDarkness = int(self.var_bg_darkness.get())
        ap.textTheme = _THEME_LABEL_TO_VALUE.get(self.var_text_theme.get(), 'auto')
        ap.validate()

        db = cfg.docBook
        db.pageChars = docbook.MAX_PAGE_CHARS
        db.pageLines = self._parse_int(self.var_book_pagelines.get(), 14)
        db.pagesPerBook = self._parse_int(self.var_book_perbook.get(), 100)
        db.startText = self.var_book_start.get().strip()
        db.endText = self.var_book_endtext.get().strip()
        db.endDrop = bool(self.var_book_enddrop.get())
        db.autoGetBook = bool(self.var_book_autoget.get())
        db.signBook = bool(self.var_book_sign.get())
        db.titleTemplate = self.var_book_title.get().strip()
        db.lastFile = self.var_book_file.get().strip()
        db.validate()

        song = cfg.song
        song.trigger = self.var_song_trigger.get().strip() or '[点歌]'
        song.stopWord = self.var_song_stop_word.get().strip() or '停止'
        song.replyEnabled = bool(self.var_song_reply_enabled.get())
        song.postPlayLink = bool(self.var_song_post_play_link.get())
        song.modUrl = self.var_song_mod_url.get().strip()
        song.replyText = self.var_song_reply_text.get().strip()
        song.replyCooldownSeconds = self._parse_int(self.var_song_reply_cooldown.get(), 20)
        song.neteaseCookie = self.var_song_netease_cookie.get().strip()
        song.playText = self.var_song_play_text.get().strip() or '{player} 点了一首 {music}'
        song.instantPlay = bool(self.var_song_instant_play.get())
        song.privatePlay = bool(self.var_song_private_play.get())
        song.validate()

        cfg.storage = self._storage_vars_to_config()

        misc = cfg.misc
        misc.videoEnabled = bool(self.var_misc_video_enabled.get())
        label = self.var_misc_video_source.get().strip()
        misc.videoSource = dict(zip(self._VIDEO_SOURCE_LABELS, self._VIDEO_SOURCE_KEYS)).get(
            label, getattr(misc, 'videoSource', 'anime') or 'anime')
        misc.videoCount = self._parse_int(self.var_misc_video_count.get(), 5)
        misc.videoCooldownSeconds = self._parse_int(self.var_misc_video_cooldown.get(), 30)
        misc.videoTitle = self.var_misc_video_title.get().strip()
        misc.videoItemText = self.var_misc_video_item.get().strip()
        misc.videoCoolText = self.var_misc_video_cool.get().strip()
        misc.videoFailText = self.var_misc_video_fail.get().strip()
        misc.luckEnabled = bool(self.var_misc_luck_enabled.get())
        misc.luckMax = self._parse_int(self.var_misc_luck_max.get(), 100)
        misc.luckText = self.var_misc_luck_text.get().strip()
        misc.checkinEnabled = bool(self.var_misc_checkin_enabled.get())
        misc.fortuneEnabled = bool(self.var_fortune_enabled.get())
        misc.fortuneTitle = (self.var_fortune_title.get() or '').strip() or '【今日运势】{player}：{level}'
        misc.fortuneYiPrefix = (self.var_fortune_yi.get() or '').strip() or '宜-'
        misc.fortuneJiPrefix = (self.var_fortune_ji.get() or '').strip() or '忌-'
        misc.checkinMoneyMin = self._parse_int(self.var_misc_checkin_money_min.get(), 100)
        misc.checkinMoneyMax = self._parse_int(self.var_misc_checkin_money_max.get(), 300)
        misc.checkinStreakBonus = self._parse_int(self.var_misc_checkin_streak_bonus.get(), 0)
        misc.checkinAffinityBoostPercent = self._parse_int(
            self.var_misc_checkin_aff_boost.get(), 100)
        aff = getattr(cfg, 'affinity', None)
        if aff is not None:
            aff.enabled = bool(self.var_aff_enabled.get())
            aff.maxScore = self._parse_int(self.var_aff_max.get(), 1000)
            aff.chatGainMin = self._parse_int(self.var_aff_chat_min.get(), 1)
            aff.chatGainMax = self._parse_int(self.var_aff_chat_max.get(), 3)
            aff.chatCooldownSeconds = self._parse_int(self.var_aff_chat_cool.get(), 300)
            aff.songGain = self._parse_int(self.var_aff_song_gain.get(), 2)
            aff.videoGain = self._parse_int(self.var_aff_video_gain.get(), 2)
            aff.videoCooldownSeconds = self._parse_int(self.var_aff_video_cool.get(), 60)
            aff.dailyGain = self._parse_int(self.var_aff_daily_gain.get(), 1)
            aff.tierCount = self._parse_int(self.var_aff_tier_count.get(), 0)
            try:
                aff.validate()
            except Exception:  # noqa: BLE001
                pass
        misc.checkinItem = self.var_misc_checkin_item.get().strip()
        misc.checkinItemCount = self._parse_int(self.var_misc_checkin_item_count.get(), 1)
        misc.checkinMoneyCmd = self.var_misc_checkin_money_cmd.get().strip()
        misc.checkinItemCmd = self.var_misc_checkin_item_cmd.get().strip()
        misc.checkinText = self.var_misc_checkin_text.get().strip()
        misc.checkinRepeatText = self.var_misc_checkin_repeat.get().strip()
        misc.checkinOffText = self.var_misc_checkin_off.get().strip()
        misc.qqBindEnabled = bool(self.var_misc_qqbind_enabled.get())
        misc.qqBindUnbindCooldownMinutes = self._parse_int(self.var_misc_qqbind_unbind_cool.get(), 10)
        misc.qqBindChangeCooldownMinutes = self._parse_int(self.var_misc_qqbind_change_cool.get(), 120)
        misc.qqCheckinPointsMin = self._parse_int(self.var_misc_qqbind_points_min.get(), 10)
        misc.qqCheckinPointsMax = self._parse_int(self.var_misc_qqbind_points_max.get(), 20)
        misc.qqPointExchangeRate = self._parse_int(self.var_misc_qqbind_rate.get(), 1)
        misc.qqPointExchangeCmd = self.var_misc_qqbind_exchange_cmd.get().strip()
        misc.qqBindSuccessText = self.var_misc_qqbind_bind_ok.get().strip()
        misc.qqUnbindSuccessText = self.var_misc_qqbind_unbind_ok.get().strip()
        misc.qqChangeSuccessText = self.var_misc_qqbind_change_ok.get().strip()
        misc.qqNotBoundText = self.var_misc_qqbind_not_bound.get().strip()
        misc.qqCheckinPointsText = self.var_misc_qqbind_checkin_points.get().strip()
        misc.qqPointsText = self.var_misc_qqbind_points_text.get().strip()
        misc.qqExchangeText = self.var_misc_qqbind_exchange_text.get().strip()
        misc.qqBindOffText = self.var_misc_qqbind_off_text.get().strip()
        misc.qqCheckinBroadcastText = self.var_misc_qqbind_checkin_broadcast.get().strip()
        misc.qqExchangeBroadcastText = self.var_misc_qqbind_exchange_broadcast.get().strip()
        misc.achievementEnabled = bool(self.var_misc_ach_enabled.get())
        misc.achievementTaskReward = self._parse_int(self.var_misc_ach_task.get(), 500)
        misc.achievementGoalReward = self._parse_int(self.var_misc_ach_goal.get(), 1000)
        misc.achievementChallengeReward = self._parse_int(self.var_misc_ach_challenge.get(), 1500)
        misc.achievementMoneyCmd = self.var_misc_ach_cmd.get().strip()
        misc.achievementText = self.var_misc_ach_text.get().strip()
        misc.tipEnabled = bool(self.var_misc_tip_enabled.get())
        misc.tipBroadcastText = self.var_misc_tip_text.get().strip()
        misc.makeupCardPrice = self._parse_int(self.var_misc_makeup_price.get(), 20)
        misc.doubleCardPrice1 = self._parse_int(self.var_misc_double_p1.get(), 50)
        misc.doubleCardPrice3 = self._parse_int(self.var_misc_double_p3.get(), 100)
        misc.doubleCardPrice5 = self._parse_int(self.var_misc_double_p5.get(), 188)
        misc.checkinTimeBonusEnabled = bool(self.var_misc_time_enabled.get())
        misc.checkinTimeSlots = self.var_misc_time_slots.get().strip()
        misc.helpLink = self.var_misc_help_link.get().strip()
        misc.helpLinkText = self.var_misc_help_link_text.get().strip()
        misc.biliCookie = self.var_misc_bili_cookie.get().strip()
        sel = (self.var_misc_bili_fav.get() or '').strip()
        folder = self._bili_fav_map.get(sel) if sel else None
        if folder:
            misc.biliFavMediaId = int(folder.get('media_id') or 0)
            misc.biliFavName = str(folder.get('title') or '')
        elif sel.isdigit():
            misc.biliFavMediaId = int(sel)
            misc.biliFavName = ''
        else:                                   # 没重新读收藏夹：保留原来配的那个
            misc.biliFavMediaId = int(self._bili_fav_cur.get('media_id') or 0)
            misc.biliFavName = str(self._bili_fav_cur.get('name') or '')
        misc.massGapSeconds = self._parse_float(self.var_misc_mass_gap.get(), 0.5)
        misc.massSkipSelf = bool(self.var_misc_mass_skipself.get())
        misc.mcChatPrintEnabled = bool(self.var_misc_mcprint_enabled.get())
        misc.mcChatPrinterName = (self.var_misc_mcprint_printer.get() or '').strip()
        misc.mcChatPaperWidth = 80 if (self.var_misc_mcprint_width.get() or '58') == '80' else 58
        misc.mcChatPrintIgnoreCommands = bool(self.var_misc_mcprint_ignore_cmd.get())
        misc.mcChatPrintDryRun = bool(self.var_misc_mcprint_dryrun.get())
        misc.mcChatPrintMaxPerMinute = self._parse_int(self.var_misc_mcprint_max.get(), 20)
        self._gather_features_config(cfg)
        misc.validate()

        return self._save_configs(cfg, ai)

    # ------------------------------------------------------------------
    # 端口扫描 + 官方链接（v0.3.6-26.11.14 起，和 CustomTkinter 界面同步）
    # ------------------------------------------------------------------
    def _open_link(self, url: str, name: str = '') -> None:
        if links.open_url(url):
            self._append_log('已打开' + (name or '链接') + '：' + url, 'info')
        else:
            messagebox.showwarning('aafm', '打开浏览器失败，请手动访问：\n' + url)

    def _on_port_scan(self) -> None:
        """端口扫描小窗：常见端口 / 自定义范围 / 全端口，能识别 MC 版本与 MOTD。"""
        win = tk.Toplevel(self.root)
        win.title('端口扫描（找服务器真正的端口）')
        win.geometry('660x500')
        win.transient(self.root)

        host_var = tk.StringVar(value=(self.var_host.get().strip() or ''))
        mode_var = tk.StringVar(value='常见端口')
        start_var = tk.StringVar(value='25500')
        end_var = tk.StringVar(value='25600')
        state = {'stop': False, 'rows': []}

        top = ttk.Frame(win, padding=8)
        top.pack(fill='x')
        ttk.Label(top, text='地址').grid(row=0, column=0, sticky='w', padx=4, pady=4)
        ttk.Entry(top, textvariable=host_var, width=26).grid(
            row=0, column=1, sticky='we', padx=4, pady=4)
        ttk.Label(top, text='模式').grid(row=0, column=2, sticky='w', padx=4, pady=4)
        ttk.Combobox(top, textvariable=mode_var, width=14, state='readonly',
                     values=['常见端口', '自定义范围', '全端口(慢)']).grid(
            row=0, column=3, sticky='w', padx=4, pady=4)
        ttk.Label(top, text='范围').grid(row=0, column=4, sticky='w', padx=(12, 2), pady=4)
        ttk.Entry(top, textvariable=start_var, width=7).grid(
            row=0, column=5, sticky='w', padx=2, pady=4)
        ttk.Entry(top, textvariable=end_var, width=7).grid(
            row=0, column=6, sticky='w', padx=2, pady=4)
        top.columnconfigure(1, weight=1)

        bar = ttk.Frame(win, padding=(8, 0))
        bar.pack(fill='x')
        status = ttk.Label(bar, text='点「开始扫描」：先扫端口，再对开放端口识别 Minecraft。')
        status.pack(side='left', padx=4)
        text = tk.Text(win, height=18, wrap='none')
        scroll = ttk.Scrollbar(win, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side='left', fill='both', expand=True, padx=(8, 0), pady=8)
        scroll.pack(side='right', fill='y', pady=8, padx=(0, 8))

        def append(line: str) -> None:
            text.configure(state='normal')
            text.insert('end', line + '\n')
            text.configure(state='disabled')
            text.see('end')

        def fill_port() -> None:
            rows = state.get('rows') or []
            if not rows:
                messagebox.showinfo('aafm', '还没扫到 Minecraft 端口', parent=win)
                return
            port = str(rows[0]['port'])
            self.var_port.set(port)
            self._append_log('端口扫描：已把端口 ' + port + ' 填到设置里', 'info')
            messagebox.showinfo('aafm', '已把端口 ' + port + ' 填到设置页', parent=win)

        def stop() -> None:
            state['stop'] = True
            status.config(text='正在停止…')

        def start() -> None:
            host = host_var.get().strip()
            if not host:
                messagebox.showwarning('aafm', '先填服务器地址', parent=win)
                return
            if state.get('thread') and state['thread'].is_alive():
                return
            state['stop'] = False
            state['rows'] = []
            text.configure(state='normal')
            text.delete('1.0', 'end')
            text.configure(state='disabled')
            mode = mode_var.get()
            try:
                lo = int(start_var.get().strip())
                hi = int(end_var.get().strip())
            except ValueError:
                lo, hi = 25500, 25600
            status.config(text='正在扫描 ' + host + ' …')

            def work() -> None:
                started = time.time()
                try:
                    if mode == '自定义范围':
                        ports = list(range(max(1, lo), min(65535, hi) + 1))
                    elif mode.startswith('全端口'):
                        ports = list(range(1, 65536))
                    else:
                        ports = list(portscan.COMMON_PORTS)
                    open_ports = portscan.scan(
                        host, ports, timeout=0.35, workers=64,
                        should_stop=lambda: state['stop'])
                    win.after(0, lambda: status.config(
                        text='开放端口 %d 个，正在识别 Minecraft…' % len(open_ports)))
                    rows = []
                    for port in open_ports:
                        if state['stop']:
                            break
                        info = portscan.minecraft_status(host, port, timeout=2.0)
                        if info:
                            rows.append({'port': port, 'info': info})
                            line = '%-6s  [MC]  %-12s %s/%s  %s' % (
                                port, info.get('version') or '?',
                                info.get('online'), info.get('max'),
                                (info.get('motd') or '').replace('\n', ' ')[:60])
                        else:
                            line = '%-6s  端口开放（不是 MC 或未响应 status）' % port
                        win.after(0, lambda l=line: append(l))
                    state['rows'] = rows
                    elapsed = time.time() - started
                    win.after(0, lambda: status.config(
                        text='扫描完成：%d 个开放端口，其中 %d 个是 Minecraft（%.1fs）'
                             % (len(open_ports), len(rows), elapsed)))
                except Exception as e:  # noqa: BLE001
                    # `except ... as e` 结束时会 del e，after() 回调里再引用就是 NameError；
                    # 先落成字符串再用默认参数绑进 lambda。
                    message = '扫描出错：' + str(e)
                    win.after(0, lambda m=message: status.config(text=m))

            state['thread'] = threading.Thread(target=work, daemon=True)
            state['thread'].start()

        ttk.Button(bar, text='开始扫描', command=start).pack(side='right', padx=4)
        ttk.Button(bar, text='停止', command=stop).pack(side='right', padx=4)
        ttk.Button(bar, text='把 MC 端口填到设置', command=fill_port).pack(side='right', padx=4)

    def _on_save(self):
        if not self._gather_config():
            return
        self.controller.sync_roster_runtime()
        # 保存后立刻把新配置套到正在运行的 AI（重建 Provider、作废旧请求），
        # 否则界面显示新模型、后台仍用旧模型（#18）。
        reload_ai = getattr(self.controller, 'reload_ai_player', None)
        if callable(reload_ai):
            reload_ai()
        else:
            # 兼容没有该方法的测试替身 / 旧接口：至少重新读一遍配置
            self.controller.ai_config = self.controller.ai_config.__class__.load()
        try:
            self.controller.apply_features()
        except Exception:  # noqa: BLE001
            pass
        self._append_log('设置已保存。', 'info')
        messagebox.showinfo('aafm AI 玩家', '设置已保存。')

    def _on_connect(self):
        self._relogin_pending = False
        if not self._gather_config():
            return
        self.controller.sync_roster_runtime()
        try:
            self.controller.apply_features()
        except Exception:  # noqa: BLE001
            pass
        self.controller.connect()
        self._set_connected_state(True)
        self._refresh_auth_label()
        self._append_log('正在连接...', 'info')

    def _on_disconnect(self):
        self.controller.disconnect()
        self._set_connected_state(False)
        self._append_log('已断开连接。', 'info')

    def _on_ai_enabled(self):
        saved = self._gather_config()
        if not saved and self.ai_enabled.get():
            return
        self.controller.set_ai_enabled(self.ai_enabled.get())

    def _on_clear_context(self):
        self.controller.clear_ai_context()
        self._append_log('上下文已清空。', 'info')

    def _on_send_chat(self):
        text = self.chat_var.get().strip()
        if not text:
            return
        self.controller.send_chat(text)
        self.chat_var.set('')
        self._append_log(f'» {text}', 'sent')

    def _on_add_blocked(self):
        name = self.var_new_block.get().strip()
        if not name:
            return
        self.controller.add_blocked_player(name)
        self.var_new_block.set('')
        self._refresh_blocked_list()

    def _on_remove_blocked(self):
        sel = self.blocked_list.curselection()
        if not sel:
            return
        idx = sel[0]
        players = self.controller.ai_config.blockedPlayers
        if 0 <= idx < len(players):
            players.pop(idx)
            if not self._save_configs(self.controller.ai_config):
                return
            if self.controller.ai_player:
                self.controller.ai_player.config = self.controller.ai_config
                self.controller.ai_player._compile_patterns()
            self._refresh_blocked_list()
            self._append_log('已删除黑名单玩家。', 'info')

    def _on_extra(self, which, enabled):
        saved = self._gather_config()
        if not saved and enabled:
            return
        self.controller.set_extra_enabled(which, enabled)
        self._append_log(f'{which} {"已启用" if enabled else "已禁用"}。', 'info')

    def _on_qq_web_mode(self):
        """切到「内网其他设备出站」时，默认放开监听让 B 能访问。"""
        if (self.var_qq_web_mode.get() or '').strip() == 'relay':
            if (self.var_qq_img_host.get() or '').strip() in ('', '127.0.0.1'):
                self.var_qq_img_host.set('0.0.0.0')

    def _on_qq_enabled(self):
        enabled = bool(self.var_qq_enabled.get())
        try:
            if not self._gather_config() and enabled:
                return
        except Exception as e:  # noqa: BLE001
            self._append_log('保存设置出错（已忽略，仍切换 QQ）: ' + str(e), 'warn')
        self.controller.set_qq_enabled(enabled)
        self._append_log('QQ 转述已' + ('启用' if enabled else '禁用') + '。', 'info')

    def _on_qq_to_mc(self):
        try:
            if not self._gather_config():
                return
        except Exception as e:  # noqa: BLE001
            self._append_log('保存设置出错: ' + str(e), 'warn')
        on = bool(self.var_qq_to_mc.get())
        self._append_log('QQ → MC 已' + ('启用' if on else '禁用')
                         + '（不会断开 QQ 连接，MC → QQ 不受影响）。', 'info')

    def _load_qq_endpoint_widgets(self, fw: str, auto_token: bool = False) -> None:
        """Show the given framework's endpoint settings in the widgets."""
        qq = self.controller.config.qq
        ep = qq.napcat if fw == 'napcat' else qq.snowluma
        self.var_qq_mode.set(ep.mode if ep.mode in ('forward', 'reverse') else 'forward')
        url = ep.url or ''
        token = ep.accessToken or ''
        # SnowLuma: prefer the live port/token from its config (per account), so
        # switching accounts never leaves a stale token that answers 401.
        if fw == 'snowluma':
            try:
                det = self.controller.snowluma_ws_auth()
            except Exception:  # noqa: BLE001
                det = None
            if det:
                host, port, det_token = det
                if det_token:
                    token = det_token
                if (auto_token or not url.strip()):
                    url = url.strip() or f'ws://{host}:{port}'
        self.var_qq_url.set(url)
        self.var_qq_token.set(token)
        self.var_qq_listen_host.set(ep.listenHost or '0.0.0.0')
        self.var_qq_listen_port.set(str(ep.listenPort))
        self.var_qq_launcher.set(ep.launcherPath or '')
        try:
            self.qq_launcher_label.config(
                text='启动路径（SnowLuma 目录）' if fw == 'snowluma'
                else '启动路径（NapCat 目录）')
        except Exception:  # noqa: BLE001
            pass

    def _store_qq_endpoint_widgets(self, fw: str) -> None:
        """Save the widgets into the given framework's endpoint section."""
        qq = self.controller.config.qq
        ep = qq.napcat if fw == 'napcat' else qq.snowluma
        ep.mode = self.var_qq_mode.get().strip() or 'forward'
        ep.url = self.var_qq_url.get().strip()
        ep.accessToken = self.var_qq_token.get().strip()
        ep.listenHost = self.var_qq_listen_host.get().strip() or '0.0.0.0'
        ep.listenPort = self._parse_int(self.var_qq_listen_port.get(), 3002)
        ep.launcherPath = self.var_qq_launcher.get().strip()
        ep.validate()

    def _on_qq_framework_changed(self):
        # Persist the current framework's edits, then show the new one's values.
        self._store_qq_endpoint_widgets(getattr(self, '_qq_editing_framework', 'snowluma'))
        fw = ('napcat' if str(self.var_qq_framework.get()).strip().lower().startswith('nap')
              else 'snowluma')
        self._qq_editing_framework = fw
        self.controller.config.qq.framework = fw
        self._load_qq_endpoint_widgets(fw)
        if not self._save_configs(self.controller.config):
            return
        self._append_log(
            f'QQ 框架已切换为 {self.var_qq_framework.get()}（该框架的路径/地址/Token 独立保存）。', 'info')

    def _on_qq_launch_framework(self):
        if not self._gather_config():
            return
        self.controller.start_qq_framework()

    def _on_qq_quick_login(self):
        if not self._gather_config():
            return
        if self.controller.config.qq.framework != 'napcat':
            messagebox.showinfo(
                'aafm',
                '当前启动框架为 SnowLuma，不需要「快速登录」。\n'
                '请在 SnowLuma 的 WebUI 里完成 QQ 登录与 OneBot 连接配置。')
            return
        choices = self.controller.qq_account_choices()  # [(uin, label), ...]
        labels = [label for _, label in choices]
        last = (self.controller.config.qq.lastLoginUin or '').strip()

        dlg = tk.Toplevel(self.root)
        dlg.title('快速登录 QQ')
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.grab_set()

        ttk.Label(dlg, text='选择要快速登录的 QQ 号（★ 为上次登录）：').pack(
            anchor='w', padx=12, pady=(12, 4))
        lb = tk.Listbox(dlg, height=8, width=34)
        for label in labels:
            lb.insert('end', label)
        lb.pack(padx=12, fill='x')

        def uin_from_list():
            sel = lb.curselection()
            if not sel:
                return ''
            return choices[sel[0]][0]

        last_idx = next((i for i, (u, _) in enumerate(choices) if u == last), None)
        if last_idx is not None:
            lb.selection_set(last_idx)
            lb.see(last_idx)
        elif choices:
            lb.selection_set(0)

        ttk.Label(dlg, text='或手动输入 QQ 号：').pack(anchor='w', padx=12, pady=(8, 2))
        var = tk.StringVar(value=last)
        entry = ttk.Entry(dlg, textvariable=var, width=34)
        entry.pack(padx=12, fill='x')

        def on_select(_e=None):
            u = uin_from_list()
            if u:
                var.set(u)
        lb.bind('<<ListboxSelect>>', on_select)

        def confirm(_e=None):
            uin = var.get().strip() or uin_from_list()
            if not uin:
                messagebox.showwarning('快速登录', '请选择或输入一个 QQ 号。', parent=dlg)
                return
            dlg.destroy()
            self.controller.start_napcat(uin)
            self._append_log(f'已请求快速登录 QQ {uin}（若会话失效会自动转为扫码）。', 'info')

        btns = ttk.Frame(dlg)
        btns.pack(fill='x', padx=12, pady=12)
        ttk.Button(btns, text='快速登录', command=confirm).pack(side='right')
        ttk.Button(btns, text='取消', command=dlg.destroy).pack(side='right', padx=6)
        entry.bind('<Return>', confirm)
        entry.focus_set()

        dlg.update_idletasks()
        try:
            x = self.root.winfo_rootx() + (self.root.winfo_width() - dlg.winfo_width()) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - dlg.winfo_height()) // 2
            dlg.geometry(f'+{max(0, x)}+{max(0, y)}')
        except Exception:  # noqa: BLE001
            pass

    def _on_qq_start(self):
        self.var_qq_enabled.set(True)
        if not self._gather_config():
            return
        self.controller.start_qq()
        self._append_log('正在连接 QQ 网关…', 'info')

    def _on_qq_reconnect(self):
        self.var_qq_enabled.set(True)
        if not self._gather_config():
            return
        self.controller.restart_qq()
        self._append_log('正在重连 QQ 网关…', 'info')

    def _on_qq_stop(self):
        self.var_qq_enabled.set(False)
        self.controller.config.qq.enabled = False
        self._save_configs(self.controller.config)
        self.controller.stop_qq()
        self._append_log('已断开 QQ 转述。', 'info')

    def _on_roster_enabled(self):
        enabled = self.var_roster.get()
        self.controller.roster_set_enabled(enabled)
        self._append_log(f'玩家身份问答{"已启用" if enabled else "已禁用"}。', 'info')

    def _on_roster_research(self):
        if not self._gather_config():
            return
        self.controller.sync_roster_runtime()
        self._append_log(f'AI 性格研究{"已启用" if self.var_roster_research.get() else "已禁用"}。', 'info')

    def _on_roster_alias(self):
        if not self._gather_config():
            return
        self.controller.sync_roster_runtime()
        self._append_log(f'AI 别名分析{"已启用" if self.var_roster_alias.get() else "已禁用"}。', 'info')

    def _on_roster_template(self):
        path = filedialog.asksaveasfilename(
            title='下载资料表模板',
            defaultextension='.xlsx',
            initialfile='玩家资料模板.xlsx',
            filetypes=[('Excel 工作簿', '*.xlsx'), ('所有文件', '*.*')])
        if not path:
            return
        ok, msg = self.controller.export_roster_template(path)
        if not ok:
            messagebox.showerror('下载模板', msg)
        else:
            messagebox.showinfo('下载模板', f'模板已保存到：\n{path}')
            self._append_log(f'模板已导出: {path}', 'info')

    def _on_roster_import(self):
        path = filedialog.askopenfilename(
            title='导入玩家资料表',
            filetypes=[('Excel / CSV', '*.xlsx *.csv'),
                       ('Excel', '*.xlsx'), ('CSV', '*.csv'), ('所有文件', '*.*')])
        if not path:
            return
        ok, msg = self.controller.roster_add_file(path)
        self._refresh_roster_list()
        if not ok:
            messagebox.showerror('玩家资料库', msg)
        else:
            self._append_log(f'玩家资料库：{msg}', 'info')

    def _on_roster_delete(self):
        sel = self.roster_list.curselection()
        if not sel:
            return
        idx = sel[0]
        paths = list(self.controller.config.roster.files or [])
        if 0 <= idx < len(paths):
            path = paths[idx]
            if self.controller.roster_remove_file(path):
                self._append_log(f'已删除玩家资料表: {path}', 'info')
                self._refresh_roster_list()

    def _refresh_roster_list(self):
        self.roster_list.delete(0, 'end')
        for i, p in enumerate(self.controller.config.roster.files or [], 1):
            count = self.controller.roster.count_for(p)
            self.roster_list.insert('end', f'{i}. {os.path.basename(p)}  ({count} 条)  {p}')
        self.roster_status.config(
            text=f'共 {len(self.controller.config.roster.files or [])} 个文件，'
                 f'{self.controller.roster.total} 条记录。')

    def _spawn_console(self, args: list):
        try:
            if os.name == 'nt':
                kwargs = {'creationflags': subprocess.CREATE_NEW_CONSOLE}
            else:
                kwargs = {}
            subprocess.Popen(args, cwd=BASE_DIR, **kwargs)
            return True
        except Exception as e:  # noqa: BLE001
            messagebox.showerror('aafm AI 玩家', f'无法启动: {e}')
            return False

    def _on_littleskin_login(self):
        if not self._gather_config():
            return
        if not self._spawn_console(['node', '3rdparty_auth.js']):
            return
        self._append_log('已启动 LittleSkin 登录窗口。请在弹窗里打开授权链接并选择角色，'
                         '完成后回到这里点「连接」即可。', 'info')

    def _profile_mtime(self):
        try:
            return os.path.getmtime(AUTH_PROFILE_FILE)
        except OSError:
            return None

    def _start_relogin(self):
        """Auto re-login after a LittleSkin session expires: launch the helper
        (which opens the browser) and watch for a fresh auth_profile.json."""
        if self._relogin_pending:
            return
        if self.var_auth_type.get() != 'littleskin':
            self.controller.clear_relogin_wait()
            return
        if not self._gather_config():
            self.controller.clear_relogin_wait()
            return
        if not self._spawn_console(['node', '3rdparty_auth.js', 'relogin']):
            self.controller.clear_relogin_wait()
            return
        self._relogin_pending = True
        self._relogin_baseline = self._profile_mtime()
        self._relogin_stable_since = 0.0
        self.status_label.config(text='登录失效，正在浏览器重新登录…', foreground='#ffb74d')
        self._append_log('LittleSkin 登录已失效。已自动打开浏览器进行重新登录，'
                         '完成后将自动重新连接。', 'warn', record=True)

    def _check_relogin_progress(self):
        if not self._relogin_pending:
            return
        if self.controller.connected or self.controller.connecting:
            if self.controller.connected:
                self._relogin_pending = False
            return
        now = time.monotonic()
        mt = self._profile_mtime()
        if mt is not None and mt != self._relogin_baseline:
            if self._relogin_stable_since == 0.0:
                self._relogin_stable_since = now
            elif now - self._relogin_stable_since >= 2.5:
                self._relogin_pending = False
                self._append_log('已获取新的 LittleSkin 登录信息，正在自动重新连接…', 'info')
                self._on_connect()
        elif self._relogin_stable_since != 0.0:
            self._relogin_stable_since = 0.0

    def _on_msa_login(self):
        if not self._gather_config():
            return
        at = self.var_auth_type.get()
        username = self.var_username.get().strip() or 'MSA_Account'
        if at != 'microsoft':
            self.var_auth_type.set('microsoft')
            self._on_auth_type_changed()
            if not self._gather_config():
                return
        args = ['node', 'msa_auth.js', username]
        folder = self.var_profiles_folder.get().strip()
        if folder:
            args.append(folder)
        if not self._spawn_console(args):
            return
        self._append_log('已启动正版（微软）登录窗口。请按提示在浏览器完成授权，'
                         '完成后回到这里点「连接」即可。', 'info')

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------
    def _poll_ui(self):
        self._tick += 1
        self._from_backend = True
        try:
            for ev in self.controller.drain_ui():
                self._handle_ui_event(ev)
        finally:
            self._from_backend = False
        if self._relogin_pending:
            self._check_relogin_progress()
        # Periodically refresh the LittleSkin login status (file may appear any time)
        if self._tick % 20 == 0:
            self._refresh_auth_label()
        self.root.after(100, self._poll_ui)

    # ------------------------------------------------------------------
    # 未发放签到奖励提示条（非模态）
    # ------------------------------------------------------------------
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
        self.pending_banner_label.config(text=text)
        if not self.pending_banner.winfo_ismapped():
            try:
                self.pending_banner.pack(side='top', fill='x', padx=12, pady=(0, 4),
                                         before=self.notebook)
            except Exception:  # noqa: BLE001
                self.pending_banner.pack(side='top', fill='x', padx=12, pady=(0, 4))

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
            msg = str(res.get('message') or '发放失败')
            self._render_pending_banner(msg)
            return
        msg = str((res or {}).get('message') or '已发送') if isinstance(res, dict) else '已发送'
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

    def _handle_ui_event(self, ev):
        kind = ev.get('kind')
        if kind == 'status':
            self.status_label.config(text=ev.get('text', ''), foreground='#4fc3f7')
        elif kind == 'log':
            self._append_log(ev.get('message', ''), self._log_tag(ev.get('level', 'info')))
        elif kind == 'chat':
            prefix = '[私聊] ' if ev.get('private') else ''
            tag = 'private' if ev.get('private') else 'chat'
            self._append_log(f'{prefix}{ev.get("player", "?")}: {ev.get("content", "")}', tag)
        elif kind == 'actionBar':
            self._append_log(f'[ActionBar] {ev.get("text", "")}', 'info')
        elif kind == 'health':
            self._append_log(f'生命值 {ev.get("health")}  饥饿 {ev.get("food")}', 'info')
        elif kind == 'spawn':
            self._set_connected_state(True)
            username = ev.get('username') or ''
            self.status_label.config(text=f'已连接（{username}）', foreground='#4fc3f7')
        elif kind == 'disconnected':
            self._set_connected_state(False)
            self.status_label.config(text='已断开', foreground='#999999')
        elif kind == 'reconnect':
            state = ev.get('state')
            if state == 'scheduled':
                self._set_connected_state(False)
                self.status_label.config(
                    text=f"掉线，{ev.get('delay', 0)}s 后自动重连"
                         f"（{ev.get('attempt')}/{ev.get('max')}）",
                    foreground='#ffb74d')
            elif state == 'connecting':
                self._set_connected_state(True)
                self.status_label.config(
                    text=f"正在自动重连（第 {ev.get('attempt')} 次）…",
                    foreground='#4fc3f7')
            elif state == 'giveup':
                self._set_connected_state(False)
                self.status_label.config(text='自动重连已放弃', foreground='#ff6b6b')
        elif kind == 'qqStatus':
            state = ev.get('state')
            if state == 'connected':
                who = ev.get('selfId') or ''
                text = f'QQ 已连接 {who}'.strip()
                color = '#7ddb7d'
            elif state == 'connecting':
                text, color = 'QQ 连接中…', '#ffb74d'
            elif state == 'restricted':
                text, color = 'QQ 受限/离线（已停止重连）', '#ff6b6b'
            else:
                text, color = 'QQ 未连接', '#999999'
            self.qq_status_label.config(text=text, foreground=color)
        elif kind == 'reloginNeeded':
            self._append_log(f'LittleSkin 登录失效: {ev.get("message", "")}', 'error')
            self._start_relogin()
        elif kind == 'pendingCheckin':
            self._show_pending_checkin(ev.get('items') or [])
        elif kind in ('printerProgress', 'printerResult'):
            self._update_printer_progress(ev)
        elif kind == 'printerAsk':
            self._ask_printer_error(ev)
        elif kind == 'bookProgress':
            try:
                done = int(ev.get('done', 0))
                total = int(ev.get('total', 0))
                left = max(0, total - done)
                self.book_progress_label.config(
                    text=f'进度：已写到第 {ev.get("nextPage", 0)}/{ev.get("totalPages", 0)} 页，'
                         f'下一本第 {ev.get("nextBook", 1)} 本（本次 {done}/{total} 本，剩余 {left} 本）')
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _log_tag(level):
        return {'error': 'error', 'ai': 'ai', 'quiz': 'quiz', 'sent': 'sent',
                'warn': 'warn', 'msa': 'msa', 'qq': 'qq', 'song': 'song',
                'server': 'server'}.get(level, 'info')

    @staticmethod
    def _parse_int(s, default):
        try:
            return int(str(s).strip())
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _parse_float(s, default):
        try:
            return float(str(s).strip())
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------
    # Close
    # ------------------------------------------------------------------
    def _on_close(self):
        if not self._gather_config() and not messagebox.askyesno(
                'aafm AI 玩家', '设置尚未全部保存。仍然退出并放弃未保存的编辑吗？'):
            return
        try:
            self.controller.shutdown()
        finally:
            self.root.destroy()


def _enable_high_dpi() -> None:
    """Enable per-monitor high-DPI awareness so widgets render crisply."""
    if os.name != 'nt':
        return
    try:
        import ctypes
    except Exception:  # noqa: BLE001
        return
    # Try the best option first (PER_MONITOR_AWARE_V2 = -4), then fall back.
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    _enable_high_dpi()
    root = tk.Tk()
    # Scale widget fonts to the actual display DPI (crisper text at 125%/150%).
    try:
        dpi = root.winfo_fpixels('1i')
        if dpi and dpi > 0:
            root.tk.call('tk', 'scaling', dpi / 72.0)
    except Exception:  # noqa: BLE001
        pass
    AiPlayerGUI(root)
    root.mainloop()


if __name__ == '__main__':
    main()
