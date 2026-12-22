import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from intelligence.opportunity import _weighted, evaluate_opportunity
from pipeline.deduplicate import content_hash
from storage.models import (
    DimensionScores,
    OpportunityEvaluation,
    RawDocument,
)

SCORING_CFG = {
    "demand_model": {"weights": {
        "user_reach": 0.20, "frequency": 0.20, "severity": 0.25,
        "solution_gap": 0.20, "payment_evidence": 0.15}},
    "feasibility_model": {"weights": {
        "mvp_cost": 0.25, "acquisition": 0.25, "maintenance": 0.20,
        "competition": 0.15, "revenue_potential": 0.15}},
    "thresholds": {"interview_min": 20, "observe_min": 15},
    "min_independent_sources_for_interview": 2,
}

HIGH_SCORES = {
    "user_reach": 5.0, "frequency": 5.0, "severity": 5.0,
    "solution_gap": 5.0, "payment_evidence": 5.0,
}
HIGH_FEASIBILITY = {
    "mvp_cost": 5.0, "acquisition": 5.0, "maintenance": 5.0,
    "competition": 5.0, "revenue_potential": 5.0,
}


class FakeLLM:
    """模拟 LLM 返回满分评估，用于测试评分层硬规则。"""

    def __init__(self, payment_score=5.0, recommendation="interview"):
        demand = dict(HIGH_SCORES)
        demand["payment_evidence"] = payment_score
        self.evaluation = OpportunityEvaluation(
            demand=DimensionScores(scores=demand, reasons={k: "fake" for k in demand}),
            feasibility=DimensionScores(
                scores=HIGH_FEASIBILITY, reasons={k: "fake" for k in HIGH_FEASIBILITY}
            ),
            confidence="high",
            recommendation=recommendation,
        )

    def complete_json(self, task_type, prompt, schema, model=None):
        return self.evaluation, {"provider": "fake", "model": "fake",
                                 "input_tokens": 0, "output_tokens": 0}


def test_weighted_score_caps_at_25():
    scores = {"user_reach": 5, "frequency": 5, "severity": 5, "solution_gap": 5, "payment_evidence": 5}
    assert _weighted(scores, SCORING_CFG["demand_model"]["weights"]) == 25.0


def test_weighted_score_ignores_out_of_range():
    scores = {"user_reach": 99, "frequency": -3, "severity": 0, "solution_gap": 0, "payment_evidence": 0}
    result = _weighted(scores, SCORING_CFG["demand_model"]["weights"])
    assert 0 <= result <= 25


def _seed_opportunity(repo, num_sources=1):
    """造一个有多条证据的机会，来源数可控。"""
    opp_id = repo.create_opportunity({"title": "invoice pain", "problem_statement": "p"})
    for s in range(num_sources):
        src = repo.ensure_source(f"src_{s}")
        for i in range(3):
            doc = RawDocument(
                source=f"src_{s}", external_id=f"d{s}-{i}", url=f"https://x.com/{s}/{i}",
                title="invoice pain", content="I would pay for invoice automation",
            )
            doc_id = repo.insert_document(
                doc, src, content_hash(doc.content + f"{s}-{i}"), "en", True, "ok"
            )
            pp_id = repo.insert_pain_point({
                "document_id": doc_id, "core_problem": "invoice automation pain",
                "solution_gap": "too expensive", "title": "invoice pain",
            })
            repo.assign_pain_point(pp_id, opp_id)
            repo.link_evidence(doc_id, pp_id, "I would pay for invoice automation", confidence=0.9)
    return opp_id


def test_single_source_capped_from_interview(repo):
    """§9.3 硬规则：独立来源数 < 2 时不得进入访谈档，即使 LLM 给出满分。"""
    opp_id = _seed_opportunity(repo, num_sources=1)
    opp_row = repo.conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
    evidence = repo.opportunity_evidence(opp_id)

    result = evaluate_opportunity(repo, opp_row, evidence, llm=FakeLLM(), scoring_cfg=SCORING_CFG)

    assert result["overall_score"] >= SCORING_CFG["thresholds"]["interview_min"]
    assert result["independent_source_count"] == 1
    assert result["recommendation"] == "research_more"  # 被硬规则降级
    assert "独立来源数" in result["scoring_reason"]


def test_multi_source_can_reach_interview(repo):
    """多独立来源 + 高分 → 正常进入访谈档。"""
    opp_id = _seed_opportunity(repo, num_sources=3)
    opp_row = repo.conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
    evidence = repo.opportunity_evidence(opp_id)

    result = evaluate_opportunity(repo, opp_row, evidence, llm=FakeLLM(), scoring_cfg=SCORING_CFG)

    assert result["independent_source_count"] == 3
    assert result["recommendation"] == "interview"


def test_payment_evidence_overrides_drop(repo):
    """付费证据独立展示：有付费证据时 LLM 的 drop 建议被覆盖为 watch。"""
    opp_id = _seed_opportunity(repo, num_sources=1)
    opp_row = repo.conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
    evidence = repo.opportunity_evidence(opp_id)

    low_scores = {k: 0.0 for k in HIGH_SCORES}
    low_scores["payment_evidence"] = 4.0  # 有明确付费证据
    fake = FakeLLM(payment_score=4.0, recommendation="drop")
    fake.evaluation.demand.scores = low_scores

    result = evaluate_opportunity(repo, opp_row, evidence, llm=fake, scoring_cfg=SCORING_CFG)

    assert result["recommendation"] == "watch"
    assert "付费证据" in result["scoring_reason"]


def test_heuristic_evaluation_confidence_is_low(repo):
    opp_id = repo.create_opportunity({"title": "empty opp", "problem_statement": "p"})
    opp_row = repo.conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
    result = evaluate_opportunity(repo, opp_row, [], llm=None, scoring_cfg=SCORING_CFG)
    assert result["confidence_level"] == "low"
    assert result["recommendation"] in ("research_more", "watch")
