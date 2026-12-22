"""需求信号识别（任务一，§8.1）+ 痛点结构化（任务二，§8.2）。

双模式：
- 配置了 LLM：走 Prompt + JSON Schema 校验
- 未配置 LLM：离线启发式（config/keywords.yaml 的 signal_phrases），
  保证系统在无 API Key 时也能完整跑通（测试与预算为零时的兜底）
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from storage.models import PainPointExtraction, SignalResult

from intelligence.prompting import render_prompt

log = logging.getLogger("goi.intelligence.extraction")

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")

# 启发式信号 → 标准信号类型映射
_SIGNAL_MAP = {
    "seeking_solution": "seeking_solution",
    "dissatisfaction": "dissatisfaction",
    "workaround": "workaround",
    "unmet_need": "pain_point",
    "payment_intent": "willingness_to_pay",
    "efficiency_problem": "efficiency_problem",
    "feature_request": "feature_request",
}


def _pick_evidence_sentences(sentences: list[str], phrases: list[str],
                             max_sentences: int = 3) -> list[str]:
    """选取含信号句式的句子作为证据。付费意愿证据最强（§3.4），
    确保含 payment_intent 的句子不被其他句式挤掉。"""
    phrases_lower = [p.lower() for p in phrases]
    matched = [s for s in sentences if any(p in s.lower() for p in phrases_lower)]
    pay_phrases = ["would pay", "willing to pay", "happy to pay", "worth paying",
                   "i'd pay", "paid for", "budget for"]
    pay_first = [s for s in matched if any(p in s.lower() for p in pay_phrases)]
    rest = [s for s in matched if s not in pay_first]
    return (pay_first + rest)[:max_sentences]


def detect_signal_heuristic(text: str, phrases: dict) -> SignalResult:
    lower = text.lower()
    hits: dict[str, list[str]] = {}
    for category, phrase_list in phrases.items():
        matched = [p for p in phrase_list if p in lower]
        if matched:
            hits[category] = matched

    if not hits:
        return SignalResult(
            is_demand_signal=False,
            confidence=0.0,
            rejection_reason="未命中任何需求信号句式（启发式）",
        )

    signal_types = sorted({_SIGNAL_MAP[c] for c in hits})
    evidence = [p for matched in hits.values() for p in matched]
    payment = "explicit" if "payment_intent" in hits else "none"
    # 置信度：命中类别数越多越高，封顶 0.6（启发式天然弱于 LLM）
    confidence = min(0.2 + 0.1 * len(hits), 0.6)

    sentences = _SENTENCE_SPLIT.split(text.strip())
    problem_sentences = _pick_evidence_sentences(sentences, evidence)

    return SignalResult(
        is_demand_signal=True,
        signal_types=signal_types,
        problem_summary=" ".join(problem_sentences)[:500],
        explicit_evidence=evidence,
        inferred_information=["启发式识别，未经 LLM 复核"],
        solution_seeking="seeking_solution" in hits,
        payment_evidence=payment,
        confidence=confidence,
    )


def extract_pain_point_heuristic(text: str, signal: SignalResult) -> PainPointExtraction:
    sentences = _SENTENCE_SPLIT.split(text.strip())
    relevant = _pick_evidence_sentences(sentences, list(signal.explicit_evidence),
                                        max_sentences=3)
    core = " ".join(relevant[:3])[:500] if relevant else text[:300]
    return PainPointExtraction(
        persona="unknown",
        context="",
        job_to_be_done="",
        core_problem=core,
        current_workaround="",
        solution_gap="",
        frequency="unknown",
        impact="unknown",
        explicit_facts=relevant[:5],
        inferences=["启发式提取，字段多为 unknown，建议配置 LLM 后重新分析"],
        unknowns=["persona", "frequency", "impact"],
    )


def detect_signal(text: str, llm, phrases: dict) -> SignalResult:
    if llm is None:
        return detect_signal_heuristic(text, phrases)
    prompt = render_prompt("detect_signal", content=text[:6000])
    result, _meta = llm.complete_json("classify", prompt, SignalResult)
    return result


def extract_pain_point(text: str, signal: SignalResult, llm, phrases: dict) -> PainPointExtraction:
    if llm is None:
        return extract_pain_point_heuristic(text, signal)
    prompt = render_prompt("extract_pain_point", content=text[:6000])
    result, _meta = llm.complete_json("extract", prompt, PainPointExtraction)
    return result
