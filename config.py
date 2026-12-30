# -*- coding: utf-8 -*-
"""
配置读取：优先读环境变量，其次读同目录下的 .env 文件，最后用默认值。
默认值面向本机 MySQL（127.0.0.1:3306, root, 空密码），自己的环境不一样就改 .env。
"""
import os
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_env_file(path):
    """极简 .env 解析：KEY=VALUE，忽略 # 注释与空行，不覆盖已存在的环境变量。

    编码容错：Windows 上记事本可能把 .env 存成 GBK，这里先按 UTF-8 读，
    失败再退回 GBK，避免一个中文注释就让整个应用起不来。
    """
    if not os.path.exists(path):
        return
    text = None
    for encoding in ('utf-8-sig', 'utf-8', 'gbk', 'latin-1'):
        try:
            with open(path, 'r', encoding=encoding) as f:
                text = f.read()
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if text is None:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file(os.path.join(BASE_DIR, '.env'))


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


DB_HOST = os.environ.get('DB_HOST', '127.0.0.1')
DB_PORT = _int('DB_PORT', 3306)
DB_USER = os.environ.get('DB_USER', 'root')
DB_PASSWORD = os.environ.get('DB_PASSWORD', '')
DB_NAME = os.environ.get('DB_NAME', 'sport_team')
# 连接池大小：0 表示关闭（每次请求新建连接）。并发稍高时建议 5~10。
DB_POOL_SIZE = _int('DB_POOL_SIZE', 8)

SECRET_KEY = os.environ.get('SECRET_KEY', '').strip()
if SECRET_KEY in ('', 'please-change-this-secret', 'sport-team-demo-secret-key-change-me'):
    SECRET_KEY = secrets.token_hex(32)
HOST = os.environ.get('APP_HOST', '127.0.0.1')
PORT = _int('APP_PORT', 5000)
# 默认关闭调试：打开后一旦出错会把源码、调用栈、变量全暴露在页面上，
# 现场演示时是事故而不是便利。需要调试时显式设 APP_DEBUG=1。
DEBUG = os.environ.get('APP_DEBUG', '0') == '1'

# 个人时间冲突（同一个人同一时段不能参加两场活动）——三档：
#   off      人工审核队的待审核申请不做提前提示，任何通过操作仍会校验
#   apply    报名就拦（最严格：第二个直接报不了）
#   approve  允许先报多个，审批通过时才拦（默认：先到先得）
# 核心区别：报名（apply）只是意向，通过（approved）才是承诺，所以默认把约束压在通过环节。
PERSONAL_TIME_CONFLICT = (
    os.environ.get('PERSONAL_TIME_CONFLICT')
    or ('apply' if os.environ.get('STRICT_PERSONAL_TIME_CONFLICT', '0') == '1' else 'approve')
).strip().lower()
if PERSONAL_TIME_CONFLICT not in ('off', 'apply', 'approve'):
    PERSONAL_TIME_CONFLICT = 'approve'
# 兼容旧名字（老代码/老 .env 可能还在用）
STRICT_PERSONAL_TIME_CONFLICT = PERSONAL_TIME_CONFLICT in ('apply', 'approve')

SQL_FILE = os.path.join(BASE_DIR, 'schema', 'sport_team.sql')
