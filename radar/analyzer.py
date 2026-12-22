"""雷达分析器：对高增长项目做"副业启发"分析。

与需求管道的 evaluate_opportunity 不同，这里回答的是五个启发式问题
（prompts/radar_inspiration.md）：
1. 它解决了什么问题    2. 为什么现在火    3. 形态可迁移点
4. 盲区/切入口         5. 对单人副业（每周 1~3 小时）是否可行

- LLM 模式：抓 README 摘要 + 近期 issue 标题作为证据，走 BudgetGuard
- 离线启发式：仅基于仓库元数据套模板，verdict 一律 watch，置信度低
- 同仓库同周已分析过的自动跳过（防重复烧额度）
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from pydantic import BaseModel

from intelligence.llm.providers import BudgetExceeded, LLMError
from intelligence.prompting import render_prompt
from storage.repository import Repository

log = logging.getLogger("goi.radar")


class RadarInsightSchema(BaseModel):
    problem_solved: str = ""
    why_now: str = ""
    transferable_form: str = ""
    blind_spots: str = ""
    feasibility_for_solo: str = ""
    verdict: str = "watch"           # build_adjacent / watch / skip
    inspiration: str = ""


def current_week() -> str:
    return datetime.now(timezone.utc).strftime("%Y-W%W")


def select_candidates(repo: Repository, min_weekly_growth: float = 30,
                      top_n: int = 10) -> list[dict]:
    """从增速榜选本周待分析项目：周增速达标的优先；同周已分析/已剔除的跳过。"""
    week = current_week()
    done = repo.radar_analyzed_this_week(week)
    board = repo.radar_growth_board()  # 榜单本身已过滤剔除名单
    candidates = []
    for item in board:
        if item["full_name"] in done:
            continue
        growth = item["weekly_growth"]
        if growth is None or growth < min_weekly_growth:
            continue
        candidates.append(item)
        if len(candidates) >= top_n:
            break
    return candidates


def select_initial_candidates(repo: Repository, top_n: int = 10,
                              min_stars: int = 5000, max_age_days: int = 540) -> list[dict]:
    """无周增速数据时的首期回退：按 star 选取近一年半内创建的高关注项目。"""
    week = current_week()
    done = repo.radar_analyzed_this_week(week)
    excluded = repo.radar_exclusions()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime("%Y-%m-%d")
    rows = repo.conn.execute(
        "SELECT * FROM gh_radar_repos ORDER BY stars DESC").fetchall()
    out: list[dict] = []
    for row in rows:
        d = dict(row)
        name = d.get("full_name", "")
        if name in done or name in excluded:
            continue
        if (d.get("repo_created_at") or "") < cutoff:
            continue
        if (d.get("stars") or 0) < min_stars:
            continue
        try:
            topics = json.loads(d.get("topics") or "[]")
        except (TypeError, ValueError):
            topics = []
        d["topics"] = topics
        desc = (d.get("description") or "").lower()
        if any(k in desc for k in ("awesome list", "curated list", "collection of")) \
                or "awesome-list" in topics:
            continue
        out.append(d)
        if len(out) >= top_n:
            break
    return out


class _RepoContextFetcher:
    """抓 README 与近期 issue 标题作为 LLM 证据。失败降级为仅用元数据。"""

    def __init__(self, api_url: str = "https://api.github.com"):
        self.api_url = api_url
        headers = {"Accept": "application/vnd.github+json",
                   "User-Agent": "goi-radar/0.3",
                   "X-GitHub-Api-Version": "2022-11-28"}
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._headers = headers

    def readme_excerpt(self, full_name: str, max_chars: int = 4000) -> str:
        try:
            with httpx.Client(headers={**self._headers,
                                       "Accept": "application/vnd.github.raw"},
                              timeout=20.0, follow_redirects=True) as client:
                resp = client.get(f"{self.api_url}/repos/{full_name}/readme")
                if resp.status_code == 200:
                    return resp.text[:max_chars]
        except httpx.HTTPError as exc:
            log.info("[%s] README 抓取失败（不影响分析）：%s", full_name, exc)
        return ""

    def recent_issue_titles(self, full_name: str, limit: int = 15) -> list[str]:
        try:
            with httpx.Client(headers=self._headers, timeout=20.0,
                              follow_redirects=True) as client:
                resp = client.get(
                    f"{self.api_url}/repos/{full_name}/issues",
                    params={"state": "all", "per_page": limit, "sort": "updated"},
                )
                if resp.status_code != 200:
                    return []
                return [i["title"] for i in resp.json()
                        if "pull_request" not in i][:limit]
        except httpx.HTTPError as exc:
            log.info("[%s] issue 抓取失败（不影响分析）：%s", full_name, exc)
            return []


def heuristic_insight(candidate: dict) -> RadarInsightSchema:
    """离线启发式：仅元数据套模板，verdict 恒为 watch（需 LLM 复核）。"""
    desc = (candidate.get("description") or "（无描述）").strip()
    topics = "、".join(candidate.get("topics") or []) or "无"
    lang = candidate.get("language") or "未知"
    growth = candidate.get("weekly_growth")
    growth_txt = f"周增速约 {growth:.0f} star" if growth else "增速未知"
    return RadarInsightSchema(
        problem_solved=f"（离线推断）项目简介：{desc}",
        why_now=f"（离线推断）近期受关注（{growth_txt}）；标签：{topics}。原因需 LLM 复核。",
        transferable_form=f"（离线推断）主要语言 {lang}。若当前只有 CLI/SDK 形态，"
                          "可评估 Web UI / 托管版 / 浏览器插件等更低门槛形态。",
        blind_spots="（离线推断）待 LLM 分析：语言本地化、非开发者人群、移动端、周边工具链。",
        feasibility_for_solo="未知（离线模式不评估可行性）",
        verdict="watch",
        inspiration=f"{candidate['full_name']}（{growth_txt}）：{desc}。"
                    "离线模式仅登记线索，配置 LLM_API_KEY 后重新分析可获得完整启发。",
    )


def analyze_candidates(repo: Repository, candidates: list[dict], llm,
                       config: Optional[dict] = None) -> int:
    """对候选项目逐个分析并写入 gh_radar_insights。返回成功条数。"""
    config = config or {}
    fetcher = _RepoContextFetcher(config.get("api_url", "https://api.github.com"))
    week = current_week()
    done = 0
    for cand in candidates:
        try:
            if llm is not None:
                readme = fetcher.readme_excerpt(cand["full_name"])
                issues = fetcher.recent_issue_titles(cand["full_name"])
                prompt = render_prompt(
                    "radar_inspiration",
                    full_name=cand["full_name"],
                    url=cand.get("url") or "",
                    description=cand.get("description") or "",
                    language=cand.get("language") or "未知",
                    topics="、".join(cand.get("topics") or []) or "无",
                    stars=cand.get("stars") or 0,
                    weekly_growth=cand.get("weekly_growth") or 0,
                    repo_created_at=cand.get("repo_created_at") or "未知",
                    readme=readme or "（README 未获取到）",
                    issues="\n".join(f"- {t}" for t in issues) or "（issue 未获取到）",
                )
                insight, _meta = llm.complete_json(
                    "radar_inspiration", prompt, RadarInsightSchema)
                method = "llm"
            else:
                insight, method = heuristic_insight(cand), "heuristic"
        except BudgetExceeded as exc:
            log.warning("预算耗尽，停止雷达分析：%s", exc)
            break
        except (LLMError, Exception) as exc:  # noqa: BLE001 单项目失败不阻塞榜单
            log.error("雷达分析 %s 失败，回退离线模板：%s", cand["full_name"], exc)
            insight, method = heuristic_insight(cand), "heuristic"

        repo.insert_radar_insight({
            "full_name": cand["full_name"], "week": week,
            "stars": cand.get("stars"), "weekly_growth": cand.get("weekly_growth"),
            **insight.model_dump(), "analysis_method": method,
        })
        done += 1
        log.info("雷达分析完成：%s（%s，verdict=%s）",
                 cand["full_name"], method, insight.verdict)
    return done
