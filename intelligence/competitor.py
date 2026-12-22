"""竞品与替代方案分析（任务四，§8.4）。

仅 LLM 模式：竞品识别依赖世界知识与搜索能力，启发式无法可靠完成。
离线模式下记录待办，配置 LLM 后补跑（python main.py analyze-competitors）。
"""
from __future__ import annotations

import json
import logging

from storage.models import CompetitorAnalysis

from intelligence.llm.providers import BudgetExceeded, LLMError
from intelligence.prompting import render_prompt

log = logging.getLogger("goi.intelligence.competitor")


def analyze_competitors(repo, opportunity, evidence_rows: list, llm) -> CompetitorAnalysis | None:
    if llm is None:
        log.info("离线模式跳过竞品分析：opportunity #%s（配置 LLM 后补跑）", opportunity["id"])
        return None

    opp_text = (
        f"title: {opportunity['title']}\n"
        f"problem_statement: {opportunity['problem_statement']}\n"
        f"target_users: {opportunity['target_users']}\n"
        f"current_workaround: {opportunity['current_workaround']}"
    )
    evidence_text = "\n---\n".join(
        (row["evidence_text"] or row["core_problem"] or "")[:500] for row in evidence_rows[:8]
    )
    prompt = render_prompt("competitor_analysis", opportunity=opp_text, evidence=evidence_text)
    try:
        result, _meta = llm.complete_json("competitor", prompt, CompetitorAnalysis)
    except BudgetExceeded:
        raise  # 预算耗尽向上传播，由 cmd_analyze_competitors 终止本批
    except LLMError as exc:
        # 单次 LLM 故障跳过该机会的竞品分析，不中断整个批次
        log.warning("竞品分析 LLM 调用失败，跳过机会 #%s：%s", opportunity["id"], exc)
        return None

    # 先清后写，保证重复分析不累积脏数据
    repo.conn.execute("DELETE FROM competitors WHERE opportunity_id = ?", (opportunity["id"],))
    for solution in result.solutions:
        repo.insert_competitor(opportunity["id"], solution.model_dump())
    repo.conn.commit()
    return result
