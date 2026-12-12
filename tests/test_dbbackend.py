# -*- coding: utf-8 -*-
"""dbbackend（本地 SQLite / 网络 MySQL 连接层）测试。

不连真实 MySQL：注入一个假的 pymysql 模块，只验证「翻译出什么 SQL、
按什么顺序建表补列、什么时候导入本地数据」。
"""
import os
import sqlite3
import sys
import tempfile
import types
import unittest

from aafm_py import dbbackend
from aafm_py.config import StorageConfig


# ----------------------------------------------------------------------
# 假 pymysql
# ----------------------------------------------------------------------
class FakeOperationalError(Exception):
    pass


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []
        self.lastrowid = 0
        self.rowcount = 0
        self.description = None

    def execute(self, sql, params=()):
        text = str(sql)
        self.conn.queries.append((text, tuple(params or ())))
        low = text.strip().lower()
        self._rows = []
        self.description = None
        self.rowcount = 0
        if 'information_schema.columns' in low:
            self._rows = [{'COLUMN_NAME': name} for name in self.conn.existing_columns]
            self.description = [('COLUMN_NAME',)]
        elif low.startswith('select count(*)'):
            self._rows = [{'c': self.conn.count_rows}]
            self.description = [('c',)]
        elif low.startswith('select n_rows'):
            self._rows = []
            self.description = [('n_rows',)]
        elif low.startswith('select 1'):
            self._rows = [{'1': 1}]
            self.description = [('1',)]
        elif low.startswith('select'):
            self._rows = [{'value': 'x'}]
            self.description = [('value',)]
        elif low.startswith('create database'):
            self.conn.state['db_created'] = True
            self.rowcount = 1
        else:
            self.rowcount = 1
        return self.rowcount

    def executemany(self, sql, seq):
        rows = [tuple(r) for r in seq]
        self.conn.queries.append(('MANY ' + str(sql), rows))
        self.rowcount = len(rows)
        return self.rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


class FakeConnection:
    def __init__(self, state):
        self.state = state
        self.queries = []
        self.existing_columns = set(state.get('existing_columns') or ())
        self.count_rows = 0
        self.commits = 0
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def install_fake_pymysql(state):
    module = types.ModuleType('pymysql')
    errors = types.ModuleType('pymysql.err')
    errors.OperationalError = FakeOperationalError
    cursors = types.ModuleType('pymysql.cursors')
    cursors.DictCursor = object

    def connect(**kwargs):
        if 'database' in kwargs and state.get('fail_1049') and not state.get('db_created'):
            raise FakeOperationalError(1049, 'Unknown database')
        conn = FakeConnection(state)
        state.setdefault('connections', []).append(conn)
        return conn

    module.connect = connect
    module.err = errors
    module.cursors = cursors
    sys.modules['pymysql'] = module
    sys.modules['pymysql.err'] = errors
    sys.modules['pymysql.cursors'] = cursors
    return module


class FakePymysqlCase(unittest.TestCase):
    def setUp(self):
        self.state = {'existing_columns': set(), 'fail_1049': False}
        install_fake_pymysql(self.state)
        dbbackend.configure(None)
        self.addCleanup(dbbackend.configure, None)
        dbbackend.configure(self.mysql())

    def mysql(self, **overrides):
        spec = StorageConfig()
        spec.mode = 'mysql'
        spec.mysqlDatabase = 'aafm_test'
        for key, value in overrides.items():
            setattr(spec, key, value)
        return spec

    def last_conn(self):
        return self.state['connections'][-1]

    @staticmethod
    def raw(conn):
        """MySQLConnection 内部的假连接（记录 SQL 的地方）。"""
        return getattr(conn, '_conn', conn)

    def sqls(self, conn=None):
        return [sql for sql, _ in self.raw(conn or self.last_conn()).queries]


