"""静态站点生成器测试（V0.4）。全部离线：临时库造数据 → 渲染到临时目录。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import xml.etree.ElementTree as ET

from radar.analyzer import current_week
from sitegen.generator import SiteGenerator, sparkline_svg


def _seed(repo):
    repo.upsert_radar_repo({
        "full_name": "acme/pdf-wizard", "url": "https://github.com/acme/pdf-wizard",
        "description": "PDF to data", "language": "Python", "stars": 500})
    repo.upsert_radar_repo({
        "full_name": "corp/big-framework", "url": "https://github.com/corp/big-framework",
        "language": "Java", "stars": 90000})
    for name, stars, when in (("acme/pdf-wizard", 100, "2026-10-01 00:00:00"),
                              ("acme/pdf-wizard", 500, "2026-11-08 00:00:00"),
                              ("corp/big-framework", 89000, "2026-11-08 00:00:00")):
        repo.conn.execute(
            "INSERT INTO gh_radar_snapshots (full_name, stars, forks, open_issues, captured_at)"
            " VALUES (?,?,0,0,?)", (name, stars, when))
    repo.conn.commit()
    # 本周一条分析（含 XSS 试探）；一条 40 天前的 build_adjacent（进复盘）
    week = current_week()
    repo.insert_radar_insight({
        "full_name": "acme/pdf-wizard", "week": week, "stars": 500, "weekly_growth": 100.0,
        "verdict": "build_adjacent", "inspiration": "做一个 <script>alert(1)</script> 托管版",
        "analysis_method": "llm"})
    repo.insert_radar_insight({
        "full_name": "corp/big-framework", "week": "2026-W40", "stars": 85000,
        "verdict": "build_adjacent", "inspiration": "old call", "analysis_method": "llm"})
    repo.conn.execute(
        "UPDATE gh_radar_insights SET created_at = datetime('now', '-40 days')"
        " WHERE full_name = 'corp/big-framework'")
    repo.conn.commit()
    return week


def _cfg():
    return {"site": {"name": "Test Radar", "tagline": "test tagline",
                     "base_url": "https://radar.example.com"},
            "subscribe": {"embed_html": ""}}


def test_sparkline_edge_cases():
    assert sparkline_svg([]) == "" and sparkline_svg([5]) == ""
    svg = sparkline_svg([100, 100, 100])   # 全相等不除零
    assert "polyline" in svg


def test_build_site_pages_and_escaping(repo, tmp_path):
    week = _seed(repo)
    out = tmp_path / "dist"
    result = SiteGenerator(repo, _cfg()).build(out)

    expected = ["index.html", "issues/index.html", f"issues/{week}/index.html",
                "repos/acme/pdf-wizard/index.html", "topics/index.html",
                "reviews/index.html", "about/index.html", "privacy/index.html",
                "rss.xml", "sitemap.xml", "robots.txt", "assets/style.css"]
    for rel in expected:
        assert (out / rel).is_file(), f"缺少 {rel}"
    assert result["repo_pages"] == 2

    # XSS：分析文本必须转义
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html

    # RSS / sitemap 是合法 XML
    ET.parse(out / "rss.xml")
    sitemap = ET.parse(out / "sitemap.xml")
    urls = [e.text for e in sitemap.getroot().iter() if e.tag.endswith("loc")]
    assert "https://radar.example.com/" in urls
    assert any(u.endswith(f"/issues/{week}/") for u in urls)
    assert "https://radar.example.com/sitemap.xml" in (out / "robots.txt").read_text()

    # 复盘页：40 天前的 build_adjacent 显示当前 star 对比
    reviews = (out / "reviews" / "index.html").read_text(encoding="utf-8")
    assert "corp/big-framework" in reviews


def test_excluded_repo_never_published(repo, tmp_path):
    week = _seed(repo)
    repo.add_radar_exclusion("corp/big-framework", "噪音")
    out = tmp_path / "dist"
    SiteGenerator(repo, _cfg()).build(out)
    # 剔除项目：无项目页、不出现在复盘页
    assert not (out / "repos" / "corp" / "big-framework" / "index.html").exists()
    reviews = (out / "reviews" / "index.html").read_text(encoding="utf-8")
    assert "corp/big-framework" not in reviews


def test_subpath_base_url_links(repo, tmp_path):
    """GitHub Pages 项目站（/growth-radar/ 子路径）下内链必须带前缀。"""
    week = _seed(repo)
    cfg = {"site": {"name": "Test Radar", "tagline": "t",
                    "base_url": "https://rax2ai.github.io/growth-radar"},
           "subscribe": {"embed_html": ""}}
    out = tmp_path / "dist"
    SiteGenerator(repo, cfg).build(out)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="/growth-radar/assets/style.css"' in html
    assert 'href="/growth-radar/rss.xml"' in html
    assert 'href="/growth-radar/repos/acme/pdf-wizard/"' in html
    assert f'href="/growth-radar/issues/{week}/"' in html
    assert 'href="/repos/' not in html


def test_subscribe_embed_rendered_raw(repo, tmp_path):
    _seed(repo)
    cfg = _cfg()
    cfg["subscribe"]["embed_html"] = '<form action="https://beehiiv.com/x"><input></form>'
    out = tmp_path / "dist"
    SiteGenerator(repo, cfg).build(out)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert '<form action="https://beehiiv.com/x">' in html  # | safe 原样输出
