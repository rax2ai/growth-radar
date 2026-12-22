"""每日机会雷达：多源线索采集器。

设计要点：
- 每个来源独立 try/except，单源失败不影响其它来源
- 所有来源统一落到 daily_signals（按 source+external_id 与 URL 去重）
- 网络请求走 httpx（自动遵循 HTTPS_PROXY/HTTP_PROXY 环境变量）
"""
from __future__ import annotations

import html
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import feedparser
import httpx

from .store import insert_signal

log = logging.getLogger("goi.daily.collect")

UA = "Mozilla/5.0 (compatible; GOI-Radar/0.5; +https://github.com/rax2ai/growth-radar)"
_TAG_RE = re.compile(r"<[^>]+>")
_HREF_RE = re.compile(r'href="([^"]+)"')
_WS_RE = re.compile(r"\s+")


def clean_text(value: str | None, limit: int = 500) -> str:
    if not value:
        return ""
    s = html.unescape(str(value))
    s = _TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = _WS_RE.sub(" ", s).strip()
    return s[:limit]


def _get(url: str, *, params: dict | None = None, headers: dict | None = None,
         timeout: float = 25.0) -> httpx.Response:
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=h) as client:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        return resp


def _entry_published(entry) -> str:
    for key in ("published", "updated", "created"):
        v = entry.get(key)
        if v:
            return str(v)[:40]
    return ""


def _collect_feed(conn, *, name: str, url: str, category_hint: str = "",
                  limit: int = 15, source_label: str | None = None,
                  params: dict | None = None) -> int:
    resp = _get(url, params=params)
    parsed = feedparser.parse(resp.content)
    added = 0
    for entry in parsed.entries[:limit]:
        title = clean_text(entry.get("title", ""), 200)
        link = entry.get("link", "") or ""
        summary = entry.get("summary", "") or entry.get("description", "") or ""
        if not summary and entry.get("content"):
            summary = entry["content"][0].get("value", "")
        ext_id = entry.get("id") or link or title
        if insert_signal(conn, source=source_label or name, title=title, url=link,
                         summary=clean_text(summary, 500), published_at=_entry_published(entry),
                         category_hint=category_hint, external_id=str(ext_id)[:200]):
            added += 1
    conn.commit()
    return added


def collect_producthunt(conn, cfg: dict) -> int:
    return _collect_feed(
        conn, name="producthunt", url=cfg.get("url", "https://www.producthunt.com/feed"),
        category_hint=cfg.get("category_hint", "software"),
        limit=int(cfg.get("limit", 25)), source_label="producthunt",
    )


def collect_hackernews(conn, cfg: dict) -> int:
    limit = int(cfg.get("limit", 20))
    hint = cfg.get("category_hint", "software")
    added = 0
    for tag in cfg.get("tags", ["show_hn"]):
        try:
            resp = _get("https://hn.algolia.com/api/v1/search_by_date",
                        params={"tags": tag, "hitsPerPage": limit})
            hits = resp.json().get("hits", [])
        except Exception as exc:  # noqa: BLE001
            log.warning("hackernews[%s] 失败：%s", tag, exc)
            continue
        for h in hits:
            title = clean_text(h.get("title") or h.get("story_title") or "", 200)
            if not title:
                continue
            oid = str(h.get("objectID") or "")
            url = h.get("url") or f"https://news.ycombinator.com/item?id={oid}"
            summary = clean_text(h.get("story_text") or h.get("comment_text") or "", 500)
            pts = h.get("points") or 0
            if pts:
                summary = f"[{pts} points] {summary}".strip()
            if insert_signal(conn, source=f"hn_{tag}", title=title, url=url, summary=summary,
                             published_at=str(h.get("created_at", ""))[:40],
                             category_hint=hint, external_id=f"{tag}:{oid}"):
                added += 1
    conn.commit()
    return added


