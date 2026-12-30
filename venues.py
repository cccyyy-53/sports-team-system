# -*- coding: utf-8 -*-
"""
场馆 / 场地目录。

为什么放在服务端的一个模块里，而不是：
  · 写死在 JS 里 —— 前后端各存一份，改一处忘一处；
  · 新建一张 venue 表 —— 会把表数从 4 张变成 5~6 张，
    E-R 图、转表 PPT、数据字典、种子数据全要跟着改。

本期定位：场馆是「低频变更」的基础字典，用配置维护足够；
若以后要后台可维护，再抽 venue(场馆) / court(场地) 两张表 + 外键，
把 team_info.活动地点 换成 场地ID，那才是彻底方案（见《设计变更说明》二期）。

数据结构：
    { 运动名称: [ {name: 场馆名, courts: [场地名, ...]}, ... ] }

courts 的三种写法，对应三种交互：
    []                → 该场馆不分场地，不需要选（操场、绿道、健身房、足球场）
    ['浅水区']        → 只有一个固定区域，自动选中（游泳馆）
    ['场地一', ...]   → 多片场地，需要选（篮球场、羽毛球馆、球台、网球场、排球场）

活动地点的最终文本格式：
    有场地 → "羽毛球馆·场地三"
    单固定 → "游泳馆·浅水区"
    无场地 → "中心操场"
分隔符用中文间隔号「·」，既好读，也不容易和普通地名里的符号撞。
"""

SEP = '·'

VENUES = {
    '篮球': [
        {'name': '体育馆篮球场', 'courts': ['场地一', '场地二', '场地三', '场地四', '场地五', '场地六']},
        {'name': '室外篮球场', 'courts': ['场地一', '场地二', '场地三', '场地四']},
    ],
    '羽毛球': [
        {'name': '羽毛球馆', 'courts': ['场地一', '场地二', '场地三', '场地四', '场地五', '场地六']},
        {'name': '体育馆副馆', 'courts': ['场地一', '场地二', '场地三', '场地四']},
    ],
    # 以下五个项目不需要分场地，只选场馆
    '跑步': [
        {'name': '中心操场', 'courts': []},
        {'name': '环校绿道', 'courts': []},
    ],
    '足球': [
        {'name': '足球场', 'courts': []},
        {'name': '五人制足球场', 'courts': []},
    ],
    '骑行': [
        {'name': '滨海绿道', 'courts': []},
        {'name': '环湖绿道', 'courts': []},
    ],
    '健身': [
        {'name': '健身房', 'courts': []},
    ],
    # 游泳不分区，固定浅水区
    '游泳': [
        {'name': '游泳馆', 'courts': ['浅水区']},
    ],
    # 以下三项需要分场地
    '乒乓球': [
        {'name': '乒乓球馆', 'courts': ['球台一', '球台二', '球台三', '球台四', '球台五', '球台六']},
    ],
    '网球': [
        {'name': '网球场', 'courts': ['场地一', '场地二', '场地三', '场地四', '场地五', '场地六']},
    ],
    '排球': [
        {'name': '排球场', 'courts': ['场地一', '场地二', '场地三', '场地四']},
        {'name': '沙滩排球场', 'courts': ['场地一', '场地二']},
    ],
}

# 没配置过的运动项目走这里，保证新建运动项目也不会把表单卡死
DEFAULT_VENUES = [
    {'name': '其他场地', 'courts': []},
]


def venues_of(sport_name):
    """按运动名称取场馆列表；未配置的返回默认项。"""
    return VENUES.get((sport_name or '').strip(), DEFAULT_VENUES)


def compose(venue, court=None):
    """拼成活动地点的最终文本。"""
    venue = (venue or '').strip()
    court = (court or '').strip()
    if venue and court:
        return venue + SEP + court
    return venue


def parse(place):
    """把已存储的地点文本拆回 (场馆, 场地)。拆不出来时返回 (原值, None)。"""
    text = (place or '').strip()
    if SEP in text:
        venue, court = text.split(SEP, 1)
        return venue.strip(), court.strip()
    return text, None


# 场馆名 → 场地列表（跨运动项目合并，用于校验；同名的场馆场地一致）
_VENUE_COURTS = {}
for _items in VENUES.values():
    for _v in _items:
        _VENUE_COURTS.setdefault(_v['name'], list(_v['courts']))


def check_place(place):
    """校验活动地点是否「选到底了」，返回错误信息；没问题返回 None。

    三种情况：
      1. 地点是「有多个场地的场馆」但没带场地 → 不合法，必须选到具体场地
         （如 '乒乓球馆' 应为 '乒乓球馆·球台二'）
      2. 带了场地名，但不在该场馆的场地列表里 → 不合法
      3. 其他（没配过的场馆、自由填写的地点）→ 放行，不干涉
    """
    text = (place or '').strip()
    if not text:
        return None
    venue, court = parse(text)

    if court is None:
        courts = _VENUE_COURTS.get(venue)
        if courts and len(courts) > 1:
            return '「%s」有 %d 个场地，请选到具体场地（例如「%s%s%s」）' % (
                venue, len(courts), venue, SEP, courts[0])
        # 场馆只有一个固定区域（如游泳馆·浅水区）或不分场地 → 允许只填场馆
        return None

    courts = _VENUE_COURTS.get(venue)
    if courts and court not in courts:
        return '「%s」没有「%s」这个场地，可选：%s' % (venue, court, '、'.join(courts))
    return None


def court_required(place):
    """这个地点是不是还差一步「选场地」。"""
    venue, court = parse(place)
    courts = _VENUE_COURTS.get(venue)
    return bool(courts) and len(courts) > 1 and court is None
