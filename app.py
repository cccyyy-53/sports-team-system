# -*- coding: utf-8 -*-
"""
运动组队系统 · Flask 后端
=========================================
接口清单
  POST   /api/auth/login              登录（带失败次数限流）
  POST   /api/auth/logout             退出
  POST   /api/auth/register           注册
  GET    /api/auth/me                 当前登录用户
  PUT    /api/auth/profile            修改个人信息
  GET    /api/sports                  运动项目下拉数据
  GET    /api/teams                   组队列表（筛选 + 分页 + 排序）
  POST   /api/teams                   发布组队（同时间同地点会被数据库触发器拦截）
  GET    /api/teams/<id>              组队详情
  PUT    /api/teams/<id>              修改组队（仅发起人）
  DELETE /api/teams/<id>              删除组队（仅发起人；报名记录由外键 CASCADE 清理）
  POST   /api/teams/<id>/cancel       取消组队（仅发起人）
  POST   /api/teams/<id>/reopen       恢复已取消的组队（仅发起人；会重新做冲突检测）
  POST   /api/teams/<id>/apply        报名（查满额 + 自动通过 / 待审核；已拒绝可重新报名）
  GET    /api/teams/<id>/applies      报名名单
  PUT    /api/teams/<id>/applies/read 把该组队的报名标记为已读（仅发起人/管理员）
  PUT    /api/teams/<id>/applies/<uid> 审核报名（通过后人数 +1，满额改状态）
  GET    /api/my/teams                我发起的 / 我报名的

统一返回格式：{"ok": true, "data": ...} 或 {"ok": false, "code": "...", "message": "..."}
"""
import os
import secrets
import threading
import time
import traceback
from datetime import datetime
from urllib.parse import urlparse

import pymysql
from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

import config
import db
import venues
from security import hash_password, verify_password

app = Flask(__name__)
app.config['SECRET_KEY'] = config.SECRET_KEY
app.config['JSON_AS_ASCII'] = False
app.json.ensure_ascii = False
# 改了模板/静态文件之后，别人刷新就能看到最新版：
#   TEMPLATES_AUTO_RELOAD      HTML 改动不用重启服务（Jinja 默认会把编译结果缓存住）
#   ?v=修改时间                静态文件 URL 带版本号，文件一变 URL 就变
# 因此这里可以放心地让浏览器缓存静态资源：URL 变了浏览器自然会重新下载。
# （早先设成 0 是错的 —— 走公网隧道时每个页面都要重新下 7 个 CSS/JS，
#   每个都吃一轮延迟，页面能卡十几秒）
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400
# 会话 cookie 加固：禁止 JS 读取；本地 http 演示不能开 Secure，故不设
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'


@app.template_global()
def static_url(filename):
    """给静态文件拼上「修改时间」作为版本号。

    文件一改，URL 里的 v 就变，浏览器必然重新下载，
    不会出现"我 CSS 改了但别人看到的还是旧的"。
    """
    try:
        version = int(os.path.getmtime(os.path.join(app.static_folder, filename)))
    except OSError:
        version = 0
    return url_for('static', filename=filename, v=version)


# ============================================================
# 通用工具
# ============================================================

STATUS_LIST = ('招募中', '已满', '已截止', '已结束', '已取消')
AUDIT_MODES = ('自动通过', '发起人审核')
LEVELS = ('新手', '进阶', '高手')
PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100

# 列表/详情里对外展示的「状态」：库里存的是历史状态，展示时把「已过期但还没被收尾」
# 的组队派生成「已结束」，这样不需要在读接口里 UPDATE 数据库。
STATUS_EXPR = (
    "(CASE WHEN t.`状态` IN ('招募中','已满','已截止') AND t.`结束时间` <= NOW() "
    "THEN '已结束' ELSE t.`状态` END)"
)
STATUS_ORDER = (
    "CASE " + STATUS_EXPR + " "
    "WHEN '招募中' THEN 0 WHEN '已满' THEN 1 WHEN '已截止' THEN 2 " "WHEN '已结束' THEN 3 ELSE 4 END"
)

# 登录失败限流：{ 用户名: [失败次数, 首次失败时间戳] }，线程安全
_LOGIN_FAILS = {}
_LOGIN_LOCK = threading.Lock()
LOGIN_MAX_FAILS = 8
LOGIN_WINDOW_SECONDS = 600


