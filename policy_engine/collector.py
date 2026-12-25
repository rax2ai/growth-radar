"""公开政策信号采集器（阶段 1）。

流程：
    政策列表页 / 国务院最新政策 JSON
      -> 解析标题、链接、发布日期
      -> 关键词映射到五条线 + 时效过滤 + 排除词
      -> 抓取详情页提取摘要 / 申报截止日期 / 金额 / 施行日期
      -> 写入 policy_items 与 daily_signals（供每日机会分析使用）

设计原则：
    - 单源失败不影响其它来源；
    - 仅保存公开信息与原文链接；
    - 所有请求有超时与间隔，遵守站点基本礼貌；
    - 不引入 EcoPolicy-AI 的重依赖（bs4/lxml/jieba 等），只用标准库 + httpx。
"""
from __future__ import annotations

import html as html_lib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Callable
from urllib.parse import urljoin

import httpx

from daily.constants import CATEGORY_KEYS
from daily.store import BEIJING, insert_signal, today_beijing

log = logging.getLogger("goi.policy")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DATE_RE = re.compile(r"(20\d{2})\s*[-./年]\s*(\d{1,2})\s*[-./月]\s*(\d{1,2})\s*日?")
ANCHOR_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.S | re.I)
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
META_DESC_RE = re.compile(
    r"""<meta[^>]+name=["']description["'][^>]+content=["']([^"']+)["']""", re.I
)
CONTENT_MARK_RE = re.compile(
    r"""id=["']UCAP-CONTENT["']|class=["'][^"']*(?:pages_content|TRS_Editor|article-content|article_con|content_txt|zhengce_content|detail-content|zoom)[^"']*["']""",
    re.I,
)

DEADLINE_PATTERNS = [
    re.compile(
        r"(?:申报|报送|申请|受理|提交)[^。；\n]{0,40}?(?:截止|截至|至|到)[^。；\n]{0,12}?"
        r"(20\d{2}年\d{1,2}月\d{1,2}日|20\d{2}[-./]\d{1,2}[-./]\d{1,2})"
    ),
    re.compile(
        r"(?:截止时间|截止日期|申报截止|报送截止|受理截止)[^。；\n]{0,20}?"
        r"(20\d{2}年\d{1,2}月\d{1,2}日|20\d{2}[-./]\d{1,2}[-./]\d{1,2})"
    ),
]
AMOUNT_RE = re.compile(
    r"(?:补贴|补助|奖励|资助|贴息|资金|支持|给予)[^。；\n]{0,25}?"
    r"(\d+(?:\.\d+)?\s*(?:亿|万|千)?\s*元)"
)
EFFECTIVE_RE = re.compile(
    r"自\s*(20\d{2}年\d{1,2}月\d{1,2}日|20\d{2}[-./]\d{1,2}[-./]\d{1,2})\s*起(?:施行|实施|执行)"
)

FetchFunc = Callable[[str, float], str]


# ---------------------------------------------------------------------------
# 纯解析函数（离线可测）
# ---------------------------------------------------------------------------
def clean_text(value: str | None, limit: int | None = None) -> str:
    if not value:
        return ""
    s = html_lib.unescape(str(value))
    s = TAG_RE.sub(" ", s)
    s = html_lib.unescape(s)
    s = WS_RE.sub(" ", s).strip()
    if limit is not None:
        return s[:limit]
    return s


def normalize_date(value: str | None) -> str:
    if not value:
        return ""
    m = DATE_RE.search(str(value))
    if not m:
        return ""
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def derive_issuer(title: str, fallback: str) -> str:
    """从标题前缀尽量识别发文机关，失败时回退到来源名称。"""
    t = (title or "").strip()
    prefix = ""
    for sep in ("关于", "印发", "发布"):
        if sep in t:
            prefix = t.split(sep, 1)[0]
            break
    if not prefix and "等" in t and any(k in t for k in ("明确", "出台", "调整", "部署")):
        prefix = t.split("等", 1)[0]
    prefix = prefix.strip(" 、，,：:")
    if 2 <= len(prefix) <= 24 and " " not in prefix and prefix not in ("日前", "近日", "国务院常务会议"):
        return prefix
    if 2 <= len(prefix) <= 24 and prefix.startswith(("中共中央", "国务院", "财政部", "商务部", "发展改革")):
        return prefix
    return fallback


