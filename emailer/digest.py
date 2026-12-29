"""把每日一期机会整理成可粘贴到 MailerLite 的邮件内容。

输出：
    dist/email/<issue_date>/index.html  —— 可预览 + 一键复制纯文本正文
    dist/email/<issue_date>/plain.txt   —— 主题/预览文本/纯文本正文
    dist/email/index.html               —— 往期邮件预览列表

设计：
    - 不调用任何付费 API，不新增 LLM 调用，只复用已写入数据库的当日内容；
    - 选 5 条各分类最高分 + 额外 1 条最高分（共最多 6 条），保证五条线都出现；
    - 所有站内链接带 UTM，方便 GA4 复盘；
    - 预览页加 noindex，并让 robots.txt 排除 /email/，不影响 SEO。
"""
from __future__ import annotations

import html
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from daily.constants import CATEGORY_BY_KEY, CATEGORIES
from daily.store import today_beijing


def _loads(value, default):
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _cn_date(issue_date: str) -> str:
    try:
        d = datetime.strptime(issue_date, "%Y-%m-%d")
        return f"{d.month}月{d.day}日"
    except ValueError:
        return issue_date


def select_highlights(opps: list[dict], limit: int = 6) -> list[dict]:
    """每个分类先选最高分 1 条，再按分数补齐；最后按编号排序输出。"""
    ordered = sorted(
        opps,
        key=lambda o: (-int(o.get("rating") or 0), str(o.get("code") or "")),
    )
    selected: list[dict] = []
    seen_cats: set[str] = set()
    for opp in ordered:
        cat = opp.get("category") or ""
        if cat in seen_cats:
            continue
        selected.append(opp)
        seen_cats.add(cat)
    chosen_codes = {opp.get("code") for opp in selected}
    for opp in ordered:
        if len(selected) >= limit:
            break
        if opp.get("code") not in chosen_codes:
            selected.append(opp)
            chosen_codes.add(opp.get("code"))
    selected = selected[:limit]
    selected.sort(key=lambda o: str(o.get("code") or ""))
    return selected


def _get_issue(conn: sqlite3.Connection, issue_date: str) -> dict | None:
    issue = conn.execute(
        "SELECT * FROM daily_issues WHERE issue_date = ?", (issue_date,)
    ).fetchone()
    if not issue:
        return None
    rows = conn.execute(
        "SELECT * FROM daily_opportunities WHERE issue_date = ? ORDER BY code",
        (issue_date,),
    ).fetchall()
    return {"issue": dict(issue), "opps": [dict(r) for r in rows]}


def _clean(text: str, limit: int) -> str:
    s = " ".join((text or "").split())
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip("，。；、,.; ") + "…"


