"""每日机会雷达：信号与期号的 SQLite 读写层。"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from .constants import CATEGORY_BY_KEY, CATEGORY_KEYS

BEIJING = timezone(timedelta(hours=8))
_UTC = timezone.utc


def today_beijing() -> str:
    return datetime.now(BEIJING).strftime("%Y-%m-%d")


def now_str() -> str:
    return datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S")


def parse_signal_time(value: str | None) -> datetime | None:
    """把 RSS 的 RFC 822、API 的 ISO、政策源的日期统一解析成 UTC datetime。

    历史库里 JSON/Google News/HN 等来源的 published_at 格式不一致，旧的
    字符串排序会把 ``Sun, 27 Dec ...`` 排在 ``2026-12-27T...`` 前面；这里
    用于读取时兼容旧数据，新写入时也会先标准化。
    """
    text = str(value or "").strip()
    if not text:
        return None
    dt: datetime | None = None
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            dt = None
    if dt is None:
        try:
            dt = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError, OverflowError):
            dt = None
    if dt is None:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_UTC)
    return dt.astimezone(_UTC)


def normalize_signal_time(value: str | None) -> str:
    """标准化为 UTC ``YYYY-MM-DD HH:MM:SS``；无法解析时保留原值。"""
    dt = parse_signal_time(value)
    if dt is None:
        return str(value or "").strip()
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def slugify_topic(name: str) -> str:
    """中文专题名 → ASCII slug；无法转写时用稳定短哈希。"""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if len(base) >= 3 and re.search(r"[a-z]", base):
        return base[:40]
    return "t-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]


def insert_signal(conn: sqlite3.Connection, *, source: str, title: str,
                  url: str = "", summary: str = "", published_at: str = "",
                  category_hint: str = "", external_id: str = "") -> bool:
    """写入一条原始线索；同 source+external_id 或同链接已存在则跳过。返回是否新增。"""
    title = (title or "").strip()
    if not title:
        return False
    if not external_id:
        external_id = hashlib.sha1((url or title).encode("utf-8")).hexdigest()[:16]
    if url:
        dup = conn.execute(
            "SELECT 1 FROM daily_signals WHERE url = ? AND url != '' LIMIT 1", (url,)
        ).fetchone()
        if dup:
            return False
    try:
        cur = conn.execute(
            """INSERT OR IGNORE INTO daily_signals
               (source, category_hint, external_id, url, title, summary, published_at, fetched_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (source, category_hint, external_id, url, title[:300], (summary or "")[:1200],
             normalize_signal_time(published_at), now_str()),
        )
        return cur.rowcount > 0
    except sqlite3.Error:
        return False


def recent_signals(conn: sqlite3.Connection, max_age_hours: int = 72) -> list[dict]:
    cutoff = (datetime.now(BEIJING) - timedelta(hours=max_age_hours)).strftime("%Y-%m-%d %H:%M:%S")
    rows = conn.execute(
        """SELECT id, source, category_hint, external_id, url, title, summary, published_at
           FROM daily_signals
           WHERE fetched_at >= ?""",
        (cutoff,),
    ).fetchall()
    out = [dict(r) for r in rows]
    # 不依赖字符串格式：RSS(RFC 822)、API(ISO)、政策日期统一转 UTC 后按真实时间倒序
    epoch = datetime.min.replace(tzinfo=_UTC)
    out.sort(
        key=lambda r: (parse_signal_time(r.get("published_at")) or epoch, r.get("id") or 0),
        reverse=True,
    )
    return out


def _enrich_sources(sources) -> list[dict]:
    """给来源补充展示用域名，避免页面直接展示超长原始 URL。"""
    out = []
    for s in (sources or []):
        if not isinstance(s, dict):
            continue
        d = dict(s)
        url = (d.get("url") or "").strip()
        try:
            host = urlparse(url).netloc.lower()
        except ValueError:
            host = ""
        if host.startswith("www."):
            host = host[4:]
        # 允许调用方显式提供原始媒体名（例如 Google News 标题末尾的媒体署名）
        d["domain"] = d.get("domain") or host or d.get("name") or "查看原文"
        out.append(d)
    return out


def _serialize_opp(row: sqlite3.Row) -> dict:
    o = dict(row)
    o["sources"] = _enrich_sources(_loads(o.pop("sources_json", None), []))
    o["topics"] = _loads(o.pop("topics_json", None), [])
    o["cat"] = CATEGORY_BY_KEY.get(o.get("category"), CATEGORY_BY_KEY["software"])
    o["slug"] = f"{o['issue_date']}-{o['code'].lower()}"
    return o


def _loads(s, default):
    try:
        return json.loads(s) if s else default
    except (TypeError, ValueError):
        return default


