"""GOI 主入口（方案文档 §10 工作流）。

用法（Windows 示例，详见 README.md）：
    py main.py init-db                  # 初始化数据库
    py main.py collect [--source NAME]  # 采集（默认全部启用的来源）
    py main.py analyze [--limit N]      # AI 需求识别 + 痛点结构化
    py main.py cluster                  # 相似需求召回与聚类
    py main.py evaluate                 # 机会评分
    py main.py analyze-competitors      # 竞品分析（需 LLM）
    py main.py report                   # 生成每周 Markdown 报告
    py main.py run                      # 以上全流程一次跑完
    py main.py add-url URL [--text ..]  # 人工录入（Reddit Pro 巡检等）
    py main.py import-eml               # 离线导入 F5Bot .eml
    py main.py radar-collect            # GitHub 高增长雷达：分桶轮询 + star 快照（每周）
    py main.py radar-analyze            # 对高增长项目做副业启发分析
    py main.py feedback --target opportunity --id 3 --decision valuable --reason "..."
    py main.py seed-demo                # 载入演示数据（离线验证全流程）
    py main.py status                   # 查看系统运行概况
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# 兼容直接运行：把项目根目录加入 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml

from collectors.base import BaseCollector
from collectors.f5bot import F5BotCollector
from collectors.github import GitHubCollector
from collectors.hackernews import HackerNewsCollector
from collectors.manual_entry import build_manual_document
from collectors.rss import RSSCollector
from intelligence.classification import classify_topic
from intelligence.clustering import decide_cluster, recall_candidates
from intelligence.competitor import analyze_competitors
from intelligence.extraction import detect_signal, extract_pain_point
from intelligence.llm.providers import BudgetExceeded, get_provider
from intelligence.opportunity import evaluate_opportunity
from pipeline.deduplicate import content_hash
from pipeline.language import detect_language
from pipeline.quality_filter import quality_check
from radar.analyzer import analyze_candidates, select_candidates
from radar.collector import GitHubRadarCollector
from reporting.weekly_report import generate_weekly_report
from storage.database import init_db
from storage.models import RawDocument
from storage.repository import Repository

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("goi.main")

BASE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = BASE_DIR / "config"


def load_env():
    """轻量 .env 加载（不引入 python-dotenv 依赖）。空值视为未配置。"""
    env_path = BASE_DIR / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if value:  # 空值不注入，避免 GOI_DB_PATH= 这类空串覆盖默认值
            os.environ.setdefault(key, value)


def load_yaml(name: str) -> dict:
    return yaml.safe_load((CONFIG_DIR / name).read_text(encoding="utf-8")) or {}


def get_repo() -> Repository:
    db_path = os.environ.get("GOI_DB_PATH", "").strip() or str(BASE_DIR / "data" / "goi.db")
    return Repository(init_db(db_path))


def build_collectors(repo: Repository, sources_cfg: dict) -> list[BaseCollector]:
    collectors: list[BaseCollector] = []
    if sources_cfg.get("hackernews", {}).get("enabled"):
        collectors.append(HackerNewsCollector(repo, sources_cfg["hackernews"]))
    if sources_cfg.get("github", {}).get("enabled"):
        collectors.append(GitHubCollector(repo, sources_cfg["github"]))
    for feed in sources_cfg.get("rss_feeds", []):
        if feed.get("enabled"):
            collectors.append(RSSCollector(repo, feed, feed))
    f5bot_cfg = sources_cfg.get("f5bot", {})
    if f5bot_cfg.get("enabled"):
        collectors.append(F5BotCollector(repo, f5bot_cfg))
    return collectors


# ---------------- 子命令 ----------------

def cmd_init_db(args):
    get_repo()
    log.info("数据库初始化完成")


def cmd_collect(args):
    repo = get_repo()
    sources_cfg = load_yaml("sources.yaml")
    collectors = build_collectors(repo, sources_cfg)
    if args.source:
        collectors = [c for c in collectors if c.name == args.source]
        if not collectors:
            log.error("未找到启用的来源：%s", args.source)
            return
    results = [c.run() for c in collectors]
    log.info("采集完成：%s", json.dumps(results, ensure_ascii=False))


def _get_llm(repo):
    budget_cfg = load_yaml("budget.yaml")
    return get_provider(repo=repo, budget_cfg=budget_cfg)


def cmd_analyze(args):
    repo = get_repo()
    keywords_cfg = load_yaml("keywords.yaml")
    phrases = keywords_cfg.get("signal_phrases", {})
    topics = keywords_cfg.get("topics", {})
    llm = _get_llm(repo)

    docs = repo.unprocessed_documents(limit=args.limit)
    log.info("待分析文档：%d", len(docs))
    signals = 0
    for doc in docs:
        text = f"{doc['title']}\n{doc['content']}"
        try:
            signal = detect_signal(text, llm, phrases)
            if signal.is_demand_signal:
                extraction = extract_pain_point(text, signal, llm, phrases)
                topic = classify_topic(text, topics)
                pp_id = repo.insert_pain_point({
                    "document_id": doc["id"],
                    "title": (extraction.core_problem or doc["title"])[:200],
                    "description": signal.problem_summary,
                    "persona": extraction.persona,
                    "context": extraction.context,
                    "job_to_be_done": extraction.job_to_be_done,
                    "core_problem": extraction.core_problem,
                    "current_workaround": extraction.current_workaround,
                    "solution_gap": extraction.solution_gap,
                    "frequency": extraction.frequency,
                    "impact": extraction.impact,
                    "topic": topic,
                    "extraction_method": "llm" if llm else "heuristic",
                    "confidence": signal.confidence,
                })
                repo.link_evidence(
                    doc["id"], pp_id,
                    evidence_text=(signal.problem_summary or text)[:1000],
                    evidence_type="explicit",
                    confidence=signal.confidence,
                )
                signals += 1
            repo.mark_processed(doc["id"])
        except BudgetExceeded as exc:
            log.warning("预算耗尽，停止分析：%s", exc)
            break
        except Exception as exc:
            log.error("分析文档 #%s 失败：%s", doc["id"], exc)
            repo.mark_processed(doc["id"])  # 坏数据不阻塞队列，人工可复查
    log.info("分析完成：%d/%d 条含需求信号", signals, len(docs))


def cmd_cluster(args):
    repo = get_repo()
    llm = _get_llm(repo)
    pain_points = repo.unclustered_pain_points()
    log.info("待聚类痛点：%d", len(pain_points))
    for pp in pain_points:
        candidates = recall_candidates(repo, pp)
        try:
            decision = decide_cluster(pp, candidates, llm)
        except BudgetExceeded as exc:
            log.warning("预算耗尽，停止聚类：%s", exc)
            break
        if decision.action == "merge" and decision.opportunity_id:
            repo.assign_pain_point(pp["id"], decision.opportunity_id)
            repo.touch_opportunity(decision.opportunity_id)
            log.info("痛点 #%d 并入机会 #%d（%s）", pp["id"], decision.opportunity_id, decision.reason)
        elif decision.action == "new":
            opp_id = repo.create_opportunity({
                "title": decision.opportunity_title or (pp["core_problem"] or "")[:80],
                "problem_statement": decision.problem_statement or pp["core_problem"],
                "target_users": decision.target_users or pp["persona"],
                "current_workaround": pp["current_workaround"],
                "existing_solution_gap": pp["solution_gap"],
                "frequency": pp["frequency"],
                "severity": pp["impact"],
            })
            repo.assign_pain_point(pp["id"], opp_id)
            log.info("痛点 #%d 新建机会 #%d", pp["id"], opp_id)
        else:
            log.info("痛点 #%d 暂不聚类（skip）", pp["id"])


def cmd_evaluate(args):
    repo = get_repo()
    scoring_cfg = load_yaml("scoring.yaml")
    llm = _get_llm(repo)
    opportunities = repo.list_opportunities()
    log.info("待评估机会：%d", len(opportunities))
    for opp in opportunities:
        evidence = repo.opportunity_evidence(opp["id"])
        try:
            result = evaluate_opportunity(repo, opp, evidence, llm, scoring_cfg)
        except BudgetExceeded as exc:
            log.warning("预算耗尽，停止评估：%s", exc)
            break
        repo.insert_evaluation(result)
        log.info(
            "机会 #%d「%s」：综合 %.1f → %s",
            opp["id"], opp["title"][:30], result["overall_score"], result["recommendation"],
        )


def cmd_analyze_competitors(args):
    repo = get_repo()
    llm = _get_llm(repo)
    if llm is None:
        log.warning("竞品分析需要 LLM（配置 LLM_API_KEY 后重试）")
        return
    evaluations = repo.latest_evaluations()
    targets = [
        (opp_id, ev) for opp_id, ev in evaluations.items()
        if ev["recommendation"] in ("interview", "research_more")
    ]
    for opp_id, _ev in targets:
        opp = repo.conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
        evidence = repo.opportunity_evidence(opp_id)
        try:
            result = analyze_competitors(repo, opp, evidence, llm)
        except BudgetExceeded as exc:
            log.warning("预算耗尽，停止竞品分析：%s", exc)
            break
        if result is not None:
            log.info("竞品分析完成：机会 #%d", opp_id)


def cmd_report(args):
    repo = get_repo()
    llm = _get_llm(repo)
    out = generate_weekly_report(repo, BASE_DIR / "reports", llm=llm, window_days=args.days)
    print(f"报告已生成：{out}")


def cmd_radar_collect(args):
    """GitHub 高增长雷达：分桶轮询 + star 快照（建议每周一次）。"""
    repo = get_repo()
    cfg = load_yaml("sources.yaml").get("github_radar", {})
    if not cfg.get("enabled"):
        log.error("github_radar 未启用（config/sources.yaml）")
        return
    result = GitHubRadarCollector(repo, cfg).run()
    log.info("雷达采集完成：%s", result)


def cmd_radar_analyze(args):
    """对本周高增长项目做副业启发分析（LLM / 离线模板兜底）。"""
    repo = get_repo()
    cfg = load_yaml("sources.yaml").get("github_radar", {})
    llm = _get_llm(repo)
    top_n = args.top_n or int(cfg.get("analyze_top_n", 10))
    candidates = select_candidates(
        repo,
        min_weekly_growth=float(cfg.get("min_weekly_growth", 30)),
        top_n=top_n,
    )
    if not candidates:
        from radar.analyzer import select_initial_candidates
        candidates = select_initial_candidates(repo, top_n=top_n)
        if candidates:
            log.info("本周无周增速候选，改按近期高关注项目分析：%d 个", len(candidates))
    log.info("本周待分析高增长项目：%d", len(candidates))
    done = analyze_candidates(repo, candidates, llm, cfg)
    log.info("雷达分析完成：%d/%d", done, len(candidates))


def cmd_radar_exclude(args):
    """把仓库加入雷达剔除名单，支持一次多个（如 linux kernel 这类无副业参考价值的项目）。"""
    repo = get_repo()
    n = repo.add_radar_exclusions(args.repos, args.reason or "")
    log.info("已剔除 %d 个仓库（后续采集/榜单/分析均跳过）：%s", n, "、".join(args.repos))


def cmd_radar_include(args):
    """把仓库移出剔除名单，恢复监控。"""
    repo = get_repo()
    repo.remove_radar_exclusion(args.repo)
    log.info("已恢复监控：%s（下次 radar-collect 起重新入库）", args.repo)


def cmd_daily_collect(args):
    """每日机会雷达：多源采集（Product Hunt / HN / GitHub / RSS / Google News）。"""
    from daily.collectors import collect_all

    repo = get_repo()
    cfg = load_yaml("daily.yaml")
    stats = collect_all(repo.conn, cfg)
    log.info("每日雷达采集完成：%s", json.dumps(stats, ensure_ascii=False))
    print(json.dumps(stats, ensure_ascii=False))


def cmd_daily_analyze(args):
    """每日机会雷达：把线索提炼成结构化机会并写成一期。"""
    from daily.analyzer import generate_daily_issue

    repo = get_repo()
    cfg = load_yaml("daily.yaml")
    budget_cfg = load_yaml("budget.yaml")
    result = generate_daily_issue(repo, cfg, budget_cfg, issue_date=args.date)
    log.info("每日雷达分析完成：%s", json.dumps(result, ensure_ascii=False))
    print(json.dumps(result, ensure_ascii=False))


def cmd_daily_run(args):
    """每日雷达全流程：daily-collect → daily-analyze。"""
    cmd_daily_collect(args)
    cmd_daily_analyze(args)


def cmd_policy_collect(args):
    """政策信号采集（EcoPolicy-AI 整合 · 阶段 1）：写入 policy_items 与 daily_signals。"""
    from policy_engine.collector import collect_policies

    repo = get_repo()
    cfg = load_yaml("policy.yaml")
    stats = collect_policies(repo.conn, cfg)
    log.info("政策信号采集完成：%s", json.dumps(stats, ensure_ascii=False))
    print(json.dumps(stats, ensure_ascii=False))


def cmd_email_preview(args):
    """生成每日邮件预览页与纯文本文案（供 MailerLite 手动发送）。"""
    from emailer.digest import build_email_preview

    repo = get_repo()
    site_cfg = load_yaml("site.yaml").get("site", {})
    out_dir = Path(args.output) if args.output else BASE_DIR / "dist"
    result = build_email_preview(repo.conn, site_cfg, issue_date=args.date, out_dir=out_dir)
    log.info("邮件预览生成完成：%s", json.dumps(result, ensure_ascii=False))
    print(json.dumps(result, ensure_ascii=False))


def cmd_sitegen(args):
    """生成公开静态站（雷达内容站），可选直接 git push 触发托管平台部署。"""
    from sitegen.generator import SiteGenerator, git_push

    repo = get_repo()
    site_cfg = load_yaml("site.yaml")
    out_dir = Path(args.output) if args.output else BASE_DIR / "sitegen" / "dist"
    result = SiteGenerator(repo, site_cfg).build(out_dir)
    print(f"站点已生成：{result['pages']} 页 → {out_dir}")
    if args.push:
        prefix = site_cfg.get("deploy", {}).get("commit_message_prefix", "site update")
        msg = f"{prefix} {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
        if not git_push(out_dir, msg):
            log.error("推送失败，请检查 %s 的 git 配置与凭据", out_dir)


def cmd_add_url(args):
    repo = get_repo()
    doc = build_manual_document(args.url, pasted_text=args.text)
    if doc is None:
        log.error("无法获取内容：页面抓取失败且未提供 --text")
        return
    source_id = repo.ensure_source("manual_entry", type_="manual", authorization_status="manual_only")
    keep, reason = quality_check(f"{doc.title}\n{doc.content}")
    doc_id = repo.insert_document(
        doc, source_id, content_hash(f"{doc.title}\n{doc.content}"),
        detect_language(doc.content), keep, reason,
    )
    if doc_id is None:
        log.info("该内容已存在（去重跳过）")
    else:
        log.info("已录入文档 #%d（quality=%s）", doc_id, reason)


def cmd_import_eml(args):
    repo = get_repo()
    sources_cfg = load_yaml("sources.yaml")
    f5bot_cfg = dict(sources_cfg.get("f5bot", {}))
    f5bot_cfg["mode"] = "eml_dir"
    f5bot_cfg.setdefault("eml_dir", str(BASE_DIR / "demo" / "eml"))
    result = F5BotCollector(repo, f5bot_cfg).run()
    log.info("导入完成：%s", result)


def cmd_feedback(args):
    repo = get_repo()
    repo.insert_feedback(args.target, args.id, args.decision, args.reason or "")
    if args.target == "opportunity" and args.decision in ("worthless", "duplicate"):
        repo.conn.execute("UPDATE opportunities SET status = ? WHERE id = ?",
                          ("rejected" if args.decision == "worthless" else "duplicate", args.id))
        repo.conn.commit()
    log.info("反馈已记录")


def cmd_seed_demo(args):
    repo = get_repo()
    demo_file = BASE_DIR / "demo" / "sample_documents.json"
    docs = json.loads(demo_file.read_text(encoding="utf-8"))
    source_id = repo.ensure_source("demo_seed", type_="demo", authorization_status="official_free_tool")
    raw_docs = [RawDocument(**d) for d in docs]
    saved, skipped = repo.bulk_insert_documents(
        raw_docs, source_id, content_hash, detect_language, quality_check
    )
    log.info("演示数据载入：入库 %d，跳过 %d", saved, skipped)


def cmd_status(args):
    repo = get_repo()
    stats = repo.stats()
    llm_on = bool(os.environ.get("LLM_API_KEY", "").strip())
    stats["llm_mode"] = "llm" if llm_on else "offline_heuristic"
    print(json.dumps(stats, ensure_ascii=False, indent=2))


def cmd_web(args):
    """启动 Web 服务（V0.2）。ECS 部署详见 README「部署到 ECS」。"""
    import uvicorn

    log.info("机会信号 Web 启动于 http://%s:%d（首次访问会进入管理员初始化页）", args.host, args.port)
    uvicorn.run("web.app:app", host=args.host, port=args.port,
                workers=1, log_level="info")


def cmd_run(args):
    """全流程：collect → analyze → cluster → evaluate → report。"""
    cmd_collect(args)
    cmd_analyze(args)
    cmd_cluster(args)
    cmd_evaluate(args)
    cmd_report(args)


def main():
    load_env()
    parser = argparse.ArgumentParser(prog="goi", description="机会信号")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, fn, **kwargs):
        p = sub.add_parser(name, **kwargs)
        p.set_defaults(func=fn)
        return p

    add("init-db", cmd_init_db)
    p = add("collect", cmd_collect)
    p.add_argument("--source", help="只采集指定来源（hackernews/github/<feed名>/f5bot）")

    p = add("analyze", cmd_analyze)
    p.add_argument("--limit", type=int, default=100)

    add("cluster", cmd_cluster)
    add("evaluate", cmd_evaluate)
    add("analyze-competitors", cmd_analyze_competitors)

    p = add("report", cmd_report)
    p.add_argument("--days", type=int, default=7)

    p = add("add-url", cmd_add_url)
    p.add_argument("url")
    p.add_argument("--text", help="抓取失败时手动粘贴的正文")

    add("import-eml", cmd_import_eml)

    add("daily-collect", cmd_daily_collect, help="每日机会雷达：多源采集线索")
    p = add("daily-analyze", cmd_daily_analyze, help="每日机会雷达：LLM 生成一期机会")
    p.add_argument("--date", default=None, help="期号日期 YYYY-MM-DD（默认北京时间今天）")
    p = add("daily-run", cmd_daily_run, help="每日雷达全流程：collect → analyze")
    p.add_argument("--date", default=None, help="期号日期 YYYY-MM-DD（默认北京时间今天）")

    add("policy-collect", cmd_policy_collect, help="EcoPolicy 政策信号采集：写入政策库与每日线索")

    p = add("email-preview", cmd_email_preview, help="生成每日邮件预览与纯文本（MailerLite 手动发送用）")
    p.add_argument("--date", default=None, help="期号日期 YYYY-MM-DD（默认最新一期）")
    p.add_argument("--output", default=None, help="输出目录（默认 dist）")

    add("radar-collect", cmd_radar_collect, help="GitHub 高增长雷达：采集快照（每周）")
    p = add("radar-analyze", cmd_radar_analyze, help="高增长项目副业启发分析")
    p.add_argument("--top-n", type=int, default=None, help="本周最多分析多少个项目")
    p = add("radar-exclude", cmd_radar_exclude, help="剔除仓库，支持多个（不再收录/分析）")
    p.add_argument("repos", nargs="+", help="如 torvalds/linux spring-projects/spring-framework")
    p.add_argument("--reason", default="", help="剔除原因（可选）")
    p = add("radar-include", cmd_radar_include, help="恢复被剔除的仓库")
    p.add_argument("repo")

    p = add("sitegen", cmd_sitegen, help="生成公开静态站（雷达内容站）")
    p.add_argument("--output", default=None, help="输出目录（默认 site/dist）")
    p.add_argument("--push", action="store_true", help="生成后 git add/commit/push 触发部署")

    p = add("feedback", cmd_feedback)
    p.add_argument("--target", choices=["opportunity", "pain_point", "document"], required=True)
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--decision", choices=["valuable", "worthless", "duplicate", "watch"], required=True)
    p.add_argument("--reason", default="")

    add("seed-demo", cmd_seed_demo)
    add("status", cmd_status)

    p = add("web", cmd_web)
    p.add_argument("--host", default="127.0.0.1",
                   help="监听地址；ECS 上配合反向代理时保持 127.0.0.1，直连测试用 0.0.0.0")
    p.add_argument("--port", type=int, default=8000)

    p = add("run", cmd_run)
    p.add_argument("--source", default=None)
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--days", type=int, default=7)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
