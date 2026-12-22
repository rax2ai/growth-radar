"""每日机会雷达静态站测试（V0.5）。全部离线：临时库造数据 → 渲染到临时目录。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import xml.etree.ElementTree as ET

from daily.store import save_issue, today_beijing
from sitegen.generator import SiteGenerator, sparkline_svg


def _opp(code, category, title, **kw):
    o = {
        "category": category, "code": code, "title": title, "rating": 4,
        "trigger_date": "2026-12-21",
        "why_now": "12 月 20 日发布新政策，窗口打开",
        "demand_evidence": "当日 195 票（未验证）",
        "supply_layer": "开源供给少",
        "target_audience": "独立开发者",
        "monetization": "做套壳部署服务",
        "risks": "注意许可证",
        "sources": [{"name": "producthunt", "url": "https://example.com/a", "title": "src"}],
        "topics": ["AI 工具"],
        "analysis_method": "llm",
    }
    o.update(kw)
    return o


def _seed_daily(repo):
    save_issue(repo.conn, "2026-12-21", [
        _opp("A1", "selection", "TikTok Shop 新招商政策：个人店零佣金 ⭐"),
        _opp("C1", "software", "ZizkaDB 上线 Product Hunt：Agent 审计数据库 <script>alert(1)</script>",
             topics=["AI 工具", "合规"]),
        _opp("E1", "dev", "bob 两天冲上 2,365 星：零依赖 3D 引擎"),
    ])
    # 40 天前的一期，用于复盘账本
    save_issue(repo.conn, "2025-11-01", [
        _opp("C1", "software", "旧机会：40 天前发布的工具"),
    ])


def _seed_radar(repo):
    repo.upsert_radar_repo({
        "full_name": "acme/pdf-wizard", "url": "https://github.com/acme/pdf-wizard",
        "description": "PDF to data", "language": "Python", "stars": 500})
    repo.radar_snapshot("acme/pdf-wizard", 500, 10, 2) if hasattr(repo, "radar_snapshot") else None


def _cfg(base_url="https://radar.example.com"):
    return {"site": {"name": "Test Radar", "tagline": "test tagline",
                     "description": "test desc", "base_url": base_url},
            "subscribe": {"embed_html": ""}}


def test_sparkline_edge_cases():
    assert sparkline_svg([]) == "" and sparkline_svg([5]) == ""
    svg = sparkline_svg([100, 100, 100])
    assert "polyline" in svg


def test_build_daily_site_pages_and_escaping(repo, tmp_path):
    _seed_daily(repo)
    out = tmp_path / "dist"
    result = SiteGenerator(repo, _cfg()).build(out)

    expected = [
        "index.html", "issues/index.html", "issues/2026-12-21/index.html",
        "opportunities/2026-12-21-c1/index.html",
        "opportunities/2026-12-21-a1/index.html",
        "categories/selection/index.html", "categories/software/index.html",
        "categories/creator/index.html", "categories/side_hustle/index.html",
        "categories/dev/index.html",
        "topics/index.html", "topics/t-ec5244e4/index.html",
        "reviews/index.html", "about/index.html", "privacy/index.html",
        "rss.xml", "sitemap.xml", "robots.txt", "assets/style.css", "favicon.svg",
    ]
    for rel in expected:
        if rel.startswith("topics/t-"):
            # 中文专题 slug 为 t-<hash>，只要存在任一专题页即可
            assert any((out / "topics").glob("t-*/index.html")), "缺少专题页"
            continue
        assert (out / rel).is_file(), f"缺少 {rel}"
    assert result["issues"] == 2 and result["opportunities"] == 4

    # XSS：AI 生成标题必须转义
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    detail = (out / "opportunities/2026-12-21-c1/index.html").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in detail
    assert "为什么现在火" in detail and "赚钱切入点" in detail

    # RSS / sitemap 合法 XML
    ET.parse(out / "rss.xml")
    sitemap = ET.parse(out / "sitemap.xml")
    urls = [e.text for e in sitemap.getroot().iter() if e.tag.endswith("loc")]
    assert "https://radar.example.com/" in urls
    assert "https://radar.example.com/opportunities/2026-12-21-c1/" in urls
    assert "https://radar.example.com/sitemap.xml" in (out / "robots.txt").read_text()

    # 复盘账本：40 天前的机会进入待复盘列表
    reviews = (out / "reviews/index.html").read_text(encoding="utf-8")
    assert "旧机会：40 天前发布的工具" in reviews and "待复盘" in reviews

    # 首页包含五条线导航与统计
    assert "GOI" not in html  # 站点名来自测试配置
    assert "Test Radar" in html and "第 1 期" in html or "第 2 期" in html or "期" in html


def test_subpath_base_url_links(repo, tmp_path):
    """GitHub Pages 项目站（/growth-radar/ 子路径）下内链必须带前缀。"""
    _seed_daily(repo)
    out = tmp_path / "dist"
    SiteGenerator(repo, _cfg("https://rax2ai.github.io/growth-radar")).build(out)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="/growth-radar/assets/style.css?v=' in html
    assert 'href="/growth-radar/rss.xml"' in html
    assert 'href="/growth-radar/opportunities/2026-12-21-c1/"' in html
    assert 'href="/growth-radar/issues/2026-12-21/"' in html
    assert 'href="/repos/' not in html


def test_subscribe_embed_rendered_raw(repo, tmp_path):
    _seed_daily(repo)
    cfg = _cfg()
    cfg["subscribe"]["embed_html"] = '<form action="https://beehiiv.com/x"><input></form>'
    out = tmp_path / "dist"
    SiteGenerator(repo, cfg).build(out)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert '<form action="https://beehiiv.com/x">' in html


def test_excluded_radar_repo_never_published(repo, tmp_path):
    repo.upsert_radar_repo({
        "full_name": "acme/pdf-wizard", "url": "https://github.com/acme/pdf-wizard",
        "description": "PDF to data", "language": "Python", "stars": 500})
    repo.upsert_radar_repo({
        "full_name": "corp/big-framework", "url": "https://github.com/corp/big-framework",
        "language": "Java", "stars": 90000})
    repo.add_radar_exclusion("corp/big-framework", "噪音")
    out = tmp_path / "dist"
    result = SiteGenerator(repo, _cfg()).build(out)
    assert (out / "repos" / "acme" / "pdf-wizard" / "index.html").is_file()
    assert not (out / "repos" / "corp" / "big-framework" / "index.html").exists()
    assert result["repo_pages"] == 1
