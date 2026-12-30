# -*- coding: utf-8 -*-
"""
运维 / 演示用的小工具（不依赖 Flask 应用上下文，直接连数据库）：

    python manage.py tables                 # 列出 4 张表 + 各有多少行
    python manage.py show 3                 # 查看第 3 张表（team_info）
    python manage.py show team_info --limit 50
    python manage.py sql "SELECT 标题, 状态 FROM team_info"
    python manage.py close-expired          # 把已过期的组队收尾成「已结束」
    python manage.py stats                  # 各状态数量、报名总数

也可以直接双击 view.bat，用菜单选择要看哪张表。

为什么要有这个脚本：
  早期版本是在 GET /api/teams 里顺手 UPDATE 把过期组队改成「已结束」——
  读接口带写副作用。现在库里真实状态的收尾交给 close-expired。
"""
import argparse
import sys
import unicodedata

import pymysql

import config

# 表名 → 中文说明（也允许用序号 1~4 或中文名）
TABLES = [
    ('sys_user', '用户表'),
    ('sport_type', '运动项目表'),
    ('team_info', '组队信息表'),
    ('team_apply', '报名表'),
]
ALIASES = {}
for _i, (_t, _zh) in enumerate(TABLES, 1):
    ALIASES[str(_i)] = _t
    ALIASES[_t] = _t
    ALIASES[_zh] = _t
    ALIASES[_zh.replace('表', '')] = _t


def connect():
    return pymysql.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        database=config.DB_NAME,
        charset='utf8mb4',
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )


# ---------- 中英混排的对齐（中文算 2 个字符宽） ----------
def _width(text):
    return sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in text)


def _pad(text, width):
    return text + ' ' * max(0, width - _width(text))


def _cell(value):
    if value is None:
        return 'NULL'
    if isinstance(value, bytes):
        return '<binary>'
    text = str(value)
    return text.replace('\n', ' ').replace('\r', ' ')


def print_rows(rows, limit_note=False):
    if not rows:
        print('  （没有数据）')
        return
    cols = list(rows[0].keys())
    widths = []
    for c in cols:
        w = _width(c)
        for r in rows:
            w = max(w, _width(_cell(r[c])))
        widths.append(min(w, 28))

    line = '  ' + ' | '.join(_pad(c, widths[i]) for i, c in enumerate(cols))
    print(line)
    print('  ' + '-+-'.join('-' * w for w in widths))
    for r in rows:
        cells = []
        for i, c in enumerate(cols):
            v = _cell(r[c])
            if _width(v) > widths[i]:
                v = v[: widths[i] - 1] + '…'
            cells.append(_pad(v, widths[i]))
        print('  ' + ' | '.join(cells))
    print('\n  共 %d 行%s' % (len(rows), '（已截断，用 --limit 调整）' if limit_note else ''))


def run_query(sql, limit=30, params=None):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(sql, params) if params else cur.execute(sql)
        return cur.fetchall()[:limit]


# ---------- 命令 ----------
def cmd_tables():
    with connect() as conn, conn.cursor() as cur:
        print('数据库：%s@%s:%s/%s\n' % (config.DB_USER, config.DB_HOST, config.DB_PORT, config.DB_NAME))
        print('  序号 | 表名          | 说明          | 行数 | 字段数')
        print('  -----+---------------+--------------+------+-------')
        for i, (t, zh) in enumerate(TABLES, 1):
            cur.execute('SELECT COUNT(*) AS c FROM `%s`' % t)
            rows_n = cur.fetchone()['c']
            cur.execute(
                'SELECT COUNT(*) AS c FROM information_schema.COLUMNS '
                'WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s',
                (config.DB_NAME, t),
            )
            col_n = cur.fetchone()['c']
            print('  %4d | %-13s | %-12s | %4d | %4d' % (i, t, zh, rows_n, col_n))


def cmd_show(name, limit=30):
    table = ALIASES.get(str(name).strip())
    if not table:
        print('不认识的表：%s' % name)
        print('可用的写法：1~4、sys_user、sport_type、team_info、team_apply，或中文表名')
        return False
    print('表：%s（最多显示 %d 行）\n' % (table, limit))
    rows = run_query('SELECT * FROM `%s`' % table, limit + 1)
    print_rows(rows[:limit], limit_note=len(rows) > limit)
    return True


