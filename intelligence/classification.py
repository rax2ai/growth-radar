"""主题分类：按 config/keywords.yaml 的 topics 做关键词打标。

仅为初始发现的粗分类；不限制系统发现分类之外的需求（§4.6）。
无命中时返回 None，表示"分类之外"，这是正常结果。
"""
from __future__ import annotations


def classify_topic(text: str, topics: dict) -> str | None:
    lower = text.lower()
    best_topic, best_hits = None, 0
    for topic, cfg in topics.items():
        hits = sum(1 for kw in cfg.get("keywords", []) if kw.lower() in lower)
        if hits > best_hits:
            best_topic, best_hits = topic, hits
    return best_topic