class ApiError(Exception):
    """业务异常：统一转成 {ok:false, code, message} 的 JSON 响应。"""

    def __init__(self, message, status=400, code='BAD_REQUEST', extra=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.extra = extra or {}

    def to_dict(self):
        payload = {'ok': False, 'code': self.code, 'message': self.message}
        payload.update(self.extra)
        return payload


def ok(data=None, message='操作成功', **extra):
    payload = {'ok': True, 'message': message}
    if data is not None:
        payload['data'] = data
    payload.update(extra)
    return jsonify(payload)


def fail(message, status=400, code='BAD_REQUEST', extra=None):
    return jsonify(ApiError(message, status, code, extra).to_dict()), status


def normalize_place(value):
    """活动地点规范化：去首尾空白，把内部的半角/全角空格折叠成一个半角空格。

    这样 "体育馆   篮球场 " 与 "体育馆 篮球场" 会以同一个字符串入库；
    触发器里再对「去掉全部空格后的形式」做比较，堵住靠加空格绕过冲突检测的漏洞。
    """
    text = (value or '').replace('\u3000', ' ').strip()
    return ' '.join(text.split())


def fmt_datetime(value):
    """datetime → '2026-12-06 19:00:00'（精确到秒，时间戳要看得到秒），空值返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value)



def parse_datetime(value, field_name):
    """前端 <input type="datetime-local"> 传的是 2026-12-06T19:00，这里统一解析。"""
    if value is None or str(value).strip() == '':
        raise ApiError('%s 不能为空' % field_name, 400, 'VALIDATION')
    text = str(value).strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ApiError('%s 格式不正确，应为 2026-12-06 19:00 这种形式' % field_name, 400, 'VALIDATION')


def to_int(value, field_name, default=None, minimum=None, maximum=None):
    if value is None or str(value).strip() == '':
        if default is not None:
            return default
        raise ApiError('%s 不能为空' % field_name, 400, 'VALIDATION')
    if isinstance(value, bool) or isinstance(value, float) and not value.is_integer():
        raise ApiError('%s 必须是整数' % field_name, 400, 'VALIDATION')
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ApiError('%s 必须是整数' % field_name, 400, 'VALIDATION')
    if minimum is not None and number < minimum:
        raise ApiError('%s 不能小于 %d' % (field_name, minimum), 400, 'VALIDATION')
    if maximum is not None and number > maximum:
        raise ApiError('%s 不能大于 %d' % (field_name, maximum), 400, 'VALIDATION')
    return number


def optional_text(value, field_name, max_len=None):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError('%s 必须是文本' % field_name, 400, 'VALIDATION')
    text = value.strip()
    if max_len and len(text) > max_len:
        raise ApiError('%s最多 %d 个字符' % (field_name, max_len), 400, 'VALIDATION')
    return text or None


def require_text(value, field_name, max_len=None):
    text = optional_text(value, field_name, max_len)
    if not text:
        raise ApiError('%s 不能为空' % field_name, 400, 'VALIDATION')
    return text


def body():
    """兼容 JSON 与表单提交。"""
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return request.form.to_dict()


def translate_db_error(exc):
    """把数据库层的报错翻译成用户看得懂的话（冲突检测、唯一键、CHECK 约束）。"""
    code = exc.args[0] if exc.args else None
    raw = str(exc.args[1]) if len(exc.args) > 1 else str(exc)

    if code == 1644:
        # 触发器 SIGNAL SQLSTATE '45000' 抛出来的消息，原样展示最准确
        message = raw.split(': ', 1)[-1] if raw.startswith('(') else raw
        if message.startswith('时间冲突'):
            # 个人时间冲突那个触发器抛的，不能提示"换个地点"
            return ApiError(
                message,
                409,
                'PERSONAL_TIME_CONFLICT',
                {'detail': raw, 'hint': '同一个人同一时段只能参加一场活动，先到先得。'},
            )
        return ApiError(
            message or '冲突检测失败：同一时间同一地点已有其他组队',
            409,
            'TIME_PLACE_CONFLICT',
            {'detail': raw, 'hint': '请更换活动地点，或把时间错开后再发布。'},
        )
    if code == 1062:
        if '用户名' in raw:
            return ApiError('这个用户名已经有人用了，换一个试试', 409, 'DUPLICATE_USERNAME')
        return ApiError('同一条记录已存在，无需重复提交', 409, 'DUPLICATE_KEY', {'detail': raw})
    if code == 3819:
        return ApiError(
            '数据校验没通过：已通过人数不能超过需求人数（可能是把需求人数改小了）',
            409,
            'CHECK_CONSTRAINT',
            {'detail': raw},
        )
    if code == 1452:
        return ApiError('关联数据不存在（用户或运动项目已被删除）', 400, 'FK_MISSING', {'detail': raw})
    if code == 1451:
        return ApiError('这条数据被其他记录引用，暂时不能删除', 409, 'FK_REFERENCED', {'detail': raw})
    if code == 1406:
        return ApiError(
            '某个字段超过长度限制了：标题≤100、地点≤200、公告≤200、报名留言/审核备注≤200',
            400,
            'DATA_TOO_LONG',
            {'detail': raw},
        )
    if code == 1048:
        return ApiError('有必填字段没填（数据库不允许为空）', 400, 'NOT_NULL', {'detail': raw})
    if code == 1264:
        return ApiError('数字超出字段允许的范围', 400, 'OUT_OF_RANGE', {'detail': raw})
    if code == 4025:
        return ApiError('数据校验没通过：数据库的 CHECK 约束拒绝了这次写入', 409, 'CHECK_CONSTRAINT', {'detail': raw})
    if code in (1205, 1213):
        return ApiError('这条数据正在被其他操作修改，请刷新后重试', 409, 'CONCURRENT_UPDATE')
    return None


# ============================================================
# 登录态
# ============================================================

UNSAFE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')


def check_same_origin():
    """同源校验，防 CSRF。

    带 Origin / Referer 的写请求，其 host 必须与本站一致；两个头都没有的
    （curl、pytest 客户端等）放行，避免把接口测试挡在门外。
    """
    source = request.headers.get('Origin') or request.headers.get('Referer')
    if not source:
        return
    netloc = urlparse(source).netloc
    if netloc and netloc != request.host:
        raise ApiError('拒绝跨站请求：Origin 与本站不一致', 403, 'CROSS_SITE_BLOCKED')


_LAST_SWEEP = 0.0
SWEEP_INTERVAL = 5.0
_EVENT_READY = False


def ensure_status_event():
    """尽量把 MySQL 的事件调度器打开。

    库里有个 EVENT `ev_team_status_refresh`，每分钟按时间重算状态。
    调度器默认是 OFF 的，`SET GLOBAL event_scheduler=ON` 需要 SUPER 权限
    （课程环境一般用 root，没问题）；没有权限就跳过，靠下面的兜底收尾。
    """
    global _EVENT_READY
    if _EVENT_READY:
        return
    _EVENT_READY = True
    try:
        db.execute("SET GLOBAL event_scheduler = ON")
    except Exception:
        pass


def sweep_finished_teams():
    """把「结束时间已过、但库里状态还停在招募中/已满」的组队，真正收尾成「已结束」。

    `状态` 的权威来源是数据库自己：
      · 任何人写一行（页面 / SQL / Navicat），BEFORE INSERT/UPDATE 触发器都会按
        「取消标记 + 时间 + 人数」重算状态；
      · 时间自己流逝（没人写）时，由 EVENT `ev_team_status_refresh` 每分钟扫一遍。
    所以这个函数只是**兜底**：万一事件调度器没开（没有 SUPER 权限），
    应用在请求时再补一次，保证页面和库不会出现"截止了还写招募中"。
    """
    global _LAST_SWEEP
    now = time.time()
    if now - _LAST_SWEEP < SWEEP_INTERVAL:
        return
    _LAST_SWEEP = now
    ensure_status_event()
    try:
        # 和库里那条 EVENT 用完全相同的 CASE，避免两处规则各说各话。
        # 优先级：已取消（人工，保持）> 已结束 > 已截止 > 已满 > 招募中
        case = (
            "CASE WHEN `结束时间` <= NOW() THEN '已结束' "
            "WHEN `报名截止时间` IS NOT NULL AND `报名截止时间` <= NOW() THEN '已截止' "
            "WHEN `已通过人数` >= `需求人数` THEN '已满' "
            "ELSE '招募中' END"
        )
        db.execute(
            "UPDATE `team_info` SET `状态` = " + case + " "
            "WHERE `状态` <> '已取消' AND `状态` <> " + case
        )
    except Exception:
        # 收尾失败不能影响正常请求；真出问题用 manage.py close-expired 手动处理
        pass


@app.before_request
def load_current_user():
    # 静态资源直接放行：一个页面要拉 6~8 个 css/js，之前每个请求都会建一次数据库连接
    if request.path.startswith('/static/'):
        return None

    sweep_finished_teams()

    if request.method in UNSAFE_METHODS:
        check_same_origin()

    g.user = None
    uid = session.get('user_id')
    if uid:
        row = db.query(
            'SELECT `用户ID`,`用户名`,`真实姓名`,`性别`,`手机号`,`邮箱`,`角色`,`账号状态`,`注册时间`'
            ' FROM `sys_user` WHERE `用户ID`=%s',
            (uid,),
            one=True,
        )
        if row and row['账号状态'] == '正常':
            g.user = row
        else:
            session.clear()


def current_user():
    if not g.get('user'):
        raise ApiError('请先登录', 401, 'UNAUTHORIZED')
    return g.user


@app.teardown_appcontext
def teardown(exc):
    db.close_conn(exc)


@app.context_processor
def inject_user():
    user = None
    if g.get('user'):
        user = {
            'id': g.user['用户ID'],
            'username': g.user['用户名'],
            'name': g.user['真实姓名'] or g.user['用户名'],
            'role': g.user['角色'],
        }
    return {'current_user': user}


# ============================================================
# 页面路由
# ============================================================

@app.route('/')
def index():
    return redirect(url_for('page_teams') if g.user else url_for('page_login'))


@app.route('/login')
def page_login():
    if g.user:
        return redirect(url_for('page_teams'))
    return render_template('login.html', page='login')


@app.route('/teams')
def page_teams():
    if not g.user:
        return redirect(url_for('page_login'))
    return render_template('teams.html', page='teams')


@app.route('/teams/new')
def page_team_new():
    if not g.user:
        return redirect(url_for('page_login'))
    return render_template('team_form.html', page='teams', mode='new', team_id=None)


@app.route('/teams/<int:team_id>/edit')
def page_team_edit(team_id):
    if not g.user:
        return redirect(url_for('page_login'))
    return render_template('team_form.html', page='teams', mode='edit', team_id=team_id)


@app.route('/teams/<int:team_id>/applies')
def page_applies(team_id):
    if not g.user:
        return redirect(url_for('page_login'))
    return render_template('applies.html', page='teams', team_id=team_id)


@app.route('/profile')
def page_profile():
    if not g.user:
        return redirect(url_for('page_login'))
    return render_template('profile.html', page='profile')


# ============================================================
# 认证接口
# ============================================================

def _login_guard(username):
    """登录限流：同一用户名 10 分钟内失败 8 次，先锁一会儿。"""
    now = time.time()
    with _LOGIN_LOCK:
        entry = _LOGIN_FAILS.get(username)
        if not entry:
            return
        fails, first_ts = entry
        if now - first_ts > LOGIN_WINDOW_SECONDS:
            _LOGIN_FAILS.pop(username, None)
            return
        if fails >= LOGIN_MAX_FAILS:
            raise ApiError(
                '这个人名连续登录失败太多次了，请 %d 分钟后再试' % (LOGIN_WINDOW_SECONDS // 60),
                429,
                'TOO_MANY_ATTEMPTS',
            )


def _login_fail(username):
    now = time.time()
    with _LOGIN_LOCK:
        entry = _LOGIN_FAILS.get(username)
        if not entry or now - entry[1] > LOGIN_WINDOW_SECONDS:
            _LOGIN_FAILS[username] = [1, now]
        else:
            entry[0] += 1


def _login_ok(username):
    with _LOGIN_LOCK:
        _LOGIN_FAILS.pop(username, None)


@app.post('/api/auth/login')
def api_login():
    data = body()
    username = require_text(data.get('用户名') or data.get('username'), '用户名', 50)
    password = data.get('密码') or data.get('password') or ''
    if not isinstance(password, str):
        raise ApiError('密码必须是文本', 400, 'VALIDATION')
    if not password:
        raise ApiError('密码不能为空', 400, 'VALIDATION')

    _login_guard(username)

    row = db.query('SELECT * FROM `sys_user` WHERE `用户名`=%s', (username,), one=True)
    if not row or not verify_password(password, row['盐值'], row['密码哈希']):
        _login_fail(username)
        raise ApiError('用户名或密码不正确', 401, 'LOGIN_FAILED')
    if row['账号状态'] != '正常':
        raise ApiError('该账号已被封禁，请联系管理员', 403, 'ACCOUNT_BANNED')

    _login_ok(username)
    session.permanent = True
    session['user_id'] = row['用户ID']
    return ok(
        {
            '用户ID': row['用户ID'],
            '用户名': row['用户名'],
            '真实姓名': row['真实姓名'],
            '角色': row['角色'],
        },
        '登录成功',
    )


@app.post('/api/auth/logout')
def api_logout():
    session.clear()
    return ok(None, '已退出登录')


@app.post('/api/auth/register')
def api_register():
    data = body()
    username = require_text(data.get('用户名'), '用户名', 50)
    password = data.get('密码') or ''
    if not isinstance(password, str):
        raise ApiError('密码必须是文本', 400, 'VALIDATION')
    if len(password) < 6:
        raise ApiError('密码至少 6 位', 400, 'VALIDATION')
    real_name = require_text(data.get('真实姓名') or username, '真实姓名', 50)
    gender = data.get('性别') or '保密'
    if gender not in ('男', '女', '保密'):
        raise ApiError('性别取值不合法', 400, 'VALIDATION')
    phone = optional_text(data.get('手机号'), '手机号', 20)
    email = optional_text(data.get('邮箱'), '邮箱', 100)
    if email and '@' not in email:
        raise ApiError('邮箱格式不正确', 400, 'VALIDATION')

    salt = secrets.token_hex(8)
    try:
        with db.get_conn().cursor() as cur:
            cur.execute(
                'INSERT INTO `sys_user` (`用户名`,`密码哈希`,`盐值`,`真实姓名`,`性别`,`手机号`,`邮箱`)'
                ' VALUES (%s,%s,%s,%s,%s,%s,%s)',
                (username, hash_password(password, salt), salt, real_name, gender, phone, email),
            )
            uid = cur.lastrowid
        db.get_conn().commit()
    except pymysql.err.IntegrityError as exc:
        db.rollback()
        raise translate_db_error(exc) or ApiError('注册失败', 400)
    return ok({'用户ID': uid, '用户名': username}, '注册成功，请登录')


@app.get('/api/auth/me')
def api_me():
    user = current_user()
    return ok(
        {
            '用户ID': user['用户ID'],
            '用户名': user['用户名'],
            '真实姓名': user['真实姓名'],
            '性别': user['性别'],
            '手机号': user['手机号'],
            '邮箱': user['邮箱'],
            '角色': user['角色'],
            '注册时间': fmt_datetime(user['注册时间']),
        }
    )


@app.put('/api/auth/profile')
def api_profile():
    user = current_user()
    data = body()
    real_name = optional_text(data.get('真实姓名'), '真实姓名', 50)
    phone = optional_text(data.get('手机号'), '手机号', 20)
    email = optional_text(data.get('邮箱'), '邮箱', 100)
    if email and '@' not in email:
        raise ApiError('邮箱格式不正确', 400, 'VALIDATION')
    gender = data.get('性别') or user['性别']
    if gender not in ('男', '女', '保密'):
        raise ApiError('性别取值不合法', 400, 'VALIDATION')
    db.execute(
        'UPDATE `sys_user` SET `真实姓名`=%s,`手机号`=%s,`邮箱`=%s,`性别`=%s WHERE `用户ID`=%s',
        (real_name, phone, email, gender, user['用户ID']),
    )
    return ok(None, '个人信息已保存')


# ============================================================
# 基础数据
# ============================================================

@app.get('/api/sports')
def api_sports():
    rows = db.query(
        'SELECT `项目ID`,`运动名称`,`项目简介` FROM `sport_type` WHERE `启用状态`=1 ORDER BY `项目ID`'
    )
    return ok(rows)


@app.get('/api/venues')
def api_venues():
    """按运动项目取「场馆 → 场地」目录，供发布/修改页的两级下拉使用。

    参数：项目ID（可选）。不传则返回全部项目的目录，方便前端一次性缓存。
    地点文本格式见 venues.py：有场地 "羽毛球馆·场地三"，无场地 "中心操场"。
    """
    sport_id = request.args.get('项目ID') or ''
    if sport_id:
        sport = db.query(
            'SELECT `项目ID`,`运动名称` FROM `sport_type` WHERE `项目ID`=%s',
            (to_int(sport_id, '运动项目'),),
            one=True,
        )
        if not sport:
            raise ApiError('找不到这个运动项目', 404, 'NOT_FOUND')
        return ok(
            {'运动名称': sport['运动名称'], '场馆': venues.venues_of(sport['运动名称']), '分隔符': venues.SEP}
        )

    rows = db.query('SELECT `运动名称` FROM `sport_type` WHERE `启用状态`=1 ORDER BY `项目ID`')
    catalog = [{'运动名称': r['运动名称'], '场馆': venues.venues_of(r['运动名称'])} for r in rows]
    return ok({'目录': catalog, '分隔符': venues.SEP})


# ============================================================
# 组队列表 / 详情
# ============================================================

TEAM_SELECT = f"""
SELECT t.`组队ID`, t.`标题`, t.`详细说明`, t.`开始时间`, t.`结束时间`, t.`活动地点`,
       t.`报名截止时间`, t.`需求人数`, t.`已通过人数`, t.`审核方式`, t.`公告内容`,
       t.`创建时间`,
       t.`状态` AS `原始状态`, {STATUS_EXPR} AS `状态`,
       t.`运动水平`, t.`发起人ID`, s.`运动名称`, s.`项目ID`,
       u.`真实姓名` AS `发起人姓名`, u.`用户名` AS `发起人账号`,
       (SELECT COUNT(*) FROM `team_apply` a WHERE a.`组队ID` = t.`组队ID`) AS `报名总数`,
       (SELECT COUNT(*) FROM `team_apply` a WHERE a.`组队ID` = t.`组队ID`
            AND a.`报名状态` = '待审核') AS `待审核数`,
       (SELECT COUNT(*) FROM `team_apply` a WHERE a.`组队ID` = t.`组队ID`
            AND a.`报名状态` = '待审核' AND a.`是否已读` = 0) AS `未读报名数`,
       ma.`报名状态` AS `我的报名状态`, ma.`报名时间` AS `我的报名时间`
FROM `team_info` t
JOIN `sport_type` s ON s.`项目ID` = t.`项目ID`
JOIN `sys_user` u ON u.`用户ID` = t.`发起人ID`
LEFT JOIN `team_apply` ma ON ma.`组队ID` = t.`组队ID` AND ma.`用户ID` = %s
"""


def serialize_team(row, viewer_id=None):
    remaining = max(row['需求人数'] - row['已通过人数'], 0)
    now = datetime.now()
    deadline_passed = bool(row['报名截止时间'] and now > row['报名截止时间'])
    my_apply = row.get('我的报名状态')
    detail = {
        '组队ID': row['组队ID'],
        '标题': row['标题'],
        '详细说明': row['详细说明'],
        '开始时间': fmt_datetime(row['开始时间']),
        '结束时间': fmt_datetime(row['结束时间']),
        '活动地点': row['活动地点'],
        '报名截止时间': fmt_datetime(row['报名截止时间']),
        '创建时间': fmt_datetime(row.get('创建时间')),
        '需求人数': row['需求人数'],
        '已通过人数': row['已通过人数'],
        '剩余名额': remaining,
        '审核方式': row['审核方式'],
        '公告内容': row['公告内容'],
        '状态': row['状态'],
        '原始状态': row.get('原始状态', row['状态']),
        '运动水平': row['运动水平'],
        '项目ID': row['项目ID'],
        '运动名称': row['运动名称'],
        '发起人ID': row['发起人ID'],
        '发起人': row['发起人姓名'] or row['发起人账号'],
        '报名总数': row['报名总数'],
        '待审核数': row['待审核数'],
        '未读报名数': row.get('未读报名数') or 0,
        '我的报名状态': my_apply,
        '我的报名时间': fmt_datetime(row.get('我的报名时间')),
        '我发起的': viewer_id is not None and row['发起人ID'] == viewer_id,
    }
    # 被拒绝过的人允许重新报名，所以「已拒绝」不算占用报名资格
    no_active_apply = (not my_apply) or my_apply == '已拒绝'
    detail['可报名'] = (
        viewer_id is not None
        and not detail['我发起的']
        and detail['状态'] == '招募中'
        and remaining > 0
        and no_active_apply
        and not deadline_passed
    )
    detail['可重新报名'] = detail['可报名'] and my_apply == '已拒绝'
    # 报名者可以撤销自己的报名：待审核 / 已通过，且活动还没结束
    detail['可取消报名'] = (
        viewer_id is not None
        and my_apply in ('待审核', '已通过')
        and row['结束时间'] > now
    )
    # 发起人可取消：还没结束、还没取消
    detail['可取消'] = (
        viewer_id is not None and detail['我发起的'] and detail['状态'] in ('招募中', '已满', '已截止')
    )
    # 已取消的可以恢复（恢复时数据库会重新做一次冲突检测）
    detail['可恢复'] = viewer_id is not None and detail['我发起的'] and detail['状态'] == '已取消'
    detail['报名截止已过'] = deadline_passed
    return detail


@app.get('/api/teams')
def api_teams():
    viewer_id = g.user['用户ID'] if g.get('user') else None
    keyword = (request.args.get('keyword') or '').strip()
    sport_id = request.args.get('项目ID') or ''
    status = request.args.get('状态') or ''
    mine = request.args.get('mine') or ''
    date_from = (request.args.get('date_from') or '').strip()
    page = to_int(request.args.get('page'), '页码', default=1, minimum=1)
    size = to_int(
        request.args.get('size'), '每页条数', default=PAGE_SIZE_DEFAULT, minimum=1, maximum=PAGE_SIZE_MAX
    )

    # 注意：这里不再对 team_info 做 UPDATE。过期组队的「已结束」由 SQL 表达式派生，
    # 真正的状态收尾交给 manage.py close-expired（或定时任务），读接口不带写副作用。
    where = []
    filter_args = []

    if keyword:
        where.append('(t.`标题` LIKE %s OR t.`活动地点` LIKE %s OR t.`详细说明` LIKE %s)')
        like = '%' + keyword + '%'
        filter_args += [like, like, like]
    if sport_id:
        where.append('t.`项目ID` = %s')
        filter_args.append(to_int(sport_id, '运动项目'))
    if status:
        if status not in STATUS_LIST:
            raise ApiError('状态取值不合法', 400, 'VALIDATION')
        where.append(STATUS_EXPR + ' = %s')
        filter_args.append(status)
    if date_from:
        where.append('t.`开始时间` >= %s')
        filter_args.append(date_from + ' 00:00:00')
    if mine == 'created' and viewer_id is not None:
        where.append('t.`发起人ID` = %s')
        filter_args.append(viewer_id)
    elif mine == 'joined' and viewer_id is not None:
        where.append('t.`组队ID` IN (SELECT `组队ID` FROM `team_apply` WHERE `用户ID`=%s)')
        filter_args.append(viewer_id)

    where_sql = (' WHERE ' + ' AND '.join(where)) if where else ''

    counts = db.query(
        'SELECT COUNT(*) AS total, '
        'COALESCE(SUM(' + STATUS_EXPR + " = '招募中'), 0) AS open_count, "
        'COALESCE(SUM(' + STATUS_EXPR + " = '已满'), 0) AS full_count, "
        'COALESCE(SUM(t.`发起人ID`=%s OR EXISTS (SELECT 1 FROM `team_apply` a '
        'WHERE a.`组队ID`=t.`组队ID` AND a.`用户ID`=%s '
        "AND a.`报名状态`='已通过')), 0) AS participating_count FROM `team_info` t" + where_sql,
        (viewer_id or 0, viewer_id or 0, *filter_args), one=True,
    )
    total = counts['total']

    sql = (
        TEAM_SELECT
        + where_sql
        + ' ORDER BY ' + STATUS_ORDER + ', t.`开始时间` ASC, t.`组队ID` ASC'
        + ' LIMIT %s OFFSET %s'
    )
    args = [viewer_id if viewer_id is not None else 0] + filter_args + [size, (page - 1) * size]

    rows = db.query(sql, tuple(args))
    pages = (total + size - 1) // size if total else 0
    return ok(
        [serialize_team(r, viewer_id) for r in rows],
        '查询成功',
        total=total,
        counts={key: int(value) for key, value in counts.items()},
        page=page,
        size=size,
        pages=pages,
    )


@app.get('/api/teams/<int:team_id>')
def api_team_detail(team_id):
    viewer_id = g.user['用户ID'] if g.get('user') else None
    row = db.query(TEAM_SELECT + ' WHERE t.`组队ID` = %s', (viewer_id or 0, team_id), one=True)
    if not row:
        raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
    return ok(serialize_team(row, viewer_id))


# ============================================================
# 发布 / 修改 / 删除
# ============================================================

def personal_time_clash(cur, user_id, start_time, end_time, exclude_team_id=None):
    """查这个人在这个时间段里有没有「已通过」的其他活动。

    判定口径（刻意的）：
      · 只看「已通过」——「待审核」只是意向，不该挡住别的报名
      · 已取消 / 已结束 的组队不算（活动都过去了，不该再挡人）
      · 时间按半开区间重叠：新开始 < 旧结束 且 新结束 > 旧开始
    """
    sql = (
        'SELECT t.`组队ID`, t.`标题`, t.`活动地点`, t.`开始时间`, t.`结束时间` '
        'FROM `team_apply` a JOIN `team_info` t ON t.`组队ID` = a.`组队ID` '
        "WHERE a.`用户ID` = %s AND a.`报名状态` = '已通过' "
        "  AND t.`状态` NOT IN ('已取消','已结束') "
        '  AND %s < t.`结束时间` AND %s > t.`开始时间`'
    )
    args = [user_id, start_time, end_time]
    if exclude_team_id is not None:
        sql += ' AND a.`组队ID` <> %s'
        args.append(exclude_team_id)
    cur.execute(sql + ' LIMIT 1', tuple(args))
    return cur.fetchone()


def clash_message(clash, who='你'):
    return (
        '时间冲突：%s同一时段已参加「%s」（%s，%s ~ %s，已通过）。'
        '同一个人同一时段只能参加一场活动，先到先得。'
        % (who, clash['标题'], clash['活动地点'],
           fmt_datetime(clash['开始时间']), fmt_datetime(clash['结束时间']))
    )


def application_user_ids(cur, team_id, status):
    cur.execute(
        'SELECT `用户ID` FROM `team_apply` WHERE `组队ID`=%s AND `报名状态`=%s '
        'ORDER BY `报名时间`, `用户ID` FOR UPDATE',
        (team_id, status),
    )
    return [row['用户ID'] for row in cur.fetchall()]


def lock_applicants(cur, user_ids):
    """在读取其他活动前按用户编号锁定报名者，串行化同一个人的确认和改期。"""
    ids = sorted(set(user_ids))
    if ids:
        placeholders = ','.join(['%s'] * len(ids))
        cur.execute(
            'SELECT `用户ID` FROM `sys_user` WHERE `用户ID` IN (' + placeholders + ') '
            'ORDER BY `用户ID` FOR UPDATE',
            ids,
        )


def check_member_clashes(cur, team_id, start, end, user_ids):
    if not user_ids:
        return
    placeholders = ','.join(['%s'] * len(user_ids))
    cur.execute(
        'SELECT a.`用户ID`, u.`用户名`, u.`真实姓名`, t.`标题`, t.`开始时间`, t.`结束时间` '
        'FROM `team_apply` a JOIN `team_info` t ON t.`组队ID` = a.`组队ID` '
        'JOIN `sys_user` u ON u.`用户ID` = a.`用户ID` '
        'WHERE a.`用户ID` IN (' + placeholders + ") AND a.`报名状态` = '已通过' "
        "AND a.`组队ID` <> %s AND t.`状态` NOT IN ('已取消','已结束') "
        'AND %s < t.`结束时间` AND %s > t.`开始时间` '
        'ORDER BY a.`用户ID`, t.`开始时间`, t.`组队ID`',
        (*user_ids, team_id, start, end),
    )
    members = {}
    for row in cur.fetchall():
        uid = row['用户ID']
        member = members.setdefault(uid, {
            '用户ID': uid,
            '姓名': row['真实姓名'] or row['用户名'],
            '用户名': row['用户名'],
            '冲突活动': [],
        })
        member['冲突活动'].append({
            '标题': row['标题'],
            '开始时间': fmt_datetime(row['开始时间']),
            '结束时间': fmt_datetime(row['结束时间']),
        })
    if members:
        first = next(iter(members.values()))
        raise ApiError(
            '时间冲突：%d 位已通过成员在该时段已有活动。' % len(members),
            409,
            'PERSONAL_TIME_CONFLICT',
            {
                '冲突成员': list(members.values()),
                '冲突用户ID': first['用户ID'],
                '冲突组队': first['冲突活动'][0]['标题'],
                'hint': '可以调整本活动时间，或与冲突成员商量后处理本活动的报名。',
            },
        )


def collect_team_payload(data, is_new=True):
    """校验并整理发布/修改表单。

    is_new=True 时额外要求「开始时间必须在未来、报名截止时间必须在未来」；
    修改已有组队时不强制，允许修正历史数据。
    """
    sport_id = to_int(data.get('项目ID'), '运动项目', minimum=1)
    sport = db.query(
        'SELECT `项目ID`,`运动名称`,`启用状态` FROM `sport_type` WHERE `项目ID`=%s', (sport_id,), one=True
    )
    if not sport or sport['启用状态'] != 1:
        raise ApiError('请选择一个有效的运动项目', 400, 'VALIDATION')

    title = require_text(data.get('标题'), '标题', 100)
    place = normalize_place(require_text(data.get('活动地点'), '活动地点', 200))
    if not place:
        raise ApiError('活动地点不能为空', 400, 'VALIDATION')
    # 选了有多个场地的场馆，就必须选到具体场地：
    # 只填「乒乓球馆」等于没选球台，冲突检测会把整个馆当成一个地点用。
    place_error = venues.check_place(place)
    if place_error:
        raise ApiError(place_error, 400, 'VALIDATION')

    start = parse_datetime(data.get('开始时间'), '开始时间')
    end = parse_datetime(data.get('结束时间'), '结束时间')
    if end <= start:
        raise ApiError('结束时间必须晚于开始时间', 400, 'VALIDATION')
    if is_new and start <= datetime.now():
        raise ApiError('开始时间必须晚于当前时间', 400, 'VALIDATION')

    deadline_raw = data.get('报名截止时间')
    deadline = parse_datetime(deadline_raw, '报名截止时间') if deadline_raw else None
    if deadline is not None:
        if deadline >= start:
            raise ApiError('报名截止时间必须早于活动开始时间', 400, 'VALIDATION')
        if is_new and deadline <= datetime.now():
            raise ApiError('报名截止时间必须晚于当前时间', 400, 'VALIDATION')

    need = to_int(data.get('需求人数'), '需求人数', default=4, minimum=1, maximum=50)
    audit_mode = data.get('审核方式') or '自动通过'
    if audit_mode not in AUDIT_MODES:
        raise ApiError('审核方式取值不合法', 400, 'VALIDATION')

    level = optional_text(data.get('运动水平'), '运动水平')
    if level is not None and level not in LEVELS:
        raise ApiError('运动水平只能是：%s（或留空表示不限）' % ' / '.join(LEVELS), 400, 'VALIDATION')

    detail = optional_text(data.get('详细说明'), '详细说明', 2000)
    notice = optional_text(data.get('公告内容'), '公告内容', 200)

    return {
        '项目ID': sport_id,
        '标题': title,
        '活动地点': place,
        '开始时间': start,
        '结束时间': end,
        '报名截止时间': deadline,
        '需求人数': need,
        '审核方式': audit_mode,
        '运动水平': level,
        '详细说明': detail,
        '公告内容': notice,
        '运动名称': sport['运动名称'],
    }


@app.post('/api/teams')
def api_create_team():
    user = current_user()
    payload = collect_team_payload(body())

    try:
        with db.get_conn().cursor() as cur:
            cur.execute(
                'INSERT INTO `team_info` (`发起人ID`,`项目ID`,`标题`,`详细说明`,`开始时间`,`结束时间`,'
                '`活动地点`,`报名截止时间`,`需求人数`,`已通过人数`,`审核方式`,`公告内容`,`状态`,`运动水平`)'
                ' VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s)',
                (
                    user['用户ID'], payload['项目ID'], payload['标题'], payload['详细说明'],
                    payload['开始时间'], payload['结束时间'], payload['活动地点'], payload['报名截止时间'],
                    payload['需求人数'], payload['审核方式'], payload['公告内容'], '招募中', payload['运动水平'],
                ),
            )
            team_id = cur.lastrowid
        db.get_conn().commit()
    except pymysql.MySQLError as exc:
        db.rollback()
        raise translate_db_error(exc) or ApiError('发布失败：%s' % exc, 400, 'DB_ERROR')

    row = db.query(TEAM_SELECT + ' WHERE t.`组队ID` = %s', (user['用户ID'], team_id), one=True)
    return ok(serialize_team(row, user['用户ID']), '发布成功')


def _auto_pass_pending(cur, team_id, start, end, pending_user_ids, remaining):
    """组队和候选用户已锁定，按报名顺序补足名额。"""
    passed = 0
    for uid in pending_user_ids:
        if personal_time_clash(cur, uid, start, end, team_id):
            continue
        cur.execute(
            "UPDATE `team_apply` SET `报名状态`='已通过', `审核时间`=NOW(), "
            "`审核备注`='发起人改为自动通过，批量补位', `是否已读`=1 "
            "WHERE `组队ID`=%s AND `用户ID`=%s",
            (team_id, uid),
        )
        passed += 1
        if passed == remaining:
            break
    if passed:
        cur.execute(
            'UPDATE `team_info` SET `已通过人数`=`已通过人数`+%s WHERE `组队ID`=%s',
            (passed, team_id),
        )
    return passed


@app.put('/api/teams/<int:team_id>')
def api_update_team(team_id):
    user = current_user()
    payload = collect_team_payload(body(), is_new=False)
    conn = db.get_conn()
    auto_passed = 0
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute('SELECT *, NOW() AS db_now FROM `team_info` WHERE `组队ID`=%s FOR UPDATE', (team_id,))
            team = cur.fetchone()
            if not team:
                raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
            if team['发起人ID'] != user['用户ID']:
                raise ApiError('只有发起人本人才能修改这条组队', 403, 'FORBIDDEN')

            need = payload['需求人数']
            remaining = need - team['已通过人数']
            if remaining < 0:
                raise ApiError(
                    '需求人数不能小于已通过人数（当前已有 %d 人通过审核）' % team['已通过人数'],
                    400, 'VALIDATION',
                )
            start, end, deadline = payload['开始时间'], payload['结束时间'], payload['报名截止时间']
            if end <= team['db_now']:
                raise ApiError('结束时间不能早于当前时间，否则这条组队一保存就是「已结束」', 400, 'VALIDATION')
            if deadline is not None and deadline != team['报名截止时间'] and deadline <= team['db_now']:
                raise ApiError('报名截止时间不能改到过去，否则这条组队永远没人能报名', 400, 'VALIDATION')

            approved = []
            pending = []
            if team['状态'] != '已取消':
                if start != team['开始时间'] or end != team['结束时间']:
                    approved = application_user_ids(cur, team_id, '已通过')
                if remaining > 0 and team['审核方式'] == '发起人审核' and payload['审核方式'] == '自动通过':
                    pending = application_user_ids(cur, team_id, '待审核')
            lock_applicants(cur, approved + pending)
            check_member_clashes(cur, team_id, start, end, approved)

            cur.execute(
                'UPDATE `team_info` SET `项目ID`=%s,`标题`=%s,`详细说明`=%s,`开始时间`=%s,`结束时间`=%s,'
                '`活动地点`=%s,`报名截止时间`=%s,`需求人数`=%s,`审核方式`=%s,`公告内容`=%s,'
                '`运动水平`=%s WHERE `组队ID`=%s',
                (
                    payload['项目ID'], payload['标题'], payload['详细说明'], start, end, payload['活动地点'],
                    deadline, need, payload['审核方式'], payload['公告内容'], payload['运动水平'], team_id,
                ),
            )
            if pending:
                auto_passed = _auto_pass_pending(cur, team_id, start, end, pending, remaining)
        conn.commit()
    except ApiError:
        conn.rollback()
        raise
    except pymysql.MySQLError as exc:
        conn.rollback()
        raise translate_db_error(exc) or ApiError('修改组队失败，请重试', 400, 'DB_ERROR')

    row = db.query(TEAM_SELECT + ' WHERE t.`组队ID` = %s', (user['用户ID'], team_id), one=True)
    if not row:
        raise ApiError('这条组队已被删除', 404, 'NOT_FOUND')
    message = '修改成功'
    if auto_passed:
        message += '（审核方式改为自动通过，已自动通过 %d 条待审核）' % auto_passed
    return ok(serialize_team(row, user['用户ID']), message)


@app.delete('/api/teams/<int:team_id>')
def api_delete_team(team_id):
    user = current_user()
    team = db.query('SELECT `组队ID`,`发起人ID`,`标题` FROM `team_info` WHERE `组队ID`=%s', (team_id,), one=True)
    if not team:
        raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
    if team['发起人ID'] != user['用户ID']:
        raise ApiError('只有发起人本人才能删除这条组队', 403, 'FORBIDDEN')

    try:
        conn = db.get_conn()
        with conn.cursor() as cur:
            cur.execute('SELECT COUNT(*) AS c FROM `team_apply` WHERE `组队ID`=%s', (team_id,))
            removed_applies = cur.fetchone()['c']
            # 报名记录由 team_apply.组队ID 的 ON DELETE CASCADE 自动清理，
            # 应用层不再手工先删子表（参照完整性交给数据库）
            cur.execute('DELETE FROM `team_info` WHERE `组队ID`=%s', (team_id,))
        conn.commit()
    except pymysql.MySQLError as exc:
        db.rollback()
        raise translate_db_error(exc) or ApiError('删除失败：%s' % exc, 400, 'DB_ERROR')

    return ok({'组队ID': team_id, '同时删除的报名记录': removed_applies}, '已删除「%s」' % team['标题'])


# ============================================================
# 报名
# ============================================================

@app.post('/api/teams/<int:team_id>/apply')
def api_apply(team_id):
    user = current_user()
    data = body()
    note = optional_text(data.get('报名留言'), '报名留言', 200)

    conn = db.get_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            # 锁住这条组队，避免两个人同时抢最后一个名额
            cur.execute(
                'SELECT `组队ID`,`发起人ID`,`标题`,`开始时间`,`结束时间`,`活动地点`,`报名截止时间`,'
                '`需求人数`,`已通过人数`,`审核方式`,`状态` FROM `team_info` WHERE `组队ID`=%s FOR UPDATE',
                (team_id,),
            )
            team = cur.fetchone()
            if not team:
                raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
            if team['发起人ID'] == user['用户ID']:
                raise ApiError('这是你自己发起的组队，不用报名', 400, 'SELF_APPLY')
            if team['状态'] in ('已取消', '已结束'):
                raise ApiError('这条组队「%s」，不能报名' % team['状态'], 409, 'TEAM_CLOSED')
            auto = team['审核方式'] == '自动通过'
            if auto:
                lock_applicants(cur, [user['用户ID']])
            # ★ 判断顺序很重要：先判「是不是已经报过名」，再判满额。
            #   反过来会出现这种误导：一个已经审核通过的人再点报名，
            #   因为队伍已经满了，弹出来的是「名额已满」——其实是他自己已经报上了。
            cur.execute(
                'SELECT `报名状态`,`报名时间` FROM `team_apply` WHERE `用户ID`=%s AND `组队ID`=%s',
                (user['用户ID'], team_id),
            )
            existing = cur.fetchone()
            # 被拒绝过的人允许重新报名：复用同一条记录（联合主键不变），重置为待审核/已通过
            reapply = False
            if existing and existing['报名状态'] != '已拒绝':
                status_text = existing['报名状态']
                raise ApiError(
                    '你已经在 %s 报过名了，当前状态：%s' % (fmt_datetime(existing['报名时间']), status_text),
                    409,
                    'ALREADY_APPLIED',
                    {'报名状态': status_text},
                )
            if existing:
                reapply = True

            if team['报名截止时间'] and datetime.now() > team['报名截止时间']:
                raise ApiError(
                    '报名已于 %s 截止' % fmt_datetime(team['报名截止时间']), 409, 'APPLY_CLOSED'
                )
            if team['结束时间'] and datetime.now() >= team['结束时间']:
                raise ApiError(
                    '这场活动在 %s 就已经结束了，不能报名' % fmt_datetime(team['结束时间']),
                    409,
                    'TEAM_ENDED',
                )
            if team['状态'] == '已满' or team['已通过人数'] >= team['需求人数']:
                raise ApiError(
                    '名额已满：需要 %d 人，已通过 %d 人' % (team['需求人数'], team['已通过人数']),
                    409,
                    'TEAM_FULL',
                    {'已通过人数': team['已通过人数'], '需求人数': team['需求人数']},
                )

            # 个人时间冲突（三档，config.PERSONAL_TIME_CONFLICT）：
            #   · 「自动通过」的队伍报名即通过 → 必须在报名这一刻拦（它没有审批环节）
            #   · 「发起人审核」的队伍报名只是意向 → 放行，等审批通过时再拦
            #   · apply 档：不管哪种审核方式，报名就拦
            # 只查「已通过」的记录：待审核只是意向，不该挡住别的报名。
            mode = config.PERSONAL_TIME_CONFLICT
            clash = None
            if auto or mode != 'off':
                clash = personal_time_clash(
                    cur, user['用户ID'], team['开始时间'], team['结束时间'], team_id
                )
                if clash and (mode == 'apply' or auto):
                    raise ApiError(clash_message(clash), 409, 'PERSONAL_TIME_CONFLICT',
                                   {'冲突组队': clash['标题']})

            apply_status = '已通过' if auto else '待审核'
            # 两个时间戳一律由数据库生成：报名时间靠 DEFAULT CURRENT_TIMESTAMP，
            # 审核时间这里显式写 NOW()，不再用 Python 的 datetime.now()，
            # 避免「应用机时钟」与「数据库时钟」不一致导致审核时间早于报名时间。
            audit_expr = 'NOW()' if auto else 'NULL'
            if reapply:
                cur.execute(
                    'UPDATE `team_apply` SET `报名时间`=NOW(), `报名状态`=%s, `审核时间`=' + audit_expr
                    + ', `审核备注`=NULL, `报名留言`=%s, `是否已读`=0'
                    + ' WHERE `用户ID`=%s AND `组队ID`=%s',
                    (apply_status, note, user['用户ID'], team_id),
                )
            else:
                cur.execute(
                    'INSERT INTO `team_apply` (`用户ID`,`组队ID`,`报名状态`,`审核时间`,`报名留言`)'
                    ' VALUES (%s,%s,%s,' + audit_expr + ',%s)',
                    (user['用户ID'], team_id, apply_status, note),
                )
            if auto:
                cur.execute(
                    'UPDATE `team_info` SET `已通过人数`=`已通过人数`+1 WHERE `组队ID`=%s', (team_id,)
                )
                cur.execute(
                    'UPDATE `team_info` SET `状态`=\'已满\' WHERE `组队ID`=%s AND `已通过人数`>=`需求人数`',
                    (team_id,),
                )
                cur.execute('SELECT `已通过人数`,`状态` FROM `team_info` WHERE `组队ID`=%s', (team_id,))
            else:
                cur.execute(
                    'SELECT `已通过人数`,`状态` FROM `team_info` WHERE `组队ID`=%s', (team_id,)
                )
            after = cur.fetchone()
            cur.execute(
                'SELECT `报名时间`,`审核时间` FROM `team_apply` WHERE `用户ID`=%s AND `组队ID`=%s',
                (user['用户ID'], team_id),
            )
            stamp = cur.fetchone()

        conn.commit()
    except ApiError:
        conn.rollback()
        raise
    except pymysql.MySQLError as exc:
        conn.rollback()
        raise translate_db_error(exc) or ApiError('报名失败：%s' % exc, 400, 'DB_ERROR')

    message = '报名成功，已自动通过' if auto else '报名成功，等待发起人审核'
    data = {
        '组队ID': team_id,
        '报名状态': apply_status,
        '报名时间': fmt_datetime(stamp['报名时间']),
        '审核时间': fmt_datetime(stamp['审核时间']),
        '已通过人数': after['已通过人数'],
        '状态': after['状态'],
    }
    # approve 档下报了「人工审核」的队伍时，虽然放行了，但要把冲突提示带回去，
    # 让用户知道"同一时段最终只能通过一个"，别以为报了三个就都能去。
    if clash and not auto:
        data['冲突提示'] = (
            '注意：你同一时段还报了「%s」（%s），同一时段最终只能通过一个，先到先得。'
            % (clash['标题'], clash['活动地点'])
        )
        data['冲突组队'] = clash['标题']
    return ok(data, message, auto_approved=auto)


@app.delete('/api/teams/<int:team_id>/apply')
def api_cancel_my_apply(team_id):
    """报名者撤销自己的报名（「待审核」和「已通过」都能撤）。

    已通过的撤销要同时把 `已通过人数` 减回去，并且如果原来是「已满」，
    人数降下来之后要回到「招募中」，否则库里的状态和人数会自相矛盾。
    """
    user = current_user()
    conn = db.get_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute(
                'SELECT `组队ID`,`标题`,`发起人ID`,`结束时间`,`状态`,`已通过人数`,`需求人数`'
                ' FROM `team_info` WHERE `组队ID`=%s FOR UPDATE',
                (team_id,),
            )
            team = cur.fetchone()
            if not team:
                raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
            if team['结束时间'] and datetime.now() >= team['结束时间']:
                raise ApiError('这场活动已经结束了，现在不能撤销报名', 409, 'TEAM_ENDED')

            cur.execute(
                'SELECT `报名状态` FROM `team_apply` WHERE `用户ID`=%s AND `组队ID`=%s FOR UPDATE',
                (user['用户ID'], team_id),
            )
            row = cur.fetchone()
            if not row:
                raise ApiError('你没有报名这条组队', 404, 'NOT_APPLIED')
            if row['报名状态'] == '已拒绝':
                raise ApiError('你的报名已被拒绝，不需要撤销', 409, 'ALREADY_REJECTED')

            was_passed = row['报名状态'] == '已通过'
            cur.execute(
                'DELETE FROM `team_apply` WHERE `用户ID`=%s AND `组队ID`=%s', (user['用户ID'], team_id)
            )
            if was_passed:
                cur.execute(
                    'UPDATE `team_info` SET `已通过人数`=GREATEST(`已通过人数`-1, 0) WHERE `组队ID`=%s',
                    (team_id,),
                )
                cur.execute(
                    "UPDATE `team_info` SET `状态`='招募中' WHERE `组队ID`=%s AND `状态`='已满' "
                    'AND `已通过人数` < `需求人数` AND `结束时间` > NOW()',
                    (team_id,),
                )
            cur.execute(
                'SELECT `已通过人数`,`需求人数`,`状态` FROM `team_info` WHERE `组队ID`=%s', (team_id,)
            )
            after = cur.fetchone()
        conn.commit()
    except ApiError:
        conn.rollback()
        raise
    except pymysql.MySQLError as exc:
        conn.rollback()
        raise translate_db_error(exc) or ApiError('撤销报名失败：%s' % exc, 400, 'DB_ERROR')

    return ok(
        {
            '组队ID': team_id,
            '已通过人数': after['已通过人数'],
            '需求人数': after['需求人数'],
            '状态': after['状态'],
        },
        '已撤销「%s」的报名' % team['标题'],
    )


@app.post('/api/teams/<int:team_id>/applies/<int:user_id>/revoke')
def api_revoke_apply(team_id, user_id):
    """发起人撤销一次「已通过」的审核结果：退回「待审核」，已通过人数减一。

    为什么需要它：误点「通过」之后，如果没有撤销入口，只能去改数据库；
    而 `已通过人数` 是冗余计数，手工改极易和 `team_apply` 对不上。
    """
    user = current_user()
    conn = db.get_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute(
                'SELECT `组队ID`,`标题`,`发起人ID`,`状态`,`已通过人数`,`需求人数`,'
                ' `结束时间`, NOW() AS db_now'
                ' FROM `team_info` WHERE `组队ID`=%s FOR UPDATE',
                (team_id,),
            )
            team = cur.fetchone()
            if not team:
                raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
            if team['发起人ID'] != user['用户ID'] and user['角色'] != '管理员':
                raise ApiError('只有发起人才能撤销审核结果', 403, 'FORBIDDEN')
            ensure_team_reviewable(team)

            cur.execute(
                'SELECT `报名状态` FROM `team_apply` WHERE `组队ID`=%s AND `用户ID`=%s FOR UPDATE',
                (team_id, user_id),
            )
            row = cur.fetchone()
            if not row:
                raise ApiError('这条报名记录不存在', 404, 'NOT_APPLIED')
            if row['报名状态'] != '已通过':
                raise ApiError(
                    '只能撤销「已通过」的报名，当前状态：%s' % row['报名状态'], 409, 'NOT_PASSED'
                )

            cur.execute(
                "UPDATE `team_apply` SET `报名状态`='待审核', `审核时间`=NULL, "
                "`审核备注`='发起人撤销了通过', `是否已读`=0 "
                'WHERE `组队ID`=%s AND `用户ID`=%s',
                (team_id, user_id),
            )
            cur.execute(
                'UPDATE `team_info` SET `已通过人数`=GREATEST(`已通过人数`-1, 0) WHERE `组队ID`=%s',
                (team_id,),
            )
            cur.execute(
                "UPDATE `team_info` SET `状态`='招募中' WHERE `组队ID`=%s AND `状态`='已满' "
                'AND `已通过人数` < `需求人数` AND `结束时间` > NOW()',
                (team_id,),
            )
            cur.execute(
                'SELECT `已通过人数`,`需求人数`,`状态` FROM `team_info` WHERE `组队ID`=%s', (team_id,)
            )
            after = cur.fetchone()
        conn.commit()
    except ApiError:
        conn.rollback()
        raise
    except pymysql.MySQLError as exc:
        conn.rollback()
        raise translate_db_error(exc) or ApiError('撤销失败：%s' % exc, 400, 'DB_ERROR')

    return ok(
        {
            '组队ID': team_id,
            '用户ID': user_id,
            '报名状态': '待审核',
            '已通过人数': after['已通过人数'],
            '需求人数': after['需求人数'],
            '状态': after['状态'],
        },
        '已撤销通过，该报名回到「待审核」，当前 %d/%d 人'
        % (after['已通过人数'], after['需求人数']),
    )


@app.get('/api/teams/<int:team_id>/applies')
def api_applies(team_id):
    user = current_user()
    team = db.query(
        'SELECT `组队ID`,`标题`,`发起人ID`,`需求人数`,`已通过人数`,'
        + STATUS_EXPR + ' AS `状态`,`审核方式` FROM `team_info` t'
        ' WHERE `组队ID`=%s',
        (team_id,),
        one=True,
    )
    if not team:
        raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')

    is_owner = team['发起人ID'] == user['用户ID'] or user['角色'] == '管理员'
    sql = (
        'SELECT a.`用户ID`, a.`组队ID`, a.`报名时间`, a.`报名状态`, a.`审核时间`, a.`审核备注`,'
        '       a.`报名留言`, a.`是否已读`, u.`用户名`, u.`真实姓名`, u.`性别`, u.`手机号`'
        ' FROM `team_apply` a JOIN `sys_user` u ON u.`用户ID`=a.`用户ID`'
        ' WHERE a.`组队ID`=%s'
    )
    args = [team_id]
    if not is_owner:
        sql += ' AND (a.`报名状态`=\'已通过\' OR a.`用户ID`=%s)'
        args.append(user['用户ID'])
    sql += ' ORDER BY a.`报名时间`'

    rows = db.query(sql, tuple(args))
    items = [
        {
            '用户ID': r['用户ID'],
            '用户名': r['用户名'],
            '姓名': r['真实姓名'] or r['用户名'],
            '性别': r['性别'],
            '手机号': r['手机号'] if is_owner or r['用户ID'] == user['用户ID'] else None,
            '报名时间': fmt_datetime(r['报名时间']),
            '报名状态': r['报名状态'],
            '审核时间': fmt_datetime(r['审核时间']),
            '审核备注': r['审核备注'] if is_owner or r['用户ID'] == user['用户ID'] else None,
            '报名留言': r['报名留言'] if is_owner or r['用户ID'] == user['用户ID'] else None,
            '是否已读': r['是否已读'],
        }
        for r in rows
    ]
    return ok(
        {
            '组队ID': team_id,
            '标题': team['标题'],
            '需求人数': team['需求人数'],
            '已通过人数': team['已通过人数'],
            '状态': team['状态'],
            '审核方式': team['审核方式'],
            'is_owner': is_owner,
            '名单': items,
        }
    )


def ensure_team_reviewable(team):
    if team['状态'] == '已取消':
        raise ApiError('组队已取消，不能处理报名', 409, 'TEAM_CLOSED')
    if team['结束时间'] <= team['db_now']:
        raise ApiError('活动已结束，不能处理报名', 409, 'TEAM_ENDED')


@app.put('/api/teams/<int:team_id>/applies/<int:user_id>')
def api_review_apply(team_id, user_id):
    """审核报名：通过 → 人数 +1 → 满额则把组队状态改成「已满」。"""
    user = current_user()
    data = body()
    action = data.get('报名状态') or data.get('action')
    if action not in ('已通过', '已拒绝'):
        raise ApiError('审核结果只能是「已通过」或「已拒绝」', 400, 'VALIDATION')
    remark = optional_text(data.get('审核备注'), '审核备注', 200)

    conn = db.get_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute(
                'SELECT `组队ID`,`发起人ID`,`标题`,`需求人数`,`已通过人数`,`状态`,`审核方式`,'
                '`开始时间`,`结束时间`, NOW() AS db_now FROM `team_info` WHERE `组队ID`=%s FOR UPDATE',
                (team_id,),
            )
            team = cur.fetchone()
            if not team:
                raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
            if team['发起人ID'] != user['用户ID'] and user['角色'] != '管理员':
                raise ApiError('只有发起人才能审核报名', 403, 'FORBIDDEN')
            ensure_team_reviewable(team)
            if action == '已通过':
                lock_applicants(cur, [user_id])

            cur.execute(
                'SELECT `报名状态`,`报名时间` FROM `team_apply` WHERE `用户ID`=%s AND `组队ID`=%s',
                (user_id, team_id),
            )
            apply_row = cur.fetchone()
            if not apply_row:
                raise ApiError('找不到这条报名记录', 404, 'NOT_FOUND')
            if apply_row['报名状态'] != '待审核':
                raise ApiError(
                    '这条报名已经审核过了，当前状态：%s' % apply_row['报名状态'], 409, 'ALREADY_REVIEWED'
                )

            if action == '已通过':
                # 审核时再查一次满额：中间可能已经被别人占满
                if team['已通过人数'] >= team['需求人数']:
                    raise ApiError(
                        '名额已满：需要 %d 人，已通过 %d 人，无法再通过。可先拒绝其他报名或调大需求人数'
                        % (team['需求人数'], team['已通过人数']),
                        409,
                        'TEAM_FULL',
                    )

                clash = personal_time_clash(cur, user_id, team['开始时间'], team['结束时间'], team_id)
                if clash:
                    raise ApiError(
                        clash_message(clash, who='这名同学'),
                        409,
                        'PERSONAL_TIME_CONFLICT',
                        {'冲突组队': clash['标题'],
                         'hint': '可以点「拒绝」，或者让他先在那条里取消报名。'},
                    )

                cur.execute(
                    'UPDATE `team_apply` SET `报名状态`=\'已通过\',`审核时间`=NOW(),`审核备注`=%s,'
                    '`是否已读`=1 WHERE `用户ID`=%s AND `组队ID`=%s',
                    (remark, user_id, team_id),
                )
                cur.execute(
                    'UPDATE `team_info` SET `已通过人数`=`已通过人数`+1 WHERE `组队ID`=%s', (team_id,)
                )
                # 满了就自动改状态
                cur.execute(
                    'UPDATE `team_info` SET `状态`=\'已满\' WHERE `组队ID`=%s AND `已通过人数`>=`需求人数`',
                    (team_id,),
                )
            else:
                cur.execute(
                    'UPDATE `team_apply` SET `报名状态`=\'已拒绝\',`审核时间`=NOW(),`审核备注`=%s,'
                    '`是否已读`=1 WHERE `用户ID`=%s AND `组队ID`=%s',
                    (remark, user_id, team_id),
                )

            cur.execute(
                'SELECT `需求人数`,`已通过人数`,`状态` FROM `team_info` WHERE `组队ID`=%s', (team_id,)
            )
            after = cur.fetchone()
            cur.execute('SELECT `审核时间` FROM `team_apply` WHERE `用户ID`=%s AND `组队ID`=%s', (user_id, team_id))
            reviewed = cur.fetchone()

        conn.commit()
    except ApiError:
        conn.rollback()
        raise
    except pymysql.MySQLError as exc:
        conn.rollback()
        raise translate_db_error(exc) or ApiError('审核失败：%s' % exc, 400, 'DB_ERROR')

    message = '已通过该报名，人数 +1' if action == '已通过' else '已拒绝该报名'
    if action == '已通过' and after['状态'] == '已满':
        message += '，名额已满，组队状态自动改为「已满」'
    return ok(
        {
            '组队ID': team_id,
            '用户ID': user_id,
            '报名状态': action,
            '审核时间': fmt_datetime(reviewed['审核时间']),
            '已通过人数': after['已通过人数'],
            '需求人数': after['需求人数'],
            '状态': after['状态'],
        },
        message,
    )


@app.post('/api/teams/<int:team_id>/cancel')
@app.post('/api/teams/<int:team_id>/reopen')
def api_change_team_availability(team_id):
    """取消和恢复共用同一事务，避免与审核或改期交错写入。"""
    user = current_user()
    reopening = request.path.endswith('/reopen')
    verb = '恢复' if reopening else '取消'
    conn = db.get_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute(
                'SELECT `发起人ID`,`标题`,`状态`,`开始时间`,`结束时间`, NOW() AS db_now '
                'FROM `team_info` WHERE `组队ID`=%s FOR UPDATE',
                (team_id,),
            )
            team = cur.fetchone()
            if not team:
                raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
            if team['发起人ID'] != user['用户ID']:
                raise ApiError('只有发起人本人才能%s这条组队' % verb, 403, 'FORBIDDEN')
            cancelled = team['状态'] == '已取消'
            if reopening and not cancelled:
                raise ApiError('只有「已取消」的组队才能恢复，当前状态：%s' % team['状态'], 409, 'NOT_CANCELLED')
            if not reopening and cancelled:
                raise ApiError('这条组队已经是「已取消」状态了', 409, 'ALREADY_CANCELLED')
            if team['结束时间'] <= team['db_now']:
                raise ApiError('这场活动已结束，无法%s' % verb, 409, 'TEAM_ENDED')

            if reopening:
                approved = application_user_ids(cur, team_id, '已通过')
                lock_applicants(cur, approved)
                check_member_clashes(cur, team_id, team['开始时间'], team['结束时间'], approved)
            # 恢复时解除取消标记，组队状态由触发器根据时间和人数计算。
            cur.execute(
                'UPDATE `team_info` SET `状态`=%s WHERE `组队ID`=%s',
                ('招募中' if reopening else '已取消', team_id),
            )
            cur.execute('SELECT `状态` FROM `team_info` WHERE `组队ID`=%s', (team_id,))
            state = cur.fetchone()['状态']
        conn.commit()
    except ApiError:
        conn.rollback()
        raise
    except pymysql.MySQLError as exc:
        conn.rollback()
        raise translate_db_error(exc) or ApiError('%s组队失败，请重试' % verb, 400, 'DB_ERROR')
    return ok({'组队ID': team_id, '状态': state}, '已%s「%s」，当前状态：%s' % (verb, team['标题'], state))


@app.put('/api/teams/<int:team_id>/applies/read')
def api_mark_applies_read(team_id):
    """把这条组队下的报名标记为已读（名单页渲染完后调用），用于清除未读红点。"""
    user = current_user()
    team = db.query(
        'SELECT `组队ID`,`发起人ID` FROM `team_info` WHERE `组队ID`=%s', (team_id,), one=True
    )
    if not team:
        raise ApiError('这条组队不存在，可能已经被删除了', 404, 'NOT_FOUND')
    if team['发起人ID'] != user['用户ID'] and user['角色'] != '管理员':
        raise ApiError('只有发起人才能标记报名已读', 403, 'FORBIDDEN')

    affected, _ = db.execute(
        'UPDATE `team_apply` SET `是否已读`=1 WHERE `组队ID`=%s AND `是否已读`=0', (team_id,)
    )
    return ok({'标记条数': affected}, '已标记 %d 条报名为已读' % affected)


@app.get('/api/my/teams')
def api_my_teams():
    user = current_user()
    created = db.query(
        TEAM_SELECT + ' WHERE t.`发起人ID`=%s ORDER BY t.`开始时间` ASC, t.`组队ID` ASC',
        (user['用户ID'], user['用户ID']),
    )
    joined = db.query(
        TEAM_SELECT + ' WHERE t.`组队ID` IN (SELECT `组队ID` FROM `team_apply` WHERE `用户ID`=%s)'
        ' ORDER BY t.`开始时间` ASC, t.`组队ID` ASC',
        (user['用户ID'], user['用户ID']),
    )
    return ok(
        {
            '我发起的': [serialize_team(r, user['用户ID']) for r in created],
            '我报名的': [serialize_team(r, user['用户ID']) for r in joined],
        }
    )


# ============================================================
# 统一异常处理
# ============================================================

def _wants_json():
    """接口请求返回 JSON，页面请求返回 error.html —— 两者不再混用。"""
    return request.path.startswith('/api/') or request.path.startswith('/static/')


def _error_response(status, code, message, extra=None):
    if _wants_json():
        payload = {'ok': False, 'code': code, 'message': message}
        if extra:
            payload.update(extra)
        return jsonify(payload), status
    return render_template('error.html', code=status, message=message), status


@app.errorhandler(ApiError)
def handle_api_error(exc):
    return _error_response(exc.status, exc.code, exc.message, exc.extra)


@app.errorhandler(404)
def handle_404(exc):
    return _error_response(404, 'NOT_FOUND', '接口不存在' if _wants_json() else '页面不存在')


@app.errorhandler(500)
def handle_500(exc):
    return _error_response(500, 'SERVER_ERROR', '服务器出错了，请查看控制台日志')


@app.errorhandler(Exception)
def handle_uncaught(exc):
    if isinstance(exc, ApiError):
        return handle_api_error(exc)
    if isinstance(exc, HTTPException):
        if _wants_json():
            return _error_response(
                exc.code or 400, (exc.name or 'HTTP_ERROR').upper().replace(' ', '_'), exc.description
            )
        return exc.get_response()
    if isinstance(exc, pymysql.MySQLError):
        mapped = translate_db_error(exc)
        if mapped:
            return _error_response(mapped.status, mapped.code, mapped.message, mapped.extra)
        traceback.print_exc()
        return _error_response(400, 'DB_ERROR', '数据库操作失败：%s' % exc)
    traceback.print_exc()
    return _error_response(500, 'SERVER_ERROR', '服务器出错了：%s' % exc)


if __name__ == '__main__':
    print('运动组队系统启动：http://%s:%s' % (config.HOST, config.PORT))
    app.run(host=config.HOST, port=config.PORT, debug=config.DEBUG)
