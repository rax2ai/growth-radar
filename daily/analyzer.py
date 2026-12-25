"""每日机会雷达：把多源原始线索用 LLM 提炼成结构化机会（离线时回退启发式）。"""
from __future__ import annotations

import logging
from pathlib import Path

from pydantic import BaseModel, Field

from intelligence.llm.providers import BudgetExceeded, LLMError, get_provider

from .constants import CATEGORIES, CATEGORY_BY_KEY
from .store import recent_signals, save_issue, today_beijing

log = logging.getLogger("goi.daily.analyze")

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "daily_opportunity.md"


class OppModel(BaseModel):
    title: str
    rating: int = Field(default=3, ge=1, le=5)
    trigger_date: str = ""
    why_now: str = ""
    demand_evidence: str = ""
    supply_layer: str = ""
    target_audience: str = ""
    monetization: str = ""
    risks: str = ""
    source_urls: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)


class OppListModel(BaseModel):
    opportunities: list[OppModel] = Field(default_factory=list)


def _is_policy_signal(s: dict) -> bool:
    return str(s.get("source") or "").startswith("policy:")


def pick_signals(signals: list[dict], cat_key: str, max_n: int) -> list[dict]:
    """优先取 category_hint 匹配的线索，其中政策信号排在前面，不足时用其它近期线索补足。"""
    hinted = [s for s in signals if s.get("category_hint") == cat_key and s.get("url")]
    # 同一分类内先放政策信号，再保持原有时间顺序
    hinted.sort(key=lambda s: 0 if _is_policy_signal(s) else 1)
    rest = [s for s in signals if s.get("category_hint") != cat_key and s.get("url")]
    out = hinted[:max_n]
    if len(out) < max_n:
        out += rest[: max_n - len(out)]
    return out


def _source_label(source: str) -> str:
    source = str(source or "")
    if source.startswith("policy:"):
        return "政策·" + source[len("policy:"):]
    return source


def _signals_block(signals: list[dict]) -> str:
    lines = []
    for i, s in enumerate(signals, 1):
        title = (s.get("title") or "").replace("\n", " ")[:120]
        summary = (s.get("summary") or "").replace("\n", " ")[:260]
        lines.append(
            f"[{i}] 来源:{_source_label(s.get('source',''))} | 日期:{(s.get('published_at') or '')[:10]} | "
            f"标题:{title} | 摘要:{summary} | 链接:{s.get('url','')}"
        )
    return "\n".join(lines)


def _heuristic_opps(cat: dict, signals: list[dict], count: int, issue_date: str) -> list[dict]:
    out = []
    for s in signals[:count]:
        title = (s.get("title") or "").strip()[:80]
        summary = (s.get("summary") or "").strip()
        topics = [cat["short"]]
        if _is_policy_signal(s) and "政策" not in topics:
            topics = ["政策"]
        out.append({
            "category": cat["key"], "title": title, "rating": 3,
            "trigger_date": issue_date,
            "why_now": summary[:260] or title,
            "demand_evidence": f"线索来源：{s.get('source','')}（离线模式，未做深度验证）",
            "supply_layer": "待进一步分析（离线模式）",
            "target_audience": f"关注「{cat['name']}」方向的从业者与独立开发者",
            "monetization": "可结合自身资源，评估信息差、工具化或服务化切入点",
            "risks": "信息未经核实，请以原始来源为准并注意时效",
            "sources": [{"name": s.get("source", ""), "url": s.get("url", ""), "title": title}],
            "topics": topics,
            "analysis_method": "heuristic",
        })
    return out


def _normalize_llm_opps(raw: list[dict], cat: dict, candidates: list[dict], count: int,
                        issue_date: str) -> list[dict]:
    by_url = {s.get("url"): s for s in candidates if s.get("url")}
    out: list[dict] = []
    seen_titles = set()
    for item in raw:
        title = str(item.get("title") or "").strip()
        if len(title) < 4:
            continue
        key = title[:40]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        try:
            rating = max(1, min(5, int(item.get("rating") or 3)))
        except (TypeError, ValueError):
            rating = 3
        valid_urls = [u for u in (item.get("source_urls") or []) if u in by_url]
        if not valid_urls:
            valid_urls = [candidates[0]["url"]] if candidates else []
        sources = []
        for u in valid_urls[:2]:
            sig = by_url.get(u, {})
            sources.append({"name": sig.get("source", ""), "url": u,
                            "title": (sig.get("title") or "")[:120]})
        topics = [str(t).strip()[:24] for t in (item.get("topics") or []) if str(t).strip()]
        if not topics:
            topics = [cat["short"]]
        if any(_is_policy_signal(by_url.get(u, {})) for u in valid_urls) and "政策" not in topics:
            topics = (topics[:1] + ["政策"])[:2]
        out.append({
            "category": cat["key"],
            "title": title[:120],
            "rating": rating,
            "trigger_date": str(item.get("trigger_date") or issue_date)[:10],
            "why_now": str(item.get("why_now") or "").strip()[:600],
            "demand_evidence": str(item.get("demand_evidence") or "").strip()[:600],
            "supply_layer": str(item.get("supply_layer") or "").strip()[:500],
            "target_audience": str(item.get("target_audience") or "").strip()[:400],
            "monetization": str(item.get("monetization") or "").strip()[:600],
            "risks": str(item.get("risks") or "").strip()[:500],
            "sources": sources,
            "topics": topics[:2],
            "analysis_method": "llm",
        })
        if len(out) >= count:
            break
    return out