def classify_policy_type(title: str) -> str:
    t = title or ""
    if any(k in t for k in ("条例", "办法", "规定", "法典", "实施细则")):
        return "法规"
    if "公告" in t:
        return "公告"
    if "通知" in t:
        return "通知"
    if "意见" in t:
        return "意见"
    if any(k in t for k in ("方案", "规划", "计划")):
        return "方案规划"
    return "政策"


def parse_gov_zuixin_json(text: str) -> list[dict]:
    """解析中国政府网「最新政策」JSON：TITLE / URL / DOCRELPUBTIME。"""
    if not text:
        return []
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("data") or data.get("list") or []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = clean_text(item.get("TITLE") or item.get("title") or "")
        url = str(item.get("URL") or item.get("url") or "").strip()
        publish = normalize_date(
            item.get("DOCRELPUBTIME") or item.get("pubtimeStr") or item.get("date") or ""
        )
        if not title or not url or not publish:
            continue
        out.append({
            "title": title,
            "url": url,
            "date": publish,
            "summary": clean_text(item.get("SUB_TITLE") or item.get("summary") or ""),
        })
    return out


def parse_html_list(base_url: str, html: str) -> list[dict]:
    """从政府网站列表页提取带日期的政策链接（通用模式）。"""
    if not html:
        return []
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for m in ANCHOR_RE.finditer(html):
        attrs, inner = m.group(1), m.group(2)
        hm = HREF_RE.search(attrs)
        if not hm:
            continue
        href = hm.group(1).strip()
        if not href or href.startswith(("javascript:", "#", "mailto:")):
            continue
        title = clean_text(inner)
        if len(title) < 8:
            continue
        # 日期优先取链接之后的兄弟文本，再回退到链接之前，避免误用上一条的日期
        after = html[m.end(): m.end() + 180]
        before = html[max(0, m.start() - 120): m.start()]
        publish = normalize_date(after) or normalize_date(before)
        if not publish:
            continue
        abs_url = urljoin(base_url, href)
        if not abs_url.startswith(("http://", "https://")):
            continue
        key = (title, abs_url)
        if key in seen:
            continue
        seen.add(key)
        out.append({"title": title, "url": abs_url, "date": publish, "summary": ""})
    return out


def match_categories(title: str, categories: dict) -> list[tuple[str, int]]:
    """返回命中的分类及加权分（关键词越长权重越高）。"""
    t = title or ""
    scores: list[tuple[str, int]] = []
    for cat, keywords in (categories or {}).items():
        hit = [kw for kw in (keywords or []) if kw and kw in t]
        if hit:
            scores.append((cat, sum(len(kw) for kw in hit)))
    order = {k: i for i, k in enumerate(CATEGORY_KEYS)}
    scores.sort(key=lambda item: (-item[1], order.get(item[0], 99)))
    return scores


def is_excluded(title: str, exclude_keywords: list[str]) -> bool:
    return any(kw and kw in (title or "") for kw in (exclude_keywords or []))


def extract_deadline(text: str) -> str:
    for pat in DEADLINE_PATTERNS:
        m = pat.search(text or "")
        if m:
            return normalize_date(m.group(1))
    return ""


def extract_amount(text: str) -> str:
    m = AMOUNT_RE.search(text or "")
    if not m:
        return ""
    return WS_RE.sub("", m.group(1))


def extract_effective_date(text: str) -> str:
    m = EFFECTIVE_RE.search(text or "")
    return normalize_date(m.group(1)) if m else ""


def extract_main_text(html: str) -> str:
    """提取详情页正文纯文本；优先找常见正文容器。"""
    if not html:
        return ""
    raw = COMMENT_RE.sub(" ", html)
    raw = SCRIPT_STYLE_RE.sub(" ", raw)
    marker = CONTENT_MARK_RE.search(raw)
    if marker:
        tag_start = raw.rfind("<", 0, marker.start() + 1)
        segment = raw[max(0, tag_start): max(0, tag_start) + 80_000]
        text = clean_text(segment)
    else:
        paras = [
            clean_text(p)
            for p in re.findall(r"<p\b[^>]*>(.*?)</p>", raw, re.S | re.I)
        ]
        paras = [p for p in paras if len(p) >= 25]
        text = " ".join(paras) if paras else clean_text(raw)
    if len(text) < 20:
        m = META_DESC_RE.search(html)
        if m:
            text = clean_text(m.group(1))
    return text