def build_digest(conn: sqlite3.Connection, site_cfg: dict, issue_date: str | None = None) -> dict | None:
    if not issue_date:
        row = conn.execute("SELECT MAX(issue_date) AS d FROM daily_issues").fetchone()
        issue_date = row["d"] if row and row["d"] else None
    if not issue_date:
        return None
    data = _get_issue(conn, issue_date)
    if not data:
        return None
    issue = data["issue"]
    opps = data["opps"]
    if not opps:
        return None
    base_url = (site_cfg.get("base_url") or "").rstrip("/")
    site_name = site_cfg.get("name") or "机会信号"
    campaigns = f"issue-{issue_date.replace('-', '')}"
    highlights = select_highlights(opps, limit=6)
    lead = max(highlights, key=lambda o: (int(o.get("rating") or 0), -len(str(o.get("code") or ""))))
    subject = f"{site_name} · {_cn_date(issue_date)}｜{_clean(lead.get('title') or '', 26)}"
    labels = []
    for opp in highlights:
        topics = _loads(opp.get("topics_json"), [])
        names = [t.get("name") for t in topics if isinstance(t, dict) and t.get("name")]
        tag = next((n for n in names if n != "政策"), "")
        if not tag:
            cat = CATEGORY_BY_KEY.get(opp.get("category") or "", {})
            tag = cat.get("short") or opp.get("category") or ""
        labels.append(tag)
    preheader = f"{_cn_date(issue_date)}精选：" + "、".join(t for t in labels if t)

    items = []
    for opp in highlights:
        code = str(opp.get("code") or "")
        slug = f"{issue_date}-{code.lower()}"
        url = f"{base_url}/opportunities/{slug}/?utm_source=newsletter&utm_medium=email&utm_campaign={campaigns}"
        cat = CATEGORY_BY_KEY.get(opp.get("category") or "", {})
        items.append({
            "code": code,
            "category": cat.get("short") or cat.get("name") or opp.get("category") or "",
            "title": _clean(opp.get("title") or "", 90),
            "why_now": _clean(opp.get("why_now") or "", 150),
            "monetization": _clean(opp.get("monetization") or "", 150),
            "rating": int(opp.get("rating") or 0),
            "url": url,
        })
    issue_url = f"{base_url}/issues/{issue_date}/?utm_source=newsletter&utm_medium=email&utm_campaign={campaigns}"

    # ---- 纯文本正文 ----
    text_lines = [
        f"{site_name} · 每日机会简报",
        f"{issue_date} · 第 {issue.get('issue_no')} 期",
        "",
        f"今天从 {len(opps)} 条机会里挑出 {len(items)} 条最值得先看的：",
        "",
    ]
    for i, it in enumerate(items, 1):
        text_lines.append(f"{i}. [{it['code']} · {it['category']}] {it['title']}")
        if it["why_now"]:
            text_lines.append(f"   为什么现在：{it['why_now']}")
        if it["monetization"]:
            text_lines.append(f"   可以怎么做：{it['monetization']}")
        text_lines.append(f"   查看详情：{it['url']}")
        text_lines.append("")
    text_lines += [
        f"查看本期全部 {len(opps)} 条机会：{issue_url}",
        "",
        "——",
        f"{site_name}：每天整理值得动手的副业、产品与开发机会。",
    ]
    plain_body = "\n".join(text_lines)

    # ---- HTML 正文（复制到 Beehiiv 时会保留富文本结构） ----
    esc = html.escape
    cards = []
    for it in items:
        cards.append(
            f"""<div style="margin:0 0 22px;padding:0 0 18px;border-bottom:1px solid #d8d0c0;">
  <div style="font-size:12px;letter-spacing:.08em;color:#8a6a3a;margin-bottom:6px;">{esc(it['code'])} · {esc(it['category'])} · ★{it['rating']}</div>
  <h3 style="margin:0 0 8px;font-size:20px;line-height:1.35;color:#1c1a17;">{esc(it['title'])}</h3>
  <p style="margin:0 0 6px;font-size:15px;line-height:1.65;color:#4a443b;"><strong>为什么现在：</strong>{esc(it['why_now'])}</p>
  <p style="margin:0 0 10px;font-size:15px;line-height:1.65;color:#4a443b;"><strong>可以怎么做：</strong>{esc(it['monetization'])}</p>
  <p style="margin:0;"><a href="{esc(it['url'])}" style="color:#8a2c1f;font-weight:600;text-decoration:underline;">查看详情 →</a></p>
</div>"""
        )
    html_body = f"""<div style="max-width:640px;margin:0 auto;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;color:#1c1a17;">
  <p style="margin:0 0 4px;font-size:12px;letter-spacing:.14em;color:#8a6a3a;">{esc(site_name)} · 每日机会简报</p>
  <h2 style="margin:0 0 6px;font-size:24px;line-height:1.3;color:#1c1a17;">{esc(_cn_date(issue_date))}：今天值得先看的 {len(items)} 条机会</h2>
  <p style="margin:0 0 18px;font-size:14px;color:#6b6255;">{esc(preheader)}</p>
  <p style="margin:0 0 22px;font-size:15px;line-height:1.7;color:#2f2b25;">今天从 {len(opps)} 条机会里挑出 {len(items)} 条最值得先看的，完整 {len(opps)} 条请看<a href="{esc(issue_url)}" style="color:#8a2c1f;">本期全部机会</a>。</p>
  {''.join(cards)}
  <p style="margin:18px 0 8px;font-size:14px;line-height:1.7;color:#2f2b25;"><a href="{esc(issue_url)}" style="color:#8a2c1f;font-weight:600;">查看本期全部 {len(opps)} 条机会 →</a></p>
  <p style="margin:0;font-size:12px;line-height:1.7;color:#8a8275;">{esc(site_name)}：每天整理值得动手的副业、产品与开发机会。</p>
</div>"""

    return {
        "issue_date": issue_date,
        "issue_no": issue.get("issue_no"),
        "subject": subject,
        "preheader": preheader,
        "plain_body": plain_body,
        "html_body": html_body,
        "issue_url": issue_url,
        "count": len(items),
        "total": len(opps),
        "campaign": campaigns,
        "items": items,
    }