def cmd_sql(sql, limit=30):
    if not sql.strip():
        print('SQL 不能为空')
        return False
    try:
        rows = run_query(sql, limit + 1)
    except pymysql.MySQLError as exc:
        print('SQL 出错：%s' % exc)
        return False
    print_rows(rows[:limit], limit_note=len(rows) > limit)
    return True


def cmd_close_expired():
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE `team_info` SET `状态`='已结束' "
            "WHERE `状态` IN ('招募中','已满') AND `结束时间` <= NOW()"
        )
        print('已把 %d 条过期组队收尾为「已结束」' % cur.rowcount)


def cmd_stats():
    with connect() as conn, conn.cursor() as cur:
        cur.execute('SELECT `状态`, COUNT(*) AS c FROM `team_info` GROUP BY `状态`')
        print('组队状态分布：')
        for r in cur.fetchall():
            print('  %-6s %d 条' % (r['状态'], r['c']))
        cur.execute('SELECT COUNT(*) AS c FROM `team_apply`')
        print('报名记录共 %d 条' % cur.fetchone()['c'])
        cur.execute(
            "SELECT COUNT(*) AS c FROM `team_info` "
            "WHERE `状态` IN ('招募中','已满') AND `结束时间` <= NOW()"
        )
        stale = cur.fetchone()['c']
        print('其中「显示为已结束但库里还没收尾」的有 %d 条（跑 close-expired 可清掉）' % stale)


