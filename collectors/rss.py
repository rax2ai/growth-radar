"""RSS/Atom 采集器（含 Discourse feed）。

- 首批 feed 清单见 config/sources.yaml（方案文档 §4.7）
- 原则：只订"用户说问题"的源；每月审计淘汰失效源
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

import feedparser

from pipeline.normalize import normalize_text
from storage.models import RawDocument

from .base import BaseCollector


def _entry_time(entry) -> str | None:
    for key in ("published_parsed", "updated_parsed"):
        t = getattr(entry, key, None)
        if t:
            return datetime.fromtimestamp(
                __import__("time").mktime(t), tz=timezone.utc
            ).strftime("%Y-%m-%d %H:%M:%S")
    return None


class RSSCollector(BaseCollector):
    """每个 feed 一个 Collector 实例，name 为 feed 名。"""

    def __init__(self, repo, source_config: dict, feed: dict):
        super().__init__(repo, source_config)
        self.feed = feed
        self.name = feed["name"]

    def fetch(self) -> Iterable[RawDocument]:
        parsed = feedparser.parse(
            self.feed["url"], request_headers={"User-Agent": "goi/0.1 (+rss reader)"}
        )
        for entry in parsed.entries:
            title = normalize_text(getattr(entry, "title", "") or "")
            summary = ""
            if getattr(entry, "content", None):
                summary = normalize_text(entry.content[0].get("value", ""))
            elif getattr(entry, "summary", None):
                summary = normalize_text(entry.summary)
            link = getattr(entry, "link", None)
            yield RawDocument(
                source=self.name,
                external_id=getattr(entry, "id", None) or link,
                url=link,
                title=title,
                content=summary or title,
                author=getattr(entry, "author", None),
                published_at=_entry_time(entry),
                ingestion_method="rss",
            )
