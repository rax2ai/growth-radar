"""每日机会雷达：分类常量（sitegen 与 analyzer 共用）。"""
from __future__ import annotations

CATEGORIES = [
    {"key": "selection", "code": "A", "name": "跨境电商 / 独立站选品", "short": "选品",
     "desc": "平台招商政策、海外消费趋势、选品窗口与合规变化"},
    {"key": "creator", "code": "B", "name": "自媒体 / 内容创业", "short": "自媒体",
     "desc": "平台创作者政策、投稿赛事、流量与变现新规"},
    {"key": "software", "code": "C", "name": "软件开发 / AI 工具", "short": "AI 工具",
     "desc": "AI 新产品、模型降价、工具发布与软件机会"},
    {"key": "side_hustle", "code": "D", "name": "副业 / 新消费", "short": "副业",
     "desc": "本地消费活动、补贴、节日窗口与轻副业机会"},
    {"key": "dev", "code": "E", "name": "开发者 / 独立开发", "short": "开发者",
     "desc": "GitHub 新秀、独立开发者产品与工程实践"},
]

CATEGORY_BY_KEY = {c["key"]: c for c in CATEGORIES}
CATEGORY_BY_CODE = {c["code"]: c for c in CATEGORIES}
CATEGORY_KEYS = [c["key"] for c in CATEGORIES]
