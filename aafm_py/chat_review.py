# -*- coding: utf-8 -*-
"""玩家上传日志的待审队列：/chat/studio 通过后才写进聊天记录。

每条上传单独一个 JSON 文件（``chat/pending/<id>.json``），审核通过/拒绝后删除。
所有读写都按 id 正则校验，避免 id 参与路径时被拼出 ``../``。
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
PENDING_DIR = ROOT / 'chat' / 'pending'
_ID_RE = re.compile(r'\A[A-Za-z0-9_-]{8,48}\Z')


def valid_pending_id(value: str) -> bool:
    return bool(_ID_RE.match(str(value or '')))


class ChatPendingStore:
    """待审上传：文件即记录，最多保留 max_files 条 / keep_days 天。"""

    def __init__(self, directory: Optional[Path] = None, max_files: int = 200,
                 keep_days: int = 14) -> None:
        self.dir = Path(directory) if directory else PENDING_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.max_files = max(10, int(max_files or 200))
        self.keep_days = max(1, int(keep_days or 14))

    # ------------------------------------------------------------------
    def _path(self, pending_id: str) -> Optional[Path]:
        pending_id = str(pending_id or '').strip()
        if not valid_pending_id(pending_id):
            return None
        path = self.dir / (pending_id + '.json')
        if path.parent != self.dir:
            return None
        return path

    def add(self, items: List[Dict[str, Any]], ip: str = '', filename: str = '',
            date_hint: str = '', include_server: bool = False) -> Dict[str, Any]:
        """存一条待审上传，返回带 id 的记录。"""
        now = time.time()
        pending_id = time.strftime('%Y%m%d-%H%M%S', time.localtime(now)) + '-' + uuid.uuid4().hex[:6]
        record = {
            'id': pending_id,
            'created': now,
            'ip': str(ip or ''),
            'filename': str(filename or '')[:120],
            'date_hint': str(date_hint or ''),
            'include_server': bool(include_server),
            'items': list(items or []),
        }
        self._prune()
        path = self._path(pending_id)
        if path is None:
            raise ValueError('bad pending id')
        tmp = path.with_suffix('.tmp')
        with tmp.open('w', encoding='utf-8', newline='\n') as fh:
            json.dump(record, fh, ensure_ascii=False)
        os.replace(tmp, path)
        return record

    def get(self, pending_id: str) -> Optional[Dict[str, Any]]:
        path = self._path(pending_id)
        if path is None or not path.is_file():
            return None
        try:
            with path.open('r', encoding='utf-8') as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def delete(self, pending_id: str) -> bool:
        path = self._path(pending_id)
        if path is None or not path.is_file():
            return False
        try:
            path.unlink()
        except OSError:
            return False
        return True

    def entries(self) -> List[Dict[str, Any]]:
        """全部待审记录，最新在前（带天/玩家统计，页面直接用）。"""
        out: List[Dict[str, Any]] = []
        try:
            paths = list(self.dir.glob('*.json'))
        except OSError:
            return out
        for path in paths:
            if not valid_pending_id(path.stem):
                continue
            data = self.get(path.stem)
            if not data:
                continue
            items = data.get('items') or []
            days: Dict[str, int] = {}
            players = set()
            for item in items:
                try:
                    day = time.strftime('%Y-%m-%d', time.localtime(float(item.get('t') or 0)))
                except (TypeError, ValueError):
                    continue
                days[day] = days.get(day, 0) + 1
                if item.get('kind') == 'player' and item.get('player'):
                    players.add(str(item['player']))
            data['days'] = sorted(days.items())
            data['players'] = sorted(players)
            data['count'] = len(items)
            out.append(data)
        out.sort(key=lambda it: float(it.get('created') or 0), reverse=True)
        return out

    def count(self) -> int:
        try:
            return sum(1 for p in self.dir.glob('*.json') if valid_pending_id(p.stem))
        except OSError:
            return 0

    def _prune(self) -> None:
        """删掉过期件 + 超量时删最旧的，避免待审目录无限长。"""
        try:
            files = [(p, p.stat().st_mtime) for p in self.dir.glob('*.json')
                     if valid_pending_id(p.stem)]
        except OSError:
            return
        cutoff = time.time() - self.keep_days * 86400
        keep = []
        for path, mtime in files:
            if mtime < cutoff:
                try:
                    path.unlink()
                except OSError:
                    pass
            else:
                keep.append((path, mtime))
        keep.sort(key=lambda pair: pair[1], reverse=True)
        for path, _ in keep[self.max_files:]:
            try:
                path.unlink()
            except OSError:
                pass