def summarize_detail(html: str, title: str, max_len: int = 420) -> str:
    text = extract_main_text(html)
    if not text:
        return ""
    # 跳过正文开头重复出现的标题
    if title and text.startswith(title):
        text = text[len(title):].lstrip(" ：:，,")
    return text[:max_len]


# ---------------------------------------------------------------------------
# 抓取与入库
# ---------------------------------------------------------------------------
def default_fetch_text(url: str, timeout: float = 30.0) -> str:
    headers = {
        "User-Agent": UA,
        "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        resp = client.get(url)
        resp.raise_for_status()
        enc = resp.charset_encoding or "utf-8"
        try:
            return resp.content.decode(enc, errors="replace")
        except LookupError:
            return resp.content.decode("utf-8", errors="replace")


def _parse_source(source: dict, text: str) -> list[dict]:
    stype = source.get("type", "html_list")
    if stype == "gov_zuixin_json":
        return parse_gov_zuixin_json(text)
    return parse_html_list(source["url"], text)


def _parse_today(today: str | date | None) -> date:
    if isinstance(today, date):
        return today
    if today:
        try:
            return date.fromisoformat(str(today)[:10])
        except ValueError:
            pass
    return date.fromisoformat(today_beijing())


def save_policy(conn, item: dict) -> tuple[int | None, bool]:
    """写入 policy_items（按 URL 去重）。返回 (policy_id, is_new)。"""
    cur = conn.execute(
        """INSERT OR IGNORE INTO policy_items
           (url, title, issuer, source, source_id, policy_type, published_at,
            category, categories_json, summary, deadline, amount, effective_date,
            raw_json, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            item["url"], item["title"], item.get("issuer", ""), item.get("source", ""),
            item.get("source_id", ""), item.get("policy_type", ""), item.get("published_at", ""),
            item.get("category", ""), json.dumps(item.get("categories") or [], ensure_ascii=False),
            item.get("summary", ""), item.get("deadline", ""), item.get("amount", ""),
            item.get("effective_date", ""), json.dumps(item.get("raw") or {}, ensure_ascii=False),
            datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    is_new = cur.rowcount > 0
    if is_new:
        policy_id = cur.lastrowid
    else:
        row = conn.execute("SELECT id FROM policy_items WHERE url = ?", (item["url"],)).fetchone()
        policy_id = row["id"] if row else None
    return policy_id, is_new


def _signal_summary(item: dict) -> str:
    parts = [f"[{item.get('doc_kind', '政策')}] 发文:{item.get('issuer', '')} | 发布:{item.get('published_at', '')} | 类型:{item.get('policy_type', '')}"]
    if item.get("deadline"):
        parts.append(f"申报截止:{item['deadline']}")
    if item.get("effective_date"):
        parts.append(f"施行:{item['effective_date']}")
    if item.get("amount"):
        parts.append(f"金额:{item['amount']}")
    summary = (item.get("summary") or "").strip()
    if summary:
        parts.append(summary)
    return " | ".join(parts)[:1200]


def collect_policies(conn, cfg: dict, *, fetch_text_fn: FetchFunc | None = None,
                     today: str | date | None = None) -> dict:
    """采集政策列表并写入 policy_items / daily_signals。"""
    if not cfg or not cfg.get("enabled", True):
        return {"enabled": False, "saved": 0, "new_policies": 0, "sources": {}}
    if os.environ.get("GOI_POLICY_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return {"enabled": False, "saved": 0, "new_policies": 0, "sources": {}}

    fetch_cfg = cfg.get("fetch", {}) or {}
    timeout = float(fetch_cfg.get("timeout_seconds", 40))
    detail_timeout = float(fetch_cfg.get("detail_timeout_seconds", 25))
    delay = float(fetch_cfg.get("delay_seconds", 0.5))
    max_age_days = int(fetch_cfg.get("max_age_days", 30))
    max_total = int(fetch_cfg.get("max_policies_per_run", 18))
    fetch_detail = bool(fetch_cfg.get("fetch_detail", True))
    categories = cfg.get("categories", {}) or {}
    excludes = cfg.get("exclude_keywords", []) or []
    title_must = cfg.get("title_include_keywords", []) or []

    day = _parse_today(today)
    cutoff = day - timedelta(days=max_age_days)
    fetch_text = fetch_text_fn or default_fetch_text

    stats: dict = {"enabled": True, "saved": 0, "new_policies": 0, "signals": 0, "sources": {}, "errors": []}
    candidates: list[dict] = []
    seen_urls: set[str] = set()

    for source in cfg.get("sources", []) or []:
        sid = source.get("id", "policy")
        sname = source.get("name", sid)
        src_stat = {"fetched": 0, "matched": 0, "saved": 0, "error": ""}
        stats["sources"][sid] = src_stat
        if not source.get("enabled", True):
            continue
        try:
            text = fetch_text(source["url"], timeout)
            items = _parse_source(source, text)
        except Exception as exc:  # noqa: BLE001
            log.warning("policy source %s failed: %s", sid, exc)
            src_stat["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            stats["errors"].append(sid)
            continue
        src_stat["fetched"] = len(items)
        limit = int(source.get("limit", 40))
        for item in sorted(items, key=lambda x: x.get("date", ""), reverse=True)[:limit]:
            pub = normalize_date(item.get("date"))
            if not pub:
                continue
            try:
                pub_day = date.fromisoformat(pub)
            except ValueError:
                continue
            if pub_day < cutoff or pub_day > day + timedelta(days=1):
                continue
            title = clean_text(item.get("title"))
            if not title or len(title) < 8:
                continue
            if is_excluded(title, excludes):
                continue
            if title_must and not any(kw in title for kw in title_must):
                continue
            matched = match_categories(title, categories)
            if not matched:
                continue
            url = item.get("url", "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            # 滚动政策库：已入库的政策不再重复抓详情，把每日配额留给未入库的政策
            if conn.execute("SELECT 1 FROM policy_items WHERE url = ? LIMIT 1", (url,)).fetchone():
                continue
            src_stat["matched"] += 1
            candidates.append({
                "title": title,
                "url": url,
                "published_at": pub,
                "summary": clean_text(item.get("summary") or ""),
                "categories": matched,
                "category": matched[0][0],
                "source": sname,
                "source_id": sid,
                "doc_kind": source.get("doc_kind", "政策"),
                "_src_stat": src_stat,
            })

    if fetch_text_fn is None:
        candidates.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    else:
        candidates.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    selected = candidates[:max_total]

    for cand in selected:
        src_stat = cand.pop("_src_stat", None)
        detail_text = ""
        if fetch_detail:
            try:
                if delay:
                    time.sleep(delay)
                detail_html = fetch_text(cand["url"], detail_timeout)
                detail_text = extract_main_text(detail_html)
                cand["summary"] = summarize_detail(detail_html, cand["title"]) or cand["summary"]
            except Exception as exc:  # noqa: BLE001
                log.info("policy detail failed %s: %s", cand["url"], exc)
                stats["errors"].append(f"detail:{cand['source_id']}")
        full_text = " ".join([cand["title"], cand.get("summary", ""), detail_text])
        cand["deadline"] = extract_deadline(full_text)
        cand["amount"] = extract_amount(full_text)
        cand["effective_date"] = extract_effective_date(full_text)
        cand["policy_type"] = classify_policy_type(cand["title"])
        cand["issuer"] = derive_issuer(cand["title"], cand["source"])
        cand["categories"] = [c for c, _ in cand["categories"]]
        cand["raw"] = {"source_id": cand["source_id"], "matched_category": cand["category"]}

        _, is_new = save_policy(conn, cand)
        if is_new:
            stats["new_policies"] += 1
        added = insert_signal(
            conn,
            source=f"policy:{cand['source']}",
            title=cand["title"],
            url=cand["url"],
            summary=_signal_summary(cand),
            published_at=cand["published_at"],
            category_hint=cand["category"],
            external_id=cand["url"][:200],
        )
        if added:
            stats["signals"] += 1
            stats["saved"] += 1
            if src_stat is not None:
                src_stat["saved"] += 1

    conn.commit()
    return stats