def cmd_check():
    """自检：文件版本 / 数据库里的种子数据 / 服务状态。

    用来回答「我明明发了新版，为什么他看到的是旧的」——
    多数情况是：文件更新了，但他电脑上的数据库还是早先建的旧库。
    """
    import datetime
    import os
    import socket

    base = os.path.dirname(os.path.abspath(__file__))

    print('=== 1. 文件版本（最后修改时间）===')
    for f in ['schema/sport_team.sql', 'app.py', 'venues.py',
              'static/js/teams.js', 'templates/teams.html']:
        p = os.path.join(base, f.replace('/', os.sep))
        if os.path.exists(p):
            ts = datetime.datetime.fromtimestamp(os.path.getmtime(p))
            print('  %-26s %s' % (f, ts.strftime('%Y-%m-%d %H:%M:%S')))
        else:
            print('  %-26s <缺失>' % f)

    print('\n=== 2. 数据库里的种子数据（判断这个库是新还是旧）===')
    rows = run_query(
        'SELECT t.`组队ID`, t.`标题`, s.`运动名称`, t.`开始时间` '
        'FROM `team_info` t JOIN `sport_type` s ON s.`项目ID`=t.`项目ID` '
        'WHERE t.`组队ID` <= 3 ORDER BY t.`组队ID`'
    )
    for r in rows:
        print('  #%s %-16s %-4s 开始 %s' % (r['组队ID'], r['标题'], r['运动名称'], r['开始时间']))

    old = [r for r in rows if r['组队ID'] == 2 and r['运动名称'] != '跑步']
    print('\n  判读：新版 #2 是「后天夜跑 5 公里 / 跑步」，且开始时间在明天以后')
    if old:
        print('  >>> 当前是【旧库】—— #2 还是「%s / %s」' % (old[0]['标题'], old[0]['运动名称']))
        print('      数据存在 MySQL 里，不会随文件夹更新。先备份，再在新库初始化当前版本。')
    else:
        print('  >>> 当前是【新库】，种子数据正确。')

    print('\n=== 3. 各表行数 ===')
    for t, zh in TABLES:
        r = run_query('SELECT COUNT(*) AS c FROM `%s`' % t)
        print('  %-12s %-8s %d 行' % (t, zh, r[0]['c']))

    print('\n=== 4. 已通过人数核对 ===')
    mismatches = run_query(
        'SELECT t.`组队ID` AS id, t.`已通过人数` AS saved_count, COUNT(a.`用户ID`) AS actual_count '
        'FROM `team_info` t LEFT JOIN `team_apply` a '
        "ON a.`组队ID`=t.`组队ID` AND a.`报名状态`='已通过' "
        'GROUP BY t.`组队ID`, t.`已通过人数` HAVING saved_count <> actual_count ORDER BY id'
    )
    if mismatches:
        for row in mismatches:
            print('  组队 #%s：保存人数 %s，报名表实计 %s' % (row['id'], row['saved_count'], row['actual_count']))
    else:
        print('  各组队保存人数与报名表一致。')

    print('\n=== 5. 数据库对象（状态是它们算出来的）===')
    trigs = run_query(
        'SELECT `TRIGGER_NAME` AS n, `ACTION_TIMING` AS t, `EVENT_MANIPULATION` AS e '
        'FROM information_schema.TRIGGERS WHERE `TRIGGER_SCHEMA`=%s ORDER BY `CREATED`',
        params=(config.DB_NAME,))
    if trigs:
        for r in trigs:
            print('  %-28s %s %s' % (r['n'], r['t'], r['e']))
    else:
        print('  （没有触发器！说明建库脚本不是最新版，状态不会自动维护）')
    evs = run_query(
        'SELECT `EVENT_NAME` AS n, `STATUS` AS s, `INTERVAL_VALUE` AS v, `INTERVAL_FIELD` AS f '
        'FROM information_schema.EVENTS WHERE `EVENT_SCHEMA`=%s', params=(config.DB_NAME,))
    for r in evs:
        print('  %-28s %s  每 %s %s' % (r['n'], r['s'], r['v'], r['f']))
    if not evs:
        print('  （没有定时事件：长时间没人操作时状态会落后，靠应用层兜底）')
    try:
        sched = run_query('SELECT @@event_scheduler AS s')[0]['s']
        print('  event_scheduler = %s%s' % (sched, '' if sched == 'ON' else '  ← 定时事件不会执行！'))
    except Exception:
        pass

    print('\n=== 6. 服务状态 ===')
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(('127.0.0.1', config.PORT))
        print('  %d 端口：有服务在跑' % config.PORT)
    except Exception:
        print('  %d 端口：没在跑（双击 start.bat 启动）' % config.PORT)
    finally:
        s.close()
    print('\n  提醒：改了 .py 必须重启服务；改了 templates/ 会自动生效；'
          '浏览器用 Ctrl+F5 强刷一次最保险。')


def main():
    parser = argparse.ArgumentParser(description='运动组队系统运维 / 查看工具')
    parser.add_argument('command', choices=['tables', 'show', 'sql', 'check', 'close-expired', 'stats'])
    parser.add_argument('arg', nargs='?', help='show 的表名 / sql 的语句')
    parser.add_argument('--limit', type=int, default=30, help='最多显示多少行，默认 30')
    args = parser.parse_args()

    try:
        if args.command == 'tables':
            cmd_tables()
        elif args.command == 'show':
            if not args.arg:
                print('用法：python manage.py show 3   或   show team_info')
                sys.exit(1)
            ok = cmd_show(args.arg, args.limit)
            if not ok:
                sys.exit(1)
        elif args.command == 'sql':
            if not args.arg:
                print('用法：python manage.py sql "SELECT * FROM team_info"')
                sys.exit(1)
            ok = cmd_sql(args.arg, args.limit)
            if not ok:
                sys.exit(1)
        elif args.command == 'check':
            cmd_check()
        elif args.command == 'close-expired':
            cmd_close_expired()
        elif args.command == 'stats':
            cmd_stats()
    except pymysql.err.OperationalError as exc:
        print('连不上数据库：%s' % exc)
        print('请检查 MySQL 是否启动，以及 .env 里的 DB_HOST / DB_PORT / DB_USER / DB_PASSWORD。')
        sys.exit(1)
    except UnicodeEncodeError:
        print('控制台编码不支持中文，请在命令前加：set PYTHONIOENCODING=utf-8')
        sys.exit(1)


if __name__ == '__main__':
    main()
