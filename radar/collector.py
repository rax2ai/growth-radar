"""GitHub 高增长雷达采集器：Search API 分桶轮询 + star 快照。

原理（对应方案 V0.3 讨论）：
- Search API 单次查询最多返回 1000 条，无法一次拉全站，
  因此按 star 区间分桶轮询（stars:100..500 / 500..2000 / ...），
  每桶按 stars 倒序取前 N 条——监控的是"各档位头部"，不是字面意义的全量；
- 另加一条"新仓库"查询（created:>N 天前 且 stars>=M），捕捉刚冒头的项目；
- 每次运行写一条快照（gh_radar_snapshots），周增速由差分计算得出——
  绝对 star 是存量，增速才是信号；
- 频率建议每周一次（web 定时任务可配）。Search API 限流：
  匿名 10 次/分，带 GITHUB_TOKEN 30 次/分，默认每次请求间隔 7 秒（有 token 时 2.5 秒）。
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import httpx

from storage.repository import Repository

log = logging.getLogger("goi.radar")


def build_bucket_queries(buckets: list[list], per_bucket_limit: int) -> list[tuple[str, int]]:
    """把 [[100,500],[500,2000],[10000,null]] 转为 (query, limit) 列表。"""
    queries = []
    for lo, hi in buckets:
        rng = f"stars:{lo}..{hi}" if hi else f"stars:>={lo}"
        queries.append((rng, per_bucket_limit))
    return queries


def build_new_repo_query(days: int, min_stars: int) -> str:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    return f"created:>{since} stars:>={min_stars}"


class GitHubRadarCollector:
    """不按 BaseCollector 走 documents 管道——雷达数据有自己的表。"""

    name = "github_radar"

    def __init__(self, repo: Repository, config: dict):
        self.repo = repo
        self.config = config
        self._has_token = bool(os.environ.get("GITHUB_TOKEN", "").strip())

    def _headers(self) -> dict:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "goi-radar/0.3",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _interval(self) -> float:
        if "request_interval_seconds" in self.config:
            return float(self.config["request_interval_seconds"])
        return 2.5 if self._has_token else 7.0

    def fetch(self) -> Iterable[dict]:
        api = self.config.get("api_url", "https://api.github.com")
        queries = build_bucket_queries(
            self.config.get("star_buckets", [[100, 500], [500, 2000], [2000, 10000]]),
            int(self.config.get("per_bucket_limit", 200)),
        )
        queries.append((
            build_new_repo_query(
                int(self.config.get("new_repo_days", 14)),
                int(self.config.get("new_repo_min_stars", 20)),
            ),
            int(self.config.get("new_repo_limit", 100)),
        ))

        seen: set[str] = set()
        interval = self._interval()
        with httpx.Client(headers=self._headers(), timeout=20.0,
                          follow_redirects=True) as client:
            for qi, (query, limit) in enumerate(queries):
                if qi > 0:
                    time.sleep(interval)  # 遵守 Search API 限流
                try:
                    yield from self._search_bucket(client, api, query, limit, seen, interval)
                except httpx.HTTPError as exc:
                    # 单桶失败（限流/网络）不清零其他桶
                    log.warning("[%s] 查询 %r 失败，跳过：%s", self.name, query, exc)

    def _search_bucket(self, client: httpx.Client, api: str, query: str,
                       limit: int, seen: set[str], interval: float) -> Iterable[dict]:
        page = 1
        fetched = 0
        while fetched < limit:
            if page > 1:
                time.sleep(interval)
            resp = client.get(
                f"{api}/search/repositories",
                params={"q": query, "sort": "stars", "order": "desc",
                        "per_page": min(100, limit - fetched), "page": page},
            )
            resp.raise_for_status()
            items = resp.json().get("items", [])
            if not items:
                break
            for item in items:
                full_name = item.get("full_name")
                if not full_name or full_name in seen:
                    continue
                seen.add(full_name)
                fetched += 1
                yield {
                    "full_name": full_name,
                    "url": item.get("html_url"),
                    "description": item.get("description") or "",
                    "language": item.get("language") or "",
                    "topics": item.get("topics") or [],
                    "stars": item.get("stargazers_count", 0),
                    "forks": item.get("forks_count", 0),
                    "open_issues": item.get("open_issues_count", 0),
                    "repo_created_at": (item.get("created_at") or "").replace("T", " ").rstrip("Z"),
                }
            if len(items) < 100:
                break
            page += 1

    def run(self) -> dict:
        """执行采集：登记来源 → 抓榜 → 写快照 → 记录任务。异常不外抛。"""
        self.repo.ensure_source(
            self.name, type_=self.config.get("type", "official_api"),
            authorization_status=self.config.get("authorization_status", "official_api"),
            fallback_plan=self.config.get("fallback_plan", "手动浏览 GitHub Trending"),
            weight=self.config.get("weight", "medium"),
        )
        job_id = self.repo.start_job("radar-collect", self.name)
        excluded = self.repo.radar_exclusions()
        fetched = skipped_excluded = 0
        try:
            for info in self.fetch():
                if info["full_name"] in excluded:
                    skipped_excluded += 1  # 剔除名单：不写快照、不刷新元数据
                    continue
                self.repo.upsert_radar_repo(info)
                self.repo.insert_radar_snapshot(
                    info["full_name"], info["stars"], info["forks"], info["open_issues"])
                fetched += 1
            self.repo.finish_job(job_id, "success", fetched + skipped_excluded, fetched)
            log.info("[%s] 快照入库：%d 个仓库（剔除跳过 %d）",
                     self.name, fetched, skipped_excluded)
        except Exception as exc:  # 与 BaseCollector 一致：失败只记录不外抛
            self.repo.finish_job(job_id, "failed", fetched, fetched, error=str(exc)[:500])
            log.error("[%s] collect failed: %s", self.name, exc)
        return {"source": self.name, "fetched": fetched}


def prune_snapshots(repo: Repository, keep_days: int = 400):
    """快照清理（可选）：默认保留一年以上，周级运行下数据量很小。"""
    repo.conn.execute(
        "DELETE FROM gh_radar_snapshots WHERE captured_at < datetime('now', ?)",
        (f"-{int(keep_days)} days",),
    )
    repo.conn.commit()
