"""每日机会雷达：分类常量（sitegen 与 analyzer 共用）。"""
from __future__ import annotations

CATEGORIES = [
    {"key": "selection", "code": "A", "name": "跨境与独立站选品", "short": "跨境选品",
     "desc": "平台规则变化、海外消费趋势与选品窗口"},
    {"key": "creator", "code": "B", "name": "内容创作与自媒体", "short": "内容创作",
     "desc": "创作者政策、流量扶持与内容变现信号"},
    {"key": "software", "code": "C", "name": "AI 工具与软件产品", "short": "AI 软件",
     "desc": "AI 新产品、工具发布与软件商业机会"},
    {"key": "side_hustle", "code": "D", "name": "轻副业与新消费", "short": "轻副业",
     "desc": "本地消费活动、补贴与节日窗口"},
    {"key": "dev", "code": "E", "name": "开发者与独立产品", "short": "独立开发",
     "desc": "GitHub 新秀、独立开发者产品与工程实践"},
]

CATEGORY_BY_KEY = {c["key"]: c for c in CATEGORIES}
CATEGORY_BY_CODE = {c["code"]: c for c in CATEGORIES}
CATEGORY_KEYS = [c["key"] for c in CATEGORIES]
