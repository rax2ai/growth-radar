"""Repository：所有数据库读写的唯一入口。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Iterable, Optional

from .models import RawDocument


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


_TS_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")


def _days_between(ts_a: str, ts_b: str) -> float:
    """两个时间戳字符串之间的间隔天数（容忍 '2026-01-01T00:00:00Z' 风格）。"""
    def _parse(ts: str) -> datetime:
        ts = (ts or "").rstrip("Z").strip()
        for fmt in _TS_FORMATS:
            try:
                return datetime.strptime(ts[:19], fmt)
            except ValueError:
                continue
        return datetime.min
    delta = _parse(ts_b) - _parse(ts_a)
    return max(delta.total_seconds() / 86400.0, 0.0)


class Repository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ---------- sources ----------

    def ensure_source(self, name: str, type_: str = "", authorization_status: str = "unknown",
                      fallback_plan: str = "", weight: str = "medium") -> int:
        row = self.conn.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()
        if row:
            return row["id"]
        cur = self.conn.execute(
            "INSERT INTO sources (name, type, authorization_status, fallback_plan, weight) VALUES (?,?,?,?,?)",
            (name, type_, authorization_status, fallback_plan, weight),
        )
        self.conn.commit()
        return cur.lastrowid

    # ---------- jobs ----------

    def start_job(self, job_type: str, source: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO jobs (job_type, source, status) VALUES (?,?, 'running')", (job_type, source)
        )
        self.conn.commit()
        return cur.lastrowid

    def finish_job(self, job_id: int, status: str = "success", items_in: int = 0,
                   items_saved: int = 0, error: Optional[str] = None):
        self.conn.execute(
            "UPDATE jobs SET status=?, items_in=?, items_saved=?, error=?, finished_at=? WHERE id=?",
            (status, items_in, items_saved, error, utcnow(), job_id),
        )
        self.conn.commit()

    # ---------- documents ----------

    def hash_exists(self, content_hash: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM documents WHERE content_hash = ?", (content_hash,)
        ).fetchone() is not None

    def insert_document(self, doc: RawDocument, source_id: int, content_hash: str,
                        language: str, quality_keep: bool, quality_reason: str) -> Optional[int]:
        try:
            cur = self.conn.execute(
                """INSERT INTO documents
                   (source_id, external_id, url, title, content, author, language, content_hash,
                    ingestion_method, published_at, quality_keep, quality_reason, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (source_id, doc.external_id, doc.url, doc.title, doc.content, doc.author,
                 language, content_hash, doc.ingestion_method, doc.published_at,
                 1 if quality_keep else 0, quality_reason, doc.raw_json),
            )
            self.conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            # UNIQUE(source_id, external_id) 或 content_hash 冲突 → 已存在
            return None

    def unprocessed_documents(self, limit: int = 100) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT * FROM documents
               WHERE processed = 0 AND quality_keep = 1
               ORDER BY collected_at LIMIT ?""",
            (limit,),
        ).fetchall()

    def mark_processed(self, doc_id: int):
        self.conn.execute("UPDATE documents SET processed = 1 WHERE id = ?", (doc_id,))
        self.conn.commit()

    def get_document(self, doc_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()

    def fts_search_documents(self, query: str, limit: int = 10) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT d.* FROM documents d
               JOIN documents_fts f ON d.id = f.rowid
               WHERE documents_fts MATCH ? LIMIT ?""",
            (query, limit),
        ).fetchall()

    # ---------- pain points / opportunities ----------

    def insert_pain_point(self, pp: dict) -> int:
        cur = self.conn.execute(
            """INSERT INTO pain_points
               (document_id, title, description, persona, context, job_to_be_done, core_problem,
                current_workaround, solution_gap, frequency, impact, topic,
                extraction_method, confidence)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (pp.get("document_id"), pp.get("title"), pp.get("description"), pp.get("persona"),
             pp.get("context"), pp.get("job_to_be_done"), pp.get("core_problem"),
             pp.get("current_workaround"), pp.get("solution_gap"), pp.get("frequency"),
             pp.get("impact"), pp.get("topic"), pp.get("extraction_method", "llm"),
             pp.get("confidence", 0.0)),
        )
        self.conn.commit()
        return cur.lastrowid

    def link_evidence(self, document_id: int, pain_point_id: int, evidence_text: str,
                      evidence_type: str = "explicit", confidence: float = 0.0):
        self.conn.execute(
            """INSERT OR REPLACE INTO document_pain_points
               (document_id, pain_point_id, evidence_text, evidence_type, confidence, created_at)
               VALUES (?,?,?,?,?,?)""",
            (document_id, pain_point_id, evidence_text, evidence_type, confidence, utcnow()),
        )
        self.conn.commit()

    def create_opportunity(self, opp: dict) -> int:
        now = utcnow()
        cur = self.conn.execute(
            """INSERT INTO opportunities
               (title, problem_statement, target_users, use_case, frequency, severity,
                current_workaround, existing_solution_gap, proposed_solution,
                potential_business_model, market_scope, status, first_seen_at, last_seen_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (opp.get("title"), opp.get("problem_statement"), opp.get("target_users"),
             opp.get("use_case"), opp.get("frequency"), opp.get("severity"),
             opp.get("current_workaround"), opp.get("existing_solution_gap"),
             opp.get("proposed_solution"), opp.get("potential_business_model"),
             opp.get("market_scope"), opp.get("status", "discovered"), now, now),
        )
        self.conn.commit()
        return cur.lastrowid

    def touch_opportunity(self, opp_id: int):
        self.conn.execute(
            "UPDATE opportunities SET last_seen_at = ?, updated_at = ? WHERE id = ?",
            (utcnow(), utcnow(), opp_id),
        )
        self.conn.commit()

    def assign_pain_point(self, pain_point_id: int, opportunity_id: int):
        self.conn.execute(
            "UPDATE pain_points SET opportunity_id = ? WHERE id = ?",
            (opportunity_id, pain_point_id),
        )
        self.conn.commit()

    def unclustered_pain_points(self, limit: int = 200) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM pain_points WHERE opportunity_id IS NULL ORDER BY created_at LIMIT ?",
            (limit,),
        ).fetchall()

    def list_opportunities(self, status: Optional[str] = None) -> list[sqlite3.Row]:
        if status:
            return self.conn.execute(
                "SELECT * FROM opportunities WHERE status = ? ORDER BY last_seen_at DESC", (status,)
            ).fetchall()
        return self.conn.execute(
            "SELECT * FROM opportunities ORDER BY last_seen_at DESC"
        ).fetchall()

    def opportunity_evidence(self, opp_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT d.id AS document_id, d.url, d.title AS doc_title, d.source_id,
                      s.name AS source_name, d.published_at,
                      p.id AS pain_point_id, p.core_problem, p.current_workaround,
                      p.solution_gap, p.frequency, p.impact, p.persona,
                      e.evidence_text, e.confidence
               FROM pain_points p
               JOIN document_pain_points e ON e.pain_point_id = p.id
               JOIN documents d ON d.id = e.document_id
               LEFT JOIN sources s ON s.id = d.source_id
               WHERE p.opportunity_id = ?
               ORDER BY e.confidence DESC""",
            (opp_id,),
        ).fetchall()

    def opportunity_independent_source_count(self, opp_id: int) -> int:
        row = self.conn.execute(
            """SELECT COUNT(DISTINCT d.source_id) AS n
               FROM pain_points p
               JOIN document_pain_points e ON e.pain_point_id = p.id
               JOIN documents d ON d.id = e.document_id
               WHERE p.opportunity_id = ?""",
            (opp_id,),
        ).fetchone()
        return row["n"] if row else 0

    # ---------- competitors / evaluations / feedback ----------

    def insert_competitor(self, opportunity_id: int, comp: dict):
        self.conn.execute(
            """INSERT INTO competitors
               (opportunity_id, name, type, capabilities, limitations, pricing, pricing_source, evidence)
               VALUES (?,?,?,?,?,?,?,?)""",
            (opportunity_id, comp.get("name"), comp.get("type"),
             json.dumps(comp.get("capabilities", []), ensure_ascii=False),
             json.dumps(comp.get("limitations", []), ensure_ascii=False),
             comp.get("pricing", "unknown"), comp.get("pricing_source"),
             json.dumps(comp.get("evidence", []), ensure_ascii=False)),
        )
        self.conn.commit()

    def competitors_of(self, opp_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM competitors WHERE opportunity_id = ?", (opp_id,)
        ).fetchall()

    def insert_evaluation(self, ev: dict) -> int:
        cur = self.conn.execute(
            """INSERT INTO evaluations
               (opportunity_id, demand_score, feasibility_score, commercial_score, overall_score,
                confidence_level, evidence_count, independent_source_count, recommendation, scoring_reason)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (ev["opportunity_id"], ev.get("demand_score"), ev.get("feasibility_score"),
             ev.get("commercial_score"), ev.get("overall_score"), ev.get("confidence_level"),
             ev.get("evidence_count"), ev.get("independent_source_count"),
             ev.get("recommendation"), ev.get("scoring_reason")),
        )
        self.conn.commit()
        return cur.lastrowid

    def latest_evaluations(self) -> dict[int, sqlite3.Row]:
        """每个 opportunity 最新一条评估，键为 opportunity_id。"""
        rows = self.conn.execute(
            """SELECT e.* FROM evaluations e
               JOIN (SELECT opportunity_id, MAX(evaluated_at) AS mx
                     FROM evaluations GROUP BY opportunity_id) latest
               ON e.opportunity_id = latest.opportunity_id AND e.evaluated_at = latest.mx"""
        ).fetchall()
        return {r["opportunity_id"]: r for r in rows}

    def insert_feedback(self, target_type: str, target_id: int, decision: str, reason: str = ""):
        self.conn.execute(
            "INSERT INTO feedback (target_type, target_id, decision, reason) VALUES (?,?,?,?)",
            (target_type, target_id, decision, reason),
        )
        self.conn.commit()

    # ---------- model runs / 预算 ----------

    def log_model_run(self, provider: str, model: str, task_type: str,
                      input_tokens: int, output_tokens: int, cost_usd: float,
                      cache_hit: bool, success: bool, error: Optional[str] = None):
        self.conn.execute(
            """INSERT INTO model_runs
               (provider, model, task_type, input_tokens, output_tokens, cost_usd,
                cache_hit, success, error)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (provider, model, task_type, input_tokens, output_tokens, cost_usd,
             1 if cache_hit else 0, 1 if success else 0, error),
        )
        self.conn.commit()

    def month_spend_usd(self) -> float:
        row = self.conn.execute(
            """SELECT COALESCE(SUM(cost_usd), 0) AS total FROM model_runs
               WHERE strftime('%Y-%m', created_at) = strftime('%Y-%m', 'now')"""
        ).fetchone()
        return float(row["total"])

    # ---------- settings（Web 配置持久化） ----------

    def get_setting(self, key: str) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str):
        self.conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value, utcnow()),
        )
        self.conn.commit()

    # ---------- GitHub 高增长雷达（V0.3） ----------

    def upsert_radar_repo(self, info: dict):
        """登记/刷新被监控仓库的最新元数据。"""
        now = utcnow()
        self.conn.execute(
            """INSERT INTO gh_radar_repos
               (full_name, url, description, language, topics, stars, forks,
                open_issues, repo_created_at, first_seen_at, last_seen_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(full_name) DO UPDATE SET
                 url=excluded.url, description=excluded.description,
                 language=excluded.language, topics=excluded.topics,
                 stars=excluded.stars, forks=excluded.forks,
                 open_issues=excluded.open_issues,
                 last_seen_at=excluded.last_seen_at""",
            (info["full_name"], info.get("url"), info.get("description"),
             info.get("language"), json.dumps(info.get("topics", []), ensure_ascii=False),
             info.get("stars", 0), info.get("forks", 0), info.get("open_issues", 0),
             info.get("repo_created_at"), now, now),
        )
        self.conn.commit()

    def insert_radar_snapshot(self, full_name: str, stars: int, forks: int, open_issues: int):
        self.conn.execute(
            "INSERT INTO gh_radar_snapshots (full_name, stars, forks, open_issues) VALUES (?,?,?,?)",
            (full_name, stars, forks, open_issues),
        )
        self.conn.commit()

    def radar_growth_board(self, min_gap_days: float = 3.0) -> list[dict]:
        """按 star 周增速生成榜单。

        对每个仓库取最新快照与至少间隔 min_gap_days 的最近一条历史快照，
        折算为 weekly_growth = (stars_now - stars_prev) / 间隔天数 * 7。
        只有一条快照的仓库 weekly_growth 为 None（首次入榜，下周起有增速）。
        """
        rows = self.conn.execute(
            "SELECT full_name, stars, captured_at FROM gh_radar_snapshots ORDER BY full_name, captured_at"
        ).fetchall()
        meta = {r["full_name"]: r for r in self.conn.execute(
            "SELECT * FROM gh_radar_repos").fetchall()}
        by_repo: dict[str, list] = {}
        for r in rows:
            by_repo.setdefault(r["full_name"], []).append(r)

        board = []
        for full_name, snaps in by_repo.items():
            latest = snaps[-1]
            prev = None
            for s in reversed(snaps[:-1]):
                gap = _days_between(s["captured_at"], latest["captured_at"])
                if gap >= min_gap_days:
                    prev, _ = s, gap
                    break
            gap_days = _days_between(prev["captured_at"], latest["captured_at"]) if prev else None
            growth = ((latest["stars"] - prev["stars"]) / gap_days * 7.0) if prev else None
            m = meta.get(full_name)
            board.append({
                "full_name": full_name,
                "url": m["url"] if m else None,
                "description": m["description"] if m else None,
                "language": m["language"] if m else None,
                "topics": json.loads(m["topics"]) if m and m["topics"] else [],
                "stars": latest["stars"],
                "weekly_growth": round(growth, 1) if growth is not None else None,
                "repo_created_at": m["repo_created_at"] if m else None,
                "snapshots": len(snaps),
            })
        # 有增速的按增速排，首次入榜（无增速）的按绝对 star 排在其后
        board.sort(key=lambda b: (b["weekly_growth"] is None,
                                  -(b["weekly_growth"] or b["stars"] or 0)))
        excluded = self.radar_exclusions()
        return [b for b in board if b["full_name"] not in excluded]

    def insert_radar_insight(self, ins: dict):
        """写入启发式分析结果；同仓库同周覆盖（避免重复烧额度后堆积）。"""
        self.conn.execute(
            """INSERT INTO gh_radar_insights
               (full_name, week, stars, weekly_growth, problem_solved, why_now,
                transferable_form, blind_spots, feasibility_for_solo, verdict,
                inspiration, analysis_method)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(full_name, week) DO UPDATE SET
                 stars=excluded.stars, weekly_growth=excluded.weekly_growth,
                 problem_solved=excluded.problem_solved, why_now=excluded.why_now,
                 transferable_form=excluded.transferable_form,
                 blind_spots=excluded.blind_spots,
                 feasibility_for_solo=excluded.feasibility_for_solo,
                 verdict=excluded.verdict, inspiration=excluded.inspiration,
                 analysis_method=excluded.analysis_method,
                 created_at=excluded.created_at""",
            (ins["full_name"], ins["week"], ins.get("stars"), ins.get("weekly_growth"),
             ins.get("problem_solved"), ins.get("why_now"), ins.get("transferable_form"),
             ins.get("blind_spots"), ins.get("feasibility_for_solo"), ins.get("verdict"),
             ins.get("inspiration"), ins.get("analysis_method", "llm")),
        )
        self.conn.commit()

    def radar_analyzed_this_week(self, week: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT full_name FROM gh_radar_insights WHERE week = ?", (week,)).fetchall()
        return {r["full_name"] for r in rows}

    def radar_insights(self, week: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
        """启发分析结果（LEFT JOIN 仓库表补上 url/description/language 供展示）。"""
        select = """SELECT i.*, r.url, r.description, r.language
                    FROM gh_radar_insights i
                    LEFT JOIN gh_radar_repos r ON r.full_name = i.full_name
                    LEFT JOIN gh_radar_exclusions e ON e.full_name = i.full_name
                    WHERE e.full_name IS NULL"""
        if week:
            return self.conn.execute(
                f"""{select} AND i.week = ?
                    ORDER BY (i.weekly_growth IS NULL), i.weekly_growth DESC LIMIT ?""",
                (week, limit)).fetchall()
        return self.conn.execute(
            f"""{select}
                ORDER BY i.created_at DESC, i.weekly_growth DESC LIMIT ?""",
            (limit,)).fetchall()

    def get_radar_repo(self, full_name: str) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM gh_radar_repos WHERE full_name = ?", (full_name,)).fetchone()

    # ---------- 雷达剔除名单（V0.3.1） ----------

    def add_radar_exclusion(self, full_name: str, reason: str = ""):
        self.conn.execute(
            "INSERT OR REPLACE INTO gh_radar_exclusions (full_name, reason) VALUES (?,?)",
            (full_name, reason),
        )
        self.conn.commit()

    def add_radar_exclusions(self, names: list[str], reason: str = "") -> int:
        """批量剔除：单次事务提交。返回实际写入条数。"""
        cleaned = [n.strip() for n in names if n and n.strip()]
        if not cleaned:
            return 0
        self.conn.executemany(
            "INSERT OR REPLACE INTO gh_radar_exclusions (full_name, reason) VALUES (?,?)",
            [(n, reason) for n in cleaned],
        )
        self.conn.commit()
        return len(cleaned)

    def remove_radar_exclusion(self, full_name: str):
        self.conn.execute("DELETE FROM gh_radar_exclusions WHERE full_name = ?", (full_name,))
        self.conn.commit()

    def radar_exclusions(self) -> set[str]:
        rows = self.conn.execute("SELECT full_name FROM gh_radar_exclusions").fetchall()
        return {r["full_name"] for r in rows}

    def list_radar_exclusions(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM gh_radar_exclusions ORDER BY created_at DESC").fetchall()

    # ---------- 静态站点生成（V0.4） ----------

    def radar_weeks(self) -> list[str]:
        """有分析结果的期号（周），新的在前。"""
        rows = self.conn.execute(
            "SELECT DISTINCT week FROM gh_radar_insights ORDER BY week DESC").fetchall()
        return [r["week"] for r in rows]

    def radar_snapshots(self, full_name: str, limit: int = 52) -> list[sqlite3.Row]:
        rows = self.conn.execute(
            """SELECT stars, captured_at FROM gh_radar_snapshots
               WHERE full_name = ? ORDER BY captured_at DESC LIMIT ?""",
            (full_name, limit)).fetchall()
        return list(reversed(rows))

    def radar_reviews(self, days: int = 30) -> list[sqlite3.Row]:
        """30 天复盘：曾被标 build_adjacent 且分析已满 N 天的项目，对比当前 star。"""
        return self.conn.execute(
            """SELECT i.full_name, i.week, i.stars AS stars_then, i.inspiration,
                      i.created_at, r.url, r.stars AS stars_now, r.language
               FROM gh_radar_insights i
               LEFT JOIN gh_radar_repos r ON r.full_name = i.full_name
               WHERE i.verdict = 'build_adjacent'
                 AND i.created_at <= datetime('now', ?)
                 AND NOT EXISTS (SELECT 1 FROM gh_radar_exclusions e
                                 WHERE e.full_name = i.full_name)
               ORDER BY i.created_at DESC""",
            (f"-{int(days)} days",)).fetchall()

    def radar_stats_site(self) -> dict:
        """公开站点首页用的统计（剔除名单不外泄，只统计可见内容）。"""
        def count(sql, params=()):
            return self.conn.execute(sql, params).fetchone()["n"]
        return {
            "issues": count("SELECT COUNT(DISTINCT week) AS n FROM gh_radar_insights"),
            "repos": count("""SELECT COUNT(*) AS n FROM gh_radar_repos r
                              WHERE NOT EXISTS (SELECT 1 FROM gh_radar_exclusions e
                                                WHERE e.full_name = r.full_name)"""),
            "insights": count("""SELECT COUNT(*) AS n FROM gh_radar_insights i
                                 WHERE NOT EXISTS (SELECT 1 FROM gh_radar_exclusions e
                                                   WHERE e.full_name = i.full_name)"""),
            "build_adjacent": count("""SELECT COUNT(*) AS n FROM gh_radar_insights i
                                       WHERE i.verdict = 'build_adjacent'
                                       AND NOT EXISTS (SELECT 1 FROM gh_radar_exclusions e
                                                       WHERE e.full_name = i.full_name)"""),
        }

    # ---------- 统计 ----------

    def recent_jobs(self, limit: int = 20) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM jobs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()

    def recent_documents(self, limit: int = 50, source: Optional[str] = None) -> list[sqlite3.Row]:
        if source:
            return self.conn.execute(
                """SELECT d.*, s.name AS source_name FROM documents d
                   LEFT JOIN sources s ON s.id = d.source_id
                   WHERE s.name = ? ORDER BY d.collected_at DESC LIMIT ?""",
                (source, limit),
            ).fetchall()
        return self.conn.execute(
            """SELECT d.*, s.name AS source_name FROM documents d
               LEFT JOIN sources s ON s.id = d.source_id
               ORDER BY d.collected_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def stats(self) -> dict:
        def count(table, where=""):
            return self.conn.execute(f"SELECT COUNT(*) AS n FROM {table} {where}").fetchone()["n"]
        return {
            "sources": count("sources"),
            "documents": count("documents"),
            "documents_kept": count("documents", "WHERE quality_keep = 1"),
            "documents_processed": count("documents", "WHERE processed = 1"),
            "pain_points": count("pain_points"),
            "opportunities": count("opportunities"),
            "evaluations": count("evaluations"),
            "model_runs": count("model_runs"),
            "radar_repos": count("gh_radar_repos"),
            "radar_insights": count("gh_radar_insights"),
            "month_spend_usd": round(self.month_spend_usd(), 4),
        }

    def bulk_insert_documents(self, docs: Iterable[RawDocument], source_id: int,
                              hash_fn, lang_fn, quality_fn) -> tuple[int, int]:
        """返回 (入库数, 跳过数)。"""
        saved, skipped = 0, 0
        for doc in docs:
            text = f"{doc.title}\n{doc.content}"
            content_hash = hash_fn(text)
            if self.hash_exists(content_hash):
                skipped += 1
                continue
            keep, reason = quality_fn(text)
            language = lang_fn(text)
            doc_id = self.insert_document(doc, source_id, content_hash, language, keep, reason)
            if doc_id is None:
                skipped += 1
            else:
                saved += 1
        return saved, skipped
