"""每周 Markdown 机会报告生成（任务六，§8.6）。

- 离线模式：模板 + 数据库直出（确定性强，证据链接完整）
- LLM 模式：先组装结构化数据，交给 weekly_report.md 生成叙述部分，
  再拼接证据附录（保证每个判断可回溯，§2.3 第 7 条）
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("goi.reporting")

_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "weekly_report.md"

_REC_LABEL = {
    "interview": "🎯 优先访谈",
    "research_more": "🔍 继续收集证据",
    "watch": "👀 观察",
    "drop": "⛔ 不建议投入",
}


def _render_opportunity_card(repo, opp, evaluation) -> str:
    lines = [f"### [{opp['id']}] {opp['title']}", ""]
    if evaluation:
        score_line = (
            f"**综合 {evaluation['overall_score']}/25** · "
            f"需求 {evaluation['demand_score']}/25 · 适配 {evaluation['feasibility_score']}/25 · "
            f"付费证据 {evaluation['commercial_score']}/25 · "
            f"置信度 {evaluation['confidence_level']} · "
            f"独立来源 {evaluation['independent_source_count']}"
        )
        lines += [score_line, ""]
    if opp["problem_statement"]:
        lines += [f"**问题**：{opp['problem_statement']}", ""]
    if opp["target_users"]:
        lines += [f"**目标用户**：{opp['target_users']}", ""]
    if opp["current_workaround"]:
        lines += [f"**当前替代方案**：{opp['current_workaround']}", ""]
    if opp["existing_solution_gap"]:
        lines += [f"**现有方案缺口**：{opp['existing_solution_gap']}", ""]

    competitors = repo.competitors_of(opp["id"])
    if competitors:
        lines.append("**竞品 / 替代方案**：")
        for comp in competitors:
            limitations = "、".join(json.loads(comp["limitations"] or "[]")[:3])
            suffix = f"（不足：{limitations}）" if limitations else ""
            lines.append(f"- {comp['name']}（{comp['type']}，定价：{comp['pricing']}）{suffix}")
        lines.append("")

    evidence_rows = repo.opportunity_evidence(opp["id"])
    if evidence_rows:
        lines.append("**证据**：")
        for row in evidence_rows[:6]:
            url = row["url"] or "（无链接）"
            snippet = (row["evidence_text"] or row["core_problem"] or "")[:160].replace("\n", " ")
            lines.append(f"- [{row['source_name']}] {snippet}… — {url}")
        lines.append("")

    if evaluation and evaluation["scoring_reason"]:
        try:
            reason = json.loads(evaluation["scoring_reason"])
            notes = reason.get("cap_notes") or []
            risks = reason.get("risks") or []
            if notes:
                lines.append("**评分修正**：" + "；".join(notes))
                lines.append("")
            if risks:
                lines.append("**风险**：" + "；".join(risks[:3]))
                lines.append("")
        except (json.JSONDecodeError, TypeError):
            pass
    return "\n".join(lines)


def build_structured_payload(repo) -> dict:
    """汇总供 LLM 叙述或人工审阅的结构化数据。"""
    opportunities = repo.list_opportunities()
    evaluations = repo.latest_evaluations()
    payload = []
    for opp in opportunities:
        ev = evaluations.get(opp["id"])
        evidence = repo.opportunity_evidence(opp["id"])
        payload.append({
            "id": opp["id"],
            "title": opp["title"],
            "problem_statement": opp["problem_statement"],
            "target_users": opp["target_users"],
            "status": opp["status"],
            "first_seen_at": opp["first_seen_at"],
            "last_seen_at": opp["last_seen_at"],
            "overall_score": ev["overall_score"] if ev else None,
            "recommendation": ev["recommendation"] if ev else None,
            "independent_source_count": ev["independent_source_count"] if ev else 0,
            "evidence": [
                {"source": r["source_name"], "url": r["url"],
                 "snippet": (r["evidence_text"] or "")[:300]}
                for r in evidence[:10]
            ],
        })
    return {"opportunities": payload, "stats": repo.stats()}


_VERDICT_LABEL = {
    "build_adjacent": "🛠 值得做周边",
    "watch": "👀 观察",
    "skip": "⏭ 看看就好",
}


def _render_radar_section(repo) -> list[str]:
    """GitHub 高增长雷达板块（V0.3）：本周副业启发榜单。"""
    try:
        insights = repo.radar_insights(limit=20)
    except Exception:  # 老库未升级表结构时不影响周报主流程
        return []
    if not insights:
        return []
    parts = [f"## 🚀 GitHub 高增长项目雷达（{len(insights)}）\n",
             "> 以下为按 star 周增速发现的高增长项目及副业启发分析。"
             "与上方需求机会不同：这里从“已被验证的成功案例”出发找延伸空间。\n"]
    for ins in insights:
        growth = f"+{ins['weekly_growth']:.0f}/周" if ins["weekly_growth"] is not None else "首周入榜"
        verdict = _VERDICT_LABEL.get(ins["verdict"], ins["verdict"] or "")
        method = "" if ins["analysis_method"] == "llm" else "（离线模板，待 LLM 复核）"
        parts.append(f"### [{ins['full_name']}]({ins['url'] or '#'}) · ★{ins['stars']}（{growth}）{verdict}{method}\n")
        for label, field in (("解决的问题", "problem_solved"), ("为什么现在火", "why_now"),
                             ("形态可迁移点", "transferable_form"), ("盲区/切入口", "blind_spots"),
                             ("单人可行性", "feasibility_for_solo")):
            if ins[field]:
                parts.append(f"- **{label}**：{ins[field]}")
        if ins["inspiration"]:
            parts.append(f"\n💡 **副业启发**：{ins['inspiration']}\n")
    return parts


def generate_weekly_report(repo, output_dir: str | Path, llm=None,
                           window_days: int = 7) -> Path:
    opportunities = repo.list_opportunities()
    evaluations = repo.latest_evaluations()
    payload = build_structured_payload(repo)

    # 按评分档位分组
    grouped: dict[str, list] = {"interview": [], "research_more": [], "watch": [], "drop": [], "unevaluated": []}
    for opp in opportunities:
        ev = evaluations.get(opp["id"])
        key = ev["recommendation"] if ev else "unevaluated"
        grouped.setdefault(key, []).append((opp, ev))

    body_parts: list[str] = []

    # V0.1 采用确定性模板直出：证据链接完整、可审计。
    # LLM 叙述层（prompts/weekly_report.md）留待 V0.2 接入，
    # 避免模型重写导致结论与证据脱节（§2.3 第 7 条）。
    for key in ("interview", "research_more", "watch", "drop"):
        items = grouped.get(key, [])
        if not items:
            continue
        body_parts.append(f"## {_REC_LABEL[key]}（{len(items)}）\n")
        items.sort(key=lambda x: (x[1]["overall_score"] if x[1] else 0), reverse=True)
        for opp, ev in items:
            body_parts.append(_render_opportunity_card(repo, opp, ev))

    if grouped.get("unevaluated"):
        body_parts.append(f"## 待评估（{len(grouped['unevaluated'])}）\n")
        for opp, _ev in grouped["unevaluated"]:
            body_parts.append(f"- [{opp['id']}] {opp['title']}")

    # V0.3：GitHub 高增长雷达板块（与需求机会互补：从成功案例出发找副业灵感）
    body_parts.extend(_render_radar_section(repo))

    stats = payload["stats"]
    body_parts.append("\n## 系统运行概况\n")
    body_parts.append(
        f"- 文档：{stats['documents']}（保留 {stats['documents_kept']}，已分析 {stats['documents_processed']}）\n"
        f"- 痛点：{stats['pain_points']} · 机会：{stats['opportunities']} · 评估：{stats['evaluations']}\n"
        f"- 本月 LLM 成本：${stats['month_spend_usd']}"
    )

    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    now = datetime.now(timezone.utc)
    report = (
        template
        .replace("{{period}}", now.strftime("%Y-W%W"))
        .replace("{{generated_at}}", now.strftime("%Y-%m-%d %H:%M UTC"))
        .replace("{{mode}}", "LLM 辅助" if llm else "离线启发式")
        .replace("{{window_days}}", str(window_days))
        .replace("{{opportunity_count}}", str(len(opportunities)))
        .replace("{{new_evidence_count}}", str(stats["documents_processed"]))
        .replace("{{body}}", "\n\n".join(body_parts) if body_parts else "本周无新增机会。")
    )

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"goi_weekly_{now.strftime('%Y%m%d')}.md"
    out_path.write_text(report, encoding="utf-8")
    log.info("周报已生成：%s", out_path)
    return out_path
