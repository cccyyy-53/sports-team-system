# -*- coding: utf-8 -*-
"""pytest 公共配置：每次跑测试都重建一个干净的 sport_team_test 库。"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config  # noqa: E402
import init_db  # noqa: E402

TEST_DB = 'sport_team_test'


@pytest.fixture(scope='session', autouse=True)
def prepare_database():
    """建测试库（不影响演示库 sport_team）。建库脚本就是作业里那份 SQL。"""
    init_db.init_database(db_name=TEST_DB, drop=True)
    config.DB_NAME = TEST_DB
    yield


@pytest.fixture()
def flask_app():
    import app as app_module

    app_module.app.config['TESTING'] = True
    return app_module.app


@pytest.fixture()
def client(flask_app):
    with flask_app.test_client() as c:
        yield c
