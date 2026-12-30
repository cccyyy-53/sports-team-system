# -*- coding: utf-8 -*-
"""
运动组队系统 · 自动化测试用例

跑法：
    cd <项目目录>
    python -m pytest tests -v

依赖：pytest、Flask、PyMySQL，以及一个可连接的 MySQL（默认 127.0.0.1:3306，可用 .env 覆盖）。
说明：测试用独立库 `sport_team_test`，每次运行前由 conftest.py 重建，不会影响演示库 sport_team。

相对上一版的改动：
  · 不再硬编码 用户ID=2/3/4，改为按用户名查真实主键（用例 7 之前依赖 seed 插入顺序，很脆）
  · 时间不再写死 2027-03-xx，改为「相对今天 +N 天」，避免项目放到明年跑就全部失败
  · 新增 6 条：已拒绝可重新报名、取消/恢复与场地释放、参数校验、地点空格冲突、
    需求人数改小被拦、并发抢最后一个名额
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pymysql
import pytest

import config
import db

DEMO_PWD = '123456'


# ------------------------------------------------------------
# 辅助函数
# ------------------------------------------------------------

def login(client, username):
    resp = client.post('/api/auth/login', json={'用户名': username, '密码': DEMO_PWD})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['ok'] is True
    return resp.get_json()['data']['用户ID']


def logout(client):
    client.post('/api/auth/logout')


def user_id(username):
    """按用户名查真实主键，避免硬编码 1/2/3/4。"""
    row = db.query('SELECT `用户ID` FROM `sys_user` WHERE `用户名`=%s', (username,), one=True)
    assert row, '演示数据里没有用户 %s' % username
    return row['用户ID']


def slot(days=30, hour=9, duration_hours=1):
    """返回 (开始时间, 结束时间) 的 'YYYY-MM-DDTHH:MM' 字符串，相对今天偏移。"""
    start = (datetime.now() + timedelta(days=days)).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )
    end = start + timedelta(hours=duration_hours)
    return start.strftime('%Y-%m-%dT%H:%M'), end.strftime('%Y-%m-%dT%H:%M')


def team_payload(**overrides):
    start, end = slot()
    data = {
        '项目ID': 2,
        '标题': '自动化测试组队',
        '详细说明': 'pytest 生成的数据',
        '开始时间': start,
        '结束时间': end,
        '活动地点': '测试场地-A',
        '需求人数': 3,
        '审核方式': '自动通过',
        '运动水平': '新手',
    }
    data.update(overrides)
    return data


def create_team(client, **overrides):
    resp = client.post('/api/teams', json=team_payload(**overrides))
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['data']


def team_count(team_id):
    row = db.query('SELECT COUNT(*) AS c FROM `team_info` WHERE `组队ID`=%s', (team_id,), one=True)
    return row['c']


def apply_count(team_id):
    row = db.query('SELECT COUNT(*) AS c FROM `team_apply` WHERE `组队ID`=%s', (team_id,), one=True)
    return row['c']


def team_row(team_id):
    return db.query('SELECT * FROM `team_info` WHERE `组队ID`=%s', (team_id,), one=True)


def apply_row(team_id, uid):
    return db.query(
        'SELECT * FROM `team_apply` WHERE `组队ID`=%s AND `用户ID`=%s', (team_id, uid), one=True
    )


# ------------------------------------------------------------
# 用例 1：登录成功 / 密码错误 / 未登录访问受保护接口
# ------------------------------------------------------------
def test_case_01_login_and_auth_guard(client):
    # 错误密码 → 401
    bad = client.post('/api/auth/login', json={'用户名': 'demo1', '密码': 'wrong'})
    assert bad.status_code == 401
    assert bad.get_json()['code'] == 'LOGIN_FAILED'

    # 未登录访问「我的组队」→ 401
    guard = client.get('/api/my/teams')
    assert guard.status_code == 401
    assert guard.get_json()['code'] == 'UNAUTHORIZED'

    # 正确密码 → 200，且 /api/auth/me 能拿到本人信息
    login(client, 'demo1')
    me = client.get('/api/auth/me')
    assert me.status_code == 200
    assert me.get_json()['data']['用户名'] == 'demo1'
    assert me.get_json()['data']['角色'] == '普通用户'


# ------------------------------------------------------------
# 用例 2：发布组队 → 列表查询能查到（增 + 查）
# ------------------------------------------------------------
def test_case_02_create_and_query(client):
    login(client, 'demo1')
    start, end = slot(days=31, hour=9)
    data = create_team(client, 标题='春招羽球局', 活动地点='测试场地-B', 需求人数=4,
                       开始时间=start, 结束时间=end)

    assert data['组队ID'] > 0
    assert data['状态'] == '招募中'
    assert data['已通过人数'] == 0
    assert data['运动名称'] == '羽毛球'
    assert data['需求人数'] == 4
    # 发布时间由数据库生成，列表页要显示
    assert data['创建时间'], '发布后应带上创建时间'

    resp = client.get('/api/teams?keyword=春招羽球局')
    body = resp.get_json()
    assert body['total'] == 1
    assert body['data'][0]['标题'] == '春招羽球局'
    assert body['data'][0]['我发起的'] is True


# ------------------------------------------------------------
# 用例 3：同一时间同一地点发布第二条 → 数据库触发器拦截
# ------------------------------------------------------------
def test_case_03_time_place_conflict_on_create(client):
    login(client, 'demo1')
    start, end = slot(days=32, hour=9, duration_hours=2)
    create_team(client, 标题='冲突测试第一场', 活动地点='测试场地-C',
                开始时间=start, 结束时间=end)

    # 同一地点、时间区间重叠（10:00-12:00 与 09:00-11:00 有交集）
    s2, e2 = slot(days=32, hour=10, duration_hours=2)
    resp = client.post('/api/teams', json=team_payload(
        标题='冲突测试第二场', 活动地点='测试场地-C', 开始时间=s2, 结束时间=e2))
    assert resp.status_code == 409
    body = resp.get_json()
    assert body['code'] == 'TIME_PLACE_CONFLICT'
    assert '冲突检测失败' in body['message']
    assert '地点' in body['hint']

    # 换地点即可发布成功
    ok = client.post('/api/teams', json=team_payload(
        标题='换场地就没问题', 活动地点='测试场地-D', 开始时间=s2, 结束时间=e2))
    assert ok.status_code == 200


# ------------------------------------------------------------
# 用例 4：地点规范化 —— 加空格 / 全角空格 都不能绕过冲突检测
# ------------------------------------------------------------
def test_case_04_place_normalized(client):
    login(client, 'demo1')
    start, end = slot(days=33, hour=14, duration_hours=2)
    create_team(client, 标题='规范化基准场', 活动地点='测试场地E', 开始时间=start, 结束时间=end)

    # 只差几个空格（含全角空格、首尾空格），应当被判为同一地点
    resp = client.post('/api/teams', json=team_payload(
        标题='加空格想绕过去', 活动地点='  测试 场地E　', 开始时间=start, 结束时间=end))
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()['code'] == 'TIME_PLACE_CONFLICT'


# ------------------------------------------------------------
# 用例 5：修改组队（改成功 / 改成冲突 / 越权修改）
# ------------------------------------------------------------
def test_case_05_update_team(client):
    login(client, 'demo1')
    s1, e1 = slot(days=34, hour=9)
    a = create_team(client, 标题='待修改的组队', 活动地点='测试场地-F',
                    开始时间=s1, 结束时间=e1)
    s2, e2 = slot(days=34, hour=9)
    create_team(client, 标题='另一场', 活动地点='测试场地-G', 开始时间=s2, 结束时间=e2)

    # 正常修改
    s3, e3 = slot(days=34, hour=14, duration_hours=2)
    resp = client.put('/api/teams/%d' % a['组队ID'], json=team_payload(
        标题='改完的标题', 活动地点='测试场地-F', 开始时间=s3, 结束时间=e3))
    assert resp.status_code == 200
    assert resp.get_json()['data']['标题'] == '改完的标题'

    # 改成与「另一场」同时间同地点 → 409
    resp = client.put('/api/teams/%d' % a['组队ID'], json=team_payload(
        标题='故意撞车', 活动地点='测试场地-G', 开始时间=s2, 结束时间=e2))
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'TIME_PLACE_CONFLICT'

    # 换成别人来改 → 403
    logout(client)
    login(client, 'demo2')
    resp = client.put('/api/teams/%d' % a['组队ID'], json=team_payload(标题='别人想改'))
    assert resp.status_code == 403
    assert resp.get_json()['code'] == 'FORBIDDEN'


# ------------------------------------------------------------
# 用例 6：报名（自动通过）→ 人数 +1 且报名/审核时间戳都由数据库写入
# ------------------------------------------------------------
def test_case_06_apply_auto_approve(client):
    login(client, 'demo1')
    start, end = slot(days=35, hour=9)
    team = create_team(client, 标题='自动通过报名', 活动地点='测试场地-H',
                       开始时间=start, 结束时间=end, 需求人数=3, 审核方式='自动通过')
    tid = team['组队ID']

    logout(client)
    login(client, 'demo2')
    resp = client.post('/api/teams/%d/apply' % tid, json={'报名留言': '我要参加'})
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['报名状态'] == '已通过'
    assert data['已通过人数'] == 1
    assert data['报名时间'] and data['审核时间']

    # 时间戳必须来自数据库：直接查库，报名时间不应早于审核时间
    row = apply_row(tid, user_id('demo2'))
    assert row['报名时间'] is not None
    assert row['审核时间'] is not None
    assert row['审核时间'] >= row['报名时间']

    # 重复报名 → 409
    again = client.post('/api/teams/%d/apply' % tid, json={})
    assert again.status_code == 409
    assert again.get_json()['code'] == 'ALREADY_APPLIED'

    # 发起人不能报名自己的组队
    logout(client)
    login(client, 'demo1')
    own = client.post('/api/teams/%d/apply' % tid, json={})
    assert own.status_code == 400
    assert own.get_json()['code'] == 'SELF_APPLY'


# ------------------------------------------------------------
# 用例 7：名额已满时再报名 → 提示「名额已满」
# ------------------------------------------------------------
def test_case_07_apply_when_full(client):
    login(client, 'demo1')
    start, end = slot(days=36, hour=9)
    team = create_team(client, 标题='只有一个名额', 活动地点='测试场地-I',
                       开始时间=start, 结束时间=end, 需求人数=1, 审核方式='自动通过')
    tid = team['组队ID']

    logout(client)
    login(client, 'demo2')
    first = client.post('/api/teams/%d/apply' % tid, json={})
    assert first.status_code == 200
    assert first.get_json()['data']['状态'] == '已满'

    logout(client)
    login(client, 'demo3')
    second = client.post('/api/teams/%d/apply' % tid, json={})
    assert second.status_code == 409
    body = second.get_json()
    assert body['code'] == 'TEAM_FULL'
    assert '名额已满' in body['message']


# ------------------------------------------------------------
# 用例 8：发起人审核 → 人数 +1；满额自动改「已满」；满额后不能再通过
# ------------------------------------------------------------
def test_case_08_review_apply(client):
    login(client, 'demo1')
    start, end = slot(days=37, hour=9)
    team = create_team(client, 标题='需要审核的组队', 活动地点='测试场地-J',
                       开始时间=start, 结束时间=end, 需求人数=2, 审核方式='发起人审核')
    tid = team['组队ID']

    # 三个人报名，都是待审核（待审核不占名额）
    applicants = ['demo2', 'demo3', 'demo4']
    for who in applicants:
        logout(client)
        login(client, who)
        resp = client.post('/api/teams/%d/apply' % tid, json={'报名留言': who})
        assert resp.status_code == 200
        assert resp.get_json()['data']['报名状态'] == '待审核'

    # 发起人看名单：3 条待审核，且都能看到报名时间
    logout(client)
    login(client, 'demo1')
    applies = client.get('/api/teams/%d/applies' % tid).get_json()['data']
    assert applies['is_owner'] is True
    assert len(applies['名单']) == 3
    assert all(x['报名状态'] == '待审核' for x in applies['名单'])
    assert all(x['报名时间'] for x in applies['名单'])

    uid1, uid2, uid3 = [user_id(w) for w in applicants]

    # 通过第 1 条：人数 1/2，仍是招募中，审核备注写入
    r1 = client.put('/api/teams/%d/applies/%d' % (tid, uid1),
                    json={'报名状态': '已通过', '审核备注': '准时到场'})
    assert r1.status_code == 200
    assert r1.get_json()['data']['已通过人数'] == 1
    assert r1.get_json()['data']['状态'] == '招募中'
    assert r1.get_json()['data']['审核时间']
    assert apply_row(tid, uid1)['审核备注'] == '准时到场'

    # 通过第 2 条：人数 2/2，状态自动变「已满」
    r2 = client.put('/api/teams/%d/applies/%d' % (tid, uid2), json={'报名状态': '已通过'})
    assert r2.status_code == 200
    assert r2.get_json()['data']['已通过人数'] == 2
    assert r2.get_json()['data']['状态'] == '已满'
    assert '已满' in r2.get_json()['message']

    # 满额后再通过第 3 条 → 409 名额已满
    r3 = client.put('/api/teams/%d/applies/%d' % (tid, uid3), json={'报名状态': '已通过'})
    assert r3.status_code == 409
    assert r3.get_json()['code'] == 'TEAM_FULL'
    assert '名额已满' in r3.get_json()['message']


# ------------------------------------------------------------
# 用例 9：被拒绝后可以重新报名（不再永久拉黑）
# ------------------------------------------------------------
def test_case_09_reapply_after_reject(client):
    login(client, 'demo1')
    start, end = slot(days=38, hour=9)
    team = create_team(client, 标题='先拒后允', 活动地点='测试场地-K',
                       开始时间=start, 结束时间=end, 需求人数=2, 审核方式='发起人审核')
    tid = team['组队ID']

    logout(client)
    login(client, 'demo2')
    assert client.post('/api/teams/%d/apply' % tid, json={}).status_code == 200
    uid = user_id('demo2')

    # 发起人拒绝
    logout(client)
    login(client, 'demo1')
    rejected = client.put('/api/teams/%d/applies/%d' % (tid, uid),
                          json={'报名状态': '已拒绝', '审核备注': '这周人满了'})
    assert rejected.status_code == 200
    assert rejected.get_json()['data']['已通过人数'] == 0

    # 被拒绝的人重新报名 → 允许，记录被重置为待审核
    logout(client)
    login(client, 'demo2')
    again = client.post('/api/teams/%d/apply' % tid, json={'报名留言': '再试一次'})
    assert again.status_code == 200, again.get_json()
    assert again.get_json()['data']['报名状态'] == '待审核'
    row = apply_row(tid, uid)
    assert row['报名状态'] == '待审核'
    assert row['审核时间'] is None
    assert row['报名留言'] == '再试一次'
    assert apply_count(tid) == 1  # 复用原记录，没有多出一行


# ------------------------------------------------------------
# 用例 10：取消组队 → 场地被释放；恢复时重新做冲突检测
# ------------------------------------------------------------
def test_case_10_cancel_and_reopen(client):
    login(client, 'demo1')
    start, end = slot(days=39, hour=9, duration_hours=2)
    a = create_team(client, 标题='先占场地', 活动地点='测试场地-L', 开始时间=start, 结束时间=end)
    tid = a['组队ID']

    # 取消
    resp = client.post('/api/teams/%d/cancel' % tid, json={})
    assert resp.status_code == 200
    assert team_row(tid)['状态'] == '已取消'

    # 取消后场地被释放：同时间同地点可以发布新组队
    b = create_team(client, 标题='接管场地', 活动地点='测试场地-L', 开始时间=start, 结束时间=end)
    assert b['组队ID'] != tid

    # 恢复 → 会撞上刚建的那条，触发器拦截
    resp = client.post('/api/teams/%d/reopen' % tid, json={})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'TIME_PLACE_CONFLICT'
    assert team_row(tid)['状态'] == '已取消'

    # 把新组队取消掉，再恢复就应该成功
    client.post('/api/teams/%d/cancel' % b['组队ID'], json={})
    resp = client.post('/api/teams/%d/reopen' % tid, json={})
    assert resp.status_code == 200
    assert team_row(tid)['状态'] == '招募中'


# ------------------------------------------------------------
# 用例 11：参数校验（时间/人数/长度/取值）
# ------------------------------------------------------------
def test_case_11_validations(client):
    login(client, 'demo1')
    start, end = slot(days=40, hour=9)

    # 报名截止晚于开始时间 → 400
    resp = client.post('/api/teams', json=team_payload(
        标题='截止时间不合理', 活动地点='测试场地-M', 开始时间=start, 结束时间=end,
        报名截止时间=(datetime.now() + timedelta(days=41)).strftime('%Y-%m-%dT%H:%M')))
    assert resp.status_code == 400
    assert '报名截止时间必须早于活动开始时间' in resp.get_json()['message']

    # 开始时间在过去 → 400
    past_start = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
    past_end = (datetime.now() - timedelta(hours=22)).strftime('%Y-%m-%dT%H:%M')
    resp = client.post('/api/teams', json=team_payload(
        标题='时间在过去', 活动地点='测试场地-N', 开始时间=past_start, 结束时间=past_end))
    assert resp.status_code == 400
    assert '开始时间必须晚于当前时间' in resp.get_json()['message']

    # 运动水平取值非法 → 400
    resp = client.post('/api/teams', json=team_payload(
        标题='水平乱填', 活动地点='测试场地-O', 开始时间=start, 结束时间=end,
        运动水平='宇宙级'))
    assert resp.status_code == 400

    # 公告内容超长 → 400（而不是抛数据库 1406）
    resp = client.post('/api/teams', json=team_payload(
        标题='公告太长', 活动地点='测试场地-P', 开始时间=start, 结束时间=end,
        公告内容='字' * 201))
    assert resp.status_code == 400
    assert '公告内容最多 200' in resp.get_json()['message']

    # 需求人数 0 → 400
    resp = client.post('/api/teams', json=team_payload(
        标题='人数为0', 活动地点='测试场地-Q', 开始时间=start, 结束时间=end, 需求人数=0))
    assert resp.status_code == 400


# ------------------------------------------------------------
# 用例 12：需求人数改到小于已通过人数 → 被拦（应用层 + CHECK 双保险）
# ------------------------------------------------------------
def test_case_12_shrink_need_num(client):
    login(client, 'demo1')
    start, end = slot(days=42, hour=9)
    team = create_team(client, 标题='只有两个名额', 活动地点='测试场地-R',
                       开始时间=start, 结束时间=end, 需求人数=2, 审核方式='自动通过')
    tid = team['组队ID']

    for who in ('demo2', 'demo3'):
        logout(client)
        login(client, who)
        assert client.post('/api/teams/%d/apply' % tid, json={}).status_code == 200

    logout(client)
    login(client, 'demo1')
    assert team_row(tid)['状态'] == '已满'

    # 改成 1 人 < 已通过 2 人 → 应用层先拦住
    resp = client.put('/api/teams/%d' % tid, json=team_payload(
        标题='想改小人数', 活动地点='测试场地-R', 开始时间=start, 结束时间=end, 需求人数=1))
    assert resp.status_code == 400
    assert '需求人数不能小于已通过人数' in resp.get_json()['message']

    # 改大到 4 人 → 从「已满」回到「招募中」
    resp = client.put('/api/teams/%d' % tid, json=team_payload(
        标题='改成四个人', 活动地点='测试场地-R', 开始时间=start, 结束时间=end, 需求人数=4))
    assert resp.status_code == 200
    assert resp.get_json()['data']['状态'] == '招募中'


# ------------------------------------------------------------
# 用例 13：并发抢最后一个名额 —— 只能成功一个，已通过人数不超上限
# ------------------------------------------------------------
def test_case_13_concurrent_apply(client):
    login(client, 'demo1')
    start, end = slot(days=43, hour=9)
    team = create_team(client, 标题='最后一个名额', 活动地点='测试场地-S',
                       开始时间=start, 结束时间=end, 需求人数=1, 审核方式='自动通过')
    tid = team['组队ID']
    logout(client)

    import app as app_module

    results = []
    barrier = threading.Barrier(2)

    def worker(username):
        c = app_module.app.test_client()
        login(c, username)
        barrier.wait(timeout=10)  # 两个线程尽量同时发起
        r = c.post('/api/teams/%d/apply' % tid, json={})
        results.append((username, r.status_code))

    threads = [
        threading.Thread(target=worker, args=('demo2',)),
        threading.Thread(target=worker, args=('demo3',)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    codes = sorted(code for _, code in results)
    assert codes == [200, 409], '并发报名结果应为「一个成功一个被拒」，实际：%s' % results
    assert team_row(tid)['已通过人数'] == 1
    assert team_row(tid)['状态'] == '已满'
    assert apply_count(tid) == 1


# ------------------------------------------------------------
# 用例 14：删除组队 → 报名记录由外键级联清理、列表查不到；越权删除被拒
# ------------------------------------------------------------
def test_case_14_delete_team(client):
    login(client, 'demo1')
    start, end = slot(days=44, hour=9)
    team = create_team(client, 标题='待删除的组队', 活动地点='测试场地-T',
                       开始时间=start, 结束时间=end, 需求人数=3, 审核方式='自动通过')
    tid = team['组队ID']

    logout(client)
    login(client, 'demo3')
    client.post('/api/teams/%d/apply' % tid, json={'报名留言': '报个名再删'})

    # 非发起人删除 → 403
    denied = client.delete('/api/teams/%d' % tid)
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'FORBIDDEN'

    # 发起人删除 → 成功，报名记录由 ON DELETE CASCADE 清掉
    logout(client)
    login(client, 'demo1')
    resp = client.delete('/api/teams/%d' % tid)
    assert resp.status_code == 200
    assert resp.get_json()['data']['同时删除的报名记录'] == 1

    assert team_count(tid) == 0
    assert apply_count(tid) == 0
    ghost = client.get('/api/teams/%d' % tid)
    assert ghost.status_code == 404


# ------------------------------------------------------------
# 用例 15：列表分页与排序（招募中优先 + 开始时间升序）
# ------------------------------------------------------------
def test_case_15_pagination_and_order(client):
    login(client, 'demo1')
    base_day = 45
    for i in range(3):
        s, e = slot(days=base_day + i, hour=9)
        create_team(client, 标题='分页测试-%d' % i, 活动地点='测试场地-U%d' % i,
                    开始时间=s, 结束时间=e)

    resp = client.get('/api/teams?keyword=分页测试&size=2&page=1')
    body = resp.get_json()
    assert body['total'] == 3
    assert body['pages'] == 2
    assert len(body['data']) == 2
    # 开始时间升序：第 1 页应该是最近的两天
    assert body['data'][0]['开始时间'] < body['data'][1]['开始时间']

    resp2 = client.get('/api/teams?keyword=分页测试&size=2&page=2')
    body2 = resp2.get_json()
    assert len(body2['data']) == 1
    # 两页拼起来正好是 3 条，没有重复
    ids = [x['组队ID'] for x in body['data']] + [x['组队ID'] for x in body2['data']]
    assert len(set(ids)) == 3


# ------------------------------------------------------------
# 用例 16：场馆 / 场地目录（按运动项目联动）
# ------------------------------------------------------------
def test_case_16_venues_catalog(client):
    login(client, 'demo1')

    # 羽毛球（项目ID=2）应该有场馆，且有场地细分
    resp = client.get('/api/venues?项目ID=2')
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['运动名称'] == '羽毛球'
    assert data['分隔符'] == '·'
    venues = data['场馆']
    assert venues and venues[0]['name'] == '羽毛球馆'
    assert len(venues[0]['courts']) <= 6, '单个场馆最多 6 片场地'

    # 跑步没有"场地"概念，courts 为空
    resp = client.get('/api/venues?项目ID=3')
    assert resp.get_json()['data']['场馆'][0]['courts'] == []

    # 游泳不分区，固定「浅水区」，前端会自动选中
    resp = client.get('/api/venues?项目ID=5')
    assert resp.get_json()['data']['场馆'][0]['courts'] == ['浅水区']

    # 足球、健身同样只到场馆，不再划场地
    for sid in (4, 10):
        courts = client.get('/api/venues?项目ID=%d' % sid).get_json()['data']['场馆'][0]['courts']
        assert courts == [], '项目ID=%d 不应再分场地' % sid

    # 不传项目ID时返回全部目录（10 个运动项目）
    resp = client.get('/api/venues')
    assert len(resp.get_json()['data']['目录']) >= 10

    # 运动项目不存在 -> 404
    assert client.get('/api/venues?项目ID=9999').status_code == 404

    # 未配置场馆的运动项目走默认项，不会把表单卡死
    import venues as venues_module
    assert venues_module.venues_of('跳伞')[0]['name'] == '其他场地'


# ------------------------------------------------------------
# 用例 17：页面能渲染（顺带验证模板语法与静态资源版本号）
# ------------------------------------------------------------
def test_case_17_pages_render(client):
    # 未登录访问受保护页面 -> 跳登录页
    resp = client.get('/teams')
    assert resp.status_code == 302
    assert '/login' in resp.headers['Location']

    # 登录页渲染：会走 base.html + login.html，能把模板语法问题暴露出来
    resp = client.get('/login')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert '运动组队系统' in html
    # 静态资源带 ?v=修改时间，改了 CSS/JS 别人刷新就会重新拉
    assert 'css/app.css?v=' in html
    assert 'js/app.js?v=' in html

    # 登录后每个页面都能正常渲染
    login(client, 'demo1')
    pages = [
        ('/teams', '组队广场'),
        ('/teams/new', '发布组队'),
        ('/profile', '个人中心'),
    ]
    for path, marker in pages:
        r = client.get(path)
        assert r.status_code == 200, path
        assert marker in r.get_data(as_text=True), path

    # 页面里也要带上下拉用的场馆目录接口
    assert client.get('/api/venues?项目ID=2').status_code == 200


# ------------------------------------------------------------
# 用例 18：报名者撤销自己的报名
# ------------------------------------------------------------
def test_case_18_cancel_own_apply(client):
    login(client, 'demo1')
    start, end = slot(days=60, hour=9)
    team = create_team(client, 标题='取消报名测试', 活动地点='测试场地-V',
                       开始时间=start, 结束时间=end, 需求人数=2, 审核方式='自动通过')
    tid = team['组队ID']

    logout(client)
    login(client, 'demo2')
    assert client.post('/api/teams/%d/apply' % tid, json={}).status_code == 200

    # 取消自己的报名（已通过）→ 报名记录消失、人数回退
    resp = client.delete('/api/teams/%d/apply' % tid)
    assert resp.status_code == 200
    assert resp.get_json()['data']['已通过人数'] == 0
    assert apply_count(tid) == 0
    assert team_row(tid)['已通过人数'] == 0

    # 没报过名再取消 → 404
    resp = client.delete('/api/teams/%d/apply' % tid)
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'NOT_APPLIED'

    # 别人（demo3）调同样的接口，删的只能是他自己的记录，动不到 demo2 的
    client.post('/api/teams/%d/apply' % tid, json={})
    logout(client)
    login(client, 'demo3')
    resp = client.delete('/api/teams/%d/apply' % tid)
    assert resp.status_code == 404
    assert apply_count(tid) == 1


# ------------------------------------------------------------
# 用例 19：发起人撤销「已通过」
# ------------------------------------------------------------
def test_case_19_revoke_review(client):
    login(client, 'demo1')
    start, end = slot(days=61, hour=9)
    team = create_team(client, 标题='撤销审核测试', 活动地点='测试场地-W',
                       开始时间=start, 结束时间=end, 需求人数=1, 审核方式='发起人审核')
    tid = team['组队ID']
    uid = user_id('demo2')

    logout(client)
    login(client, 'demo2')
    client.post('/api/teams/%d/apply' % tid, json={})

    logout(client)
    login(client, 'demo1')
    # 待审核不能撤销
    resp = client.post('/api/teams/%d/applies/%d/revoke' % (tid, uid), json={})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'NOT_PASSED'

    # 通过 → 人数 1/1，状态已满
    client.put('/api/teams/%d/applies/%d' % (tid, uid), json={'报名状态': '已通过'})
    assert team_row(tid)['状态'] == '已满'

    # 撤销通过 → 退回待审核、人数归零、状态回到招募中
    resp = client.post('/api/teams/%d/applies/%d/revoke' % (tid, uid), json={})
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['已通过人数'] == 0
    assert data['状态'] == '招募中'
    row = apply_row(tid, uid)
    assert row['报名状态'] == '待审核'
    assert row['审核时间'] is None


# ------------------------------------------------------------
# 用例 20：提示顺序 + 修改时的时间防线
# ------------------------------------------------------------
def test_case_20_message_order_and_time_guards(client):
    login(client, 'demo1')
    start, end = slot(days=62, hour=9)
    team = create_team(client, 标题='提示顺序测试', 活动地点='测试场地-X',
                       开始时间=start, 结束时间=end, 需求人数=1, 审核方式='自动通过')
    tid = team['组队ID']

    logout(client)
    login(client, 'demo2')
    assert client.post('/api/teams/%d/apply' % tid, json={}).status_code == 200
    # 队伍已满，但这个人其实已经报上了 —— 应该提示「已报名」，不是「名额已满」
    resp = client.post('/api/teams/%d/apply' % tid, json={})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'ALREADY_APPLIED'

    logout(client)
    login(client, 'demo1')
    # 修改时不允许把报名截止时间改到过去
    past = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
    resp = client.put('/api/teams/%d' % tid, json=team_payload(
        标题='改截止时间', 活动地点='测试场地-X', 开始时间=start, 结束时间=end,
        报名截止时间=past, 需求人数=1))
    assert resp.status_code == 400
    assert '不能改到过去' in resp.get_json()['message']

    # 结束时间也不能改到过去（开始时间也一起挪到过去，否则会先被"结束必须晚于开始"拦掉）
    past_start = (datetime.now() - timedelta(hours=3)).strftime('%Y-%m-%dT%H:%M')
    past_end = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M')
    resp = client.put('/api/teams/%d' % tid, json=team_payload(
        标题='改结束时间', 活动地点='测试场地-X', 开始时间=past_start, 结束时间=past_end, 需求人数=1))
    assert resp.status_code == 400
    assert '结束时间不能早于当前时间' in resp.get_json()['message']


# ------------------------------------------------------------
# 用例 21：审核方式改成「自动通过」时，把待审核批量放进来
# ------------------------------------------------------------
def test_case_21_switch_to_auto_approve(client):
    login(client, 'demo1')
    start, end = slot(days=63, hour=9)
    team = create_team(client, 标题='审核方式切换', 活动地点='测试场地-Y',
                       开始时间=start, 结束时间=end, 需求人数=2, 审核方式='发起人审核')
    tid = team['组队ID']

    for who in ('demo2', 'demo3', 'demo4'):
        logout(client)
        login(client, who)
        assert client.post('/api/teams/%d/apply' % tid, json={}).status_code == 200

    logout(client)
    login(client, 'demo1')
    resp = client.put('/api/teams/%d' % tid, json=team_payload(
        标题='改成自动通过', 活动地点='测试场地-Y', 开始时间=start, 结束时间=end,
        需求人数=2, 审核方式='自动通过'))
    assert resp.status_code == 200
    # 前 2 个（按报名时间）自动通过，第 3 个仍待审核
    assert team_row(tid)['已通过人数'] == 2
    assert team_row(tid)['状态'] == '已满'
    left = db.query(
        "SELECT COUNT(*) AS c FROM `team_apply` WHERE `组队ID`=%s AND `报名状态`='待审核'",
        (tid,), one=True)
    assert left['c'] == 1


# ------------------------------------------------------------
# 用例 22：过期组队在库里被真正收尾成「已结束」
# ------------------------------------------------------------
# 用例 22：状态由数据库自己算 —— 插入即自洽（不需要应用补写）
# ------------------------------------------------------------
def test_case_22_status_is_computed_by_db(client):
    login(client, 'demo1')
    uid = user_id('demo1')

    # 直接插一条"活动时间已经过去"的组队，即使我故意写 状态='招募中'，
    # 触发器也必须把它改成「已结束」——不依赖应用层收尾
    db.execute(
        'INSERT INTO `team_info` (`发起人ID`,`项目ID`,`标题`,`开始时间`,`结束时间`,`活动地点`,`需求人数`,`状态`)'
        " VALUES (%s, 1, '历史过期组队', NOW() - INTERVAL 3 DAY, NOW() - INTERVAL 2 DAY, '测试场地-Z', 3, '招募中')",
        (uid,),
    )
    tid = db.query("SELECT `组队ID` FROM `team_info` WHERE `标题`='历史过期组队'", one=True)['组队ID']
    assert team_row(tid)['状态'] == '已结束'


# ------------------------------------------------------------
# 用例 23：报名截止时间一过，库里状态立刻是「已截止」
# ------------------------------------------------------------
def test_case_23_deadline_passed_marks_closed(client):
    login(client, 'demo1')
    uid = user_id('demo1')

    # 接口不允许把截止时间建成过去的，所以直接写库模拟"时间已经过去了"
    db.execute(
        'INSERT INTO `team_info` (`发起人ID`,`项目ID`,`标题`,`开始时间`,`结束时间`,`活动地点`,'
        '`报名截止时间`,`需求人数`,`状态`) VALUES (%s, 1, \'截止演示队\', '
        'NOW() + INTERVAL 2 DAY, NOW() + INTERVAL 2 DAY + INTERVAL 2 HOUR, '
        "\'测试场地-Q\', NOW() - INTERVAL 1 DAY, 4, '招募中')",
        (uid,),
    )
    tid = db.query("SELECT `组队ID` FROM `team_info` WHERE `标题`='截止演示队'", one=True)['组队ID']

    # 插入的时候就应该是「已截止」，而不是等应用来改
    assert team_row(tid)['状态'] == '已截止'

    # 别人看到的状态也是已截止，且不能报名
    logout(client)
    login(client, 'demo2')
    resp = client.get('/api/teams/%d' % tid)
    assert resp.status_code == 200
    row = resp.get_json()['data']
    assert row['状态'] == '已截止'
    assert row['可报名'] is False
    resp = client.post('/api/teams/%d/apply' % tid, json={})
    assert resp.status_code == 409


# ------------------------------------------------------------
# 用例 24：报名截止时间被改成过去时，状态同步跟着变
# ------------------------------------------------------------
def test_case_24_status_follows_deadline_change(client):
    login(client, 'demo1')
    start, end = slot(days=64, hour=9)
    team = create_team(client, 标题='改截止时间看状态', 活动地点='测试场地-R',
                       开始时间=start, 结束时间=end, 需求人数=4, 审核方式='发起人审核')
    tid = team['组队ID']
    assert team_row(tid)['状态'] == '招募中'

    # 用 SQL 把截止时间改到过去（接口层已经禁止，这里模拟脏数据/后台改库）
    db.execute('UPDATE `team_info` SET `报名截止时间` = NOW() - INTERVAL 1 HOUR WHERE `组队ID`=%s', (tid,))
    assert team_row(tid)['状态'] == '已截止'

    # 再改回未来 → 回到招募中
    db.execute('UPDATE `team_info` SET `报名截止时间` = NOW() + INTERVAL 1 DAY WHERE `组队ID`=%s', (tid,))
    assert team_row(tid)['状态'] == '招募中'


# ------------------------------------------------------------
# 用例 25：数据库里有定时事件在按时间维护状态
# ------------------------------------------------------------
def test_case_25_status_event_exists(client):
    import config

    login(client, 'demo1')
    row = db.query(
        "SELECT `EVENT_NAME`, `STATUS`, `INTERVAL_VALUE`, `INTERVAL_FIELD` "
        "FROM information_schema.EVENTS WHERE `EVENT_SCHEMA`=%s AND `EVENT_NAME`='ev_team_status_refresh'",
        (config.DB_NAME,),
        one=True,
    )
    assert row is not None, '库里应该有按时间维护状态的事件'
    assert row['STATUS'] in ('ENABLED', 'SLAVESIDE_DISABLED', 'DISABLED')
    assert row['INTERVAL_FIELD'] == 'MINUTE'

# ------------------------------------------------------------
# 用例 26：场馆有多片场地时，必须选到具体场地
# ------------------------------------------------------------
def test_case_26_court_is_required(client):
    login(client, 'demo1')
    start, end = slot(days=66, hour=9)

    # 乒乓球馆有 6 个球台，只填场馆 → 不合法
    resp = client.post('/api/teams', json=team_payload(
        标题='没选球台', 活动地点='乒乓球馆', 开始时间=start, 结束时间=end))
    assert resp.status_code == 400
    assert '请选到具体场地' in resp.get_json()['message']

    # 选到具体球台 → 通过
    data = create_team(client, 标题='选了球台', 活动地点='乒乓球馆·球台二',
                       开始时间=start, 结束时间=end)
    assert data['活动地点'] == '乒乓球馆·球台二'

    # 写了不存在的球台 → 不合法，并把可选项列出来
    resp = client.post('/api/teams', json=team_payload(
        标题='假球台', 活动地点='乒乓球馆·球台九', 开始时间=start, 结束时间=end))
    assert resp.status_code == 400
    assert '没有「球台九」' in resp.get_json()['message']

    # 不分场地的场馆（中心操场）：只填场馆就可以
    s2, e2 = slot(days=67, hour=9)
    t2 = create_team(client, 标题='操场跑步', 活动地点='中心操场', 开始时间=s2, 结束时间=e2)
    assert t2['活动地点'] == '中心操场'

    # 只有一个固定区域的场馆（游泳馆·浅水区）：只填场馆也放行
    s3, e3 = slot(days=68, hour=9)
    t3 = create_team(client, 标题='游泳', 活动地点='游泳馆', 开始时间=s3, 结束时间=e3, 项目ID=5)
    assert t3['活动地点'] == '游泳馆'

# ------------------------------------------------------------
# 用例 27：同一时段可以报多个，但「通过」只能有一个（先到先得）
# ------------------------------------------------------------
def test_case_27_personal_conflict_at_approval(client):
    assert config.PERSONAL_TIME_CONFLICT == 'approve', '默认档应该是 approve'

    login(client, 'demo1')
    start, end = slot(days=70, hour=9)
    # 两条时间重叠、不同地点（避开地点冲突）、都要人工审核
    a = create_team(client, 标题='时间冲突A', 活动地点='测试场地-A1',
                    开始时间=start, 结束时间=end, 需求人数=4, 审核方式='发起人审核')
    b = create_team(client, 标题='时间冲突B', 活动地点='测试场地-B1',
                    开始时间=start, 结束时间=end, 需求人数=4, 审核方式='发起人审核')
    uid = user_id('demo2')

    # 报名阶段：两条都能报（这是「能报不同项目」的核心）
    logout(client)
    login(client, 'demo2')
    assert client.post('/api/teams/%d/apply' % a['组队ID'], json={}).status_code == 200
    assert client.post('/api/teams/%d/apply' % b['组队ID'], json={}).status_code == 200

    # 通过第一条 → 成功
    logout(client)
    login(client, 'demo1')
    resp = client.put('/api/teams/%d/applies/%d' % (a['组队ID'], uid), json={'报名状态': '已通过'})
    assert resp.status_code == 200

    # 通过第二条 → 被拦（先到先得），且数据一点没动
    resp = client.put('/api/teams/%d/applies/%d' % (b['组队ID'], uid), json={'报名状态': '已通过'})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body['code'] == 'PERSONAL_TIME_CONFLICT'
    assert '时间冲突A' in body['message']
    assert apply_row(b['组队ID'], uid)['报名状态'] == '待审核'
    assert team_row(b['组队ID'])['已通过人数'] == 0

    # 被拦之后还能正常「拒绝」，说明不是把接口堵死了
    resp = client.put('/api/teams/%d/applies/%d' % (b['组队ID'], uid), json={'报名状态': '已拒绝'})
    assert resp.status_code == 200


# ------------------------------------------------------------
# 用例 28：「自动通过」的队伍，报名那一刻就得拦（它没有审批环节）
# ------------------------------------------------------------
def test_case_28_personal_conflict_on_auto_approve(client):
    login(client, 'demo1')
    start, end = slot(days=72, hour=9)
    a = create_team(client, 标题='自动通过甲', 活动地点='测试场地-A2',
                    开始时间=start, 结束时间=end, 需求人数=4, 审核方式='自动通过')
    b = create_team(client, 标题='自动通过乙', 活动地点='测试场地-B2',
                    开始时间=start, 结束时间=end, 需求人数=4, 审核方式='自动通过')

    logout(client)
    login(client, 'demo2')
    assert client.post('/api/teams/%d/apply' % a['组队ID'], json={}).status_code == 200
    resp = client.post('/api/teams/%d/apply' % b['组队ID'], json={})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'PERSONAL_TIME_CONFLICT'
    assert resp.get_json()['message'].find('自动通过甲') >= 0


# ------------------------------------------------------------
# 用例 29：报完名之后对方发起人「手工改库」也会被触发器拦住
# ------------------------------------------------------------
def test_case_29_personal_conflict_trigger(client):
    login(client, 'demo1')
    start, end = slot(days=74, hour=9)
    a = create_team(client, 标题='触发器甲', 活动地点='测试场地-A3',
                    开始时间=start, 结束时间=end, 需求人数=4, 审核方式='发起人审核')
    b = create_team(client, 标题='触发器乙', 活动地点='测试场地-B3',
                    开始时间=start, 结束时间=end, 需求人数=4, 审核方式='发起人审核')
    uid = user_id('demo2')

    logout(client)
    login(client, 'demo2')
    client.post('/api/teams/%d/apply' % a['组队ID'], json={})
    client.post('/api/teams/%d/apply' % b['组队ID'], json={})

    logout(client)
    login(client, 'demo1')
    client.put('/api/teams/%d/applies/%d' % (a['组队ID'], uid), json={'报名状态': '已通过'})

    # 绕过接口直接改库 → 触发器必须拦住（这是并发下的最后一道防线）
    with pytest.raises(pymysql.err.OperationalError) as excinfo:
        db.execute(
            "UPDATE `team_apply` SET `报名状态`='已通过' WHERE `组队ID`=%s AND `用户ID`=%s",
            (b['组队ID'], uid),
        )
    assert '时间冲突' in str(excinfo.value)
    assert apply_row(b['组队ID'], uid)['报名状态'] == '待审核'


# ------------------------------------------------------------
# 用例 30：撤销之后可以重新报、也能重新通过
# ------------------------------------------------------------
def test_case_30_cancel_then_another_passes(client):
    login(client, 'demo1')
    start, end = slot(days=76, hour=9)
    a = create_team(client, 标题='撤销甲的局', 活动地点='测试场地-A4',
                    开始时间=start, 结束时间=end, 需求人数=2, 审核方式='自动通过')
    b = create_team(client, 标题='撤销乙的局', 活动地点='测试场地-B4',
                    开始时间=start, 结束时间=end, 需求人数=2, 审核方式='发起人审核')
    uid = user_id('demo2')

    logout(client)
    login(client, 'demo2')
    client.post('/api/teams/%d/apply' % a['组队ID'], json={})   # 已通过

    # 他自己撤销第一条，就可以去第二条了
    assert client.delete('/api/teams/%d/apply' % a['组队ID']).status_code == 200
    resp = client.post('/api/teams/%d/apply' % b['组队ID'], json={})
    assert resp.status_code == 200

    logout(client)
    login(client, 'demo1')
    resp = client.put('/api/teams/%d/applies/%d' % (b['组队ID'], uid), json={'报名状态': '已通过'})
    assert resp.status_code == 200

# ------------------------------------------------------------
# 用例 31：同时「已满」和「已截止」时，显示「已截止」
# ------------------------------------------------------------
def test_case_31_closed_outranks_full(client):
    login(client, 'demo1')
    uid = user_id('demo1') if False else None
    start, end = slot(days=78, hour=9)

    # 需求 1 人 + 报名截止时间已过 + 已有 1 人通过 → 两个条件同时成立
    db.execute(
        'INSERT INTO `team_info` (`发起人ID`,`项目ID`,`标题`,`开始时间`,`结束时间`,`活动地点`,'
        '`报名截止时间`,`需求人数`,`已通过人数`,`状态`) VALUES (%s, 1, \'又满又截止\', '
        'NOW() + INTERVAL 2 DAY, NOW() + INTERVAL 2 DAY + INTERVAL 2 HOUR, '
        "\'测试场地-ZZ\', NOW() - INTERVAL 1 DAY, 1, 1, '招募中')",
        (user_id('demo1'),),
    )
    tid = db.query("SELECT `组队ID` FROM `team_info` WHERE `标题`='又满又截止'", one=True)['组队ID']

    # 触发器算出来的状态应该是「已截止」，不是「已满」
    assert team_row(tid)['状态'] == '已截止'

    # 把截止时间改到未来 → 这时才轮到「已满」
    db.execute('UPDATE `team_info` SET `报名截止时间` = NOW() + INTERVAL 1 DAY WHERE `组队ID`=%s', (tid,))
    assert team_row(tid)['状态'] == '已满'


def test_reschedule_checks_confirmed_members(client):
    login(client, 'demo1')
    start_a, end_a = slot(days=171)
    start_b, end_b = slot(days=172)
    first = team_payload(活动地点='改期校验场地甲', 开始时间=start_a, 结束时间=end_a)
    a = create_team(client, **first)['组队ID']
    b = create_team(client, 标题='钟同学目标时段活动', 活动地点='改期校验场地乙',
                    开始时间=start_b, 结束时间=end_b)['组队ID']
    c = create_team(client, 标题='潘同学目标时段活动', 活动地点='改期校验场地丙',
                    开始时间=start_b, 结束时间=end_b)['组队ID']
    uid = login(client, 'demo2')
    for team_id in (a, b):
        assert client.post(f'/api/teams/{team_id}/apply', json={}).status_code == 200
    second_uid = login(client, 'demo3')
    for team_id in (a, c):
        assert client.post(f'/api/teams/{team_id}/apply', json={}).status_code == 200
    free_uid = login(client, 'demo4')
    assert client.post(f'/api/teams/{a}/apply', json={}).status_code == 200
    proposed = {**first, '开始时间': start_b, '结束时间': end_b}
    forbidden = client.put(f'/api/teams/{a}', json=proposed)
    assert forbidden.status_code == 403 and '冲突成员' not in forbidden.get_json()

    login(client, 'demo1')
    response = client.put(f'/api/teams/{a}', json=proposed)
    assert response.status_code == 409
    payload = response.get_json()
    assert payload['code'] == 'PERSONAL_TIME_CONFLICT'
    conflicts = {member['用户ID']: member for member in payload['冲突成员']}
    assert set(conflicts) == {uid, second_uid}
    assert conflicts[uid]['用户名'] == 'demo2'
    assert conflicts[uid]['冲突活动'] == [{
        '标题': '钟同学目标时段活动',
        '开始时间': datetime.fromisoformat(start_b).isoformat(' '),
        '结束时间': datetime.fromisoformat(end_b).isoformat(' '),
    }]
    assert conflicts[second_uid]['冲突活动'][0]['标题'] == '潘同学目标时段活动'
    assert all(set(member) == {'用户ID', '姓名', '用户名', '冲突活动'} for member in conflicts.values())
    assert team_row(a)['开始时间'] == datetime.fromisoformat(start_a)
    assert [apply_row(team_id, uid)['报名状态'] for team_id in (a, b)] == ['已通过', '已通过']
    assert team_row(a)['已通过人数'] == 3

    for user in conflicts:
        assert client.post(f'/api/teams/{a}/applies/{user}/revoke').status_code == 200
    assert client.put(f'/api/teams/{a}', json=proposed).status_code == 200
    assert team_row(a)['开始时间'] == datetime.fromisoformat(start_b)
    assert team_row(a)['已通过人数'] == 1
    assert apply_row(a, free_uid)['报名状态'] == '已通过'
    assert apply_row(b, uid)['报名状态'] == '已通过'
    assert apply_row(c, second_uid)['报名状态'] == '已通过'


def test_reopen_checks_confirmed_members(client):
    login(client, 'demo1')
    start, end = slot(days=173)
    a = create_team(client, 活动地点='恢复校验场地甲', 开始时间=start, 结束时间=end)['组队ID']
    b = create_team(client, 活动地点='恢复校验场地乙', 开始时间=start, 结束时间=end)['组队ID']
    uid = login(client, 'demo2')
    assert client.post(f'/api/teams/{a}/apply', json={}).status_code == 200
    login(client, 'demo1')
    assert client.post(f'/api/teams/{a}/cancel').status_code == 200
    login(client, 'demo2')
    assert client.post(f'/api/teams/{b}/apply', json={}).status_code == 200
    login(client, 'demo1')
    response = client.post(f'/api/teams/{a}/reopen')
    assert response.status_code == 409
    assert response.get_json()['code'] == 'PERSONAL_TIME_CONFLICT'
    assert team_row(a)['状态'] == '已取消'
    assert apply_row(a, uid)['报名状态'] == '已通过'


@pytest.mark.parametrize('closed_state', ['已取消', '已结束'])
def test_closed_team_rejects_audit_changes(client, closed_state):
    login(client, 'demo1')
    start, end = slot(days=174)
    tid = create_team(client, 活动地点='审核状态' + closed_state, 开始时间=start, 结束时间=end,
                      审核方式='发起人审核')['组队ID']
    pending = login(client, 'demo2')
    assert client.post(f'/api/teams/{tid}/apply', json={}).status_code == 200
    approved = login(client, 'demo3')
    assert client.post(f'/api/teams/{tid}/apply', json={}).status_code == 200
    login(client, 'demo1')
    assert client.put(f'/api/teams/{tid}/applies/{approved}', json={'报名状态': '已通过'}).status_code == 200

    if closed_state == '已取消':
        assert client.post(f'/api/teams/{tid}/cancel').status_code == 200
    else:
        db.execute(
            'UPDATE `team_info` SET `开始时间`=DATE_SUB(NOW(), INTERVAL 2 HOUR), '
            '`结束时间`=DATE_SUB(NOW(), INTERVAL 1 HOUR) WHERE `组队ID`=%s',
            (tid,),
        )
    for decision in ('已通过', '已拒绝'):
        response = client.put(f'/api/teams/{tid}/applies/{pending}', json={'报名状态': decision})
        assert response.status_code == 409
    assert client.post(f'/api/teams/{tid}/applies/{approved}/revoke').status_code == 409
    assert team_row(tid)['已通过人数'] == 1
    assert apply_row(tid, pending)['报名状态'] == '待审核'
    assert apply_row(tid, approved)['报名状态'] == '已通过'


def test_auto_pass_looks_past_conflicting_candidate(client):
    login(client, 'demo1')
    start, end = slot(days=175)
    a = create_team(client, 活动地点='批量已确认场地', 开始时间=start, 结束时间=end)['组队ID']
    pending_team = team_payload(活动地点='批量待审核场地', 开始时间=start, 结束时间=end,
                                审核方式='发起人审核', 需求人数=1)
    b = create_team(client, **pending_team)['组队ID']
    first = login(client, 'demo2')
    assert client.post(f'/api/teams/{a}/apply', json={}).status_code == 200
    assert client.post(f'/api/teams/{b}/apply', json={}).status_code == 200
    second = login(client, 'demo3')
    assert client.post(f'/api/teams/{b}/apply', json={}).status_code == 200
    db.execute(
        'UPDATE `team_apply` SET `报名时间`=DATE_SUB(NOW(), INTERVAL 1 MINUTE) '
        'WHERE `组队ID`=%s AND `用户ID`=%s',
        (b, first),
    )
    login(client, 'demo1')
    response = client.put(f'/api/teams/{b}', json={**pending_team, '审核方式': '自动通过'})
    assert response.status_code == 200, response.get_json()
    assert apply_row(b, first)['报名状态'] == '待审核'
    assert apply_row(b, second)['报名状态'] == '已通过'
    assert team_row(b)['已通过人数'] == 1
    assert team_row(b)['状态'] == '已满'


def test_application_private_fields_visible_only_to_owner_and_applicant(client):
    login(client, 'demo1')
    start, end = slot(days=176)
    tid = create_team(client, 活动地点='名单隐私场地', 开始时间=start, 结束时间=end,
                      审核方式='发起人审核')['组队ID']
    uid = login(client, 'demo2')
    assert client.post(f'/api/teams/{tid}/apply', json={'报名留言': '私人留言'}).status_code == 200
    login(client, 'demo1')
    assert client.put(f'/api/teams/{tid}/applies/{uid}', json={
        '报名状态': '已通过', '审核备注': '私人备注'
    }).status_code == 200

    for username, may_see_private_fields in [('demo1', True), ('demo2', True), ('demo3', False)]:
        login(client, username)
        row = client.get(f'/api/teams/{tid}/applies').get_json()['data']['名单'][0]
        assert row['报名状态'] == '已通过'
        assert (row['报名留言'], row['审核备注']) == (
            ('私人留言', '私人备注') if may_see_private_fields else (None, None)
        )
        assert bool(row['手机号']) == may_see_private_fields


def test_team_statistics_are_filtered_and_independent_of_page(client):
    login(client, 'demo1')
    start, end = slot(days=177)
    for number in range(11):
        tid = create_team(client, 标题=f'汇总用例甲 {number}', 活动地点=f'汇总场地 {number}',
                          开始时间=start, 结束时间=end, 需求人数=1, 审核方式='发起人审核')['组队ID']
    create_team(client, 标题='不匹配活动', 活动地点='其他汇总场地', 开始时间=start, 结束时间=end)
    uid = login(client, 'demo2')
    assert client.post(f'/api/teams/{tid}/apply', json={}).status_code == 200
    login(client, 'demo1')
    assert client.put(f'/api/teams/{tid}/applies/{uid}', json={'报名状态': '已拒绝'}).status_code == 200
    login(client, 'demo2')
    for page in (1, 2):
        response = client.get('/api/teams', query_string={'keyword': '汇总用例甲', 'page': page, 'size': 10})
        result = response.get_json()
        assert len(result['data']) == (10 if page == 1 else 1)
        assert result['counts'] == {'total': 11, 'open_count': 11, 'full_count': 0, 'participating_count': 0}


def test_two_organizers_cannot_confirm_same_applicant_concurrently(client, flask_app):
    start, end = slot(days=178)
    owners = ['demo1', 'demo4']
    ids = []
    for username in owners:
        login(client, username)
        ids.append(create_team(client, 活动地点='并发审核 ' + username, 开始时间=start, 结束时间=end,
                               审核方式='发起人审核')['组队ID'])
    uid = login(client, 'demo2')
    for tid in ids:
        assert client.post(f'/api/teams/{tid}/apply', json={}).status_code == 200

    barrier = threading.Barrier(2)

    def review(username, tid):
        with flask_app.test_client() as another:
            login(another, username)
            barrier.wait(timeout=10)
            reply = another.put(f'/api/teams/{tid}/applies/{uid}', json={'报名状态': '已通过'})
            return reply.status_code, reply.get_json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(review, username, tid) for username, tid in zip(owners, ids)]
        assert sorted(future.result(timeout=20)[0] for future in futures) == [200, 409]
    assert sorted(team_row(tid)['已通过人数'] for tid in ids) == [0, 1]


def test_concurrent_create_keeps_one_booking_for_a_court(client, flask_app):
    start, end = slot(days=179)
    barrier = threading.Barrier(2)

    def publish(username):
        with flask_app.test_client() as client:
            login(client, username)
            barrier.wait(timeout=10)
            response = client.post('/api/teams', json=team_payload(
                活动地点='并发占场测试场地', 开始时间=start, 结束时间=end,
            ))
            return response.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, ('demo1', 'demo4')))
    assert sorted(results) == [200, 409]
    login(client, 'demo1')
    assert db.query(
        'SELECT COUNT(*) AS c FROM `team_info` WHERE `活动地点`=%s',
        ('并发占场测试场地',), one=True,
    )['c'] == 1


def test_invalid_input_is_reported_without_saving(client):
    login(client, 'demo1')
    for overrides in ({'标题': []}, {'公告内容': {'消息': '应为文本'}}, {'需求人数': 1.5}):
        response = client.post('/api/teams', json=team_payload(**overrides))
        assert response.status_code == 400
        assert response.get_json()['code'] == 'VALIDATION'
    before = client.get('/api/auth/me').get_json()['data']['邮箱']
    response = client.put('/api/auth/profile', json={'邮箱': '没有分隔符'})
    assert response.status_code == 400
    assert client.get('/api/auth/me').get_json()['data']['邮箱'] == before


def test_reinitializing_existing_database_preserves_records(client):
    from init_db import init_database

    login(client, 'demo1')
    start, end = slot(days=180)
    tid = create_team(client, 活动地点='二次初始化测试场地', 开始时间=start, 结束时间=end)['组队ID']
    init_database()
    assert team_count(tid) == 1


def test_concurrent_reschedule_preserves_confirmed_members_schedule(client, flask_app):
    owners = ('demo1', 'demo4')
    teams = []
    for day, username in enumerate(owners, start=181):
        login(client, username)
        start, end = slot(days=day)
        payload = team_payload(活动地点='并发改期场地 ' + username, 开始时间=start, 结束时间=end)
        teams.append((create_team(client, **payload)['组队ID'], payload))
    login(client, 'demo2')
    for tid, _ in teams:
        assert client.post(f'/api/teams/{tid}/apply', json={}).status_code == 200

    start, end = slot(days=183)
    barrier = threading.Barrier(2)

    def reschedule(username, tid, payload):
        with flask_app.test_client() as another:
            login(another, username)
            barrier.wait(timeout=10)
            response = another.put(f'/api/teams/{tid}', json={**payload, '开始时间': start, '结束时间': end})
            return response.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(reschedule, username, tid, payload)
                    for username, (tid, payload) in zip(owners, teams)]
        assert sorted(attempt.result(timeout=20) for attempt in attempts) == [200, 409]
    assert sum(team_row(tid)['开始时间'] == datetime.fromisoformat(start) for tid, _ in teams) == 1
