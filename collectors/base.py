"""采集器基类：统一执行流程、错误隔离与任务日志。

架构原则（方案文档 §5.1）：Connector 失效只影响该来源，不阻塞整体。
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Iterable

from pipeline.deduplicate import content_hash
from pipeline.language import detect_language
from pipeline.quality_filter import quality_check
from storage.models import RawDocument
from storage.repository import Repository

log = logging.getLogger("goi.collectors")


class BaseCollector(ABC):
    name: str = "base"

    def __init__(self, repo: Repository, source_config: dict):
        self.repo = repo
        self.config = source_config

    @abstractmethod
    def fetch(self) -> Iterable[RawDocument]:
        """从数据源拉取原始文档。"""
        ...

    def run(self) -> dict:
        """执行采集：注册来源 → 抓取 → 清洗入库 → 记录任务。单源异常不外抛。"""
        source_id = self.repo.ensure_source(
            self.name,
            type_=self.config.get("type", ""),
            authorization_status=self.config.get("authorization_status", "unknown"),
            fallback_plan=self.config.get("fallback_plan", ""),
            weight=self.config.get("weight", "medium"),
        )
        job_id = self.repo.start_job("collect", self.name)
        fetched, saved, skipped = 0, 0, 0
        try:
            docs = list(self.fetch())
            fetched = len(docs)
            saved, skipped = self.repo.bulk_insert_documents(
                docs, source_id, content_hash, detect_language, quality_check
            )
            self.repo.finish_job(job_id, "success", fetched, saved)
            log.info("[%s] fetched=%d saved=%d skipped=%d", self.name, fetched, saved, skipped)
        except Exception as exc:  # 单源失败不阻塞其他来源
            self.repo.finish_job(job_id, "failed", fetched, saved, error=str(exc)[:500])
            log.error("[%s] collect failed: %s", self.name, exc)
        return {"source": self.name, "fetched": fetched, "saved": saved, "skipped": skipped}
