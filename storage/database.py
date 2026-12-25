"""GOI 数据库层：SQLite + FTS5。

设计要点（方案文档 §7）：
- 原始证据（documents）与 AI 推断（pain_points / opportunities）分开存储
- sources 表登记授权状态与失效预案
- documents 记录 ingestion_method（api/rss/email_alert/manual/archive_import）用于合规审计
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    type TEXT,
    authorization_status TEXT DEFAULT 'unknown',
    retention_policy TEXT,
    fallback_plan TEXT,
    weight TEXT DEFAULT 'medium',
    enabled INTEGER DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    source_id INTEGER REFERENCES sources(id),
    external_id TEXT,
    url TEXT,
    title TEXT,
    content TEXT,
    author TEXT,
    language TEXT,
    content_hash TEXT UNIQUE,
    ingestion_method TEXT DEFAULT 'api',
    published_at TEXT,
    collected_at TEXT DEFAULT CURRENT_TIMESTAMP,
    quality_keep INTEGER DEFAULT 1,
    quality_reason TEXT,
    processed INTEGER DEFAULT 0,
    raw_json TEXT,
    UNIQUE(source_id, external_id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    title, content, content='documents', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS documents_ai AFTER INSERT ON documents BEGIN
    INSERT INTO documents_fts(rowid, title, content) VALUES (new.id, new.title, new.content);
END;

CREATE TABLE IF NOT EXISTS pain_points (
    id INTEGER PRIMARY KEY,
    document_id INTEGER REFERENCES documents(id),
    title TEXT,
    description TEXT,
    persona TEXT,
    context TEXT,
    job_to_be_done TEXT,
    core_problem TEXT,
    current_workaround TEXT,
    solution_gap TEXT,
    frequency TEXT DEFAULT 'unknown',
    impact TEXT DEFAULT 'unknown',
    topic TEXT,
    extraction_method TEXT DEFAULT 'llm',   -- llm / heuristic
    confidence REAL DEFAULT 0.0,
    opportunity_id INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS document_pain_points (
    document_id INTEGER,
    pain_point_id INTEGER,
    evidence_text TEXT,
    evidence_type TEXT,
    confidence REAL,
    created_at TEXT,
    PRIMARY KEY (document_id, pain_point_id)
);

CREATE TABLE IF NOT EXISTS opportunities (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    problem_statement TEXT,
    target_users TEXT,
    use_case TEXT,
    frequency TEXT,
    severity TEXT,
    current_workaround TEXT,
    existing_solution_gap TEXT,
    proposed_solution TEXT,
    potential_business_model TEXT,
    market_scope TEXT,
    status TEXT DEFAULT 'discovered',
    first_seen_at TEXT,
    last_seen_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS competitors (
    id INTEGER PRIMARY KEY,
    opportunity_id INTEGER REFERENCES opportunities(id),
    name TEXT,
    type TEXT,
    capabilities TEXT,
    limitations TEXT,
    pricing TEXT DEFAULT 'unknown',
    pricing_source TEXT,
    evidence TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY,
    opportunity_id INTEGER REFERENCES opportunities(id),
    demand_score REAL,
    feasibility_score REAL,
    commercial_score REAL,
    overall_score REAL,
    confidence_level TEXT,
    evidence_count INTEGER,
    independent_source_count INTEGER,
    recommendation TEXT,
    scoring_reason TEXT,
    evaluated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS validations (
    id INTEGER PRIMARY KEY,
    opportunity_id INTEGER REFERENCES opportunities(id),
    method TEXT,
    result TEXT,
    payment_status TEXT,
    notes TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY,
    target_type TEXT,          -- opportunity / pain_point / document
    target_id INTEGER,
    decision TEXT,             -- valuable / worthless / duplicate / watch
    reason TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    job_type TEXT,
    source TEXT,
    status TEXT,               -- running / success / failed
    items_in INTEGER DEFAULT 0,
    items_saved INTEGER DEFAULT 0,
    error TEXT,
    started_at TEXT DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS model_runs (
    id INTEGER PRIMARY KEY,
    provider TEXT,
    model TEXT,
    task_type TEXT,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0,
    cache_hit INTEGER DEFAULT 0,
    success INTEGER DEFAULT 1,
    error TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- ============ GitHub 高增长雷达（V0.3） ============
-- 与需求证据管道相互独立：这里追踪的是"成功案例"（高增长项目），
-- 用于副业灵感启发，不进入 documents/pain_points 流程。

CREATE TABLE IF NOT EXISTS gh_radar_repos (
    id INTEGER PRIMARY KEY,
    full_name TEXT UNIQUE NOT NULL,   -- owner/repo
    url TEXT,
    description TEXT,
    language TEXT,
    topics TEXT,                      -- JSON 数组
    stars INTEGER DEFAULT 0,
    forks INTEGER DEFAULT 0,
    open_issues INTEGER DEFAULT 0,
    repo_created_at TEXT,             -- 仓库在 GitHub 上的创建时间
    first_seen_at TEXT,
    last_seen_at TEXT
);

CREATE TABLE IF NOT EXISTS gh_radar_snapshots (
    id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    stars INTEGER,
    forks INTEGER,
    open_issues INTEGER,
    captured_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS gh_radar_insights (
    id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    week TEXT NOT NULL,               -- 如 2026-W46，同周重复分析会覆盖
    stars INTEGER,
    weekly_growth REAL,               -- 折算后的 star 周增速
    problem_solved TEXT,              -- 它解决了什么问题
    why_now TEXT,                     -- 为什么现在火
    transferable_form TEXT,           -- 形态可迁移点
    blind_spots TEXT,                 -- 盲区/切入口
    feasibility_for_solo TEXT,        -- 对单人副业的可行性
    verdict TEXT,                     -- build_adjacent / watch / skip
    inspiration TEXT,                 -- 一段副业启发
    analysis_method TEXT DEFAULT 'llm',  -- llm / heuristic
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(full_name, week)
);

CREATE INDEX IF NOT EXISTS idx_gh_snapshots_name ON gh_radar_snapshots(full_name, captured_at);
CREATE INDEX IF NOT EXISTS idx_gh_insights_week ON gh_radar_insights(week);

-- 剔除名单（V0.3.1）：标记后采集不再写快照，榜单/分析/展示自动过滤。
-- 用独立表而非 gh_radar_repos 加列，避免对存量库做 ALTER TABLE 迁移。
CREATE TABLE IF NOT EXISTS gh_radar_exclusions (
    full_name TEXT PRIMARY KEY,
    reason TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- ============ 每日机会雷达（V0.5 公开内容站） ============
-- daily_signals：多源原始线索（RSS / HN / Product Hunt / Google News / GitHub）
-- daily_issues / daily_opportunities：每日一期、按 A-E 分类编号的公开机会卡片
CREATE TABLE IF NOT EXISTS daily_signals (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    category_hint TEXT,
    external_id TEXT,
    url TEXT,
    title TEXT NOT NULL,
    summary TEXT,
    published_at TEXT,
    fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS daily_issues (
    id INTEGER PRIMARY KEY,
    issue_date TEXT UNIQUE NOT NULL,
    issue_no INTEGER,
    window_start TEXT,
    window_end TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS daily_opportunities (
    id INTEGER PRIMARY KEY,
    issue_id INTEGER REFERENCES daily_issues(id),
    issue_date TEXT NOT NULL,
    category TEXT NOT NULL,
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    rating INTEGER DEFAULT 3,
    trigger_date TEXT,
    why_now TEXT,
    demand_evidence TEXT,
    supply_layer TEXT,
    target_audience TEXT,
    monetization TEXT,
    risks TEXT,
    sources_json TEXT,
    topics_json TEXT,
    analysis_method TEXT DEFAULT 'llm',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(issue_date, code)
);

CREATE TABLE IF NOT EXISTS daily_topics (
    slug TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_opportunity_topics (
    opp_id INTEGER NOT NULL,
    slug TEXT NOT NULL,
    PRIMARY KEY (opp_id, slug)
);

CREATE TABLE IF NOT EXISTS daily_reviews (
    id INTEGER PRIMARY KEY,
    opp_id INTEGER REFERENCES daily_opportunities(id),
    stage TEXT,
    due_date TEXT,
    outcome TEXT DEFAULT 'pending',
    note TEXT,
    reviewed_at TEXT
);

-- policy_items：公开政策信号（EcoPolicy-AI 整合 · 阶段 1）
-- 仅保存公开政策原文链接、摘要与结构化字段；企业画像 / ROI / 匹配结果不入此表。
CREATE TABLE IF NOT EXISTS policy_items (
    id INTEGER PRIMARY KEY,
    url TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    issuer TEXT,
    source TEXT,
    source_id TEXT,
    policy_type TEXT,
    published_at TEXT,
    category TEXT,
    categories_json TEXT,
    summary TEXT,
    deadline TEXT,
    amount TEXT,
    effective_date TEXT,
    raw_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_daily_opps_date ON daily_opportunities(issue_date);
CREATE INDEX IF NOT EXISTS idx_daily_opps_cat ON daily_opportunities(category);
CREATE INDEX IF NOT EXISTS idx_daily_signals_fetched ON daily_signals(fetched_at);
CREATE INDEX IF NOT EXISTS idx_policy_items_published ON policy_items(published_at);
CREATE INDEX IF NOT EXISTS idx_policy_items_category ON policy_items(category);

CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source_id);
CREATE INDEX IF NOT EXISTS idx_documents_processed ON documents(processed, quality_keep);
CREATE INDEX IF NOT EXISTS idx_pain_points_opp ON pain_points(opportunity_id);
CREATE INDEX IF NOT EXISTS idx_evaluations_opp ON evaluations(opportunity_id);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False：Web 模式下连接会跨请求线程与后台任务线程使用；
    # 配合 busy_timeout + WAL，单用户场景下足以避免写冲突
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(db_path: str | Path) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn
