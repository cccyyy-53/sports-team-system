# -*- coding: utf-8 -*-
"""
数据库访问层：连接池 + 每请求复用一个连接，提供 query / execute 两个入口。
表字段是中文的，所以 SQL 里一律用反引号包住列名。

连接池说明：
  config.DB_POOL_SIZE > 0 时启用（默认 8）。归还连接前会 rollback，
  取出时会 ping 一次，失效的连接丢弃重建；池满则直接 close。
  把 DB_POOL_SIZE 设成 0 可退回「每请求新建连接」的旧行为。
"""
import queue
import threading

import pymysql
from pymysql.cursors import DictCursor
from flask import g

import config

_POOL = None
_POOL_LOCK = threading.Lock()


def _pool():
    """惰性创建连接池；DB_POOL_SIZE=0 时返回 None（不启用池）。"""
    global _POOL
    if _POOL is None:
        with _POOL_LOCK:
            if _POOL is None:
                size = max(0, int(getattr(config, 'DB_POOL_SIZE', 0) or 0))
                _POOL = queue.LifoQueue(maxsize=size) if size else None
    return _POOL


def _connect():
    return pymysql.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        database=config.DB_NAME,
        charset='utf8mb4',
        cursorclass=DictCursor,
        autocommit=False,
    )


def get_conn():
    """取当前请求的数据库连接，没有就新建（autocommit 关闭，事务手动提交）。"""
    if 'db_conn' not in g:
        g.db_conn = None
        pool = _pool()
        if pool is not None:
            while True:
                try:
                    candidate = pool.get_nowait()
                except queue.Empty:
                    break
                try:
                    candidate.ping(reconnect=False)
                except Exception:
                    try:
                        candidate.close()
                    except Exception:
                        pass
                    continue
                g.db_conn = candidate
                break
        if g.db_conn is None:
            g.db_conn = _connect()
    return g.db_conn


def close_conn(exc=None):
    """请求结束：回滚未提交事务，把连接还给池（池不可用则关闭）。"""
    conn = g.pop('db_conn', None)
    if conn is None:
        return

    reusable = True
    try:
        conn.rollback()
    except Exception:
        reusable = False

    pool = _pool()
    if pool is not None and reusable and getattr(conn, 'open', False):
        try:
            pool.put_nowait(conn)
            return
        except queue.Full:
            pass
    try:
        conn.close()
    except Exception:
        pass


def query(sql, args=None, one=False):
    """查询，返回 dict 列表；one=True 时返回单条或 None。"""
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(sql, args or ())
        rows = cur.fetchall()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=None):
    """写操作，自动提交，返回 (影响行数, 自增ID)。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            affected = cur.execute(sql, args or ())
            last_id = cur.lastrowid
        conn.commit()
        return affected, last_id
    except Exception:
        conn.rollback()
        raise


def begin():
    """显式开启事务（用于需要 SELECT ... FOR UPDATE 的业务）。"""
    get_conn().begin()


def commit():
    get_conn().commit()


def rollback():
    get_conn().rollback()
