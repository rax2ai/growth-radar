"""每日机会简报静态站测试（V0.5）。全部离线：临时库造数据 → 渲染到临时目录。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import xml.etree.ElementTree as ET

from daily.store import save_issue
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
    # 40 天前的一期，用于回看账本
    save_issue(repo.conn, "2025-11-01", [
        _opp("C1", "software", "旧机会：40 天前发布的工具"),
    ])


def _cfg(base_url="https://radar.example.com"):
    return {"site": {"name": "Test Radar", "tagline": "test tagline",
                     "description": "test desc", "base_url": base_url}}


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
        "topics/index.html",
        "reviews/index.html", "about/index.html", "privacy/index.html",
        "subscribe/index.html",
        "sitemap.xml", "robots.txt", "assets/style.css", "favicon.svg",
    ]
    for rel in expected:
        assert (out / rel).is_file(), f"缺少 {rel}"
    assert any((out / "topics").glob("*/index.html")), "缺少主题页"
    assert result["issues"] == 2 and result["opportunities"] == 4

    # XSS：AI 生成标题必须转义
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    detail = (out / "opportunities/2026-12-21-c1/index.html").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in detail
    assert "触发背景" in detail and "可落地玩法" in detail
    # 首页/机会详情页的订阅 CTA 必须反映“已上线”，不能残留旧占位文案
    for page in (html, detail):
        assert "邮件订阅已上线" in page
        assert "即将上线" not in page
        assert "暂未开放" not in page

    # sitemap 合法 XML，robots 指向 sitemap
    sitemap = ET.parse(out / "sitemap.xml")
    urls = [e.text for e in sitemap.getroot().iter() if e.tag.endswith("loc")]
    assert "https://radar.example.com/" in urls
    assert "https://radar.example.com/opportunities/2026-12-21-c1/" in urls
    assert "https://radar.example.com/sitemap.xml" in (out / "robots.txt").read_text()

    # 回看账本：40 天前的机会进入待回看列表
    reviews = (out / "reviews/index.html").read_text(encoding="utf-8")
    assert "旧机会：40 天前发布的工具" in reviews and "待回看" in reviews

    # 不提供 RSS、不泄露源码链接、不展示数据源清单
    about = (out / "about/index.html").read_text(encoding="utf-8")
    for page in (html, about, detail):
        assert "rss.xml" not in page.lower() and "RSS" not in page
        assert "github.com/rax2ai/growth-radar" not in page
        assert "源码" not in page
    for leaked in ("Product Hunt", "Hacker News", "Google News", "少数派", "爱范儿", "钛媒体", "Lobsters"):
        assert leaked not in about, f"方法说明泄露数据源：{leaked}"
    assert not (out / "rss.xml").exists()
    sub = (out / "subscribe/index.html").read_text(encoding="utf-8")
    assert "邮件订阅" in sub and "即将上线" not in sub
    assert 'data-form="0lQRS0"' in sub
    assert "assets.mailerlite.com/js/universal.js" in sub
    assert "docs.google.com/forms" not in sub
    assert "MailerLite" not in sub
    privacy = (out / "privacy/index.html").read_text(encoding="utf-8")
    assert "MailerLite" in privacy
    assert "Google 表单" not in privacy


def test_subpath_base_url_links(repo, tmp_path):
    """GitHub Pages 项目站（/growth-radar/ 子路径）下内链必须带前缀。"""
    _seed_daily(repo)
    out = tmp_path / "dist"
    SiteGenerator(repo, _cfg("https://rax2ai.github.io/growth-radar")).build(out)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="/growth-radar/assets/style.css?v=' in html
    assert 'href="/growth-radar/subscribe/"' in html
    assert 'href="/growth-radar/opportunities/2026-12-21-c1/"' in html
    assert 'href="/growth-radar/issues/2026-12-21/"' in html
    assert 'href="/repos/' not in html


def test_long_source_url_shows_domain_not_raw_url(repo, tmp_path):
    long_url = "https://news.google.com/rss/articles/" + "A" * 180 + "?oc=5"
    save_issue(repo.conn, "2026-12-20", [
        _opp("A1", "selection", "长链接展示测试",
             sources=[{"name": "gnews_selection", "url": long_url, "title": "测试来源"}]),
    ])
    out = tmp_path / "dist"
    SiteGenerator(repo, _cfg()).build(out)
    detail = (out / "opportunities/2026-12-20-a1/index.html").read_text(encoding="utf-8")
    assert 'class="source-link"' in detail
    assert ">news.google.com<span>" in detail
    assert long_url in detail  # 仅存在于 href 属性
    assert f">{long_url}<" not in detail  # 不直接展示原始长 URL
    assert ">news.google.com / rss" not in detail


def test_projects_page_shows_github_analysis(repo, tmp_path):
    _seed_daily(repo)
    repo.upsert_radar_repo({
        "full_name": "acme/pdf-wizard", "url": "https://github.com/acme/pdf-wizard",
        "description": "PDF to data", "language": "Python", "stars": 5200,
        "topics": ["pdf", "ai"]})
    repo.insert_radar_snapshot("acme/pdf-wizard", 5200, 100, 5)
    repo.insert_radar_insight({
        "full_name": "acme/pdf-wizard", "week": "2026-W51", "stars": 5200,
        "weekly_growth": None, "problem_solved": "把 PDF 转成结构化数据",
        "why_now": "文档自动化需求上升", "transferable_form": "可做托管 API",
        "blind_spots": "中文扫描件识别弱", "feasibility_for_solo": "单人两周可出 MVP",
        "verdict": "build_adjacent", "inspiration": "做一个面向财务团队的票据提取服务",
        "analysis_method": "llm"})
    out = tmp_path / "dist"
    result = SiteGenerator(repo, _cfg()).build(out)
    projects_html = (out / "projects/index.html").read_text(encoding="utf-8")
    assert "开源项目灵感" in projects_html
    assert "GitHub 项目分析" not in projects_html
    assert "acme/pdf-wizard" in projects_html
    assert "值得做周边" in projects_html
    assert "做一个面向财务团队的票据提取服务" in projects_html
    assert 'class="project-row"' in projects_html
    home = (out / "index.html").read_text(encoding="utf-8")
    # 首页的项目灵感放在「独立开发」主题内部作为延伸阅读，不再作为独立分类区块
    assert "开源项目灵感" in home and "acme/pdf-wizard" in home
    assert "GitHub 项目分析" not in home
    assert 'class="card card-dev project-card"' in home
    assert 'class="subhead"' in home
    detail = (out / "repos/acme/pdf-wizard/index.html").read_text(encoding="utf-8")
    assert "形态可迁移点" in detail and "单人可行性" in detail
    assert "开源项目灵感" in detail
    assert result["repo_pages"] == 1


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
