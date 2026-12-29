"""邮件预览生成测试（MailerLite 手动发送用）。"""
from daily.store import save_issue
from emailer.digest import build_digest, build_email_preview, select_highlights


def _opp(cat, code, title, rating, topics=None):
    return {
        "category": cat,
        "code": code,
        "title": title,
        "rating": rating,
        "trigger_date": "2026-12-28",
        "why_now": f"{title} 的触发背景",
        "demand_evidence": "线索证据",
        "supply_layer": "供给空档",
        "target_audience": "目标读者",
        "monetization": f"{title} 的落地玩法",
        "risks": "风险提示",
        "sources": [{"name": "policy:财政部", "url": "https://example.com/a", "title": "来源"}],
        "topics": topics or ["测试主题"],
        "analysis_method": "llm",
    }


def test_select_highlights_covers_all_categories():
    opps = [
        {"category": "selection", "code": "A1", "rating": 3},
        {"category": "selection", "code": "A2", "rating": 5},
        {"category": "creator", "code": "B1", "rating": 4},
        {"category": "software", "code": "C1", "rating": 4},
        {"category": "software", "code": "C2", "rating": 4},
        {"category": "side_hustle", "code": "D1", "rating": 5},
        {"category": "dev", "code": "E1", "rating": 3},
    ]
    picked = select_highlights(opps, limit=6)
    codes = [o["code"] for o in picked]
    assert codes == sorted(codes)
    assert {"A2", "B1", "D1", "E1"} <= set(codes)
    assert len(picked) == 6
    assert any(c.startswith("C") for c in codes)


def test_build_email_preview(repo, tmp_path):
    opps = [
        _opp("selection", "A1", "跨境选品政策机会", 4, ["政策", "跨境"]),
        _opp("creator", "B1", "播客创作者扶持", 4, ["播客"]),
        _opp("software", "C1", "AI 编程工具评测", 5, ["AI编程"]),
        _opp("side_hustle", "D1", "元旦春节短工窗口", 5, ["政策", "节日用工"]),
        _opp("dev", "E1", "独立开发者存证工具", 3, ["知识产权"]),
    ]
    save_issue(repo.conn, "2026-12-28", opps, "2026-12-25 00:00", "2026-12-28 09:00")
    site_cfg = {"name": "机会信号", "base_url": "https://goi.giay.top"}
    digest = build_digest(repo.conn, site_cfg, "2026-12-28")
    assert digest["count"] == 5
    assert "12月28日" in digest["subject"]
    assert "utm_source=newsletter" in digest["plain_body"]
    assert "https://goi.giay.top/issues/2026-12-28/" in digest["issue_url"]
    assert "2026-12-28-a1" in digest["html_body"] or "opportunities/2026-12-28-a1/" in digest["html_body"]

    result = build_email_preview(repo.conn, site_cfg, issue_date="2026-12-28", out_dir=tmp_path)
    assert result["ok"] is True
    assert result["count"] == 5
    preview = (tmp_path / "email" / "2026-12-28" / "index.html").read_text(encoding="utf-8")
    assert "noindex,nofollow" in preview
    assert "邮件主题" in preview
    assert "复制纯文本正文" in preview
    plain = (tmp_path / "email" / "2026-12-28" / "plain.txt").read_text(encoding="utf-8")
    assert "邮件主题：" in plain
    assert (tmp_path / "email" / "index.html").is_file()
