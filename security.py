# -*- coding: utf-8 -*-
"""
密码散列与会话相关的小工具。

单独成文件，是为了让 app.py（登录校验）和 init_db.py（写入演示账号）用同一套算法，
避免「初始化脚本用 A 算法、登录接口用 B 算法」导致永远登不进去。

算法：PBKDF2-HMAC-SHA256，12 万轮，输出 64 位十六进制。
      字符长度与 `sys_user.密码哈希 VARCHAR(64)` 一致，不需要改表结构。
      同时保留旧版单轮 SHA-256 的校验能力，方便还没重建库的环境继续登录。
"""
import hashlib
import hmac

PBKDF2_ITERATIONS = 120000


def hash_password(password, salt):
    """PBKDF2-HMAC-SHA256 派生密码散列。"""
    return hashlib.pbkdf2_hmac(
        'sha256', password.encode('utf-8'), salt.encode('utf-8'), PBKDF2_ITERATIONS
    ).hex()


def legacy_sha256(password, salt):
    """旧版单轮 SHA-256（仅用于兼容升级前已入库的账号）。"""
    return hashlib.sha256((salt + password).encode('utf-8')).hexdigest()


def verify_password(password, salt, stored):
    """先按 PBKDF2 校验，不通过再回退到旧版 SHA-256。"""
    if not stored:
        return False
    if hmac.compare_digest(hash_password(password, salt), stored):
        return True
    return hmac.compare_digest(legacy_sha256(password, salt), stored)
