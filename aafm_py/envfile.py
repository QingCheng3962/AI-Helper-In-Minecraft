# -*- coding: utf-8 -*-
"""极简 .env 读取（不依赖 python-dotenv）。

只支持 ``KEY=VALUE`` 一行一条：``#`` 开头是注释，允许 ``export KEY=...``、
值两端成对引号。同名系统环境变量优先（部署时可以用环境变量覆盖 .env）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict


def parse_env_text(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for raw in str(text or '').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        if key.startswith('export '):
            key = key[len('export '):].strip()
        if not key or not key.replace('_', '').isalnum():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        else:
            # 行尾注释：KEY=value  # 说明
            for mark in (' #', '\t#'):
                if mark in value:
                    value = value.split(mark, 1)[0].rstrip()
                    break
        out[key] = value
    return out


def load_env_file(path) -> Dict[str, str]:
    """读 .env；文件不存在返回空 dict。系统环境变量优先。"""
    data: Dict[str, str] = {}
    try:
        text = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        text = ''
    if text:
        data.update(parse_env_text(text))
    for key in list(data):
        if os.environ.get(key):
            data[key] = os.environ[key]
    # 环境里单独设了、.env 里没写的也带上
    for key in ('STUDIO_USER', 'STUDIO_PASSWORD', 'STUDIO_SECRET'):
        if os.environ.get(key):
            data.setdefault(key, os.environ[key])
    return data
