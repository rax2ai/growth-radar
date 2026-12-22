"""Reddit 官方 API 采集器 —— 预留槽位（默认不启用）。

背景（方案文档 §4.2 / §0.1）：
- 2026-10-31 起 Reddit 不再接受公共 Data API 新申请，2027-03 计划终止公共访问。
- 本系统不使用 .rss（2026-11-13 停用）与任何无凭证抓取。

启用条件：取得 Reddit 书面授权（研究者计划或商业协议）后，
在 config/sources.yaml 将 reddit_api.enabled 置为 true，并在此实现 fetch()。
架构上实现本类的 fetch 即可无缝接入流水线，其余模块无需改动。
"""
from __future__ import annotations

from typing import Iterable

from storage.models import RawDocument

from .base import BaseCollector


class RedditAPICollector(BaseCollector):
    name = "reddit_api"

    def fetch(self) -> Iterable[RawDocument]:
        raise NotImplementedError(
            "Reddit API 未授权。请使用 f5bot / manual_entry / reddit_archive 通道，"
            "或取得 Reddit 书面授权后再实现本采集器。"
        )