# ----------------------------------------------------------------------
# 方言翻译
# ----------------------------------------------------------------------
class TranslateTests(unittest.TestCase):
    def test_prefix_and_params(self):
        sql = dbbackend.translate('SELECT value FROM kv WHERE key=?', 'data_', ['kv'])
        self.assertIn('data_kv', sql)
        self.assertNotIn('data_data_', sql)
        self.assertNotIn('?', sql)
        self.assertIn('%s', sql)

    def test_insert_or_replace(self):
        sql = dbbackend.translate('INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)',
                                  'data_', ['kv'])
        self.assertTrue(sql.startswith('REPLACE INTO data_kv'))
        self.assertIn('`key`', sql)

    def test_on_conflict_update(self):
        sql = dbbackend.translate(
            'INSERT INTO kv(key, value) VALUES(?, ?) '
            'ON CONFLICT(key) DO UPDATE SET value=excluded.value', 'data_', ['kv'])
        self.assertIn('ON DUPLICATE KEY UPDATE value=VALUES(value)', sql)

    def test_on_conflict_nothing(self):
        sql = dbbackend.translate('INSERT INTO affinity(player, score) VALUES(?, ?) '
                                  'ON CONFLICT(player) DO NOTHING', 'data_', ['affinity'])
        self.assertIn('ON DUPLICATE KEY UPDATE player=player', sql)

    def test_text_primary_key_becomes_varchar(self):
        sql = dbbackend.translate(
            'CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT)', 'data_', ['kv'])
        self.assertIn('`key` VARCHAR(255)', sql)
        self.assertIn('value LONGTEXT', sql)
        self.assertNotIn('AUTOINCREMENT', sql)

    def test_text_default_becomes_varchar(self):
        sql = dbbackend.translate(
            "CREATE TABLE t(name TEXT NOT NULL DEFAULT '', n REAL)", '', [])
        self.assertIn("name VARCHAR(255) NOT NULL DEFAULT ''", sql)
        self.assertIn('n DOUBLE', sql)

    def test_autoincrement_and_pragma(self):
        sql = dbbackend.translate(
            'CREATE TABLE records(id INTEGER PRIMARY KEY AUTOINCREMENT, player TEXT)', '', [])
        self.assertIn('id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY', sql)
        self.assertEqual(dbbackend.translate('PRAGMA table_info(kv)', 'data_', ['kv']), '')

    def test_begin_immediate_and_index(self):
        self.assertEqual(dbbackend.translate('BEGIN IMMEDIATE', '', []), 'START TRANSACTION')
        sql = dbbackend.translate('CREATE INDEX IF NOT EXISTS idx_records_player '
                                  'ON records(player)', 'quiz_', ['records'])
        self.assertEqual(sql, 'CREATE INDEX idx_records_player ON quiz_records(player)')

    def test_create_table_like_keeps_prefix(self):
        # 轮转时 dailydb 自己拼好真实表名，翻译层不应再插一次前缀
        sql = dbbackend.translate('CREATE TABLE IF NOT EXISTS daily_checkin_bak_1 '
                                  'LIKE daily_checkin', 'daily_', ['checkin'])
        self.assertIn('daily_checkin_bak_1 LIKE daily_checkin', sql)
        self.assertNotIn('daily_daily_', sql)


class ParseTests(unittest.TestCase):
    def test_parse_columns_and_skip_constraints(self):
        parsed = dbbackend.parse_create_table(
            'CREATE TABLE IF NOT EXISTS quiz_records(id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'player TEXT, `key` TEXT, PRIMARY KEY(player))')
        self.assertIsNotNone(parsed)
        table, columns = parsed
        self.assertEqual(table, 'quiz_records')
        names = [name for name, _ in columns]
        self.assertEqual(names, ['id', 'player', 'key'])

    def test_non_create_returns_none(self):
        self.assertIsNone(dbbackend.parse_create_table('CREATE INDEX i ON t(c)'))
        self.assertIsNone(dbbackend.parse_create_table('SELECT 1'))


# ----------------------------------------------------------------------
# 建表 / 补列
# ----------------------------------------------------------------------
class SchemaTests(FakePymysqlCase):
    def test_ensure_schema_creates_prefixed_tables(self):
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        dbbackend.ensure_schema(conn, ['CREATE TABLE IF NOT EXISTS kv('
                                       'key TEXT PRIMARY KEY, value TEXT)'], 'data_', ['kv'])
        sqls = self.sqls(conn)
        self.assertTrue(any(s.startswith('CREATE TABLE') and 'data_kv' in s for s in sqls))
        self.assertGreater(self.raw(conn).commits, 0)

    def test_sync_columns_adds_missing_only(self):
        self.state['existing_columns'] = {'key', 'value'}
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        dbbackend.sync_columns(conn, ['CREATE TABLE IF NOT EXISTS kv('
                                      'key TEXT PRIMARY KEY, value TEXT, extra TEXT)'],
                               'data_', ['kv'])
        alters = [s for s in self.sqls(conn) if s.startswith('ALTER TABLE')]
        self.assertEqual(len(alters), 1)
        self.assertIn('data_kv ADD COLUMN extra', alters[0])

    def test_sync_columns_noop_when_all_present(self):
        self.state['existing_columns'] = {'key', 'value'}
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        dbbackend.sync_columns(conn, ['CREATE TABLE IF NOT EXISTS kv('
                                      'key TEXT PRIMARY KEY, value TEXT)'], 'data_', ['kv'])
        self.assertEqual([s for s in self.sqls(conn) if s.startswith('ALTER TABLE')], [])