def _build_prompt(cat: dict, candidates: list[dict], count: int, issue_date: str) -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    return (template
            .replace("%ISSUE_DATE%", issue_date)
            .replace("%CATEGORY_NAME%", cat["name"])
            .replace("%CATEGORY_DESC%", cat["desc"])
            .replace("%COUNT%", str(count))
            .replace("%SIGNALS%", _signals_block(candidates)))


def generate_daily_issue(repo, cfg: dict, budget_cfg: dict | None = None,
                         issue_date: str | None = None) -> dict:
    """采集后的线索 → 各分类结构化机会 → 写入 daily_issues/daily_opportunities。"""
    issue_date = issue_date or today_beijing()
    max_age = int(cfg.get("signal_max_age_hours", 72))
    signals = recent_signals(repo.conn, max_age_hours=max_age)
    if not signals:
        log.warning("没有可用的近期线索，跳过本期生成")
        return {"issue_date": issue_date, "count": 0, "categories": {}}

    llm = get_provider(repo=repo, budget_cfg=budget_cfg or {})
    counts = cfg.get("counts", {})
    max_signals = int(cfg.get("max_signals_per_category", 16))
    all_opps: list[dict] = []
    cat_stats: dict = {}
    budget_out = False

    for cat in CATEGORIES:
        key = cat["key"]
        want = int(counts.get(key, 0))
        if want <= 0:
            continue
        candidates = pick_signals(signals, key, max_signals)
        if not candidates:
            cat_stats[key] = 0
            continue
        opps: list[dict] = []
        method = "heuristic"
        if llm is not None and not budget_out:
            try:
                prompt = _build_prompt(cat, candidates, want, issue_date)
                result, meta = llm.complete_json(
                    f"daily_{key}", prompt, OppListModel, model=None)
                raw = [m.model_dump() for m in (result.opportunities if result else [])]
                opps = _normalize_llm_opps(raw, cat, candidates, want, issue_date)
                if opps:
                    method = "llm"
                    log.info("分类 %s：LLM 生成 %d 条（输入 %s / 输出 %s tokens）",
                             key, len(opps), meta.get("input_tokens"), meta.get("output_tokens"))
            except BudgetExceeded as exc:
                budget_out = True
                log.warning("LLM 预算耗尽，后续分类回退离线模板：%s", exc)
            except (LLMError, Exception) as exc:  # noqa: BLE001
                log.warning("分类 %s LLM 分析失败，回退离线模板：%s", key, exc)
        if not opps:
            opps = _heuristic_opps(cat, candidates, want, issue_date)
            method = "heuristic"
        # 统一编号 A1..、B1..
        for i, o in enumerate(opps, 1):
            o["code"] = f"{cat['code']}{i}"
            o["category"] = key
        all_opps.extend(opps)
        cat_stats[key] = len(opps)

    if not all_opps:
        log.warning("本期未生成任何机会")
        return {"issue_date": issue_date, "count": 0, "categories": cat_stats}

    from datetime import datetime, timedelta
    from .store import BEIJING, now_str
    now = datetime.now(BEIJING)
    saved = save_issue(
        repo.conn, issue_date, all_opps,
        window_start=(now - timedelta(hours=max_age)).strftime("%Y-%m-%d %H:%M"),
        window_end=now.strftime("%Y-%m-%d %H:%M"),
    )
    saved["categories"] = cat_stats
    saved["methods"] = {c["key"]: next(
        (o["analysis_method"] for o in all_opps if o["category"] == c["key"]), "")
        for c in CATEGORIES if c["key"] in cat_stats}
    return saved
