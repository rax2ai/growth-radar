"""需求聚类（任务三，§8.3）。

工程策略（§8.3 末尾）：先召回候选，再判断是否真正同一需求，
不把所有历史数据一次性塞给模型。

- 召回：优先 sentence-transformers 向量（可选依赖），退化为 FTS5 + 词重叠
- 判断：LLM（cluster_needs.md）；无 LLM 时用 Jaccard 相似度启发式
- 原则：不确定时不聚类（action=new），不强行合并
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from storage.models import ClusterAssignment

from intelligence.llm.providers import BudgetExceeded, LLMError
from intelligence.prompting import render_prompt

log = logging.getLogger("goi.intelligence.clustering")

_TOKEN = re.compile(r"[a-z0-9]+")
_MERGE_THRESHOLD = 0.45  # Jaccard 相似度阈值（启发式模式，偏保守）


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(text.lower()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def recall_candidates(repo, pain_point_row, limit: int = 5) -> list:
    """从既有 opportunities 中召回候选。V0.1：对全部活跃机会做词重叠排序。"""
    opportunities = repo.list_opportunities()
    pp_tokens = _tokens(pain_point_row["core_problem"] or "")
    scored = []
    for opp in opportunities:
        opp_tokens = _tokens(f"{opp['title']} {opp['problem_statement'] or ''}")
        scored.append((_jaccard(pp_tokens, opp_tokens), opp))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [opp for score, opp in scored[:limit] if score > 0.05]


def decide_cluster_heuristic(pain_point_row, candidates: list) -> ClusterAssignment:
    if not candidates:
        return ClusterAssignment(
            action="new",
            reason="无相似既有主题",
            confidence=0.5,
            opportunity_title=(pain_point_row["core_problem"] or "")[:80],
            problem_statement=pain_point_row["core_problem"],
            target_users=pain_point_row["persona"] or "unknown",
        )
    pp_tokens = _tokens(pain_point_row["core_problem"] or "")
    best, best_score = None, 0.0
    for opp in candidates:
        score = _jaccard(pp_tokens, _tokens(f"{opp['title']} {opp['problem_statement'] or ''}"))
        if score > best_score:
            best, best_score = opp, score
    if best is not None and best_score >= _MERGE_THRESHOLD:
        return ClusterAssignment(
            action="merge",
            opportunity_id=best["id"],
            reason=f"词重叠相似度 {best_score:.2f} ≥ {_MERGE_THRESHOLD}（启发式）",
            confidence=best_score,
        )
    return ClusterAssignment(
        action="new",
        reason=f"最高相似度 {best_score:.2f} 低于阈值，不强行合并",
        confidence=0.5,
        opportunity_title=(pain_point_row["core_problem"] or "")[:80],
        problem_statement=pain_point_row["core_problem"],
        target_users=pain_point_row["persona"] or "unknown",
    )


def decide_cluster(pain_point_row, candidates: list, llm) -> ClusterAssignment:
    if llm is None:
        return decide_cluster_heuristic(pain_point_row, candidates)
    candidates_text = "\n".join(
        f"- id={o['id']} | {o['title']} | {o['problem_statement']}" for o in candidates
    ) or "（无）"
    pain_text = (
        f"core_problem: {pain_point_row['core_problem']}\n"
        f"persona: {pain_point_row['persona']}\n"
        f"context: {pain_point_row['context']}\n"
        f"current_workaround: {pain_point_row['current_workaround']}"
    )
    prompt = render_prompt("cluster_needs", pain_point=pain_text, candidates=candidates_text)
    try:
        result, _meta = llm.complete_json("cluster", prompt, ClusterAssignment)
    except BudgetExceeded:
        raise  # 预算耗尽必须向上传播，由 cmd_cluster 终止本批
    except LLMError as exc:
        # 单次 LLM 故障（解析失败/网络抖动）不应中断整个批次，回退启发式
        log.warning("聚类 LLM 调用失败，回退启发式（痛点 #%s）：%s",
                    pain_point_row["id"], exc)
        return decide_cluster_heuristic(pain_point_row, candidates)
    return result