# ----------------------------------------------------------------------
# 连接 / 查询包装
# ----------------------------------------------------------------------
class ConnectionTests(FakePymysqlCase):
    def test_default_is_local(self):
        dbbackend.configure(None)
        self.assertFalse(dbbackend.is_remote())
        self.assertEqual(dbbackend.mode(), 'local')

    def test_configure_mysql(self):
        dbbackend.configure(self.mysql())
        self.assertTrue(dbbackend.is_remote())
        self.assertEqual(dbbackend.mode(), 'mysql')

    def test_auto_create_database_on_1049(self):
        self.state['fail_1049'] = True
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        self.assertTrue(self.state['db_created'])
        all_sqls = [s for c in self.state['connections'] for s in self.sqls(c)]
        self.assertTrue(any(s.startswith('CREATE DATABASE') for s in all_sqls))
        self.assertEqual(len(self.state['connections']), 2)

    def test_row_supports_index_and_name(self):
        row = dbbackend.Row(['key', 'Value'], ('a', 'b'))
        self.assertEqual(row[0], 'a')
        self.assertEqual(row['value'], 'b')
        self.assertEqual(row.get('nope', 'x'), 'x')
        self.assertEqual(list(row), ['a', 'b'])

    def test_cursor_execute_translates(self):
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        cur = conn.cursor()
        cur.execute('SELECT value FROM kv WHERE key=?', ('a',))
        conn.commit()
        sql, params = self.last_conn().queries[-1]
        self.assertIn('data_kv', sql)
        self.assertIn('%s', sql)
        self.assertEqual(params, ('a',))
        row = cur.fetchone()
        self.assertEqual(row['value'], 'x')

    def test_closed_connection_raises(self):
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        conn.close()
        with self.assertRaises(dbbackend.ClosedError):
            conn.execute('SELECT 1')


# ----------------------------------------------------------------------
# 本地 → MySQL 导入
# ----------------------------------------------------------------------
class ImportTests(FakePymysqlCase):
    def _make_sqlite(self, rows):
        path = os.path.join(tempfile.mkdtemp(), 'data.db')
        conn = sqlite3.connect(path)
        conn.execute('CREATE TABLE kv(key TEXT PRIMARY KEY, value TEXT)')
        conn.executemany('INSERT INTO kv(key, value) VALUES(?, ?)', rows)
        conn.commit()
        conn.close()
        return path

    def test_import_rows_and_mark_state(self):
        path = self._make_sqlite([('a', '1'), ('b', '2')])
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        moved = dbbackend.import_from_sqlite(conn, path, ['kv'], 'data_', 'data')
        self.assertEqual(moved, 2)
        many = [q for q in self.raw(conn).queries if q[0].startswith('MANY')]
        self.assertEqual(len(many), 1)
        self.assertIn('data_kv', many[0][0])
        self.assertEqual(len(many[0][1]), 2)
        self.assertTrue(any('aafm_import_state' in s for s in self.sqls(conn)))

    def test_import_skipped_when_remote_has_rows(self):
        path = self._make_sqlite([('a', '1')])
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        self.raw(conn).count_rows = 5
        self.assertEqual(dbbackend.import_from_sqlite(conn, path, ['kv'], 'data_', 'data'), 0)
        self.assertEqual([q for q in self.raw(conn).queries if q[0].startswith('MANY')], [])

    def test_import_missing_file_is_noop(self):
        conn = dbbackend.connect('', 'data_', ['kv'], timeout=5)
        self.assertEqual(dbbackend.import_from_sqlite(conn, 'no-such-file.db', ['kv'],
                                                     'data_', 'data'), 0)

    def test_import_noop_on_local_backend(self):
        path = self._make_sqlite([('a', '1')])
        conn = sqlite3.connect(path)
        try:
            self.assertEqual(dbbackend.import_from_sqlite(conn, path, ['kv'], 'data_', 'data'), 0)
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
