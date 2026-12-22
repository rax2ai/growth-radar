"""Reddit 历史归档检索器（按需，P1）。

用途：选定赛道后，用 Pushshift / Academic Torrents 月度 dump 做离线回溯分析。
V0.1 提供 zst/ndjson 行式读取与关键词过滤，把命中帖子转为 document 入库。

合规约束（方案文档 §7.7）：
- 归档内容标记 ingestion_method='archive_import'
- 仅用于内部分析与线索发现；禁止用于模型训练；禁止对外再分发
- 输出物只保留聚合结论与原始链接，不复制大段原文
"""
from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Iterable, Iterator

from storage.models import RawDocument

from .base import BaseCollector

log = logging.getLogger("goi.collectors.reddit_archive")


def _open_maybe_zst(path: Path):
    if path.suffix == ".zst":
        try:
            import zstandard as zstd  # 可选依赖：pip install zstandard
        except ImportError as exc:
            raise RuntimeError("读取 .zst 需要安装 zstandard") from exc
        fh = open(path, "rb")
        reader = zstd.ZstdDecompressor().stream_reader(fh)
        return io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
    return open(path, "r", encoding="utf-8", errors="replace")


def iter_ndjson(path: Path) -> Iterator[dict]:
    with _open_maybe_zst(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


class RedditArchiveCollector(BaseCollector):
    name = "reddit_archive"

    def fetch(self) -> Iterable[RawDocument]:
        archive_path = Path(self.config.get("path", ""))
        keywords = [k.lower() for k in self.config.get("keywords", [])]
        max_hits = int(self.config.get("max_hits", 500))
        if not archive_path.is_file():
            raise RuntimeError(f"归档文件不存在：{archive_path}")
        hits = 0
        for record in iter_ndjson(archive_path):
            title = record.get("title", "") or ""
            body = record.get("selftext", "") or record.get("body", "") or ""
            haystack = f"{title}\n{body}".lower()
            if keywords and not any(k in haystack for k in keywords):
                continue
            permalink = record.get("permalink", "")
            url = f"https://www.reddit.com{permalink}" if permalink else record.get("url")
            yield RawDocument(
                source=self.name,
                external_id=record.get("id"),
                url=url,
                title=title or body[:120],
                content=body or title,
                author=record.get("author"),
                ingestion_method="archive_import",
            )
            hits += 1
            if hits >= max_hits:
                break
        log.info("reddit_archive 命中 %d 条（上限 %d）", hits, max_hits)
