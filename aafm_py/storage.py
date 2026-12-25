# -*- coding: utf-8 -*-
"""统一数据存储（SQLite data.db）。

v0.3.6-26.11.14 起，运行数据从「一个功能一个 JSON 文件」改成「一个 SQLite 数据库」：

| 表 | 原文件 | 内容 |
| --- | --- | --- |
| affinity | affinity.json | 每个玩家一行（JSON 存细节） |
| kv | book_progress.json | 通用键值（写书进度等） |
| prompt_templates | mcai_prompt_templates.json | 系统提示词模板 |
| qq_accounts | qq_accounts.json | 自动写配置用过的 QQ 号 / 昵称 |
| qq_bindings | （无） | QQ 群内绑定的游戏账号（游戏 ID / 绑定时间 / 解绑冷却） |
| qq_points | （无） | QQ 群签到获得的活跃积分（按游戏账号累计） |
| qq_cards | （无） | 补签卡 / 签到翻倍卡库存（按游戏账号累计） |

要点：

- 自动迁移：老 JSON 存在而库里没有数据时，第一次访问会导入并把老文件改名成
  <名字>.json.bak（不删，出问题还能翻回去）；
- 线程安全：一个库一把 RLock（GUI 渲染线程 + 后台网络/播放线程都会写）；
- WAL：journal_mode=WAL 读写不互相卡；写失败会抛异常，由各调用方决定回滚/提示；
- 设置文件（config.json / mcai_chat.json）仍是 JSON：它们需要人手改、好备份，
  而且带 API Key，放 DB 里反而不方便。

纯标准库（sqlite3/os/json），不新增依赖。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import weakref
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import dbbackend

#: 数据库文件名（放在项目根目录）
DATA_FILE = 'data.db'

#: QQ 绑定独立库文件名（本地模式单独存放，方便直接用 SQLite 工具查看/修改）
BINDINGS_FILE = 'qq_bindings.db'

#: 本库的表（MySQL 模式下统一加 data_ 前缀）
DATA_TABLES = ('kv', 'affinity', 'prompt_templates', 'qq_accounts', 'qq_bindings',
               'qq_points', 'qq_cards', 'meta')

#: 表结构（加字段请改这里 + 写迁移）
SCHEMA = (
    'CREATE TABLE IF NOT EXISTS kv ('
    ' key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS affinity ('
    ' name TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS prompt_templates ('
    ' name TEXT PRIMARY KEY, prompt TEXT NOT NULL, updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS qq_accounts ('
    ' uin TEXT PRIMARY KEY, nickname TEXT NOT NULL DEFAULT \'\','
    ' updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS qq_bindings ('
    ' qq TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS qq_points ('
    ' player TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS qq_cards ('
    ' player TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)',
)

#: QQ 绑定独立库（qq_bindings.db）的表与结构：明文列，方便手工查看/修改
BINDINGS_TABLES = ('qq_bindings', 'meta')
BINDINGS_SCHEMA = (
    'CREATE TABLE IF NOT EXISTS qq_bindings ('
    ' qq TEXT PRIMARY KEY, game_id TEXT NOT NULL DEFAULT \'\','
    ' bound_at REAL NOT NULL DEFAULT 0, unbound_at REAL NOT NULL DEFAULT 0,'
    ' nick TEXT NOT NULL DEFAULT \'\', updated REAL NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)',
)

#: 表名 → 允许的列（防止 SQL 拼接被人从外部塞表名）
_TABLES = {
    'kv': ('key', 'value'),
    'affinity': ('name', 'data'),
    'prompt_templates': ('name', 'prompt'),
    'qq_accounts': ('uin', 'nickname'),
    'qq_bindings': ('qq', 'data'),
    'qq_points': ('player', 'data'),
    'qq_cards': ('player', 'data'),
    'meta': ('key', 'value'),
}


def _now() -> float:
    return time.time()


class Database:
    """一个 SQLite 连接 + 一把锁；按库路径缓存（同进程共享）。"""

    #: 弱引用缓存：没人用的时候连接会自动关掉（Windows 下临时目录才能删干净）
    _instances = weakref.WeakValueDictionary()
    _instances_lock = threading.Lock()

    def __init__(self, path: str, tables: Sequence[str] = DATA_TABLES,
                 schema: Sequence[str] = SCHEMA, prefix: str = dbbackend.PREFIX_DATA,
                 scope: str = 'data'):
        self.path = os.path.abspath(path)
        self.tables = tuple(tables)
        folder = os.path.dirname(self.path)
        if folder and not dbbackend.is_remote():
            os.makedirs(folder, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = dbbackend.connect(self.path, prefix, self.tables, timeout=15)
        with self._lock:
            if not dbbackend.is_remote():
                self._conn.execute('PRAGMA journal_mode=WAL')
                self._conn.execute('PRAGMA synchronous=NORMAL')
                self._conn.execute('PRAGMA busy_timeout=15000')
            dbbackend.ensure_schema(self._conn, schema, prefix, self.tables)
            dbbackend.import_from_sqlite(self._conn, self.path, self.tables, prefix, scope)

    @classmethod
    def for_base(cls, base_dir: str) -> 'Database':
        path = os.path.join(base_dir or '.', DATA_FILE)
        key = os.path.abspath(path).lower()
        with cls._instances_lock:
            db = cls._instances.get(key)
            if db is None:
                db = cls(path)
                cls._instances[key] = db
            return db

    @classmethod
    def for_bindings(cls, base_dir: str) -> 'Database':
        """QQ 绑定独立库（本地模式 = 同目录 qq_bindings.db；MySQL 模式不走这里）。"""
        path = os.path.join(base_dir or '.', BINDINGS_FILE)
        key = os.path.abspath(path).lower()
        with cls._instances_lock:
            db = cls._instances.get(key)
            if db is None:
                db = cls(path, tables=BINDINGS_TABLES, schema=BINDINGS_SCHEMA,
                         prefix='', scope='bindings')
                cls._instances[key] = db
                _import_bindings_from_data_db(base_dir or '.', db)
            return db

    # ------------------------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            if self._conn is None:
                raise sqlite3.ProgrammingError('database is closed')
            cursor = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cursor

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            if self._conn is None:
                raise sqlite3.ProgrammingError('database is closed')
            return list(self._conn.execute(sql, tuple(params)).fetchall())

    # ------------------------------------------------------------------
    # 通用表操作（列名固定、表名白名单）
    # ------------------------------------------------------------------
    def _columns(self, table: str) -> Tuple[str, str]:
        if table not in _TABLES:
            raise ValueError('unknown table: ' + table)
        return _TABLES[table]

    def get(self, table: str, key: str) -> Optional[str]:
        key_col, value_col = self._columns(table)
        rows = self.query('SELECT %s FROM %s WHERE %s = ?' % (value_col, table, key_col), (key,))
        return rows[0][0] if rows else None

    def set(self, table: str, key: str, value: str) -> None:
        key_col, value_col = self._columns(table)
        self.execute(
            'INSERT INTO %s (%s, %s, updated) VALUES (?, ?, ?) '
            'ON CONFLICT(%s) DO UPDATE SET %s = excluded.%s, updated = excluded.updated'
            % (table, key_col, value_col, key_col, value_col, value_col),
            (key, value, _now()))

    def delete(self, table: str, key: str) -> None:
        key_col, _ = self._columns(table)
        self.execute('DELETE FROM %s WHERE %s = ?' % (table, key_col), (key,))

    def items(self, table: str) -> List[Tuple[str, str]]:
        key_col, value_col = self._columns(table)
        rows = self.query('SELECT %s, %s FROM %s' % (key_col, value_col, table))
        return [(row[0], row[1]) for row in rows]

    def count(self, table: str) -> int:
        rows = self.query('SELECT COUNT(*) FROM %s' % table)
        return int(rows[0][0]) if rows else 0

    def clear(self, table: str) -> None:
        self.execute('DELETE FROM %s' % table)

    def close(self) -> None:
        with self._lock:
            conn = getattr(self, '_conn', None)
            if conn is None:
                return
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None

    def __del__(self):  # noqa: D401  - 没人引用时自动关连接
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass

    @classmethod
    def close_all(cls) -> None:
        """退出时关掉所有连接（Windows 下不关会占着 data.db / WAL 文件）。"""
        with cls._instances_lock:
            for db in list(cls._instances.values()):
                db.close()
            cls._instances.clear()


def database_for(path: str) -> Database:
    """由旧数据文件的路径推出同一个 data.db（同目录）。"""
    folder = os.path.dirname(os.path.abspath(path)) if path else os.getcwd()
    return Database.for_base(folder or os.getcwd())


def backup_json(path: str) -> None:
    """迁移成功后把老 JSON 改名成 .json.bak（不删）。"""
    if not path or not os.path.exists(path):
        return
    target = path + '.bak'
    if os.path.exists(target):
        target = path + '.bak.' + time.strftime('%Y%m%d_%H%M%S')
    try:
        os.replace(path, target)
    except OSError:
        pass


def _to_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _import_bindings_from_data_db(base_dir: str, db: 'Database') -> None:
    """老 data.db 的 qq_bindings 表 → 独立 qq_bindings.db（只做一次；老表保留不删）。"""
    try:
        marker = db.query('SELECT value FROM meta WHERE key = ?', ('from_data_db',))
    except Exception:  # noqa: BLE001
        return
    if marker:
        return
    old_path = os.path.join(base_dir or '.', DATA_FILE)
    if os.path.isfile(old_path):
        try:
            conn = sqlite3.connect(old_path, timeout=5)
            try:
                old_rows = conn.execute('SELECT qq, data FROM qq_bindings').fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            # 旧库被占用/读失败：不打标记，下次启动再试
            return
        for qq, raw in old_rows:
            try:
                rec = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(rec, dict):
                continue
            # 独立库里手工写过的记录优先，不覆盖
            if db.query('SELECT 1 FROM qq_bindings WHERE qq = ?', (str(qq),)):
                continue
            db.execute(
                'INSERT INTO qq_bindings (qq, game_id, bound_at, unbound_at, nick, updated) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                (str(qq), str(rec.get('game_id') or ''), _to_float(rec.get('bound_at')),
                 _to_float(rec.get('unbound_at')), str(rec.get('nick') or ''), _now()))
    db.execute('INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)', ('from_data_db', '1'))


class BindingTable:
    """QQ ↔ 游戏账号绑定表（独立库 qq_bindings.db，方便直接改）。

    - 本地模式：写同目录独立的 ``qq_bindings.db``（表 ``qq_bindings`` 为明文列
      ``qq / game_id / bound_at / unbound_at / nick``，``meta`` 记迁移标记）；
      第一次使用自动把老 ``data.db`` 里的 ``qq_bindings`` 记录搬过来（老表保留）。
    - MySQL 模式：行为不变（沿用远端 ``data_qq_bindings`` 的 qq + JSON data）。
    """

    def __init__(self, base_dir: str, legacy_json: str = ''):
        self.base_dir = base_dir or '.'
        self.legacy_json = legacy_json
        if dbbackend.is_remote():
            self._json: Optional[JsonTable] = JsonTable(legacy_json, 'qq_bindings')
            self.db = self._json.db
        else:
            self._json = None
            self.db = Database.for_bindings(self.base_dir)
            self._migrate_legacy_json()

    # ---- 老 qq_bindings.json → 独立库（只做一次） ----
    def _migrate_legacy_json(self) -> None:
        if not self.legacy_json or not os.path.exists(self.legacy_json):
            return
        if self.db.query('SELECT 1 FROM qq_bindings LIMIT 1'):
            return
        try:
            with open(self.legacy_json, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        players = data.get('players') if isinstance(data, dict) else None
        if isinstance(players, dict):
            for qq, rec in players.items():
                if isinstance(rec, dict):
                    self._upsert(str(qq), rec)
        backup_json(self.legacy_json)

    @staticmethod
    def _row_to_dict(row: Sequence[Any]) -> Dict[str, Any]:
        return {'game_id': str(row[1] or ''), 'bound_at': _to_float(row[2]),
                'unbound_at': _to_float(row[3]), 'nick': str(row[4] or '')}

    def _upsert(self, key: str, value: Dict[str, Any]) -> None:
        value = value if isinstance(value, dict) else {}
        self.db.execute(
            'INSERT INTO qq_bindings (qq, game_id, bound_at, unbound_at, nick, updated) '
            'VALUES (?, ?, ?, ?, ?, ?) '
            'ON CONFLICT(qq) DO UPDATE SET game_id = excluded.game_id, '
            'bound_at = excluded.bound_at, unbound_at = excluded.unbound_at, '
            'nick = excluded.nick, updated = excluded.updated',
            (str(key), str(value.get('game_id') or ''),
             _to_float(value.get('bound_at')), _to_float(value.get('unbound_at')),
             str(value.get('nick') or ''), _now()))

    # ---- 与 JsonTable 一致的接口 ----
    def load_all(self) -> Dict[str, Dict[str, Any]]:
        if self._json is not None:
            return self._json.load_all()
        out: Dict[str, Dict[str, Any]] = {}
        rows = self.db.query(
            'SELECT qq, game_id, bound_at, unbound_at, nick FROM qq_bindings')
        for row in rows:
            out[str(row[0])] = self._row_to_dict(row)
        return out

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        if self._json is not None:
            return self._json.get(key)
        rows = self.db.query(
            'SELECT qq, game_id, bound_at, unbound_at, nick FROM qq_bindings WHERE qq = ?',
            (str(key),))
        return self._row_to_dict(rows[0]) if rows else None

    def set(self, key: str, value: Dict[str, Any]) -> None:
        if self._json is not None:
            self._json.set(key, value)
            return
        self._upsert(key, value)

    def delete(self, key: str) -> None:
        if self._json is not None:
            self._json.delete(key)
            return
        self.db.execute('DELETE FROM qq_bindings WHERE qq = ?', (str(key),))


class JsonTable:
    """「每个键一行 JSON」的表（好感度）。会自动从老 JSON 文件迁移。"""

    def __init__(self, legacy_path: str, table: str = 'affinity',
                 dict_key: str = 'players'):
        self.legacy_path = legacy_path
        self.table = table
        self.dict_key = dict_key
        self.db = database_for(legacy_path)
        self._migrated = False

    def load_all(self) -> Dict[str, Dict[str, Any]]:
        self.migrate()
        out: Dict[str, Dict[str, Any]] = {}
        for key, raw in self.db.items(self.table):
            try:
                value = json.loads(raw)
            except ValueError:
                continue
            if isinstance(value, dict):
                out[key] = value
        return out

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        self.migrate()
        raw = self.db.get(self.table, key)
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def set(self, key: str, value: Dict[str, Any]) -> None:
        self.db.set(self.table, key, json.dumps(value, ensure_ascii=False))

    def delete(self, key: str) -> None:
        self.db.delete(self.table, key)

    def bulk_set(self, mapping: Dict[str, Dict[str, Any]]) -> None:
        for key, value in mapping.items():
            self.set(key, value)

    def migrate(self) -> None:
        """老 JSON → 库（只在库为空时做一次；失败下次还会重试）。"""
        if self._migrated:
            return
        try:
            self._migrate_once()
            self._migrated = True
        except Exception:  # noqa: BLE001
            self._migrated = False
            raise

    def _migrate_once(self) -> None:
        if self.db.count(self.table) > 0:
            return
        if not self.legacy_path or not os.path.exists(self.legacy_path):
            return
        try:
            with open(self.legacy_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        players = data.get(self.dict_key) if isinstance(data, dict) else None
        if isinstance(players, dict):
            for name, entry in players.items():
                if isinstance(entry, dict):
                    self.set(str(name), entry)
        backup_json(self.legacy_path)


class NamedTable:
    """「键 → 一个字符串值」的表（提示词模板 / QQ 账号）。"""

    def __init__(self, legacy_path: str, table: str, legacy_format: str = 'list'):
        #: legacy_format: list = [{name, prompt}]（模板）；dict = {uin: nickname}
        self.legacy_path = legacy_path
        self.table = table
        self.legacy_format = legacy_format
        self.db = database_for(legacy_path)
        self._migrated = False

    def load_all(self) -> Dict[str, str]:
        self.migrate()
        return {key: value for key, value in self.db.items(self.table)}

    def get(self, key: str) -> Optional[str]:
        self.migrate()
        return self.db.get(self.table, key)

    def set(self, key: str, value: str) -> None:
        self.db.set(self.table, key, value or '')

    def delete(self, key: str) -> None:
        self.db.delete(self.table, key)

    def replace_all(self, mapping: Dict[str, str]) -> None:
        self.migrate()          # 先把老 JSON 迁进来（并备份），再整体替换
        self.db.clear(self.table)
        for key, value in mapping.items():
            self.set(key, value)

    def migrate(self) -> None:
        if self._migrated:
            return
        try:
            self._migrate_once()
            self._migrated = True
        except Exception:  # noqa: BLE001
            self._migrated = False
            raise

    def _migrate_once(self) -> None:
        if self.db.count(self.table) > 0:
            return
        if not self.legacy_path or not os.path.exists(self.legacy_path):
            return
        try:
            with open(self.legacy_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if self.legacy_format == 'dict' and isinstance(data, dict):
            for key, value in data.items():
                self.set(str(key), '' if value is None else str(value))
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get('name'):
                    self.set(str(item['name']), str(item.get('prompt') or ''))
        backup_json(self.legacy_path)


class KeyValueStore:
    """kv 表里某个键的 JSON 值（写书进度等）。"""

    def __init__(self, legacy_path: str, key: str):
        self.legacy_path = legacy_path
        self.key = key
        self.db = database_for(legacy_path)
        self._migrated = False

    def get(self) -> Optional[Dict[str, Any]]:
        self.migrate()
        raw = self.db.get('kv', self.key)
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def set(self, value: Dict[str, Any]) -> None:
        self.db.set('kv', self.key, json.dumps(value, ensure_ascii=False))

    def delete(self) -> None:
        self.db.delete('kv', self.key)

    def migrate(self) -> None:
        if self._migrated:
            return
        try:
            self._migrate_once()
            self._migrated = True
        except Exception:  # noqa: BLE001
            self._migrated = False
            raise

    def _migrate_once(self) -> None:
        if self.db.get('kv', self.key) is not None:
            return
        if not self.legacy_path or not os.path.exists(self.legacy_path):
            return
        try:
            with open(self.legacy_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data:
            self.set(data)
        backup_json(self.legacy_path)
