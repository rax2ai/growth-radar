"""Pydantic 数据模型与 LLM 输出 Schema（方案文档 §8 的 JSON 契约）。"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class RawDocument(BaseModel):
    """采集器产出的统一原始文档结构。"""
    source: str
    external_id: Optional[str] = None
    url: Optional[str] = None
    title: str = ""
    content: str = ""
    author: Optional[str] = None
    published_at: Optional[str] = None
    ingestion_method: str = "api"  # api / rss / email_alert / manual / archive_import
    raw_json: Optional[str] = None


# ---------- LLM 输出 Schema（§8.1 ~ §8.5） ----------

class SignalResult(BaseModel):
    is_demand_signal: bool = False
    signal_types: list[str] = Field(default_factory=list)
    problem_summary: str = ""
    explicit_evidence: list[str] = Field(default_factory=list)
    inferred_information: list[str] = Field(default_factory=list)
    user_context: str = ""
    solution_seeking: bool = False
    payment_evidence: str = "none"  # none / weak / explicit
    confidence: float = 0.0
    rejection_reason: Optional[str] = None


class PainPointExtraction(BaseModel):
    persona: str = "unknown"
    context: str = ""
    job_to_be_done: str = ""
    core_problem: str = ""
    current_workaround: str = ""
    solution_gap: str = ""
    frequency: str = "unknown"
    impact: str = "unknown"
    explicit_facts: list[str] = Field(default_factory=list)
    inferences: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)


class ClusterAssignment(BaseModel):
    """LLM 判断一条痛点应并入哪个既有 opportunity，或新建。"""
    action: str = "new"  # new / merge / skip
    opportunity_id: Optional[int] = None
    reason: str = ""
    confidence: float = 0.0
    opportunity_title: Optional[str] = None
    problem_statement: Optional[str] = None
    target_users: Optional[str] = None


class CompetitorInfo(BaseModel):
    name: str
    type: str = "unknown"
    capabilities: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    pricing: str = "unknown"
    pricing_source: Optional[str] = None
    evidence: list[str] = Field(default_factory=list)


class CompetitorAnalysis(BaseModel):
    solutions: list[CompetitorInfo] = Field(default_factory=list)
    market_gaps: list[str] = Field(default_factory=list)
    unverified_assumptions: list[str] = Field(default_factory=list)


class DimensionScores(BaseModel):
    """五个维度各 0~5 分，键名对应 config/scoring.yaml 的 weights。"""
    scores: dict[str, float] = Field(default_factory=dict)
    reasons: dict[str, str] = Field(default_factory=dict)


class OpportunityEvaluation(BaseModel):
    demand: DimensionScores = Field(default_factory=DimensionScores)
    feasibility: DimensionScores = Field(default_factory=DimensionScores)
    confidence: str = "low"  # low / medium / high
    target_customer: list[str] = Field(default_factory=list)
    product_hypothesis: str = ""
    business_model: str = ""
    pricing_hypothesis: str = ""
    risks: list[str] = Field(default_factory=list)
    validation_plan: list[str] = Field(default_factory=list)
    recommendation: str = "research_more"  # interview / research_more / watch / drop
