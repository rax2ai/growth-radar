"""端到端测试：演示数据 → 分析 → 聚类 → 评分 → 周报（全程离线启发式）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml

from intelligence.classification import classify_topic
from intelligence.clustering import decide_cluster, recall_candidates
from intelligence.extraction import detect_signal, extract_pain_point
from intelligence.opportunity import evaluate_opportunity
from pipeline.deduplicate import content_hash
from pipeline.language import detect_language
from pipeline.quality_filter import quality_check
from reporting.weekly_report import generate_weekly_report
from storage.models import RawDocument

BASE = Path(__file__).resolve().parent.parent
KEYWORDS = yaml.safe_load((BASE / "config" / "keywords.yaml").read_text(encoding="utf-8"))
SCORING_CFG = yaml.safe_load((BASE / "config" / "scoring.yaml").read_text(encoding="utf-8"))


def test_end_to_end_offline(repo, tmp_path):
    # 1. 载入演示数据
    docs = json.loads((BASE / "demo" / "sample_documents.json").read_text(encoding="utf-8"))
    src = repo.ensure_source("demo_seed")
    raw = [RawDocument(**d) for d in docs]
    saved, skipped = repo.bulk_insert_documents(
        raw, src, content_hash, detect_language, quality_check
    )
    assert saved == 6 and skipped == 0

    # 2. 分析（离线启发式）
    signals = 0
    for doc in repo.unprocessed_documents(limit=100):
        text = f"{doc['title']}\n{doc['content']}"
        signal = detect_signal(text, None, KEYWORDS["signal_phrases"])
        if signal.is_demand_signal:
            extraction = extract_pain_point(text, signal, None, KEYWORDS["signal_phrases"])
            pp_id = repo.insert_pain_point({
                "document_id": doc["id"],
                "title": (extraction.core_problem or doc["title"])[:200],
                "core_problem": extraction.core_problem,
                "current_workaround": extraction.current_workaround,
                "solution_gap": extraction.solution_gap,
                "topic": classify_topic(text, KEYWORDS["topics"]),
                "extraction_method": "heuristic",
                "confidence": signal.confidence,
            })
            repo.link_evidence(doc["id"], pp_id, signal.problem_summary[:1000], confidence=signal.confidence)
            signals += 1
        repo.mark_processed(doc["id"])
    assert signals == 5  # demo-005 是中性的 Show 帖，应被过滤

    # 3. 聚类（离线）
    for pp in repo.unclustered_pain_points():
        candidates = recall_candidates(repo, pp)
        decision = decide_cluster(pp, candidates, None)
        if decision.action == "merge" and decision.opportunity_id:
            repo.assign_pain_point(pp["id"], decision.opportunity_id)
        elif decision.action == "new":
            opp_id = repo.create_opportunity({
                "title": decision.opportunity_title or pp["core_problem"][:80],
                "problem_statement": decision.problem_statement or pp["core_problem"],
                "target_users": decision.target_users,
            })
            repo.assign_pain_point(pp["id"], opp_id)
    assert repo.stats()["opportunities"] >= 2

    # 4. 评分
    for opp in repo.list_opportunities():
        evidence = repo.opportunity_evidence(opp["id"])
        result = evaluate_opportunity(repo, opp, evidence, None, SCORING_CFG)
        repo.insert_evaluation(result)
    assert repo.stats()["evaluations"] >= 2

    # 5. 周报
    out = generate_weekly_report(repo, tmp_path / "reports", llm=None)
    content = out.read_text(encoding="utf-8")
    assert "副业机会侦察系统 · 每周机会报告" in content
    assert "离线启发式" in content
    assert "证据" in content

    # 6. 去重回归：重复载入同样数据应全部跳过
    saved2, skipped2 = repo.bulk_insert_documents(
        [RawDocument(**d) for d in docs], src, content_hash, detect_language, quality_check
    )
    assert saved2 == 0 and skipped2 == 6
