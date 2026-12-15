# -*- coding: utf-8 -*-
"""聊天记录存储：所有玩家发言 + 服务器公告，按天写入 chat/data/*.jsonl。

网页（/chat）实时读取；[Bot]聊天记录 会私聊把页面链接发给玩家。
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
CHAT_DIR = ROOT / 'chat' / 'data'


def _today(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d')


def _valid_date(value: str) -> bool:
    """只接受 YYYY-MM-DD：date 会参与拼文件名，必须挡住 ../ 之类。"""
    try:
        datetime.strptime(str(value or '').strip(), '%Y-%m-%d')
    except (TypeError, ValueError):
        return False
    return True


class ChatLogStore:
    """内存环形 + 按天 JSONL 持久化，id 全局递增（重启后继续）。"""

    def __init__(self, directory: Optional[Path] = None, max_entries: int = 50000) -> None:
        self.dir = Path(directory) if directory else CHAT_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._entries: List[Dict[str, Any]] = []
        self._seq = 0
        self._max = max(1000, int(max_entries or 50000))
        self._load_recent()

    # ------------------------------------------------------------------
    def _load_recent(self) -> None:
        files = sorted(self.dir.glob('chat-*.jsonl'))[-3:]
        entries: List[Dict[str, Any]] = []
        for path in files:
            try:
                with path.open('r', encoding='utf-8') as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            item = json.loads(line)
                        except (TypeError, ValueError):
                            continue
                        entries.append(item)
            except OSError:
                continue
        entries.sort(key=lambda it: int(it.get('id') or 0))
        with self._lock:
            self._entries = entries[-self._max:]
            self._seq = max((int(it.get('id') or 0) for it in self._entries), default=0)

    # ------------------------------------------------------------------
    def record(self, kind: str, player: str, text: str, ts: Optional[float] = None,
               tag: str = '') -> Optional[Dict[str, Any]]:
        text = str(text or '').strip()
        if not text:
            return None
        now = float(ts if ts is not None else time.time())
        with self._lock:
            self._seq += 1
            item = {
                'id': self._seq,
                't': now,
                'kind': str(kind or 'player'),
                'player': str(player or ''),
                'tag': str(tag or ''),
                'text': text,
            }
            self._entries.append(item)
            if len(self._entries) > self._max:
                del self._entries[:len(self._entries) - self._max]
            path = self.dir / ('chat-' + _today(now) + '.jsonl')
            try:
                with path.open('a', encoding='utf-8', newline='\n') as fh:
                    fh.write(json.dumps(item, ensure_ascii=False) + '\n')
            except OSError:
                pass
            return item

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    def dates(self) -> List[Dict[str, Any]]:
        """按天归档列表（从磁盘 jsonl 统计，最新在前）。"""
        days: List[Dict[str, Any]] = []
        try:
            for path in self.dir.glob('chat-*.jsonl'):
                date = path.stem[len('chat-'):]
                count = 0
                try:
                    with path.open('r', encoding='utf-8') as fh:
                        for line in fh:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                item = json.loads(line)
                            except (TypeError, ValueError):
                                continue
                            count += 1
                except OSError:
                    continue
                if count:
                    days.append({'date': date, 'count': count})
        except OSError:
            pass
        days.sort(key=lambda d: d['date'], reverse=True)
        return days

    def messages_for_date(self, date: str) -> List[Dict[str, Any]]:
        """读取某一天的聊天（玩家发言 + 服务器公告，网页单列表合并展示）。"""
        date = str(date or '').strip()
        if not _valid_date(date):
            return []
        path = self.dir / ('chat-' + date + '.jsonl')
        out: List[Dict[str, Any]] = []
        if path.is_file():
            try:
                with path.open('r', encoding='utf-8') as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            item = json.loads(line)
                        except (TypeError, ValueError):
                            continue
                        out.append(item)
            except OSError:
                pass
        else:
            with self._lock:
                out = [it for it in self._entries
                       if _today(float(it.get('t') or 0)) == date]
        out.sort(key=lambda it: (float(it.get('t') or 0), int(it.get('id') or 0)))
        return out

    def signatures_for_date(self, date: str) -> set:
        """当天已有消息的指纹（秒级时间 + 类型 + 玩家 + 正文），玩家上传日志时去重用。"""
        out = set()
        for item in self.messages_for_date(date):
            try:
                stamp = int(float(item.get('t') or 0))
            except (TypeError, ValueError):
                stamp = 0
            out.add((stamp, str(item.get('kind') or ''), str(item.get('player') or ''),
                     str(item.get('text') or '')))
        return out

    def since(self, last_id: int, limit: int = 300) -> List[Dict[str, Any]]:
        limit = max(1, min(1000, int(limit or 300)))
        with self._lock:
            out = [it for it in self._entries if int(it['id']) > int(last_id)]
        # 从最旧的未读开始返回；调用方用返回列表最后一条的 id 推进游标，
        # 突发超过 limit 时下一轮继续取，不能直接跳到全局 last_id。
        return out[:limit]

    def recent(self, limit: int = 200) -> List[Dict[str, Any]]:
        limit = max(1, min(2000, int(limit or 200)))
        with self._lock:
            return list(self._entries[-limit:])

    @property
    def last_id(self) -> int:
        with self._lock:
            return self._seq

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            players = {it['player'] for it in self._entries if it.get('kind') == 'player'}
            return {'entries': len(self._entries), 'last_id': self._seq,
                    'players': len(players), 'dir': str(self.dir)}

    def clear_memory(self) -> None:
        with self._lock:
            self._entries = []