def _preview_page(digest: dict, site_name: str) -> str:
    esc = html.escape
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>邮件预览 · {esc(digest['issue_date'])} · {esc(site_name)}</title>
<style>
  body{{margin:0;background:#f6f1e8;color:#1c1a17;font-family:Georgia,'Songti SC','SimSun',serif;}}
  .bar{{max-width:820px;margin:0 auto;padding:22px 18px 0;}}
  .bar a{{color:#8a2c1f;}}
  .tip{{max-width:820px;margin:14px auto 0;padding:14px 18px;background:#fffdf7;border:1px solid #d8d0c0;font:14px/1.7 -apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;color:#4a443b;}}
  .tip strong{{color:#1c1a17;}}
  .tip button{{margin-top:8px;padding:8px 14px;border:1px solid #8a2c1f;background:#8a2c1f;color:#fff;border-radius:2px;font-size:14px;cursor:pointer;}}
  .tip .meta-line{{margin:6px 0;padding:8px 10px;background:#f6f1e8;border-left:3px solid #b08a4a;font-size:13px;word-break:break-all;}}
  .sheet{{max-width:820px;margin:16px auto 40px;padding:28px 22px;background:#fffdf7;border:1px solid #d8d0c0;}}
  .sheet h2{{margin:0;}}
  @media (max-width:640px){{.sheet{{padding:20px 16px;}}}}
</style>
</head>
<body>
<div class="bar"><a href="/email/">← 往期邮件预览</a> · <a href="/">返回 {esc(site_name)}</a></div>
<div class="tip">
  <p style="margin:0 0 6px;"><strong>MailerLite 免费版手动发送用法：</strong>复制下方「邮件主题」和「预览文本」填到 MailerLite 邮件对应输入框；再复制正文（可直接全选下方邮件正文区域复制，或用纯文本按钮）。发送前请核对标题与链接。</p>
  <div class="meta-line"><strong>邮件主题：</strong>{esc(digest['subject'])}</div>
  <div class="meta-line"><strong>预览文本：</strong>{esc(digest['preheader'])}</div>
  <button type="button" id="copy-plain">复制纯文本正文</button>
  <span id="copy-state" style="margin-left:8px;font-size:13px;color:#6b6255;"></span>
</div>
<div class="sheet" id="email-body">
{digest['html_body']}
</div>
<pre id="plain-source" hidden>{esc(digest['plain_body'])}</pre>
<script>
document.getElementById('copy-plain').addEventListener('click', async function () {{
  var text = document.getElementById('plain-source').textContent || '';
  var state = document.getElementById('copy-state');
  try {{
    await navigator.clipboard.writeText(text);
    state.textContent = '已复制纯文本正文';
    this.textContent = '已复制';
  }} catch (err) {{
    state.textContent = '复制失败，请手动选择预览页正文复制';
  }}
}});
</script>
</body>
</html>
"""


def _index_page(conn: sqlite3.Connection, site_name: str, base_path: str) -> str:
    esc = html.escape
    rows = conn.execute(
        "SELECT issue_date, issue_no FROM daily_issues ORDER BY issue_date DESC"
    ).fetchall()
    items = []
    for row in rows:
        d = row["issue_date"]
        items.append(
            f'<li style="margin:8px 0;"><a href="{esc(base_path)}/email/{esc(d)}/" style="color:#8a2c1f;font-size:17px;">{esc(d)} · 第 {row["issue_no"]} 期</a></li>'
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>邮件预览列表 · {esc(site_name)}</title>
<style>body{{margin:0;background:#f6f1e8;color:#1c1a17;font-family:Georgia,'Songti SC','SimSun',serif;}} .wrap{{max-width:760px;margin:0 auto;padding:28px 18px 48px;}} .card{{background:#fffdf7;border:1px solid #d8d0c0;padding:22px 24px;}} a{{color:#8a2c1f;}} ul{{padding-left:20px;}}</style>
</head>
<body><div class="wrap">
<p><a href="{esc(base_path)}/">← 返回 {esc(site_name)}</a></p>
<h1 style="font-size:28px;margin:16px 0 6px;">邮件预览</h1>
<p style="color:#6b6255;font-size:14px;margin:0 0 18px;">每日邮件文案由 GOI 自动生成，供复制到 MailerLite 手动发送。此页面不参与搜索收录。</p>
<div class="card"><ul>{''.join(items) or '<li>暂无邮件预览</li>'}</ul></div>
</div></body></html>"""


def build_email_preview(
    conn: sqlite3.Connection,
    site_cfg: dict,
    issue_date: str | None = None,
    out_dir: str | Path = "dist",
) -> dict:
    """生成邮件预览页和纯文本文件，返回摘要。"""
    site_name = site_cfg.get("name") or "机会信号"
    base_url = (site_cfg.get("base_url") or "").rstrip("/")
    from urllib.parse import urlparse

    base_path = urlparse(base_url).path.rstrip("/")
    out_root = Path(out_dir)
    digest = build_digest(conn, site_cfg, issue_date=issue_date)
    if not digest:
        return {"ok": False, "error": "没有找到可用的期号内容"}
    target = out_root / "email" / digest["issue_date"]
    target.mkdir(parents=True, exist_ok=True)
    (target / "index.html").write_text(_preview_page(digest, site_name), encoding="utf-8")
    plain_txt = (
        f"邮件主题：{digest['subject']}\n"
        f"预览文本：{digest['preheader']}\n"
        f"----\n{digest['plain_body']}\n"
    )
    (target / "plain.txt").write_text(plain_txt, encoding="utf-8")
    (out_root / "email").mkdir(parents=True, exist_ok=True)
    (out_root / "email" / "index.html").write_text(
        _index_page(conn, site_name, base_path), encoding="utf-8"
    )
    return {
        "ok": True,
        "issue_date": digest["issue_date"],
        "issue_no": digest["issue_no"],
        "subject": digest["subject"],
        "count": digest["count"],
        "total": digest["total"],
        "preview_url": f"{base_url}/email/{digest['issue_date']}/",
        "output": str(target),
    }
