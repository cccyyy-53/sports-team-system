# -*- coding: utf-8 -*-
"""
一键初始化数据库：
    python init_db.py                 # 建 sport_team 库 + 建表 + 演示数据
    python init_db.py --drop          # 先删库再重建（演示前重置用）
    python init_db.py --db sport_team_test   # 建测试库（跑 pytest 用）

建完会把演示账号的密码统一设成 123456（原脚本里的哈希是占位值，登不进去）。
"""
import argparse
import os
import re
import sys

import pymysql

import config
from sql_loader import split_statements

DEMO_PASSWORD = '123456'
CORE_TABLES = {'sys_user', 'sport_type', 'team_info', 'team_apply'}


# 密码散列算法统一放在 security.py，保证「初始化写入」与「登录校验」用的是同一套
# （早期两个文件各写一份，改了一边就会登不进去）
def hash_password(password, salt):
    from security import hash_password as _hash_password

    return _hash_password(password, salt)


def connect(with_db=True, db_name=None):
    return pymysql.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        database=(db_name if with_db else None),
        charset='utf8mb4',
        autocommit=True,
    )


def init_database(db_name=None, drop=False, sql_path=None):
    db_name = db_name or config.DB_NAME
    sql_path = sql_path or config.SQL_FILE
    if not re.fullmatch(r'\w{1,64}', db_name):
        raise SystemExit('数据库名应为 1–64 个字母、数字或下划线')

    if not os.path.exists(sql_path):
        raise SystemExit('找不到建表脚本：%s' % sql_path)

    with open(sql_path, 'r', encoding='utf-8') as f:
        sql_text = f.read()

    if db_name != 'sport_team':
        # 只改建库及 USE 语句，标题、注释和种子数据仍按原脚本执行。
        sql_text = re.sub(
            r'(?im)^(\s*(?:CREATE DATABASE IF NOT EXISTS|USE)\s+)(?:`sport_team`|sport_team)(?=[\s;])',
            lambda match: match[1] + '`' + db_name + '`',
            sql_text,
        )

    conn = connect(with_db=False)
    try:
        with conn.cursor() as cur:
            if drop:
                cur.execute('DROP DATABASE IF EXISTS `%s`' % db_name)
                print('[1/4] 已删除旧库 %s' % db_name)
            else:
                cur.execute(
                    'SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s',
                    (db_name,),
                )
                existing = {name for (name,) in cur.fetchall()} & CORE_TABLES
                if existing == CORE_TABLES:
                    print('数据库 %s 已有四张业务表，跳过初始化。可运行 python manage.py check 检查版本。' % db_name)
                    return
                if existing:
                    raise SystemExit(
                        '数据库 %s 只有部分项目表。请先备份并检查数据库，或指定一个新库名。' % db_name
                    )
                print('[1/4] 初始化数据库 %s' % db_name)

        statements = split_statements(sql_text)
        print('[2/4] 解析出 %d 条 SQL 语句，开始执行…' % len(statements))

        with conn.cursor() as cur:
            for idx, stmt in enumerate(statements, 1):
                try:
                    cur.execute(stmt)
                except Exception as exc:  # 建表阶段报错就直接抛出，带上语句便于排查
                    print('\n第 %d 条语句执行失败：\n%s\n' % (idx, stmt[:500]))
                    raise

        # 演示数据里的密码哈希是占位值，这里统一改成 123456，方便现场登录
        with conn.cursor() as cur:
            cur.execute('SELECT `用户ID`, `用户名`, `盐值` FROM `{db}`.`sys_user`'.format(db=db_name))
            users = cur.fetchall()
            update_sql = 'UPDATE `{db}`.`sys_user` SET `密码哈希`=%s WHERE `用户ID`=%s'.format(db=db_name)
            for uid, username, salt in users:
                cur.execute(update_sql, (hash_password(DEMO_PASSWORD, salt), uid))
        print('[3/4] 已把 %d 个演示账号的密码统一设为 %s' % (len(users), DEMO_PASSWORD))

        with conn.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM `{db}`.`team_info`'.format(db=db_name))
            team_count = cur.fetchone()[0]
            cur.execute('SELECT COUNT(*) FROM `{db}`.`team_apply`'.format(db=db_name))
            apply_count = cur.fetchone()[0]
        print('[4/4] 完成：组队 %d 条，报名 %d 条' % (team_count, apply_count))

        # 打开 MySQL 的事件调度器：库里的 ev_team_status_refresh 靠它每分钟
        # 按时间重算「已截止 / 已结束」。没有 SUPER 权限就跳过，应用层还有兜底。
        with conn.cursor() as cur:
            try:
                cur.execute("SET GLOBAL event_scheduler = ON")
                cur.execute("SELECT @@event_scheduler")
                state = cur.fetchone()[0]
                print('      事件调度器：%s（定时任务 ev_team_status_refresh 已启用）' % state)
            except Exception as exc:
                print('      事件调度器：无法开启（%s）—— 不影响正确性，应用层会兜底收尾' % exc)
    finally:
        conn.close()

    print('\n数据库就绪：%s@%s:%s/%s' % (config.DB_USER, config.DB_HOST, config.DB_PORT, db_name))
    print('演示账号（密码都是 %s）：' % DEMO_PASSWORD)
    for uid, username, salt in users:
        print('   %-10s 用户ID=%s' % (username, uid))
    print('\n下一步：python app.py  然后浏览器打开 http://%s:%s' % (config.HOST, config.PORT))


def main():
    parser = argparse.ArgumentParser(description='初始化运动组队系统数据库')
    parser.add_argument('--db', default=None, help='数据库名，默认取 .env / config.py 里的 DB_NAME')
    parser.add_argument('--drop', action='store_true', help='先 DROP DATABASE 再重建')
    parser.add_argument('--sql', default=None, help='自定义建表脚本路径')
    args = parser.parse_args()
    try:
        init_database(db_name=args.db, drop=args.drop, sql_path=args.sql)
    except pymysql.err.OperationalError as exc:
        print('\n连不上 MySQL：%s' % exc)
        print('请检查 MySQL 是否已启动，以及 .env 里的 DB_HOST / DB_PORT / DB_USER / DB_PASSWORD。')
        sys.exit(1)


if __name__ == '__main__':
    main()