def collect_github(conn, cfg: dict) -> int:
    days = int(cfg.get("days", 4))
    min_stars = int(cfg.get("min_stars", 60))
    limit = int(cfg.get("limit", 18))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    q = f"created:>={since} stars:>={min_stars}"
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = _get("https://api.github.com/search/repositories",
                params={"q": q, "sort": "stars", "order": "desc", "per_page": limit},
                headers=headers)
    items = resp.json().get("items", [])
    added = 0
    for it in items:
        full = it.get("full_name", "")
        title = f"{full} 新晋 {it.get('stargazers_count', 0)} 星"
        desc = clean_text(it.get("description") or "", 400)
        summary = (f"⭐{it.get('stargazers_count', 0)} | {it.get('language') or '未知语言'} | "
                   f"created {str(it.get('created_at', ''))[:10]} | {desc}")
        if insert_signal(conn, source="github_new", title=title, url=it.get("html_url", ""),
                         summary=summary, published_at=str(it.get("created_at", ""))[:40],
                         category_hint=cfg.get("category_hint", "dev"),
                         external_id=str(it.get("id", full))):
            added += 1
    conn.commit()
    return added


def collect_google_news(conn, cfg: dict) -> int:
    per = int(cfg.get("per_query_limit", 12))
    added = 0
    for item in cfg.get("queries", []):
        q = item.get("q", "")
        hint = item.get("hint", "software")
        if not q:
            continue
        try:
            url = ("https://news.google.com/rss/search?q=" + quote_plus(q)
                   + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans")
            resp = _get(url, timeout=30)
            parsed = feedparser.parse(resp.content)
            for entry in parsed.entries[:per]:
                title = clean_text(entry.get("title", ""), 200)
                raw_link = entry.get("link", "") or ""
                summary_html = entry.get("summary", "") or ""
                m = _HREF_RE.search(summary_html)
                link = html.unescape(m.group(1)) if m else raw_link
                ext_id = entry.get("id") or raw_link or title
                if insert_signal(conn, source=f"gnews_{hint}", title=title, url=link,
                                 summary=clean_text(summary_html, 400),
                                 published_at=_entry_published(entry),
                                 category_hint=hint, external_id=str(ext_id)[:200]):
                    added += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("google_news[%s] 失败：%s", q, exc)
    conn.commit()
    return added


def collect_rss_feeds(conn, feeds: list[dict]) -> dict:
    stats = {}
    for feed in feeds:
        if not feed.get("enabled", True):
            continue
        name = feed.get("name", "rss")
        try:
            n = _collect_feed(
                conn, name=name, url=feed["url"],
                category_hint=feed.get("category_hint", ""),
                limit=int(feed.get("limit", 12)), source_label=name,
            )
            stats[name] = n
        except Exception as exc:  # noqa: BLE001
            log.warning("rss[%s] 失败：%s", name, exc)
            stats[name] = f"ERR: {type(exc).__name__}"
    return stats


def collect_all(conn, cfg: dict) -> dict:
    """采集 daily.yaml 中所有启用的来源，返回各来源新增条数。"""
    sources = cfg.get("sources", {})
    stats: dict = {}
    if sources.get("producthunt", {}).get("enabled"):
        try:
            stats["producthunt"] = collect_producthunt(conn, sources["producthunt"])
        except Exception as exc:  # noqa: BLE001
            log.warning("producthunt 失败：%s", exc)
            stats["producthunt"] = f"ERR: {type(exc).__name__}"
    if sources.get("hackernews", {}).get("enabled"):
        try:
            stats["hackernews"] = collect_hackernews(conn, sources["hackernews"])
        except Exception as exc:  # noqa: BLE001
            log.warning("hackernews 失败：%s", exc)
            stats["hackernews"] = f"ERR: {type(exc).__name__}"
    if sources.get("github", {}).get("enabled"):
        try:
            stats["github"] = collect_github(conn, sources["github"])
        except Exception as exc:  # noqa: BLE001
            log.warning("github 失败：%s", exc)
            stats["github"] = f"ERR: {type(exc).__name__}"
    if sources.get("google_news", {}).get("enabled"):
        try:
            stats["google_news"] = collect_google_news(conn, sources["google_news"])
        except Exception as exc:  # noqa: BLE001
            log.warning("google_news 失败：%s", exc)
            stats["google_news"] = f"ERR: {type(exc).__name__}"
    feeds = sources.get("rss", [])
    if feeds:
        stats["rss"] = collect_rss_feeds(conn, feeds)
    return stats
