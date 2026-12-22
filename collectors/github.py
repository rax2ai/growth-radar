"""GitHub Issues 采集器：官方 REST API。

- 目标：Feature Requests、缺陷抱怨、工作流需求（方案文档 §4.3）
- 文档：https://docs.github.com/en/rest
- 匿名 60 次/小时；配置 GITHUB_TOKEN 后 5000 次/小时
"""
from __future__ import annotations

import logging
import os
from typing import Iterable

import httpx

from pipeline.normalize import normalize_text
from storage.models import RawDocument

from .base import BaseCollector

log = logging.getLogger("goi.collectors")


class GitHubCollector(BaseCollector):
    name = "github"

    def _headers(self) -> dict:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "goi/0.1",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def fetch(self) -> Iterable[RawDocument]:
        api = self.config.get("api_url", "https://api.github.com")
        per_repo = self.config.get("issues_per_repo", 50)
        # follow_redirects：仓库改名/迁移后旧路径会 301 到 repositories/{id}
        with httpx.Client(headers=self._headers(), timeout=20.0,
                          follow_redirects=True) as client:
            for repo in self.config.get("repos", []):
                try:
                    resp = client.get(
                        f"{api}/repos/{repo}/issues",
                        params={"state": "all", "per_page": min(per_repo, 100), "sort": "updated"},
                    )
                    resp.raise_for_status()
                except httpx.HTTPError as exc:
                    # 单仓库失败（改名未跟随、限流、删除）不应清零整个来源
                    log.warning("[%s] 仓库 %s 拉取失败，跳过：%s", self.name, repo, exc)
                    continue
                for issue in resp.json():
                    if "pull_request" in issue:  # 跳过 PR
                        continue
                    labels = ",".join(lb["name"] for lb in issue.get("labels", []))
                    body = normalize_text(issue.get("body") or "")
                    content = f"[labels: {labels}]\n{body}" if labels else body
                    yield RawDocument(
                        source=self.name,
                        external_id=f"{repo}#{issue['number']}",
                        url=issue.get("html_url"),
                        title=f"[{repo}] {issue.get('title', '')}",
                        content=content,
                        author=(issue.get("user") or {}).get("login"),
                        published_at=(issue.get("created_at") or "").replace("T", " ").rstrip("Z"),
                        ingestion_method="api",
                    )
