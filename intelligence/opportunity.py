"""机会评分（任务五，§8.5 + §9 双评分模型）。

- 需求价值 / 个人开发适配分开评分，各归一到 0~25
- overall = (demand + feasibility) / 2，范围 0~25
- 初筛档位（§9.4）：≥20 interview / ≥15 research_more / 以下 watch
- 硬规则（§9.3 / V2.0）：独立来源数不足时不得进入访谈档；
  付费证据独立展示，不被其他维度高分掩盖
- 无 LLM 时用证据统计量做保守启发式评分，confidence 强制 low
"""
from __future__ import annotations

import json
import logging
import re

from storage.models import DimensionScores, OpportunityEvaluation

from intelligence.llm.providers import BudgetExceeded, LLMError
from intelligence.prompting import render_prompt

log = logging.getLogger("goi.intelligence.opportunity")

_FREQ_HINTS = re.compile(r"\b(every day|daily|every week|weekly|each time|constantly|all the time)\b", re.I)
_SEVERITY_HINTS = re.compile(r"\b(hours?|money|cost|expensive|lost|waste|risk|stress)\b", re.I)
_PAY_HINTS = re.compile(r"\b(pay|paid|paying|subscription|budget|\$\d+)\b", re.I)


def _weighted(scores: dict[str, float], weights: dict[str, float]) -> float:
    total = 0.0
    for dim, weight in weights.items():
        total += min(max(scores.get(dim, 0.0), 0.0), 5.0) * weight
    return round(total * 5, 2)  # 5 维 × 0~5 分 × 权重 → 0~25


def _heuristic_evaluation(evidence_rows: list, independent_sources: int) -> OpportunityEvaluation:
    """离线保守评分：只依赖证据统计，不臆测。confidence 恒为 low。"""
    text = " ".join((r["evidence_text"] or "") + " " + (r["core_problem"] or "") for r in evidence_rows)
    n = len(evidence_rows)
    demand_scores = {
        "user_reach": 1.0,  # 离线无法估计，保守取低分
        "frequency": 4.0 if _FREQ_HINTS.search(text) else 2.0,
        "severity": 4.0 if _SEVERITY_HINTS.search(text) else 2.0,
        "solution_gap": 3.0 if any(r["solution_gap"] for r in evidence_rows) else 2.0,
        "payment_evidence": 4.0 if _PAY_HINTS.search(text) else 0.0,
    }
    if n >= 3 and independent_sources >= 2:
        demand_scores["user_reach"] = 2.0
    feasibility_scores = {  # 离线对开发适配不做判断，全部取中位
        "mvp_cost": 3.0, "acquisition": 2.0, "maintenance": 3.0,
        "competition": 2.5, "revenue_potential": 2.0,
    }
    reasons = {dim: "离线启发式，未经 LLM 复核" for dim in list(demand_scores) + list(feasibility_scores)}
    return OpportunityEvaluation(
        demand=DimensionScores(scores=demand_scores, reasons=reasons),
        feasibility=DimensionScores(scores=feasibility_scores, reasons=reasons),
        confidence="low",
        recommendation="research_more",
        risks=["离线评分置信度低，配置 LLM 后重新评估"],
        validation_plan=["补充独立来源证据", "开展 3~5 次用户访谈"],
    )


def evaluate_opportunity(repo, opportunity, evidence_rows: list, llm,
                         scoring_cfg: dict) -> dict:
    """返回可写入 evaluations 表的 dict。"""
    opp_id = opportunity["id"]
    independent_sources = repo.opportunity_independent_source_count(opp_id)
    evidence_count = len(evidence_rows)

    heuristic_used = llm is None
    if llm is None:
        evaluation = _heuristic_evaluation(evidence_rows, independent_sources)
    else:
        competitors = repo.competitors_of(opp_id)
        opp_text = json.dumps({
            "title": opportunity["title"],
            "problem_statement": opportunity["problem_statement"],
            "target_users": opportunity["target_users"],
            "current_workaround": opportunity["current_workaround"],
            "existing_solution_gap": opportunity["existing_solution_gap"],
        }, ensure_ascii=False)
        evidence_text = "\n---\n".join(
            (r["evidence_text"] or r["core_problem"] or "")[:500] for r in evidence_rows[:10]
        )
        comp_text = json.dumps(
            [dict(c) for c in competitors], ensure_ascii=False, default=str
        ) if competitors else "（尚未分析）"
        prompt = render_prompt(
            "evaluate_opportunity",
            opportunity=opp_text, evidence=evidence_text, competitors=comp_text,
        )
        try:
            evaluation, _meta = llm.complete_json("evaluate", prompt, OpportunityEvaluation)
        except BudgetExceeded:
            raise  # 预算耗尽向上传播，由 cmd_evaluate 终止本批
        except LLMError as exc:
            # 单次 LLM 故障不中断批次，回退启发式评分（confidence 会被压为 low）
            log.warning("评估 LLM 调用失败，回退启发式（机会 #%s）：%s", opp_id, exc)
            evaluation = _heuristic_evaluation(evidence_rows, independent_sources)
            heuristic_used = True

    demand_score = _weighted(evaluation.demand.scores, scoring_cfg["demand_model"]["weights"])
    feasibility_score = _weighted(
        evaluation.feasibility.scores, scoring_cfg["feasibility_model"]["weights"]
    )
    overall = round((demand_score + feasibility_score) / 2, 2)

    thresholds = scoring_cfg["thresholds"]
    min_sources = scoring_cfg.get("min_independent_sources_for_interview", 2)
    payment_score = evaluation.demand.scores.get("payment_evidence", 0.0)

    if overall >= thresholds["interview_min"]:
        recommendation = "interview"
    elif overall >= thresholds["observe_min"]:
        recommendation = "research_more"
    else:
        recommendation = "watch"

    cap_notes = []
    # §9.3 硬规则：独立来源不足不得进访谈档
    if recommendation == "interview" and independent_sources < min_sources:
        recommendation = "research_more"
        cap_notes.append(f"独立来源数 {independent_sources} < {min_sources}，降为继续收集证据")
    # 付费证据独立展示：有付费证据时绝不建议 drop
    if evaluation.recommendation == "drop" and payment_score >= 3:
        cap_notes.append("存在付费证据，覆盖 LLM 的 drop 建议为 watch")
        recommendation = "watch"

    scoring_reason = json.dumps({
        "mode": "heuristic" if heuristic_used else "llm",
        "demand_reasons": evaluation.demand.reasons,
        "feasibility_reasons": evaluation.feasibility.reasons,
        "payment_evidence_score": payment_score,
        "cap_notes": cap_notes,
        "llm_recommendation": evaluation.recommendation,
        "risks": evaluation.risks,
        "validation_plan": evaluation.validation_plan,
    }, ensure_ascii=False)

    return {
        "opportunity_id": opp_id,
        "demand_score": demand_score,
        "feasibility_score": feasibility_score,
        "commercial_score": round(payment_score * 5, 2),
        "overall_score": overall,
        "confidence_level": evaluation.confidence,
        "evidence_count": evidence_count,
        "independent_source_count": independent_sources,
        "recommendation": recommendation,
        "scoring_reason": scoring_reason,
    }
