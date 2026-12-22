"""LLM 故障韧性测试（V0.2.2 回归）。

背景：单次 LLM 输出解析失败/网络故障曾导致整个 run 在 cluster 阶段崩溃。
修复后：单次故障回退启发式，BudgetExceeded 仍然向上传播终止批次。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from intelligence.clustering import decide_cluster
from intelligence.llm.providers import (
    BudgetExceeded,
    LLMError,
    OpenAICompatibleProvider,
)
from intelligence.opportunity import evaluate_opportunity
from storage.models import ClusterAssignment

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

PAIN_POINT = {
    "id": 1,
    "core_problem": "用户注册时被要求向第三方提交身份证件",
    "persona": "隐私敏感用户",
    "context": "注册环节",
    "current_workaround": "放弃注册",
}


class FailingLLM:
    """模拟 LLM 输出损坏/网络故障。"""

    def complete_json(self, task_type, prompt, schema, model=None):
        raise LLMError("LLM 输出无法解析为 X: {invalid json...")


class BudgetLLM:
    def complete_json(self, task_type, prompt, schema, model=None):
        raise BudgetExceeded("月度预算已用完")


# ---------- _parse 抢救能力 ----------

def test_parse_salvages_json_with_surrounding_junk():
    text = '好的，以下是分析结果：\n{"action": "new", "reason": "r", "confidence": 0.5}\n希望对你有帮助。'
    result = OpenAICompatibleProvider._parse(text, ClusterAssignment)
    assert result.action == "new" and result.confidence == 0.5


def test_parse_raises_on_truly_broken_output():
    with pytest.raises(LLMError):
        OpenAICompatibleProvider._parse("这根本不是 JSON", ClusterAssignment)


# ---------- 聚类回退 ----------

def test_cluster_falls_back_to_heuristic_on_llm_error():
    decision = decide_cluster(PAIN_POINT, [], FailingLLM())
    assert decision.action == "new"
    assert decision.reason  # 启发式给出理由


def test_cluster_budget_exceeded_still_propagates():
    with pytest.raises(BudgetExceeded):
        decide_cluster(PAIN_POINT, [], BudgetLLM())


# ---------- 评估回退 ----------

def _bare_opportunity():
    return {"id": 1, "title": "t", "problem_statement": "p",
            "target_users": "u", "current_workaround": "w",
            "existing_solution_gap": "g"}


def test_evaluate_falls_back_to_heuristic_on_llm_error(repo):
    result = evaluate_opportunity(repo, _bare_opportunity(), [], FailingLLM(), SCORING_CFG)
    assert result["confidence_level"] == "low"        # 启发式恒为 low
    assert '"mode": "heuristic"' in result["scoring_reason"]


def test_evaluate_budget_exceeded_still_propagates(repo):
    with pytest.raises(BudgetExceeded):
        evaluate_opportunity(repo, _bare_opportunity(), [], BudgetLLM(), SCORING_CFG)
