# -*- coding: utf-8 -*-
"""本地 SQLite / 网络 MySQL 的统一连接层。

默认仍是本地 SQLite（行为与旧版完全一致）；在「设置 → 存储」里切到 MySQL 后，
三个数据模块会连到同一个 MySQL 库，表名加前缀区分：

| 本地文件 | MySQL 表前缀 | 表 |
| --- | --- | --- |
| data.db | ``data_`` | kv / affinity / prompt_templates / qq_accounts / meta |
| daily.db | ``daily_`` | meta / checkin / lucky / checkin_rewards / player_stats |
| quiz.db | ``quiz_`` | questions / records / ask_counts |

为尽量少改各模块的 SQL：

- 连接对象对外就是「``execute`` / ``executemany`` / ``executescript`` /
  ``commit`` / ``close``」这一小撮 sqlite3 常用接口；
- 写的是 SQLite 方言，连 MySQL 前自动翻译（``?`` → ``%s``、
  ``INSERT OR REPLACE`` → ``REPLACE``、``ON CONFLICT … DO UPDATE`` →
  ``ON DUPLICATE KEY UPDATE … VALUES()``、``AUTOINCREMENT`` → ``AUTO_INCREMENT``、
  ``TEXT`` 主键/带默认 → ``VARCHAR(255)``、``REAL`` → ``DOUBLE`` 等）；
- 建表后按 DDL 里的列定义补齐缺失列（MySQL 查 information_schema，SQLite 查
  ``PRAGMA table_info``），满足「连上就自动建表和列」；
- 第一次连上 MySQL 且远端表为空时，把本地同名库的数据整表搬一次
  （``aafm_import_state`` 记标记，失败下次重试）。

MySQL 依赖纯 Python 的 ``pymysql``（requirements.txt 里已列）。
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: 每个数据模块的本地文件 → 表前缀（顺序即导入顺序）
PREFIX_DATA = 'data_'
PREFIX_DAILY = 'daily_'
PREFIX_QUIZ = 'quiz_'

IMPORT_STATE_TABLE = 'aafm_import_state'

_SPEC: Any = None
_SPEC_LOCK = threading.Lock()


class ClosedError(sqlite3.ProgrammingError):
    """连接已关闭。继承 sqlite3.ProgrammingError，老调用方的 except 仍能接住。"""


# ----------------------------------------------------------------------
# 配置
# ----------------------------------------------------------------------
def configure(spec: Any) -> None:
    """注册存储配置（AppConfig.storage）；传 None 恢复本地默认。"""
    global _SPEC
    with _SPEC_LOCK:
        _SPEC = spec


def current_spec() -> Any:
    return _SPEC


def is_remote() -> bool:
    spec = _SPEC
    return bool(spec is not None and str(getattr(spec, 'mode', 'local')).lower() == 'mysql')


def mode() -> str:
    return 'mysql' if is_remote() else 'local'


def real_table(table: str, prefix: str = '') -> str:
    return (prefix or '') + str(table)


# ----------------------------------------------------------------------
# 连接
# ----------------------------------------------------------------------
def connect(path: str, prefix: str = '', tables: Sequence[str] = (),
            timeout: float = 15) -> Any:
    """按当前配置返回连接：本地 sqlite3.Connection 或 MySQLConnection。"""
    if is_remote():
        return MySQLConnection(_SPEC, prefix, tables, timeout=timeout)
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=timeout)
    conn.row_factory = sqlite3.Row
    return conn


def probe(spec: Any) -> None:
    """连一次 MySQL 并 ``SELECT 1``（库不存在会顺手建）；失败抛异常。"""
    conn = MySQLConnection(spec, '', ())
    try:
        conn.execute('SELECT 1').fetchone()
    finally:
        conn.close()


def ensure_schema(conn: Any, statements: Iterable[str], prefix: str = '',
                  tables: Sequence[str] = ()) -> None:
    """建表 + 补齐缺失列（两种后端都支持）。"""
    for sql in statements:
        try:
            conn.execute(sql)
        except Exception as exc:  # noqa: BLE001
            # MySQL 没有 CREATE INDEX IF NOT EXISTS：索引已存在时直接跳过
            if re.match(r'(?i)^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\b', str(sql or '')) \
                    and _is_duplicate_index(exc):
                continue
            raise
    sync_columns(conn, statements, prefix, tables)
    conn.commit()


def _is_duplicate_index(exc: Exception) -> bool:
    code = getattr(exc, 'args', (None,))[0] if getattr(exc, 'args', None) else None
    return code == 1061 or 'Duplicate key name' in str(exc)


def sync_columns(conn: Any, statements: Iterable[str], prefix: str = '',
                 tables: Sequence[str] = ()) -> None:
    """DDL 里有、实际表里没有的列，用 ALTER TABLE ADD COLUMN 补上。"""
    mysql = getattr(conn, 'dialect', 'sqlite') == 'mysql'
    for sql in statements:
        parsed = parse_create_table(sql)
        if not parsed:
            continue
        table, columns = parsed
        real = real_table(table, prefix)
        try:
            existing = _existing_columns(conn, real)
        except Exception:  # noqa: BLE001
            continue
        for name, definition in columns:
            if name in existing:
                continue
            safe_def = _alter_column_def(definition, mysql=mysql)
            try:
                conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (real, name, safe_def))
            except Exception:  # noqa: BLE001
                # 列已存在 / 并行启动抢建：忽略即可
                continue
    conn.commit()


def parse_create_table(sql: str) -> Optional[Tuple[str, List[Tuple[str, str]]]]:
    """从 CREATE TABLE 语句里解析 (表名, [(列名, 列定义)])；非建表语句返回 None。"""
    m = re.match(r'(?is)^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?'
                 r'[`"\[]?([A-Za-z_][\w]*)[`"\]]?\s*\((.*)\)\s*;?\s*$', str(sql or ''))
    if not m:
        return None
    table, body = m.group(1), m.group(2)
    out: List[Tuple[str, str]] = []
    for part in _split_columns(body):
        text = part.strip().rstrip(',')
        if not text or _is_constraint(text):
            continue
        name = text.split(None, 1)[0].strip('`"[]')
        out.append((name, text))
    return table, out


def _is_constraint(text: str) -> bool:
    """判断一行是表级约束（而不是列定义）；列名恰好叫 key 时不能误判。"""
    stripped = str(text or '').strip()
    if re.match(r'(?i)^(PRIMARY\s+KEY|UNIQUE|KEY|INDEX)\s*\(', stripped):
        return True
    if re.match(r'(?i)^(KEY|INDEX)\s+\w+\s*\(', stripped):
        return True
    if re.match(r'(?i)^(CONSTRAINT|FOREIGN)\b', stripped):
        return True
    if re.match(r'(?i)^CHECK\s*\(', stripped):
        return True
    return False


def _split_columns(body: str) -> List[str]:
    """按顶层逗号切开列定义（忽略 DECIMAL(10,2) / CHECK(...) 里的逗号）。"""
    parts: List[str] = []
    depth = 0
    quote = ''
    buf: List[str] = []
    for ch in body:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = ''
            continue
        if ch in ('"', "'", '`'):
            quote = ch
            buf.append(ch)
            continue
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        if ch == ',' and depth == 0:
            parts.append(''.join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append(''.join(buf))
    return parts


def _existing_columns(conn: Any, table: str) -> set:
    if getattr(conn, 'dialect', 'sqlite') == 'mysql':
        rows = conn.execute(
            'SELECT COLUMN_NAME FROM information_schema.COLUMNS '
            'WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=?', (table,)).fetchall()
        out = set()
        for row in rows:
            name = _cell(row, 0)
            if name is None and hasattr(row, 'keys'):
                # DictCursor 返回 dict：按列名取值
                for key in row.keys():
                    if str(key).lower() == 'column_name':
                        name = row[key]
                        break
            if name is not None:
                out.add(str(name))
        return out
    rows = conn.execute('PRAGMA table_info(%s)' % table).fetchall()
    return {str(_cell(r, 1)) for r in rows}


def _cell(row: Any, index: int) -> Any:
    try:
        return row[index]
    except Exception:  # noqa: BLE001
        return None


def _alter_column_def(definition: str, mysql: bool) -> str:
    """给已有表补列时的列定义：去掉主键/自增，NOT NULL 没默认值就放宽。"""
    text = str(definition or '').strip()
    name, _, rest = text.partition(' ')
    rest = re.sub(r'(?is)\bPRIMARY\s+KEY\b', '', rest)
    rest = re.sub(r'(?is)\bAUTOINCREMENT\b', '', rest)
    if 'NOT NULL' in rest.upper() and 'DEFAULT' not in rest.upper():
        rest = re.sub(r'(?is)\bNOT\s+NULL\b', '', rest)
    rest = re.sub(r'(?is)\s+', ' ', rest).strip()
    if mysql:
        rest = rewrite_column_types(rest)
    return rest or 'TEXT'


# ----------------------------------------------------------------------
# MySQL 方言翻译
# ----------------------------------------------------------------------
_ON_CONFLICT_UPDATE = re.compile(
    r'(?is)\bON\s+CONFLICT\s*\(([^)]*)\)\s+DO\s+UPDATE\s+SET\s+(.+)$')
_ON_CONFLICT_NOTHING = re.compile(
    r'(?is)\bON\s+CONFLICT\s*\(([^)]*)\)\s+DO\s+NOTHING\b')
_EXCLUDED = re.compile(r'(?i)\bexcluded\s*\.\s*([A-Za-z_]\w*)')
_KEYWORD_TABLE = re.compile(r'(?i)\b(FROM|INTO|UPDATE|JOIN|TABLE|ON)\s+`?([A-Za-z_]\w*)`?')


def translate(sql: str, prefix: str = '', tables: Sequence[str] = ()) -> str:
    """SQLite 方言 → MySQL 方言（含表名前缀）。"""
    text = str(sql or '').strip()
    if not text:
        return ''
    if re.match(r'(?i)^PRAGMA\b', text):
        return ''
    text = re.sub(r'(?is)^BEGIN\s+IMMEDIATE\b', 'START TRANSACTION', text)
    text = re.sub(r'(?i)\bINSERT\s+OR\s+REPLACE\s+INTO\b', 'REPLACE INTO', text)
    text = re.sub(r'(?i)\bINSERT\s+OR\s+IGNORE\s+INTO\b', 'INSERT IGNORE INTO', text)
    text = re.sub(r'(?i)\b(CREATE\s+(?:UNIQUE\s+)?INDEX)\s+IF\s+NOT\s+EXISTS\b', r'\1', text)
    text = re.sub(r'(?i)\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b',
                  'BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY', text)
    text = re.sub(r'(?i)\bREAL\b', 'DOUBLE', text)
    text = _translate_on_conflict(text)
    if re.match(r'(?is)^\s*CREATE\s+TABLE\b', text):
        text = _rewrite_create_table(text)
    elif re.match(r'(?is)^\s*ALTER\s+TABLE\b', text):
        text = re.sub(r'(?is)(\bADD\s+(?:COLUMN\s+)?)(.+)$',
                      lambda m: m.group(1) + rewrite_column_types(m.group(2)), text)
    text = _apply_prefix(text, prefix, tables)
    text = _quote_reserved(text)
    return text.replace('?', '%s')


#: MySQL 里 KEY 是保留字（PRIMARY KEY / FOREIGN KEY / DUPLICATE KEY 除外）
_KEY_COLUMN = re.compile(
    r'(?i)(?<!\bPRIMARY\s)(?<!\bFOREIGN\s)(?<!\bUNIQUE\s)(?<!\bDUPLICATE\s)\bkey\b(?!\s*\()')


def _quote_reserved(text: str) -> str:
    return _KEY_COLUMN.sub('`key`', text)


def _translate_on_conflict(text: str) -> str:
    m = _ON_CONFLICT_UPDATE.search(text)
    if m:
        sets = _EXCLUDED.sub(lambda mm: 'VALUES(%s)' % mm.group(1), m.group(2))
        return text[:m.start()] + 'ON DUPLICATE KEY UPDATE ' + sets
    m = _ON_CONFLICT_NOTHING.search(text)
    if m:
        col = m.group(1).split(',')[0].strip().strip('`"[]')
        return text[:m.start()] + 'ON DUPLICATE KEY UPDATE %s=%s' % (col, col)
    return text


def rewrite_column_types(definition: str) -> str:
    """把 SQLite 列定义里的 TEXT/REAL 换成 MySQL 能建索引、能带默认值的类型。"""
    text = str(definition or '')
    upper = text.upper()
    if 'TEXT' in upper:
        replacement = 'VARCHAR(255)' if ('PRIMARY KEY' in upper or 'DEFAULT' in upper) else 'LONGTEXT'
        text = re.sub(r'(?i)\bTEXT\b', replacement, text)
    text = re.sub(r'(?i)\bREAL\b', 'DOUBLE', text)
    text = re.sub(r'(?i)\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b',
                  'BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY', text)
    return text


def _rewrite_create_table(text: str) -> str:
    m = re.match(r'(?is)^(\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`"]?\w+[`"]?\s*)'
                 r'\((.*)\)(\s*[^)]*)$', text)
    if not m:
        return text
    head, body, tail = m.group(1), m.group(2), m.group(3)
    cols = []
    for part in _split_columns(body):
        stripped = part.strip()
        if not stripped:
            continue
        if _is_constraint(stripped):
            cols.append(stripped)
        else:
            cols.append(rewrite_column_types(stripped))
    return head + '(' + ','.join(cols) + ')' + tail


def _apply_prefix(sql: str, prefix: str, tables: Sequence[str]) -> str:
    if not prefix or not tables:
        return sql
    known = {str(t).lower(): str(t) for t in tables}

    def repl(m):
        kw, name = m.group(1), m.group(2)
        key = name.lower()
        if key in known:
            return '%s %s%s' % (kw, prefix, known[key])
        return m.group(0)

    # CREATE / ALTER / DROP TABLE 后面的表名（可能隔着 IF [NOT] EXISTS）
    sql = re.sub(
        r'(?i)\b(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?|ALTER\s+TABLE\s+|'
        r'DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?)(`?)([A-Za-z_]\w*)\2',
        lambda m: m.group(1) + (prefix + known[m.group(3).lower()] if m.group(3).lower() in known
                                else m.group(3)),
        sql)
    # 其余语句里的 FROM / INTO / UPDATE / JOIN / ON 后面的表名
    sql = _KEYWORD_TABLE.sub(repl, sql)
    return sql


# ----------------------------------------------------------------------
# MySQL 连接
# ----------------------------------------------------------------------
class Row:
    """同时支持 ``row[0]`` 和 ``row['col']``（对齐 sqlite3.Row 的用法）。"""

    __slots__ = ('_cols', '_vals', '_map')

    def __init__(self, cols: Sequence[str], vals: Sequence[Any]):
        self._cols = list(cols)
        self._vals = tuple(vals)
        self._map = {str(c).lower(): i for i, c in enumerate(self._cols)}

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._vals[key]
        index = self._map.get(str(key).lower())
        if index is None:
            raise KeyError(key)
        return self._vals[index]

    def __iter__(self):
        return iter(self._vals)

    def __len__(self) -> int:
        return len(self._vals)

    def keys(self) -> List[str]:
        return list(self._cols)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __repr__(self) -> str:
        return 'Row(%r)' % (dict(zip(self._cols, self._vals)),)


class Cursor:
    """pymysql.Cursor 的薄包装：fetchone/fetchall 返回 Row，其余属性透传。

    传了 ``owner`` 时，``execute`` 会走连接层的方言翻译；这样各模块沿用
    ``cur = conn.cursor(); cur.execute(...); cur.lastrowid`` 的老写法也能跑。
    """

    def __init__(self, cur: Any, owner: Optional['MySQLConnection'] = None):
        self._cur = cur
        self._owner = owner

    def execute(self, sql: str, params: Iterable[Any] = ()):
        if self._owner is not None:
            self._cur = self._owner._run(sql, params)
        else:
            self._cur.execute(sql, tuple(params or ()))
        return self

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]):
        if self._owner is not None:
            self._cur = self._owner._run_many(sql, seq)
        else:
            self._cur.executemany(sql, [tuple(row) for row in seq])
        return self

    @property
    def lastrowid(self):
        if self._cur is None:
            return 0
        return getattr(self._cur, 'lastrowid', 0) or 0

    @property
    def rowcount(self) -> int:
        if self._cur is None:
            return 0
        return int(getattr(self._cur, 'rowcount', 0) or 0)

    @property
    def description(self):
        return getattr(self._cur, 'description', None)

    def _wrap(self, row):
        if row is None:
            return None
        if isinstance(row, Row):
            return row
        if isinstance(row, dict):
            return Row(list(row.keys()), list(row.values()))
        return Row([d[0] for d in (self.description or ())], row)

    def fetchone(self):
        if self._cur is None:
            return None
        return self._wrap(self._cur.fetchone())

    def fetchall(self):
        if self._cur is None:
            return []
        return [self._wrap(row) for row in self._cur.fetchall()]

    def close(self) -> None:
        cur, self._cur = self._cur, None
        if cur is not None:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass

    def __iter__(self):
        return iter(self.fetchall())


class MySQLConnection:
    """一个 MySQL 连接；对外模拟 sqlite3.Connection 的常用接口。"""

    dialect = 'mysql'

    def __init__(self, spec: Any, prefix: str = '', tables: Sequence[str] = (),
                 timeout: float = 15):
        try:
            import pymysql  # noqa: F401  - 只有 MySQL 模式才需要
        except ImportError as exc:  # pragma: no cover - 打包环境才有
            raise RuntimeError('MySQL 存储需要 pymysql：请先执行 pip install pymysql') from exc
        self.spec = spec
        self.prefix = str(prefix or '')
        self.tables = [str(t) for t in (tables or ())]
        self.host = str(getattr(spec, 'mysqlHost', '127.0.0.1') or '127.0.0.1').strip()
        self.port = int(getattr(spec, 'mysqlPort', 3306) or 3306)
        self.user = str(getattr(spec, 'mysqlUser', '') or '').strip()
        self.password = str(getattr(spec, 'mysqlPassword', '') or '')
        self.database = _safe_ident(getattr(spec, 'mysqlDatabase', 'aafm') or 'aafm')
        self.charset = _safe_charset(getattr(spec, 'mysqlCharset', 'utf8mb4') or 'utf8mb4')
        self.timeout = max(2, int(getattr(spec, 'mysqlTimeoutSeconds', 8) or timeout or 8))
        self._lock = threading.RLock()
        self._conn = self._open(create=bool(getattr(spec, 'mysqlAutoCreateDatabase', True)))

    # -- 连接 ---------------------------------------------------------
    def _open(self, create: bool = False) -> Any:
        import pymysql
        from pymysql.cursors import DictCursor
        kwargs = dict(host=self.host, port=self.port, user=self.user,
                      password=self.password, charset=self.charset,
                      cursorclass=DictCursor, autocommit=False,
                      connect_timeout=self.timeout, read_timeout=self.timeout,
                      write_timeout=self.timeout)
        try:
            return pymysql.connect(database=self.database, **kwargs)
        except pymysql.err.OperationalError as exc:
            code = exc.args[0] if getattr(exc, 'args', None) else 0
            if not create or code != 1049:
                raise
            # 库不存在：先建库再连
            boot = pymysql.connect(**kwargs)
            try:
                with boot.cursor() as cur:
                    cur.execute('CREATE DATABASE IF NOT EXISTS `%s` '
                                'DEFAULT CHARACTER SET %s' % (self.database, self.charset))
                boot.commit()
            finally:
                boot.close()
            return pymysql.connect(database=self.database, **kwargs)

    # -- sqlite3 兼容接口 ---------------------------------------------
    def _run(self, sql: str, params: Iterable[Any] = ()):
        with self._lock:
            if self._conn is None:
                raise ClosedError('database is closed')
            text = translate(sql, self.prefix, self.tables)
            if not text:
                return None
            cur = self._conn.cursor()
            cur.execute(text, tuple(params or ()))
            return cur

    def _run_many(self, sql: str, seq: Iterable[Sequence[Any]]):
        with self._lock:
            if self._conn is None:
                raise ClosedError('database is closed')
            text = translate(sql, self.prefix, self.tables)
            if not text:
                return None
            cur = self._conn.cursor()
            cur.executemany(text, [tuple(row) for row in seq])
            return cur

    def execute(self, sql: str, params: Iterable[Any] = ()) -> Cursor:
        return Cursor(self._run(sql, params))

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> Cursor:
        return Cursor(self._run_many(sql, seq))

    def cursor(self) -> Cursor:
        if self._conn is None:
            raise ClosedError('database is closed')
        return Cursor(None, owner=self)

    def executescript(self, script: str) -> None:
        for statement in str(script or '').split(';'):
            if statement.strip():
                self.execute(statement)

    def commit(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.commit()

    def rollback(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.rollback()

    def close(self) -> None:
        with self._lock:
            conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    @property
    def closed(self) -> bool:
        return self._conn is None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def _safe_ident(value: Any) -> str:
    text = str(value or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', text):
        raise ValueError('非法的数据库名：%r（只允许字母、数字、下划线）' % value)
    return text


def _safe_charset(value: Any) -> str:
    text = str(value or '').strip() or 'utf8mb4'
    if not re.fullmatch(r'[A-Za-z0-9_]{1,32}', text):
        raise ValueError('非法的字符集：%r' % value)
    return text


# ----------------------------------------------------------------------
# 本地 → MySQL 一次性导入
# ----------------------------------------------------------------------
def import_from_sqlite(conn: Any, sqlite_path: str, tables: Sequence[str],
                       prefix: str, scope: str) -> int:
    """远端表为空时，把本地同结构 SQLite 表整表搬一次；返回搬运行数。"""
    if getattr(conn, 'dialect', 'sqlite') != 'mysql':
        return 0
    if not sqlite_path or not os.path.exists(sqlite_path):
        return 0
    try:
        if _import_done(conn, scope):
            return 0
    except Exception:  # noqa: BLE001
        return 0
    total = 0
    source = None
    try:
        source = sqlite3.connect(sqlite_path)
        source.row_factory = sqlite3.Row
        for table in tables:
            real = real_table(table, prefix)
            try:
                rows = source.execute('SELECT * FROM %s' % table).fetchall()
            except sqlite3.Error:
                continue
            if not rows:
                continue
            if int(conn.execute('SELECT COUNT(*) FROM %s' % real).fetchone()[0] or 0) > 0:
                continue
            cols = [str(d[1]) for d in source.execute('PRAGMA table_info(%s)' % table).fetchall()]
            if not cols:
                continue
            sql = 'INSERT INTO %s(%s) VALUES(%s)' % (
                real, ', '.join('`%s`' % c for c in cols), ', '.join(['?'] * len(cols)))
            conn.executemany(sql, [tuple(row) for row in rows])
            total += len(rows)
        conn.commit()
        _mark_import(conn, scope, total)
        return total
    except Exception as exc:  # noqa: BLE001
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        print('[mcai] 导入本地数据到 MySQL 失败（下次启动会重试）：%s' % exc)
        return 0
    finally:
        if source is not None:
            try:
                source.close()
            except Exception:  # noqa: BLE001
                pass


def _ensure_import_table(conn: Any) -> None:
    conn.execute('CREATE TABLE IF NOT EXISTS %s ('
                 'scope VARCHAR(64) PRIMARY KEY, n_rows DOUBLE NOT NULL DEFAULT 0, '
                 'done_at DOUBLE NOT NULL DEFAULT 0)' % IMPORT_STATE_TABLE)
    conn.commit()


def _import_done(conn: Any, scope: str) -> bool:
    _ensure_import_table(conn)
    row = conn.execute('SELECT n_rows FROM %s WHERE scope=?' % IMPORT_STATE_TABLE,
                       (scope,)).fetchone()
    return row is not None


def _mark_import(conn: Any, scope: str, rows: int) -> None:
    _ensure_import_table(conn)
    conn.execute('INSERT INTO %s(scope, n_rows, done_at) VALUES(?, ?, ?) '
                 'ON CONFLICT(scope) DO UPDATE SET n_rows=excluded.n_rows, '
                 'done_at=excluded.done_at' % IMPORT_STATE_TABLE,
                 (scope, float(rows), time.time()))
    conn.commit()
