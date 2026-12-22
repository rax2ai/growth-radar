"""Hacker News 采集器：官方 Firebase API。

- Ask HN / Show HN 及头部评论（方案文档 §4.3）
- API 文档：https://github.com/HackerNews/API
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

import httpx

from pipeline.normalize import normalize_text
from storage.models import RawDocument

from .base import BaseCollector

_TIMEOUT = httpx.Timeout(15.0)


class HackerNewsCollector(BaseCollector):
    name = "hackernews"

    def _get(self, client: httpx.Client, path: str):
        resp = client.get(f"{self.config['base_url']}{path}", timeout=_TIMEOUT)
        resp.raise_for_status()
        return resp.json()

    def _item_to_doc(self, client: httpx.Client, item_id: int, kind: str) -> Iterable[RawDocument]:
        item = self._get(client, f"/item/{item_id}.json")
        if not item or item.get("deleted") or item.get("dead"):
            return
        published = datetime.fromtimestamp(item.get("time", 0), tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        title = item.get("title", "")
        text = normalize_text(item.get("text", "") or "")
        url = item.get("url") or f"https://news.ycombinator.com/item?id={item_id}"
        yield RawDocument(
            source=self.name,
            external_id=str(item_id),
            url=url,
            title=title,
            content=text or title,
            author=item.get("by"),
            published_at=published,
            ingestion_method="api",
        )
        # 头部评论：一手需求证据常藏在评论里
        for kid in (item.get("kids") or [])[: self.config.get("comments_per_story", 5)]:
            comment = self._get(client, f"/item/{kid}.json")
            if not comment or comment.get("deleted") or comment.get("dead"):
                continue
            ctext = normalize_text(comment.get("text", "") or "")
            if not ctext:
                continue
            yield RawDocument(
                source=self.name,
                external_id=str(kid),
                url=f"https://news.ycombinator.com/item?id={kid}",
                title=f"Comment on: {title}",
                content=ctext,
                author=comment.get("by"),
                published_at=datetime.fromtimestamp(
                    comment.get("time", 0), tz=timezone.utc
                ).strftime("%Y-%m-%d %H:%M:%S"),
                ingestion_method="api",
            )

    def fetch(self) -> Iterable[RawDocument]:
        per_run = self.config.get("stories_per_run", 30)
        with httpx.Client(headers={"User-Agent": "goi/0.1"}) as client:
            feeds = []
            if self.config.get("fetch_ask", True):
                feeds.append("/askstories.json")
            if self.config.get("fetch_show", True):
                feeds.append("/showstories.json")
            for feed in feeds:
                ids = (self._get(client, feed) or [])[:per_run]
                for item_id in ids:
                    yield from self._item_to_doc(client, item_id, feed)