def save_issue(conn: sqlite3.Connection, issue_date: str, opportunities: list[dict],
               window_start: str = "", window_end: str = "") -> dict:
    """写入（或覆盖）某日期的一期内容，返回 {issue_date, issue_no, count}。"""
    existing = conn.execute(
        "SELECT id, issue_no FROM daily_issues WHERE issue_date = ?", (issue_date,)
    ).fetchone()
    if existing:
        issue_id, issue_no = existing["id"], existing["issue_no"]
        conn.execute(
            "UPDATE daily_issues SET window_start = COALESCE(NULLIF(?, ''), window_start),"
            " window_end = COALESCE(NULLIF(?, ''), window_end) WHERE id = ?",
            (window_start, window_end, issue_id),
        )
    else:
        row = conn.execute("SELECT COALESCE(MAX(issue_no), 0) + 1 AS n FROM daily_issues").fetchone()
        issue_no = row["n"]
        cur = conn.execute(
            "INSERT INTO daily_issues (issue_date, issue_no, window_start, window_end, created_at)"
            " VALUES (?,?,?,?,?)",
            (issue_date, issue_no, window_start, window_end, now_str()),
        )
        issue_id = cur.lastrowid
    # 覆盖该期旧内容
    old_ids = [r["id"] for r in conn.execute(
        "SELECT id FROM daily_opportunities WHERE issue_date = ?", (issue_date,)).fetchall()]
    for oid in old_ids:
        conn.execute("DELETE FROM daily_opportunity_topics WHERE opp_id = ?", (oid,))
    conn.execute("DELETE FROM daily_opportunities WHERE issue_date = ?", (issue_date,))

    for o in opportunities:
        topics = []
        for name in (o.get("topics") or []):
            name = str(name).strip()[:30]
            if name and name not in [t["name"] for t in topics]:
                topics.append({"name": name, "slug": slugify_topic(name)})
        cur = conn.execute(
            """INSERT INTO daily_opportunities
               (issue_id, issue_date, category, code, title, rating, trigger_date,
                why_now, demand_evidence, supply_layer, target_audience, monetization,
                risks, sources_json, topics_json, analysis_method, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (issue_id, issue_date, o["category"], o["code"], o["title"],
             int(o.get("rating") or 3), o.get("trigger_date") or issue_date,
             o.get("why_now", ""), o.get("demand_evidence", ""), o.get("supply_layer", ""),
             o.get("target_audience", ""), o.get("monetization", ""), o.get("risks", ""),
             json.dumps(o.get("sources") or [], ensure_ascii=False),
             json.dumps(topics, ensure_ascii=False),
             o.get("analysis_method", "llm"), now_str()),
        )
        opp_id = cur.lastrowid
        for t in topics:
            conn.execute("INSERT OR IGNORE INTO daily_topics (slug, name) VALUES (?,?)",
                         (t["slug"], t["name"]))
            conn.execute("INSERT OR IGNORE INTO daily_opportunity_topics (opp_id, slug) VALUES (?,?)",
                         (opp_id, t["slug"]))
    conn.commit()
    return {"issue_date": issue_date, "issue_no": issue_no, "count": len(opportunities)}


def list_issues(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT i.id, i.issue_date, i.issue_no, i.window_start, i.window_end, i.created_at,
                  (SELECT COUNT(*) FROM daily_opportunities o WHERE o.issue_date = i.issue_date) AS opp_count
           FROM daily_issues i ORDER BY i.issue_date DESC"""
    ).fetchall()
    return [dict(r) for r in rows]


def get_issue(conn: sqlite3.Connection, issue_date: str) -> dict | None:
    row = conn.execute("SELECT * FROM daily_issues WHERE issue_date = ?", (issue_date,)).fetchone()
    if not row:
        return None
    issue = dict(row)
    opps = conn.execute(
        "SELECT * FROM daily_opportunities WHERE issue_date = ? ORDER BY code",
        (issue_date,),
    ).fetchall()
    issue["opps"] = [_serialize_opp(r) for r in opps]
    return issue


def latest_issue_date(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT MAX(issue_date) AS d FROM daily_issues").fetchone()
    return row["d"] if row and row["d"] else None


def list_opportunities(conn: sqlite3.Connection, *, category: str | None = None,
                       topic_slug: str | None = None, limit: int = 200) -> list[dict]:
    sql = "SELECT o.* FROM daily_opportunities o"
    params: list = []
    if topic_slug:
        sql += " JOIN daily_opportunity_topics ot ON ot.opp_id = o.id"
    where = []
    if category:
        where.append("o.category = ?")
        params.append(category)
    if topic_slug:
        where.append("ot.slug = ?")
        params.append(topic_slug)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY o.issue_date DESC, o.code ASC LIMIT ?"
    params.append(limit)
    return [_serialize_opp(r) for r in conn.execute(sql, params).fetchall()]


def list_topics(conn: sqlite3.Connection, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        """SELECT t.slug, t.name, COUNT(*) AS cnt
           FROM daily_topics t JOIN daily_opportunity_topics ot ON ot.slug = t.slug
           GROUP BY t.slug, t.name ORDER BY cnt DESC, t.name ASC LIMIT ?""",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_topic(conn: sqlite3.Connection, slug: str) -> dict | None:
    row = conn.execute("SELECT slug, name FROM daily_topics WHERE slug = ?", (slug,)).fetchone()
    return dict(row) if row else None


def site_stats(conn: sqlite3.Connection) -> dict:
    issues = conn.execute("SELECT COUNT(*) AS c FROM daily_issues").fetchone()["c"]
    opps = conn.execute("SELECT COUNT(*) AS c FROM daily_opportunities").fetchone()["c"]
    topics = conn.execute("SELECT COUNT(*) AS c FROM daily_topics").fetchone()["c"]
    return {"issues": issues, "opportunities": opps, "topics": topics,
            "categories": len(CATEGORY_KEYS)}


def reviews_due(conn: sqlite3.Connection, today: str | None = None) -> list[dict]:
    today = today or today_beijing()
    rows = conn.execute(
        """SELECT *, date(issue_date, '+30 day') AS due_date
           FROM daily_opportunities
           WHERE issue_date <= date(?, '-30 day')
           ORDER BY issue_date DESC, code ASC LIMIT 120""",
        (today,),
    ).fetchall()
    out = []
    for r in rows:
        o = _serialize_opp(r)
        o["due_date"] = o.get("due_date") or ""
        out.append(o)
    return out
